"use strict";

function enableUserDirectory(caller, initial) {
  const template = document.getElementById("users-template");
  template.replaceWith(template.content.cloneNode(true));
  const panel = document.getElementById("user-directory");
  const el = name => document.getElementById("users-" + name);
  const status = el("status"), names = el("names"), password = el("password");
  const prefix = "org.couchdb.user:", root = "../../_users/";
  const marker = "doedb-user-creation:" + JSON.stringify(["_users", caller]);
  const size = 20;
  let active, reviewed, next, observed;
  const label = value => typeof value === "string" && value.trim().length > 0 && !/[\u0000-\u001f\u007f]/u.test(value);
  const supported = report => report.name === caller && label(caller) && report.roles.every(label) &&
    report.roles.includes("_admin") &&
    (report.authDb === "_users" || report.authDb === undefined) && ["cookie", "default"].includes(report.method);
  const sameRoles = verifySessionRoles(initial.roles);
  const verify = report => {
    sameRoles(report);
    if (!supported(report) || report.method !== initial.method || report.authDb !== initial.authDb) {
      close();
      throw new Error("Administrator session or authentication database could not be verified.");
    }
  };
  function clearForm() {
    reviewed = null;
    for (const id of ["name", "roles", "password"]) el(id).value = "";
    el("target").textContent = "";
    for (const id of ["edit", "confirm", "cancel"]) el(id).hidden = true;
  }
  function clearRoles() {
    el("snapshot").hidden = true;
    el("account-id").textContent = el("revision").textContent = "";
    el("role-values").replaceChildren();
  }
  function clearList() {
    clearRoles();
    names.replaceChildren();
    next = null;
    el("next").hidden = true;
  }
  function close() {
    active?.abort();
    active = null;
    panel.open = false;
    clearForm();
    clearList();
    observed = null;
    status.textContent = "";
    for (const id of ["tools", "check", "dismiss"]) el(id).hidden = true;
  }
  function controls() {
    const pending = sessionStorage.getItem(marker) !== null;
    el("start").hidden = pending || !window.isSecureContext || !el("edit").hidden || !el("confirm").hidden;
    el("check").hidden = !pending;
    el("dismiss").hidden = !pending || !observed;
  }
  async function run(work) {
    if (active || !panel.open) return;
    const c = new AbortController(), generation = workspaceGeneration;
    active = c;
    const timer = setTimeout(() => c.abort(), 20000);
    panel.setAttribute("aria-busy", "true");
    try {
      await work(c.signal);
    } catch (err) {
      if (active === c && workspaceCurrent(generation)) {
        clearForm();
        clearList();
        el("tools").hidden = true;
        observed = null;
        status.textContent = "Account management stopped. " + (err.name === "AbortError" ? "Request timed out." : err.message) +
          " Close and reopen to check the server.";
      }
    } finally {
      clearTimeout(timer);
      if (active === c) active = null;
      if (!active) panel.removeAttribute("aria-busy");
    }
  }
  async function request(path, signal, options = {}, before, readMissingConfig = false) {
    const generation = workspaceGeneration;
    const result = await workspaceRequest(path, {headers: {Accept: "application/json"}, ...options, signal},
      response => (response.ok || (readMissingConfig && response.status === 404)) && options.method !== "HEAD"
        ? boundedJsonText(response) : null, before, verify);
    if (signal.aborted || active?.signal !== signal || !workspaceCurrent(generation)) throw new Error("Request canceled.");
    return result;
  }
  async function scope(signal) {
    const configRoot = "../../_node/_local/_config/";
    const config = await request(configRoot + "chttpd_auth/authentication_db", signal, {}, undefined, true);
    // chttpd_auth_cache:dbname/0 defaults to _users when this key is unset.
    // Match the native missing-key reason, not an arbitrary endpoint 404.
    const setting = config.value && parseUnambiguousJson(config.value);
    const nativeDefault = initial.authDb === undefined && config.response.status === 404 &&
      setting?.error === "not_found" && setting.reason === "unknown_config_value";
    if (!nativeDefault && !(config.response.status === 200 && setting === "_users" && initial.authDb === "_users")) {
      throw new Error("Unsupported authentication database.");
    }
    const local = await request(configRoot + "couch_httpd_auth/authentication_db", signal);
    if (local.response.status !== 200 || parseUnambiguousJson(local.value) !== "_users") throw new Error("Authentication settings differ.");
    const topology = await request("../../_membership", signal);
    const membership = topology.response.ok && parseUnambiguousJson(topology.value);
    if (!Array.isArray(membership?.all_nodes) || membership.all_nodes.length !== 1 ||
        !Array.isArray(membership.cluster_nodes) ||
        membership.cluster_nodes.length !== 1 || membership.all_nodes[0] !== membership.cluster_nodes[0]) {
      throw new Error("Account management requires a verified single-node server.");
    }
    const node = membership.all_nodes[0];
    // Scope this panel to ordinary distributed node names in name@host form.
    // Ask the same native node that supplied the local configuration to identify itself.
    const nodeName = /^[a-z0-9_-]+@[a-z0-9]+(?:[.-][a-z0-9]+)*$/i;
    if (node === "nonode@nohost" || typeof node !== "string" || !nodeName.test(node) || /\s/.test(node)) throw new Error("Invalid membership node name.");
    const identity = await request("../../_node/_local", signal);
    if (identity.response.status !== 200 || parseUnambiguousJson(identity.value)?.name !== node) {
      throw new Error("Membership does not identify the local node.");
    }
  }
  const documentPath = name => root + encodeURIComponent(prefix + name);
  async function head(path, signal) {
    return (await request(path, signal, {method: "HEAD"})).response.status;
  }
  async function list(signal, cursor) {
    clearList();
    await scope(signal);
    const params = new URLSearchParams({startkey: JSON.stringify(cursor || prefix), endkey: JSON.stringify("org.couchdb.user;"),
      inclusive_end: "false", include_docs: "false", limit: String(size + 1)});
    const {response, value} = await request(root + "_all_docs?" + params, signal);
    const rows = response.ok && parseUnambiguousJson(value)?.rows;
    if (!Array.isArray(rows) || rows.length > size + 1 ||
        rows.some(row => typeof row?.id !== "string" || !row.id.startsWith(prefix) || row.key !== row.id)) {
      throw new Error("Could not read account names.");
    }
    next = rows[size]?.id;
    for (const row of rows.slice(0, size)) {
      const item = document.createElement("li");
      const name = row.id.slice(prefix.length);
      if (window.isSecureContext && validName(name)) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = name;
        button.setAttribute("aria-label", "Inspect roles for " + name);
        button.onclick = () => run(signal => inspect(name, signal));
        item.append(button);
      } else {
        item.textContent = name;
      }
      names.append(item);
    }
    el("next").hidden = !next;
    el("tools").hidden = false;
    controls();
    status.textContent = sessionStorage.getItem(marker) !== null ? "Review the previous creation before another submission." :
      (rows.length ? "Account document names from _users." : "No account names on this page.") +
      (window.isSecureContext ? "" : " Creating an account requires a secure browser context.");
  }
  panel.ontoggle = () => {
    if (!panel.open) { close(); return; }
    if (!supported(initial)) {
      status.textContent = "This authentication configuration is outside the supported account directory. Use the classic interface.";
      return;
    }
    run(signal => list(signal, null));
  };
  el("refresh").onclick = () => run(signal => list(signal, null));
  el("next").onclick = () => run(signal => list(signal, next));
  el("start").onclick = () => run(async signal => {
    clearRoles();
    await scope(signal);
    if (sessionStorage.getItem(marker) !== null || !window.isSecureContext) return;
    el("tools").hidden = true;
    el("edit").hidden = el("cancel").hidden = false;
    controls();
    el("name").focus();
  });
  el("cancel").onclick = () => {
    if (active) return;
    clearForm();
    el("tools").hidden = false;
    controls();
    status.textContent = "Creation canceled.";
    el("start").focus();
  };
  function validName(name) {
    return typeof name === "string" && name.length > 0 && name.length <= 160 && name.trim() === name &&
      !/^_|[:\u0000-\u001f\u007f]/u.test(name) && name !== "." && name !== "..";
  }
  async function inspect(name, signal) {
    clearRoles();
    if (!window.isSecureContext || !validName(name)) return;
    status.textContent = "Reading stored roles…";
    await scope(signal);
    await ordinaryName(name, signal);
    const id = prefix + name;
    const fields = ["_id", "_rev", "name", "type", "roles"];
    const {response, value} = await request(root + "_find", signal, {
      method: "POST", headers: {Accept: "application/json", "Content-Type": "application/json"},
      body: JSON.stringify({selector: {_id: {$eq: id}}, fields: [...fields, "_conflicts"], conflicts: true, limit: 1})
    });
    if (response.status !== 200) throw new Error("Could not read roles (HTTP " + response.status + ").");
    const docs = parseUnambiguousJson(value)?.docs;
    if (!Array.isArray(docs) || docs.length > 1) throw new Error("Invalid role projection.");
    const doc = docs[0];
    if (docs.length && (!doc || !fields.every(k => Object.hasOwn(doc, k)) ||
        Object.keys(doc).some(k => !fields.includes(k) && k !== "_conflicts") ||
        (Object.hasOwn(doc, "_conflicts") && !(Array.isArray(doc._conflicts) && doc._conflicts.length === 0)) ||
        doc._id !== id || doc.name !== name || doc.type !== "user" ||
        !nativeRevision(doc._rev) || !/^[1-9][0-9]*-.+/u.test(doc._rev) || doc._rev.length > 160 ||
        !label(doc._rev) || !Array.isArray(doc.roles) || doc.roles.length > 64 ||
        !doc.roles.every(r => label(r) && r.length <= 160 && !r.startsWith("_")))) {
      throw new Error("Unsupported account record. No role summary is available.");
    }
    await scope(signal);
    await ordinaryName(name, signal);
    if (!docs.length) { status.textContent = "No current account document matched that name."; return; }
    el("account-id").textContent = id;
    el("revision").textContent = doc._rev;
    // Keep native array order and repeated values. Inspection never normalizes stored roles.
    for (const role of doc.roles.length ? doc.roles : [null]) {
      const item = document.createElement("li");
      item.textContent = role === null ? "No stored application roles" : JSON.stringify(role);
      el("role-values").append(item);
    }
    el("snapshot").hidden = false;
    status.textContent = "Read stored roles for " + name + ".";
    el("role-heading").focus();
  }
  async function ordinaryName(name, signal) {
    // HEAD on a single key distinguishes a configured administrator without
    // transferring that administrator's configuration value.
    const admin = await head("../../_node/_local/_config/admins/" + encodeURIComponent(name), signal);
    if (admin === 200) throw new Error("That name belongs to a configured server administrator.");
    if (admin !== 404) throw new Error("Could not check the configured administrator name.");
  }
  async function available(name, signal) {
    await scope(signal);
    await ordinaryName(name, signal);
    const existing = await head(documentPath(name), signal);
    if (existing === 200) throw new Error("An account document already exists for that name.");
    if (existing !== 404) throw new Error("Could not check the account name.");
  }
  el("review").onclick = () => run(async signal => {
    const name = el("name").value;
    const roles = el("roles").value.trim() ? el("roles").value.split(",").map(x => x.trim()) : [];
    if (!validName(name) || roles.length > 16 || roles.some(r => !r || /^_|[\u0000-\u001f\u007f]/u.test(r))) {
      status.textContent = "Enter a valid account name and application roles. System roles are reserved.";
      return;
    }
    await available(name, signal);
    reviewed = {name, roles};
    el("edit").hidden = true;
    el("confirm").hidden = false;
    el("target").textContent = "Create “" + name + "” in _users with " + (roles.length ? "roles: " + roles.join(", ") : "no roles") + "?";
    status.textContent = "Review the name and roles, then enter the new account password.";
    password.focus();
  });
  el("send").onclick = () => run(async signal => {
    if (!reviewed || !window.isSecureContext || sessionStorage.getItem(marker) !== null) return;
    if (!password.value) { status.textContent = "Enter a password before confirming."; password.focus(); return; }
    const {name, roles} = reviewed;
    const options = {method: "PUT", headers: {"Content-Type": "application/json", Accept: "application/json"}};
    // Remove the password from the control immediately on confirmation.
    options.body = JSON.stringify({name, roles, type: "user", password: password.value});
    clearForm();
    let sent = false;
    try {
      await available(name, signal);
      const {response, value} = await request(documentPath(name), signal, options, () => {
        if (sessionStorage.getItem(marker) !== null) throw new Error("Review previous creation.");
        sessionStorage.setItem(marker, name);
        sent = true;
      });
      const ack = response.status === 201 && parseUnambiguousJson(value);
      if (ack?.ok === true && ack.id === prefix + name && typeof ack.rev === "string" && /^1-[0-9a-f]{32}$/.test(ack.rev)) {
        sessionStorage.removeItem(marker);
        await list(signal, null);
        status.textContent = "Created ordinary account “" + name + "”.";
      } else {
        status.textContent = "Server returned HTTP " + response.status + ". Check the account before another submission.";
      }
    } catch (error) {
      if (!sent || !panel.open || signal.aborted || !workspaceCurrent()) throw error;
      status.textContent = "Creation outcome unknown. Check the account before another submission.";
    } finally { delete options.body; }
    if (panel.open && !signal.aborted && workspaceCurrent()) controls();
  });
  el("check").onclick = () => run(async signal => {
    const name = sessionStorage.getItem(marker);
    if (!validName(name)) throw new Error("Cannot verify the saved account name.");
    await scope(signal);
    const code = await head(documentPath(name), signal);
    if (code !== 200 && code !== 404) throw new Error("Could not verify account existence.");
    observed = name;
    status.textContent = code === 200 ? "An account document exists for “" + name + "”. Its creator and password were not verified." :
      "No account document was visible for “" + name + "”. An earlier request could still be in flight.";
    controls();
  });
  el("dismiss").onclick = () => run(async signal => {
    await scope(signal);
    if (observed && sessionStorage.getItem(marker) === observed) sessionStorage.removeItem(marker);
    observed = null;
    await list(signal, null);
  });
  onWorkspaceExit(close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
}
