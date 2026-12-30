"use strict";

// The reviewed identity and workflow step belong only to this history entry.
// Reloading an entry may check status; it must never repeat DELETE.
const workspaceRetired = new AbortController();

let workspaceGeneration = 0, workspaceVerified = false, documentAction = null;

function workspaceCurrent(generation = workspaceGeneration) {
  return generation === workspaceGeneration && workspaceVerified && !document.hidden && !workspaceRetired.signal.aborted;
}

// A workspace belongs to the name (or guest null) returned on entry. Only the
// session transport itself uses an unguarded request. Local cancellation is
// different from a failed identity check: canceling a panel need not retire it.
let workspaceCaller, documentDrafts = () => [], viewDrafts = () => [];
async function verifyWorkspaceCaller(generation, signal, validate) {
  function current() { return workspaceCurrent(generation) && !signal?.aborted; }
  if (!current()) throw new Error("Request canceled.");
  const check = new AbortController();
  const abort = () => check.abort();
  signal?.addEventListener("abort", abort, {once: true});
  let report;
  try { report = await sessionReport(check); } catch { /* unverified */ }
  finally { signal?.removeEventListener("abort", abort); }
  if (!current()) throw new Error("Request canceled.");
  if (!report || workspaceCaller !== report.name) {
    window.dispatchEvent(new CustomEvent("doedb-request-retired", {detail: !report ?
      "Could not verify the signed-in account." : "The signed-in account changed."}));
    throw new Error("The workspace account could not be verified.");
  }
  validate?.(report);
}

function roleSet(roles) { return JSON.stringify([...new Set(roles)].sort()); }

function verifySessionRoles(initialRoles) {
  const expectedRoles = roleSet(initialRoles);
  return report => {
    if (roleSet(report.roles) !== expectedRoles) {
      window.dispatchEvent(new CustomEvent("doedb-request-retired", {detail: "Your session roles changed."}));
      throw new Error();
    }
  };
}

// Consume the body inside the boundary, including bounded streaming decoders.
// Native denial bodies and failure callbacks get the same final caller check.
async function workspaceRequest(url, options, consume = response => response.text(), beforeSend, validate) {
  const generation = workspaceGeneration;
  await verifyWorkspaceCaller(generation, options.signal, validate);
  if (!workspaceCurrent(generation) || options.signal?.aborted) throw new Error("Request canceled.");
  beforeSend?.();
  try {
    const response = await fetch(url, {...options, credentials: "same-origin", mode: "same-origin",
      cache: "no-store", redirect: "error"});
    const value = await consume(response);
    return {response, value};
  } finally {
    // A transport timeout may still need to show an uncertain write outcome.
    // Verify with an independent timeout before releasing that outcome.
    await verifyWorkspaceCaller(generation, undefined, validate);
  }
}

function onWorkspaceExit(handler) {
  window.addEventListener("pagehide", handler);
  workspaceRetired.signal.addEventListener("abort", handler, {once: true});
}

const accountElement = id => document.getElementById(id);
function accountState() { return history.state?.doeAccount; }
function setAccountState(value) {
  const state = {...history.state};
  if (value) state.doeAccount = value;
  else delete state.doeAccount;
  history.replaceState(state, "");
}

function enterAccount(value) {
  setAccountState(value);
  location.reload();
}

function coverWorkspace(covered) {
  document.body.classList.toggle("account-covered", covered);
  document.querySelector("main").inert = covered;
}

// A shared channel object sends to other documents and never to itself.
const accountChanges = typeof BroadcastChannel === "function" ? new BroadcastChannel("doedb-v2-session") : null;

function notifySessionChange() {
  accountChanges?.postMessage("check");
}

