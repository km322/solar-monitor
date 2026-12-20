/** The History view: range, unit and paging controls, then the period's tiles, chart and table. */

import { chartLegend, columnChart, energySeries, legend, NARROW_CHART_PX, partialBuckets, SERIES, WEEKDAY_SHORT } from "./charts.js";
import { $, setPressed } from "./dom.js";
import { fmtKwh, fmtLongDay, fmtMoney, fmtWhen, isNum, isoDate, LOCALE, median, midDate, parseLocalDate, RANGE_WORDS } from "./format.js";
import { energyTooltipRows, renderEnergyTable, renderTotals, scaleInfo } from "./energy.js";
import { isFilled } from "./filled.js";
import { hasMoney, moneyInfo, moneyTooltipRows, renderMoneyTable, renderMoneyTotals } from "./money.js";
import { fetchWithNow, getJSON, loadHistMode, offlineCutoffTs, saveHistMode, serverNow, state } from "./state.js";
import { closePopover, infoButton, reportLoadError, scalePill, setBanner, setSiteName } from "./ui.js";

const capitalize = (word) => word[0].toUpperCase() + word.slice(1);
const chartTitle = (range, mode) => `${mode === "money" ? "Cost" : "Energy"} by ${RANGE_WORDS[range].piece}`;
const MONEY_KEYS = ["without_solar", "net_cost"];
/** A day whose solar is below this share of the period's normal is "low". */
const LOW_DAY_SHARE = 0.5;
/** Low days are only marked when at least this many complete days set the normal. */
const MIN_NORMAL_DAYS = 4;
/** Below this width the History title uses the short date. */
const PHONE_PX = 640;
let historyRequest = 0;
/** The range and anchor on screen, so the 60 s refresh does not dim the view. */
let shownPeriod = null;

/** Week and month buckets whose solar is far below the period's normal (partial and incomplete days are excluded). */
function lowBuckets(data, nowTs, cutoffTs) {
  const flags = new Set();
  if (!data || !["week", "month"].includes(data.range)) return flags;
  const partial = partialBuckets(data.buckets, nowTs, cutoffTs);
  const complete = data.buckets.filter((b) => b.has_data !== false && b.complete !== false && isNum(b.production) && !partial.has(b));
  if (complete.length < MIN_NORMAL_DAYS) return flags;
  const normal = median(complete.map((b) => b.production));
  for (const b of complete) if (normal > 1 && b.production < normal * LOW_DAY_SHARE) flags.add(b);
  return flags;
}

/** Go to History > Day (today), e.g. from the Home chart's "Same scale" note. */
export function showHistoryDay() {
  state.range = "day";
  state.anchor = null;
  setPressed("range-buttons", (b) => b.dataset.range === "day");
  closePopover();
}

const firstMonthWithData = (buckets) => buckets.find((b) => b.has_data !== false && isNum(b.production) && isNum(b.start) && isNum(b.end));

/** The first month with data ("Sep 2026"), so Lifetime can say when its count starts. Looked up once. */
async function findLifetimeSince(lifetime) {
  if (state.lifetimeSince !== undefined) return;
  const first = firstMonthWithData(lifetime.buckets);
  if (!first) return;
  try {
    const year = await getJSON(`/api/history?range=year&date=${isoDate(midDate(first))}`);
    const month = firstMonthWithData(year.buckets);
    state.lifetimeSince = month ? midDate(month).toLocaleDateString(LOCALE, { month: "short", year: "numeric" }) : null;
  } catch (error) {
    console.warn(error);
  }
}

export async function load() {
  const request = ++historyRequest;
  const params = new URLSearchParams({ range: state.range });
  if (state.anchor) params.set("date", state.anchor);
  const period = params.toString();
  const view = $("view-history");
  if (period !== shownPeriod) view.setAttribute("aria-busy", "true");
  try {
    const { data, now } = await fetchWithNow(`/api/history?${params}`);
    if (data.range === "lifetime") await findLifetimeSince(data);
    if (request !== historyRequest) return;
    if (now) state.now = now;
    setSiteName(state.now);
    state.history = data;
    shownPeriod = period;
    const stale = state.now && state.now.state === "offline" && state.now.last_update;
    setBanner(stale ? `No connection since ${fmtWhen(state.now.last_update, serverNow())}. Numbers are from then.` : "");
    render();
  } finally {
    if (request === historyRequest) view.removeAttribute("aria-busy");
  }
}

function bucketTitle(range, bucket) {
  if (!isNum(bucket.start)) return bucket.label;
  const d = new Date(bucket.start * 1000);
  if (range === "week" || range === "month") return fmtLongDay(d);
  if (range === "year") return d.toLocaleDateString(LOCALE, { month: "long", year: "numeric" });
  return bucket.label;
}

/**
 * The history data with a full tooltip title on every bucket ("Friday, Nov 20"). Money spreads a
 * logger outage over the hours it covers, so in money mode a bucket with dollars has data, and it
 * is estimated when those dollars include outage energy (money_estimated). Its filled part is then
 * the dollars of the hours estimated from PG&E's hourly data (money_filled), in place of the kWh.
 */
function labeledHistory(raw, mode) {
  const money = (b) =>
    mode === "money" ? { estimated: Boolean(b.money_estimated), has_data: b.has_data !== false || isNum(b.net_cost), filled: b.money_filled || null } : {};
  return { ...raw, buckets: raw.buckets.map((b) => ({ ...b, tooltipTitle: bucketTitle(raw.range, b), ...money(b) })) };
}

