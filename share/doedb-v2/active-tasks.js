"use strict";

function enableActiveTasks(verifyRoles) {
  const panel = document.getElementById("active-tasks");
  const refresh = document.getElementById("tasks-refresh"), cancel = document.getElementById("tasks-cancel");
  const status = document.getElementById("tasks-status"), results = document.getElementById("tasks-results");
  const groups = new Map([
    ["indexer", "View indexing"], ["search_indexer", "Search indexing"],
    ["database_compaction", "Database compaction"], ["view_compaction", "View compaction"],
    ["replication", "Replication"], ["other", "Other tasks"]
  ]);
  const phases = new Map([["document_copy", "Copying documents"], ["docid_sort", "Sorting document IDs"],
    ["docid_copy", "Copying document IDs"]]);
  let pending;

  function reset() {
    pending?.abort();
    pending = null;
    cancel.hidden = true;
    refresh.removeAttribute("aria-disabled");
    results.replaceChildren();
    status.textContent = "";
  }
  function close() { reset(); panel.open = false; }
  panel.hidden = false;
  panel.ontoggle = () => { if (!panel.open) reset(); };
  cancel.onclick = () => { refresh.focus(); reset(); status.textContent = "Read canceled."; };
  onWorkspaceExit(close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  window.addEventListener("pageshow", event => { if (event.persisted) close(); });

  function text(token, pattern) {
    if (typeof token !== "string" || !token.startsWith("s") || token.length > 257) throw new Error();
    const value = token.slice(1);
    if (value.match(pattern)?.[0] !== value) throw new Error();
    return value;
  }
  function integer(token) {
    if (typeof token !== "string" || !/^(?:0|[1-9][0-9]{0,63})$/.test(token)) throw new Error();
    return token;
  }
  function summarize(task) {
    const fields = protocolFields(task);
    const type = text(fields.type, /^[a-z][a-z0-9_]{0,63}$/);
    const node = text(fields.node, /^[a-z0-9_-]+@[a-z0-9]+(?:[.-][a-z0-9]+)*$/i);
    if (type === "replication" || !groups.has(type) || type === "other") {
      return {type: type === "replication" ? type : "other"};
    }
    // The bundled indexers and compactors report a logical name or a physical shard.
    const database = text(fields.database, /^[a-z0-9_$()+-]+(?:[./][a-z0-9_$()+-]+)*$/);
    const details = [["Database or shard", database], ["Node", node]];
    if (type !== "database_compaction") {
      details.push(["Design document", text(fields.design_document,
        /^(?:_design\/[A-Za-z0-9_$()+-]+(?:[./][A-Za-z0-9_$()+-]+)*|[0-9a-f]{32})$/)]);
    }
    if (type === "database_compaction" && fields.phase !== undefined) {
      const phase = phases.get(text(fields.phase, /^[a-z_]+$/));
      if (!phase) throw new Error();
      details.push(["Phase", phase]);
    }
    if (fields.progress !== undefined) {
      const progress = integer(fields.progress);
      if (progress.length > 2 && progress !== "100") throw new Error();
      details.push(["Progress", progress + "%"]);
    }
    for (const [key, label] of [["changes_done", "Changes done"], ["total_changes", "Total changes"]]) {
      if (fields[key] !== undefined) details.push([label, integer(fields[key])]);
    }
    return {type, details};
  }

  async function consume(response) {
    if (response.status !== 200) { await response.body?.cancel(); return; }
    const media = response.headers.get("Content-Type") || "";
    const length = response.headers.get("Content-Length");
    if (!/^(application\/json|text\/plain)(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i.test(media) ||
        (length !== null && (!/^[0-9]+$/.test(length) || Number(length) > 256 * 1024))) {
      await response.body?.cancel();
      throw new Error();
    }
    const rows = parseDocumentPage(await boundedJsonText(response));
    if (!Array.isArray(rows) || rows.length > 200 || !uniqueMembers(rows)) throw new Error();
    return rows.map(summarize);
  }
  function render(rows) {
    const fragment = document.createDocumentFragment();
    for (const [type, title] of groups) {
      const matches = rows.filter(row => row.type === type);
      if (!matches.length) continue;
      const heading = document.createElement("h2");
      heading.textContent = title + " · " + matches.length;
      fragment.append(heading);
      if (!matches[0].details) continue;
      const list = document.createElement("ul");
      for (const {details} of matches) {
        const item = document.createElement("li"), labels = document.createElement("dl");
        for (const [label, value] of details) {
          const pair = document.createElement("div"), dt = document.createElement("dt"), dd = document.createElement("dd");
          dt.textContent = label;
          dd.textContent = value;
          pair.append(dt, dd);
          labels.append(pair);
        }
        item.append(labels);
        list.append(item);
      }
      fragment.append(list);
    }
    results.replaceChildren(fragment);
  }

  refresh.onclick = async () => {
    if (pending || !panel.open || !workspaceCurrent()) return;
    const controller = new AbortController(), generation = workspaceGeneration;
    pending = controller;
    const current = () => pending === controller && panel.open && workspaceCurrent(generation);
    results.replaceChildren();
    refresh.setAttribute("aria-disabled", "true");
    cancel.hidden = false;
    status.textContent = "Reading active tasks…";
    const timer = setTimeout(() => controller.abort(), 12000);
    try {
      const {response, value} = await workspaceRequest("../../_active_tasks",
        {headers: {Accept: "application/json"}, signal: controller.signal}, consume, undefined, verifyRoles);
      if (!current()) return;
      if (controller.signal.aborted) throw new Error();
      if ([401, 403].includes(response.status)) {
        status.textContent = "The server denied this task read (HTTP " + response.status + ").";
        return;
      }
      if (response.status !== 200) throw new Error();
      render(value);
      const time = new Date().toLocaleTimeString();
      status.textContent = value.length ? "Snapshot read at " + time + " · " + value.length +
        (value.length === 1 ? " task." : " tasks.") : "No active tasks reported by responding nodes at " + time + ".";
    } catch {
      if (current()) status.textContent = "Could not verify the task snapshot. Refresh or open active tasks in classic.";
    } finally {
      clearTimeout(timer);
      if (pending === controller) {
        if (document.activeElement === cancel) refresh.focus();
        pending = null;
        cancel.hidden = true;
        refresh.removeAttribute("aria-disabled");
      }
    }
  };
}
