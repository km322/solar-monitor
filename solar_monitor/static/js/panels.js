/** The Panels view: the summary, the colors' legend and the panels on the roof. */

import { lowGlyph } from "./charts.js";
import { $, el, icon, setChildren, setPressed } from "./dom.js";
import { fmtKwh, fmtWatts, fmtWhen, isNum } from "./format.js";
import { openPanel } from "./panel-dialog.js";
import { panelFullScale, panelIcon, panelLook, panelMetricText, panelsAsOf, RAMP, renderHealth } from "./panel-status.js";
import * as replay from "./replay.js";
import * as roofEditor from "./roof-editor.js";
import { directionName, serialsOf, startingRoof } from "./roof-layout.js";
import { compass, drawRoof, isTight } from "./roof-map.js";
import { fetchWithNow, getJSON, loadLatest, serverNow, state } from "./state.js";
import { infoButton, reportLoadError, setBanner, setSiteName, tile } from "./ui.js";

/** The smallest text on the drawn roof, and the smallest in a closer look, which may be wider than the screen. */
const TEXT_PX = 7.5;
const CLOSE_TEXT_PX = 16;
let isClose = false;
const northUp = compass();

export function load() {
  if (replay.isOpen()) return replay.load();
  const before = state.roof;
  return loadLatest(
    () => Promise.all([fetchWithNow("/api/panels"), getJSON("/api/roof").catch(() => null)]),
    ([{ data, now }, roof]) => {
      if (roof && state.roof === before) state.roof = roof.layout;
      if (now) state.now = now;
      setSiteName(state.now);
      state.panels = data;
      const stale = data.state === "offline" && data.last_site_update && !replay.isOpen();
      setBanner(stale ? `No connection since ${fmtWhen(data.last_site_update, serverNow())}. Panel numbers are from then.` : "");
      render();
    }
  );
}

/** The total of today adds up only the panels that reported, so its tile says when some are missing. */
function summaryTiles(data) {
  const power = fmtWatts(data.total_power_w);
  const n = data.panels.length;
  const known = data.panels.filter((p) => isNum(p.today_kwh)).length;
  return [
    data.state === "resting"
      ? tile({ kind: "night", iconNode: icon("moon"), label: "Power now", value: "Resting" })
      : tile({ kind: "solar", iconNode: icon("bolt"), label: "Power now", value: power.value, unit: power.unit }),
    tile({
      kind: "solar",
      iconNode: icon("sun"),
      label: "Energy today",
      value: fmtKwh(data.today_kwh),
      unit: "kWh",
      extra: known < n ? el("p", { className: "tile-sub", text: `From ${known} of ${n} panels` }) : null,
    }),
  ];
}

/** The colors from 0 to full brightness, and the button that explains them. */
function rampLegend(metric, fullScale) {
  const isNow = !replay.isOpen();
  const { num, unit } = panelMetricText(fullScale, metric);
  const refText = `${num} ${unit}`;
  const bar = el("span", { className: "ramp-bar", "aria-hidden": "true" });
  bar.style.background = `linear-gradient(90deg, ${RAMP.join(", ")})`;
  return [
    el("span", { className: "ramp-zero", "aria-hidden": "true" }),
    el("span", { className: "ramp-end", text: "0" }),
    bar,
    el("span", { className: "ramp-end" }, [el("strong", { text: refText })]),
    infoButton("Panel colors", () => [
      el("p", {
        text: metric === "today"
          ? `Brighter means more energy ${isNow ? "today" : "so far that day"}. The brightest is ${refText}, the best day of any panel recently.`
          : `Brighter means more power ${isNow ? "right now" : "at that moment"}. The brightest is ${refText}, the most any panel made recently.`,
      }),
      el("ul", { className: "badge-list" }, [
        el("li", {}, [el("span", { className: "ramp-zero", "aria-hidden": "true" }), el("span", {}, [el("strong", { text: "Dark, 0:" }), " Made nothing."])]),
        el("li", {}, [el("span", { className: "ramp-hatch", "aria-hidden": "true" }), el("span", {}, [el("strong", { text: "Striped, --:" }), " No data."])]),
      ]),
      isNow ? el("p", { className: "muted", text: "Tap a panel for its last 7 days." }) : null,
    ]),
  ];
}

