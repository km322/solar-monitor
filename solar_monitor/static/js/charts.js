/** Fixed-axis SVG charts (grouped columns and a power curve) and their legends. */

import { el, icon, svgEl, svgText, uid } from "./dom.js";
import { barParts, barSlots, groupX, segmentPath } from "./bars.js";
import { filledKind, filledShare } from "./filled.js";
import { fmtHourTs, fmtKwh, fmtTime, fmtWatts, isNum, LOCALE } from "./format.js";
import { hideTooltip, showTooltip } from "./ui.js";

/**
 * Each series a chart can draw. filled: the class (and color) of the part estimated from PG&E's hourly data;
 * a chart's first series takes PG&E's gold, its second PG&E's blue.
 */
export const SERIES = {
  production: { label: "Solar Production", short: "Solar", cls: "solar", color: "var(--solar)", filled: "filled-1" },
  consumption: { label: "Home Consumption", short: "Home", cls: "home", color: "var(--home)", filled: "filled-2" },
  energy: { label: "Energy", short: "Energy", cls: "solar", color: "var(--solar)", filled: "filled-1" },
  without_solar: { label: "Without solar", short: "Without solar", cls: "nosolar", color: "var(--nosolar)", filled: "filled-1" },
  net_cost: { label: "Your cost", short: "Your cost", cls: "cost", color: "var(--grid)", filled: "filled-2" },
};

/** Legends switch to the short series names below this chart width. */
export const NARROW_CHART_PX = 560;
const MIN_CHART_W = 100;
const MIN_CHART_H = 80;
const TICK_CHAR_W = 9.6;
const TICK_PX = 17;
let measureCtx = null;

/** Rendered width of a chart tick label (canvas measurement in the page font, estimate as fallback). */
function tickWidth(text, bold = false) {
  if (!measureCtx) measureCtx = document.createElement("canvas").getContext("2d");
  if (!measureCtx) return text.length * (bold ? TICK_CHAR_W + 0.8 : TICK_CHAR_W);
  measureCtx.font = `${bold ? 750 : 400} ${TICK_PX}px ${getComputedStyle(document.body).fontFamily}`;
  return measureCtx.measureText(text).width;
}

function niceScale(maxValue, tickCount = 4) {
  if (!(maxValue > 0)) return { max: 1, step: 0.25 };
  const rough = maxValue / tickCount;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const residual = rough / magnitude;
  const nice = residual <= 1 ? 1 : residual <= 2 ? 2 : residual <= 2.5 ? 2.5 : residual <= 5 ? 5 : 10;
  const step = nice * magnitude;
  return { max: Math.ceil(maxValue / step - 1e-9) * step, step };
}

/** Fixed axis: the API's shared maximum, stretched only if this data exceeds it. */
function axisMax(fixed, dataMax) {
  return { min: 0, ...niceScale(Math.max(isNum(fixed) ? fixed : 0, dataMax || 0)) };
}

/** Fixed axis that can go below zero (money: credit days); both ends stretch only if the data exceeds them. */
function axisRange(fixedMax, fixedMin, dataMax, dataMin) {
  const hi = Math.max(isNum(fixedMax) ? fixedMax : 0, dataMax || 0);
  const lo = Math.min(0, isNum(fixedMin) ? fixedMin : 0, dataMin || 0);
  if (lo >= 0) return axisMax(fixedMax, dataMax);
  const { step } = niceScale(hi - lo, 5);
  return { min: -Math.ceil(-lo / step - 1e-9) * step, max: Math.max(step, Math.ceil(hi / step - 1e-9) * step), step };
}

