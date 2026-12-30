"use strict";

const params = new URLSearchParams(location.search);
const db = params.get("db");
const doc = params.get("doc");
const cursor = params.get("from");
const statusLine = document.querySelector("#status");
const results = document.querySelector("#results");
const detail = document.querySelector("#detail");
const detailStatus = document.querySelector("#detail-status");
const detailResults = document.querySelector("#detail-results");
const title = document.querySelector("h1");
const catalog = db === null;
const pageSize = 30;
let closeQueryBuilder;
const prefix = params.get("prefix");

function route(values) {
  if (partition !== null && values.db === db && ("doc" in values || "from" in values)) values = {...values, partition};
  return "?" + new URLSearchParams(values);
}

function link(label, href) {
  const anchor = document.createElement("a");
  anchor.textContent = label;
  anchor.href = href;
  return anchor;
}

// A database is one encoded path segment. The server decides which names exist
// or are legal. Empty and dot segments would change the request's route.
function routableDatabase(name) {
  return name.trim() !== "" && name !== "." && name !== ".." && !/[\u0000-\u001f\u007f]/.test(name);
}

async function boundedJsonText(response, maxBytes = 256 * 1024) {
  const reader = response.body.getReader(), decoder = new TextDecoder("utf-8", {fatal: true});
  let count = 0, text = "";
  while (true) {
    const {done, value} = await reader.read();
    if (done) return text + decoder.decode();
    count += value.byteLength;
    if (count > maxBytes) {
      await reader.cancel();
      throw new Error(maxBytes === 256 * 1024 ? "This response exceeds the 256 KiB inspection limit." : "Response too large.");
    }
    text += decoder.decode(value, {stream: true});
  }
}

async function read(path, raw = false, validate) {
  const {response, value} = await workspaceRequest(new URL("../../" + path, location.href),
    {headers: {Accept: "application/json"}, signal: workspaceRetired.signal}, undefined, undefined, validate);
  if (!response.ok) throw Object.assign(new Error(), {status: response.status});
  return raw ? value : JSON.parse(value);
}

// In document results, retain numbers as their wire spelling. Prefix string
// values so even strings that look like numbers remain distinguishable. The
// native parser still handles keys, escapes, arrays, objects and whitespace.
const jsonTokens = /"(?:\\.|[^"\\])*"(\s*:)?|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
function parseDocumentPage(text) {
  // Rewriting number tokens can make invalid syntax look valid. Check the
  // original first and keep engine error messages (which can quote data) private.
  try { JSON.parse(text); } catch { throw new SyntaxError("Invalid JSON response."); }
  // Unique non-index keys keep JSON.parse from collapsing duplicates or
  // moving integer-like names ahead of earlier members.
  let position = 0;
  return JSON.parse(text.replace(jsonTokens, (token, keySuffix) => {
    if (keySuffix) return '"k' + position++ + ':' + token.slice(1);
    return token.startsWith('"') ? '"s' + token.slice(1) : '"' + token + '"';
  }));
}

function originalKey(key) {
  return key.slice(key.indexOf(":") + 1);
}

function firstMember(object, name) {
  return Object.entries(object).find(([key]) => originalKey(key) === name)?.[1];
}

// Inspect the protocol object at this level. Values stay in their lossless
// representation, including any repeated names inside user documents or view keys.
function protocolFields(record, include) {
  if (!record || typeof record !== "object" || Array.isArray(record)) throw new Error("Invalid response object.");
  const fields = Object.create(null);
  for (const [key, value] of Object.entries(record)) {
    const name = originalKey(key);
    if (include && !include(name)) continue;
    if (Object.hasOwn(fields, name)) throw new Error("Ambiguous response fields.");
    fields[name] = value;
  }
  return fields;
}

function responseRows(wire) {
  const {rows} = protocolFields(parseDocumentPage(wire));
  if (!Array.isArray(rows)) throw new Error("Invalid response rows.");
  return rows;
}

function rowId(row) {
  if (typeof row.id !== "string" || !row.id.startsWith("s") || row.id.length === 1) {
    throw new Error("Missing document ID.");
  }
  return row.id.slice(1);
}

