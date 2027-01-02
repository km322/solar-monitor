/** What several views share: the chart tooltip, the info popover, tiles, tables, the banner and the parts of the windows. */

import { $, el, icon, setChildren } from "./dom.js";
import { isFilled } from "./filled.js";
import { fmtFullDay, parseLocalDate } from "./format.js";

const PHONE_PX = 640;

const tooltip = $("tooltip");
const popover = $("popover");
let popoverAnchor = null;
/** The chart mark that a key or the focus shows the tooltip for; null when it follows the pointer. */
let tooltipAnchor = null;
let onPopoverClosed;

/** Where the tooltip and the popover must be to show: a modal dialog covers everything outside it. */
function topLayerHost(node) {
  return node.closest("dialog[open]") || document.body;
}

/** Take the tooltip and the popover out of a dialog that closed. */
export function returnOverlaysToPage() {
  document.body.append(tooltip, popover);
}

export function showTooltip(event, title, rows, notes = []) {
  tooltip.replaceChildren(el("div", { className: "tt-title", text: title }));
  for (const row of rows) {
    const key = el("span", { className: "tt-key", "aria-hidden": "true" });
    key.style.background = row.color || "transparent";
    tooltip.append(el("div", { className: "tt-row" }, [el("strong", { text: row.value }), el("span", { className: "tt-label" }, [key, row.label])]));
  }
  for (const note of notes) tooltip.append(el("div", { className: "tt-note", text: note }));
  const host = topLayerHost(event.target);
  if (tooltip.parentNode !== host) host.append(tooltip);
  tooltip.hidden = false;
  if (event.type.startsWith("pointer")) {
    tooltipAnchor = null;
    const box = tooltip.getBoundingClientRect();
    moveTooltip(event.clientX + 16, event.clientY - box.height - 14);
  } else {
    tooltipAnchor = event.target;
    placeTooltip();
  }
}

/** Keep the tooltip on screen, flipping it left of x when it would run off the right edge. */
function moveTooltip(x, y) {
  const box = tooltip.getBoundingClientRect();
  if (x + box.width > window.innerWidth - 8) x = Math.max(8, x - box.width - 32);
  tooltip.style.left = `${x}px`;
  tooltip.style.top = `${Math.max(8, y)}px`;
}

/** Above the anchor's plot (below it when there is no room), so a tapped or focused bar stays visible. */
function placeTooltip() {
  const box = tooltip.getBoundingClientRect();
  const target = tooltipAnchor.getBoundingClientRect();
  let y = target.top - box.height - 8;
  if (y < 8) y = Math.min(target.bottom + 8, window.innerHeight - box.height - 8);
  moveTooltip(target.left + target.width / 2 + 10, y);
}

export function hideTooltip() {
  tooltip.hidden = true;
  tooltipAnchor = null;
}

/** On scroll, only a keyboard-focused mark still in view keeps its tooltip: any other would float over something else. */
function followScroll() {
  if (tooltip.hidden) return;
  const keyboard = tooltipAnchor?.isConnected && tooltipAnchor.matches(":focus-visible");
  const a = keyboard ? tooltipAnchor.getBoundingClientRect() : null;
  if (a && a.bottom > 0 && a.top < window.innerHeight) placeTooltip();
  else hideTooltip();
}

function openPopover(anchor, title, content) {
  closePopover();
  const close = el("button", { type: "button", className: "icon-btn icon-btn-sm", "aria-label": "Close", onclick: closePopover }, [icon("close")]);
  setChildren(popover, [el("div", { className: "pop-head" }, [el("strong", { text: title }), close]), ...content]);
  popover.setAttribute("aria-label", title);
  const host = topLayerHost(anchor);
  if (popover.parentNode !== host) host.append(popover);
  popover.hidden = false;
  popoverAnchor = anchor;
  anchor.setAttribute("aria-expanded", "true");
  placePopover();
  close.focus({ preventScroll: true });
}

