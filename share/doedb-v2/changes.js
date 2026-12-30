"use strict";

function changesPage(wire, since, limit) {
  const integer = value => typeof value === "string" && /^(0|[1-9]\d*)$/.test(value);
  function sequence(value) {
    if (integer(value)) return value;
    if (typeof value === "string" && value.startsWith("s") && value.length > 1 &&
        !/[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(value)) return value.slice(1);
    throw new Error();
  }
  const envelope = protocolFields(parseDocumentPage(wire));
  const {results, pending} = envelope;
  const last = sequence(envelope.last_seq);
  if (envelope.error !== undefined || !Array.isArray(results) || results.length > limit ||
      (pending != null && !integer(pending)) ||
      (last === since && (results.length || (pending != null && pending !== "0")))) throw new Error();
  const rows = results.map(record => {
    const row = protocolFields(record);
    const id = rowId(row);
    if (/[\uD800-\uDFFF]/u.test(id) || row.doc !== undefined || row.error !== undefined ||
        (row.deleted !== undefined && typeof row.deleted !== "boolean") ||
        !Array.isArray(row.changes) || row.changes.length !== 1) throw new Error();
    const {rev} = protocolFields(row.changes[0]);
    if (typeof rev !== "string" || !rev.startsWith("s") || !nativeRevision(rev.slice(1))) throw new Error();
    return {id, rev: rev.slice(1), seq: sequence(row.seq), deleted: row.deleted === true};
  });
  return {rows, last, pending};
}

function enableChanges(initialRoles) {
  const roleSet = roles => JSON.stringify([...new Set(roles)].sort());
  const expectedRoles = roleSet(initialRoles);
  function verifyRoles(report) {
    if (roleSet(report.roles) !== expectedRoles) {
      window.dispatchEvent(new CustomEvent("doedb-request-retired", {detail: "Your session roles changed."}));
      throw new Error();
    }
  }
  const get = id => document.getElementById("changes" + id);
  const panel = get(""), status = get("-status"), rows = get("-rows");
  const start = get("-start"), next = get("-next"), checkpoint = get("-checkpoint");
  const limit = 20;
  let active, cursor;
  function clear() {
    rows.replaceChildren();
    checkpoint.open = false;
    checkpoint.hidden = true;
    get("-cursor").textContent = "";
    next.hidden = true;
    cursor = null;
  }
  function close() {
    active?.abort();
    active = null;
    clear();
    panel.open = false;
    start.textContent = "Read first page";
    start.removeAttribute("aria-disabled");
    status.textContent = "";
  }
  panel.hidden = false;
  get("-classic").href = "../#database/" + encodeURIComponent(db) + "/_changes";
  panel.ontoggle = () => { if (!panel.open) close(); };
  onWorkspaceExit(close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  window.addEventListener("pageshow", event => { if (event.persisted) close(); });

  async function readPage(since) {
    if (since === null || active || !panel.open || !workspaceCurrent()) return;
    const controller = new AbortController();
    active = controller;
    const fromNext = document.activeElement === next;
    clear();
    start.setAttribute("aria-disabled", "true");
    if (fromNext) start.focus();
    status.textContent = "Reading database changes…";
    const timer = setTimeout(() => controller.abort(), 12000);
    try {
      const query = new URLSearchParams({feed: "normal", style: "main_only", limit: String(limit), since});
      const {response, value} = await workspaceRequest("../../" + encodeURIComponent(db) + "/_changes?" + query,
        {signal: controller.signal, headers: {Accept: "application/json"}},
        res => res.status === 200 ? boundedJsonText(res) : res.body?.cancel(), undefined, verifyRoles);
      if (active !== controller || !workspaceCurrent() || !panel.open) return;
      if (controller.signal.aborted) {
        status.textContent = "The changes request timed out. Read a fresh page to continue.";
        return;
      }
      if (response.status !== 200) {
        status.textContent = response.status === 401 || response.status === 403 ?
          "The server denied access to this database feed (HTTP " + response.status + ")." :
          "Could not read database changes (HTTP " + response.status + ").";
        return;
      }
      const page = changesPage(value, since, limit);
      for (const row of page.rows) {
        const li = document.createElement("li"), meta = document.createElement("small");
        const sequence = document.createElement("details"), summary = document.createElement("summary");
        summary.textContent = "Row sequence";
        sequence.append(summary, document.createTextNode(row.seq));
        meta.textContent = (row.deleted ? "Deleted" : "Live") + " · " + row.rev;
        li.append(row.deleted ? document.createTextNode(row.id) : link(row.id, route({db, doc: row.id})), meta, sequence);
        rows.append(li);
      }
      cursor = page.last;
      get("-cursor").textContent = cursor;
      checkpoint.hidden = false;
      next.textContent = page.pending === "0" ? "Check for newer changes" : "Read next page";
      next.hidden = false;
      start.textContent = "Restart from beginning";
      status.textContent = (page.rows.length ? page.rows.length + (page.rows.length === 1 ? " change row." : " change rows.") :
        "No change rows on this page.") + (page.pending == null ? " Pending count unavailable." : " Pending at read: " + page.pending + ".");
    } catch {
      if (active === controller && workspaceCurrent() && panel.open)
        status.textContent = "Could not read a complete changes page. Check the connection or open the feed in classic.";
    } finally {
      clearTimeout(timer);
      if (active === controller) { active = null; start.removeAttribute("aria-disabled"); }
    }
  }
  start.onclick = () => readPage("0");
  next.onclick = () => readPage(cursor);
}
