"use strict";

function enableQueryBuilder(panel, editor) {
  const el = name => document.getElementById("builder-" + name);
  const box = el("panel"), rows = el("filters"), preview = el("preview");
  const operators = ["$eq", "$ne", "$gt", "$gte", "$lt", "$lte", "$exists", "$in"];
  const types = ["Text", "Number", "True", "False", "Null", "Array"];
  let reviewedDraft = null;

  function discardPreview() {
    reviewedDraft = null;
    preview.textContent = "";
    el("review").hidden = true;
  }
  function close() {
    discardPreview();
    rows.replaceChildren();
    el("limit").value = "20";
    el("message").textContent = "";
    box.hidden = true;
    el("toggle").setAttribute("aria-expanded", "false");
  }
  function predicate(row) {
    const path = row.querySelector(".builder-path").value;
    if (!path || path.length > 200 || /[\\\u0000-\u001f\u007f\ud800-\udfff]/u.test(path) ||
        path.split(".").some(part => !part || part.trim() !== part || part.startsWith("$"))) {
      throw new Error("Enter a field path with nonempty names separated by dots. Backslashes and names starting with $ require the JSON editor.");
    }
    const op = row.querySelector(".builder-op").value;
    const type = row.querySelector(".builder-type").value;
    const value = row.querySelector(".builder-value").value;
    if (!operators.includes(op) || !types.includes(type) ||
        (op === "$exists" && !["True", "False"].includes(type)) || (op === "$in" && type !== "Array")) {
      throw new Error("Choose a supported operator and value type.");
    }
    let token;
    if (type === "Text") {
      if (/[\ud800-\udfff]/u.test(value)) throw new Error("Enter valid Unicode text.");
      token = JSON.stringify(value);
    } else if (type === "Number") {
      if (!/^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$/.test(value)) throw new Error("Enter a JSON number, such as 12.50.");
      if (/[eE.]/.test(value) && !Number.isFinite(Number(value))) throw new Error("Use a finite decimal or exponent.");
      token = value;
    } else if (type === "Array") {
      let array;
      try { array = JSON.parse(value); } catch { /* Report one bounded, value-free error. */ }
      if (!Array.isArray(array) || array.length > 32 ||
          array.some(v => v !== null && (!["string", "boolean", "number"].includes(typeof v) ||
            (typeof v === "number" && !Number.isFinite(v)) || (typeof v === "string" && /[\ud800-\udfff]/u.test(v))))) {
        throw new Error("Enter a JSON array of up to 32 strings, numbers, booleans or nulls.");
      }
      token = value; // The parse above only checks the shape. Keep the user's wire tokens.
    } else {
      token = type.toLowerCase();
    }
    return "{" + JSON.stringify(path) + ": {" + JSON.stringify(op) + ": " + token + "}}";
  }
  function build() {
    const predicates = Array.from(rows.children, (row, i) => {
      try { return predicate(row); }
      catch (error) { throw new Error("Filter " + (i + 1) + ": " + error.message); }
    });
    const limit = el("limit").value;
    if (!/^(?:[1-9]|[1-4]\d|50)$/.test(limit)) throw new Error("Enter a page limit from 1 to 50.");
    return '{\n  "selector": {"$and": [\n    ' + predicates.join(",\n    ") + '\n  ]},\n  "limit": ' + limit + '\n}';
  }
  function validate() {
    discardPreview();
    try { build(); el("generate").disabled = false; el("message").textContent = ""; }
    catch (error) { el("generate").disabled = true; el("message").textContent = error.message; }
  }
  function arrange() {
    [...rows.children].forEach((row, i) => {
      row.querySelector("legend").textContent = "Filter " + (i + 1);
      const remove = row.querySelector("button");
      remove.disabled = rows.children.length === 1;
      remove.setAttribute("aria-label", "Remove filter " + (i + 1));
    });
    el("add").disabled = rows.children.length >= 8;
    validate();
  }
  function add() {
    if (rows.children.length >= 8) return;
    const row = el("row").content.firstElementChild.cloneNode(true);
    const op = row.querySelector(".builder-op"), kind = row.querySelector(".builder-type"), value = row.querySelector(".builder-value");
    function updateType() {
      for (const option of kind.options) {
        option.disabled = op.value === "$in" ? option.value !== "Array" :
          op.value === "$exists" && !["True", "False"].includes(option.value);
      }
      if (kind.selectedOptions[0].disabled) kind.value = op.value === "$in" ? "Array" : "True";
      value.parentElement.hidden = !["Text", "Number", "Array"].includes(kind.value);
      value.placeholder = kind.value === "Array" ? '["active", null]' : kind.value === "Number" ? "12.50" : "Literal text";
    }
    row.onchange = () => { updateType(); validate(); };
    row.querySelector("button").onclick = () => {
      const neighbor = row.nextElementSibling || row.previousElementSibling;
      if (!neighbor) return;
      row.remove();
      arrange();
      neighbor.querySelector("input").focus();
    };
    rows.append(row);
    updateType();
    arrange();
    row.querySelector("input").focus();
  }
  el("toggle").onclick = () => {
    if (!box.hidden) { close(); return; }
    box.hidden = false;
    el("toggle").setAttribute("aria-expanded", "true");
    add();
  };
  el("add").onclick = add;
  box.addEventListener("input", validate);
  editor.addEventListener("input", discardPreview);
  el("generate").onclick = () => {
    if (el("generate").disabled || box.hidden) return;
    preview.textContent = build();
    reviewedDraft = editor.value;
    el("apply").textContent = reviewedDraft.length ? "Replace existing JSON with preview" : "Insert preview into editor";
    el("review").hidden = false;
    preview.focus();
  };
  el("apply").onclick = () => {
    if (!workspaceCurrent() || (partition !== null && partitionClosed) || box.hidden || reviewedDraft === null) return;
    if (editor.value !== reviewedDraft || build() !== preview.textContent) { validate(); return; }
    editor.value = preview.textContent;
    editor.dispatchEvent(new Event("input", {bubbles: true}));
    editor.focus();
  };
  panel.addEventListener("toggle", () => { if (!panel.open) close(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  onWorkspaceExit(close);
  return close;
}
