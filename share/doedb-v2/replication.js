"use strict";

function enableReplicationStatus(caller) {
  const get = id => document.getElementById("replication-" + id);
  const panel = get("status"), refresh = get("refresh"), message = get("message");
  const states = ["running", "pending", "crashed"];
  let active;
  function clear() {
    get("counts").hidden = true;
    for (const id of ["scheduled", ...states]) get(id).textContent = "";
  }
  function suspend() {
    active?.abort();
    active = null;
    panel.open = false;
    clear();
    message.textContent = "";
    refresh.setAttribute("aria-disabled", "false");
  }
  panel.hidden = false;
  panel.ontoggle = () => { if (!panel.open) suspend(); };
  onWorkspaceExit(suspend);
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  window.addEventListener("pageshow", event => { if (event.persisted) suspend(); });

  function requireAdmin(report) {
    if (report.name !== caller || !report.roles.includes("_admin")) throw new Error();
  }
  // parseDocumentPage preserves numeric tokens and prefixes JSON strings.
  const count = token => typeof token === "string" && /^(0|[1-9][0-9]{0,19})$/.test(token) ? token : null;
  const isObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
  async function consume(response, allowMissingBranch) {
    if (response.status !== 200) return null;
    const text = await boundedJsonText(response);
    JSON.parse(text); // Validate the original syntax before preserving numeric tokens.
    const data = parseDocumentPage(text);
    if (allowMissingBranch && data === null) return null;
    if (!isObject(data) || !uniqueMembers(data)) throw new Error();
    return data;
  }
  refresh.onclick = async () => {
    if (active || !panel.open || !workspaceCurrent()) return;
    const controller = new AbortController(), generation = workspaceGeneration;
    active = controller;
    clear();
    refresh.setAttribute("aria-disabled", "true");
    message.textContent = "Reading replication status…";
    const timer = setTimeout(() => controller.abort(), 12000);
    const current = () => active === controller && panel.open && workspaceCurrent(generation);
    const read = (path, allowMissingBranch = false) => workspaceRequest("../../" + path, {signal: controller.signal,
      headers: {Accept: "application/json"}}, response => consume(response, allowMissingBranch), undefined, requireAdmin);
    try {
      const jobs = await read("_scheduler/jobs?limit=0");
      if (!current()) return;
      if (controller.signal.aborted) throw new Error();
      if (jobs.response.status !== 200) throw new Error();
      const rows = firstMember(jobs.value, "jobs"), total = count(firstMember(jobs.value, "total_rows"));
      if (!Array.isArray(rows) || rows.length || total === null || firstMember(jobs.value, "offset") !== "0") {
        throw new Error();
      }
      const stats = await read("_node/_local/_stats/couch_replicator/jobs", true);
      if (!current()) return;
      if (controller.signal.aborted) throw new Error();
      if (![200, 404].includes(stats.response.status)) throw new Error();
      for (const state of states) {
        const gauge = stats.value ? firstMember(stats.value, state) : undefined;
        if (gauge !== undefined && !isObject(gauge)) throw new Error();
        get(state).textContent = gauge && firstMember(gauge, "type") === "sgauge"
          ? count(firstMember(gauge, "value")) ?? "Unknown" : "Unknown";
      }
      get("scheduled").textContent = total;
      get("counts").hidden = false;
      message.textContent = "Snapshot read at " + new Date().toLocaleTimeString() + ".";
    } catch {
      if (current()) {
        clear();
        message.textContent = "Could not verify administrator access or read this snapshot. Refresh to check again.";
      }
    } finally {
      clearTimeout(timer);
      if (active === controller) { active = null; refresh.setAttribute("aria-disabled", "false"); }
    }
  };
}
