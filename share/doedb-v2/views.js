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
  const maxOffset = 950;
  const pages = get("view-pages"), previous = get("previous-view-page"), next = get("next-view-page");
  let page;
  let choices = [];
  let nextId;
  let pending;
  panel.hidden = false;

  let clearDesigns;
  if (partition === null) {
    const openTarget = enableViewEditor(() => { clearChoices(); clearDesigns(); }, verifyRoles);
    const workbench = enableDesigns(verifyRoles, clearChoices, openTarget);
    clearDesigns = workbench.clear;
    get("inspect-view-design").hidden = false;
    get("inspect-view-design").onclick = () => {
      const choice = choices[picker.selectedIndex];
      if (choice) workbench.open({id: "_design/" + choice.name, rev: choice.rev});
    };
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
  function updatePages() {
    const visible = page && (page.offset > 0 || page.more);
    if (!visible && pages.contains(document.activeElement)) get("run-view").focus();
    pages.hidden = !visible;
    previous.setAttribute("aria-disabled", String(!!pending || !page || page.offset === 0));
    next.setAttribute("aria-disabled", String(!!pending || !page?.more || page.offset >= maxOffset));
  }
  function clearResult() {
    pending?.abort();
    pending = null;
    page = null;
    updatePages();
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
        choices.push({name, view, rev: protocolFields(row.value).rev.slice(1), reduce: typeof fields.reduce === "string" && fields.reduce.startsWith("s")});
      }
    }
    nextId = rows[designLimit] ? rowId(rows[designLimit]) : null;
    more.hidden = !nextId;
    controls.hidden = choices.length === 0;
    selectView();
    status.textContent = choices.length ? choices.length + (choices.length === 1 ? " named view" : " named views") + " on this page." : "No named views on this page.";
    if (nextId) status.textContent += " More design documents are available.";
  }
  function renderRows(wire, reduce, total, offset) {
    const rows = responseRows(wire);
    if (rows.length > (total ? 1 : rowLimit + 1)) throw new Error();
    let errors = 0;
    const list = document.createElement("ol");
    list.start = offset + 1;
    for (const [index, row] of rows.entries()) {
      const item = document.createElement("li");
      const fields = protocolFields(row);
      if (fields.key === undefined) throw new Error();
      if (fields.error !== undefined) {
        if (fields.value !== undefined || fields.id !== undefined || typeof fields.error !== "string" ||
            !fields.error.startsWith("s") || fields.error.length < 2) throw new Error();
        if (index < rowLimit) errors++;
      } else {
        if (fields.value === undefined || (reduce && fields.id !== undefined)) throw new Error();
        if (!reduce) {
          const id = rowId(fields);
          if (partition !== null && !inPartition(id)) throw new Error();
          item.append(link(id, route({db, doc: id})));
        }
      }
      if (index === rowLimit) continue; // Validate the lookahead before offering navigation.
      const pre = document.createElement("pre");
      pre.tabIndex = 0;
      pre.textContent = formatDocument(row);
      item.append(pre);
      list.append(item);
    }
    const raw = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = rows.length > rowLimit ? "Raw view response (includes one lookahead row)" : "Raw view response";
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    pre.textContent = wire;
    raw.append(summary, pre);
    output.append(list, raw);
    const count = Math.min(rows.length, rowLimit);
    const moreRows = rows.length > rowLimit;
    status.textContent = count + (count === 1 ? " row returned." : " rows returned.");
    if (!total && (offset || moreRows)) status.textContent = "Page " + (1 + offset / rowLimit) + " · " + count + " rows shown.";
    if (errors) status.textContent += " Server-reported row errors: " + errors + ".";
    if (moreRows && offset === maxOffset) status.textContent += " The 1,000-row browsing limit is reached. Narrow the key range to continue.";
    return moreRows;
  }
  async function loadView(path, params, discover, offset = 0) {
    if (pending) return;
    const controller = new AbortController();
    pending = controller;
    updatePages();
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
      const query = new URLSearchParams(params);
      const reduce = query.get("reduce") === "true";
      const total = reduce && !query.has("group");
      if (!discover) {
        query.set("limit", String(total ? 1 : rowLimit + 1));
        if (!total) query.set("skip", String(offset));
      }
      url.search = query.toString();
      const {response, wire} = await queryResponse(url, {mode: "same-origin", credentials: "same-origin", redirect: "error",
        headers: {Accept: "application/json"}, cache: "no-store", signal: controller.signal}, verifyRoles);
      if (pending !== controller || controller.signal.aborted || !workspaceCurrent() || !panel.open || document.hidden) return;
      if ([401, 403].includes(response.status)) {
        clearChoices();
        clearDesigns?.();
        resetKeys();
        status.textContent = "This session cannot " + (discover ? "discover" : "run") + " views here (HTTP " + response.status + ").";
      } else if (!response.ok) {
        page = null;
        showQueryError(status, output, response.status, wire);
      } else if (discover) discovered(wire, params.has("startkey") ? JSON.parse(params.get("startkey")) : null);
      else {
        const more = renderRows(wire, reduce, total, offset);
        page = total ? null : {path, params: params.toString(), offset, more};
      }
    } catch {
      if (pending === controller) {
        page = null;
        if (discover) clearChoices();
        status.textContent = "Could not read the view response. Try again.";
      }
    } finally {
      if (pending === controller) {
        pending = null;
        setBusy(false);
        updatePages();
      }
    }
  }
  function movePage(step) {
    if (!page || pending || (step > 0 && !page.more)) return;
    const offset = page.offset + step * rowLimit;
    if (offset >= 0 && offset <= maxOffset) loadView(page.path, page.params, false, offset);
  }
  previous.onclick = () => movePage(-1);
  next.onclick = () => movePage(1);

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
    const params = new URLSearchParams({reduce: String(mode.value !== "map")});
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
