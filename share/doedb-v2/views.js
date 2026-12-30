"use strict";

function enableViews(verifyRoles) {
  const get = id => document.getElementById(id);
  const panel = get("views");
  const controls = get("view-controls");
  const picker = get("named-view");
  const mode = get("view-mode");
  const key = get("view-key");
  const filter = get("view-filter"), direction = get("view-direction");
  const startKey = get("view-start"), endKey = get("view-end"), includeEnd = get("view-include-end");
  const cancel = get("cancel-view");
  const more = get("next-designs");
  const status = get("view-status");
  const output = get("view-results");
  const root = "../../" + encodeURIComponent(db) + "/";
  const designLimit = 30;
  const rowLimit = 50;
  let choices = [];
  let nextId;
  let pending;
  panel.hidden = false;

  if (partition === null) {
    const openTarget = enableViewEditor(clearChoices);
    get("edit-selected-view").hidden = false;
    get("edit-selected-view").onclick = () => {
      const choice = choices[picker.selectedIndex];
      if (choice) openTarget(choice.name, choice.view);
    };
  }

  function setBusy(busy) {
    output.setAttribute("aria-busy", String(busy));
    cancel.hidden = !busy;
    for (const button of [get("discover-views"), more, get("run-view")]) {
      if (busy) button.setAttribute("aria-disabled", "true");
      else button.removeAttribute("aria-disabled");
    }
  }
  function clearResult() {
    pending?.abort();
    pending = null;
    setBusy(false);
    status.textContent = "";
    output.replaceChildren();
  }
  function clearChoices() {
    clearResult();
    if (controls.contains(document.activeElement) || document.activeElement === more) get("discover-views").focus();
    choices = [];
    nextId = null;
    picker.replaceChildren();
    controls.hidden = true;
    more.hidden = true;
  }
  function selectView() {
    clearResult();
    mode.replaceChildren(new Option("Map rows", "map"));
    if (choices[picker.selectedIndex]?.reduce) {
      mode.add(new Option("Reduce total", "total"));
      mode.add(new Option("Reduce by key", "group"));
    }
  }
  function discovered(wire, start) {
    const rows = documentRows(wire, designLimit + 1, start);
    for (const [index, row] of rows.entries()) {
      const id = rowId(row);
      if (!id.startsWith("_design/")) throw new Error();
      liveRowDocument(row, id);
      if (index === designLimit) break;
      const design = protocolFields(row.doc, key => ["language", "options", "views"].includes(key));
      if (design.language === "squery") continue;
      const options = design.options && protocolFields(design.options, key => key === "partitioned");
      if (partition !== null && options?.partitioned === false) continue;
      const name = id.slice("_design/".length);
      if (!routableDatabase(name)) continue;
      for (const [view, definition] of Object.entries(design.views ? protocolFields(design.views) : {})) {
        if (view === "lib" || !routableDatabase(view)) continue;
        if (!definition || typeof definition !== "object" || Array.isArray(definition)) continue;
        const fields = protocolFields(definition, key => key === "map" || key === "reduce");
        if (typeof fields.map !== "string" || !fields.map.startsWith("s")) continue;
        // An omitted option inherits the database setting.
        const suffix = options?.partitioned === true ? " (partition required)" : "";
        picker.add(new Option(id + " · " + view + suffix, String(choices.length)));
        choices.push({name, view, reduce: typeof fields.reduce === "string" && fields.reduce.startsWith("s")});
      }
    }
    nextId = rows[designLimit] ? rowId(rows[designLimit]) : null;
    more.hidden = !nextId;
    controls.hidden = choices.length === 0;
    selectView();
    status.textContent = choices.length ? choices.length + (choices.length === 1 ? " named view" : " named views") + " on this page." : "No named views on this page.";
    if (nextId) status.textContent += " More design documents are available.";
  }
  function renderRows(wire, reduce) {
    const rows = responseRows(wire);
    if (rows.length > rowLimit) throw new Error();
    let errors = 0;
    const list = document.createElement("ol");
    for (const row of rows) {
      const item = document.createElement("li");
      const fields = protocolFields(row);
      if (fields.key === undefined) throw new Error();
      if (fields.error !== undefined) {
        if (fields.value !== undefined || fields.id !== undefined || typeof fields.error !== "string" ||
            !fields.error.startsWith("s") || fields.error.length < 2) throw new Error();
        errors++;
      } else {
        if (fields.value === undefined || (reduce && fields.id !== undefined)) throw new Error();
        if (!reduce) {
          const id = rowId(fields);
          if (partition !== null && !inPartition(id)) throw new Error();
          item.append(link(id, route({db, doc: id})));
        }
      }
      const pre = document.createElement("pre");
      pre.tabIndex = 0;
      pre.textContent = formatDocument(row);
      item.append(pre);
      list.append(item);
    }
    const raw = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "Raw view response";
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    pre.textContent = wire;
    raw.append(summary, pre);
    output.append(list, raw);
    status.textContent = rows.length + (rows.length === 1 ? " row returned." : " rows returned.");
    if (errors) status.textContent += " Server-reported row errors: " + errors + ".";
    if (rows.length === rowLimit) status.textContent += " Display limit reached. More rows may match. Use a key or range to narrow the result.";
  }
  async function loadView(path, params, discover) {
    if (pending) return;
    const controller = new AbortController();
    pending = controller;
    setBusy(true);
    output.replaceChildren();
    status.textContent = discover ? "Reading design documents…" : "Reading view rows…";
    const source = discover ? (params.has("startkey") ? more : get("discover-views")) : get("run-view");
    cancel.onclick = () => {
      (source.hidden ? get("discover-views") : source).focus();
      clearResult();
      status.textContent = "Read canceled.";
    };
    try {
      const url = new URL(discover ? root + path : queryPath(path), location.href);
      url.search = params.toString();
      const {response, wire} = await queryResponse(url, {mode: "same-origin", credentials: "same-origin", redirect: "error",
        headers: {Accept: "application/json"}, cache: "no-store", signal: controller.signal}, verifyRoles);
      if (pending !== controller || controller.signal.aborted || !workspaceCurrent()) return;
      if ([401, 403].includes(response.status)) {
        clearChoices();
        resetKeys();
        status.textContent = "This session cannot " + (discover ? "discover" : "run") + " views here (HTTP " + response.status + ").";
      } else if (!response.ok) {
        showQueryError(status, output, response.status, wire);
      } else if (discover) discovered(wire, params.has("startkey") ? JSON.parse(params.get("startkey")) : null);
      else renderRows(wire, params.get("reduce") === "true");
    } catch {
      if (pending === controller) {
        if (discover) clearChoices();
        status.textContent = "Could not read the view response. Try again.";
      }
    } finally {
      if (pending === controller) {
        pending = null;
        setBusy(false);
      }
    }
  }
  function discover(start) {
    if (pending) return;
    clearChoices();
    const params = new URLSearchParams({include_docs: "true", limit: String(designLimit + 1)});
    if (start) params.set("startkey", JSON.stringify(start));
    loadView("_design_docs", params, true);
  }
  get("discover-views").onclick = () => discover(null);
  more.onclick = () => discover(nextId);
  picker.onchange = selectView;
  mode.onchange = clearResult;
  const blankKey = value => /^[ \t\r\n]*$/.test(value); // JSON whitespace only
  function showFilter() {
    get("view-exact").hidden = filter.value === "range";
    get("view-range").hidden = filter.value !== "range";
    includeEnd.disabled = blankKey(endKey.value);
  }
  function resetKeys() {
    for (const field of [key, startKey, endKey]) field.value = "";
    filter.value = "exact";
    direction.value = "asc";
    includeEnd.checked = true;
    showFilter();
  }
  filter.onchange = () => { clearResult(); showFilter(); };
  direction.onchange = includeEnd.onchange = clearResult;
  for (const field of [key, startKey, endKey]) field.oninput = () => { clearResult(); showFilter(); };
  get("run-view").onclick = () => {
    const choice = choices[picker.selectedIndex];
    if (!choice || pending) return;
    clearResult();
    const params = new URLSearchParams({limit: String(rowLimit), reduce: String(mode.value !== "map")});
    if (mode.value === "group") params.set("group", "true");
    const range = filter.value === "range";
    if (direction.value === "desc") params.set("descending", "true");
    for (const [param, input] of range ? [["startkey", startKey], ["endkey", endKey]] : [["key", key]]) {
      if (blankKey(input.value)) continue;
      try { JSON.parse(input.value); } catch {
        status.textContent = "Enter a valid JSON key or leave it empty.";
        input.focus();
        return;
      }
      params.set(param, input.value);
    }
    if (params.has("endkey") && !includeEnd.checked) params.set("inclusive_end", "false");
    loadView("_design/" + encodeURIComponent(choice.name) + "/_view/" + encodeURIComponent(choice.view), params, false);
  };
  panel.addEventListener("toggle", () => { if (!panel.open) clearChoices(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) clearChoices(); });
  onWorkspaceExit(() => {
    clearChoices();
    resetKeys();
    panel.open = false;
  });
}
