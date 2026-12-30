"use strict";

// The design inspector already fetched exactly one authorized revision.
// Only names become route segments. Index function source stays inert.
function designSearchIndexes(record) {
  const design = protocolFields(record, k => ["indexes", "options"].includes(k));
  if (design.indexes === undefined) return {names: []};
  const entries = Object.entries(protocolFields(design.indexes));
  if (entries.length > 64) throw new Error();
  const options = design.options === undefined ? {} : protocolFields(design.options, k => k === "partitioned");
  if (options.partitioned !== undefined && typeof options.partitioned !== "boolean") throw new Error();
  const names = [];
  for (const [name, definition] of entries) {
    const fn = protocolFields(definition, k => k === "index").index;
    if (typeof fn === "string" && fn.startsWith("s") && fn.length > 1 &&
        name.length <= 256 && routableDatabase(name) && !/[\uD800-\uDFFF]/u.test(name)) names.push(name);
  }
  return {names, partitioned: options.partitioned};
}

function searchHits(wire, part) {
  const {total_rows: total, rows, bookmark, ...extra} = protocolFields(parseDocumentPage(wire));
  if (Object.keys(extra).length || typeof total !== "string" || !/^(0|[1-9]\d*)$/.test(total) ||
      !(bookmark === null || (typeof bookmark === "string" && bookmark.startsWith("s"))) ||
      !Array.isArray(rows) || rows.length > 25 || (total.length <= 2 && Number(total) < rows.length)) throw new Error();
  const seen = new Set();
  const hits = rows.map(row => {
    const {id, fields, order, ...other} = protocolFields(row);
    if (Object.keys(other).length || typeof id !== "string" || !id.startsWith("s") || id.length < 2 ||
        seen.has(id) || (part !== null && !id.slice(1).startsWith(part + ":")) ||
        !Array.isArray(order) || !fields || typeof fields !== "object" || Array.isArray(fields)) throw new Error();
    seen.add(id);
    return {id: id.slice(1), fields: formatDocument(fields, 0)};
  });
  return {hits, total};
}

function enableDesignSearch(verifyRoles, deny) {
  const el = id => document.getElementById("search-" + id);
  const panel = el("panel"), form = el("form"), picker = el("index"), scope = el("scope");
  const query = el("query"), partitionInput = el("partition"), run = el("run");
  const cancel = el("cancel"), status = el("status"), list = el("hits");
  let design, names = [], active;

  function stop() {
    active?.abort();
    active = null;
    run.removeAttribute("aria-disabled");
    cancel.hidden = true;
    list.replaceChildren();
    status.textContent = "";
  }
  function clear() {
    stop();
    panel.open = false;
    panel.hidden = true;
    el("note").hidden = true;
    el("note").textContent = el("target").textContent = "";
    design = undefined;
    names = [];
    picker.replaceChildren();
    query.value = partitionInput.value = "";
    scope.value = "";
  }
  function selected(record, target) {
    clear();
    let available;
    try { available = designSearchIndexes(record); } catch {
      el("note").textContent = "Full-text search is unavailable for this index inventory. The workbench supports up to 64 unambiguous definitions per design.";
      el("note").hidden = false;
      return;
    }
    if (!available.names.length) return;
    names = available.names;
    design = target.id.slice(8);
    el("target").textContent = target.id + " · " + target.rev;
    picker.add(new Option("Choose an index", ""));
    for (const name of names) picker.add(new Option(name, name));
    scope.value = available.partitioned === undefined ? "" : available.partitioned ? "partition" : "global";
    scope.disabled = available.partitioned !== undefined;
    el("partition-label").hidden = scope.value !== "partition";
    panel.hidden = false;
  }
  form.addEventListener("input", stop);
  scope.onchange = () => {
    stop();
    el("partition-label").hidden = scope.value !== "partition";
    partitionInput.value = "";
  };
  picker.onchange = stop;
  panel.addEventListener("toggle", () => {
    if (!panel.open) { stop(); query.value = partitionInput.value = ""; }
  });
  cancel.onclick = () => { stop(); status.textContent = "Search canceled."; run.focus(); };

  form.onsubmit = async event => {
    event.preventDefault();
    if (active || !panel.open || panel.hidden || partition !== null || !workspaceCurrent()) return;
    stop();
    const name = picker.value, part = scope.value === "partition" ? partitionInput.value : null;
    if (!names.includes(name) || !["global", "partition"].includes(scope.value) || !query.value.trim() ||
        new TextEncoder().encode(query.value).length > 4096 ||
        (part !== null && (partitionProblem(part) || new TextEncoder().encode(part).length > 512))) {
      status.textContent = "Choose an index and scope, enter a query (up to 4 KiB), and provide a valid ID for partition searches.";
      return;
    }
    const path = "../../" + encodeURIComponent(db) + "/_design/" + encodeURIComponent(design) +
      "/_search/" + encodeURIComponent(name);
    const body = {q: query.value, limit: 25, include_docs: false};
    if (part !== null) body.partition = part;
    const c = new AbortController();
    active = c;
    run.setAttribute("aria-disabled", "true");
    cancel.hidden = false;
    status.textContent = "Searching the current index…";
    const timer = setTimeout(() => c.abort(), 20000);
    try {
      const {response, value} = await workspaceRequest(path, {method: "POST", signal: c.signal,
        headers: {Accept: "application/json", "Content-Type": "application/json"}, body: JSON.stringify(body)},
      res => res.status === 200 && /^application\/json(?:;|$)/i.test(res.headers.get("Content-Type") || "") ?
        boundedJsonText(res) : res.body?.cancel(), undefined, verifyRoles);
      if (active !== c || !panel.open || !workspaceCurrent()) return;
      if (c.signal.aborted) throw new Error();
      if ([401, 403].includes(response.status)) { deny(response.status); return; }
      if (response.status !== 200) {
        const reason = {400: "Check the Lucene syntax and index scope.", 404: "The index or route is unavailable.",
          503: "The optional search service is unavailable."};
        status.textContent = "Search failed (HTTP " + response.status + "). " + (reason[response.status] || "No results were loaded.");
        return;
      }
      const {hits, total} = searchHits(value, part);
      const nodes = hits.map(hit => {
        const li = document.createElement("li"), id = document.createElement("code"), fields = document.createElement("pre");
        id.textContent = hit.id;
        fields.textContent = hit.fields;
        fields.tabIndex = 0;
        fields.setAttribute("aria-label", "Stored fields for " + hit.id);
        li.append(id, fields);
        return li;
      });
      list.replaceChildren(...nodes);
      status.textContent = hits.length + " shown · " + total + " matching hits reported · " +
        (part === null ? "Database-wide" : "Partition " + part);
    } catch {
      if (active === c) status.textContent = c.signal.aborted ? "Search timed out." :
        "Could not verify the search response within the 256 KiB limit. Try a narrower query.";
    } finally {
      clearTimeout(timer);
      if (active === c) { active = null; cancel.hidden = true; run.removeAttribute("aria-disabled"); }
    }
  };
  return {clear, selected};
}
