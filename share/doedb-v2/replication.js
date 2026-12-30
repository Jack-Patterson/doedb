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
    const data = parseDocumentPage(await boundedJsonText(response));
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

// Only the returned projection may reach the renderer. Job IDs, node names,
// URLs, replication documents, reasons and sequence strings stay off the page.
function schedulerJobPage(wire, skip, limit) {
  function invalid() { throw new Error("Invalid scheduler snapshot."); }
  function integer(token) {
    if (typeof token !== "string" || !/^(0|[1-9][0-9]{0,19})$/.test(token)) invalid();
    return token;
  }
  function timestamp(token) {
    if (typeof token !== "string" || !/^s\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(token)) invalid();
    const date = new Date(token.slice(1));
    if (!Number.isFinite(date.valueOf()) || date.toISOString().replace(".000Z", "Z") !== token.slice(1)) invalid();
    return token.slice(1);
  }
  const page = parseDocumentPage(wire);
  if (!uniqueMembers(page)) invalid();
  const {total_rows, offset, jobs} = protocolFields(page);
  const total = BigInt(integer(total_rows));
  const position = BigInt(integer(offset));
  const remaining = total - position;
  if (position !== (BigInt(skip) < total ? BigInt(skip) : total) || !Array.isArray(jobs) ||
      BigInt(jobs.length) !== (remaining < BigInt(limit) ? remaining : BigInt(limit))) invalid();
  const rows = jobs.map(record => {
    const {id, pid, history, info, start_time} = protocolFields(record);
    if (typeof id !== "string" || !id.startsWith("s") || id.length < 2 || !Array.isArray(history) ||
        !(pid === null || (typeof pid === "string" && /^s<\d+\.\d+\.\d+>$/.test(pid)))) invalid();
    const event = history.length ? protocolFields(history[0]) : null;
    if (event && !(typeof event.type === "string" && event.type.startsWith("s"))) invalid();
    let state = "Unknown";
    if (pid !== null && event?.type === "sstarted") state = "Running";
    if (pid === null && ["sadded", "sstopped"].includes(event?.type)) state = "Pending";
    if (pid === null && event?.type === "scrashed") state = "Crashed";
    const fields = info === null ? Object.create(null) : protocolFields(info);
    const counter = key => fields[key] === undefined ? "Unreported" : integer(fields[key]);
    return {state, start: timestamp(start_time), updated: event ? timestamp(event.timestamp) : "Unreported",
      read: counter("docs_read"), written: counter("docs_written"), failures: counter("doc_write_failures")};
  });
  return {rows, total, next: remaining > BigInt(limit)};
}

function enableReplicationJobs(verifyRoles) {
  const get = suffix => document.getElementById("jobs-" + suffix);
  const panel = document.getElementById("replication-jobs");
  const status = get("status"), results = get("results");
  const limit = 5, maxSkip = 95;
  let active, offset = 0;
  panel.hidden = false;
  function clear() {
    results.replaceChildren();
    get("first").hidden = get("prev").hidden = get("next").hidden = true;
    status.textContent = "";
  }
  function suspend() {
    active?.abort();
    active = null;
    offset = 0;
    clear();
    get("refresh").textContent = "Read jobs";
    get("refresh").removeAttribute("aria-disabled");
    get("cancel").hidden = true;
  }
  function close() { suspend(); panel.open = false; }
  panel.addEventListener("toggle", () => { if (!panel.open) suspend(); });
  onWorkspaceExit(close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  window.addEventListener("pageshow", event => { if (event.persisted) close(); });

  function render(row, index) {
    const card = document.createElement("article"), heading = document.createElement("h3");
    heading.textContent = "Job " + index + " · " + row.state;
    const list = document.createElement("dl");
    for (const [label, value] of [["Start (UTC)", row.start], ["Latest event (UTC)", row.updated],
      ["Documents read", row.read], ["Documents written", row.written], ["Write failures", row.failures]]) {
      const term = document.createElement("dt"), entry = document.createElement("dd");
      term.textContent = label;
      entry.textContent = value;
      list.append(term, entry);
    }
    card.append(heading, list);
    return card;
  }
  async function read(skip) {
    if (active || !panel.open || !workspaceCurrent() || skip < 0 || skip > maxSkip) return;
    const c = new AbortController(), generation = workspaceGeneration;
    active = c;
    clear();
    get("refresh").setAttribute("aria-disabled", "true");
    get("cancel").hidden = false;
    status.textContent = "Reading scheduled jobs…";
    const current = () => active === c && panel.open && workspaceCurrent(generation);
    const timer = setTimeout(() => c.abort(), 12000);
    try {
      const {response, value} = await workspaceRequest("../../_scheduler/jobs?limit=" + limit + "&skip=" + skip,
        {signal: c.signal, headers: {Accept: "application/json"}}, async reply => {
          if (reply.status !== 200) return null;
          if (!/^application\/json(?:;|$)/i.test(reply.headers.get("Content-Type") || "")) throw new Error();
          return schedulerJobPage(await boundedJsonText(reply), skip, limit);
        }, undefined, verifyRoles);
      if (!current()) return;
      if (c.signal.aborted || response.status !== 200) throw new Error();
      offset = skip;
      results.replaceChildren(...value.rows.map((row, i) => render(row, skip + i + 1)));
      get("first").hidden = get("prev").hidden = skip === 0;
      get("next").hidden = !value.next || skip >= maxSkip;
      get("refresh").textContent = "Refresh this page";
      status.textContent = value.rows.length ? "Showing jobs " + (skip + 1) + "–" + (skip + value.rows.length) +
        " of " + value.total + " reported by responding nodes." :
        value.total === 0n ? "No jobs reported by responding nodes." : "This page is now empty. Return to an earlier page.";
    } catch {
      if (current()) {
        suspend();
        status.textContent = "Could not verify access or read a complete job page within 256 KiB. Read again or open classic.";
      }
    } finally {
      clearTimeout(timer);
      if (active === c) {
        active = null;
        get("refresh").removeAttribute("aria-disabled");
        get("cancel").hidden = true;
      }
    }
  }
  get("refresh").onclick = () => read(offset);
  function navigate(skip) {
    get("refresh").focus();
    read(skip);
  }
  get("first").onclick = () => navigate(0);
  get("prev").onclick = () => navigate(offset - limit);
  get("next").onclick = () => navigate(offset + limit);
  get("cancel").onclick = () => { suspend(); status.textContent = "Read canceled."; get("refresh").focus(); };
}
