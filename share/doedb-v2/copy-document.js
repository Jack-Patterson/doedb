"use strict";

function enableDocumentCopy(record, caller, initialRoles) {
  const el = id => document.getElementById("copy-" + id);
  const panel = el("doc"), status = el("status"), input = el("id");
  const revision = firstMember(record, "_rev").slice(1);
  const count = Object.keys(attachmentStubs(firstMember(record, "_attachments"))).length;
  const base = "../../" + encodeURIComponent(db);
  const receiptKey = "doedb-v2:copy:" + JSON.stringify([caller, db]);
  const roles = values => JSON.stringify([...new Set(values)].sort());
  const expectedRoles = roles(initialRoles);
  let controller, reviewed;
  function verifyRoles(report) {
    if (roles(report.roles) !== expectedRoles) {
      window.dispatchEvent(new CustomEvent("doedb-request-retired", {detail: "Your session roles changed."}));
      throw new Error();
    }
  }
  function reset() {
    controller?.abort();
    controller = null;
    reviewed = null;
    input.value = "";
    el("source").textContent = status.textContent = el("question").textContent = "";
    for (const id of ["entry", "decision", "check", "ack", "result"]) el(id).hidden = true;
    el("result").removeAttribute("href");
  }
  function close() { reset(); panel.open = false; }
  function uncertain(id) {
    el("decision").hidden = el("entry").hidden = el("ack").hidden = true;
    el("check").hidden = false;
    status.textContent = "Copy outcome unconfirmed for “" + id + "”. Read the destination before reviewing another copy.";
  }
  async function run(work) {
    if (controller || !panel.open || !workspaceCurrent()) return;
    const c = new AbortController();
    controller = c;
    const current = () => controller === c && panel.open && workspaceCurrent();
    const timer = setTimeout(() => c.abort(), 15000);
    async function request(url, method = "GET", headers = {}, beforeSend) {
      const result = await workspaceRequest(url, {method, headers, signal: c.signal}, res =>
        method !== "HEAD" && res.ok ? boundedJsonText(res).then(parseUnambiguousJson) : res.body?.cancel(),
      beforeSend, verifyRoles);
      if (!current() || c.signal.aborted) throw new Error();
      return result;
    }
    try {
      await work(request);
    } catch {
      if (current()) {
        el("entry").hidden = el("decision").hidden = el("ack").hidden = true;
        status.textContent = "Could not verify the operation. If submitted, its outcome is unconfirmed. Close and reopen to check the destination.";
      }
    } finally {
      clearTimeout(timer);
      if (controller === c) controller = null;
    }
  }
  async function eligible(request, id) {
    const {response, value} = await request("../../_doedb_capabilities/" + encodeURIComponent(db) +
      "?" + new URLSearchParams({doc_id: id}));
    return response.status === 200 && value?.version === 1 && value.document_submission === "admitted" &&
      Array.isArray(value.operations) && value.operations.includes("submit_document");
  }
  async function fresh(request, target) {
    if (!await eligible(request, doc) || !await eligible(request, target)) {
      status.textContent = "Copy unavailable for this session or document route. Reopen after reviewing access.";
      return false;
    }
    const {response} = await request(base + "/" + encodeURIComponent(doc), "HEAD");
    if (response.status !== 200 || response.headers.get("ETag") !== '"' + revision + '"') {
      status.textContent = "The source revision or access changed. Reload the document before copying.";
      return false;
    }
    return true;
  }
  const sourceLabel = db + " / " + doc + " · revision " + revision + " · " + count +
    (count === 1 ? " attachment" : " attachments");
  function open() {
    reset();
    run(async request => {
      status.textContent = "Checking the source…";
      if (!await eligible(request, doc)) {
        status.textContent = "Copy unavailable. The server has not confirmed ordinary document submission for this source.";
        return;
      }
      const receipt = sessionStorage.getItem(receiptKey);
      if (receipt !== null) {
        if (!editableId(receipt) || !await eligible(request, receipt)) {
          status.textContent = "A previous copy needs review. Destination status is unavailable for this session.";
          return;
        }
        uncertain(receipt);
        return;
      }
      el("source").textContent = sourceLabel;
      el("entry").hidden = false;
      status.textContent = "For IDs with a partition prefix, keep the same prefix.";
    });
  }
  function present(id) {
    el("result").href = route({db, doc: id});
    el("result").hidden = false;
  }
  panel.hidden = false;
  panel.ontoggle = () => { if (panel.open) open(); else reset(); };
  onWorkspaceExit(close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  el("review").onclick = () => run(async request => {
    const target = input.value;
    const prefix = id => id.includes(":") ? id.slice(0, id.indexOf(":") + 1) : "";
    if (!editableId(target) || /[\uD800-\uDFFF]/u.test(target) || target === doc || prefix(target) !== prefix(doc)) {
      status.textContent = "Choose a different ordinary document ID with the same partition prefix, if present.";
      input.focus();
      return;
    }
    el("entry").hidden = true;
    status.textContent = "Checking source and destination…";
    if (!await fresh(request, target)) return;
    const {response} = await request(base + "/" + encodeURIComponent(target), "HEAD");
    if (response.status !== 404) {
      status.textContent = response.status === 200 ? "A live document already has that ID." :
        "Could not check the destination (HTTP " + response.status + ").";
      el("entry").hidden = response.status !== 200;
      return;
    }
    reviewed = target;
    el("question").textContent = "Copy the displayed revision to “" + target +
      "”? The destination has its own revision history.";
    status.textContent = "No live destination was returned at review.";
    el("decision").hidden = false;
    el("cancel").focus();
  });
  el("cancel").onclick = () => {
    if (controller) return;
    reviewed = null;
    el("decision").hidden = true;
    el("entry").hidden = false;
    status.textContent = "Copy canceled.";
    input.focus();
  };
  el("confirm").onclick = () => run(async request => {
    const target = reviewed;
    if (!target || sessionStorage.getItem(receiptKey) !== null) return;
    reviewed = null;
    el("decision").hidden = true;
    status.textContent = "Rechecking the source before copying…";
    if (!await fresh(request, target)) return;
    const {response, value} = await request(base + "/" + encodeURIComponent(doc) + "?" +
      new URLSearchParams({rev: revision}), "COPY", {Destination: encodeURIComponent(target)}, () => {
      if (!panel.open || sessionStorage.getItem(receiptKey) !== null) throw new Error();
      sessionStorage.setItem(receiptKey, target);
    });
    if (response.status === 201) {
      verifyRevisionAck(value, target, null, response.headers.get("ETag"));
      sessionStorage.removeItem(receiptKey);
      status.textContent = "Copied to “" + target + "” at revision " + value.rev + ".";
      present(target);
    } else if ([400, 401, 403, 404, 409].includes(response.status)) {
      sessionStorage.removeItem(receiptKey);
      status.textContent = response.status === 409 ? "The server reported a conflict (HTTP 409). The destination was not overwritten." :
        "The server rejected the copy (HTTP " + response.status + "). Close and reopen to review.";
    } else uncertain(target);
  });
  el("check").onclick = () => run(async request => {
    const target = sessionStorage.getItem(receiptKey);
    if (target === null) return;
    const {response} = await request(base + "/" + encodeURIComponent(target), "HEAD");
    const etag = response.headers.get("ETag");
    if (response.status === 200 && etag?.startsWith('"') && etag.endsWith('"') && nativeRevision(etag.slice(1, -1))) {
      status.textContent = "“" + target + "” exists now at revision " + etag.slice(1, -1) +
        ". This observation does not establish who created it.";
      present(target);
    } else if (response.status === 404) {
      status.textContent = "No live destination was returned. The earlier request may still be in flight.";
    } else { uncertain(target); return; }
    el("ack").hidden = false;
  });
  el("ack").onclick = () => {
    if (controller || el("ack").hidden) return;
    run(async () => {
      await verifyWorkspaceCaller(workspaceGeneration, controller.signal, verifyRoles);
      if (!controller || controller.signal.aborted || !panel.open) return;
      sessionStorage.removeItem(receiptKey);
      close();
    });
  };
}