// The native writer serializes a decimal generation. Historical revision IDs
// may be arbitrary strings; parse_revid decodes hex only for 32-byte suffixes.
function nativeRevision(revision) {
  if (typeof revision !== "string") return false;
  const split = revision.indexOf("-");
  const generation = revision.slice(0, split);
  if (split < 1 || !/^\+?\d+$/.test(generation)) return false;
  const suffix = revision.slice(split + 1);
  return /^\+?0+$/.test(generation) || suffix.length > 32 || new TextEncoder().encode(suffix).length !== 32 ||
    /^[a-f0-9]{32}$/i.test(suffix);
}

function revisionPosition(rev) {
  return BigInt(rev.slice(0, rev.indexOf("-")));
}

function verifyRevisionAck(ack, id, parent, etag) {
  if (ack?.ok !== true || ack.id !== id || !nativeRevision(ack.rev) ||
      (etag !== undefined && etag !== '"' + ack.rev + '"') || revisionPosition(ack.rev) < 1n ||
      (parent && revisionPosition(ack.rev) !== revisionPosition(parent) + 1n)) throw new Error("Unconfirmed revision.");
}

function attachmentStubs(value) {
  if (value === undefined) return Object.create(null);
  const stubs = protocolFields(value);
  for (const record of Object.values(stubs)) {
    const fields = protocolFields(record);
    const integer = token => typeof token === "string" && /^(0|[1-9]\d*)$/.test(token);
    if (fields.stub !== true || fields.data !== undefined || fields.follows !== undefined ||
        typeof fields.content_type !== "string" || !fields.content_type.startsWith("s") ||
        !integer(fields.length) || !integer(fields.revpos) ||
        (fields.digest !== undefined && (typeof fields.digest !== "string" ||
          !/^smd5-[A-Za-z0-9+/]{22}==$/.test(fields.digest)))) throw new Error("Unsupported attachment metadata.");
  }
  return stubs;
}

function documentMetadata(record, id) {
  const metadata = protocolFields(record, key =>
    ["_id", "_rev", "_attachments", "_conflicts", "_deleted_conflicts", "_revs_info", "_deleted"].includes(key));
  if (metadata._id !== "s" + id || typeof metadata._rev !== "string" ||
      !metadata._rev.startsWith("s") || !nativeRevision(metadata._rev.slice(1)) ||
      !Object.values(metadata).every(uniqueMembers)) throw new Error("Unexpected document metadata.");
  attachmentStubs(metadata._attachments);
  return metadata;
}

// The native ID B-tree and Fabric's ascending merge compare UTF-8 bytes.
function compareIdBytes(a, b) {
  const end = Math.min(a.length, b.length);
  for (let i = 0; i < end; i++) if (a[i] !== b[i]) return a[i] - b[i];
  return a.length - b.length;
}

function documentRows(wire, limit, start) {
  const rows = responseRows(wire);
  if (rows.length > limit) throw new Error("Unexpected page length.");
  const encoder = new TextEncoder();
  const lower = start == null ? null : encoder.encode(start);
  let previous;
  return rows.map(record => {
    const row = protocolFields(record);
    const id = rowId(row);
    const value = protocolFields(row.value);
    const bytes = encoder.encode(id);
    if (row.key !== row.id || row.error !== undefined || /[\uD800-\uDFFF]/u.test(id) ||
        value.deleted !== undefined || typeof value.rev !== "string" || !value.rev.startsWith("s") ||
        !nativeRevision(value.rev.slice(1)) || (previous && compareIdBytes(previous, bytes) >= 0) ||
        (!previous && lower && compareIdBytes(lower, bytes) > 0)) throw new Error("Unexpected live range row.");
    previous = bytes;
    return row;
  });
}

function liveRowDocument(row, id) {
  const meta = documentMetadata(row.doc, id);
  const value = protocolFields(row.value);
  if (row.id !== "s" + id || row.key !== row.id || value.rev !== meta._rev ||
      value.deleted !== undefined || (meta._deleted !== undefined && meta._deleted !== false) || row.error !== undefined) throw new Error("Unexpected live row.");
  return row.doc;
}

function selectedDocument(wire, id) {
  const rows = responseRows(wire);
  if (!rows.length) return null;
  if (rows.length !== 1) throw new Error("Unexpected document selection.");
  const row = protocolFields(rows[0]);
  if (Object.keys(row).length === 2 && row.error === "snot_found" && row.key === "s" + id) return null;
  return liveRowDocument(row, id);
}

