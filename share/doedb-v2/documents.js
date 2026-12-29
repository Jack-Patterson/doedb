"use strict";

function editableId(id) {
  return routableDatabase(id) && !id.startsWith("_");
}

// A separate cookie-authenticated request verifies the name captured when
// this workspace loaded. The server authorizes the subsequent mutation.
async function checkActionCaller(caller) {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  window.addEventListener("pagehide", cancel);
  document.addEventListener("visibilitychange", cancel);
  try {
    const name = await sessionName(controller);
    return name === caller ? "verified" : "denied";
  } catch {
    return "unverified";
  } finally {
    window.removeEventListener("pagehide", cancel);
    document.removeEventListener("visibilitychange", cancel);
  }
}

function enableNewDocument(caller) {
  const button = document.getElementById("new-document");
  button.hidden = false;
  button.onclick = async () => {
    if (button.disabled) return;
    button.disabled = true;
    const status = await checkActionCaller(caller);
    button.disabled = false;
    if (status === "verified") openDocumentEditor(caller);
    else {
      button.textContent = "Reload database to check current access";
      button.onclick = () => location.reload();
    }
  };
}

// The v1 hint describes ordinary PUT admission for this ID only.
function documentEditHint(report) {
  if (report?.version === 1) {
    if (report.document_submission === "admitted") return "submit";
    if (report.document_submission === "not_admitted") return "read";
  }
  return "unknown";
}

function enableExistingDocument(record, caller) {
  const button = document.getElementById("edit-document");
  const note = document.getElementById("edit-hint");
  const reload = document.getElementById("reload-document");
  reload.onclick = () => location.reload();
  const copy = {
    checking: "Checking edit availability…",
    read: "The server reports that this session cannot submit edits to this document.",
    submit: "The server advertises submitting edits and checks each change when you send it.",
    unknown: "Edit capability unavailable. You can try editing. The server checks each change.",
    unverified: "Could not verify the current session. Reopen the document to check current access.",
    denied: "Reopen the document to check current access."
  };
  const url = new URL("../../_doedb_capabilities/" + encodeURIComponent(db), location.href);
  url.searchParams.set("doc_id", doc);
  let active;
  const hint = {state: "checking", onChange: null, invalidate};
  function apply(state) {
    hint.state = state;
    note.textContent = copy[state];
    reload.hidden = state !== "unverified" && state !== "denied";
    button.disabled = state === "checking" || !reload.hidden;
    button.textContent = state === "read" ? "Review document" : "Edit document";
    hint.onChange?.(state, copy[state]);
  }
  function invalidate(state) {
    active?.abort();
    active = null;
    apply(state);
  }
  async function refresh() {
    if (!reload.hidden) return;
    invalidate("checking");
    const capability = new AbortController();
    active = capability;
    const state = documentEditHint(await readTimedJson(url, capability).catch(() => null));
    if (active !== capability) return;
    // Verify the caller after all asynchronous document and hint reads, even
    // when the endpoint is missing. No hint establishes the session identity.
    const session = new AbortController();
    active = session;
    const name = await sessionName(session).catch(() => undefined);
    if (active !== session) return;
    active = null;
    if (name === undefined) apply("unverified");
    else apply(name === caller ? state : "denied");
    return name === caller;
  }
  function suspend() {
    if (reload.hidden) invalidate("checking");
  }
  button.hidden = note.hidden = false;
  button.onclick = async () => {
    if (!button.disabled && await refresh() && !button.disabled) openDocumentEditor(caller, record, hint);
  };
  window.addEventListener("pagehide", suspend);
  window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) suspend();
    else refresh();
  });
  refresh();
}

