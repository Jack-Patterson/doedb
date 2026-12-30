"use strict";

// Operate on the existing lossless record. Each frame indexes only its immediate
// children, including independently selectable occurrences of repeated keys.
function explorerFrame(value, label) {
  const entries = [], counts = new Map(), array = Array.isArray(value);
  let limited = false;
  for (const key in value) {
    if (!Object.hasOwn(value, key)) continue;
    if (entries.length === 256) { limited = true; break; }
    const name = array ? key : originalKey(key);
    const occurrence = (counts.get(name) || 0) + 1;
    counts.set(name, occurrence);
    entries.push({name, occurrence, value: value[key]});
  }
  return {entries, counts, label, array, limited, offset: 0};
}

function createExplorer(host) {
  const panel = document.querySelector("#explorer-template").content.firstElementChild.cloneNode(true);
  host.append(panel);
  const get = name => panel.querySelector(".explorer-" + name);
  const path = get("path"), note = get("note"), rows = get("rows"), up = get("up");
  const prev = get("prev"), next = get("next");
  const page = 16;
  let root, rootLabel, expired = false, stack = [];

  function reset() {
    stack = [];
    rows.replaceChildren();
    path.textContent = note.textContent = "";
    prev.hidden = next.hidden = up.hidden = true;
  }
  function expire() {
    expired = true;
    root = undefined;
    panel.open = false;
    reset();
  }
  onWorkspaceExit(expire);
  document.addEventListener("visibilitychange", () => { if (document.hidden) expire(); });

  function available() {
    return panel.open && panel.isConnected && workspaceCurrent() && !partitionClosed;
  }
  function quotedPreview(text, limit) {
    // Keep a Unicode scalar intact at the end of a shortened label or string.
    const end = text.codePointAt(limit - 1) > 0xffff ? limit - 1 : limit;
    return JSON.stringify(text.slice(0, end));
  }
  function render() {
    if (!available()) return;
    const frame = stack.at(-1);
    path.textContent = stack.map(f => f.label).join(" › ");
    up.hidden = stack.length === 1;
    prev.hidden = frame.offset === 0;
    const end = Math.min(frame.entries.length, frame.offset + page);
    next.hidden = end === frame.entries.length;
    const count = frame.entries.length;
    note.textContent = count ? "Entries " + (frame.offset + 1) + "–" + end + " of " + (frame.limited ? "the first 256" : count) +
      (frame.limited ? ". See the JSON above for remaining entries." : ".") : (frame.array ? "Empty array." : "Empty object.");
    rows.replaceChildren();
    for (let i = frame.offset; i < end; i++) {
      const {name, occurrence, value} = frame.entries[i];
      const longName = name.length > 96;
      let label = frame.array ? "[" + name + "]" : quotedPreview(name, 96);
      if (longName) label += "… (field " + (i + 1) + ", shortened)";
      if (frame.counts.get(name) > 1) label += " (occurrence " + occurrence + ")";
      const pair = document.createElement("div"), term = document.createElement("dt"), desc = document.createElement("dd");
      term.textContent = label;
      if (value !== null && typeof value === "object") {
        const type = Array.isArray(value) ? "array" : "object";
        if (stack.length >= 16) desc.textContent = type + " · depth limit. See JSON above.";
        else {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = "Open " + type;
          button.setAttribute("aria-label", button.textContent + " " + label);
          button.onclick = () => {
            if (!available()) return;
            frame.returnIndex = i - frame.offset;
            stack.push(explorerFrame(value, label));
            render();
            path.focus();
          };
          desc.append(button);
        }
      } else if (typeof value === "string" && value.startsWith("s")) {
        desc.textContent = value.length > 161 ? quotedPreview(value.slice(1), 160) + "… (string preview)" : JSON.stringify(value.slice(1));
      } else {
        desc.textContent = typeof value === "string" && value.length > 160 ? "Long number · see exact value in JSON above." : String(value);
      }
      pair.append(term, desc);
      rows.append(pair);
    }
  }
  up.onclick = () => {
    if (!available() || stack.length < 2) return;
    stack.pop();
    render();
    rows.children[stack.at(-1).returnIndex]?.querySelector("button")?.focus();
  };
  for (const [button, step] of [[prev, -page], [next, page]]) button.onclick = () => {
    if (!available() || button.hidden) return;
    stack.at(-1).offset += step;
    render();
    path.focus();
  };
  panel.ontoggle = () => {
    reset();
    if (!available()) return;
    if (!root) {
      note.textContent = expired ? "Reload the document to explore a fresh copy." :
        "This selection exceeds the explorer limit of 262,144 formatted characters. Use the JSON above or select a smaller top-level field.";
      return;
    }
    stack = [explorerFrame(root, rootLabel)];
    render();
  };
  return (record, length, selectedField) => {
    panel.open = false;
    reset();
    root = !expired && length <= 262144 ? record : undefined;
    rootLabel = selectedField ? "Selected field" : "Document";
  };
}
