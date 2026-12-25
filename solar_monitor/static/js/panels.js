/** The Panels view: summary tiles, the color ramp legend, and the panels on the roof. */

import { lowGlyph } from "./charts.js";
import { $, el, icon, setChildren, setPressed } from "./dom.js";
import { fmtKwh, fmtWatts, fmtWhen, isNum } from "./format.js";
import { openPanel } from "./panel-dialog.js";
import { badge, inkOn, panelFullScale, panelIcon, panelLook, panelMetricText, panelsAsOf, RAMP, renderHealth, STATUS, STATUS_ORDER } from "./panel-status.js";
import * as roofEditor from "./roof-editor.js";
import { directionName, serialsOf } from "./roof-layout.js";
import { compass, drawRoof, isTight } from "./roof-map.js";
import { fetchWithNow, getJSON, serverNow, state } from "./state.js";
import { infoButton, setBanner, setSiteName, tile } from "./ui.js";

/** A panel tile's width and gap on the roof, and the width assumed before layout. */
const TILE_PX = 100;
const TILE_GAP_PX = 6;
const FALLBACK_ROOF_PX = 340;
/** The smallest text on the drawn roof, and the smallest in a closer look, which may be wider than the screen. */
const TEXT_PX = 7.5;
const CLOSE_TEXT_PX = 16;
let isClose = false;

export async function load() {
  const before = state.roof;
  const [{ data, now }, roof] = await Promise.all([fetchWithNow("/api/panels"), getJSON("/api/roof").catch(() => null)]);
  if (roof && state.roof === before) state.roof = roof.layout;
  if (now) state.now = now;
  setSiteName(state.now);
  state.panels = data;
  setBanner(data.state === "offline" && data.last_site_update ? `No connection since ${fmtWhen(data.last_site_update, serverNow())}. Panel numbers are from then.` : "");
  render();
}

/**
 * The Power now and Energy today tiles. The panel total adds up only panels that reported, so the
 * Energy today tile says so when some are missing.
 */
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

/** "0 [ramp] 3.2 kWh best day" plus the info button that explains every panel look. */
function rampLegend(metric, fullScale) {
  const { num, unit } = panelMetricText(fullScale, metric);
  const refText = `${num} ${unit}`;
  const bar = el("span", { className: "ramp-bar", "aria-hidden": "true" });
  bar.style.background = `linear-gradient(90deg, ${RAMP.join(", ")})`;
  return [
    el("span", { className: "ramp-zero", "aria-hidden": "true" }),
    el("span", { className: "ramp-end", text: "0" }),
    bar,
    el("span", { className: "ramp-end" }, [el("strong", { text: refText }), ` ${metric === "today" ? "best day" : "best seen"}`]),
    infoButton("Panel colors", () => [
      el("p", {
        text: metric === "today"
          ? `Brighter means more energy today. Full brightness is ${refText}, the best day one panel has made recently.`
          : `Brighter means more power right now. Full brightness is ${refText}, the most one panel has made recently.`,
      }),
      el("p", { text: "Panels are compared with that fixed amount, not with each other, so a cloudy day looks dim and a weak panel stands out." }),
      el("ul", { className: "badge-list" }, [
        el("li", {}, [el("span", { className: "ramp-zero", "aria-hidden": "true" }), el("span", {}, [el("strong", { text: "Dark panel, 0" }), " Made nothing."])]),
        el("li", {}, [el("span", { className: "ramp-hatch", "aria-hidden": "true" }), el("span", {}, [el("strong", { text: "Striped panel, --" }), " No data. We don't know."])]),
        el("li", {}, [el("span", { className: "ramp-ring", "aria-hidden": "true" }), el("span", {}, [el("strong", { text: "Orange ring" }), " Needs a look."])]),
        el("li", {}, [badge("low"), el("span", {}, [el("strong", { text: "Low or nothing" }), " Far below the other panels today."])]),
        el("li", {}, [badge("nodata"), el("span", {}, [el("strong", { text: "No data today" }), " The others made power; this one sent nothing."])]),
        ...STATUS_ORDER.map((s) => el("li", {}, [badge(s), el("span", {}, [el("strong", { text: STATUS[s].label }), ` ${STATUS[s].long}`])])),
      ]),
      el("p", { className: "muted", text: "Tap a panel to see its last 7 days." }),
    ]),
  ];
}