function fmtTick(value, step) {
  let decimals = 0;
  while (decimals < 3 && Math.abs(step * 10 ** decimals - Math.round(step * 10 ** decimals)) > 1e-6) decimals++;
  return value.toLocaleString(LOCALE, { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

function yTicks(scale) {
  const ticks = [];
  const count = Math.round((scale.max - (scale.min || 0)) / scale.step);
  for (let i = 0; i <= count; i++) {
    const v = (scale.min || 0) + i * scale.step;
    const clean = Math.abs(v) < 1e-9 ? 0 : v;
    ticks.push({ v: clean, text: fmtTick(clean, scale.step) });
  }
  return ticks;
}

function emptyChart(container, iconName, message) {
  container.replaceChildren(el("div", { className: "chart-empty" }, [icon(iconName, "icon icon-lg"), el("p", { text: message })]));
}

/** The index an arrow, Home or End key moves to among count marks, or null for any other key. */
function keyStep(event, index, count) {
  const moves = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: count - 1 };
  if (!(event.key in moves)) return null;
  event.preventDefault();
  return Math.max(0, Math.min(count - 1, moves[event.key]));
}

/** Roving focus for chart marks: one tab stop, arrow keys move between marks. */
function roveFocus(items, start) {
  items.forEach((item, index) => {
    item.setAttribute("tabindex", index === start ? "0" : "-1");
    item.addEventListener("keydown", (event) => {
      const step = keyStep(event, index, items.length);
      if (step === null) return;
      const next = items[step];
      items.forEach((other) => other.setAttribute("tabindex", other === next ? "0" : "-1"));
      next.focus();
    });
  });
}

function isCurrent(bucket, nowTs) {
  return isNum(bucket.start) && isNum(bucket.end) && bucket.start <= nowTs && nowTs < bucket.end;
}

/** Buckets that are not complete: the one holding "now", and (offline) the one cut off at the last reading. */
export function partialBuckets(buckets, nowTs, cutoffTs) {
  return new Set(buckets.filter((b) => isCurrent(b, nowTs) || (isNum(cutoffTs) && isCurrent(b, cutoffTs))));
}

/** Weekday ticks for narrow charts: "Th" (never one letter, where Tue/Thu and Sat/Sun look alike). */
export const WEEKDAY_SHORT = [(b) => String(b.label).slice(0, 2)];

/** Which x-axis labels fit: every Nth label, plus the bold "now" label with room around it. */
function tickLabels(buckets, plotW, nowIndex, nowLabel, labelOf) {
  const band = plotW / buckets.length;
  const maxLabel = Math.max(...buckets.map((b) => tickWidth(labelOf(b))));
  const needed = Math.max(1, Math.ceil(((maxLabel + 8) * buckets.length) / plotW));
  const steps = buckets.length >= 23 && buckets.length <= 25 ? [1, 2, 3, 4, 6, 12] : buckets.length === 12 ? [1, 2, 3, 4, 6] : [1, 2, 3, 5, 7, 10, 15];
  const every = steps.find((s) => s >= needed) || needed;
  const shown = new Map();
  buckets.forEach((b, i) => {
    if (i % every === 0) shown.set(i, { text: labelOf(b), bold: false });
  });
  if (nowLabel !== undefined && nowIndex >= 0) {
    const nowText = nowLabel || labelOf(buckets[nowIndex]);
    const nowW = tickWidth(nowText, true);
    for (const [i, item] of [...shown]) {
      if (i !== nowIndex && Math.abs(i - nowIndex) * band < (nowW + tickWidth(item.text)) / 2 + 6) shown.delete(i);
    }
    shown.set(nowIndex, { text: nowText, bold: true });
  }
  return shown;
}

/**
 * The parts every chart shares: margins sized to the widest tick label, the y-axis
 * ticks with their grid lines, and the unit above them. Returns the svg and its geometry.
 */
function chartFrame({ width, height, scale, unit, right, label }) {
  const ticks = yTicks(scale);
  const longest = Math.max(tickWidth(unit, true), ...ticks.map((t) => tickWidth(t.text)));
  const margin = { top: 34, right, bottom: 34, left: Math.max(40, Math.round(longest + 16)) };
  const plotW = width - margin.left - margin.right;
  const plotH = height - margin.top - margin.bottom;
  const y = (v) => margin.top + ((scale.max - v) / (scale.max - scale.min)) * plotH;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, width, height, class: "chart-svg", role: "group", "aria-label": label });
  const grid = svgEl("g", { class: "grid" });
  for (const t of ticks) {
    const yy = Math.round(y(t.v)) + 0.5;
    if (t.v !== 0) grid.append(svgEl("line", { x1: margin.left, x2: width - margin.right, y1: yy, y2: yy }));
    svg.append(svgText({ class: "tick", x: margin.left - 8, y: yy + 6, "text-anchor": "end" }, t.text));
  }
  svg.append(grid, svgText({ class: "tick tick-unit", x: margin.left - 8, y: 17, "text-anchor": "end" }, unit));
  return { svg, width, height, margin, plotW, plotH, y, baseY: y(0) };
}

