"use strict";

function enableIndexPins(panel) {
  const get = id => document.getElementById(id);
  const choice = get("pin-choice"), preview = get("pin-preview"), status = get("pin-status");
  const editor = get("query"), review = get("pin-review"), output = get("pin-json");
  const scoped = partition !== null;
  let pairs = [], reviewed;
  get("pin-scope").textContent = scoped ?
    "The inventory is database-wide. Only partition indexes can be selected here." :
    "Only database-wide indexes can be selected here.";
  function discard() {
    reviewed = null;
    review.hidden = true;
    output.textContent = get("pin-question").textContent = status.textContent = "";
  }
  function clear() {
    discard();
    pairs = [];
    choice.replaceChildren();
    choice.disabled = preview.disabled = true;
  }
  function populate(rows, total, records) {
    clear();
    // Mango accepts only [design, name], with no type discriminator. Withhold
    // collisions even when just one of the matching indexes has type json.
    if (total !== String(rows.length) || !rows.every(row => row && typeof row.name === "string" &&
        typeof row.type === "string" && (typeof row.ddoc === "string" || (row.ddoc === null && row.type === "special")))) {
      status.textContent = "A complete index inventory is required to prepare a pin.";
      return;
    }
    const identities = rows.map(({ddoc, name}) => JSON.stringify([ddoc, name]));
    const seen = new Set(), repeated = new Set();
    for (const identity of identities) {
      if (seen.has(identity)) repeated.add(identity);
      seen.add(identity);
    }
    function namedJsonDefinition(record) {
      try {
        const fields = protocolFields(record.def).fields;
        return Array.isArray(fields) && fields.length > 0 && fields.every(field => {
          const entries = Object.entries(protocolFields(field));
          return entries.length === 1 && entries[0][0].length > 0 && ["sasc", "sdesc"].includes(entries[0][1]);
        });
      } catch { return false; }
    }
    pairs = rows.filter((row, i) => row.type === "json" && row.partitioned === scoped &&
      row.ddoc?.startsWith("_design/") && row.ddoc.length > 8 && row.name.length > 0 &&
      !/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(row.ddoc + row.name) &&
      !repeated.has(identities[i]) && namedJsonDefinition(records[i])).map(row => [row.ddoc, row.name]);
    choice.add(new Option("Choose an index", ""));
    for (const [i, pair] of pairs.entries()) choice.add(new Option(JSON.stringify(pair), String(i)));
    choice.disabled = !pairs.length;
    if (!pairs.length) status.textContent = "No unambiguous named JSON index for this scope.";
  }
  function available() {
    return workspaceCurrent() && !partitionClosed && panel.open && !panel.hidden && !choice.disabled && choice.value !== "";
  }
  get("pin-open").onclick = () => {
    if (!workspaceCurrent() || partitionClosed || panel.hidden) return;
    panel.open = true;
    panel.querySelector("summary").focus();
  };
  choice.onchange = () => { discard(); preview.disabled = !available(); };
  editor.addEventListener("input", discard);
  get("pin-cancel").onclick = () => { discard(); preview.focus(); };
  preview.onclick = () => {
    discard();
    if (!available()) return;
    const source = editor.value, pair = pairs[choice.selectedIndex - 1];
    const limit = 65536;
    if (source.length > limit) { status.textContent = "Draft exceeds the 65,536-unit preview limit."; return; }
    try {
      const record = parseDocumentPage(source.trim() ? source : '{"selector":{},"limit":20}');
      const fields = protocolFields(record);
      if (!fields.selector || typeof fields.selector !== "object" || Array.isArray(fields.selector)) throw new Error();
      if (Object.hasOwn(fields, "partition") && fields.partition !== "s" + (partition ?? "")) {
        status.textContent = "The draft partition differs from this workspace. Review the editor first.";
        return;
      }
      if (scoped && (typeof fields.limit !== "string" || !/^(?:[1-9]|[1-4][0-9]|50)$/.test(fields.limit))) {
        status.textContent = "Set a limit from 1 to 50 in the partition draft first.";
        return;
      }
      const options = [];
      for (const [key, value] of Object.entries(record)) {
        const name = originalKey(key);
        if (!["use_index", "allow_fallback", "bookmark"].includes(name)) {
          options.push(JSON.stringify(name) + ": " + formatDocument(value, 0));
        }
      }
      options.push('"use_index": ' + JSON.stringify(pair), '"allow_fallback": false');
      const text = "{\n  " + options.join(",\n  ") + "\n}";
      if (text.length > limit) throw new Error();
      reviewed = {source, text, pair};
      output.textContent = text;
      const bookmark = Object.hasOwn(fields, "bookmark");
      get("pin-question").textContent = "Use " + JSON.stringify(pair) + " with fallback disabled? " +
        (bookmark ? "This removes the top-level bookmark to start a new run. " : "") +
        "Other options, including any skip, are kept. Index definitions may change between requests.";
      get("pin-apply").textContent = bookmark ? "Replace draft and remove bookmark" : source.trim() ? "Replace draft with preview" : "Insert preview";
      status.textContent = "Review the proposed JSON before changing the editor.";
      review.hidden = false;
      output.focus();
    } catch {
      status.textContent = "Cannot prepare this draft. Use a bounded JSON object with one selector object and unique top-level options.";
    }
  };
  get("pin-apply").onclick = () => {
    if (!reviewed || !available() || reviewed.pair !== pairs[choice.selectedIndex - 1] || editor.value !== reviewed.source) {
      discard();
      return;
    }
    editor.value = reviewed.text;
    editor.dispatchEvent(new Event("input", {bubbles: true}));
    get("explain").open = true;
    editor.focus();
  };
  function close() {
    discard();
    choice.selectedIndex = choice.options.length ? 0 : -1;
    preview.disabled = true;
  }
  return {clear, close, populate};
}
