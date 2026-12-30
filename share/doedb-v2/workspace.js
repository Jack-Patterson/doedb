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

async function boundedJsonText(response) {
  const reader = response.body.getReader(), decoder = new TextDecoder("utf-8", {fatal: true});
  let count = 0, text = "";
  while (true) {
    const {done, value} = await reader.read();
    if (done) return text + decoder.decode();
    count += value.byteLength;
    if (count > 256 * 1024) {
      await reader.cancel();
      throw new Error("This response exceeds the 256 KiB inspection limit.");
    }
    text += decoder.decode(value, {stream: true});
  }
}

async function read(path, raw = false) {
  const {response, value} = await workspaceRequest(new URL("../../" + path, location.href),
    {headers: {Accept: "application/json"}, signal: workspaceRetired.signal});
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

function list(names) {
  const ul = document.createElement("ul");
  for (const name of names.slice(0, pageSize)) {
    const li = document.createElement("li");
    const row = link(name, route(catalog ? {db: name} : {db, doc: name, from: names[0]}));
    if (!catalog && name === doc) row.setAttribute("aria-current", "page");
    li.append(row);
    ul.append(li);
  }
  results.append(ul);
  const current = ul.querySelector("[aria-current]");
  if (current) ul.scrollTop = current.getBoundingClientRect().top - ul.getBoundingClientRect().top - ul.clientHeight / 2;
  if (names.length > pageSize) {
    const next = {from: names[pageSize]};
    if (!catalog) next.db = db;
    results.append(link("Next page", route(next)));
  }
  statusLine.textContent = names.length
    ? `Showing ${Math.min(pageSize, names.length)} ${catalog ? "database names" : "documents"}.`
    : cursor ? "No more results." : catalog ? "The server returned no database names." : "This database has no documents.";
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
if (!catalog && doc !== null) trail.append(" / ", link("Document list", route({db, ...(partition !== null ? {partition} : {}), ...(cursor !== null ? {from: cursor} : {})})));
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
    pre.textContent = formatDocument(hasField
      ? Object.fromEntries(members.filter(([encoded]) => originalKey(encoded) === key))
      : record);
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
    return JSON.parse(value);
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
  if (catalog && caller && partition === null) {
    enableDatabaseCreation(caller);
    if (report.roles.includes("_admin")) {
      enableUserDirectory(caller, report);
      enableReplicationStatus(caller);
    }
  }
  if (!catalog && !routableDatabase(db)) {
    statusLine.textContent = "Invalid database name.";
    return;
  }
  if (partition !== null) {
    if (catalog) { statusLine.textContent = "Choose a database before opening a partition."; return; }
    return loadPartition(caller);
  }
  const query = new URLSearchParams({limit: String(pageSize + 1)});
  const start = cursor ?? doc;
  if (start !== null) query.set("startkey", JSON.stringify(start));
  const path = encodeURIComponent(db) + "/_all_docs?";
  async function loadList() {
    try {
      if (catalog) {
        const names = await read("_all_dbs?" + query);
        if (!workspaceCurrent(generation)) return;
        list(names);
      } else {
        const page = await read(path + query);
        if (!workspaceCurrent(generation)) return;
        list(page.rows.map(row => row.id));
        if (doc === null) {
          enableDatabaseDetails();
          if (caller) {
            enableSecurity();
            enableMaintenance();
          }
        }
        detail.hidden = false;
        if (caller) {
          enableExplain();
          enableViews();
          enableIndexes();
          if (!db.startsWith("_")) enableNewDocument(caller);
        }
      }
    } catch (error) {
      if (workspaceCurrent(generation)) showError(error, statusLine, results);
    }
  }

  async function loadDocument() {
    detail.hidden = false;
    statusLine.removeAttribute("role");
    detailStatus.setAttribute("role", "status");
    document.querySelector("#detail-title").textContent = doc;
    detailStatus.textContent = "Loading document…";
    const deletedRevision = history.state?.deletedRevision;
    const receipt = document.querySelector("#delete-result");
    if (deletedRevision !== undefined) history.replaceState(null, "");
    if (caller && deletedRevision?.caller === caller && deletedRevision.db === db && deletedRevision.doc === doc) {
      receipt.hidden = false;
      receipt.textContent = "Deleted revision " + deletedRevision.rev + ".";
    }
    try {
      const selection = new URLSearchParams({key: JSON.stringify(doc), include_docs: "true"});
      const rows = firstMember(parseDocumentPage(await read(path + selection, true)), "rows");
      if (!workspaceCurrent(generation)) return;
      const record = rows[0] && firstMember(rows[0], "doc");
      if (!record && !receipt.hidden) {
        detailStatus.textContent = "No current document was returned.";
        return;
      }
      if (!record) throw Object.assign(new Error(), {status: 404});
      inspectDocument(record);
      if (!receipt.hidden) receipt.append(" The current live revision is shown in the inspector.");
      if (caller && !db.startsWith("_") && editableId(doc)) {
        enableExistingDocument(record, caller);
        enableAttachments(record, caller);
        enableRevisions(record);
      }
    } catch (error) {
      if (workspaceCurrent(generation)) showError(error, detailStatus, detailResults);
    }
  }

  await Promise.all([loadList(), !catalog && doc !== null && loadDocument()]);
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
else enableWorkspaceAccount();

function enableExplain() {
  const panel = document.querySelector("#explain");
  const query = document.querySelector("#query");
  const submit = document.querySelector("#plan");
  const status = document.querySelector("#plan-status");
  const output = document.querySelector("#plan-results");
  let pending;
  panel.hidden = false;
  enableFind(panel, query);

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
      });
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
