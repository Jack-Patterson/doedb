"use strict";

// Move focus within the current route. Opening, loading and authorizing a panel
// remain the responsibility of that panel.
function enableSectionNavigation() {
  const nav = document.getElementById("section-nav");
  const items = Array.from(nav.querySelectorAll("button"), button => {
    const group = document.getElementById(button.getAttribute("aria-controls"));
    return {button, group};
  });
  const browse = items[0];
  if (catalog) browse.button.textContent = "Databases";

  function mark(current) {
    for (const item of items) {
      if (item === current) item.button.setAttribute("aria-current", "location");
      else item.button.removeAttribute("aria-current");
    }
  }
  for (const item of items) {
    item.button.onclick = () => {
      if (!workspaceCurrent() || nav.hidden || item.group.hidden) return;
      const target = item !== browse ? item.group.querySelector(".group-heading") :
        catalog ? document.getElementById("database") : document.getElementById("section");
      target.focus({preventScroll: true});
      item.group.scrollIntoView({block: "start"});
      mark(item);
    };
    item.group.addEventListener("focusin", () => mark(item));
  }

  // Keep the rail in step with pointer/touch scrolling as well as keyboard
  // focus. Near the end several short sections may share the viewport.
  let frame;
  function followScroll() {
    if (frame || nav.hidden) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (nav.hidden || !workspaceCurrent()) return;
      const visible = items.filter(item => !item.group.hidden);
      const focused = visible.find(item => item.group.contains(document.activeElement));
      if (focused) {
        const rect = focused.group.getBoundingClientRect();
        if (rect.top < innerHeight && rect.bottom > 0) { mark(focused); return; }
      }
      const bottom = Math.ceil(scrollY + innerHeight) >= document.documentElement.scrollHeight;
      const first = visible.find(item => item.group.getBoundingClientRect().bottom > innerHeight * .25);
      mark(bottom ? visible[visible.length - 1] : first || browse);
    });
  }
  window.addEventListener("scroll", followScroll, {passive: true, signal: workspaceRetired.signal});
  window.addEventListener("resize", followScroll, {signal: workspaceRetired.signal});

  // Observe only the availability of top-level panels. Nested input, output
  // and disclosures do not affect which sections exist.
  const observer = new MutationObserver(sync);
  function sync() {
    for (const item of items.slice(1)) {
      const panels = item.group.querySelectorAll(":scope > :not(h2, template)");
      item.button.hidden = item.group.hidden = !Array.from(panels).some(panel => !panel.hidden);
      for (const panel of panels) observer.observe(panel, {attributes: true, attributeFilter: ["hidden"]});
    }
    nav.hidden = items.slice(1).every(item => item.group.hidden);
    if (!items.some(item => !item.group.hidden && item.button.hasAttribute("aria-current"))) mark(browse);
  }
  for (const {group} of items.slice(1)) observer.observe(group, {childList: true});
  sync();
  window.addEventListener("pagehide", () => { nav.hidden = true; });
  window.addEventListener("doedb-workspace-resume", sync, {signal: workspaceRetired.signal});
  workspaceRetired.signal.addEventListener("abort", () => {
    observer.disconnect();
    nav.hidden = true;
  }, {once: true});
}