function historyTitle(raw) {
  if (raw.range === "lifetime") return state.lifetimeSince ? `Since ${state.lifetimeSince}` : "All years";
  if (raw.range === "day" && window.innerWidth < PHONE_PX) {
    return parseLocalDate(raw.anchor).toLocaleDateString(LOCALE, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
  }
  return raw.title;
}

/** Render the loaded period: pager, unit toggle (only with money), tiles, chart and table. */
function render() {
  const raw = state.history;
  if (!raw) return;
  $("hist-title").textContent = historyTitle(raw);
  $("hist-prev").disabled = !raw.prev;
  $("hist-next").disabled = !raw.next;
  for (const id of ["hist-prev", "hist-next"]) $(id).style.visibility = raw.range === "lifetime" ? "hidden" : "";
  const money = hasMoney(raw);
  $("mode-buttons").hidden = !money;
  const mode = money ? state.histMode : "energy";
  setPressed("mode-buttons", (b) => b.dataset.mode === mode);
  if (mode === "money") renderMoneyTotals($("hist-tiles"), raw.totals);
  else renderTotals($("hist-tiles"), raw.totals, raw.has_consumption);
  const title = chartTitle(raw.range, mode);
  $("hist-chart-title").textContent = title;
  const data = labeledHistory(raw, mode);
  const filled = data.buckets.some(isFilled);
  $("hist-scale").replaceChildren(
    mode === "money" ? infoButton(title, moneyInfo(raw.range, { filled })) : scalePill(title, scaleInfo(raw.range, { hasConsumption: raw.has_consumption, filled }))
  );
  $("hist-card").hidden = !raw.buckets.length;
  if (state.view === "history" && raw.buckets.length) {
    if (mode === "money") drawMoneyHistory(data);
    else drawEnergyHistory(data);
  }
  const firstHeader = capitalize(RANGE_WORDS[raw.range].piece);
  if (mode === "money") renderMoneyTable($("hist-table"), data, firstHeader);
  else renderEnergyTable($("hist-table"), data, firstHeader);
}

/** Options every History chart shares: "now" and the offline cutoff, tick labels, estimated caps. */
function historyChartOptions(data) {
  const range = data.range;
  return {
    nowTs: serverNow(),
    cutoffTs: offlineCutoffTs(),
    nowLabel: range === "week" || range === "month" ? "Today" : range === "year" || range === "lifetime" ? "" : undefined,
    shortLabels: range === "week" ? WEEKDAY_SHORT : null,
    estCap: range === "year" || range === "lifetime",
  };
}

/** Room the y-axis takes from a chart, and the narrowest bucket that still fits two readable bars. */
const Y_AXIS_PX = 56;
const MIN_PAIR_PX = 18;
const isTight = (chartW, count) => (chartW - Y_AXIS_PX) / count < MIN_PAIR_PX;

function drawMoneyHistory(data) {
  const opts = historyChartOptions(data);
  const chartW = $("hist-chart").clientWidth;
  const filled = columnChart($("hist-chart"), data.buckets, MONEY_KEYS, {
    ...opts,
    overlap: isTight(chartW, data.buckets.length),
    fixedMax: data.scale && data.scale.max_usd,
    fixedMin: data.scale && data.scale.min_usd,
    unit: "$",
    format: (v) => fmtMoney(v),
    tooltipExtra: moneyTooltipRows,
    emptyIcon: "coins",
    emptyText: "No cost data for this period yet.",
    label: `${chartTitle(data.range, "money")}, ${historyTitle(data)}`,
  });
  legend($("hist-legend"), chartLegend(data, MONEY_KEYS, { nowTs: opts.nowTs, cutoffTs: opts.cutoffTs, narrow: chartW < NARROW_CHART_PX, filled }));
}

/**
 * The energy chart. On a phone a month of paired bars gets too thin to read, so only solar is drawn
 * and home use moves into the tooltip.
 */
function drawEnergyHistory(data) {
  const all = energySeries(data);
  const opts = historyChartOptions(data);
  const chartW = $("hist-chart").clientWidth;
  const tight = data.range === "month" && all.length > 1 && isTight(chartW, data.buckets.length);
  const keys = tight ? ["production"] : all;
  const homeRow = (b) => ({ label: SERIES.consumption.label, value: isNum(b.consumption) ? `${fmtKwh(b.consumption)} kWh` : "--", color: SERIES.consumption.color });
  const low = lowBuckets(data, opts.nowTs, opts.cutoffTs);
  const filled = columnChart($("hist-chart"), data.buckets, keys, {
    ...opts,
    fixedMax: data.scale && data.scale.max_kwh,
    low,
    tooltipExtra: tight ? (b) => [homeRow(b), ...energyTooltipRows(b)] : energyTooltipRows,
    label: `${chartTitle(data.range, "energy")}, ${historyTitle(data)}`,
  });
  legend($("hist-legend"), chartLegend(data, keys, { low, nowTs: opts.nowTs, cutoffTs: opts.cutoffTs, narrow: chartW < NARROW_CHART_PX, showSeries: tight, filled }));
}

export const redraw = render;

function stepHistory(direction) {
  const target = state.history && state.history[direction];
  if (!target) return;
  state.anchor = target;
  load().catch(reportLoadError);
}

/** Restore the saved unit and wire the range, unit and paging controls. */
export function init() {
  state.histMode = loadHistMode();
  for (const button of document.querySelectorAll("#range-buttons button")) {
    button.addEventListener("click", () => {
      state.range = button.dataset.range;
      state.anchor = null;
      setPressed("range-buttons", (b) => b === button);
      load().catch(reportLoadError);
    });
  }
  for (const button of document.querySelectorAll("#mode-buttons button")) {
    button.addEventListener("click", () => {
      state.histMode = button.dataset.mode;
      saveHistMode(state.histMode);
      render();
    });
  }
  $("hist-prev").addEventListener("click", () => stepHistory("prev"));
  $("hist-next").addEventListener("click", () => stepHistory("next"));
}