/** A button that opens the panel's window, or during a replay just a picture. */
function panelNode(panel, name, className, look, children) {
  const attrs = { className: `${className}${look.ring}`, "data-sn": panel.sn, "data-name": name };
  const node = replay.isOpen() ? el("span", { role: "img", ...attrs }, children) : el("button", { type: "button", onclick: () => openPanel(panel), ...attrs }, children);
  showValue(node, look);
  return node;
}

/** Show a look on a panel's node. It changes only what differs, because a replay does this for every step. */
function showValue(node, look) {
  const panel = node.querySelector(".panel-icon");
  if (panel.dataset.kind !== look.kind) panel.replaceWith(panelIcon(look.kind, look.fill));
  else if (look.kind === "lit") panel.querySelector(".pi-lit").style.fill = look.fill;
  node.setAttribute("aria-label", `${node.dataset.name}. ${look.label}`);
  const { num, unit } = look.text || { num: "--", unit: "" };
  for (const [selector, text] of [[".panel-num", num], [".panel-unit", unit]]) {
    const part = node.querySelector(selector);
    if (part && part.textContent !== text) part.textContent = text;
  }
}

/** A panel without a place on the roof. The note is on the icon, so that every tile has the same height. */
function panelTile(panel, look) {
  const name = `Panel ${panel.number}`;
  return panelNode(panel, name, "ptile", look, [
    el("span", { className: "pt-icon" }, [
      panelIcon(look.kind, look.fill),
      look.badge,
      look.note ? el("span", { className: `pt-status edge-${look.noteTone}`, text: look.note }) : null,
    ]),
    el("span", { className: "pt-name", text: name }),
    el("span", { className: "pt-value" }, [look.isLow ? lowGlyph() : null, el("span", { className: "panel-num" }), el("span", { className: "pt-unit panel-unit" })]),
  ]);
}

/** Draw the panels at their saved places, or by number until there are any. Returns the serial numbers on the roof. */
function renderRoof(order, lookOf) {
  const saved = state.roof ? state.roof.sections.filter((section) => section.cells.length) : [];
  const sections = saved.length ? saved : startingRoof(order.map((panel) => panel.sn));
  const panels = new Map(order.map((panel) => [panel.sn, panel]));
  northUp.toggleAttribute("hidden", !saved.length);
  $("roof-hint").hidden = saved.length > 0;
  $("roof-edit").hidden = state.roof === undefined;
  drawRoof($("roof-map"), sections, {
    width: $("roof-scroll").clientWidth,
    textPx: roofTextPx(sections),
    cell: ({ sn }, section, isTall) => (panels.has(sn) ? roofPanel(panels.get(sn), section, lookOf(panels.get(sn)), isTall) : missingPanel(sn)),
    name: saved.length ? sectionName : () => el("span"),
  });
  return new Set(serialsOf(sections));
}

/** The roof's text size. The button for a closer look shows only where that changes something. */
function roofTextPx(sections) {
  const canZoom = isTight(sections, $("roof-scroll").clientWidth, CLOSE_TEXT_PX);
  $("roof-zoom").hidden = !canZoom;
  $("roof-zoom").setAttribute("aria-pressed", String(isClose));
  return canZoom && isClose ? CLOSE_TEXT_PX : TEXT_PX;
}

