/**
 * Entry point: picks the view from the URL hash, refreshes it every minute, and re-fits it on resize.
 * Home's power numbers also follow live readings every few seconds while it is shown (live.js).
 */

import * as checkDialog from "./js/check-dialog.js";
import { $ } from "./js/dom.js";
import * as historyView from "./js/history.js";
import * as home from "./js/home.js";
import * as live from "./js/live.js";
import * as panelDialog from "./js/panel-dialog.js";
import * as panels from "./js/panels.js";
import * as pgeDialog from "./js/pge-dialog.js";
import { getJSON, state } from "./js/state.js";
import { closePopover, hideTooltip, initOverlays, isPopoverOpen, placePopover, reportLoadError } from "./js/ui.js";

const REFRESH_MS = 60_000;
const RESIZE_SETTLE_MS = 150;
const views = { home, history: historyView, panels };
/** A timed refresh was skipped because an overlay was open; it runs as soon as the overlays close. */
let missedRefresh = false;
/** The server has said which controls to show; until then every refresh asks again. */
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
  for (const link of document.querySelectorAll(".tabs a")) {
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

const overlayOpen = () => panelDialog.isOpen() || checkDialog.isOpen() || pgeDialog.isOpen() || isPopoverOpen();

/** After an overlay closes (and no other one opened in its place), catch up on a skipped refresh. */
function refreshIfMissed() {
  queueMicrotask(() => {
    if (missedRefresh && !document.hidden && !overlayOpen()) refresh();
  });
}

/**
 * After the PG&E window closes. When a pull or sign-in step ran in it (changed), Home's PG&E warnings may be
 * out of date, so the view refreshes now, or as soon as no other overlay is open; else only a skipped refresh runs.
 */
function afterPgeWindow(changed) {
  if (changed) missedRefresh = true;
  refreshIfMissed();
}

/**
 * Show Troubleshoot when the server can run the connection test, and Check against PG&E when it has a
 * PG&E sign-in (Sign out shows by itself when sign-in is on). Live readings start when the server has them.
 */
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
