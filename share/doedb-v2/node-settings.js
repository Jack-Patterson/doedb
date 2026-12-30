"use strict";

function enableNodeSettings(verifyRoles) {
  const panel = document.getElementById("node-settings"), select = document.getElementById("node-key");
  const read = document.getElementById("node-read"), cancel = document.getElementById("node-cancel");
  const status = document.getElementById("node-status"), result = document.getElementById("node-result");
  const key = document.getElementById("node-path"), value = document.getElementById("node-value");

  // Only these literal key paths can enter the native request.
  const settings = [
    {path: "cluster/q", label: "Default shards per database", type: "count"},
    {path: "cluster/n", label: "Default replicas per shard", type: "count"},
    {path: "couchdb/max_document_size", label: "Maximum document size", type: "bytes"},
    {path: "chttpd/max_http_request_size", label: "Maximum HTTP request size", type: "bytes"},
    {path: "chttpd/enable_cors", label: "CORS enabled", type: "boolean"}
  ];
  for (const item of settings) select.add(new Option(item.label, item.path));

  let pending;
  function clear() {
    pending?.abort();
    pending = null;
    cancel.hidden = result.hidden = true;
    read.removeAttribute("aria-disabled");
    status.textContent = key.textContent = value.textContent = "";
  }
  function close() { clear(); panel.open = false; }
  function describe(item, responseValue) {
    if (typeof responseValue !== "string") return null;
    if (item.type === "boolean") {
      return responseValue === "true" ? "Enabled" : responseValue === "false" ? "Disabled" : null;
    }
    // Display only canonical decimal digits. Preserve their spelling without Number conversion.
    if (!responseValue.length || responseValue.length > 19 || /[^0-9]/.test(responseValue) ||
        (responseValue.startsWith("0") && (responseValue !== "0" || item.type === "count"))) return null;
    return responseValue + (item.type === "bytes" ? " bytes" : "");
  }
  async function consume(response) {
    if (response.status !== 200 && response.status !== 404) { await response.body?.cancel(); return; }
    const media = response.headers.get("Content-Type") || "";
    if (!/^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i.test(media)) {
      await response.body?.cancel(); return;
    }
    try { return parseUnambiguousJson(await boundedJsonText(response, 256)); }
    catch { /* Keep malformed data and parse errors out of the interface. */ }
  }

  panel.hidden = false;
  select.onchange = clear;
  panel.ontoggle = () => { if (!panel.open) clear(); };
  cancel.onclick = () => { read.focus(); clear(); status.textContent = "Read canceled."; };
  onWorkspaceExit(close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  window.addEventListener("pageshow", event => { if (event.persisted) close(); });

  read.onclick = async () => {
    if (pending || !panel.open || panel.hidden || !workspaceCurrent()) return;
    clear();
    const item = settings.find(candidate => candidate.path === select.value);
    if (!item) return;
    const controller = new AbortController(), generation = workspaceGeneration;
    const current = () => pending === controller && workspaceCurrent(generation) && panel.open && !panel.hidden;
    pending = controller;
    read.setAttribute("aria-disabled", "true");
    cancel.hidden = false;
    status.textContent = "Reading this node’s setting…";
    const timer = setTimeout(() => controller.abort(), 12000);
    try {
      const {response, value: data} = await workspaceRequest("../../_node/_local/_config/" + item.path,
        {headers: {Accept: "application/json"}, signal: controller.signal}, consume, undefined, verifyRoles);
      if (!current() || select.value !== item.path) return;
      if (controller.signal.aborted) throw new Error();
      if (response.status === 401 || response.status === 403) {
        status.textContent = "The server denied this read (HTTP " + response.status + ").";
      } else if (response.status === 404 && data?.error === "not_found" && data.reason === "unknown_config_value" &&
                 Object.keys(data).length === 2) {
        status.textContent = "This key is unset on the responding node. A runtime default may apply.";
      } else if (response.status === 200 || response.status === 404) {
        const display = response.status === 200 ? describe(item, data) : null;
        if (display === null) { status.textContent = "Invalid or unsupported setting response."; return; }
        key.textContent = item.path;
        value.textContent = display;
        result.hidden = false;
        status.textContent = "Configured value read from the responding node.";
      } else {
        status.textContent = "Could not read this setting (HTTP " + response.status + ").";
      }
    } catch {
      if (current()) status.textContent = "The setting read did not complete.";
    } finally {
      clearTimeout(timer);
      if (pending === controller) {
        if (document.activeElement === cancel) read.focus();
        pending = null;
        cancel.hidden = true;
        read.removeAttribute("aria-disabled");
      }
    }
  };
}
