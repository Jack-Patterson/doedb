"use strict";

// Summarize only unambiguous standard lists. The raw native object is always available.
function securityLists(wire) {
  const record = parseDocumentPage(wire);
  function member(object, name, missing) {
    if (object === null || typeof object !== "object" || Array.isArray(object)) throw new Error();
    const keys = Object.keys(object).filter(key => originalKey(key) === name);
    if (keys.length > 1) throw new Error();
    const value = object[keys[0]];
    return value === undefined ? missing : value;
  }
  if (member(record, "readers") !== undefined) throw new Error();
  const lists = new Map();
  for (const [group, title] of [["admins", "Administrator"], ["members", "Member"]]) {
    const section = member(record, group, {});
    for (const type of ["names", "roles"]) {
      const values = member(section, type, []);
      if (!Array.isArray(values) || !values.every(item => typeof item === "string" && item.startsWith("s"))) throw new Error();
      lists.set(title + " " + type, values.map(item => item.slice(1)));
    }
  }
  return lists;
}

function enableSecurity(caller) {
  const get = id => document.getElementById("security" + id);
  const panel = get(""), status = get("-status"), read = get("-read");
  const endpoint = "../../" + encodeURIComponent(db) + "/_security";
  let active;
  function clear() {
    get("-data").hidden = true;
    get("-raw").open = false;
    get("-summary").replaceChildren();
    get("-object").textContent = "";
  }
  function suspend() {
    active?.abort();
    active = null;
    panel.open = false;
    clear();
    status.textContent = "";
    read.disabled = false;
  }
  panel.hidden = false;
  panel.ontoggle = () => { if (!panel.open || document.hidden) suspend(); };
  window.addEventListener("pagehide", suspend);
  document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); });
  window.addEventListener("pageshow", event => { if (event.persisted) suspend(); });

  read.onclick = async () => {
    if (active || !panel.open || document.hidden) return;
    clear();
    const controller = new AbortController();
    active = controller;
    read.disabled = true;
    status.textContent = "Reading permissions…";
    const timer = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(endpoint, {
        mode: "same-origin", credentials: "same-origin", redirect: "error",
        cache: "no-store", signal: controller.signal, headers: {Accept: "application/json"}
      });
      if (response.status !== 200) throw new Error("HTTP " + response.status);
      const text = await response.text();
      JSON.parse(text);
      if (await sessionName(controller) !== caller) throw new Error("Session changed. Reload the workspace.");
      if (controller !== active || !panel.open || document.hidden) return;
      status.textContent = "Read only. This snapshot shows what the server returned. Permissions can change or the database can be replaced after the read.";
      try {
        for (const [title, items] of securityLists(text)) {
          const label = document.createElement("dt"), value = document.createElement("dd");
          label.textContent = title;
          value.textContent = items.length ? JSON.stringify(items) : "None listed";
          get("-summary").append(label, value);
        }
      } catch {
        get("-raw").open = true;
        status.textContent += " Summary unavailable. Inspect the raw JSON.";
      }
      get("-object").textContent = text;
      get("-data").hidden = false;
    } catch (error) {
      if (active === controller) status.textContent = "Permission inspection unavailable. " + error.message;
    } finally {
      clearTimeout(timer);
      if (active === controller) { active = null; read.disabled = false; }
    }
  };
}
