/** The History view: a period's tiles, chart and table, in kWh or in dollars. */

import { chartLegend, columnChart, energySeries, legend, NARROW_CHART_PX, partialBuckets, SERIES, WEEKDAY_SHORT } from "./charts.js";
import { $, setPressed } from "./dom.js";
import { fmtKwh, fmtLongDay, fmtMoney, fmtWhen, isNum, isoDate, LOCALE, median, midDate, RANGE_WORDS } from "./format.js";
import { energyTooltipRows, olderNote, renderEnergyTable, renderTotals, scaleInfo, wholeNet } from "./energy.js";
import { isFilled } from "./filled.js";
import { hasMoney, moneyInfo, moneyTooltipRows, renderMoneyTable, renderMoneyTotals } from "./money.js";
import { fetchWithNow, getJSON, loadHistMode, loadLatest, offlineCutoffTs, saveHistMode, serverNow, state } from "./state.js";
import { closePopover, dayTitle, infoButton, reportLoadError, scalePill, setBanner, setSiteName } from "./ui.js";

const capitalize = (word) => word[0].toUpperCase() + word.slice(1);
const chartTitle = (range, mode) => `${mode === "money" ? "Cost" : "Energy"} by ${RANGE_WORDS[range].piece}`;
const MONEY_KEYS = ["without_solar", "net_cost"];
const LOW_DAY_SHARE = 0.5;
/** Low days are marked only when at least this many complete days tell what is normal. */
const MIN_NORMAL_DAYS = 4;
/** The range and date on screen: only another period dims the view while it loads. */
let shownPeriod = null;

/** The days of a week or month with far less solar than its other complete days. */
function lowBuckets(data, nowTs, cutoffTs) {
  const flags = new Set();
  if (!["week", "month"].includes(data.range)) return flags;
  const partial = partialBuckets(data.buckets, nowTs, cutoffTs);
  const complete = data.buckets.filter((b) => b.has_data && b.complete && isNum(b.production) && !partial.has(b));
  if (complete.length < MIN_NORMAL_DAYS) return flags;
  const normal = median(complete.map((b) => b.production));
  for (const b of complete) if (normal > 1 && b.production < normal * LOW_DAY_SHARE) flags.add(b);
  return flags;
}

/** Make History show today, for a link to it. */
export function showHistoryDay() {
  state.range = "day";
  state.anchor = null;
  setPressed("range-buttons", (b) => b.dataset.range === "day");
  closePopover();
}

const firstMonthWithData = ({ buckets, older }) => buckets.find((b, i) => (b.has_data && isNum(b.production)) || isNum(older?.net[i]));

const monthYear = (date) => date.toLocaleDateString(LOCALE, { month: "short", year: "numeric" });

/** Look up the first month with data: Lifetime says that its numbers start there. */
async function findLifetimeSince(lifetime) {
  const first = firstMonthWithData(lifetime);
  if (!first) return;
  try {
    const year = await getJSON(`/api/history?range=year&date=${isoDate(midDate(first))}`);
    const month = firstMonthWithData(year);
    state.lifetimeSince = month ? monthYear(midDate(month)) : null;
  } catch (error) {
    console.warn(error);
  }
}

export function load() {
  const params = new URLSearchParams({ range: state.range });
  if (state.anchor) params.set("date", state.anchor);
  const period = params.toString();
  const view = $("view-history");
  if (period !== shownPeriod) view.setAttribute("aria-busy", "true");
  return loadLatest(
    async () => {
      const answer = await fetchWithNow(`/api/history?${params}`);
      if (answer.data.range === "lifetime") await findLifetimeSince(answer.data);
      return answer;
    },
    ({ data, now }) => {
      if (now) state.now = now;
      setSiteName(state.now);
      state.history = data;
      shownPeriod = period;
      const cutoffTs = offlineCutoffTs();
      setBanner(cutoffTs ? `No connection since ${fmtWhen(cutoffTs, serverNow())}. Numbers are from then.` : "");
      render();
    },
    () => view.removeAttribute("aria-busy")
  );
}

function bucketTitle(range, bucket) {
  const d = new Date(bucket.start * 1000);
  if (range === "week" || range === "month") return fmtLongDay(d);
  if (range === "year") return d.toLocaleDateString(LOCALE, { month: "long", year: "numeric" });
  return bucket.label;
}

/**
 * The data with a full title on every bucket ("Friday, Nov 20"). For money, what is known, estimated and filled is that of
 * the dollars: they share an outage's energy over its hours, where the kWh have it all in the hour the logger came back.
 */
function labeledHistory(raw, mode) {
  const money = (b) =>
    mode === "money" ? { estimated: b.money_estimated, has_data: b.has_data || isNum(b.net_cost), filled: b.money_filled } : {};
  const older = (b, i) =>
    mode === "energy" && raw.older ? { net: wholeNet(b.net, raw.older.net[i]), has_data: b.has_data || isNum(raw.older.net[i]) } : {};
  return { ...raw, buckets: raw.buckets.map((b, i) => ({ ...b, tooltipTitle: bucketTitle(raw.range, b), ...older(b, i), ...money(b) })) };
}

