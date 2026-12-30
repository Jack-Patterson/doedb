"use strict";

function enableRevisions(record) {
  const panel = document.getElementById("revisions");
  const get = id => document.getElementById("rev-" + id);
  const left = get("left"), right = get("right"), button = get("compare"), status = get("status");
  const base = "../../" + encodeURIComponent(db) + "/" + encodeURIComponent(doc);
  const displayed = firstMember(record, "_rev")?.slice(1);
  if (!displayed || firstMember(record, "_id") !== "s" + doc) return;
  get("classic").href = "../#/database/" + encodeURIComponent(db) + "/" + encodeURIComponent(doc) + "/conflicts";
  let active, inventory, views;

  function clearResult() {
    views = null;
    get("result").hidden = true;
    get("field").replaceChildren();
    for (const side of ["left", "right"]) {
      get(side + "-json").textContent = "";
      get(side + "-title").textContent = "";
    }
  }
  function cancel() {
    active?.abort();
    active = null;
    clearResult();
  }
  function clearChoices() {
    inventory = null;
    left.replaceChildren();
    right.replaceChildren();
    get("choices").hidden = true;
    get("inventory").textContent = "";
  }
  function suspend() {
    cancel();
    clearChoices();
    panel.open = false;
    status.textContent = "";
  }
  function current(c) {
    return active === c && panel.open && !document.hidden && !c.signal.aborted;
  }
  async function read(query, c) {
    const {value} = await workspaceRequest(base + "?" + query, {signal: c.signal,
      headers: {Accept: "application/json"}}, readRevision);
    if (!current(c)) throw new Error("Read canceled.");
    return value;
  }
  async function readRevision(response) {
    if (response.status !== 200) throw new Error(response.status === 404 ?
      "This document or revision body is unavailable (HTTP 404)." : "Revision read returned HTTP " + response.status + ".");
    return boundedJsonText(response);
  }
  async function describe(c) {
    // Only native string metadata is used here. Body comparisons use exact wire text.
    const wire = await read("conflicts=true&deleted_conflicts=true&revs_info=true", c);
    documentMetadata(parseDocumentPage(wire), doc);
    const body = JSON.parse(wire);
    if (body._id !== doc || body._rev !== displayed) throw new Error("The winning revision changed. Reload the document.");
    const entries = new Map();
    function members(key) {
      const values = body[key];
      if (values === undefined) return [];
      if (!Array.isArray(values)) throw new Error("Unexpected native revision metadata.");
      return values;
    }
    function add(rev, label, missing = false) {
      if (!nativeRevision(rev) || entries.has(rev)) throw new Error("Unexpected native revision metadata.");
      entries.set(rev, {label, missing});
    }
    add(body._rev, "Winner");
    for (const rev of members("_conflicts")) add(rev, "Live conflict");
    for (const rev of members("_deleted_conflicts")) add(rev, "Deleted leaf");
    const history = members("_revs_info");
    if (!history.length) throw new Error("Missing winner history.");
    let generation = revisionPosition(displayed);
    for (const [index, item] of history.entries()) {
      if (!item || !["available", "missing", "deleted"].includes(item.status)) throw new Error("Unrecognized history status.");
      if (!nativeRevision(item.rev) || revisionPosition(item.rev) !== generation) throw new Error("Inconsistent history generation.");
      generation--;
      if (index === 0) {
        if (item.rev !== displayed || item.status !== "available") throw new Error("Inconsistent winner history.");
      } else add(item.rev, "Winner history · " + item.status, item.status === "missing");
    }
    return entries;
  }
  async function run(task, keepFields = false) {
    if (keepFields) {
      active?.abort();
      get("left-json").textContent = get("right-json").textContent = "";
    } else cancel();
    const c = new AbortController();
    active = c;
    const timer = setTimeout(() => c.abort(), 20000);
    try {
      await task(c);
    } catch (err) {
      if (active === c) {
        clearResult();
        clearChoices();
        status.textContent = c.signal.aborted ? "Read timed out. Refresh the revision list." :
          (err.message || "Could not verify the current session.") + " Refresh the list or reload the document.";
      }
    } finally {
      clearTimeout(timer);
      c.abort();
      if (active === c) {
        active = null;
        button.setAttribute("aria-disabled", String(!left.value || left.value === right.value));
      }
    }
  }
  function refresh() {
    clearChoices();
    status.textContent = "Reading revision metadata…";
    return run(async c => {
      const entries = await describe(c);
      inventory = entries;
      const shown = [...entries].slice(0, 64);
      for (const [rev, {label, missing}] of shown) {
        for (const select of [left, right]) {
          const option = new Option(label + " · " + rev, rev);
          option.disabled = missing;
          select.add(option);
        }
      }
      right.value = shown.find(([rev, item]) => rev !== left.value && !item.missing)?.[0] ?? left.value;
      get("choices").hidden = false;
      get("inventory").textContent = "Winner, conflict leaves and the winner’s reported history. " +
        shown.length + " of " + entries.size + " listed. Missing bodies may have been compacted or never received.";
      status.textContent = left.value === right.value ? "One selectable revision in this snapshot." :
        "Select two revisions to compare.";
    });
  }
  async function verifyHistory(c) {
    const latest = await describe(c);
    if (!current(c)) throw new Error("Read canceled.");
    if (JSON.stringify([...inventory]) !== JSON.stringify([...latest])) throw new Error("Revision history changed.");
  }
  function changedSelection() {
    cancel();
    button.setAttribute("aria-disabled", String(left.value === right.value));
    status.textContent = left.value === right.value ? "Choose two different revisions." : "Ready to compare.";
  }
  function showField() {
    if (!views) return;
    const index = get("field").selectedIndex;
    for (const [i, side] of ["left", "right"].entries()) {
      get(side + "-json").textContent = index === 0 ? views.raw[i] : views.fields[index - 1].values[i] ?? "(field absent)";
    }
  }
  button.onclick = () => {
    if (active || !inventory || left.value === right.value) return;
    const ids = [left.value, right.value];
    button.setAttribute("aria-disabled", "true");
    status.textContent = "Reading selected revisions…";
    return run(async c => {
      const raw = await Promise.all(ids.map(rev => read(new URLSearchParams({rev}), c)));
      if (!current(c)) return;
      const parsed = raw.map(parseDocumentPage);
      for (const [i, obj] of parsed.entries()) {
        if (documentMetadata(obj, doc)._rev !== "s" + ids[i])
          throw new Error("The server returned a different document or revision.");
      }
      await verifyHistory(c);
      // Compare repeated names by occurrence. Preserve the complete original response in both panes.
      const fields = new Map();
      let limited = false;
      for (const [side, obj] of parsed.entries()) {
        const occurrences = new Map();
        for (const [encoded, value] of Object.entries(obj)) {
          const key = originalKey(encoded), n = (occurrences.get(key) ?? 0) + 1;
          occurrences.set(key, n);
          const id = JSON.stringify([key, n]);
          if (!fields.has(id)) {
            if (fields.size === 128) { limited = true; continue; }
            fields.set(id, {label: JSON.stringify(key) + (n > 1 ? " #" + n : ""), values: []});
          }
          fields.get(id).values[side] = formatDocument(value, 0);
        }
      }
      views = {raw, fields: [...fields.values()]};
      get("field").add(new Option("Whole response (exact JSON)"));
      for (const {label, values: [a, b]} of fields.values()) {
        const change = a === undefined ? "Right only" : b === undefined ? "Left only" : a === b ? "Same" : "Changed";
        get("field").add(new Option(change + " · " + label));
      }
      for (const [i, side] of ["left", "right"].entries())
        get(side + "-title").textContent = (i ? "Right" : "Left") + " · " + inventory.get(ids[i]).label + " · " + ids[i];
      get("result").hidden = false;
      showField();
      status.textContent = "Read-only snapshot. Field comparisons match names by occurrence." +
        (limited ? " Showing the first 128 fields. Both whole responses are available." : "");
    });
  };
  get("field").onchange = () => {
    if (!views) return;
    status.textContent = "Checking revision snapshot…";
    return run(async c => {
      await verifyHistory(c);
      showField();
      status.textContent = "Read-only snapshot.";
    }, true);
  };
  left.onchange = right.onchange = changedSelection;
  get("refresh").onclick = refresh;
  panel.ontoggle = () => { if (panel.open && !document.hidden) refresh(); else suspend(); };
  onWorkspaceExit(suspend);
  window.addEventListener("pageshow", e => { if (e.persisted) suspend(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  panel.hidden = false;
  return suspend;
}
