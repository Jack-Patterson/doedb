"use strict";

function batchId(id) {
  return typeof id === "string" && editableId(id) && !id.startsWith("org.couchdb.user:") &&
    !/[\uD800-\uDFFF]/u.test(id) && new TextEncoder().encode(id).length <= 512;
}

function batchIds(ids) {
  return Array.isArray(ids) && ids.length >= 1 && ids.length <= 10 &&
    ids.every(batchId) && new Set(ids).size === ids.length;
}

function reviewBatch(text, replacing) {
  if (text.length > 262144 || new TextEncoder().encode(text).length > 262144) throw new Error();
  const docs = parseDocumentPage(text);
  if (!Array.isArray(docs) || !docs.length || docs.length > 10) throw new Error();
  const revisions = [];
  const ids = docs.map(doc => {
    const metadata = protocolFields(doc, name => name.startsWith("_") || ["new_edits", "all_or_nothing"].includes(name));
    if (Object.keys(metadata).length !== (replacing ? 2 : 1) || typeof metadata._id !== "string" || !metadata._id.startsWith("s"))
      throw new Error();
    if (replacing) {
      const rev = metadata._rev;
      if (typeof rev !== "string" || !rev.startsWith("s") || !nativeRevision(rev.slice(1)) ||
          revisionPosition(rev.slice(1)) < 1n || rev.endsWith("-")) throw new Error();
      revisions.push(rev.slice(1));
    }
    return metadata._id.slice(1);
  });
  if (!batchIds(ids)) throw new Error();
  return {ids, revisions, after: replacing ? docs.map(doc => formatDocument(doc, 0)) : null};
}

