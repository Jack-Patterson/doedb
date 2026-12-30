"use strict";

function enableIndexes(verifyRoles) {
  const get = id => document.getElementById(id);
  const panel = get("indexes");
  const list = get("index-list");
  const inventoryStatus = get("inventory-status");
  const message = get("index-status");
  const editor = get("index-body");
  const refresh = get("refresh-indexes");
  const review = get("review-index");
  const checked = get("checked-indexes");
  const url = "../../" + encodeURIComponent(db) + "/_index";
  const options = {mode: "same-origin", credentials: "same-origin", redirect: "error", cache: "no-store"};
  // Per database and tab. Only a flag is stored, before the POST can leave.
  const legacyReceipt = "doedb.v2.index-pending:" + db;
  const receipt = "doedb.v2.index:" + JSON.stringify([workspaceCaller, db]);
  const recovery = "Check the refreshed inventory before starting another request.";
  let active;
  let phase = "edit";
  let fresh = false;
  let reading = false;
  let reviewed = "";
  const pins = enableIndexPins(panel);
  const scoped = partition !== null;
  get("index-management").hidden = scoped;
  panel.hidden = false;

  function controls() {
    refresh.disabled = reading || phase === "write" || phase === "confirm";
    review.hidden = phase !== "edit";
    review.disabled = !fresh;
    editor.readOnly = phase !== "edit";
    get("index-confirmation").hidden = phase !== "confirm";
    checked.hidden = phase !== "unknown" || !fresh;
  }

  function detail(label, text) {
    const item = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = label;
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    pre.textContent = text;
    item.append(summary, pre);
    return item;
  }

  function errorText(status, wire) {
    let reason;
    try { reason = JSON.parse(wire).reason; } catch { /* May be a proxy response. */ }
    return "HTTP " + status + (typeof reason === "string" ? " — " + reason : "");
  }

  async function inventory() {
    if (reading) return;
    pins.clear();
    reading = true;
    fresh = false;
    controls();
    list.replaceChildren();
    inventoryStatus.textContent = "Reading indexes…";
    const controller = new AbortController();
    active = controller;
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const {response, value: wire} = await workspaceRequest(url, {...options, signal: controller.signal}, undefined, undefined, verifyRoles);
      if (active !== controller || partitionClosed) return;
      if (controller.signal.aborted) throw new Error();
      if (!response.ok) {
        inventoryStatus.textContent = "Could not read indexes. " + errorText(response.status, wire);
        return;
      }
      const {indexes: rows, total_rows: total} = protocolFields(parseDocumentPage(wire));
      const labels = JSON.parse(wire).indexes;
      const records = rows.map(row => protocolFields(row));
      const items = rows.map((row, i) => detail(indexLabel(labels[i]) || "Index metadata", formatDocument(row)));
      list.replaceChildren(...items, detail("Raw inventory response", wire));
      pins.populate(labels, total, records);
      fresh = true;
      inventoryStatus.textContent = rows.length + (rows.length === 1 ? " index." : " indexes.");
    } catch {
      if (active === controller) inventoryStatus.textContent = "Could not read the index inventory. Refresh to try again.";
    } finally {
      clearTimeout(timer);
      if (active === controller) {
        active = null;
        reading = false;
        controls();
      }
    }
  }

  refresh.onclick = inventory;
  panel.ontoggle = () => {
    if (!panel.open) { pins.close(); return; }
    if (!fresh && phase !== "write") inventory();
  };
  let suspended = false;
  function suspend() {
    suspended = true;
    active?.abort();
    active = null;
    reviewed = "";
    fresh = false;
    reading = false;
    pins.clear();
    list.replaceChildren();
  }
  onWorkspaceExit(suspend);
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  if (scoped) return suspend; // Only read the database inventory in partition workspaces.

  review.onclick = () => {
    if (!fresh || phase !== "edit") return;
    try {
      const native = JSON.parse(editor.value);
      if (!native || !Array.isArray(native.index?.fields) || !native.index.fields.length ||
          !uniqueMembers(parseDocumentPage(editor.value)) ||
          !Object.keys(native).every(k => ["index", "type", "name", "partitioned"].includes(k)) ||
          ("type" in native && native.type !== "json") ||
          ("name" in native && (typeof native.name !== "string" || !native.name.trim())) ||
          ("partitioned" in native && typeof native.partitioned !== "boolean")) throw new Error();
    } catch {
      message.textContent = "Use valid JSON with a nonempty index.fields array and unique keys. Optional properties are name, type (json) and partitioned (boolean).";
      editor.focus();
      return;
    }
    reviewed = editor.value;
    phase = "confirm";
    message.textContent = "";
    get("index-question").textContent = "Submit this definition to " + db + "? Mango derives the design document from the request. It may create, reuse or update the index at that identity, including a definition edited since the original request.";
    controls();
    get("cancel-index").focus();
  };

  function editAgain() {
    reviewed = "";
    phase = "edit";
    message.textContent = "";
    controls();
    editor.focus();
  }
  get("cancel-index").onclick = editAgain;
  checked.onclick = async () => {
    if (!fresh || phase !== "unknown") return;
    phase = "checking";
    controls();
    try {
      await verifyWorkspaceCaller(workspaceGeneration);
      if (!fresh || !panel.open || phase !== "checking") return restore();
      sessionStorage.removeItem(receipt);
      sessionStorage.removeItem(legacyReceipt);
      editAgain();
    } catch {
      if (workspaceCurrent()) restore();
    }
  };
  get("create-index").onclick = async () => {
    if (phase !== "confirm") return;
    phase = "write";
    controls();
    message.textContent = "Submitting index request…";
    const controller = new AbortController();
    active = controller;
    const timer = setTimeout(() => controller.abort(), 30000);
    let received = "", sent = false;
    try {
      const {response, value: wire} = await workspaceRequest(url, {...options, method: "POST", signal: controller.signal,
        headers: {"Content-Type": "application/json"}, body: reviewed}, undefined, () => { sessionStorage.setItem(receipt, "1"); sent = true; });
      if (active !== controller) return;
      received = errorText(response.status, wire);
      if (response.status === 200) {
        const ack = parseUnambiguousJson(wire);
        if (!["created", "exists"].includes(ack.result) || typeof ack.id !== "string" || typeof ack.name !== "string") throw new Error();
        message.textContent = "Mango reported “" + ack.result + "” — " + ack.id + " · " + ack.name;
      } else if ([400, 401, 403, 404, 405, 409, 413, 415, 422].includes(response.status)) {
        message.textContent = "Index request rejected. " + received;
      } else throw new Error();
      sessionStorage.removeItem(receipt);
      phase = "edit";
    } catch {
      if (active !== controller) return;
      phase = sent ? "unknown" : "blocked";
      message.textContent = sent ? "Index request outcome unknown. " + received + " " + recovery :
        "The pending request could not be recorded. No index request was sent.";
    } finally {
      clearTimeout(timer);
      if (active === controller) {
        active = null;
        reviewed = "";
        await inventory();
        if (workspaceCurrent() && panel.open && document.activeElement === document.body) {
          (phase === "unknown" && fresh ? checked : refresh).focus();
        }
      }
    }
  };

  function restore() {
    try {
      phase = sessionStorage.getItem(receipt) === null && sessionStorage.getItem(legacyReceipt) === null ? "edit" : "unknown";
      message.textContent = phase === "unknown" ? "Previous index request outcome unconfirmed. " + recovery : "";
    } catch {
      phase = "blocked";
      message.textContent = "This tab cannot check for pending requests. Only inventory is available.";
    }
    controls();
    if (panel.open) inventory();
  }

  window.addEventListener("doedb-workspace-resume", () => {
    if (suspended) { suspended = false; restore(); }
  });
  restore();
}