export const isPopoverOpen = () => popoverAnchor !== null;

/** Keep the popover next to its button, or close it when that scrolled out of view or was drawn again. */
export function placePopover() {
  if (!popoverAnchor) return;
  const a = popoverAnchor.getBoundingClientRect();
  if (!popoverAnchor.isConnected || a.bottom < 0 || a.top > window.innerHeight) {
    closePopover();
    return;
  }
  const box = popover.getBoundingClientRect();
  const x = Math.min(Math.max(12, a.left + a.width / 2 - box.width / 2), window.innerWidth - box.width - 12);
  let y = a.bottom + 8;
  if (y + box.height > window.innerHeight - 12) y = Math.max(12, a.top - box.height - 8);
  popover.style.left = `${x}px`;
  popover.style.top = `${y}px`;
}

export function closePopover() {
  if (!popoverAnchor) return;
  popover.hidden = true;
  popoverAnchor.setAttribute("aria-expanded", "false");
  const anchor = popoverAnchor;
  popoverAnchor = null;
  if (popover.contains(document.activeElement)) anchor.focus({ preventScroll: true });
  onPopoverClosed();
}

/** Make a button open a popover with this title and what build returns. */
export function wirePopover(button, title, build) {
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    if (popoverAnchor === button) closePopover();
    else openPopover(button, title, build());
  });
  return button;
}

/** Close the popover of a button in container, before that is drawn again. */
export function closePopoverIn(container) {
  if (popoverAnchor && container.contains(popoverAnchor)) closePopover();
}

export function infoButton(title, build) {
  const button = el("button", { type: "button", className: "info-btn", "aria-label": `About ${title}`, "aria-expanded": "false" }, [icon("info")]);
  return wirePopover(button, title, build);
}

/** Close or move the popover and the tooltip on any click, Escape or scroll. onClose runs after the popover closes. */
export function initOverlays(onClose) {
  onPopoverClosed = onClose;
  document.addEventListener("click", (event) => {
    if (popoverAnchor && !popover.contains(event.target)) closePopover();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && popoverAnchor) {
      event.preventDefault();
      closePopover();
    }
  });
  document.addEventListener(
    "scroll",
    () => {
      followScroll();
      placePopover();
    },
    { passive: true, capture: true }
  );
}

/** The tone and the icon of each kind of result in the windows. */
const CHECK_TONE = { ok: "good", warn: "serious", none: "neutral", fail: "critical" };
export const CHECK_MARK = { ok: "check", warn: "exclaim", none: "dash", fail: "cross" };

/** A result's round mark. */
export const statusBadge = (kind) => el("span", { className: `badge tone-${CHECK_TONE[kind]}`, "aria-hidden": "true" }, [icon(CHECK_MARK[kind])]);

/** A window's headline box. note: a node under the text. */
export function verdictCard(kind, title, text, { mark = CHECK_MARK[kind], note = null } = {}) {
  return el("section", { className: `health cd-verdict health-${CHECK_TONE[kind]}` }, [
    el("div", { className: "health-head" }, [
      el("span", { className: "health-icon" }, [icon(mark)]),
      el("div", {}, [el("p", { className: "health-title", text: title }), text ? el("p", { className: "cd-verdict-text", text }) : null, note]),
    ]),
  ]);
}

/** The line under a window's title. heard is only for screen readers, because the window shows the same below. */
export function setDialogStatus(id, heard, shown = "") {
  setChildren($(id), [shown ? el("span", { text: shown }) : null, el("span", { className: "sr-only", text: shown ? `: ${heard}` : heard })]);
}

/** What a window shows while it waits for its answer. */
export function loadingView(title, isSlow = true, note = "This can take up to a minute.") {
  return el("div", { className: "cd-loading" }, [
    el("span", { className: "spinner", "aria-hidden": "true" }),
    el("p", { className: "cd-loading-title", text: title }),
    isSlow ? el("p", { className: "cd-loading-note", text: note }) : null,
  ]);
}