/** One panel as a tile, in the order of their numbers. The note sits on the icon like a tag, so every tile keeps the same height. */
function panelTile(panel, look) {
  return el(
    "button",
    { type: "button", className: `ptile${look.ring}`, "data-sn": panel.sn, "aria-label": `Panel ${panel.number}. ${look.label}`, onclick: () => openPanel(panel) },
    [
      el("span", { className: "pt-icon" }, [
        panelIcon(look.kind, look.fill),
        look.badge,
        look.note ? el("span", { className: `pt-status edge-${look.noteTone}`, text: look.note }) : null,
      ]),
      el("span", { className: "pt-name", text: `Panel ${panel.number}` }),
      el("span", { className: "pt-value" }, [
        look.isLow ? lowGlyph() : null,
        ...(look.text ? [look.text.num, el("span", { className: "pt-unit", text: look.text.unit })] : ["--"]),
      ]),
    ]
  );
}

/** Show the sections that have panels, from above. Returns the serials that are on the roof. */
function renderRoof(sections, lookOf) {
  $("roof-card").hidden = !sections.length;
  if (!sections.length) return new Set();
  const panels = new Map(state.panels.panels.map((panel) => [panel.sn, panel]));
  drawRoof($("roof-map"), sections, {
    width: $("roof-scroll").clientWidth,
    textPx: roofTextPx(sections),
    cell: ({ sn }, section, isTall) => (panels.has(sn) ? roofPanel(panels.get(sn), section, lookOf(panels.get(sn)), isTall) : missingPanel(sn)),
    name: sectionName,
  });
  return new Set(serialsOf(sections));
}

/** The text size to draw the roof with; the button for a closer look shows only where it changes something. */
function roofTextPx(sections) {
  const canZoom = isTight(sections, $("roof-scroll").clientWidth, CLOSE_TEXT_PX);
  $("roof-zoom").hidden = !canZoom;
  $("roof-zoom").setAttribute("aria-pressed", String(isClose));
  return canZoom && isClose ? CLOSE_TEXT_PX : TEXT_PX;
}

/** A panel at its place on the roof, with upright text. Small ones leave out the unit and have the badge beside the number. */
function roofPanel(panel, section, look, isTall) {
  const ink = look.kind === "lit" ? inkOn(look.fill) : "light";
  const note = look.note ? el("span", { className: `rp-note edge-${look.noteTone}`, text: look.note }) : null;
  return el(
    "button",
    {
      type: "button",
      className: `rp ink-${ink}${look.ring}`,
      "data-sn": panel.sn,
      "aria-label": `Panel ${panel.number}, ${section.name}. ${look.label}`,
      onclick: () => openPanel(panel),
    },
    [
      panelIcon(look.kind, look.fill),
      el("span", { className: "rp-text" }, [
        el("span", { className: "rp-number" }, [String(panel.number), isTall ? null : look.badge]),
        el("span", { className: "rp-value", text: look.text ? look.text.num : "--" }),
        isTall ? note || el("span", { className: "rp-unit", text: look.text ? look.text.unit : "" }) : null,
      ]),
      isTall ? look.badge : null,
    ]
  );
}

const missingPanel = (sn) => el("span", { className: "rp-missing", role: "img", "aria-label": `Place of a panel that no longer reports, serial number ${sn}`, title: sn });

const sectionName = (section) => el("span", {}, [el("strong", { text: section.name }), ` ${directionName(section.faces).toLowerCase()}`]);

