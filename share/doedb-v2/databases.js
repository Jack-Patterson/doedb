"use strict";

function enableDatabaseDetails() {
  const panel = document.getElementById("db-info");
  const message = panel.querySelector("p");
  let active;
  function suspend() {
    active?.abort();
    active = null;
    panel.open = false;
    message.textContent = "";
    panel.querySelector("form").hidden = true;
  }
  onWorkspaceExit(suspend);
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  // Keep restored details closed. Reopening performs a fresh, caller-checked
  // read without reloading unrelated editors or restoring their old summary.
  window.addEventListener("pageshow", event => { if (event.persisted) suspend(); });
  panel.hidden = false;
  panel.ontoggle = async () => {
    if (!panel.open || document.hidden) return suspend();
    active?.abort();
    const controller = new AbortController();
    active = controller;
    message.textContent = "Loading database details…";
    try {
      const info = await readTimedJson("../../" + encodeURIComponent(db), controller);
      if (active !== controller || controller.signal.aborted || !panel.open) return;
      if (info?.db_name !== db) throw new Error();
      panel.querySelector("form").hidden = info.props?.partitioned !== true;
      const fields = [];
      if (info.props && typeof info.props === "object") {
        fields.push(info.props.partitioned === true ? "Partitioned database" : "Ordinary database");
      }
      if (Number.isSafeInteger(info.doc_count)) fields.push("Documents: " + info.doc_count);
      message.textContent = fields.join(" · ") || "No summary fields reported.";
    } catch (error) {
      if (active === controller && panel.open) message.textContent = "Database details unavailable." + (error.status ? " HTTP " + error.status : "");
    }
  };
}

// Creation intentionally accepts ordinary application names. Opening a known
// database still delegates name validity to the server, including plugins.
function applicationDatabaseName(name) {
  return typeof name === "string" && routableDatabase(name) && /^[a-z][a-z0-9_$()+/-]*$/.test(name) &&
    !name.startsWith("shards/") && name.split("/").every(part => part && !part.startsWith("_"));
}

function enableDatabaseCreation(caller) {
  const get = id => document.getElementById(id);
  const start = get("start-db"), options = get("db-options"), confirm = get("db-confirm");
  const check = get("read-db"), message = get("db-message"), input = get("db-name"), kind = get("db-kind");
  const receipt = "doedb-v2:create-db:" + caller;
  let phase, name, partitioned;
  const path = () => "../../" + encodeURIComponent(name);
  function render(next, text) {
    phase = next;
    start.hidden = !["idle", "opening"].includes(next);
    start.disabled = next === "opening";
    options.hidden = next !== "edit";
    confirm.hidden = next !== "confirm";
    check.hidden = next !== "unknown";
    message.textContent = text;
  }
  function blocked() {
    render("blocked", "Reload the workspace to verify this session before creating a database.");
    message.append(" ", link("Reload workspace", location.href));
  }
  function available(text) {
    sessionStorage.removeItem(receipt);
    render("idle", text);
    const open = link("Open " + name, route({db: name}));
    message.append(" ", open, " · ", link("Refresh directory", location.href));
    open.focus();
  }
  function unknown(text = "Creation outcome unconfirmed for " + name + ".") {
    render("unknown", text + " Check the current database before trying again.");
    check.focus();
  }

  get("db-create").hidden = false;
  try {
    name = sessionStorage.getItem(receipt);
    if (name === null) render("idle", "");
    else if (applicationDatabaseName(name)) unknown();
    else blocked();
  } catch {
    render("blocked", "Creation unavailable because this tab cannot record a pending request.");
  }
  // Restore from the current session and its receipt after a history traversal.
  // The workspace restores catalog entries after verifying their caller.
  window.addEventListener("doedb-workspace-resume", () => {
    if (["opening", "write", "checking"].includes(phase)) location.reload();
  });
  start.onclick = async () => {
    if (phase !== "idle") return;
    render("opening", "Checking current session…");
    const generation = workspaceGeneration;
    try { await verifyWorkspaceCaller(generation); } catch { return; }
    if (!workspaceCurrent(generation)) return;
    render("edit", "");
    input.focus();
  };
  get("cancel-db").onclick = () => {
    render("idle", "");
    start.focus();
  };
  get("review-db").onclick = () => {
    if (phase !== "edit") return;
    name = input.value;
    if (!applicationDatabaseName(name)) {
      message.textContent = "Enter an application database name using the format shown. Reserved namespaces are unavailable here.";
      input.focus();
      return;
    }
    partitioned = kind.value === "partitioned";
    render("confirm", "Create " + (partitioned ? "partitioned" : "ordinary") + " database “" + name + "”?");
    get("back-db").focus();
  };
  get("back-db").onclick = () => {
    render("edit", "");
    input.focus();
  };
  get("commit-db").onclick = async () => {
    if (phase !== "confirm") return;
    render("write", "Checking current session…");
    const generation = workspaceGeneration;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    message.textContent = "Creating " + name + "…";
    let sent = false;
    try {
      const {response, value: answer} = await workspaceRequest(path() + (partitioned ? "?partitioned=true" : ""), {
        method: "PUT", credentials: "same-origin", mode: "same-origin", redirect: "error", cache: "no-store",
        headers: {Accept: "application/json"}, signal: controller.signal
      }, response => response.text().then(parseUnambiguousJson), () => { sessionStorage.setItem(receipt, name); sent = true; });
      if (!workspaceCurrent(generation)) return;
      if (response.status === 201 && answer?.ok === true) {
        available("Created " + name + ".");
      } else if (response.status === 202 && answer?.ok === true) {
        unknown("The server accepted creation of " + name + " (HTTP 202). Availability is unconfirmed.");
      } else if ([409, 412].includes(response.status)) {
        unknown("Creation outcome unconfirmed for " + name + " (HTTP " + response.status + "). " +
          (typeof answer?.reason === "string" ? answer.reason : "The server reported a conflict or failed precondition."));
      } else if ([400, 401, 403].includes(response.status) && typeof answer?.error === "string") {
        sessionStorage.removeItem(receipt);
        render("idle", "Creation rejected (HTTP " + response.status + "). " + (answer.reason || answer.error));
        start.focus();
      } else unknown();
    } catch {
      if (workspaceCurrent(generation)) {
        if (sent) unknown();
        else render("blocked", "Could not record the pending creation. Nothing was sent.");
      }
    } finally {
      clearTimeout(timeout);
    }
  };
  check.onclick = async () => {
    if (phase !== "unknown") return;
    render("checking", "Checking current database…");
    const generation = workspaceGeneration;
    let found = false;
    try {
      const info = await readTimedJson(path(), new AbortController());
      if (info?.db_name !== name) throw new Error();
      found = true;
    } catch (error) {
      if (!workspaceCurrent(generation)) return;
      if (error.status !== 404) {
        render("unknown", "Could not verify the database. Check again before creating another database.");
        check.focus();
        return;
      }
    }
    // A read made under a different cookie must not clear this caller's receipt.
    if (!workspaceCurrent(generation)) return;
    if (found) {
      available("Database currently exists. The earlier request’s outcome is unconfirmed.");
    } else {
      sessionStorage.removeItem(receipt);
      render("idle", "Database was not found on this check. The prior creation may still be in flight. " +
        "Review a new creation request if you choose to try again.");
      start.focus();
    }
  };
}