function enableWorkspaceAccount() {
  const open = accountElement("open-account");
  const page = accountElement("account-page");
  const recovery = accountElement("account-recovery");
  const edited = new Set();
  let caller, check, held = [], started = false, loading = false, suspended = true, cached = false;
  let writeNotice = "", retirementReason = "", databaseRoles;
  document.addEventListener("input", event => {
    if (!event.target.closest("dialog, #ve-panel") && event.target.matches("main textarea, #db-name")) edited.add(event.target);
  });
  const drafts = () => [...edited].filter(el => el.isConnected && (el.id !== "bulk-input" || el.value !== "")).concat(documentDrafts(), viewDrafts());

  function leave(value) {
    if ((held.length || drafts().length || document.querySelector('input[type=file]')?.files?.length) &&
        !window.confirm("Leave this workspace and discard unsaved input? Cancel to keep your draft.")) return;
    suspend(true, true);
    enterAccount(value);
  }
  open.onclick = () => leave({phase: "review", expected: caller});
  accountElement("account-return").onclick = () => leave(null);
  accountElement("account-check").onclick = () => verify(true);

  function retire() {
    if (workspaceRetired.signal.aborted) return;
    held = drafts().map(el => ({label: el.labels?.[0]?.textContent.trim() || "Edited text", text: el.value}));
    if (documentAction) writeNotice = documentAction.sent ?
      " A document change may have reached the server. Read the document again before taking further action." :
      " No change was sent.";
    if (documentAction) held.push({label: "Document ID", text: documentAction.id});
    workspaceRetired.abort();
    accountElement("document-editor").close();
    for (const id of ["results", "detail-results", "field"]) accountElement(id).replaceChildren();
    open.hidden = true;
  }

  function showRecovery(name, copy) {
    if (!held.length && !retirementReason) { location.reload(); return; }
    page.hidden = false;
    accountElement("account-status").textContent = (retirementReason ? retirementReason + " " : "") + "The previous workspace is closed." + writeNotice;
    const details = accountElement("account-details");
    if (!held.length) details.textContent = "Return to the workspace to load it for the current account.";
    else if (!caller || name !== caller) {
      details.textContent = "Original session not verified. To copy edits, sign in as the original account in another tab and check again.";
    } else if (!copy) details.textContent = "Check the current session to copy your edits before returning.";
    else {
      for (const item of held) {
        const label = document.createElement("label");
        label.textContent = item.label;
        const text = document.createElement("textarea");
        text.readOnly = true;
        text.value = item.text;
        label.append(text);
        recovery.append(label);
      }
      details.textContent = "Copy your edits before returning.";
    }
  }

  function suspend(leaving = false, accountNotice = false) {
    workspaceGeneration++;
    workspaceVerified = false;
    suspended = true;
    check?.abort();
    check = null;
    coverWorkspace(true);
    recovery.replaceChildren();
    page.hidden = true;
    // Capture in the capture phase, ahead of panel cleanup. Never take a
    // second snapshot from controls that those handlers have already cleared.
    if (started && (loading || documentAction || accountNotice ||
        ((leaving || partition !== null) && drafts().length))) retire();
  }

  async function verify(copy = false) {
    if (document.hidden) return;
    check?.abort();
    const c = new AbortController();
    check = c;
    coverWorkspace(true);
    recovery.replaceChildren();
    let name, report, error;
    try { report = await sessionReport(c); name = report.name; } catch (err) { error = err; }
    if (check !== c || document.hidden) return;
    suspended = false;
    if (!started && partitionClosed) { location.reload(); return; }
    if (started && report && name === caller && databaseRoles !== undefined && databaseRoles !== roleSet(report.roles)) {
      retirementReason = "Your session roles changed.";
      retire();
    }
    if (started && (name === undefined || name !== caller || partitionClosed || (cached && catalog))) retire();
    if (workspaceRetired.signal.aborted) {
      showRecovery(name, copy);
      return;
    }
    workspaceVerified = true;
    coverWorkspace(false);
    if (started) {
      window.dispatchEvent(new Event("doedb-workspace-resume"));
      cached = false;
      return;
    }
    caller = workspaceCaller = name;
    if (!catalog && report) databaseRoles = roleSet(report.roles);
    open.disabled = false;
    started = loading = true;
    try { await load(caller, error, workspaceGeneration, report); }
    finally { loading = false; }
  }
  window.addEventListener("pagehide", event => { cached = event.persisted; suspend(true); }, true);
  window.addEventListener("pageshow", event => { if (event.persisted) verify(); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) suspend();
    else if (suspended) verify();
  }, true);
  window.addEventListener("doedb-request-retired", event => {
    retirementReason = event.detail;
    suspend(false, true);
    showRecovery(undefined, false);
  });
  const changed = () => { suspend(false, true); verify(); };
  if (accountChanges) accountChanges.onmessage = changed;
  coverWorkspace(true);
  verify();
}