/** A panel on the roof. One that is not tall has no room for the unit, and has its badge beside the number. */
function roofPanel(panel, section, look, isTall) {
  const note = look.note ? el("span", { className: `rp-note edge-${look.noteTone}`, text: look.note }) : null;
  return panelNode(panel, `Panel ${panel.number}, ${section.name}`, "rp", look, [
    panelIcon(look.kind, look.fill),
    el("span", { className: "rp-text" }, [
      el("span", { className: "rp-number" }, [String(panel.number), isTall ? null : look.badge]),
      el("span", { className: "rp-value panel-num" }),
      isTall ? note || el("span", { className: "rp-unit panel-unit" }) : null,
    ]),
    isTall ? look.badge : null,
  ]);
}

const missingPanel = (sn) => el("span", { className: "rp-missing", role: "img", "aria-label": `Place of a panel that no longer reports, serial number ${sn}`, title: sn });

const sectionName = (section) => el("span", {}, [el("strong", { text: section.name }), ` ${directionName(section.faces).toLowerCase()}`]);

/**
 * Draw the legend, the roof, and tiles for the panels without a place on it. lookOf(panel) says what a panel shows. Returns
 * a function that shows other values of the same panels in this drawing.
 */
function drawPanels(panels, fullScale, lookOf) {
  setChildren($("ramp-legend"), rampLegend(state.metric, fullScale));
  const order = [...panels].sort((a, b) => a.number - b.number);
  const placed = renderRoof(order, lookOf);
  const loose = order.filter((panel) => !placed.has(panel.sn));
  $("panel-tiles").hidden = $("loose-title").hidden = !loose.length;
  $("panel-tiles").replaceChildren(...loose.map((panel) => panelTile(panel, lookOf(panel))));
  const nodes = new Map([...$("panels-shown").querySelectorAll("[data-sn]")].map((node) => [node.dataset.sn, node]));
  return (values) => values.forEach((panel) => showValue(nodes.get(panel.sn), lookOf(panel)));
}

function render() {
  const data = state.panels;
  if (roofEditor.isOpen()) roofEditor.redraw();
  else if (replay.isOpen()) replay.redraw();
  else if (data) renderNow(data);
}

/** What shows after the editor or the replay closes: the panels as they were, then as the server has them now. */
function showAgain() {
  render();
  load().catch(reportLoadError);
}

function renderNow(data) {
  renderHealth($("panels-health"), data, { linkToPanels: false, onOpenPanel: openPanel, nowTs: serverNow() });
  $("panel-controls").hidden = !data.panels.length;
  $("roof-card").hidden = !data.panels.length;
  if (!data.panels.length) {
    $("loose-title").hidden = true;
    $("panel-tiles").hidden = false;
    $("panel-summary").replaceChildren();
    $("ramp-legend").replaceChildren();
    $("panel-tiles").replaceChildren(el("div", { className: "chart-empty roof-empty" }, [icon("hourglass", "icon icon-lg"), el("p", { text: "No panel readings yet. Panels report while the sun is up." })]));
    return;
  }
  $("panel-summary").replaceChildren(...summaryTiles(data));
  const metric = state.metric;
  const fullScale = panelFullScale(data, metric);
  const asOf = panelsAsOf(data, serverNow());
  const focused = $("view-panels").contains(document.activeElement) ? document.activeElement.dataset.sn : null;
  drawPanels(data.panels, fullScale, (panel) => panelLook(data, panel, metric, fullScale, asOf));
  if (focused) $("view-panels").querySelector(`[data-sn="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

export const redraw = render;

export function init() {
  $("roof-bar").prepend(northUp);
  $("roof-zoom").addEventListener("click", () => {
    isClose = !isClose;
    render();
  });
  $("roof-edit").addEventListener("click", roofEditor.open);
  roofEditor.init(showAgain);
  replay.init(drawPanels, showAgain);
  for (const button of document.querySelectorAll("#metric-buttons button")) {
    button.addEventListener("click", () => {
      state.metric = button.dataset.metric;
      setPressed("metric-buttons", (b) => b === button);
      render();
    });
  }
}