function baseline(frame) {
  const { margin, width, baseY } = frame;
  return svgEl("line", { class: "baseline", x1: margin.left, x2: width - margin.right, y1: Math.round(baseY) + 0.5, y2: Math.round(baseY) + 0.5 });
}

/** The x-axis labels that fit, kept inside the chart at both ends. */
function drawXLabels(frame, layout, shown) {
  const { svg, width, height, margin } = frame;
  for (const [index, label] of [...shown].sort((a, b) => a[0] - b[0])) {
    const w = tickWidth(label.text, label.bold);
    let x = margin.left + index * layout.band + layout.band / 2;
    let anchor = "middle";
    if (x + w / 2 > width - 2) [x, anchor] = [width - 2, "end"];
    else if (x - w / 2 < 2) [x, anchor] = [2, "start"];
    svg.append(svgText({ class: `tick${label.bold ? " tick-now" : ""}`, x, y: height - 9, "text-anchor": anchor }, label.text));
  }
}

/**
 * Value bars per bucket, each from the pieces barParts gives (one source for x, width, zero line, cut and
 * data end): the logged part in the series' color, the part estimated from PG&E's hourly data (bucket.filled)
 * in the series' PG&E color, striped at the data end, stripes over the logged part of an estimated bucket (only a cap with
 * estCap), and in overlap mode a card-colored halo around the front bar. Partial buckets are outlined: a light
 * fill inside a full-strength outline, so they show on light and dark cards. Returns the bars and the PG&E color
 * classes drawn.
 */
function drawBars(frame, layout, buckets, keys, partial, opts) {
  const { y, margin } = frame;
  const zero = Math.round(frame.baseY);
  const { band, barW, groupW, gap, frontInset, patternId } = layout;
  const bars = svgEl("g");
  const drawn = new Set();
  const path = (segment, cls, extra = {}) => svgEl("path", { d: segmentPath(segment), class: `bar ${cls}${segment.inset ? " bar-partial" : ""}`, ...extra });
  buckets.forEach((bucket, index) => {
    const gx = groupX(margin.left, band, index, groupW);
    keys.forEach((key, s) => {
      const value = bucket[key];
      if (!isNum(value) || value === 0) return;
      const front = Boolean(opts.overlap) && s > 0;
      const x = front ? gx + frontInset : gx + s * (barW + gap);
      const width = front ? barW - 2 * frontInset : barW;
      const parts = barParts({
        x,
        width,
        zero,
        end: y(value),
        share: filledShare(bucket, key),
        partial: partial.has(bucket),
        estimated: Boolean(bucket.estimated),
        estCap: Boolean(opts.estCap),
        front,
      });
      if (!parts) return;
      const { cls, filled } = SERIES[key];
      if (parts.halo) bars.append(svgEl("path", { d: segmentPath(parts.halo), class: "bar bar-halo" }));
      if (parts.own) bars.append(path(parts.own, `bar-${cls}`));
      if (parts.filled) {
        bars.append(path(parts.filled, `bar-${filled}`));
        drawn.add(filled);
      }
      for (const stripes of [parts.stripes, parts.filledStripes]) {
        if (stripes) bars.append(svgEl("path", { d: segmentPath(stripes), class: "bar bar-est", style: `fill:url(#${patternId})` }));
      }
    });
  });
  return { bars, filled: drawn };
}

