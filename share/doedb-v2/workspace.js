"use strict";

const params = new URLSearchParams(location.search);
const db = params.get("db");
const doc = params.get("doc");
const cursor = params.get("from");
const statusLine = document.querySelector("#status");
const results = document.querySelector("#results");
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

function validDatabase(name) {
  return /^[a-z][a-z0-9_$()+/.-]*$/.test(name) ||
    ["_dbs", "_global_changes", "_metadata", "_nodes", "_replicator", "_users"].includes(name);
}

async function read(path) {
  const response = await fetch(new URL("../../" + path, location.href), {
    headers: {Accept: "application/json"}, cache: "no-store"
  });
  if (!response.ok) throw Object.assign(new Error(), {status: response.status});
  return response.json();
}

function list(names) {
  const ul = document.createElement("ul");
  for (const name of names.slice(0, pageSize)) {
    const li = document.createElement("li");
    li.append(link(name, route(catalog ? {db: name} : {db, doc: name})));
    ul.append(li);
  }
  results.append(ul);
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
  const name = input.value.trim();
  if (validDatabase(name)) location.assign(route({db: name}));
  else {
    input.setCustomValidity("Enter a valid database name, starting with a lowercase letter.");
    input.reportValidity();
  }
});
form.addEventListener("input", event => event.target.setCustomValidity(""));
const trail = document.querySelector("#trail");
trail.append(catalog ? "Workspace" : link("Databases", "?"));
if (!catalog && doc !== null) trail.append(" / ", link(db, route({db})));
title.textContent = catalog ? "Databases" : doc ?? db;
document.title = title.textContent + " · DoeDB";
document.querySelector("#section").textContent = catalog ? "Server directory" : doc === null ? "Documents" : "Document JSON";

function inspectDocument(record) {
  const select = document.querySelector("#field");
  const pre = document.createElement("pre");
  pre.id = "document-json";
  results.append(pre);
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
    pre.textContent = JSON.stringify(hasField ? {[key]: record[key]} : record, null, 2);
    statusLine.textContent = key !== null && !hasField
      ? "This field is unavailable. Showing the entire document."
      : "Revision " + record._rev;
  }

  select.addEventListener("change", () => {
    location.hash = select.selectedIndex === 0 ? "" : new URLSearchParams({field: select.value}).toString();
  });
  window.addEventListener("hashchange", showField);
  document.querySelector("#inspector").hidden = false;
  showField();
}

let signedIn = false;

async function load() {
  const identity = document.querySelector("#identity");
  try {
    const {userCtx} = await read("_session");
    signedIn = Boolean(userCtx.name);
    identity.textContent = signedIn ? "Signed in as " + userCtx.name : "Browsing as a guest";
  } catch {
    identity.textContent = "Session details unavailable";
  }
  if (!catalog && !validDatabase(db)) {
    statusLine.textContent = "Invalid database name.";
    return;
  }
  const query = new URLSearchParams({limit: String(pageSize + 1)});
  if (cursor !== null) query.set("startkey", JSON.stringify(cursor));
  try {
    if (catalog) {
      list(await read("_all_dbs?" + query));
    } else {
      const path = encodeURIComponent(db) + "/_all_docs?";
      if (doc === null) {
        const page = await read(path + query);
        list(page.rows.map(row => row.id));
      } else {
        const selection = new URLSearchParams({key: JSON.stringify(doc), include_docs: "true"});
        const {rows} = await read(path + selection);
        if (!rows[0]?.doc) throw Object.assign(new Error(), {status: 404});
        inspectDocument(rows[0].doc);
      }
    }
  } catch (error) {
    if ([401, 403].includes(error.status)) {
      statusLine.textContent = catalog
        ? "Directory access is restricted. Enter the name of a database you have access to."
        : "This session does not have access to this resource.";
      if (!signedIn) results.append(link("Sign in through the classic interface", "../#/login"));
    } else if (error.status === 404) {
      statusLine.textContent = doc === null ? "Database not found." : "Database or document not found.";
    } else {
      statusLine.textContent = "The server could not complete this request.";
      results.append(link("Try again", location.href));
    }
  }
}
load();
