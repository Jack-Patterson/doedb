"use strict";

function enableAttachments(record, caller) {
  const field = name => document.getElementById("attachment-" + name);
  const panel = document.getElementById("attachments");
  const revision = firstMember(record, "_rev")?.slice(1);
  if (!revision || firstMember(record, "_id") !== "s" + doc) return;
  const documentUrl = "../../" + encodeURIComponent(db) + "/" + encodeURIComponent(doc);
  const receipt = "doedb-v2:attachment:" + JSON.stringify([caller, db, doc]);
  const limit = 8 * 1024 * 1024;
  const picker = field("picker"), file = field("file"), status = field("status");
  let active, proposal, metadata = new Map();
  const selected = () => metadata.get(picker.value);
  const safeName = name => routableDatabase(name) && !name.startsWith("_");
  const endpoint = name => documentUrl + "/" + encodeURIComponent(name) + "?rev=" + encodeURIComponent(revision);
  function reset() {
    active?.abort();
    active = null;
    proposal = null;
    metadata.clear();
    picker.replaceChildren();
    file.value = "";
    for (const id of ["data", "review", "reload", "ack"]) field(id).hidden = true;
    for (const id of ["question", "meta", "revision", "status"]) field(id).textContent = "";
  }
  function refreshControls() {
    const current = selected(), upload = file.files[0];
    const pending = sessionStorage.getItem(receipt) !== null;
    file.disabled = pending;
    field("meta").textContent = current ? current.type + " · " + current.size + " bytes" +
      (current.digest ? "\n" + current.digest : "") : "No attachments on this revision.";
    field("download").disabled = !current || !safeName(picker.value) || Number(current.size) > limit;
    field("remove").disabled = pending || !current || !safeName(picker.value);
    field("replace").disabled = field("remove").disabled || !upload || upload.size > limit;
    field("add").disabled = pending || !upload || upload.size > limit || !safeName(upload.name) || metadata.has(upload.name);
    if (upload) status.textContent = upload.size > limit ? "Choose a file of 8 MiB or less." :
      metadata.has(upload.name) ? "That upload name already exists. Select the target to review a replacement." : "";
  }
  function reloadRequired(message) {
    reset();
    status.textContent = message;
    field("reload").hidden = false;
  }
  field("reload").onclick = () => location.reload();
  async function fresh(controller) {
    const {response, value} = await workspaceRequest(documentUrl, {headers: {Accept: "application/json"}, signal: controller.signal});
    if (response.status !== 200) throw new Error("Document read returned HTTP " + response.status + ".");
    const body = parseDocumentPage(value);
    if (active !== controller || !panel.open) throw new Error("Read canceled.");
    const metadata = documentMetadata(body, doc);
    if (metadata._deleted !== undefined && metadata._deleted !== false) throw new Error("Expected a live document.");
    return body;
  }
  const sameRevision = body => firstMember(body, "_rev") === "s" + revision;
  async function run(task) {
    if (active || !panel.open || document.hidden) return;
    const controller = new AbortController();
    active = controller;
    const timer = setTimeout(() => controller.abort(), 30000);
    field("controls").disabled = true;
    field("confirm").disabled = field("cancel").disabled = field("ack").disabled = true;
    try {
      await task(controller);
    } catch (err) {
      if (active === controller) reloadRequired(err.message + " Reload and review the server revision.");
    } finally {
      clearTimeout(timer);
      if (active === controller) {
        active = null;
        field("controls").disabled = Boolean(proposal);
        field("confirm").disabled = field("cancel").disabled = field("ack").disabled = false;
      }
    }
  }
  async function inspect(controller) {
    status.textContent = "Reading attachment information…";
    const body = await fresh(controller);
    if (!sameRevision(body)) throw new Error("The document revision changed.");
    const stubs = firstMember(body, "_attachments") ?? {};
    for (const [key, stub] of Object.entries(stubs)) {
      const name = originalKey(key);
      metadata.set(name, {type: firstMember(stub, "content_type")?.slice(1) || "Unknown type",
        size: firstMember(stub, "length"), digest: firstMember(stub, "digest")?.slice(1)});
      picker.add(new Option(name, name));
    }
    field("revision").textContent = "Revision " + revision;
    field("data").hidden = false;
    refreshControls();
    const pending = JSON.parse(sessionStorage.getItem(receipt));
    field("controls").hidden = false;
    field("ack").hidden = !pending;
    status.textContent = pending ? "Previous request: " + pending.operation + " “" + pending.name +
      "” on revision " + pending.revision + ". Review this refreshed list before another change." :
      "Download files up to 8 MiB. Changes affect the displayed document revision.";
  }
  panel.hidden = false;
  panel.ontoggle = () => {
    reset();
    if (panel.open && !document.hidden) run(inspect);
  };
  function suspend() { panel.open = false; reset(); }
  onWorkspaceExit(suspend);
  window.addEventListener("pageshow", event => { if (event.persisted) suspend(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  picker.onchange = file.onchange = refreshControls;
  field("ack").onclick = () => run(async controller => {
    if (!sameRevision(await fresh(controller))) throw new Error("The revision changed again.");
    sessionStorage.removeItem(receipt);
    field("ack").hidden = true;
    status.textContent = "Review completed.";
    refreshControls();
  });
  field("download").onclick = () => run(async controller => {
    const name = picker.value;
    if (!selected() || !safeName(name)) return;
    if (!sameRevision(await fresh(controller))) throw new Error("The document revision changed.");
    const {value: chunks} = await workspaceRequest(endpoint(name), {signal: controller.signal}, boundedDownload);
    if (active !== controller) return;
    const url = URL.createObjectURL(new Blob(chunks, {type: "application/octet-stream"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = name.replace(/[\\/]/g, "_");
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    status.textContent = "Download started.";
  });
  async function boundedDownload(response) {
    if (response.status !== 200) throw new Error("Download returned HTTP " + response.status + ".");
    const reader = response.body.getReader(), chunks = [];
    let bytes = 0;
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      bytes += value.length;
      if (bytes > limit) { await reader.cancel(); throw new Error("Download exceeds 8 MiB."); }
      chunks.push(value);
    }
    return chunks;
  }
  function review(operation) {
    if (active || proposal || field("data").hidden) return;
    if (sessionStorage.getItem(receipt) !== null) {
      status.textContent = "Review the refreshed revision before requesting another change.";
      field("ack").focus();
      return;
    }
    const source = file.files[0], name = operation === "Upload" ? source?.name : picker.value;
    if (!name || !safeName(name) || (operation !== "Remove" && (!source || source.size > limit)) ||
        (operation === "Upload" ? metadata.has(name) : !metadata.has(name))) return;
    proposal = {operation, source, name};
    field("question").textContent = operation + " attachment “" + name + "” on " + db + " / " + doc +
      "\nRevision " + revision + (operation === "Remove" ? "" :
        "\nFrom “" + source.name + "” · " + source.size + " bytes · " + (source.type || "application/octet-stream"));
    field("controls").disabled = true;
    field("review").hidden = false;
    field("cancel").focus();
  }
  for (const [id, op] of [["add", "Upload"], ["replace", "Replace"], ["remove", "Remove"]])
    field(id).onclick = () => review(op);
  field("cancel").onclick = () => {
    proposal = null;
    field("controls").disabled = false;
    field("review").hidden = true;
    (file.files[0] ? file : picker).focus();
  };
  field("confirm").onclick = () => run(async controller => {
    if (!proposal || sessionStorage.getItem(receipt) !== null) return;
    const {operation, source, name} = proposal;
    const current = await fresh(controller);
    if (!sameRevision(current)) throw new Error("The document revision changed. Nothing sent.");
    const stubs = attachmentStubs(firstMember(current, "_attachments"));
    if ((operation === "Upload") === Object.hasOwn(stubs, name)) throw new Error("Attachment inventory changed. Nothing sent.");
    if (operation === "Upload") {
      // The attachment PUT also replaces existing bytes. Check the exact name
      // at the reviewed revision before offering it to the same native write.
      const {response} = await workspaceRequest(endpoint(name), {method: "HEAD", signal: controller.signal});
      if (response.status !== 404) throw new Error("Could not confirm an unused attachment name. Nothing sent.");
    }
    const deleting = operation === "Remove";
    status.textContent = "Sending attachment change…";
    try {
      const options = deleting ? {method: "DELETE"} :
        {method: "PUT", body: source, headers: {"Content-Type": source.type || "application/octet-stream"}};
      const {response, value} = await workspaceRequest(endpoint(name), {...options, signal: controller.signal},
        undefined, () => sessionStorage.setItem(receipt, JSON.stringify({operation, name, revision})));
      if (active !== controller) return;
      if ([400, 401, 403, 404, 409, 413, 415].includes(response.status)) {
        reloadRequired("Server returned HTTP " + response.status + ". Reload and review the document.");
        return;
      }
      if (![200, 201].includes(response.status)) throw new Error();
      const ack = parseUnambiguousJson(value);
      verifyRevisionAck(ack, doc, revision);
      const current = await fresh(controller);
      if (firstMember(current, "_rev") !== "s" + ack.rev) throw new Error();
      sessionStorage.removeItem(receipt);
      location.reload();
    } catch {
      if (active === controller) reloadRequired("Outcome unconfirmed. Reload and inspect the server revision before another change.");
    }
  });
}
