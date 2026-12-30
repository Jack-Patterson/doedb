"use strict";

function batchId(id) {
  return typeof id === "string" && editableId(id) && !id.startsWith("org.couchdb.user:") &&
    !/[\uD800-\uDFFF]/u.test(id) && new TextEncoder().encode(id).length <= 512;
}

function batchIds(ids) {
  return Array.isArray(ids) && ids.length >= 1 && ids.length <= 10 &&
    ids.every(batchId) && new Set(ids).size === ids.length;
}

function reviewBatch(text) {
  if (text.length > 262144 || new TextEncoder().encode(text).length > 262144) throw new Error();
  const docs = parseDocumentPage(text);
  if (!Array.isArray(docs) || !docs.length || docs.length > 10) throw new Error();
  const ids = docs.map(doc => {
    const metadata = protocolFields(doc, name => name.startsWith("_") || ["new_edits", "all_or_nothing"].includes(name));
    if (Object.keys(metadata).length !== 1 || typeof metadata._id !== "string" || !metadata._id.startsWith("s"))
      throw new Error();
    return metadata._id.slice(1);
  });
  if (!batchIds(ids)) throw new Error();
  return ids;
}

function batchOutcomes(response, ids) {
  if (!Array.isArray(response) || response.length !== ids.length) throw new Error();
  const labels = {conflict: "Conflict · no change", forbidden: "Rejected · forbidden",
    unauthorized: "Rejected · unauthorized", bad_request: "Rejected · invalid document"};
  return response.map((row, i) => {
    if (row?.id !== ids[i] || Object.keys(row).length !== 3) throw new Error();
    if (row.ok === true) {
      verifyRevisionAck(row, ids[i]);
      if (row.rev.endsWith("-")) throw new Error();
      return "Created · " + row.rev;
    }
    if (typeof row.error !== "string" || !Object.hasOwn(labels, row.error) || typeof row.reason !== "string") throw new Error();
    return labels[row.error];
  });
}

function batchObservations(reply, ids) {
  if (!Array.isArray(reply?.rows) || reply.rows.length !== ids.length) throw new Error();
  return reply.rows.map((row, i) => {
    if (row?.key !== ids[i]) throw new Error();
    if (row.error === "not_found" && Object.keys(row).length === 2) return "No row reported";
    if (row.id !== ids[i] || Object.keys(row).length !== 3 || !nativeRevision(row.value?.rev) ||
        revisionPosition(row.value.rev) < 1n || row.value.rev.endsWith("-")) throw new Error();
    if (Object.keys(row.value).length === 1) return "Live · " + row.value.rev;
    if (Object.keys(row.value).length === 2 && row.value.deleted === true) return "Deleted · " + row.value.rev;
    throw new Error();
  });
}

