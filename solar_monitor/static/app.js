/** Entry point: shows the view that the address names, refreshes it every minute and fits it to the window. */

import * as checkDialog from "./js/check-dialog.js";
import { $ } from "./js/dom.js";
import * as historyView from "./js/history.js";
import * as home from "./js/home.js";
import * as live from "./js/live.js";
import * as panelDialog from "./js/panel-dialog.js";
import * as panels from "./js/panels.js";
import * as pgeDialog from "./js/pge-dialog.js";
import * as settings from "./js/settings.js";
import { getJSON, state } from "./js/state.js";
import { closePopover, hideTooltip, initOverlays, isPopoverOpen, placePopover, reportLoadError } from "./js/ui.js";
import * as updateDialog from "./js/update-dialog.js";

const REFRESH_MS = 60_000;
const RESIZE_SETTLE_MS = 150;
const views = { home, history: historyView, panels, settings };
/** A refresh was skipped because a window or popover was open; it runs when they are closed. */
let missedRefresh = false;
/** The server has said which controls to show. Until then every refresh asks again. */
let hasSession = false;

async function refresh() {
  missedRefresh = false;
  if (!hasSession) showSessionControls();
  try {
    await views[state.view].load();
  } catch (error) {
    reportLoadError(error);
  }
  placePopover();
}

function showView(view) {
  state.view = view;
  for (const link of document.querySelectorAll("[data-view]")) {
    if (link.dataset.view === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  for (const section of document.querySelectorAll(".view")) section.hidden = section.id !== `view-${view}`;
  hideTooltip();
  closePopover();
  live.sync();
  refresh();
}

function route() {
  const view = location.hash.slice(1);
  showView(Object.hasOwn(views, view) ? view : "home");
}

const overlayOpen = () => panelDialog.isOpen() || checkDialog.isOpen() || pgeDialog.isOpen() || updateDialog.isOpen() || isPopoverOpen();

/** Catch up on a skipped refresh, unless another window or popover opened in place of the one that closed. */
function refreshIfMissed() {
  queueMicrotask(() => {
    if (missedRefresh && !document.hidden && !overlayOpen()) refresh();
  });
}

/** changed: something was sent to PG&E from its window, so Home's PG&E warnings may be out of date. */
function afterPgeWindow(changed) {
  if (changed) missedRefresh = true;
  refreshIfMissed();
}

/** Show the Settings button and the footer's links for what this server can do, and start live readings when it has them. */
async function showSessionControls() {
  try {
    const session = await getJSON("/api/session");
    $("check-open").hidden = !session.check;
    $("pge-open").hidden = !session.pge;
    $("footer-tools").hidden = !(session.check || session.pge);
    live.setAvailable(session.live);
    const version = $("app-version");
    version.textContent = session.version ? `Version ${session.version}` : "";
    version.hidden = !session.version;
    $("update-open").hidden = !session.update;
    $("settings-open").hidden = !session.settings;
    hasSession = true;
  } catch (error) {
    console.warn(error);
  }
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
live.init(home.showLive);
historyView.init();
panels.init();
panelDialog.init(refreshIfMissed);
checkDialog.init(refreshIfMissed);
pgeDialog.init(afterPgeWindow);
updateDialog.init(refreshIfMissed);
window.addEventListener("hashchange", route);
window.addEventListener("resize", onResize);
document.addEventListener("visibilitychange", () => {
  live.sync();
  if (!document.hidden) refresh();
});
route();
setInterval(() => {
  if (document.hidden) return;
  if (overlayOpen()) missedRefresh = true;
  else refresh();
}, REFRESH_MS);