function openDocumentEditor(caller, record, hint) {
  const get = id => document.getElementById(id);
  const dialog = get("document-editor");
  if (dialog.open) return;
  const draft = get("draft");
  const idInput = get("document-id");
  const controls = get("editor-fields");
  const message = get("editor-message");
  const confirmation = get("delete-confirmation");
  const editing = record !== undefined;
  const members = Object.entries(record ?? {});
  const fields = Object.fromEntries(members.filter(([key]) => !originalKey(key).startsWith("_")));
  const metadata = members.filter(([key]) => originalKey(key).startsWith("_"));
  const hasUnknownMetadata = metadata.some(([key]) => !["_id", "_rev", "_attachments"].includes(originalKey(key)));
  const attachments = editing && firstMember(record, "_attachments");
  const revision = editing && firstMember(record, "_rev").slice(1);
  const initial = editing ? formatDocument(fields) : "{}";
  let busy = false;
  let stale = false;
  function generatedId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(16)),
      byte => byte.toString(16).padStart(2, "0")).join("");
  }
  get("generate-id").onclick = () => {
    if (idInput.value && !idInput.value.endsWith(":")) {
      message.textContent = "Clear the ID or enter a partition prefix ending in a colon to generate an ID.";
    } else {
      idInput.value += generatedId();
      message.textContent = "Generated a document ID.";
    }
    idInput.focus();
  };

  get("editor-heading").textContent = editing ? "Edit document" : "New document";
  get("editor-context").textContent = editing ? doc + " · Revision " + revision : db;
  get("create-id").hidden = editing;
  idInput.value = "";
  draft.value = initial;
  const count = attachments ? Object.keys(attachments).length : 0;
  get("metadata-note").textContent = "DoeDB manages fields beginning with an underscore." +
    (count ? " Saving keeps " + count + (count === 1 ? " attachment." : " attachments.") : "");
  confirmation.hidden = true;
  get("conflict-actions").hidden = true;
  get("delete-document").hidden = !editing;
  controls.disabled = hasUnknownMetadata;
  message.textContent = hasUnknownMetadata ? "This document has additional server metadata. Use the classic interface to edit it." : "";
  get("latest-document").href = location.href;
  get("close-editor").textContent = "Close editor";

  function clearFeedback() {
    if (!stale && !busy) message.textContent = "";
  }
  idInput.oninput = clearFeedback;
  draft.oninput = clearFeedback;

  function dirty() {
    return draft.value !== initial || idInput.value !== "";
  }
  function warnBeforeLeaving(event) {
    if (dirty() || busy) {
      event.preventDefault();
      event.returnValue = "";
    }
  }
  function close() {
    if (busy || (dirty() && !window.confirm("Discard your unsaved changes?"))) return;
    if (stale) {
      window.removeEventListener("beforeunload", warnBeforeLeaving);
      const latest = new URL(get("latest-document").href);
      if (doc === latest.searchParams.get("doc")) location.reload();
      else location.replace(latest.href);
    } else {
      dialog.close();
    }
  }
  window.addEventListener("beforeunload", warnBeforeLeaving);
  dialog.onclose = () => {
    window.removeEventListener("beforeunload", warnBeforeLeaving);
    if (hint) hint.onChange = null;
  };
  dialog.oncancel = event => { event.preventDefault(); close(); };
  get("close-editor").onclick = close;
  get("delete-document").onclick = () => {
    confirmation.hidden = false;
    controls.disabled = true;
    get("delete-question").textContent = "Delete revision " + revision + " of " + doc +
      "? Other live revisions and their attachments can remain.";
    get("cancel-delete").focus();
  };
  get("cancel-delete").onclick = () => {
    if (busy || stale) return;
    confirmation.hidden = true;
    controls.disabled = false;
    get("delete-document").focus();
  };

  function requireReview(id, feedback) {
    stale = true;
    controls.disabled = false;
    get("confirm-delete").disabled = true;
    confirmation.hidden = true;
    message.textContent = feedback;
    draft.readOnly = true;
    idInput.readOnly = true;
    get("generate-id").disabled = true;
    get("save-document").disabled = true;
    get("delete-document").disabled = true;
    get("latest-document").href = id ? route({db, doc: id}) : location.href;
    get("close-editor").textContent = id ? "Close and reload document" : "Close and reload workspace";
    get("conflict-actions").hidden = !id;
    (id ? get("latest-document") : draft).focus();
  }

  async function submit(deleting) {
    if (busy || stale || hasUnknownMetadata) return;
    if (deleting ? confirmation.hidden || get("confirm-delete").disabled : get("save-document").disabled) return;
    let id = editing ? doc : idInput.value;
    if (!editing && !id) {
      // Show and retain the generated ID even if the response is lost.
      id = generatedId();
      idInput.value = id;
    }
    if (!editableId(id)) {
      message.textContent = "Choose a document ID without a reserved prefix, dot segment, or control character.";
      idInput.focus();
      return;
    }
    let body;
    if (!deleting) {
      try {
        const object = JSON.parse(draft.value);
        if (!object || Array.isArray(object) || typeof object !== "object") throw new Error();
        if (Object.keys(object).some(key => key.startsWith("_"))) {
          message.textContent = "Remove fields beginning with an underscore. DoeDB manages these fields.";
          draft.focus();
          return;
        }
        // Send user values as typed. JSON.parse above validates shape only.
        body = draft.value;
        if (attachments) {
          const comma = Object.keys(object).length ? "," : "";
          body = body.trimEnd().slice(0, -1) + comma + '"_attachments":' + formatDocument(attachments, 0) + "}";
        }
      } catch {
        message.textContent = "Enter a valid JSON object.";
        draft.focus();
        return;
      }
    }
    busy = true;
    controls.disabled = true;
    get("confirm-delete").disabled = true;
    message.textContent = "Checking current session…";
    const status = await checkActionCaller(caller);
    if (status !== "verified" || stale || hint?.state === "checking") {
      busy = false;
      if (!stale) {
        const changed = status === "denied";
        requireReview(editing ? id : null, (changed ? "Access changed." : "Could not verify the session.") +
          " No change was sent. Your draft stays here.");
        hint?.invalidate(changed ? "denied" : "unverified");
      }
      return;
    }
    if (!deleting && hint?.state === "read") {
      busy = false;
      requireReview(id, "The current report does not admit submitting edits. Your draft stays here.");
      return;
    }
    message.textContent = deleting ? "Deleting…" : "Saving…";
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    const unconfirmed = "The outcome is unknown. Your draft stays here. Check the document on the server before trying another change.";
    try {
      const path = "../../" + encodeURIComponent(db) + "/" + encodeURIComponent(id);
      const url = new URL(path, location.href);
      if (editing) url.searchParams.set("rev", revision);
      const response = await fetch(url, {
        method: deleting ? "DELETE" : "PUT", credentials: "same-origin", mode: "same-origin",
        cache: "no-store", redirect: "error", signal: controller.signal, headers: {Accept: "application/json", "Content-Type": "application/json"}, body
      });
      if (editing && [404, 409].includes(response.status)) {
        requireReview(id, "This revision is no longer current. Your draft stays here while you review the latest document.");
      } else if (response.status === 409) {
        message.textContent = "That document ID already exists. Choose a different ID.";
      } else if ([401, 403].includes(response.status)) {
        const denied = "The server denied this change (HTTP " + response.status + "). Your draft is still here.";
        if (editing) {
          requireReview(id, denied);
          hint.invalidate("denied");
        } else message.textContent = denied;
      } else if ([200, 201].includes(response.status)) {
        const result = await response.json();
        if (result.ok !== true || result.id !== id || typeof result.rev !== "string") throw new Error();
        dialog.close();
        window.removeEventListener("beforeunload", warnBeforeLeaving);
        if (deleting) {
          // Reload the same inspector so its normal authorized read selects the current winner.
          history.replaceState({deletedRevision: revision}, "", location.pathname + location.search);
        }
        if (editing) location.reload();
        else location.assign(route({db, doc: id}));
        return;
      } else if ([400, 404, 405, 412, 413, 415, 422].includes(response.status)) {
        const error = await response.json().catch(() => ({}));
        const reason = typeof error?.reason === "string" ? " " + error.reason : "";
        message.textContent = "The server rejected this change (HTTP " + response.status + ")." + reason;
      } else {
        // A timeout or intermediary error can arrive after the server commits.
        requireReview(id, unconfirmed);
      }
    } catch {
      requireReview(id, unconfirmed);
    } finally {
      clearTimeout(timeout);
      busy = false;
      controls.disabled = !confirmation.hidden;
      get("confirm-delete").disabled = stale || hint?.state === "checking";
    }
  }
  idInput.readOnly = false;
  get("generate-id").disabled = false;
  draft.readOnly = false;
  get("save-document").disabled = false;
  get("delete-document").disabled = false;
  get("save-document").onclick = () => submit(false);
  get("confirm-delete").onclick = () => submit(true);
  const hintText = get("editor-hint");
  hintText.hidden = !hint;
  if (hint) {
    hint.onChange = (state, text) => {
      hintText.textContent = text;
      if (stale) return;
      if (state === "denied" || state === "unverified") {
        requireReview(doc, (state === "denied" ? "Access changed." : "Could not verify the session.") +
          " Your draft stays here while you review the current document.");
      } else {
        const checking = state === "checking";
        if (checking && !busy && !confirmation.hidden) {
          confirmation.hidden = true;
          controls.disabled = hasUnknownMetadata;
          draft.focus();
        }
        get("delete-document").disabled = checking;
        get("confirm-delete").disabled = busy || checking;
        const locked = checking || state === "read";
        get("editor-heading").textContent = state === "read" ? "Review document" : "Edit document";
        draft.readOnly = locked;
        get("save-document").disabled = locked;
      }
    };
    hint.onChange(hint.state, get("edit-hint").textContent);
  }
  dialog.showModal();
  (editing ? draft : idInput).focus();
}
