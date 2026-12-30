"use strict";

const partition = new URLSearchParams(location.search).get("partition");

let suspendPartitionRevisions, suspendPartitionIndexes;
let partitionClosed = false;
const partitionReads = new Set();

function partitionProblem(name) {
  if (!name || name.startsWith("_") || name.includes(":")) return "Enter a nonempty partition ID without a leading underscore or a colon.";
  if (name === "." || name === ".." || /[\u0000-\u001f\u007f]/.test(name)) return "This partition ID cannot be safely addressed by this workspace.";
  return "";
}

function partitionPath() {
  return "../../" + encodeURIComponent(db) + "/_partition/" + encodeURIComponent(partition);
}

function queryPath(operation) {
  const base = partition === null ? "../../" + encodeURIComponent(db) : partitionPath();
  return base + "/" + operation;
}

function inPartition(id) {
  return typeof id === "string" && id.startsWith(partition + ":");
}

function openPartition(event) {
  event.preventDefault();
  const input = event.currentTarget.querySelector("input");
  input.setCustomValidity(partitionProblem(input.value));
  if (input.reportValidity()) location.assign(route({db, partition: input.value}));
}

function closePartition(message) {
  if (partitionClosed) return;
  partitionClosed = true;
  suspendPartitionIndexes?.();
  suspendPartitionRevisions?.();
  suspendPartitionRevisions = null;
  for (const controller of partitionReads) controller.abort();
  const notice = document.createElement("p");
  notice.setAttribute("role", "status");
  notice.textContent = message + " ";
  notice.append(link("Reload partition", location.href));
  const main = document.querySelector("main");
  main.hidden = true;
  clearDocumentList();
  for (const id of ["detail-results", "find-results", "view-results", "plan-results", "field"]) {
    document.getElementById(id).replaceChildren();
  }
  main.before(notice);
}

if (partition !== null && !accountState()) {
  const suspend = () => closePartition("The previous partition snapshot was cleared.");
  window.addEventListener("pagehide", suspend);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) suspend();
    // Account revalidation handles restoration and any edited text.
  });
}

// Keep native errors and exact response text. Only scoped reads have the
// additional caller checks; design discovery explicitly uses its database route.
async function queryResponse(url, options, validate) {
  if (partition === null) {
    const {response, value} = await workspaceRequest(url, options, undefined, undefined, validate);
    return {response, wire: value};
  }
  if (partitionClosed) throw new Error("Partition closed.");
  const c = new AbortController();
  const abort = () => c.abort();
  const upstream = options.signal;
  if (upstream?.aborted) throw new Error();
  upstream?.addEventListener("abort", abort, {once: true});
  workspaceRetired.signal.addEventListener("abort", abort);
  partitionReads.add(c);
  const timeout = setTimeout(abort, 20000);
  try {
    const {response, value} = await workspaceRequest(url, {...options, signal: c.signal}, undefined, undefined, validate);
    if (partitionClosed || c.signal.aborted) throw new Error("Read canceled.");
    return {response, wire: value};
  } finally {
    clearTimeout(timeout);
    upstream?.removeEventListener("abort", abort);
    workspaceRetired.signal.removeEventListener("abort", abort);
    partitionReads.delete(c);
  }
}

async function loadPartition(caller, verifyRoles) {
  if (partitionClosed) return;
  const scope = document.getElementById("partition-scope");
  scope.hidden = false;
  scope.querySelector("strong").textContent = "Partition · " + partition;
  scope.querySelector("a").href = route({db});
  const form = scope.querySelector("form");
  form.querySelector("input").value = partition;
  const problem = partitionProblem(partition);
  if (problem || (doc !== null && !inPartition(doc)) || (cursor !== null && !inPartition(cursor))) {
    statusLine.textContent = problem || "This document or page cursor belongs to a different partition.";
    return;
  }
  if (caller === undefined) {
    statusLine.textContent = "Could not verify the signed-in account. Sign in or reload to try again.";
    results.append(link("Reload partition", location.href));
    signin.hidden = false;
    return;
  }
  const root = partitionPath();
  async function readScope(path) {
    const {response, wire} = await queryResponse(path, {mode: "same-origin", credentials: "same-origin",
      cache: "no-store", redirect: "error", headers: {Accept: "application/json"}}, verifyRoles);
    if (!response.ok) throw Object.assign(new Error(), {status: response.status});
    return wire;
  }
  try {
    const info = parseUnambiguousJson(await readScope(root));
    if (info.partition !== partition || info.db_name !== db) throw new Error();
    const query = new URLSearchParams({limit: pageSize + 1});
    const first = cursor ?? doc ?? prefix;
    listBounds(query, first);
    const path = root + "/_all_docs?";
    const rows = documentRows(await readScope(path + query), pageSize + 1, first);
    const names = rows.map(rowId);
    if (!names.every(inPartition)) throw new Error();
    list(names);
    if (caller && doc === null) enablePageExport(rows, verifyRoles);
    if (names.length === 1) statusLine.textContent = "Showing 1 document.";
    if (!names.length && first === null) statusLine.textContent = "No live documents in this partition.";
    detail.hidden = false;
    if (doc !== null) {
      document.getElementById("detail-title").textContent = doc;
      const selection = new URLSearchParams({key: JSON.stringify(doc), include_docs: "true", limit: 1});
      const record = selectedDocument(await readScope(path + selection), doc);
      if (!record) detailStatus.textContent = "Document not found in this partition.";
      else {
        inspectDocument(record);
        if (caller) {
          suspendPartitionRevisions = enableRevisions(record, verifyRoles);
          if (editableId(doc) && !db.startsWith("_")) {
            scope.append(link("Open this document in the database workspace for copy options",
              "?" + new URLSearchParams({db, doc})));
          }
        }
      }
    }
    if (caller) {
      enableExplain(verifyRoles);
      suspendPartitionIndexes = enableIndexes(verifyRoles);
      document.getElementById("partition-query-limit").hidden = false;
      enableViews(verifyRoles);
      const scopeNote = document.querySelector("#view-scope");
      scopeNote.textContent = "Discovery reads database design documents. Runs use only partition-local views in the selected partition. ";
      scopeNote.append(link("Inspect designs in the database workspace", route({db})));
    }
  } catch (error) {
    if (partitionClosed) return;
    if (error.status === 401 || error.status === 403) {
      clearDocumentList();
      detail.hidden = true;
      document.getElementById("views").hidden = document.getElementById("explain").hidden = true;
      if (guest) signin.hidden = false;
    }
    statusLine.textContent = ({
      400: "The server rejected this partition request (HTTP 400). Check the ID and that the database is partitioned.",
      401: "Partition access requires authorization (HTTP 401).",
      403: "This session cannot read this partition (HTTP 403).",
      404: "Database or partition resource not found (HTTP 404)."
    })[error.status] || "Could not read this partition. Reload to try again.";
  }
}

for (const form of document.querySelectorAll(".partition-picker")) {
  form.addEventListener("submit", openPartition);
  form.addEventListener("input", event => event.target.setCustomValidity(""));
}