/** Panels as tiles in the order of their numbers; isRest: only those without a place on the roof. A short last row is centered (the grid has two tracks per tile). */
function renderTiles(panels, isRest, lookOf) {
  const order = [...panels].sort((a, b) => a.number - b.number);
  const cols = panelColumns(order.length, isRest ? 1 : 2);
  const lastRow = order.length % cols;
  const grid = $("panel-grid");
  grid.style.setProperty("--cols", cols);
  grid.replaceChildren(
    ...order.map((panel, index) => {
      const node = panelTile(panel, lookOf(panel));
      if (lastRow && index === order.length - lastRow) node.style.gridColumnStart = String(cols - lastRow + 1);
      return node;
    })
  );
}

/**
 * Render the Panels view: health card, summary tiles, color legend, and the panels: at their places on the roof when a
 * layout is saved, the others as tiles. While the roof is being edited only the editor shows.
 */
function render() {
  const data = state.panels;
  if (!data) return;
  if (roofEditor.isOpen()) {
    roofEditor.redraw();
    return;
  }
  const sections = state.roof ? state.roof.sections.filter((section) => section.cells.length) : [];
  renderHealth($("panels-health"), data, { linkToPanels: false, onOpenPanel: openPanel, nowTs: serverNow() });
  $("panel-controls").hidden = !data.panels.length;
  $("roof-setup").hidden = !data.panels.length || state.roof === undefined || sections.length > 0;
  $("panel-tiles").hidden = false;
  $("loose-title").hidden = true;
  if (!data.panels.length) {
    $("roof-card").hidden = true;
    $("panel-summary").replaceChildren();
    $("ramp-legend").replaceChildren();
    $("panel-grid").style.setProperty("--cols", 1);
    $("panel-grid").replaceChildren(el("div", { className: "chart-empty roof-empty" }, [icon("hourglass", "icon icon-lg"), el("p", { text: "No panel readings yet. Panels report while the sun is up." })]));
    return;
  }
  $("panel-summary").replaceChildren(...summaryTiles(data));
  const metric = state.metric;
  const fullScale = panelFullScale(data, metric);
  setChildren($("ramp-legend"), rampLegend(metric, fullScale));

  const asOf = panelsAsOf(data, serverNow());
  const lookOf = (panel) => panelLook(data, panel, metric, fullScale, asOf);
  const focused = $("view-panels").contains(document.activeElement) ? document.activeElement.dataset.sn : null;
  const placed = renderRoof(sections, lookOf);
  const loose = data.panels.filter((panel) => !placed.has(panel.sn));
  $("panel-tiles").hidden = !loose.length;
  $("panel-tiles").classList.toggle("is-loose", sections.length > 0);
  $("loose-title").hidden = !loose.length || !sections.length;
  renderTiles(loose, sections.length > 0, lookOf);
  if (focused) $("view-panels").querySelector(`[data-sn="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

/** Columns for the roof: as many as fit (at least 3), rows balanced so the last row is not a lone panel when avoidable. */
function panelColumns(n, minRows) {
  const width = $("panel-grid").clientWidth || FALLBACK_ROOF_PX;
  const fit = Math.max(3, Math.floor((width + TILE_GAP_PX) / TILE_PX));
  const rows = Math.max(minRows, Math.ceil(n / fit));
  return Math.max(1, Math.min(fit, Math.ceil(n / rows)));
}

export const redraw = render;

export function init() {
  $("roof-bar").prepend(compass());
  $("roof-zoom").addEventListener("click", () => {
    isClose = !isClose;
    render();
  });
  for (const id of ["roof-edit", "roof-start"]) $(id).addEventListener("click", roofEditor.open);
  roofEditor.init(render);
  for (const button of document.querySelectorAll("#metric-buttons button")) {
    button.addEventListener("click", () => {
      state.metric = button.dataset.metric;
      setPressed("metric-buttons", (b) => b === button);
      render();
    });
  }
}