function openAccountPage() {
  const state = accountState(), page = accountElement("account-page");
  const status = accountElement("account-status"), details = accountElement("account-details");
  const remove = accountElement("account-remove"), check = accountElement("account-check");
  const back = accountElement("account-return");
  let active, reviewed, writing = false;
  document.querySelector("main").hidden = true;
  accountElement("open-account").hidden = true;
  document.title = "Account and session · DoeDB";
  page.hidden = false;
  // The regular sign-in handler reloads this exact URL on success.
  page.append(signin);
  back.onclick = () => enterAccount(null);
  function reset() {
    reviewed = undefined;
    remove.hidden = true;
    details.textContent = "";
    accountElement("cookie-note").hidden = true;
    signin.hidden = true;
  }
  function busy(value) {
    check.disabled = back.disabled = remove.disabled = value;
  }
  async function inspect(after = "") {
    if (document.hidden) { suspend(); return; }
    active?.abort();
    const c = new AbortController();
    active = c;
    reset();
    busy(true);
    status.textContent = "Checking current session…";
    try {
      const report = await sessionReport(c);
      if (c !== active) return;
      const {name, method, roles} = report;
      if (name === null) {
        status.textContent = after === "ack" ? "Signed out. The server verified a guest session." :
          "The server currently reports a guest session.";
        signin.hidden = false;
      } else {
        const review = state.phase === "review" && (!Object.hasOwn(state, "expected") || state.expected === name);
        status.textContent = review ? "Signed in as " + name : "The server currently authenticates this session as " + name + ".";
        const known = {cookie: "Session cookie", default: "Default (HTTP Basic) handler", proxy: "Proxy", jwt: "JWT"};
        details.textContent = "Authentication: " + (Object.hasOwn(known, method) ? known[method] : "Unspecified or other handler") +
          ". Current roles: " + (roles.length ? roles.join(", ") : "none reported") + ".";
        accountElement("cookie-note").hidden = false;
        if (after === "ack") details.append(" The server accepted the cookie request. This account is still authenticated.");
        else if (after === "rejected") details.append(" The server rejected the cookie request.");
        else if (after === "preflight") details.append(" No cookie request was sent.");
        else if (state.phase === "check") details.append(" The earlier cookie request will not be repeated automatically.");
        if (review) {
          reviewed = name;
          remove.hidden = false;
          remove.textContent = "Clear this browser’s session cookie";
        } else if (state.phase === "review") details.append(" Account changed. Return to the workspace to review it.");
      }
    } catch {
      if (c === active) {
        status.textContent = state.phase === "check" ? "Sign-out outcome unknown. Check the current session before taking another action." :
          "Session status could not be verified. Check again or sign in.";
        signin.hidden = state.phase === "check";
      }
    } finally {
      if (c === active) { active = null; busy(false); }
    }
  }
  check.onclick = () => inspect();
  if (accountChanges) accountChanges.onmessage = () => { if (!document.hidden && !writing) inspect(); };
  remove.onclick = async () => {
    if (active || !reviewed) return;
    writing = true;
    const expected = reviewed, c = new AbortController();
    active = c;
    reset();
    busy(true);
    status.textContent = "Verifying the account before clearing its cookie…";
    let outcome = "preflight";
    try {
      if (await sessionName(c) !== expected || active !== c) return;
      outcome = "unknown";
      delete state.expected;
      state.phase = "check";
      setAccountState(state);
      const timeout = setTimeout(() => c.abort(), 8000);
      try {
        const response = await fetch("../../_session", {method: "DELETE", mode: "same-origin",
          credentials: "same-origin", redirect: "error", cache: "no-store", signal: c.signal,
          headers: {Accept: "application/json"}});
        if (response.status === 200 && (await response.json()).ok === true) outcome = "ack";
        else if (response.status === 401 || response.status === 403) outcome = "rejected";
      } finally {
        clearTimeout(timeout);
        notifySessionChange();
      }
    } catch { /* Verify the actual session even if the acknowledgement was lost. */ }
    finally {
      writing = false;
      if (active === c) {
        // A failed preflight also requires a fresh workspace review.
        if (state.phase !== "check") state.phase = "changed";
        setAccountState(state);
        await inspect(outcome);
      }
    }
  };
  function suspend() {
    active?.abort();
    active = null;
    reset();
    status.textContent = "";
    signin.querySelector("#password").value = "";
    signin.querySelector("#token").value = "";
  }
  window.addEventListener("pagehide", suspend);
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); else inspect(); });
  inspect();
}