/** What a window says about a request that failed. */
export const errorText = (error) =>
  error.status
    ? "The solar computer answered with an error. Try again; if it keeps happening, look at its log (logs/solar.log, or docker compose logs in Docker)."
    : "The solar computer did not answer. Check that it is on and connected to the Wi-Fi, then try again.";

/** The button that repeats what a window is for. */
export const againButton = (text, onclick) => el("button", { type: "button", className: "btn", onclick }, [icon("refresh"), el("span", { text })]);

const termList = (className, pairs) => el("dl", { className }, pairs.flatMap(([term, text]) => [el("dt", { text: term }), el("dd", { text })]));

/** [term, text] pairs as a window's list of readings. */
export const readings = (pairs) => termList("cd-readings", pairs);

/** The same for a popover. */
export const defList = (pairs) => termList("pop-dl", pairs);

/**
 * Close a dialog on a click beside it. Not on a press that started inside it, and not on the second click of a double-click:
 * that one often lands beside the dialog that the first one opened.
 */
export function closeOnOutsideClick(dialog) {
  let pressedOutside = false;
  dialog.addEventListener("pointerdown", (event) => {
    pressedOutside = event.target === dialog && event.detail <= 1;
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog && pressedOutside && event.detail <= 1) dialog.close();
    pressedOutside = false;
  });
}

/** A form control under its label, with a line of help. */
export const field = (label, control, help = null) =>
  el("label", { className: "re-field" }, [el("span", { className: "re-label", text: label }), control, help ? el("span", { className: "re-help", text: help }) : null]);

export function tile({ kind, iconNode, label, value, unit, extra }) {
  return el("div", { className: `tile tile-${kind}` }, [
    el("span", { className: "tile-icon", "aria-hidden": "true" }, [iconNode]),
    el("p", { className: "tile-label", text: label }),
    el("p", { className: "tile-value" }, [value, unit ? el("span", { className: "unit", text: unit }) : null]),
    extra ? el("div", { className: "tile-extra" }, [extra]) : null,
  ]);
}

/** The [label, amount] lines under a cost; null ones are left out. */
export function costLines(lines) {
  return el(
    "dl",
    { className: "cost-lines" },
    lines.map((line) => line && el("div", { className: "cost-line" }, [el("dt", { text: line[0] }), el("dd", { text: line[1] })]))
  );
}

/** A chart bucket's title in a table. */
export const rowTitle = (bucket) => `${bucket.tooltipTitle || bucket.label}${bucket.estimated || isFilled(bucket) ? " (estimated)" : ""}`;

/** head: the column titles; rows and foot: [row title, ...cells]. Null leaves a title or cell out. */
export function dataTable({ head, rows, foot = null }) {
  const row = ([title, ...cells]) =>
    el("tr", {}, [el("th", { scope: "row", text: title }), ...cells.map((text) => (text === null ? null : el("td", { text })))]);
  return el("table", {}, [
    el("thead", {}, el("tr", {}, head.map((text) => (text === null ? null : el("th", { scope: "col", text }))))),
    el("tbody", {}, rows.map(row)),
    foot ? el("tfoot", {}, row(foot)) : null,
  ]);
}

/** The server's title of a day ("Friday, November 20, 2026"), or a short one on a narrow screen. */
export const dayTitle = (title, iso) => (window.innerWidth < PHONE_PX ? fmtFullDay(parseLocalDate(iso)) : title);

export function setBanner(message) {
  const banner = $("banner");
  banner.replaceChildren();
  if (message) banner.append(icon("wifiOff"), el("span", { text: message }));
  banner.hidden = !message;
}

export function reportLoadError(error) {
  console.error(error);
  setBanner("Can't load new numbers. Is the solar computer on?");
}

export function setSiteName(now) {
  if (!now?.site_name) return;
  $("site-name").textContent = now.site_name;
  document.title = now.site_name;
}
