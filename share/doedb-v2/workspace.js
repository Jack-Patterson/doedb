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

async function request(path) {
  const response = await fetch(new URL("../../" + path, location.href), {
    mode: "same-origin", headers: {Accept: "application/json"}, cache: "no-store"
  });
  if (!response.ok) throw Object.assign(new Error(), {status: response.status});
  return response;
}

async function read(path) {
  return (await request(path)).json();
}

// In document results, retain numbers as their wire spelling. Prefix string
// values so even strings that look like numbers remain distinguishable. The
// native parser still handles keys, escapes, arrays, objects and whitespace.
const jsonTokens = /"(?:\\.|[^"\\])*"(\s*:)?|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
function parseDocumentPage(text) {
  return JSON.parse(text.replace(jsonTokens, (token, keySuffix) => {
    if (keySuffix) return token;
    return token.startsWith('"') ? '"s' + token.slice(1) : '"' + token + '"';
  }));
}

function formatDocument(value) {
  return JSON.stringify(value, null, 2).replace(jsonTokens, (token, keySuffix) => {
    if (keySuffix) return token;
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
if (!catalog && doc !== null) trail.append(" / ", link("Document list", route(cursor === null ? {db} : {db, from: cursor})));
title.textContent = catalog ? "Databases" : db;
document.title = (doc ?? title.textContent) + " · DoeDB";
document.querySelector("#section").textContent = catalog ? "Server directory" : "Documents";
if (!catalog) document.querySelector("#panes").className = "split";

function inspectDocument(record) {
  const select = document.querySelector("#field");
  const pre = document.createElement("pre");
  pre.id = "document-json";
  detailResults.append(pre);
  const jump = document.querySelector("#jump");
  jump.hidden = false;
  jump.addEventListener("click", () => document.querySelector("#detail-title").focus());
  const keys = Object.keys(record);
  for (const key of keys) {
    // JSON quoting keeps empty keys, control characters and literal quotes distinguishable.
    select.add(new Option(JSON.stringify(key), key));
  }

  function showField() {
    const key = new URLSearchParams(location.hash.slice(1)).get("field");
    const hasField = key !== null && Object.hasOwn(record, key);
    select.selectedIndex = 0;
    if (hasField) select.selectedIndex = keys.indexOf(key) + 1;
    pre.textContent = formatDocument(hasField ? {[key]: record[key]} : record);
    detailStatus.textContent = key !== null && !hasField
      ? "This field is unavailable. Showing the entire document."
      : "Revision " + record._rev.slice(1);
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
  const message = signin.querySelector("#signin-status");
  submit.disabled = true;
  message.textContent = "Signing in…";
  try {
    const response = await fetch(new URL("../../_session", location.href), {
      method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
      cache: "no-store", headers: {Accept: "application/json"},
      body: new URLSearchParams({name: signin.querySelector("#username").value, password: password.value})
    });
    if (response.status === 401) {
      message.textContent = "Username or password is incorrect. Try again.";
    } else if (response.ok && (await response.json()).ok === true) {
      password.value = "";
      location.reload();
      return;
    } else {
      throw new Error();
    }
  } catch {
    message.textContent = "Sign-in could not be completed. Try again or use the classic interface.";
  }
  password.value = "";
  submit.disabled = false;
  password.focus();
});

let guest = false;

async function load() {
  const identity = document.querySelector("#identity");
  try {
    const {userCtx} = await read("_session");
    guest = userCtx.name === null;
    identity.textContent = !guest ? "Signed in as " + userCtx.name : "Browsing as a guest";
  } catch (error) {
    guest = error.status === 401;
    identity.textContent = "Session details unavailable";
  }
  if (!catalog && !routableDatabase(db)) {
    statusLine.textContent = "Invalid database name.";
    return;
  }
  const query = new URLSearchParams({limit: String(pageSize + 1)});
  const start = cursor ?? doc;
  if (start !== null) query.set("startkey", JSON.stringify(start));
  const path = encodeURIComponent(db) + "/_all_docs?";
  async function loadList() {
    try {
      if (catalog) {
        list(await read("_all_dbs?" + query));
      } else {
        const page = await read(path + query);
        list(page.rows.map(row => row.id));
        detail.hidden = false;
      }
    } catch (error) {
      showError(error, statusLine, results);
    }
  }

  async function loadDocument() {
    detail.hidden = false;
    statusLine.removeAttribute("role");
    detailStatus.setAttribute("role", "status");
    document.querySelector("#detail-title").textContent = doc;
    detailStatus.textContent = "Loading document…";
    try {
      const selection = new URLSearchParams({key: JSON.stringify(doc), include_docs: "true"});
      const response = await request(path + selection);
      const {rows} = parseDocumentPage(await response.text());
      if (!rows[0]?.doc) throw Object.assign(new Error(), {status: 404});
      inspectDocument(rows[0].doc);
    } catch (error) {
      showError(error, detailStatus, detailResults);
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
load();