function batchOutcomes(response, ids, revisions) {
  if (!Array.isArray(response) || response.length !== ids.length) throw new Error();
  const labels = {conflict: "Conflict · no change", forbidden: "Rejected · forbidden",
    unauthorized: "Rejected · unauthorized", bad_request: "Rejected · invalid document"};
  return response.map((row, i) => {
    if (row?.id !== ids[i] || Object.keys(row).length !== 3) throw new Error();
    if (row.ok === true) {
      verifyRevisionAck(row, ids[i], revisions[i]);
      if (row.rev.endsWith("-")) throw new Error();
      return (revisions.length ? "Updated · " : "Created · ") + row.rev;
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

// Read only explicit current winners. Never request attachment bodies or filter out
// unknown reserved metadata: omitting such a field in a replacement could destroy it.
async function batchWinners(root, batch, request) {
  const before = [];
  let remaining = 262144;
  for (const [i, id] of batch.ids.entries()) {
    const url = root + "/" + encodeURIComponent(id) + "?conflicts=true&deleted_conflicts=true";
    const {response, value: wire} = await request(url, {}, undefined, res => boundedJsonText(res, remaining));
    if (response.status !== 200 || typeof wire !== "string") return null;
    const metadata = protocolFields(parseDocumentPage(wire), key => key.startsWith("_"));
    if (metadata._id !== "s" + id || metadata._rev !== "s" + batch.revisions[i]) return null;
    for (const [key, value] of Object.entries(metadata)) {
      if (key === "_id" || key === "_rev") continue;
      if (key === "_attachments" && Object.keys(attachmentStubs(value)).length === 0) continue;
      if (["_conflicts", "_deleted_conflicts"].includes(key) && Array.isArray(value) && !value.length) continue;
      return null;
    }
    remaining -= new TextEncoder().encode(wire).length;
    before.push(wire);
  }
  return before;
}

function enableBulkCreate(caller, verifyRoles) {
  if (!applicationDatabaseName(db) || doc !== null || partition !== null) return;
  const el = id => document.getElementById("bulk-" + id);
  const panel = el("create"), input = el("input"), status = el("status"), rows = el("rows");
  const receipt = "doedb-v2:bulk-create:" + JSON.stringify([caller, db]);
  const root = "../../" + encodeURIComponent(db);
  const mode = el("mode");
  const createHelp = el("help").textContent, createWarning = el("warning").textContent;
  let active, reviewed, observed;

  function describeMode() {
    const replacing = mode.value === "replace";
    el("help").textContent = replacing ?
      "Each replacement needs its existing _id and exact _rev. Maximum 256 KiB. Documents with attachments, conflicts or other reserved metadata are unavailable." :
      createHelp;
    el("warning").textContent = replacing ?
      "Replace the entire application body of each reviewed revision. Fields omitted from the replacement will be removed. Each document can succeed or fail independently. A competing edit or conflict may arrive after the last check." :
      createWarning;
    el("submit").textContent = replacing ? "Replace reviewed documents" : "Create reviewed documents";
  }
  function showComparisons(batch, before) {
    show(batch.ids, batch.revisions);
    for (const [i, row] of [...rows.children].entries()) {
      for (const [heading, wire] of [["Current body", before[i]], ["Proposed replacement", batch.after[i]]]) {
        const label = document.createElement("strong"), body = document.createElement("pre");
        label.textContent = heading;
        body.textContent = wire;
        body.setAttribute("aria-label", heading + " for " + batch.ids[i]);
        body.tabIndex = 0;
        row.append(label, body);
      }
    }
  }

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
      mode.disabled = true;
      status.textContent = "Batch submission requires a tab receipt. Storage is unavailable.";
      return;
    }
    input.readOnly = mode.disabled = !!active || pending !== null;
    el("review").hidden = pending !== null || !!reviewed;
    el("decision").hidden = pending !== null || !reviewed;
    el("observe").hidden = pending === null;
    el("ack").hidden = pending === null || !observed;
    for (const id of ["review", "submit", "back", "observe", "ack"]) el(id).disabled = !!active;
    status.textContent = message || (pending !== null ?
      "An earlier submission needs review. Read the current state of its IDs before submitting another batch." : "");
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
  describeMode();
  mode.onchange = () => { reset(); describeMode(); };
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
    async function request(url, options = {}, beforeSend, consume) {
      const {response, value} = await workspaceRequest(url, {...options, signal: c.signal,
        headers: {Accept: "application/json", ...(options.body ? {"Content-Type": "application/json"} : {})}},
      async res => {
        if ([200, 201].includes(res.status) && /^application\/json(?:;|$)/i.test(res.headers.get("Content-Type") || ""))
          return consume ? consume(res) : parseUnambiguousJson(await boundedJsonText(res));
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
    const replacing = mode.value === "replace";
    let batch;
    try { batch = reviewBatch(text, replacing); }
    catch {
      state("Enter 1–10 ordinary objects with distinct valid IDs (up to 512 UTF-8 bytes each), " +
        (replacing ? "each with its exact _rev and no other reserved fields" : "no reserved fields") + ", within 256 KiB.");
      return;
    }
    return run(async request => {
      if (sessionStorage.getItem(receipt) !== null) throw new Error();
      if (!await admitted(batch.ids, request)) return "Ordinary document submission is unconfirmed for these targets. No batch was sent.";
      const before = replacing ? await batchWinners(root, batch, request) : null;
      if (replacing && !before) return "Review unavailable. Check current revisions, conflicts, attachments and reserved fields. No batch was sent.";
      if (text !== input.value || replacing !== (mode.value === "replace")) throw new Error();
      reviewed = {text, batch, before};
      if (replacing) showComparisons(batch, before);
      else show(batch.ids);
      return "Review " + batch.ids.length + " document IDs for database “" + db + "”.";
    });
  };
  el("submit").onclick = () => {
    if (!reviewed || active) return;
    const {text, batch, before} = reviewed;
    const {ids, revisions} = batch;
    const marker = JSON.stringify(ids);
    const unchanged = () => text === input.value && Boolean(before) === (mode.value === "replace") && sessionStorage.getItem(receipt) === null;
    return run(async request => {
      reviewed = null;
      rows.replaceChildren();
      if (!unchanged()) throw new Error();
      if (!await admitted(ids, request)) return "Admission could not be confirmed. No batch was sent.";
      if (before) {
        const current = await batchWinners(root, batch, request);
        if (!current || current.some((wire, i) => wire !== before[i])) return "A current body or revision changed or is unavailable. Review again. No batch was sent.";
      }
      const {response, value} = await request(root + "/_bulk_docs", {method: "POST", body: '{"docs":' + text + '}'}, () => {
        if (!unchanged()) throw new Error();
        sessionStorage.setItem(receipt, marker);
      });
      if (response.status !== 201) return "Submission outcome unconfirmed (HTTP " + response.status + "). Check the reviewed IDs.";
      const labels = batchOutcomes(value, ids, revisions);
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
