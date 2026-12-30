"use strict";

// Change only the top-level bookmark value. Keep selector spelling, including
// numeric literals, escapes, projections, and the requested index, untouched.
function withBookmark(source, query, bookmark) {
  const value = JSON.stringify(bookmark);
  if (!Object.hasOwn(query, "bookmark")) {
    const end = source.lastIndexOf("}");
    const comma = Object.keys(query).length ? "," : "";
    return source.slice(0, end) + comma + '"bookmark":' + value + source.slice(end);
  }
  let depth = 0;
  const tokens = /"(?:\\.|[^"\\])*"(\s*:)?|[[\]{}]/g;
  for (const match of source.matchAll(tokens)) {
    const token = match[0];
    if (token === "{" || token === "[") depth++;
    else if (token === "}" || token === "]") depth--;
    else if (depth === 1 && match[1] && JSON.parse(token.slice(0, -match[1].length)) === "bookmark") {
      const start = match.index + token.length;
      const previous = /^(\s*)(?:"(?:\\.|[^"\\])*"|null)/.exec(source.slice(start));
      if (!previous) break;
      return source.slice(0, start) + previous[1] + value + source.slice(start + previous[0].length);
    }
  }
  throw new Error("Invalid bookmark");
}

function showMatches(output, docs) {
  const list = document.createElement("ol");
  for (const record of docs) {
    const item = document.createElement("li");
    const ids = Object.entries(record).filter(([key]) => originalKey(key) === "_id");
    const id = ids.length === 1 && typeof ids[0][1] === "string" && ids[0][1].startsWith("s")
      ? ids[0][1].slice(1) : null;
    if (id && (partition === null || inPartition(id))) item.append(link(id, route({db, doc: id})));
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    pre.textContent = formatDocument(record);
    item.append(pre);
    list.append(item);
  }
  output.append(list);
}