/** For money, Lifetime starts with the readings: there are no dollars for the hours before them. */
function historyTitle(raw, mode) {
  if (raw.range === "day") return dayTitle(raw.title, raw.anchor);
  if (raw.range !== "lifetime") return raw.title;
  const since = mode === "money" && raw.older ? monthYear(new Date(raw.older.until * 1000)) : state.lifetimeSince;
  return since ? `Since ${since}` : "All years";
}

function render() {
  const raw = state.history;
  if (!raw) return;
  $("hist-prev").disabled = !raw.prev;
  $("hist-next").disabled = !raw.next;
  for (const id of ["hist-prev", "hist-next"]) $(id).style.visibility = raw.range === "lifetime" ? "hidden" : "";
  const money = hasMoney(raw);
  $("mode-buttons").hidden = !money;
  const mode = money ? state.histMode : "energy";
  setPressed("mode-buttons", (b) => b.dataset.mode === mode);
  $("hist-title").textContent = historyTitle(raw, mode);
  if (mode === "money") renderMoneyTotals($("hist-tiles"), raw.totals);
  else renderTotals($("hist-tiles"), raw.totals, raw.has_consumption, raw.older);
  const title = chartTitle(raw.range, mode);
  $("hist-chart-title").textContent = title;
  const data = labeledHistory(raw, mode);
  const filled = data.buckets.some(isFilled);
  $("hist-scale").replaceChildren(
    mode === "money" ? infoButton(title, moneyInfo(raw.range, { filled })) : scalePill(title, scaleInfo(raw.range, { hasConsumption: raw.has_consumption, filled, older: raw.older }))
  );
  $("hist-card").hidden = !raw.buckets.length;
  if (state.view === "history" && raw.buckets.length) {
    if (mode === "money") drawMoneyHistory(data);
    else drawEnergyHistory(data);
  }
  const note = mode === "energy" && raw.older ? olderNote(raw.older, raw.has_consumption) : "";
  $("hist-older").hidden = !note;
  $("hist-older").textContent = note;
  const firstHeader = capitalize(RANGE_WORDS[raw.range].piece);
  if (mode === "money") renderMoneyTable($("hist-table"), data, firstHeader);
  else renderEnergyTable($("hist-table"), data, firstHeader);
}

/** What the energy and the money chart have in common. */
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

/** The width of the y-axis, and of the narrowest bucket with room for two bars. */
const Y_AXIS_PX = 56;
const MIN_PAIR_PX = 18;
const isTight = (chartW, count) => (chartW - Y_AXIS_PX) / count < MIN_PAIR_PX;

function drawMoneyHistory(data) {
  const opts = historyChartOptions(data);
  const chartW = $("hist-chart").clientWidth;
  const filled = columnChart($("hist-chart"), data.buckets, MONEY_KEYS, {
    ...opts,
    overlap: isTight(chartW, data.buckets.length),
    fixedMax: data.scale.max_usd,
    fixedMin: data.scale.min_usd,
    unit: "$",
    format: fmtMoney,
    tooltipExtra: moneyTooltipRows,
    emptyIcon: "coins",
    emptyText: "No cost data for this period yet.",
    label: `${chartTitle(data.range, "money")}, ${historyTitle(data, "money")}`,
  });
  legend($("hist-legend"), chartLegend(data, MONEY_KEYS, { nowTs: opts.nowTs, cutoffTs: opts.cutoffTs, narrow: chartW < NARROW_CHART_PX, filled }));
}

/** On a phone a month has no room for home use next to solar, so it is in the tooltip. */
function drawEnergyHistory(data) {
  const all = energySeries(data);
  const opts = historyChartOptions(data);
  const chartW = $("hist-chart").clientWidth;
  const tight = data.range === "month" && all.includes("consumption") && isTight(chartW, data.buckets.length);
  const keys = tight ? all.filter((key) => key !== "consumption") : all;
  const homeRow = (b) => ({ label: SERIES.consumption.label, value: isNum(b.consumption) ? `${fmtKwh(b.consumption)} kWh` : "--", color: SERIES.consumption.color });
  const extraRows = (b) => energyTooltipRows(keys.includes("net") ? { ...b, net: null } : b);
  const low = lowBuckets(data, opts.nowTs, opts.cutoffTs);
  const filled = columnChart($("hist-chart"), data.buckets, keys, {
    ...opts,
    fixedMax: Math.max(data.scale.max_kwh ?? 0, data.older?.max_kwh ?? 0),
    fixedMin: data.older?.min_kwh,
    low,
    tooltipExtra: tight ? (b) => [homeRow(b), ...extraRows(b)] : extraRows,
    label: `${chartTitle(data.range, "energy")}, ${historyTitle(data, "energy")}`,
  });
  legend($("hist-legend"), chartLegend(data, keys, { low, nowTs: opts.nowTs, cutoffTs: opts.cutoffTs, narrow: chartW < NARROW_CHART_PX, showSeries: tight || Boolean(data.older), filled }));
}

export const redraw = render;

function stepHistory(direction) {
  const target = state.history?.[direction];
  if (!target) return;
  state.anchor = target;
  load().catch(reportLoadError);
}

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
