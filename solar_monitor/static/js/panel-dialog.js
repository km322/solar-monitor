/** The panel detail dialog: open it for a panel, load and render its last 7 days, clean up on close. */

import { columnChart, lineChart, WEEKDAY_SHORT } from "./charts.js";
import { $, el, icon, setChildren } from "./dom.js";
import { fmtKwh, fmtLongDay, fmtWatts, fmtWhen, isNum, median, parseLocalDate } from "./format.js";
import { badge, FLAGS, panelFace, panelFlag, panelFullScale, panelIcon, panelsAsOf, peerTypical, PROBLEM_STATUSES, STATUS } from "./panel-status.js";
import { getJSON, offlineCutoffTs, serverNow, state } from "./state.js";
import { closePopover, dataTable, defList, hideTooltip, returnOverlaysToPage, scalePill, tile } from "./ui.js";

const dialog = $("panel-dialog");
let panelRequest = 0;
/** Draws the open detail's two charts into their containers; null while nothing is rendered. */
let drawCharts = null;

export const isOpen = () => dialog.open;

/** Open the dialog for a panel right away, then fill it once its detail arrives (if still wanted). */
export async function openPanel(panel) {
  const request = ++panelRequest;
  const info = STATUS[panel.status] || STATUS.unknown;
  const fullScale = state.panels ? panelFullScale(state.panels, "today") : 1;
  const [kind, fill] = panelFace(panel, "today", fullScale);
  $("pd-title").textContent = `Panel ${panel.number}`;
  $("pd-icon").replaceChildren(panelIcon(kind, fill));
  $("pd-status").replaceChildren(badge(panel.status), el("strong", { className: "pd-status-text", text: info.label }));
  $("pd-status").title = info.long;
  const body = $("pd-body");
  drawCharts = null;
  body.replaceChildren(el("p", { className: "muted", text: "Loading..." }));
  closePopover();
  if (!dialog.open) dialog.showModal();
  let detail;
  try {
    detail = await getJSON(`/api/panels/${encodeURIComponent(panel.sn)}`);
  } catch (error) {
    console.warn(error);
    if (request === panelRequest && dialog.open) body.replaceChildren(el("p", { className: "muted", text: "Could not load this panel. Please try again." }));
    return;
  }
  if (request !== panelRequest || !dialog.open) return;
  renderPanelDetail(panel, detail);
}

/** The low/no-data line at the top, with what the other panels made. */
function flagLine(panel, others) {
  const flag = state.panels ? panelFlag(panel, "today", peerTypical(state.panels, "today")) : null;
  if (!flag) return null;
  const asOf = panelsAsOf(state.panels, serverNow());
  const note = el("span", {}, [
    others.length ? `Others made about ${fmtKwh(median(others))} kWh. ` : null,
    asOf ? el("span", { className: "nowrap", text: `As of ${asOf}.` }) : null,
  ]);
  return el("p", { className: "pd-flag" }, [badge(flag), el("strong", { text: FLAGS[flag].label }), others.length || asOf ? note : null]);
}

function detailTiles(panel, detail, others) {
  const peak = fmtWatts(detail.peak_w_today);
  return el("div", { className: "tiles tiles-3 pd-tiles" }, [
    tile({
      kind: "solar",
      iconNode: icon("sun"),
      label: "Today",
      value: fmtKwh(panel.today_kwh),
      unit: isNum(panel.today_kwh) ? "kWh" : "",
      extra: others.length ? el("p", { className: "tile-sub", text: `Others ${fmtKwh(median(others))} kWh` }) : null,
    }),
    tile({ kind: "solar", iconNode: icon("calendar"), label: "7-day average", value: fmtKwh(detail.seven_day_average_kwh), unit: isNum(detail.seven_day_average_kwh) ? "kWh" : "" }),
    tile({ kind: "solar", iconNode: icon("bolt"), label: "Peak today", value: peak.value, unit: peak.unit }),
  ]);
}

/** "More details": last report, lifetime, temperature, voltage, serial and model. */
function detailFacts(detail) {
  const facts = detail.details || {};
  const fact = (iconName, label, value) => el("div", { className: "fact" }, [icon(iconName), el("dt", { text: label }), el("dd", { text: value })]);
  return el("details", { className: "table-view pd-more" }, [
    el("summary", { text: "More details" }),
    el("dl", { className: "facts" }, [
      fact("clock", "Last report", detail.last_report ? fmtWhen(detail.last_report, serverNow()) : "--"),
      fact("sun", "Lifetime", isNum(facts.lifetime_kwh) ? `${fmtKwh(facts.lifetime_kwh)} kWh` : "--"),
      fact("thermo", "Temperature", isNum(facts.temp_c) ? `${Math.round(facts.temp_c)} °C` : "--"),
      fact("bolt", "Panel voltage", isNum(facts.dc_volts) ? `${facts.dc_volts} V` : "--"),
      fact("panel", "Serial number", detail.sn || "--"),
      fact("info", "Model", detail.model || "--"),
    ]),
  ]);
}

