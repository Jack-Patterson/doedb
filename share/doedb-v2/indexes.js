"use strict";

function enableIndexes() {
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
  const receipt = "doedb.v2.index-pending:" + db;
  const recovery = "Check the refreshed inventory before starting another request.";
  let active;
  let phase = "edit";
  let fresh = false;
  let reading = false;
  let reviewed = "";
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
    reading = true;
    fresh = false;
    controls();
    list.replaceChildren();
    inventoryStatus.textContent = "Reading indexes…";
    const controller = new AbortController();
    active = controller;
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(url, {...options, signal: controller.signal});
      const wire = await response.text();
      if (active !== controller) return;
      if (!response.ok) {
        inventoryStatus.textContent = "Could not read indexes. " + errorText(response.status, wire);
        return;
      }
      const rows = firstMember(parseDocumentPage(wire), "indexes");
      const labels = JSON.parse(wire).indexes;
      const items = rows.map((row, i) => detail(indexLabel(labels[i]) || "Index metadata", formatDocument(row)));
      list.replaceChildren(...items, detail("Raw inventory response", wire));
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

  function uniqueMembers(value) {
    if (!value || typeof value !== "object") return true;
    const keys = Object.keys(value);
    return new Set(keys.map(originalKey)).size === keys.length && Object.values(value).every(uniqueMembers);
  }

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
  checked.onclick = () => {
    if (!fresh || phase !== "unknown") return;
    try {
      sessionStorage.removeItem(receipt);
      editAgain();
    } catch {
      message.textContent = "The pending request marker could not be cleared in this tab.";
    }
  };
  get("create-index").onclick = async () => {
    if (phase !== "confirm") return;
    try {
      sessionStorage.setItem(receipt, "1");
    } catch {
      message.textContent = "This tab cannot record a pending request. Nothing was sent.";
      return;
    }
    phase = "write";
    controls();
    message.textContent = "Submitting index request…";
    const controller = new AbortController();
    active = controller;
    const timer = setTimeout(() => controller.abort(), 30000);
    let received = "";
    try {
      const response = await fetch(url, {...options, method: "POST", signal: controller.signal,
        headers: {"Content-Type": "application/json"}, body: reviewed});
      const wire = await response.text();
      if (active !== controller) return;
      received = errorText(response.status, wire);
      if (response.status === 200) {
        const ack = JSON.parse(wire);
        if (!["created", "exists"].includes(ack.result) || typeof ack.id !== "string" || typeof ack.name !== "string") throw new Error();
        message.textContent = "Mango reported “" + ack.result + "” — " + ack.id + " · " + ack.name;
      } else if ([400, 401, 403, 404, 405, 409, 413, 415, 422].includes(response.status)) {
        message.textContent = "Index request rejected. " + received;
      } else throw new Error();
      sessionStorage.removeItem(receipt);
      phase = "edit";
    } catch {
      if (active !== controller) return;
      phase = "unknown";
      message.textContent = "Index request outcome unknown. " + received + " " + recovery;
    } finally {
      clearTimeout(timer);
      if (active === controller) {
        active = null;
        reviewed = "";
        await inventory();
        if (panel.open && document.activeElement === document.body) {
          (phase === "unknown" && fresh ? checked : refresh).focus();
        }
      }
    }
  };
  refresh.onclick = inventory;
  panel.ontoggle = () => { if (panel.open && !fresh && phase !== "write") inventory(); };

  function restore() {
    try {
      phase = sessionStorage.getItem(receipt) === null ? "edit" : "unknown";
      message.textContent = phase === "unknown" ? "Previous index request outcome unconfirmed. " + recovery : "";
    } catch {
      phase = "blocked";
      message.textContent = "This tab cannot check for pending requests. Only inventory is available.";
    }
    controls();
    if (panel.open) inventory();
  }

  window.addEventListener("pagehide", () => {
    active?.abort();
    active = null;
    reviewed = "";
    fresh = false;
    reading = false;
    list.replaceChildren();
  });
  window.addEventListener("pageshow", event => { if (event.persisted) restore(); });
  restore();
}