function enableBulkCreate(caller, verifyRoles) {
  if (!applicationDatabaseName(db) || doc !== null || partition !== null) return;
  const el = id => document.getElementById("bulk-" + id);
  const panel = el("create"), input = el("input"), status = el("status"), rows = el("rows");
  const receipt = "doedb-v2:bulk-create:" + JSON.stringify([caller, db]);
  const root = "../../" + encodeURIComponent(db);
  let active, reviewed, observed;

  function show(ids, labels) {
    rows.replaceChildren(...ids.map((id, i) => {
      const li = document.createElement("li"), name = document.createElement("code");
      name.textContent = id;
      li.append(name);
      if (labels) li.append(" · " + labels[i]);
      return li;
    }));
  }
  function state(message = "") {
    let pending;
    try { pending = sessionStorage.getItem(receipt); }
    catch {
      el("review").hidden = el("decision").hidden = el("observe").hidden = el("ack").hidden = true;
      status.textContent = "Batch creation requires a tab receipt. Storage is unavailable.";
      return;
    }
    input.readOnly = !!active || pending !== null;
    el("review").hidden = pending !== null || !!reviewed;
    el("decision").hidden = pending !== null || !reviewed;
    el("observe").hidden = pending === null;
    el("ack").hidden = pending === null || !observed;
    for (const id of ["review", "submit", "back", "observe", "ack"]) el(id).disabled = !!active;
    status.textContent = message || (pending !== null ?
      "An earlier submission needs review. Read the current state of its IDs before creating another batch." : "");
  }
  function reset(clearDraft = false) {
    active?.abort();
    active = reviewed = observed = null;
    rows.replaceChildren();
    if (clearDraft) input.value = "";
    state();
  }
  function close(clearDraft = false) {
    reset(clearDraft);
    panel.open = false;
  }
  window.addEventListener("beforeunload", event => {
    if (!workspaceRetired.signal.aborted && input.value) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  panel.hidden = false;
  el("scope").textContent = "Database · " + db + " · Database-wide";
  panel.ontoggle = () => { if (!panel.open) reset(); else state(); };
  onWorkspaceExit(() => close(true));
  window.addEventListener("pageshow", e => { if (e.persisted) close(true); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  input.oninput = () => { if (!active) reset(); };
  el("back").onclick = () => { reset(); input.focus(); };

  function idsInReceipt() {
    const saved = sessionStorage.getItem(receipt);
    if (!saved || saved.length > 32768) throw new Error();
    const ids = JSON.parse(saved);
    if (!batchIds(ids) || JSON.stringify(ids) !== saved) throw new Error();
    return ids;
  }
  async function run(task) {
    if (active || !panel.open || !workspaceCurrent()) return;
    const c = new AbortController(), generation = workspaceGeneration;
    const current = () => active === c && !c.signal.aborted && panel.open && workspaceCurrent(generation);
    active = c;
    const timer = setTimeout(() => c.abort(), 30000);
    state("Checking current access…");
    async function request(url, options = {}, beforeSend) {
      const {response, value} = await workspaceRequest(url, {...options, signal: c.signal,
        headers: {Accept: "application/json", ...(options.body ? {"Content-Type": "application/json"} : {})}},
      async res => {
        if ([200, 201].includes(res.status) && /^application\/json(?:;|$)/i.test(res.headers.get("Content-Type") || ""))
          return parseUnambiguousJson(await boundedJsonText(res));
        await res.body?.cancel();
      }, () => {
        if (!current()) throw new Error();
        beforeSend?.();
      }, verifyRoles);
      if (!current()) throw new Error();
      return {response, value};
    }
    let message;
    try { message = await task(request, c, current); }
    catch {
      if (active === c) {
        rows.replaceChildren();
        reviewed = observed = null;
        message = "Could not verify this operation. Check any pending submission before starting another.";
      }
    } finally {
      clearTimeout(timer);
      if (active === c) {
        active = null;
        state(message);
      }
    }
  }
  async function admitted(ids, request) {
    for (const id of ids) {
      const {response, value} = await request("../../_doedb_capabilities/" + encodeURIComponent(db) +
        "?" + new URLSearchParams({doc_id: id}));
      if (response.status !== 200 || documentEditHint(value) !== "submit" ||
          !Array.isArray(value.operations) || !value.operations.includes("submit_document")) return false;
    }
    return true;
  }
  el("review").onclick = () => {
    if (active) return;
    reset();
    const text = input.value;
    let ids;
    try { ids = reviewBatch(text); }
    catch { state("Enter 1–10 ordinary objects with distinct valid IDs (up to 512 UTF-8 bytes each), no reserved fields, within 256 KiB."); return; }
    return run(async request => {
      if (sessionStorage.getItem(receipt) !== null) throw new Error();
      if (!await admitted(ids, request)) return "Ordinary document submission is unconfirmed for these targets. No batch was sent.";
      if (text !== input.value) throw new Error();
      reviewed = {text, ids};
      show(ids);
      return "Review " + ids.length + " document IDs for database “" + db + "”.";
    });
  };
  el("submit").onclick = () => {
    if (!reviewed || active) return;
    const {text, ids} = reviewed;
    const marker = JSON.stringify(ids);
    return run(async request => {
      reviewed = null;
      if (text !== input.value || sessionStorage.getItem(receipt) !== null) throw new Error();
      if (!await admitted(ids, request)) return "Admission could not be confirmed. No batch was sent.";
      const {response, value} = await request(root + "/_bulk_docs", {method: "POST", body: '{"docs":' + text + '}'}, () => {
        if (input.value !== text || sessionStorage.getItem(receipt) !== null) throw new Error();
        sessionStorage.setItem(receipt, marker);
      });
      if (response.status !== 201) return "Submission outcome unconfirmed (HTTP " + response.status + "). Check the reviewed IDs.";
      const labels = batchOutcomes(value, ids);
      if (sessionStorage.getItem(receipt) !== marker) throw new Error();
      sessionStorage.removeItem(receipt);
      show(ids, labels);
      return "Server outcomes for this batch. A new submission requires a new review.";
    });
  };
  el("observe").onclick = () => run(async request => {
    observed = null;
    rows.replaceChildren();
    const ids = idsInReceipt();
    const {response, value} = await request(root + "/_all_docs", {method: "POST", body: JSON.stringify({keys: ids})});
    if (response.status !== 200) return "Could not read the current IDs (HTTP " + response.status + "). The receipt is retained.";
    const labels = batchObservations(value, ids);
    if (sessionStorage.getItem(receipt) !== JSON.stringify(ids)) throw new Error();
    show(ids, labels);
    observed = JSON.stringify(ids);
    return "Current observations only. A request may still finish. The database name can be reused, and these rows do not identify who wrote them.";
  });
  el("ack").onclick = () => run(async (_, c, current) => {
    await verifyWorkspaceCaller(workspaceGeneration, c.signal, verifyRoles);
    if (!current() || !observed || sessionStorage.getItem(receipt) !== observed) throw new Error();
    sessionStorage.removeItem(receipt);
    observed = null;
    return "Receipt acknowledged. Review your draft separately before any new submission.";
  });
}
