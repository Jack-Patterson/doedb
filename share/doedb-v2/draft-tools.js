"use strict";

function enableDraftTools(id) {
  const editor = document.getElementById(id);
  const panel = editor.closest("dialog, details");
  const group = document.getElementById(id + "-tools");
  group.append(document.getElementById("draft-tools-template").content.cloneNode(true));
  const status = group.querySelector('[role="status"]');
  const undo = group.querySelector('[data-action="undo"]');
  for (const button of group.querySelectorAll("button")) button.setAttribute("aria-controls", id);
  let previous;

  function clear() {
    previous = undefined;
    undo.hidden = true;
    status.textContent = "";
  }
  function editable() {
    return panel.open && !panel.hidden && !editor.readOnly && !editor.matches(":disabled");
  }
  function sync() {
    group.hidden = !editable();
    if (group.hidden) clear();
  }
  const observer = new MutationObserver(sync);
  for (const node of [panel, editor, editor.closest("fieldset")].filter(Boolean)) {
    observer.observe(node, {attributes: true, attributeFilter: ["open", "hidden", "readonly", "disabled"]});
  }
  editor.addEventListener("input", clear);
  panel.addEventListener(panel.matches("dialog") ? "close" : "toggle", sync);
  document.addEventListener("visibilitychange", () => { if (document.hidden) clear(); });
  onWorkspaceExit(clear);

  function replace(text) {
    editor.value = text;
    editor.dispatchEvent(new Event("input", {bubbles: true}));
  }
  group.addEventListener("click", event => {
    const action = event.target.closest("button")?.dataset.action;
    if (!action || !workspaceCurrent() || partitionClosed || !editable()) return;
    const source = editor.value;
    if (action === "undo") {
      const restore = previous;
      clear();
      if (restore && source === restore.after) {
        replace(restore.before);
        status.textContent = "Previous draft restored.";
      }
      editor.focus();
      return;
    }
    // Bound the parse and walk before allowing the formatter to indent.
    const limit = 65536;
    if (source.length > limit) {
      status.textContent = "Local JSON tools support up to 65,536 UTF-16 code units.";
      return;
    }
    let value;
    try { value = parseDocumentPage(source); }
    catch { status.textContent = "Invalid JSON. Check quotes, commas and brackets."; return; }
    if (value === null || Array.isArray(value) || typeof value !== "object") {
      status.textContent = "Enter a JSON object at the top level.";
      return;
    }
    if (id === "draft" && Object.keys(value).some(key => originalKey(key).startsWith("_"))) {
      status.textContent = "DoeDB manages fields beginning with an underscore. Remove them from the draft.";
      return;
    }
    if (action === "check") { status.textContent = "Valid JSON object. Server checks still apply."; return; }
    let count = 0;
    function withinBudget(node, depth) {
      if (++count > 4096 || depth > 48) return false;
      return !node || typeof node !== "object" || Object.values(node).every(child => withinBudget(child, depth + 1));
    }
    if (!withinBudget(value, 1)) { status.textContent = "Draft is too complex for local formatting."; return; }
    const result = formatDocument(value, action === "format" ? 2 : 0);
    if (result.length > limit) { status.textContent = "Formatted output exceeds the local size limit."; return; }
    if (result === source) { status.textContent = "Draft already has this formatting."; return; }
    replace(result);
    previous = {before: source, after: result};
    undo.hidden = false;
    status.textContent = action === "format" ? "Draft formatted." : "Draft compacted.";
  });
}