/** One chart bucket per local day of detail.daily; the last one is today. */
function dailyBuckets(days) {
  const starts = days.map((d) => new Date(`${d.date}T00:00:00`).getTime() / 1000);
  return days.map((d, i) => ({
    label: d.label,
    tooltipTitle: fmtLongDay(parseLocalDate(d.date)),
    start: starts[i],
    end: i < days.length - 1 ? starts[i + 1] : starts[i] + 86400,
    energy: d.kwh,
    has_data: isNum(d.kwh),
    estimated: Boolean(d.estimated),
  }));
}

function dailyTable(days) {
  if (!days.length) return null;
  const table = dataTable({
    head: ["Day", "Energy"],
    rows: days.map((d, i) => [
      `${i === days.length - 1 ? "Today" : fmtLongDay(parseLocalDate(d.date))}${d.estimated ? " (estimated)" : ""}`,
      isNum(d.kwh) ? `${fmtKwh(d.kwh)} kWh` : "No data",
    ]),
  });
  return el("details", { className: "table-view" }, [el("summary", { text: "Show as a table" }), el("div", {}, [table])]);
}

function sectionHead(title, info) {
  return el("div", { className: "pd-section" }, [el("h3", { text: title }), scalePill(title, info)]);
}

function renderPanelDetail(panel, detail) {
  const others = state.panels
    ? state.panels.panels.filter((p) => p.sn !== panel.sn && !PROBLEM_STATUSES.has(p.status) && isNum(p.today_kwh)).map((p) => p.today_kwh)
    : [];
  const days = Array.isArray(detail.daily) ? detail.daily : [];
  const daily = el("div", { className: "chart chart-sm" });
  const curve = el("div", { className: "chart chart-sm" });
  setChildren($("pd-body"), [
    flagLine(panel, others),
    detailTiles(panel, detail, others),
    sectionHead("Last 7 days", () => [
      el("p", { text: "Every panel uses the same scale here, so a weak panel looks small next to a healthy one." }),
      defList([
        ["0", "The panel made nothing that day."],
        ["--", "No data from the panel that day."],
        ["Outlined light bar", "Today, so far."],
        ["Striped bar", "Estimated. The logger lost contact that day."],
      ]),
    ]),
    daily,
    dailyTable(days),
    sectionHead("Power today", () => [el("p", { text: "Every panel uses the same scale, from 6 AM to 6 PM, so curves can be compared." })]),
    curve,
    detailFacts(detail),
  ]);
  const scale = detail.scale || {};
  const buckets = dailyBuckets(days);
  const lastStart = buckets.length ? buckets[buckets.length - 1].start : 0;
  drawCharts = () => {
    columnChart(daily, buckets, ["energy"], {
      fixedMax: scale.daily_kwh_max,
      nowTs: lastStart,
      cutoffTs: offlineCutoffTs(),
      nowLabel: "Today",
      shortLabels: WEEKDAY_SHORT,
      labelEmpty: true,
      label: "Energy per day, last 7 days",
      emptyText: "No readings in the last 7 days.",
    });
    const silent = panel.status === "orange" || panel.status === "unknown";
    lineChart(curve, Array.isArray(detail.today_curve) ? detail.today_curve : [], {
      fixedMax: scale.power_w_max,
      label: "Power today",
      emptyIcon: silent ? "wifiOff" : "moon",
      emptyText: silent ? "No readings today. This panel is not reporting." : "No readings today yet.",
    });
  };
  requestAnimationFrame(drawCharts);
}

/** Re-fit the open dialog's charts to a new window size, keeping its open sections, scroll and focus. */
export function redraw() {
  if (dialog.open && drawCharts) drawCharts();
}

/** Wire the dialog's close controls; onClose runs after it closes. */
export function init(onClose) {
  $("pd-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", () => {
    panelRequest++;
    drawCharts = null;
    hideTooltip();
    closePopover();
    returnOverlaysToPage();
    onClose();
  });
}