function uniqueMembers(value) {
  if (!value || typeof value !== "object") return true;
  const keys = Object.keys(value);
  return new Set(keys.map(originalKey)).size === keys.length && Object.values(value).every(uniqueMembers);
}

function parseUnambiguousJson(text) {
  try {
    if (uniqueMembers(parseDocumentPage(text))) return JSON.parse(text);
  } catch { /* Never echo native response content. */ }
  throw new Error("Invalid or ambiguous server response.");
}

function formatDocument(value, indent = 2) {
  return JSON.stringify(value, null, indent).replace(jsonTokens, (token, keySuffix) => {
    if (keySuffix) return '"' + originalKey(token);
    return token.startsWith('"s') ? '"' + token.slice(2) : token.slice(1, -1);
  });
}

// Native _all_docs compares UTF-8 bytes. The next scalar prefix is an
// exclusive upper bound, including matches beyond the basic multilingual plane.
function afterPrefix(value) {
  const chars = Array.from(value);
  while (chars.length) {
    const last = chars.pop().codePointAt(0);
    if (last < 0x10ffff) return chars.join("") + String.fromCodePoint(last === 0xd7ff ? 0xe000 : last + 1);
  }
  return null;
}

function prefixScope() {
  return prefix === null ? {} : {prefix};
}

function listBounds(query, start) {
  if (start !== null) query.set("startkey", JSON.stringify(start));
  if (prefix === null) return;
  const end = afterPrefix(prefix);
  if (end !== null) {
    query.set("endkey", JSON.stringify(end));
    query.set("inclusive_end", "false");
  }
}

