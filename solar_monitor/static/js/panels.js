/** The Panels view: summary tiles, the color ramp legend, and the roof of panel tiles. */

import { lowGlyph } from "./charts.js";
import { $, el, icon, setChildren, setPressed } from "./dom.js";
import { fmtKwh, fmtWatts, fmtWhen, isNum } from "./format.js";
import { openPanel } from "./panel-dialog.js";
import {
  badge,
  FLAGS,
  PROBLEM_STATUSES,
  panelFace,
  panelFullScale,
  panelIcon,
  panelMetricText,
  panelsAsOf,
  panelValue,
  RAMP,
  renderHealth,
  STATUS,
  STATUS_ORDER,
  tileFlag,
} from "./panel-status.js";
import { fetchWithNow, serverNow, state } from "./state.js";
import { infoButton, setBanner, setSiteName, tile } from "./ui.js";

/** A panel tile's width and gap on the roof, and the width assumed before layout. */
const TILE_PX = 100;
const TILE_GAP_PX = 6;
const FALLBACK_ROOF_PX = 340;

export async function load() {
  const { data, now } = await fetchWithNow("/api/panels");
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

/**
 * One roof tile: the panel icon with its badge and caption, name and value; it opens the dialog.
 * The badge agrees with the ring and the health card: a peer flag replaces a calm status icon.
 * The caption sits on the panel icon like a tag, so every tile keeps the same height.
 */
function panelTile(data, panel, metric, fullScale, asOf) {
  const info = STATUS[panel.status] || STATUS.unknown;
  const value = panelValue(panel, metric);
  const flag = tileFlag(data, panel, metric);
  const [kind, fill] = panelFace(panel, metric, fullScale);
  const problem = PROBLEM_STATUSES.has(panel.status);
  const statusText = problem ? info.label : flag ? FLAGS[flag].short : null;
  const alert = info.tone === "critical" || info.tone === "serious" ? ` alert-${info.tone}` : flag ? " alert-serious" : "";
  const badgeKey = problem || !flag ? panel.status : flag;
  const text = value === null ? null : panelMetricText(value, metric);
  const valueText = text === null ? "no reading" : metric === "today" ? `${text.num} kilowatt hours today` : `${text.num} ${text.unit === "kW" ? "kilowatts" : "watts"} now`;
  return el(
    "button",
    {
      type: "button",
      className: `ptile${alert}`,
      "aria-label": `Panel ${panel.number}. ${info.label}${flag ? `, ${FLAGS[flag].label.toLowerCase()}` : ""}. ${valueText}${asOf ? `, as of ${asOf}` : ""}.`,
      onclick: () => openPanel(panel),
    },
    [
      el("span", { className: "pt-icon" }, [
        panelIcon(kind, fill),
        badge(badgeKey, badgeKey === "green" || badgeKey === "resting" ? "badge-sm" : ""),
        statusText ? el("span", { className: `pt-status edge-${problem ? info.tone : FLAGS[flag].tone}`, text: statusText }) : null,
      ]),
      el("span", { className: "pt-name", text: `Panel ${panel.number}` }),
      el("span", { className: "pt-value" }, [
        value !== null && (flag === "low" || flag === "zero") ? lowGlyph() : null,
        ...(text === null ? ["--"] : [text.num, el("span", { className: "pt-unit", text: text.unit })]),
      ]),
    ]
  );
}

/**
 * Render the Panels view: health card, summary tiles, color legend and the roof. A short last row
 * on the roof is centered (the grid has two tracks per tile).
 */
function render() {
  const data = state.panels;
  if (!data) return;
  const grid = $("panel-grid");
  renderHealth($("panels-health"), data, { linkToPanels: false, onOpenPanel: openPanel, nowTs: serverNow() });
  $("panel-controls").hidden = !data.panels.length;
  if (!data.panels.length) {
    $("panel-summary").replaceChildren();
    $("ramp-legend").replaceChildren();
    grid.style.setProperty("--cols", 1);
    grid.replaceChildren(el("div", { className: "chart-empty roof-empty" }, [icon("hourglass", "icon icon-lg"), el("p", { text: "No panel readings yet. Panels report while the sun is up." })]));
    return;
  }
  $("panel-summary").replaceChildren(...summaryTiles(data));
  const metric = state.metric;
  const fullScale = panelFullScale(data, metric);
  setChildren($("ramp-legend"), rampLegend(metric, fullScale));

  const asOf = panelsAsOf(data, serverNow());
  const order = [...data.panels].sort((a, b) => a.number - b.number);
  const cols = panelColumns(order.length);
  const lastRow = order.length % cols;
  grid.style.setProperty("--cols", cols);
  grid.replaceChildren(
    ...order.map((panel, index) => {
      const node = panelTile(data, panel, metric, fullScale, asOf);
      if (lastRow && index === order.length - lastRow) node.style.gridColumnStart = String(cols - lastRow + 1);
      return node;
    })
  );
}

/** Columns for the roof: as many as fit (at least 3), rows balanced so the last row is not a lone panel when avoidable. */
function panelColumns(n) {
  const width = $("panel-grid").clientWidth || FALLBACK_ROOF_PX;
  const fit = Math.max(3, Math.floor((width + TILE_GAP_PX) / TILE_PX));
  const rows = Math.max(2, Math.ceil(n / fit));
  return Math.max(1, Math.min(fit, Math.ceil(n / rows)));
}

export const redraw = render;

export function init() {
  for (const button of document.querySelectorAll("#metric-buttons button")) {
    button.addEventListener("click", () => {
      state.metric = button.dataset.metric;
      setPressed("metric-buttons", (b) => b === button);
      render();
    });
  }
}