/** Per-bucket marks: "0" / "--" over empty buckets (opts.labelEmpty) and the low-solar band and triangle. */
function drawMarks(frame, layout, buckets, keys, low, labelEmpty) {
  const { margin, plotH, baseY } = frame;
  const { band } = layout;
  const lowLayer = svgEl("g");
  const marks = svgEl("g");
  buckets.forEach((bucket, index) => {
    const x0 = margin.left + index * band;
    const cx = x0 + band / 2;
    if (labelEmpty) {
      if (keys.every((k) => bucket[k] === 0)) marks.append(svgText({ class: "zero-label", x: cx, y: baseY - 8, "text-anchor": "middle" }, "0"));
      else if (keys.every((k) => !isNum(bucket[k]))) marks.append(svgText({ class: "zero-label", x: cx, y: baseY - 8, "text-anchor": "middle" }, "--"));
    }
    if (low.has(bucket)) {
      lowLayer.append(svgEl("rect", { class: "low-band", x: x0 + 1, y: margin.top, width: Math.max(1, band - 2), height: plotH, rx: Math.min(6, band / 3) }));
      const s = Math.max(5.5, Math.min(9, band / 2 - 1));
      marks.append(svgEl("path", { class: "low-mark", d: `M${cx - s} ${margin.top + 5}H${cx + s}L${cx} ${margin.top + 5 + s * 1.5}Z` }));
    }
  });
  return { lowLayer, marks };
}

/** What a bucket's tooltip and screen-reader label add below the values. */
function bucketNotes(bucket, keys, { isPartial, holdsNow, cutoffText, estCap, isLow }) {
  const notes = [];
  if (bucket.has_data === false || keys.every((k) => !isNum(bucket[k]))) notes.push("No data");
  if (isPartial) {
    if (holdsNow && !cutoffText) notes.push("So far, still counting");
    else if (holdsNow) notes.push(`So far, as of ${cutoffText}`);
    else notes.push(`Only up to ${cutoffText}, then no connection`);
  }
  if (bucket.estimated) notes.push(estCap ? "Includes estimated days: the logger lost contact for a while" : "Estimated: includes energy from a gap when the logger lost contact");
  const filled = filledKind(bucket, keys);
  if (filled && estCap) notes.push("Includes hours estimated from PG&E's hourly data");
  else if (filled === "whole") notes.push("Estimated from PG&E's hourly data: the logger lost contact");
  else if (filled) notes.push("Partly estimated from PG&E's hourly data: the logger lost contact for a while");
  if (isLow) notes.push("Low solar: less than half of a normal day");
  return notes;
}

/** One focusable, hoverable band per bucket that shows its tooltip. */
function drawHitAreas(frame, layout, buckets, keys, partial, nowIndex, low, opts) {
  const { margin, plotH } = frame;
  const { band } = layout;
  const format = opts.format || ((v) => `${fmtKwh(v)} ${opts.unit || "kWh"}`);
  const cutoffText = isNum(opts.cutoffTs) ? fmtTime(opts.cutoffTs) : null;
  const layer = svgEl("g");
  const hits = buckets.map((bucket, index) => {
    const notes = bucketNotes(bucket, keys, { isPartial: partial.has(bucket), holdsNow: index === nowIndex, cutoffText, estCap: opts.estCap, isLow: low.has(bucket) });
    const rows = keys.map((k) => ({ label: SERIES[k].label, value: isNum(bucket[k]) ? format(bucket[k]) : "--", color: SERIES[k].color }));
    if (opts.tooltipExtra) rows.push(...opts.tooltipExtra(bucket));
    const valueText = rows.map((r) => `${r.label} ${r.value}`).join(", ");
    const title = bucket.tooltipTitle || bucket.label;
    const hit = svgEl("rect", {
      class: "band",
      x: margin.left + index * band,
      y: margin.top,
      width: band,
      height: plotH,
      rx: 6,
      role: "img",
      "aria-label": `${title}: ${valueText}${notes.length ? `. ${notes.join(". ")}` : ""}`,
    });
    const show = (event) => {
      hits.forEach((n) => n.classList.remove("active"));
      hit.classList.add("active");
      showTooltip(event, title, rows, notes);
    };
    const hide = () => {
      hit.classList.remove("active");
      hideTooltip();
    };
    hit.addEventListener("pointermove", show);
    hit.addEventListener("focus", show);
    hit.addEventListener("pointerleave", hide);
    hit.addEventListener("blur", hide);
    layer.append(hit);
    return hit;
  });
  return { layer, hits };
}

