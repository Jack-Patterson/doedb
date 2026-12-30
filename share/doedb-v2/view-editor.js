"use strict";

// Values come from the lossless document parser. Encoded keys retain order,
// including integer-looking names. Only the selected definition is changed.
function customReducerSource(source) {
  return typeof source === "string" && source.length <= 16384 && /^\s*function\s*\(/u.test(source);
}
function viewDesign(wire, design, name, reducerOnly = false) {
  const body = wire === null ? parseDocumentPage('{"language":"javascript","views":{}}') : parseDocumentPage(wire);
  const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
  function unsupported() { throw new Error("Unsupported design or view shape. Inspect this target in classic."); }
  if (!object(body) || !uniqueMembers(body)) unsupported();
  const rev = firstMember(body, "_rev"), language = firstMember(body, "language");
  if (wire !== null && (firstMember(body, "_id") !== "s_design/" + design ||
      typeof rev !== "string" || (!rev.startsWith("s") || !nativeRevision(rev.slice(1))))) unsupported();
  if (Object.keys(body).map(originalKey).some(k => k.startsWith("_") && !["_id", "_rev", "_attachments"].includes(k)) ||
      (language !== undefined && language !== "sjavascript")) unsupported();
  const attachments = firstMember(body, "_attachments");
  if (attachments !== undefined) attachmentStubs(attachments);
  const options = firstMember(body, "options"), views = firstMember(body, "views");
  if ((options !== undefined && !object(options)) || !object(views)) unsupported();
  const local = options && firstMember(options, "partitioned");
  if (local !== undefined && typeof local !== "boolean") unsupported();
  const key = Object.keys(views).find(k => originalKey(k) === name);
  const view = key === undefined ? undefined : views[key];
  if (key !== undefined && (!object(view) || Object.keys(view).some(k => !["map", "reduce"].includes(originalKey(k))))) unsupported();
  const map = view && firstMember(view, "map"), reduce = view && firstMember(view, "reduce");
  if (view && (typeof map !== "string" || !map.startsWith("s") || !map.slice(1).trim() || map.length > 16385 ||
      (reducerOnly ? typeof reduce !== "string" || !reduce.startsWith("s") || !customReducerSource(reduce.slice(1)) :
        ![undefined, "s_count", "s_sum", "s_stats"].includes(reduce)))) unsupported();
  if (reducerOnly && (!view || !rev || name === "lib")) unsupported();
  const viewsKey = Object.keys(body).find(k => originalKey(k) === "views");
  function writeViews(updated) { return formatDocument({...body, [viewsKey]: updated}, 0); }
  return {
    attached: attachments !== undefined,
    revision: rev?.slice(1), map: map?.slice(1), reduce: reduce?.slice(1) || "",
    scope: local === undefined ? "inherits database partition setting" : local ? "partition-local" : "database-wide",
    build(source, reducer) {
      const definition = {"k0:map": "s" + source};
      if (reducer) definition["k1:reduce"] = "s" + reducer;
      // Make a copy so cancel/re-review never changes the loaded baseline.
      const updated = {...views, [key ?? "knew:" + name]: definition};
      return writeViews(updated);
    },
    withReducer(source) {
      if (!reducerOnly || !customReducerSource(source)) unsupported();
      const reduceKey = Object.keys(view).find(k => originalKey(k) === "reduce");
      return writeViews({...views, [key]: {...view, [reduceKey]: "s" + source}});
    },
    withoutView() {
      if (key === undefined || !rev || name === "lib") unsupported();
      const updated = {...views};
      delete updated[key];
      return writeViews(updated);
    }
  };
}

function enableViewEditor(changed, verifyRoles) {
  const el = suffix => document.getElementById("ve-" + suffix);
  const panel = el("panel"), design = el("design"), name = el("name"), map = el("map"), reduce = el("reduce");
  const status = el("status"), current = el("current"), receipt = "doedb.v2.view:" + JSON.stringify([workspaceCaller, db]);
  let phase = "target", active, snapshot, approved, fresh, pending = false;
  const custom = el("custom");
  let reducerOnly = false, selectedRevision;
  panel.hidden = false;
  function display() {
    const busy = !!active;
    design.readOnly = name.readOnly = reducerOnly || pending || busy || phase !== "target";
    el("load").hidden = !["target", "reconcile"].includes(phase);
    el("load").disabled = busy;
    el("load").textContent = phase === "reconcile" ? "Read current definition" : "Read target";
    const copyOnly = reducerOnly && phase === "reconcile" && !snapshot && !!custom.value;
    el("fields").hidden = (!snapshot && !copyOnly) || (reducerOnly && phase === "confirm");
    el("map-label").hidden = map.hidden = reducerOnly;
    map.readOnly = reduce.disabled = phase !== "edit" || busy || !!snapshot?.attached;
    map.readOnly ||= reducerOnly;
    el("reduce-label").hidden = reduce.hidden = reducerOnly;
    el("custom-label").hidden = custom.hidden = !reducerOnly;
    custom.readOnly = phase !== "edit" || busy;
    el("review").hidden = phase !== "edit" || (!reducerOnly && !!snapshot?.attached);
    el("comparison").hidden = !approved?.reducer || phase !== "confirm";
    if (el("comparison").hidden) {
      el("old").textContent = el("new").textContent = "";
    }
    el("remove").disabled = busy;
    el("remove").hidden = reducerOnly || phase !== "edit" || snapshot?.map === undefined;
    el("removal").hidden = !approved?.removal || phase !== "confirm";
    if (el("removal").hidden) el("removal-target").replaceChildren();
    el("confirm").textContent = approved?.removal ? "Confirm view removal" : reducerOnly ? "Confirm reducer change" : "Confirm view change";
    el("confirm").hidden = el("back").hidden = phase !== "confirm";
    el("confirm").disabled = el("back").disabled = busy;
    el("accept").hidden = !fresh || phase !== "reconcile";
    el("accept").disabled = busy;
    el("reset").hidden = pending || !["edit", "reconcile"].includes(phase) || busy;
  }
  function reset() {
    approved = snapshot = fresh = selectedRevision = null;
    reducerOnly = false;
    custom.value = "";
    current.hidden = true;
    current.textContent = map.value = reduce.value = status.textContent = "";
    phase = "target";
    display();
  }
  function restore() {
    try {
      const target = JSON.parse(sessionStorage.getItem(receipt));
      pending = target !== null;
      if (pending) {
        [design.value, name.value] = target;
        reducerOnly = target[2] === "reduce";
        phase = "reconcile";
        status.textContent = (target[2] === "remove" ? "A previous view removal" : "A previous view change") + " may have committed. Read this target and review its current definition.";
      }
    } catch {
      phase = "blocked";
      status.textContent = "Pending changes cannot be checked in this tab. Use classic to inspect this target.";
    }
    display();
  }
  function edit(state) {
    map.value = state.map ?? "";
    // The textarea normalizes CRLF and CR. Keep both the native and displayed text.
    custom.value = reducerOnly ? state.reduce : "";
    snapshot = {...state, displayedMap: map.value, displayedReducer: custom.value};
    reduce.value = state.reduce;
    current.hidden = true;
    current.textContent = "";
    approved = fresh = null;
    phase = "edit";
    status.textContent = (state.revision ? "Loaded revision " + state.revision : "New design document") +
      " · " + state.scope + ". " + (reducerOnly ? "Edit only the saved JavaScript reducer." : state.attached ? "Unsupported for map or reduce editing with attachments. " +
        (state.map === undefined ? "No such view on this revision." : "You can review removal of this saved view.") :
        state.map === undefined ? (state.revision ? "No such view on this revision. " : "") + "Add a named view." : "Edit or remove the selected view.");
    display();
    (reducerOnly ? custom : map).focus();
  }
  function dirty() {
    if (reducerOnly && !snapshot) return !!custom.value;
    return snapshot && (reducerOnly ? custom.value !== snapshot.displayedReducer : map.value !== snapshot.displayedMap || reduce.value !== snapshot.reduce);
  }
  viewDrafts = () => dirty() ? [design, name, ...(reducerOnly ? [custom] : [map, reduce])] : [];
  function abandon() {
    if (active || pending || (dirty() && !window.confirm("Discard the current view draft?"))) return false;
    reset();
    return true;
  }
  el("reset").onclick = () => { if (abandon()) design.focus(); };
  function valid(text) { return text.length <= 256 && routableDatabase(text); }
  function endpoint() { return "../../" + encodeURIComponent(db) + "/_design/" + encodeURIComponent(design.value); }
  function begin() { active = new AbortController(); display(); return active; }
  function finish(c) { if (active === c) { active = null; display(); } }
  const readDesign = c => workspaceRequest(endpoint() + "?conflicts=true&deleted_conflicts=true",
    {signal: c.signal, headers: {Accept: "application/json"}}, boundedJsonText, undefined, verifyRoles);
  async function inspect() {
    if (active || !["target", "reconcile"].includes(phase)) return;
    if (!valid(design.value) || !valid(name.value) || name.value === "lib") {
      status.textContent = "Enter a routable design and view name. The view name lib is reserved."; return;
    }
    const c = begin(), timer = setTimeout(() => c.abort(), 20000);
    fresh = null;
    current.hidden = true;
    current.textContent = "";
    status.textContent = "Reading the design document…";
    try {
      const {response, value} = await readDesign(c);
      if (active !== c) return;
      const error = response.status === 404 ? parseUnambiguousJson(value) : null;
      const missing = error?.error === "not_found" && error.reason === "missing";
      if (!missing && response.status !== 200) throw new Error("Cannot read this design (HTTP " + response.status + ").");
      let state;
      if (reducerOnly && phase === "reconcile") {
        if (missing) state = {unavailable: true};
        else {
          const meta = documentMetadata(parseDocumentPage(value), "_design/" + design.value);
          try { state = viewDesign(value, design.value, name.value, true); }
          catch { state = {revision: meta._rev.slice(1), unavailable: true}; }
        }
      } else state = viewDesign(missing ? null : value, design.value, name.value, reducerOnly);
      if (phase === "target" && reducerOnly && state.revision !== selectedRevision) {
        throw new Error("The inspected revision is no longer the winner. List designs and inspect the current revision.");
      }
      if (phase === "reconcile") {
        fresh = state;
        current.textContent = state.unavailable ? (state.revision ?
          "Revision " + state.revision + " does not offer an editable reducer." : "Design currently missing. A request may still be in flight.") : state.revision ? "Revision " + state.revision + " · " + state.scope + "\n" +
          (state.map === undefined ? "No such view on this revision." : state.map + "\nReduce: " + (state.reduce || "none")) :
          "Design currently missing. A previous request may still be in flight.";
        current.hidden = false;
        status.textContent = "Check the server’s current definition before replacing your draft.";
      } else edit(state);
    } catch (e) {
      if (active === c) {
        if (reducerOnly && phase === "target") reset();
        status.textContent = e.message || "Could not read the design.";
      }
    } finally { clearTimeout(timer); finish(c); }
  }
  el("load").onclick = inspect;
  el("accept").onclick = async () => {
    if (active || phase !== "reconcile" || !fresh) return;
    const c = begin();
    try {
      await verifyWorkspaceCaller(workspaceGeneration, c.signal, verifyRoles);
      if (active !== c) return;
      sessionStorage.removeItem(receipt);
      pending = false;
      if (fresh.unavailable) reset(); else edit(fresh);
    } catch { if (active === c) status.textContent = "Could not acknowledge this review."; }
    finally { finish(c); }
  };
  el("review").onclick = () => {
    if (phase !== "edit" || active) return;
    if (reducerOnly) {
      if (!dirty() || !customReducerSource(custom.value)) {
        status.textContent = "Enter a changed JavaScript function expression of at most 16,384 characters.";
        return;
      }
      const body = snapshot.withReducer(custom.value);
      if (new TextEncoder().encode(body).length > 256 * 1024) {
        status.textContent = "Design exceeds 256 KiB. Use classic."; return;
      }
      approved = {body, reducer: custom.value};
      phase = "confirm";
      el("old").textContent = snapshot.reduce;
      el("new").textContent = approved.reducer;
      status.textContent = "Review reducer for " + db + " / _design/" + design.value + " / " + name.value +
        " · revision " + snapshot.revision + " · " + snapshot.scope + ".";
      display(); el("back").focus();
      return;
    }
    if (snapshot.attached) return;
    if (!dirty() || !map.value.trim() || map.value.length > 16384) {
      status.textContent = "Enter a changed definition with a nonempty map of at most 16,384 characters."; return;
    }
    const source = map.value === snapshot.displayedMap ? snapshot.map : map.value;
    const body = snapshot.build(source, reduce.value);
    if (new TextEncoder().encode(body).length > 256 * 1024) { status.textContent = "Design exceeds 256 KiB. Use classic."; return; }
    approved = {body};
    phase = "confirm";
    status.textContent = "Submit " + db + " / _design/" + design.value + " / " + name.value + " · " +
      (snapshot.revision ? "revision " + snapshot.revision : "new design") + " · " + snapshot.scope + "?";
    display();
    el("back").focus();
  };
  el("remove").onclick = () => {
    if (reducerOnly || phase !== "edit" || active || snapshot.map === undefined) return;
    if (dirty()) {
      status.textContent = "Save your edits or discard the draft and read the saved view before reviewing removal.";
      return;
    }
    const body = snapshot.withoutView();
    if (new TextEncoder().encode(body).length > 256 * 1024) { status.textContent = "Design exceeds 256 KiB. Use classic."; return; }
    approved = {body, removal: true};
    const target = el("removal-target");
    target.replaceChildren();
    for (const [label, value] of [["Database", db], ["Design document", "_design/" + design.value],
      ["Saved view", name.value], ["Reviewed revision", snapshot.revision]]) {
      const term = document.createElement("dt"), entry = document.createElement("dd");
      term.textContent = label;
      entry.textContent = value;
      target.append(term, entry);
    }
    phase = "confirm";
    status.textContent = "Review removal of this saved view.";
    display();
    el("back").focus();
  };
  el("back").onclick = () => { if (!active) { approved = null; phase = "edit"; status.textContent = ""; display(); (reducerOnly ? custom : map).focus(); } };
  el("confirm").onclick = async () => {
    if (phase !== "confirm" || active || !approved) return;
    const c = begin(), timer = setTimeout(() => c.abort(), 30000);
    let sent = false, code;
    const change = approved;
    try {
      if (change.removal || change.reducer) {
        // Re-read the live winner including its conflicts and stubs. A normal
        // revision-checked PUT below still handles a subsequent winning edit.
        const check = await readDesign(c);
        if (active !== c) return;
        const live = check.response.status === 200 && viewDesign(check.value, design.value, name.value, reducerOnly);
        if (!live || live.revision !== snapshot.revision || live.map !== snapshot.map ||
            live.reduce !== snapshot.reduce || (change.reducer ? live.withReducer(change.reducer) : live.withoutView()) !== change.body) {
          changed();
          if ([401, 403].includes(check.response.status)) {
            snapshot = null;
            map.value = reduce.value = "";
          }
          phase = "reconcile";
          status.textContent = (change.reducer ? "Reducer change" : "Removal") + " was not sent. The design changed or cannot be read (HTTP " +
            check.response.status + "). Read the current definition.";
          return;
        }
      }
      const {response, value} = await workspaceRequest(endpoint(), {method: "PUT", signal: c.signal,
        headers: {"Content-Type": "application/json"}, body: change.body}, boundedJsonText, () => {
        if (active !== c || !panel.open || !document.getElementById("views").open) throw new Error();
        if (change.removal || change.reducer) changed();
        sessionStorage.setItem(receipt, JSON.stringify(change.reducer ? [design.value, name.value, "reduce", snapshot.revision] : change.removal ?
          [design.value, name.value, "remove"] : [design.value, name.value]));
        pending = sent = true;
      }, verifyRoles);
      if (active !== c) return;
      code = response.status;
      if ([400, 401, 403, 409, 413, 415, 422].includes(code)) {
        sessionStorage.removeItem(receipt);
        pending = false;
        phase = "reconcile";
        if (change.reducer && [401, 403].includes(code)) {
          snapshot = null;
          map.value = reduce.value = "";
        }
        let reason;
        try { if (!change.reducer) reason = JSON.parse(value).reason; } catch { /* Non-JSON proxy reply. */ }
        status.textContent = "View change rejected (HTTP " + code + "). " +
          (typeof reason === "string" ? reason.slice(0, 512) + " " : "") + "Read the current definition before another review.";
      } else {
        const ack = parseUnambiguousJson(value);
        if (code !== 201) throw new Error();
        verifyRevisionAck(ack, "_design/" + design.value, snapshot.revision, response.headers.get("ETag"));
        sessionStorage.removeItem(receipt);
        pending = false;
        changed();
        reset();
        status.textContent = change.removal ? "Removed the saved view " + name.value + " from _design/" + design.value +
          " at revision " + ack.rev + ". Discover views to refresh the inventory." : "Saved _design/" + design.value + " / " + name.value + " at revision " + ack.rev + ". Discover views to run it.";
      }
    } catch {
      if (active === c) {
        phase = sent || change.removal || change.reducer ? "reconcile" : "blocked";
        status.textContent = sent ? "Outcome unconfirmed" + (code ? " (HTTP " + code + ")" : "") +
          ". Read the current definition. No automatic retry." : change.reducer ?
          "Reducer change was not sent. Check the current design for changes or conflicts." : change.removal ?
          "Removal was not sent. Read the current design before another review." : "Change was not sent. This tab could not prepare the request.";
      }
    } finally { clearTimeout(timer); if (active === c) approved = null; finish(c); }
  };
  function suspend() {
    active?.abort();
    active = approved = fresh = null;
    current.hidden = true;
    current.textContent = "";
    if (snapshot || pending) {
      phase = "reconcile";
      status.textContent = "Read the current definition before another review.";
    }
    display();
  }
  for (const parent of [panel, document.getElementById("views")]) {
    parent.addEventListener("toggle", () => { if (!parent.open) suspend(); });
  }
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  onWorkspaceExit(() => {
    suspend();
    // The receipt belongs to the previous caller. Restore it only when that caller returns.
    pending = false;
    reset();
    design.value = name.value = "";
    panel.open = false;
  });
  window.addEventListener("doedb-workspace-resume", restore);
  restore();
  return (d, v, revision) => {
    document.getElementById("views").open = true;
    panel.open = true;
    if (!abandon()) return;
    reducerOnly = !!revision; selectedRevision = revision;
    design.value = d; name.value = v;
    panel.querySelector("summary").focus();
    inspect();
  };
}