function showExecutionStats(output, stats, count) {
  const section = document.createElement("section"), heading = document.createElement("h2");
  section.className = "execution-stats";
  heading.textContent = "Execution statistics";
  section.append(heading);
  const note = document.createElement("p");
  section.append(note);
  output.append(section);
  if (stats === undefined) {
    note.textContent = "The server did not report statistics for this page.";
    return;
  }
  const labels = {
    total_keys_examined: "Index keys examined", total_docs_examined: "Documents examined",
    total_quorum_docs_examined: "Quorum documents examined", results_returned: "Results returned",
    execution_time_ms: "Server execution time (ms)"
  };
  try {
    const fields = protocolFields(stats);
    const keys = Object.keys(fields);
    if (!keys.length || keys.some(key => !Object.hasOwn(labels, key))) throw new Error();
    const list = document.createElement("dl");
    for (const [key, label] of Object.entries(labels)) {
      const token = fields[key];
      if (token !== undefined) {
        const syntax = key === "execution_time_ms" ? /^(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/ : /^(?:0|[1-9]\d*)$/;
        if (typeof token !== "string" || !syntax.test(token) ||
            (key === "results_returned" && token !== String(count))) throw new Error();
      }
      const pair = document.createElement("div");
      const term = document.createElement("dt"), value = document.createElement("dd");
      term.textContent = label;
      value.textContent = token ?? "Not reported";
      pair.append(term, value);
      list.append(pair);
    }
    note.textContent = "Measured by the server for this Find page. Server time excludes the browser round trip.";
    section.append(list);
  } catch {
    note.textContent = "The server returned an unreadable or unsupported statistics object for this page.";
  }
}

function showQueryError(status, output, code, wire) {
  if ([401, 403].includes(code)) {
    status.textContent = "This session cannot query this database (HTTP " + code + ").";
    return;
  }
  status.textContent = "Query failed (HTTP " + code + ").";
  try {
    const {error, reason} = JSON.parse(wire);
    status.textContent += " " + [error, reason].filter(part => typeof part === "string").join(" — ");
    const details = document.createElement("details");
    const label = document.createElement("summary");
    label.textContent = "Server error JSON";
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    pre.textContent = wire;
    details.append(label, pre);
    output.append(details);
  } catch { /* Non-JSON responses still show the HTTP status. */ }
}

function enableFind(panel, editor, verifyRoles) {
  const run = document.querySelector("#run-query");
  const more = document.querySelector("#more-matches");
  const status = document.querySelector("#find-status");
  const output = document.querySelector("#find-results");
  let pending;
  let source;
  let bookmark;
  let page;
  const seen = new Set();

  function reset() {
    pending?.abort();
    pending = null;
    source = null;
    bookmark = null;
    page = 0;
    seen.clear();
    more.hidden = true;
    run.textContent = "Run query";
    run.removeAttribute("aria-disabled");
    more.removeAttribute("aria-disabled");
    output.replaceChildren();
    status.textContent = "";
  }
  editor.addEventListener("input", reset);
  panel.addEventListener("toggle", () => { if (!panel.open) reset(); });
  onWorkspaceExit(reset);
  document.addEventListener("visibilitychange", () => { if (document.hidden) reset(); });

  async function execute(next) {
    if (pending) return;
    if (!next) {
      reset();
      source = editor.value;
    } else if (!bookmark || editor.value !== source) {
      reset();
      return;
    }
    let query, body;
    try {
      query = JSON.parse(source);
      if (!query || typeof query !== "object" || Array.isArray(query)) throw new Error();
      if (partition !== null) {
        const limits = Object.entries(parseDocumentPage(source)).filter(([key]) => originalKey(key) === "limit");
        const token = limits.length === 1 ? limits[0][1] : null;
        if (typeof token !== "string" || !/^(?:[1-9]|[1-4][0-9]|50)$/.test(token)) {
          status.textContent = "Include one integer limit from 1 to 50 to run a partition query.";
          editor.focus();
          return;
        }
      }
      // Multiple top-level bookmarks would make the continuation ambiguous.
      if (Object.hasOwn(query, "bookmark") &&
          Object.keys(parseDocumentPage(source)).filter(key => originalKey(key) === "bookmark").length > 1) {
        status.textContent = "Use only one top-level bookmark.";
        editor.focus();
        return;
      }
      if (Object.hasOwn(query, "execution_stats") &&
          Object.keys(parseDocumentPage(source)).filter(key => originalKey(key) === "execution_stats").length > 1) {
        status.textContent = "Use only one top-level execution_stats option.";
        editor.focus();
        return;
      }
      body = next ? withBookmark(source, query, bookmark) : source;
    } catch {
      status.textContent = "Enter a valid Mango JSON object.";
      editor.focus();
      return;
    }
    const controller = new AbortController();
    pending = controller;
    run.setAttribute("aria-disabled", "true");
    more.setAttribute("aria-disabled", "true");
    output.replaceChildren();
    status.textContent = "Reading matches…";
    try {
      const {response, wire} = await queryResponse(queryPath("_find"), {
        method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
        cache: "no-store", headers: {"Content-Type": "application/json", Accept: "application/json"},
        body, signal: controller.signal
      }, verifyRoles);
      if (pending !== controller) return;
      if (!response.ok) {
        reset();
        showQueryError(status, output, response.status, wire);
        if (next) run.focus();
        return;
      }
      const {docs, warning, execution_stats: stats, bookmark: token} = protocolFields(parseDocumentPage(wire));
      const stringToken = value => typeof value === "string" && value.startsWith("s");
      if (!Array.isArray(docs) || !docs.every(item => item && typeof item === "object" && !Array.isArray(item)) ||
          (warning !== undefined && !stringToken(warning)) ||
          (token !== undefined && token !== null && !stringToken(token))) throw new Error();
      output.replaceChildren();
      if (query.execution_stats === true) showExecutionStats(output, stats, docs.length);
      showMatches(output, docs);
      page++;
      if (!Object.hasOwn(query, "bookmark")) run.textContent = "Restart query";
      status.textContent = "Page " + page + " · " + docs.length + (docs.length === 1 ? " match." : " matches.");
      if (typeof warning === "string" && warning.startsWith("s")) {
        const note = document.createElement("p");
        note.textContent = warning.slice(1);
        output.prepend(note);
      }
      if (!next && typeof query.bookmark === "string") seen.add(query.bookmark);
      bookmark = typeof token === "string" && token.startsWith("s") ? token.slice(1) : null;
      const finished = !docs.length || !bookmark || seen.has(bookmark) || docs.length < query.limit;
      more.hidden = finished || Boolean(query.skip);
      if (next && more.hidden) run.focus();
      if (query.skip && !finished) status.textContent += " Remove skip to page with bookmarks.";
      if (!more.hidden) seen.add(bookmark);
    } catch {
      if (pending !== controller) return;
      reset();
      if (next) run.focus();
      status.textContent = "Could not read query results. Run the query again to start a fresh page.";
    } finally {
      if (pending === controller) {
        pending = null;
        run.removeAttribute("aria-disabled");
        more.removeAttribute("aria-disabled");
      }
    }
  }
  run.addEventListener("click", () => execute(false));
  more.addEventListener("click", () => execute(true));
}
