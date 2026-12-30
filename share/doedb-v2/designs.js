"use strict";

function enableDesigns(verifyRoles, clearViews, openTarget) {
  const el = id => document.getElementById("design-" + id);
  const panel = document.getElementById("designs");
  const root = "../../" + encodeURIComponent(db) + "/";
  const pageSize = 20, fieldLimit = 64;
  const picker = el("choice"), field = el("field"), member = el("member"), status = el("status");
  let active, next, entries = [], fields = [], members = [];
  let inspected;
  const search = enableDesignSearch(verifyRoles, code => {
    clear();
    clearViews();
    status.textContent = "Search access denied (HTTP " + code + "). The previous design was cleared.";
  });
  panel.hidden = false;

  function clearBody() {
    search.clear();
    inspected = null;
    el("edit-reducer").hidden = true;
    el("edit-reducer").onclick = null;
    fields = []; members = [];
    el("body").hidden = true;
    el("wire").open = false;
    for (const id of ["title", "revision", "raw", "definition", "note", "field", "member"]) el(id).replaceChildren();
    el("members").hidden = true;
  }
  function cancel() {
    active?.abort();
    active = null;
    el("cancel").hidden = true;
    clearBody();
    status.textContent = "";
  }
  function clear() {
    cancel();
    entries = [];
    next = null;
    picker.replaceChildren();
    el("choices").hidden = el("next").hidden = true;
  }
  function labeledEntries(object, select) {
    select.replaceChildren();
    const items = Object.entries(object);
    const counts = new Map();
    for (const [key] of items.slice(0, fieldLimit)) {
      const name = originalKey(key), count = (counts.get(name) || 0) + 1;
      counts.set(name, count);
      select.add(new Option((name || '""') + (count > 1 ? " (occurrence " + count + ")" : "")));
    }
    return items;
  }
  function renderValue(value, label) {
    const heading = document.createElement("h4");
    const string = typeof value === "string" && value.startsWith("s");
    heading.textContent = label + (string ? " · string" : " · JSON");
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    try {
      pre.textContent = string ? value.slice(1) : formatDocument(value, 0);
    } catch { pre.textContent = "Use Raw revision JSON for this deeply nested value."; }
    el("definition").append(heading, pre);
  }
  function renderMember() {
    el("edit-reducer").hidden = true;
    el("edit-reducer").onclick = null;
    el("definition").replaceChildren();
    const [key, value] = fields[field.selectedIndex];
    const selected = members[member.selectedIndex];
    if (!selected) return renderValue(value, originalKey(key));
    const [subkey, definition] = selected;
    if (originalKey(key) === "views" && originalKey(subkey) !== "lib" && definition &&
        typeof definition === "object" && !Array.isArray(definition)) {
      const name = originalKey(subkey);
      const reducer = firstMember(definition, "reduce");
      if (inspected && typeof reducer === "string" && reducer.startsWith("s") && customReducerSource(reducer.slice(1)) &&
          name.length <= 256 && routableDatabase(name) && inspected.id.slice(8).length <= 256) {
        try {
          viewDesign(inspected.wire, inspected.id.slice(8), name, true);
          el("edit-reducer").hidden = false;
          el("edit-reducer").onclick = () => openTarget(inspected.id.slice(8), name, inspected.rev);
        } catch { /* Unsupported or conflicted designs stay readable. */ }
      }
      const parts = Object.entries(definition);
      if (parts.length && parts.length <= 8) {
        for (const [part, data] of parts) renderValue(data, originalKey(part));
        return;
      }
    }
    renderValue(definition, originalKey(subkey));
  }
  function renderField() {
    if (field.selectedIndex < 0) return;
    const value = fields[field.selectedIndex][1];
    members = labeledEntries(value && typeof value === "object" && !Array.isArray(value) ? value : {}, member);
    el("members").hidden = !members.length;
    el("note").textContent = fields.length > fieldLimit || members.length > fieldLimit ?
      "Selectors show the first 64 entries at each level. Raw revision JSON contains every entry." : "";
    renderMember();
  }
  field.onchange = renderField;
  member.onchange = renderMember;

  function inspect(wire, target) {
    const record = parseDocumentPage(wire);
    const meta = documentMetadata(record, target.id);
    if (meta._rev !== "s" + target.rev || (meta._deleted !== undefined && meta._deleted !== false)) throw new Error();
    for (const group of [meta._conflicts, meta._deleted_conflicts]) {
      if (group !== undefined && !(Array.isArray(group) && group.every(token =>
        typeof token === "string" && token.startsWith("s") && nativeRevision(token.slice(1))))) throw new Error();
    }
    inspected = {...target, wire};
    search.selected(record, target);
    fields = labeledEntries(record, field);
    const preferred = fields.slice(0, fieldLimit).findIndex(([key]) => !originalKey(key).startsWith("_"));
    field.selectedIndex = Math.max(0, preferred);
    el("title").textContent = target.id;
    const languages = fields.filter(([key]) => originalKey(key) === "language").map(([, v]) => v);
    const language = languages.length === 1 && typeof languages[0] === "string" && languages[0].startsWith("s") ?
      " · Language: " + languages[0].slice(1) : "";
    el("revision").textContent = "Revision " + target.rev + language;
    el("raw").textContent = wire;
    renderField();
    el("body").hidden = false;
    status.textContent = "Selected revision loaded. Newer revisions may exist.";
  }
  function list(wire, start) {
    const rows = documentRows(wire, pageSize + 1, start);
    const targets = rows.map(row => {
      const id = rowId(row), rev = protocolFields(row.value).rev.slice(1);
      if (!id.startsWith("_design/") || id.length <= 8 || row.doc !== undefined || revisionPosition(rev) < 1n) throw new Error();
      return {id, rev};
    });
    next = targets[pageSize]?.id;
    entries = targets.slice(0, pageSize);
    for (const {id, rev} of entries) picker.add(new Option(id + " · " + rev));
    el("choices").hidden = !entries.length;
    el("next").hidden = !next;
    status.textContent = entries.length ? entries.length + " on this page." +
      (next ? " More designs are available." : "") : "No design documents on this page.";
  }
  async function read(target, start) {
    if (!workspaceCurrent() || !panel.open || panel.hidden || partition !== null) return;
    if (target) cancel(); else clear();
    let path;
    if (target) {
      const name = target.id.slice(8);
      if (!routableDatabase(name)) { status.textContent = "This design name cannot be addressed safely here."; return; }
      path = "_design/" + encodeURIComponent(name) + "?" + new URLSearchParams({
        rev: target.rev, conflicts: "true", deleted_conflicts: "true"
      });
    } else {
      const params = new URLSearchParams({limit: String(pageSize + 1)});
      if (start) params.set("startkey", JSON.stringify(start));
      path = "_design_docs?" + params;
    }
    const c = new AbortController();
    active = c;
    el("cancel").hidden = false;
    status.textContent = target ? "Reading selected revision…" : "Listing design documents…";
    const timer = setTimeout(() => c.abort(), 20000);
    try {
      const {response, value} = await workspaceRequest(root + path, {signal: c.signal, headers: {Accept: "application/json"}},
        res => res.status === 200 ? boundedJsonText(res) : res.body?.cancel(), undefined, verifyRoles);
      if (active !== c || !workspaceCurrent() || !panel.open) return;
      if (c.signal.aborted) throw new Error();
      if (response.status !== 200) {
        clear();
        if ([401, 403].includes(response.status)) clearViews();
        status.textContent = target && response.status === 404 ? "This revision is unavailable. List designs again." :
          "Design read unavailable (HTTP " + response.status + ").";
        return;
      }
      if (target) inspect(value, target);
      else {
        list(value, start);
        if (start && !next && document.activeElement === document.body) (entries.length ? picker : el("list")).focus();
      }
    } catch (error) {
      if (active !== c) return;
      clear();
      status.textContent = error.message === "This response exceeds the 256 KiB inspection limit." ?
        "Response exceeds the 256 KiB inspection limit." : "Could not verify the design response. List designs again.";
    } finally {
      clearTimeout(timer);
      if (active === c) { active = null; el("cancel").hidden = true; }
    }
  }
  el("list").onclick = () => read(null, null);
  el("next").onclick = () => { if (next) read(null, next); };
  el("read").onclick = () => { if (entries[picker.selectedIndex]) read(entries[picker.selectedIndex]); };
  picker.onchange = cancel;
  el("cancel").onclick = () => { cancel(); el("list").focus(); status.textContent = "Read canceled."; };
  panel.addEventListener("toggle", () => { if (!panel.open) clear(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) clear(); });
  onWorkspaceExit(clear);
  return {clear, open(target) {
    if (!workspaceCurrent()) return;
    clear();
    panel.open = true;
    panel.querySelector("summary").focus();
    read(target);
  }};
}
