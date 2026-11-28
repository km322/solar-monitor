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
/** A timed refresh was skipped because an overlay was open; it runs as soon as the overlays close. */
let missedRefresh = false;

async function refresh() {
  missedRefresh = false;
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

/** After an overlay closes (and no other one opened in its place), catch up on a skipped refresh. */
function refreshIfMissed() {
  queueMicrotask(() => {
    if (missedRefresh && !document.hidden && !panelDialog.isOpen() && !isPopoverOpen()) refresh();
  });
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

initOverlays(refreshIfMissed);
historyView.init();
panels.init();
panelDialog.init(refreshIfMissed);
window.addEventListener("hashchange", route);
window.addEventListener("resize", onResize);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
route();
setInterval(() => {
  if (document.hidden) return;
  if (panelDialog.isOpen() || isPopoverOpen()) missedRefresh = true;
  else refresh();
}, REFRESH_MS);
