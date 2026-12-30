"use strict";

// Keep the exact current-page ID/revision pairs from the verified range response.
// The extra row is pagination lookahead and must never become a selectable target.
function enablePageExport(rows, verifyRoles) {
  if (db.split("/").some(part => part.startsWith("_"))) return;
  const panel = document.getElementById("page-export");
  const choices = document.getElementById("export-choices");
  const summary = document.getElementById("export-selected");
  const count = document.getElementById("export-count");
  const status = document.getElementById("export-status");
  const download = document.getElementById("export-download");
  const clear = document.getElementById("export-clear");
  const candidates = rows.slice(0, pageSize).map(row => ({
    id: rowId(row), rev: firstMember(row.value, "rev").slice(1)
  })).filter(({id}) => editableId(id) && !id.startsWith("org.couchdb.user:") &&
    (partition === null || inPartition(id)));
  if (!candidates.length) return;

  const limit = 8, controls = new Map();
  let active, failure = "", retired = false, objectURL;
  document.getElementById("export-scope").textContent = "Database · " + db +
    (partition === null ? " · Database-wide list" : " · Partition · " + partition);
  panel.hidden = false;
  function selected() { return candidates.filter(({id}) => controls.get(id).checked); }
  function describe(id, rev) {
    const text = document.createElement("span"), revision = document.createElement("small");
    text.textContent = id;
    revision.textContent = rev;
    text.append(revision);
    return text;
  }
  function update() {
    const targets = selected(), n = targets.length;
    summary.replaceChildren();
    for (const {id, rev} of targets) {
      const item = document.createElement("li");
      item.append(describe(id, rev));
      summary.append(item);
    }
    summary.hidden = !n;
    choices.disabled = !!active || !!failure;
    for (const checkbox of controls.values()) checkbox.disabled = !checkbox.checked && n >= limit;
    count.textContent = n + " of " + limit + " selected";
    download.disabled = !n || !!active || !!failure;
    clear.disabled = !n || !!active || !!failure;
  }
  for (const {id, rev} of candidates) {
    const label = document.createElement("label"), checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    label.append(checkbox, describe(id, rev));
    document.getElementById("export-rows").append(label);
    controls.set(id, checkbox);
  }
  function reloadNotice() {
    status.textContent = "No file was created. " + failure + " ";
    status.append(link("Reload this page to select again", location.href));
  }
  function reset() {
    active?.abort();
    active = null;
    if (objectURL) { URL.revokeObjectURL(objectURL); objectURL = null; }
    for (const checkbox of controls.values()) checkbox.checked = false;
    status.replaceChildren();
    if (failure && !retired) reloadNotice();
    update();
  }
  function retire() {
    if (retired) return;
    retired = true;
    reset();
    panel.open = false;
    panel.hidden = true;
    choices.replaceChildren();
    controls.clear();
    candidates.length = 0;
    document.getElementById("export-scope").textContent = count.textContent = "";
  }
  workspaceRetired.signal.addEventListener("abort", retire, {once: true});
  window.addEventListener("pagehide", () => {
    if (!retired) { reset(); panel.open = false; }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && !retired) { reset(); panel.open = false; }
  });
  panel.addEventListener("toggle", () => {
    if (!panel.open && !retired) reset();
  });
  choices.onchange = () => { status.replaceChildren(); update(); };
  clear.onclick = reset;
  update();

  download.onclick = async () => {
    const targets = selected();
    if (active || failure || retired || !panel.open || !workspaceCurrent() || !targets.length || targets.length > limit) return;
    const c = new AbortController();
    active = c;
    update();
    status.textContent = "Checking the selected revisions…";
    const timer = setTimeout(() => c.abort(), 20000);
    const current = () => active === c && !c.signal.aborted && !retired && panel.open && workspaceCurrent();
    try {
      // POST keys is a native read. Partition requests stay on the partition resource.
      const {response, value} = await workspaceRequest(queryPath("_all_docs") + "?include_docs=true", {
        method: "POST", signal: c.signal, headers: {Accept: "application/json", "Content-Type": "application/json"},
        body: JSON.stringify({keys: targets.map(({id}) => id)})
      }, reply => reply.status === 200 ? boundedJsonText(reply) : undefined, undefined, verifyRoles);
      if (!current()) return;
      if ([401, 403].includes(response.status)) {
        window.dispatchEvent(new CustomEvent("doedb-request-retired", {detail: "Access to these documents was denied."}));
        return;
      }
      if (response.status !== 200 || !/^application\/json(?:;|$)/i.test(response.headers.get("Content-Type") || "")) throw new Error();
      const records = responseRows(value);
      if (records.length !== targets.length) throw new Error();
      const documents = records.map((record, i) => {
        const {id, rev} = targets[i];
        const row = protocolFields(record);
        const document = liveRowDocument(row, id);
        if (firstMember(document, "_rev") !== "s" + rev) throw new Error();
        return document;
      });
      const file = new Blob([formatDocument(documents, 0), "\n"], {type: "application/json"});
      if (objectURL) URL.revokeObjectURL(objectURL);
      const url = URL.createObjectURL(file);
      objectURL = url;
      const save = document.createElement("a");
      save.href = url;
      save.download = "doedb-documents.json";
      save.click();
      setTimeout(() => {
        if (objectURL === url) { URL.revokeObjectURL(url); objectURL = null; }
      }, 1000);
      status.textContent = "Download started for " + targets.length + (targets.length === 1 ? " document." : " documents.");
    } catch (error) {
      if (active !== c || retired || !panel.open || !workspaceCurrent()) return;
      failure = c.signal.aborted ? "The read timed out." :
        error.message === "This response exceeds the 256 KiB inspection limit." ? "The response exceeded 256 KiB." :
        "The read failed or a selected revision could not be verified.";
      for (const checkbox of controls.values()) checkbox.checked = false;
      reloadNotice();
    } finally {
      clearTimeout(timer);
      if (active === c) {
        active = null;
        if (c.signal.aborted && !failure && panel.open && workspaceCurrent()) status.textContent = "The read timed out. No file was created.";
        update();
      }
    }
  };
}
