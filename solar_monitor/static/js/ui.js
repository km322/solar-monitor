/** Shared page widgets: chart tooltip, info popover, tiles, tables, the banner and the Troubleshoot and PG&E windows' parts. */

import { $, el, icon, setChildren } from "./dom.js";
import { isFilled } from "./filled.js";
import { fmtFullDay, parseLocalDate } from "./format.js";

/** Below this width a day's title is the short one. */
const PHONE_PX = 640;

const tooltip = $("tooltip");
const popover = $("popover");
let popoverAnchor = null;
/** The chart mark a focus or key event showed the tooltip for; null when the pointer placed it. */
let tooltipAnchor = null;
let onPopoverClosed = () => {};

/** Where floating layers must live to be visible: the open modal dialog (top layer), else the page. */
function topLayerHost(node) {
  return (node && node.closest && node.closest("dialog[open]")) || document.body;
}

/** Put the tooltip and popover back on the page (after the dialog that held them closes). */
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

/**
 * On scroll, a keyboard-focused mark still in view keeps its tooltip next to it.
 * Any other tooltip would float over unrelated content, so it hides.
 */
function followScroll() {
  if (tooltip.hidden) return;
  const keyboard = tooltipAnchor && tooltipAnchor.isConnected && tooltipAnchor.matches(":focus-visible");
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

/**
 * Keep the popover next to its anchor (below it, or above when there is no room).
 * It closes when the anchor scrolled out of view or a re-render replaced it.
 */
export function placePopover() {
  if (!popoverAnchor) return;
  if (!popoverAnchor.isConnected) {
    closePopover();
    return;
  }
  const a = popoverAnchor.getBoundingClientRect();
  if (a.bottom < 0 || a.top > window.innerHeight) {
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

/** Make any button open a popover titled `title` with build()'s content. */
export function wirePopover(button, title, build) {
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    if (popoverAnchor === button) closePopover();
    else openPopover(button, title, build());
  });
  return button;
}

/** Close the popover if it hangs off something inside `container` (about to be redrawn). */
export function closePopoverIn(container) {
  if (popoverAnchor && container.contains(popoverAnchor)) closePopover();
}

export function infoButton(title, build) {
  const button = el("button", { type: "button", className: "info-btn", "aria-label": `About ${title}`, "aria-expanded": "false" }, [icon("info")]);
  return wirePopover(button, title, build);
}

/** The "Same scale" cue on a fixed-axis chart; it doubles as the chart's info button. */
export function scalePill(title, build) {
  const button = el(
    "button",
    { type: "button", className: "scale-pill", "aria-label": `Same scale. About ${title}`, "aria-expanded": "false" },
    [icon("lock"), el("span", { text: "Same scale" })]
  );
  return wirePopover(button, title, build);
}

/**
 * Page-wide overlay behavior: a click outside or Escape closes the popover, and scrolling keeps
 * it and a keyboard-focused chart tooltip placed. onClose runs after the popover closes.
 */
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

/** The Troubleshoot and PG&E windows' tones and marks for a result: ok, warn, none or fail. */
export const CHECK_TONE = { ok: "good", warn: "serious", none: "neutral", fail: "critical" };
export const CHECK_MARK = { ok: "check", warn: "exclaim", none: "dash", fail: "cross" };

/** The Troubleshoot and PG&E windows' headline box. mark: its icon (the kind's by default); note: a node under the text. */
export function verdictCard(kind, title, text, { mark = CHECK_MARK[kind], note = null } = {}) {
  return el("section", { className: `health cd-verdict health-${CHECK_TONE[kind]}` }, [
    el("div", { className: "health-head" }, [
      el("span", { className: "health-icon" }, [icon(mark)]),
      el("div", {}, [el("p", { className: "health-title", text: title }), text ? el("p", { className: "cd-verdict-text", text }) : null, note]),
    ]),
  ]);
}

/** What a window shows while it waits: a spinner, a title and a note (left out when empty). */
export function loadingView(title, note) {
  return el("div", { className: "cd-loading" }, [
    el("span", { className: "spinner", "aria-hidden": "true" }),
    el("p", { className: "cd-loading-title", text: title }),
    note ? el("p", { className: "cd-loading-note", text: note }) : null,
  ]);
}

export function dialogSection(title, children) {
  return el("section", { className: "cd-section" }, [el("h3", { text: title }), ...children]);
}

/** [term, text] pairs as a window's list of readings. */
export function readings(facts) {
  return el("dl", { className: "cd-readings" }, facts.flatMap(([term, text]) => [el("dt", { text: term }), el("dd", { text })]));
}

/** Close a dialog on a single click pressed and released outside its box, never the second click of a double-click. */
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

export function defList(pairs) {
  return el("dl", { className: "pop-dl" }, pairs.flatMap(([term, text]) => [el("dt", { text: term }), el("dd", { text })]));
}

export function tile({ kind, iconNode, label, value, unit, extra }) {
  return el("div", { className: `tile tile-${kind}` }, [
    el("span", { className: "tile-icon", "aria-hidden": "true" }, [iconNode]),
    el("p", { className: "tile-label", text: label }),
    el("p", { className: "tile-value" }, [value, unit ? el("span", { className: "unit", text: unit }) : null]),
    extra ? el("div", { className: "tile-extra" }, [extra]) : null,
  ]);
}

/** The small "label  amount" lines under a cost figure; null entries are left out. */
export function costLines(lines) {
  return el(
    "dl",
    { className: "cost-lines" },
    lines.map((line) => line && el("div", { className: "cost-line" }, [el("dt", { text: line[0] }), el("dd", { text: line[1] })]))
  );
}

/** A table row's heading for a chart bucket, with "(estimated)" when it holds an estimate (from a logger gap or PG&E's hourly data). */
export const rowTitle = (bucket) => `${bucket.tooltipTitle || bucket.label}${bucket.estimated || isFilled(bucket) ? " (estimated)" : ""}`;

/**
 * A plain data table. head: column titles; rows and foot: [row title, ...cells].
 * Null titles and cells are left out (optional columns).
 */
export function dataTable({ head, rows, foot = null }) {
  const row = ([title, ...cells]) =>
    el("tr", {}, [el("th", { scope: "row", text: title }), ...cells.map((text) => (text === null ? null : el("td", { text })))]);
  return el("table", {}, [
    el("thead", {}, el("tr", {}, head.map((text) => (text === null ? null : el("th", { scope: "col", text }))))),
    el("tbody", {}, rows.map(row)),
    foot ? el("tfoot", {}, row(foot)) : null,
  ]);
}

/** The server's title of a day ("Friday, November 20, 2026"), or a short one on a phone. */
export const dayTitle = (title, iso) => (window.innerWidth < PHONE_PX ? fmtFullDay(parseLocalDate(iso)) : title);

export function setBanner(message) {
  const banner = $("banner");
  banner.replaceChildren();
  if (message) banner.append(icon("wifiOff"), el("span", { text: message }));
  banner.hidden = !message;
}

export function reportLoadError(error) {
  console.error(error);
  setBanner("Can't load the latest numbers. Is the solar computer on? Trying again every minute.");
}

export function setSiteName(now) {
  if (!now || !now.site_name) return;
  $("site-name").textContent = now.site_name;
  document.title = now.site_name;
}