function locateProblem(value) {
  if (!value.length || /[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(value)) return "Enter a nonempty ID or prefix without control characters.";
  if (partition !== null && !inPartition(value)) return "Start with the complete partition prefix " + partition + ":";
  return "";
}

function enableLocator() {
  const locator = document.getElementById("locate-document");
  const input = document.getElementById("locate-id");
  workspaceRetired.signal.addEventListener("abort", clearDocumentList, {once: true});
  locator.hidden = false;
  input.value = prefix ?? (partition === null ? "" : partition + ":");
  if (partition !== null) document.getElementById("locate-help").textContent = "Include the partition prefix " + partition + ":";
  input.oninput = () => input.setCustomValidity("");
  locator.onsubmit = event => {
    event.preventDefault();
    if (!workspaceCurrent() || partitionClosed) return;
    input.setCustomValidity(locateProblem(input.value));
    if (!input.reportValidity()) return;
    const scope = partition === null ? {db} : {db, partition};
    location.assign(route({...scope, [event.submitter?.value === "prefix" ? "prefix" : "doc"]: input.value}));
  };
  if (prefix !== null) {
    const clear = document.getElementById("clear-prefix");
    clear.hidden = false;
    clear.href = route(partition === null ? {db} : {db, partition});
  }
}

function clearDocumentList() {
  closeQueryBuilder?.();
  const locator = document.getElementById("locate-document");
  locator.hidden = true;
  locator.reset();
  locator.onsubmit = null;
  const clear = document.getElementById("clear-prefix");
  clear.hidden = true;
  clear.removeAttribute("href");
  if (documentListLink) documentListLink.href = route(partition === null ? {db} : {db, partition});
  results.replaceChildren();
}

function list(names) {
  if (!catalog) {
    if (prefix !== null && !names.every(name => name.startsWith(prefix))) throw new Error("Unexpected document prefix.");
    enableLocator();
  }
  const ul = document.createElement("ul");
  for (const name of names.slice(0, pageSize)) {
    const li = document.createElement("li");
    const row = link(name, route(catalog ? {db: name} : {db, doc: name, from: names[0], ...prefixScope()}));
    if (!catalog && name === doc) row.setAttribute("aria-current", "page");
    li.append(row);
    ul.append(li);
  }
  results.append(ul);
  const current = ul.querySelector("[aria-current]");
  if (current) ul.scrollTop = current.getBoundingClientRect().top - ul.getBoundingClientRect().top - ul.clientHeight / 2;
  if (names.length > pageSize) {
    const next = {from: names[pageSize], ...prefixScope()};
    if (!catalog) next.db = db;
    results.append(link("Next page", route(next)));
  }
  if (names.length) {
    statusLine.textContent = `Showing ${Math.min(pageSize, names.length)} ${catalog ? "database names" : "documents"}.`;
  } else if (prefix !== null) {
    statusLine.textContent = "No matching documents on this page.";
  } else if (cursor !== null) {
    statusLine.textContent = "No more results.";
  } else if (!catalog && doc !== null) {
    statusLine.textContent = "No documents at or after the requested ID in this scope.";
  } else {
    statusLine.textContent = catalog ? "The server returned no database names." : "This database has no documents.";
  }
}

const form = document.querySelector("#open");
form.hidden = !catalog;
form.addEventListener("submit", event => {
  event.preventDefault();
  const input = document.querySelector("#database");
  const name = input.value;
  if (routableDatabase(name)) location.assign(route({db: name}));
  else {
    input.setCustomValidity("Enter a database name without control characters or a standalone dot segment.");
    input.reportValidity();
  }
});
form.addEventListener("input", event => event.target.setCustomValidity(""));
const trail = document.querySelector("#trail");
trail.append(catalog ? "Workspace" : link("Databases", "?"));
const documentListLink = !catalog && doc !== null
  ? link("Document list", route({db, ...prefixScope(), ...(partition !== null ? {partition} : {}), ...(cursor !== null ? {from: cursor} : {})}))
  : null;
if (documentListLink) trail.append(" / ", documentListLink);
title.textContent = catalog ? "Databases" : db;
document.title = (doc ?? title.textContent) + " · DoeDB";
document.querySelector("#section").textContent = catalog ? "Server directory" : "Documents";
if (!catalog) document.querySelector("#panes").className = "split";

function inspectDocument(record) {
  const select = document.querySelector("#field");
  const pre = document.createElement("pre");
  pre.id = "document-json";
  pre.tabIndex = 0;
  pre.setAttribute("role", "region");
  pre.setAttribute("aria-label", "Document JSON");
  detailResults.append(pre);
  const setExplorerRoot = createExplorer(detailResults);
  const jump = document.querySelector("#jump");
  jump.hidden = false;
  jump.addEventListener("click", () => document.querySelector("#detail-title").focus());
  const members = Object.entries(record);
  const keys = [...new Set(members.map(([key]) => originalKey(key)))];
  const revision = firstMember(record, "_rev");
  for (const key of keys) {
    // JSON quoting keeps empty keys, control characters and literal quotes distinguishable.
    select.add(new Option(JSON.stringify(key), key));
  }

  function showField() {
    const key = new URLSearchParams(location.hash.slice(1)).get("field");
    const hasField = key !== null && keys.includes(key);
    select.selectedIndex = 0;
    if (hasField) select.selectedIndex = keys.indexOf(key) + 1;
    const selected = hasField ? Object.fromEntries(members.filter(([encoded]) => originalKey(encoded) === key)) : record;
    const formatted = formatDocument(selected);
    pre.textContent = formatted;
    setExplorerRoot(selected, formatted.length, hasField);
    detailStatus.textContent = key !== null && !hasField
      ? "This field is unavailable. Showing the entire document."
      : "Revision " + revision.slice(1);
  }

  select.addEventListener("change", () => {
    location.hash = select.selectedIndex === 0 ? "" : new URLSearchParams({field: select.value}).toString();
  });
  window.addEventListener("hashchange", showField);
  document.querySelector("#inspector").hidden = false;
  showField();
}

const signin = document.querySelector("#signin");
signin.addEventListener("submit", async event => {
  event.preventDefault();
  const submit = signin.querySelector("button");
  if (submit.disabled) return;
  const password = signin.querySelector("#password");
  const token = signin.querySelector("#token");
  const body = new URLSearchParams({name: signin.querySelector("#username").value, password: password.value});
  if (token.value.trim()) body.set("token", token.value.trim());
  password.value = "";
  token.value = "";
  const message = signin.querySelector("#signin-status");
  submit.disabled = true;
  message.textContent = "Signing in…";
  try {
    const response = await fetch(new URL("../../_session", location.href), {
      method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
      cache: "no-store", headers: {Accept: "application/json"},
      body
    });
    if (response.status === 401) {
      message.textContent = "Sign-in failed. Check your credentials and try again.";
    } else if (response.ok && (await response.json()).ok === true) {
      notifySessionChange();
      if (accountState()) setAccountState(null);
      location.reload();
      return;
    } else {
      throw new Error();
    }
  } catch {
    message.textContent = "Sign-in could not be completed. Try again or use the classic interface.";
  }
  submit.disabled = false;
  password.focus();
});

async function readTimedJson(url, controller) {
  let timer;
  try {
    const {response, value} = await workspaceRequest(url, {headers: {Accept: "application/json"}, signal: controller.signal},
      async reply => {
        try { return await reply.text(); } finally { clearTimeout(timer); }
      }, () => { timer = setTimeout(() => controller.abort(), 5000); });
    if (response.status !== 200) throw Object.assign(new Error(), {status: response.status});
    return parseUnambiguousJson(value);
  } finally { clearTimeout(timer); }
}

async function sessionReport(controller) {
  const timer = setTimeout(() => controller.abort(), 5000);
  let report;
  try {
    const response = await fetch("../../_session", {credentials: "same-origin", mode: "same-origin", cache: "no-store",
      redirect: "error", headers: {Accept: "application/json"}, signal: controller.signal});
    if (response.status !== 200) throw Object.assign(new Error(), {status: response.status});
    report = parseUnambiguousJson(await boundedJsonText(response));
    if (controller.signal.aborted) throw new Error();
  } finally { clearTimeout(timer); }
  const ctx = report?.userCtx;
  if (report?.ok !== true || !ctx || !Array.isArray(ctx.roles) ||
      !ctx.roles.every(role => typeof role === "string") ||
      !(ctx.name === null || (typeof ctx.name === "string" && ctx.name.length))) throw new Error();
  // Native optional fields are omitted when undefined; only a guest name is null.
  // Keep unknown authentication handler names for external providers.
  const info = report.info;
  const text = value => typeof value === "string" && value.trim().length > 0;
  if (info !== undefined && (!info || typeof info !== "object" || Array.isArray(info) ||
      (info.authenticated !== undefined && !text(info.authenticated)) ||
      (info.authentication_db !== undefined && !text(info.authentication_db)) ||
      (info.authentication_handlers !== undefined &&
       !(Array.isArray(info.authentication_handlers) && info.authentication_handlers.every(text))))) throw new Error();
  return {name: ctx.name, roles: ctx.roles, method: info?.authenticated, authDb: info?.authentication_db};
}

async function sessionName(controller) {
  return (await sessionReport(controller)).name;
}

let guest = false;

async function load(caller, sessionError, generation, report) {
  guest = caller === null || sessionError?.status === 401;
  document.querySelector("#identity").textContent = sessionError ? "Session details unavailable" :
    guest ? "Browsing as a guest" : "Signed in as " + caller;
  if (sessionError && partition === null) {
    statusLine.textContent = "Could not verify the session. Sign in or reload to try again.";
    signin.hidden = false;
    return;
  }
  if (prefix !== null && (catalog || locateProblem(prefix) ||
      [cursor, doc].some(id => id !== null && !id.startsWith(prefix)))) {
    statusLine.textContent = "Invalid document prefix or page outside the requested scope.";
    return;
  }
  if (catalog && caller && partition === null) {
    enableDatabaseCreation(caller);
    if (report.roles.includes("_admin")) {
      enableUserDirectory(caller, report);
      enableReplicationStatus(caller);
      enableReplicationJobs(verifySessionRoles(report.roles));
      enableActiveTasks(verifySessionRoles(report.roles));
      enableNodeSettings(verifySessionRoles(report.roles));
    }
  }
  if (!catalog && !routableDatabase(db)) {
    statusLine.textContent = "Invalid database name.";
    return;
  }
  const verifyRoles = report && verifySessionRoles(report.roles);
  if (partition !== null) {
    if (catalog) { statusLine.textContent = "Choose a database before opening a partition."; return; }
    return loadPartition(caller, verifyRoles);
  }
  const query = new URLSearchParams({limit: String(pageSize + 1)});
  const start = cursor ?? doc ?? prefix;
  listBounds(query, start);
  const path = encodeURIComponent(db) + "/_all_docs?";
  let scopeDenied = false;
  function denied(error) { return error.status === 401 || error.status === 403; }
  function denySelection(error) {
    scopeDenied = true;
    clearDocumentList();
    document.querySelector("#detail-title").textContent = "JSON inspector";
    statusLine.textContent = "Document list unavailable for this selection.";
    showError(error, detailStatus, detailResults);
  }
  async function loadList() {
    try {
      if (catalog) {
        const names = await read("_all_dbs?" + query);
        if (!workspaceCurrent(generation)) return;
        list(names);
      } else {
        const rows = documentRows(await read(path + query, true, verifyRoles), pageSize + 1, start);
        if (!workspaceCurrent(generation) || scopeDenied) return;
        list(rows.map(rowId));
        if (doc === null) {
          if (caller) enablePageExport(rows, verifyRoles);
          enableDatabaseDetails();
          if (caller) {
            enableBulkCreate(caller, verifyRoles);
            enableChanges(report.roles);
            enableSecurity();
            enableMaintenance();
          }
        }
        return true;
      }
    } catch (error) {
      if (!workspaceCurrent(generation) || scopeDenied) return;
      if (!catalog && doc !== null && denied(error)) denySelection(error);
      else showError(error, statusLine, results);
    }
  }

  const listReady = loadList();

  async function loadDocument() {
    detail.hidden = false;
    statusLine.removeAttribute("role");
    detailStatus.setAttribute("role", "status");
    document.querySelector("#detail-title").textContent = doc;
    detailStatus.textContent = "Loading document…";
    const deletedRevision = history.state?.deletedRevision;
    const receipt = document.querySelector("#delete-result");
    if (deletedRevision !== undefined) history.replaceState(null, "");
    try {
      const selection = new URLSearchParams({key: JSON.stringify(doc), include_docs: "true"});
      const wire = await read(path + selection, true, verifyRoles);
      // Both requests use the same native read permission. Leave the body and
      // all action panels unmounted until the companion range has settled.
      await listReady;
      if (!workspaceCurrent(generation) || scopeDenied) return;
      if (caller && deletedRevision?.caller === caller && deletedRevision.db === db && deletedRevision.doc === doc) {
        receipt.hidden = false;
        receipt.textContent = "Deleted revision " + deletedRevision.rev + ".";
      }
      const record = selectedDocument(wire, doc);
      if (!record && !receipt.hidden) {
        detailStatus.textContent = "No current document was returned.";
        return;
      }
      if (!record) throw Object.assign(new Error(), {status: 404});
      inspectDocument(record);
      if (!receipt.hidden) receipt.append(" The current live revision is shown in the inspector.");
      if (caller && !db.startsWith("_") && editableId(doc)) {
        const editHint = enableExistingDocument(record, caller);
        enableDocumentCopy(record, caller, report.roles);
        enableAttachments(record, caller);
        enableRevisions(record, verifyRoles, {caller, editHint});
      }
    } catch (error) {
      if (!workspaceCurrent(generation) || scopeDenied) return;
      if (denied(error)) return denySelection(error);
      await listReady;
      if (workspaceCurrent(generation) && !scopeDenied) showError(error, detailStatus, detailResults);
    }
  }

  const [listed] = await Promise.all([listReady, !catalog && doc !== null && loadDocument()]);
  if (!listed || scopeDenied || !workspaceCurrent(generation)) return;
  detail.hidden = false;
  if (caller) {
    enableExplain(verifyRoles);
    enableViews(verifyRoles);
    enableIndexes(verifyRoles);
    if (!db.startsWith("_")) enableNewDocument(caller);
  }
}

function showError(error, message, container) {
  if ([401, 403].includes(error.status)) {
    message.textContent = catalog
      ? "Directory access is restricted. Enter the name of a database you have access to."
      : "This session does not have access to this resource.";
    if (guest) signin.hidden = false;
  } else if (error.status === 404) {
    message.textContent = container === detailResults ? "Database or document not found." : "Database not found.";
  } else {
    message.textContent = "The server could not complete this request.";
    container.append(link("Try again", location.href));
  }
}
if (accountState()) openAccountPage();
else {
  enableDraftTools("draft");
  enableDraftTools("query");
  enableSectionNavigation();
  enableWorkspaceAccount();
}

function enableExplain(verifyRoles) {
  const panel = document.querySelector("#explain");
  const query = document.querySelector("#query");
  const submit = document.querySelector("#plan");
  const status = document.querySelector("#plan-status");
  const output = document.querySelector("#plan-results");
  let pending;
  panel.hidden = false;
  closeQueryBuilder = enableQueryBuilder(panel, query);
  enableFind(panel, query, verifyRoles);

  function reset() {
    pending?.abort();
    pending = null;
    submit.removeAttribute("aria-disabled");
    output.replaceChildren();
    status.textContent = "";
  }
  query.addEventListener("input", reset);
  panel.addEventListener("toggle", () => { if (!panel.open) reset(); });
  onWorkspaceExit(() => {
    reset();
    query.value = "";
    panel.open = false;
  });

  submit.addEventListener("click", async () => {
    if (pending) return;
    reset();
    const body = query.value;
    try {
      JSON.parse(body);
    } catch {
      status.textContent = "Enter valid JSON to explain this query.";
      query.focus();
      return;
    }
    const controller = new AbortController();
    pending = controller;
    submit.setAttribute("aria-disabled", "true");
    status.textContent = "Requesting a plan…";
    try {
      const {response, wire} = await queryResponse(queryPath("_explain"), {
        method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
        cache: "no-store", headers: {"Content-Type": "application/json", Accept: "application/json"},
        body, signal: controller.signal
      }, verifyRoles);
      if (!response.ok) throw Object.assign(new Error(), {status: response.status});
      if (pending !== controller) return;
      const plan = JSON.parse(wire);
      const selected = indexLabel(plan?.index);
      const summary = selected ? "Selected index: " + selected : "No selected index was reported.";
      status.textContent = summary + coveringFlag(plan);
      if (plan?.mrargs) {
        try {
          showScanArguments(wire, output);
        } catch {
          const note = document.createElement("p");
          note.textContent = "Scan summary unavailable. See Raw plan JSON for the reported arguments.";
          output.append(note);
        }
      }
      const alternatives = Array.isArray(plan?.index_candidates) ? plan.index_candidates : [];
      const list = document.createElement("ul");
      for (const candidate of alternatives) {
        const item = document.createElement("li");
        const analysis = candidate?.analysis;
        const reasons = Array.isArray(analysis?.reasons)
          ? analysis.reasons.map(reason => reason?.name).filter(name => typeof name === "string") : [];
        item.textContent = (indexLabel(candidate?.index) ?? "Unnamed index") + coveringFlag(analysis)
          + (reasons.length ? " — " + reasons.join(", ") : "");
        list.append(item);
      }
      if (list.childElementCount) {
        const heading = document.createElement("h3");
        heading.textContent = "Alternative indexes";
        output.append(heading, list);
      }
      const raw = document.createElement("details");
      const label = document.createElement("summary");
      label.textContent = "Raw plan JSON";
      const pre = document.createElement("pre");
      pre.tabIndex = 0;
      pre.setAttribute("role", "region");
      pre.setAttribute("aria-label", "Raw plan JSON");
      pre.textContent = wire;
      raw.append(label, pre);
      output.append(raw);
    } catch (error) {
      if (pending !== controller) return;
      status.textContent = [401, 403].includes(error.status)
        ? "This session cannot explain queries here."
        : error.status === 400 ? "The server rejected this Mango query."
        : "The server could not provide a plan.";
    } finally {
      if (pending === controller) {
        pending = null;
        submit.removeAttribute("aria-disabled");
      }
    }
  });
}

function coveringFlag(value) {
  return typeof value?.covering === "boolean" ? " · Covering: " + (value.covering ? "yes" : "no") : "";
}

function indexLabel(index) {
  if (typeof index?.name !== "string") return null;
  const name = typeof index.ddoc === "string" ? index.ddoc + " · " + index.name : index.name;
  return typeof index.type === "string" && index.type ? name + " (" + index.type + ")" : name;
}

function showScanArguments(wire, output) {
  const args = firstMember(parseDocumentPage(wire), "mrargs");
  if (!args || typeof args !== "object" || Array.isArray(args)) return;
  const fields = document.createElement("dl");
  fields.className = "planned-scan";
  for (const [key, label] of [["partition", "Partition"], ["start_key", "Start key"],
    ["end_key", "End key"], ["direction", "Direction"]]) {
    const value = firstMember(args, key);
    if (value === undefined) continue;
    const term = document.createElement("dt");
    term.textContent = label;
    const description = document.createElement("dd");
    const code = document.createElement("code");
    code.textContent = formatDocument(value, 0);
    description.append(code);
    fields.append(term, description);
  }
  if (fields.childElementCount) {
    const heading = document.createElement("h3");
    heading.textContent = "Planned scan";
    const note = document.createElement("p");
    note.textContent = "These are index scan keys. The full selector can exclude documents within this range.";
    output.append(heading, note, fields);
  }
}