/**
 * Grouped column chart on a fixed y-axis. Estimated bars are striped; the stripe spacing follows the
 * bar width, so thin bars still read as striped. Parts estimated from PG&E's hourly data are drawn striped in PG&E's colors.
 * opts.fixedMax: the API's shared maximum (the axis never shrinks below it).
 * opts.low: Set of buckets far below normal. opts.nowTs marks the bucket still filling up;
 * opts.cutoffTs (offline) marks the bucket the last reading cut short.
 * opts.nowLabel: replace the current bucket's tick with this bold word ("Today").
 * opts.shortLabels: shorter tick texts to try, in order, when the full labels do not all fit.
 * opts.estCap: buckets span many days, so "estimated" marks only the top of the bar.
 * opts.fixedMin: the API's shared minimum for values that can be negative (money); opts.format formats a value.
 * opts.overlap: draw the second series as a narrower bar in front of the first (a reference bar), for tight charts.
 * Returns the Set of PG&E color classes it drew (filled-1, filled-2), for chartLegend's opts.filled.
 */
export function columnChart(container, buckets, keys, opts = {}) {
  const width = container.clientWidth;
  const height = container.clientHeight;
  if (width < MIN_CHART_W || height < MIN_CHART_H) return new Set();
  const focused = [...container.querySelectorAll(".band")].indexOf(document.activeElement);
  hideTooltip();
  if (!buckets.length || !buckets.some((b) => keys.some((k) => isNum(b[k])))) {
    emptyChart(container, opts.emptyIcon || "calendar", opts.emptyText || "No data for this period yet.");
    return new Set();
  }
  const chartId = uid("c");
  const patternId = `${chartId}-est`;
  const values = buckets.flatMap((b) => keys.map((k) => (isNum(b[k]) ? b[k] : 0)));
  const scale = axisRange(opts.fixedMax, opts.fixedMin, Math.max(0, ...values), Math.min(0, ...values));
  const frame = chartFrame({ width, height, scale, unit: opts.unit || "kWh", right: 8, label: opts.label || "Bar chart" });
  const band = frame.plotW / buckets.length;
  const slots = barSlots(band, keys.length, Boolean(opts.overlap), buckets.length <= 2 ? 40 : 24);
  const { barW } = slots;
  const layout = { band, ...slots, patternId };
  const low = opts.low || new Set();
  const nowTs = opts.nowTs || 0;
  const nowIndex = buckets.findIndex((b) => isCurrent(b, nowTs));
  const partial = partialBuckets(buckets, nowTs, opts.cutoffTs);

  const hs = Math.max(4, Math.min(7, Math.round(barW * 0.6)));
  const pattern = svgEl("pattern", { id: patternId, width: hs, height: hs, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
  pattern.append(svgEl("line", { x1: hs / 2, y1: 0, x2: hs / 2, y2: hs, class: "est-line", "stroke-width": (hs * 0.42).toFixed(2) }));
  frame.svg.prepend(svgEl("defs", {}, [pattern]));

  let shown = tickLabels(buckets, frame.plotW, nowIndex, opts.nowLabel, (b) => b.label);
  for (const labelOf of opts.shortLabels || []) {
    if (shown.size >= buckets.length) break;
    const short = tickLabels(buckets, frame.plotW, nowIndex, opts.nowLabel, labelOf);
    if (short.size > shown.size) shown = short;
  }
  drawXLabels(frame, layout, shown);

  const { lowLayer, marks } = drawMarks(frame, layout, buckets, keys, low, opts.labelEmpty);
  const { layer: hitLayer, hits } = drawHitAreas(frame, layout, buckets, keys, partial, nowIndex, low, opts);
  const lastWithData = buckets.reduce((last, b, i) => (keys.some((k) => isNum(b[k])) ? i : last), 0);
  roveFocus(hits, focused >= 0 ? focused : nowIndex >= 0 ? nowIndex : lastWithData);
  const { bars, filled } = drawBars(frame, layout, buckets, keys, partial, opts);
  frame.svg.append(lowLayer, hitLayer, bars, marks, baseline(frame));
  container.replaceChildren(frame.svg);
  if (focused >= 0 && hits[focused]) hits[focused].focus({ preventScroll: true });
  return filled;
}

const DAY_START_HOUR = 6;
const DAY_END_HOUR = 18;
/** Below this width the power curve labels every 6 hours instead of every 3. */
const NARROW_CURVE_PX = 520;

/** Power curve on a fixed y-axis (W) and a fixed 6 AM - 6 PM window (widened if readings fall outside). */
export function lineChart(container, points, opts = {}) {
  const width = container.clientWidth;
  const height = container.clientHeight;
  if (width < MIN_CHART_W || height < MIN_CHART_H) return;
  hideTooltip();
  if (points.length < 2) {
    emptyChart(container, opts.emptyIcon || "moon", opts.emptyText || "No readings today yet.");
    return;
  }
  const scale = axisMax(opts.fixedMax, Math.max(...points.map((p) => p.w)));
  const frame = chartFrame({ width, height, scale, unit: "W", right: 18, label: opts.label || "Power through the day" });
  const { svg, margin, plotW, plotH, baseY } = frame;
  const y = (w) => margin.top + plotH - (w / scale.max) * plotH;
  const day = new Date(points[0].t * 1000);
  day.setHours(DAY_START_HOUR, 0, 0, 0);
  const t0 = Math.min(day.getTime() / 1000, points[0].t);
  day.setHours(DAY_END_HOUR, 0, 0, 0);
  const t1 = Math.max(day.getTime() / 1000, points[points.length - 1].t);
  const x = (t) => margin.left + ((t - t0) / (t1 - t0)) * plotW;

  const stepHours = width < NARROW_CURVE_PX ? 6 : 3;
  for (let t = Math.ceil(t0 / 3600) * 3600; t <= t1 + 1; t += 3600) {
    if (new Date(t * 1000).getHours() % stepHours !== 0) continue;
    svg.append(svgText({ class: "tick", x: x(t), y: height - 9, "text-anchor": "middle" }, fmtHourTs(t)));
  }
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.w).toFixed(1)}`).join("");
  const first = points[0];
  const last = points[points.length - 1];
  svg.append(svgEl("path", { class: "area", d: `${line}L${x(last.t)},${baseY}L${x(first.t)},${baseY}Z` }));
  svg.append(svgEl("path", { class: "line", d: line }));
  svg.append(baseline(frame));
  svg.append(svgEl("circle", { class: "dot", cx: x(last.t), cy: y(last.w), r: 5 }));
  const cross = svgEl("line", { class: "crosshair", y1: margin.top, y2: baseY, visibility: "hidden" });
  const dot = svgEl("circle", { class: "dot", r: 5, visibility: "hidden" });
  const peak = points.reduce((a, b) => (b.w > a.w ? b : a));
  const watts = (w) => {
    const text = fmtWatts(w);
    return `${text.value} ${text.unit}`;
  };
  const overlay = svgEl("rect", {
    class: "overlay",
    x: margin.left,
    y: margin.top,
    width: plotW,
    height: plotH,
    fill: "transparent",
    tabindex: 0,
    role: "img",
    "aria-label": `${opts.label || "Power today"}: peak ${watts(peak.w)} at ${fmtTime(peak.t)}. Use the arrow keys to step through the day.`,
  });
  svg.append(cross, dot, overlay);
  let current = points.indexOf(peak);
  const showAt = (event, index) => {
    current = index;
    const p = points[index];
    cross.setAttribute("x1", x(p.t));
    cross.setAttribute("x2", x(p.t));
    cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x(p.t));
    dot.setAttribute("cy", y(p.w));
    dot.setAttribute("visibility", "visible");
    showTooltip(event, fmtTime(p.t), [{ label: "Power", value: watts(p.w), color: "var(--solar)" }]);
  };
  overlay.addEventListener("pointermove", (event) => {
    const rect = svg.getBoundingClientRect();
    const px = ((event.clientX - rect.left) / rect.width) * width;
    const t = t0 + ((px - margin.left) / plotW) * (t1 - t0);
    let nearest = 0;
    points.forEach((p, i) => {
      if (Math.abs(p.t - t) < Math.abs(points[nearest].t - t)) nearest = i;
    });
    showAt(event, nearest);
  });
  overlay.addEventListener("focus", (event) => showAt(event, current));
  overlay.addEventListener("keydown", (event) => {
    const step = keyStep(event, current, points.length);
    if (step !== null) showAt(event, step);
  });
  const hide = () => {
    cross.setAttribute("visibility", "hidden");
    dot.setAttribute("visibility", "hidden");
    hideTooltip();
  };
  overlay.addEventListener("pointerleave", hide);
  overlay.addEventListener("blur", hide);
  container.replaceChildren(svg);
}

export function lowGlyph() {
  const node = svgEl("svg", { viewBox: "0 0 14 12", class: "low-glyph", "aria-hidden": "true", focusable: "false" });
  node.append(svgEl("path", { d: "M0 1H14L7 11Z" }));
  return node;
}

/**
 * Legend swatch for one item: a series square, the outlined "So far" bars, stripes, the low-day triangle,
 * or the striped PG&E colors of estimates from PG&E's data (filled-1, filled-2, or filled-both: half of each).
 */
function swatch(item) {
  if (item.kind === "partial") {
    const keys = item.keys;
    const node = svgEl("svg", { viewBox: "0 0 20 16", class: "sw-glyph", "aria-hidden": "true", focusable: "false" });
    const w = keys.length > 1 ? 7 : 10;
    keys.forEach((key, i) => {
      const x = keys.length > 1 ? 2 + i * 9 : 5;
      node.append(svgEl("path", { d: segmentPath({ x, width: w, from: 15, to: i ? 3 : 5, round: true, inset: 1 }), class: `bar-partial bar-${SERIES[key].cls}` }));
    });
    return node;
  }
  return el("span", { className: `sw sw-${item.kind}`, "aria-hidden": "true" }, item.kind === "low" ? [lowGlyph()] : []);
}

export function legend(container, items) {
  container.replaceChildren(...items.map((item) => el("span", { className: "legend-item" }, [swatch(item), item.label])));
}

/** The energy series a chart draws: solar, plus home use when there is a consumption meter. */
export function energySeries(data) {
  return data.has_consumption ? ["production", "consumption"] : ["production"];
}

/**
 * opts.showSeries: name the series even when only one is drawn (phone month view drops Home).
 * opts.filled: the PG&E color classes the chart drew (what columnChart returns), so a part too thin to see gets no entry.
 */
export function chartLegend(data, keys, { low, nowTs, cutoffTs, narrow, showSeries, filled }) {
  const items = keys.length > 1 || showSeries ? keys.map((k) => ({ kind: SERIES[k].cls, label: narrow ? SERIES[k].short : SERIES[k].label })) : [];
  const partial = partialBuckets(data.buckets, nowTs, cutoffTs);
  if ([...partial].some((b) => keys.some((k) => isNum(b[k]) && b[k] > 0))) items.push({ kind: "partial", keys, label: "So far" });
  if (data.buckets.some((b) => b.estimated)) items.push({ kind: "est", label: "Estimated" });
  const shades = [...(filled || [])];
  if (shades.length) items.push({ kind: shades.length > 1 ? "filled-both" : shades[0], label: narrow ? "PG&E estimate" : "Estimated from PG&E" });
  if (low && low.size) items.push({ kind: "low", label: "Low solar day" });
  return items;
}
