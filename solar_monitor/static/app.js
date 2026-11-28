/** Entry point: picks the view from the URL hash, refreshes it every minute, and re-fits it on resize. */

import * as historyView from "./js/history.js";
import * as home from "./js/home.js";
import * as panelDialog from "./js/panel-dialog.js";
import * as panels from "./js/panels.js";
import { state } from "./js/state.js";
import { closePopover, hideTooltip, initOverlays, isPopoverOpen, placePopover, reportLoadError } from "./js/ui.js";

const REFRESH_MS = 60_000;
const RESIZE_SETTLE_MS = 150;
const views = { home, history: historyView, panels };

async function refresh() {
  try {
    await views[state.view].load();
  } catch (error) {
    reportLoadError(error);
  }
  placePopover();
}

function showView(view) {
  state.view = view;
  for (const link of document.querySelectorAll(".tabs a")) {
    if (link.dataset.view === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  for (const section of document.querySelectorAll(".view")) section.hidden = section.id !== `view-${view}`;
  hideTooltip();
  closePopover();
  refresh();
}

function route() {
  const view = location.hash.slice(1);
  showView(views[view] ? view : "home");
}

let resizeTimer;
function onResize() {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    views[state.view].redraw();
    panelDialog.redraw();
    placePopover();
  }, RESIZE_SETTLE_MS);
}

initOverlays();
historyView.init();
panels.init();
panelDialog.init();
window.addEventListener("hashchange", route);
window.addEventListener("resize", onResize);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
route();
setInterval(() => {
  if (!document.hidden && !panelDialog.isOpen() && !isPopoverOpen()) refresh();
}, REFRESH_MS);
