"use strict";

// Compaction is addressed by name. Neither native endpoint returns a job ID.
function enableMaintenance() {
  const panel = document.getElementById("maintenance");
  const el = name => document.getElementById("maint-" + name);
  const scope = el("scope"), design = el("design"), status = el("status");
  const root = "../../" + encodeURIComponent(db);
  const receiptKey = "doedb.v2.compact:" + JSON.stringify([workspaceCaller, db]);
  let active, snapshot, receipt, reviewed = false, checked = false, sawRunning = false;

  function target() { return scope.value === "db" ? null : design.value; }
  function label(name) { return name === null ? "database “" + db + "”" : "view indexes for “_design/" + name + "” in “" + db + "”"; }
  function valid(name) { return name === null || (typeof name === "string" && name.length <= 256 && routableDatabase(name)); }

  function reviewable(report) { return report?.running === false && report.start !== "s0"; }

  function controls() {
    scope.disabled = design.disabled = Boolean(active || receipt || reviewed);
    el("design-label").hidden = scope.value === "db";
    el("read").disabled = Boolean(active || reviewed || receipt?.state === "blocked");
    el("review").hidden = Boolean(active || receipt || reviewed || !reviewable(snapshot));
    el("confirmation").hidden = !reviewed;
    el("send").disabled = Boolean(active);
    el("dismiss").hidden = !receipt || !checked || Boolean(active);
  }
  function clearSnapshot() {
    snapshot = null;
    checked = reviewed = false;
    el("facts").replaceChildren();
    el("warning").textContent = "";
  }
  function suspend() {
    active?.abort();
    active = null;
    panel.open = false;
    clearSnapshot();
    sawRunning = false;
    receipt = null;
    scope.value = "db";
    design.value = status.textContent = "";
    controls();
  }
  function receiptMessage() {
    return receipt.state === "accepted" ? "Request accepted for " + label(receipt.name) + "." :
      "An earlier request for " + label(receipt.name) + " may have reached the server.";
  }
  panel.ontoggle = () => {
    if (!panel.open || document.hidden) return suspend();
    try {
      const saved = sessionStorage.getItem(receiptKey);
      if (saved !== null) {
        receipt = JSON.parse(saved);
        if (!valid(receipt.name) || !["sent", "accepted"].includes(receipt.state)) throw new Error();
        scope.value = receipt.name === null ? "db" : "design";
        design.value = receipt.name ?? "";
        status.textContent = receiptMessage() + " Refresh storage status before another review.";
      }
    } catch {
      receipt = {state: "blocked"};
      status.textContent = "Maintenance unavailable because this tab cannot read its request record.";
      controls();
      return;
    }
    controls();
  };
  function changed() {
    clearSnapshot();
    sawRunning = false;
    status.textContent = "";
    controls();
  }
  scope.onchange = design.oninput = changed;
  onWorkspaceExit(suspend);
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  window.addEventListener("pageshow", event => { if (event.persisted) suspend(); });
  panel.hidden = false;

  // Ignore unrelated native metadata. Ambiguity in a field we display or
  // compare must fail the observation, including values nested under sizes.
  function member(object, name) {
    if (!object || Array.isArray(object) || typeof object !== "object") return;
    const keys = Object.keys(object).filter(key => originalKey(key) === name);
    if (keys.length > 1) throw new Error("Ambiguous storage report.");
    return object[keys[0]];
  }
  async function get(path, signal) {
    const {response, value} = await workspaceRequest(path, {signal, headers: {Accept: "application/json"}}, boundedJsonText);
    if (response.status !== 200) throw Object.assign(new Error("HTTP " + response.status), {status: response.status});
    const object = parseDocumentPage(value);
    if (!object || Array.isArray(object) || typeof object !== "object") throw new Error("Unrecognized report.");
    return object;
  }
  async function observe(name, signal) {
    const database = await get(root, signal);
    if (member(database, "db_name") !== "s" + db) throw new Error("Unexpected database report.");
    // parseDocumentPage prefixes JSON strings with "s". mem3 generates a
    // ten-digit shard suffix; "0" means that it could not extract a timestamp.
    const start = member(database, "instance_start_time");
    if (typeof start !== "string" || !/^s(?:0|[1-9][0-9]{9})$/.test(start)) {
      throw new Error("Unrecognized database timestamp.");
    }
    let info = database, signature = null;
    if (name !== null) {
      const report = await get(root + "/_design/" + encodeURIComponent(name) + "/_info", signal);
      if (member(report, "name") !== "s" + name) throw new Error("Unexpected design report.");
      info = member(report, "view_index");
      signature = info && member(info, "signature");
      if (typeof signature !== "string" || !signature.startsWith("s") || signature.length < 2) throw new Error("Unrecognized index signature.");
    }
    return {name, sizes: member(info, "sizes"), running: member(info, "compact_running"),
      start, signature};
  }
  function show(report) {
    const facts = el("facts");
    facts.replaceChildren();
    function add(title, value) {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = title; dd.textContent = value;
      facts.append(dt, dd);
    }
    add("Target", label(report.name));
    for (const [key, title] of [["file", "File size"], ["active", "Active size"], ["external", "Uncompressed data"]]) {
      const value = report.sizes && member(report.sizes, key);
      add(title, typeof value === "string" && /^\d+$/.test(value) ? value + " bytes" : "Unreported");
    }
    add("Compaction", report.running === true ? "Running" : report.running === false ? "Idle" : "Unreported");
  }
  // Only a live panel may publish an observation or change a receipt. Aborting
  // the response on exit never implies that an already sent POST was undone.
  async function run(work) {
    if (active || !panel.open || !workspaceCurrent()) return;
    const c = new AbortController();
    active = c; controls();
    const timeout = setTimeout(() => c.abort(), 12000);
    const current = () => active === c && panel.open && workspaceCurrent();
    try {
      await work(c.signal, current);
    } catch (error) {
      if (!current()) return;
      clearSnapshot();
      status.textContent = (receipt ? receiptMessage() + " " : "") +
        (error.status ? "Storage status unavailable. HTTP " + error.status + "." :
          "Could not verify the request or current storage status.") + " Refresh to check again.";
      checked = Boolean(receipt && error.status === 404);
    } finally {
      clearTimeout(timeout);
      if (active === c) { active = null; controls(); }
    }
  }
  el("read").onclick = () => run(async (signal, current) => {
    const name = target();
    clearSnapshot();
    if (!valid(name)) { status.textContent = "Enter a design name."; return; }
    status.textContent = "Reading storage status…";
    const report = await observe(name, signal);
    if (!current()) return;
    snapshot = report; show(report); checked = true;
    status.textContent = receipt ? receiptMessage() + " " + (report.running === true ?
      "Compaction is running now." : sawRunning && report.running === false ?
      "This target previously reported running and now reports idle." :
      "This snapshot cannot establish whether that request completed.") : "Latest storage report from the server.";
    if (report.start === "s0") status.textContent += " No database timestamp is available for a compaction review.";
    sawRunning = report.running === true;
  });
  el("review").onclick = () => {
    if (!workspaceCurrent() || active || receipt || !reviewable(snapshot)) return;
    reviewed = true;
    el("warning").textContent = "Request compaction of " + label(snapshot.name) + "? " +
      (snapshot.name === null ? "Compaction can discard older revision bodies. " : "This rewrites the view index files for this design. ") +
      "The request applies to the current target at this name, including a same-name replacement.";
    controls(); el("cancel").focus();
  };
  el("cancel").onclick = () => { reviewed = false; controls(); el("review").focus(); };
  function acknowledged(wire) {
    try {
      const body = parseDocumentPage(wire);
      return member(body, "ok") === true && Object.keys(body).length === 1;
    } catch {
      return false;
    }
  }
  el("send").onclick = () => run(async (signal, current) => {
    if (!reviewed || !snapshot || receipt) return;
    const before = snapshot, name = before.name;
    reviewed = false; controls();
    status.textContent = "Checking the target before compaction…";
    const now = await observe(name, signal);
    if (!current()) return;
    if (!reviewable(now) || before.start !== now.start || before.signature !== now.signature) {
      clearSnapshot();
      status.textContent = "Target status changed. Refresh and review again.";
      return;
    }
    const path = root + "/_compact" + (name === null ? "" : "/" + encodeURIComponent(name));
    const {response, value} = await workspaceRequest(path, {method: "POST", signal,
      headers: {"Content-Type": "application/json", Accept: "application/json"}, body: "{}"}, boundedJsonText, () => {
      if (!current()) throw new Error("Maintenance panel closed.");
      const pending = {name, state: "sent"};
      sessionStorage.setItem(receiptKey, JSON.stringify(pending));
      receipt = pending;
      clearSnapshot();
    });
    if (!current()) return;
    if (response.status === 202 && acknowledged(value)) {
      const accepted = {name, state: "accepted"};
      sessionStorage.setItem(receiptKey, JSON.stringify(accepted));
      receipt = accepted;
    } else if ([400, 401, 403, 404].includes(response.status)) {
      sessionStorage.removeItem(receiptKey); receipt = null;
      status.textContent = "Server rejected compaction. HTTP " + response.status + ". Refresh before reviewing again.";
      return;
    }
    const outcome = receipt.state === "accepted" ? "" : " HTTP " + response.status + " did not confirm acceptance.";
    status.textContent = receiptMessage() + outcome + " Refresh to inspect the target. Completion has not been verified.";
  });
  el("dismiss").onclick = () => {
    if (active || !workspaceCurrent() || !receipt || !checked) return;
    try { sessionStorage.removeItem(receiptKey); }
    catch { status.textContent = "Unable to clear this tab’s request record."; return; }
    receipt = null;
    changed();
    status.textContent = "Request record cleared. Refresh for a new review.";
    el("read").focus();
  };
}
