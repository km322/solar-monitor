/** What Home and History share about energy: total tiles, the table, tooltip rows and the notes on the charts. */

import { loggedSeries, SERIES } from "./charts.js";
import { el, icon, svgEl } from "./dom.js";
import { fmtKwh, fmtMoney, fmtShortDay, isNum, RANGE_WORDS } from "./format.js";
import { dataTable, defList, rowTitle, tile } from "./ui.js";

/** The name of a net grid use shown without its sign. */
const gridLabel = (net) => (net < 0 ? "To grid" : net > 0 ? "From grid" : "Grid");

/** The rows a tooltip adds below the bars' own values. */
export function energyTooltipRows(bucket) {
  const rows = [];
  if (isNum(bucket.net)) {
    rows.push({ label: gridLabel(bucket.net), value: `${fmtKwh(Math.abs(bucket.net))} kWh`, color: "var(--grid)" });
  }
  if (isNum(bucket.savings)) rows.push({ label: "Saved", value: fmtMoney(bucket.savings) });
  return rows;
}

/** The logged net grid use plus PG&E's from before the logger; null without either. */
export const wholeNet = (logged, older) => (isNum(logged) || isNum(older) ? (logged ?? 0) + (older ?? 0) : null);

/** What a period with grid use from before the logger leaves out. */
export function olderNote(older, hasConsumption) {
  const until = new Date(older.until * 1000);
  const note = `Until ${fmtShortDay(until)}, ${until.getFullYear()} there is only grid use, from PG&E.`;
  return hasConsumption ? note : `${note} After that, grid use is not measured.`;
}

/** "3.20 bought", "14.82 sent", or "--" when it is not known. */
function netText(net) {
  const word = net < 0 ? " sent" : net > 0 ? " bought" : "";
  return `${fmtKwh(isNum(net) ? Math.abs(net) : null)}${word}`;
}

export function renderEnergyTable(container, data, firstHeader) {
  const keys = loggedSeries(data);
  const withGrid = data.has_consumption || Boolean(data.older);
  const withSavings = data.buckets.some((b) => isNum(b.savings));
  const table = dataTable({
    head: [
      firstHeader,
      ...keys.map((k) => `${SERIES[k].label} (kWh)`),
      withGrid ? "Grid (kWh)" : null,
      withSavings ? "Saved" : null,
    ],
    rows: data.buckets.map((b) => [
      rowTitle(b),
      ...keys.map((k) => fmtKwh(b[k])),
      withGrid ? netText(b.net) : null,
      withSavings ? fmtMoney(b.savings) : null,
    ]),
  });
  container.replaceChildren(table);
}

/**
 * What an energy chart's scale and marks mean; only the marks it can show. filled: some of it is from PG&E's data. Periods
 * with hours from before the logger have another scale than the others.
 */
export function scaleInfo(kind, { filled = false, older = null } = {}) {
  const marks = [["Light bar", "Not complete. Still counting, or no connection."]];
  if (kind === "day" || kind === "week") marks.push(["Striped bar", "Estimated, because the connection was lost. The total is still right."]);
  if (filled) marks.push(["Gold or blue stripes", "Estimated from PG&E's data. Gold is solar, blue is home use."]);
  if (older) marks.push(["Grid", "Bought minus sent. Below zero, you sent more."]);
  if (kind === "week") marks.push(["Yellow triangle", "Less than half the usual solar. Clouds, or a problem."]);
  return () => [older ? null : el("p", { text: `Every ${RANGE_WORDS[kind].period} has the same scale, so you can compare them.` }), defList(marks)];
}

/** What the tiles of a home with a consumption meter mean. */
export const totalsDefinitions = () => [
  defList([
    ["Home use", "Everything your home used, from solar and the grid."],
    ["Grid", "What you bought minus what you sent."],
    ["Solar covered", "Solar made, compared with home use."],
  ]),
];

function mixRing(mix) {
  const r = 17;
  const c = 2 * Math.PI * r;
  const share = Math.max(0, Math.min(100, mix || 0)) / 100;
  const node = svgEl("svg", { viewBox: "0 0 44 44", class: "mix-ring", "aria-hidden": "true", focusable: "false" });
  node.append(svgEl("circle", { cx: 22, cy: 22, r, class: "ring-track" }));
  if (share > 0) node.append(svgEl("circle", { cx: 22, cy: 22, r, class: "ring-fill", "stroke-dasharray": `${(c * share).toFixed(2)} ${c.toFixed(2)}`, transform: "rotate(-90 22 22)" }));
  if (mix >= 100) node.append(svgEl("path", { d: "M15.5 22.5l4 4 8-8.5", class: "ring-check" }));
  return node;
}

export function renderTotals(container, totals, hasConsumption, older = null) {
  const tiles = [tile({ kind: "solar", iconNode: icon("panel"), label: "Solar", value: fmtKwh(totals.production), unit: "kWh" })];
  if (hasConsumption || older) {
    const net = wholeNet(totals.net, older?.total);
    if (hasConsumption) tiles.push(tile({ kind: "home", iconNode: icon("home"), label: "Home use", value: fmtKwh(totals.consumption), unit: "kWh" }));
    tiles.push(
      tile({
        kind: "grid",
        iconNode: icon("tower"),
        label: gridLabel(net),
        value: fmtKwh(isNum(net) ? Math.abs(net) : null),
        unit: "kWh",
      })
    );
  }
  if (hasConsumption) {
    const mix = totals.energy_mix;
    tiles.push(
      tile({
        kind: "mix",
        iconNode: mixRing(mix),
        label: "Solar covered",
        value: isNum(mix) ? String(Math.min(100, mix)) : "--",
        unit: isNum(mix) ? "%" : "",
      })
    );
  }
  if (isNum(totals.savings)) tiles.push(tile({ kind: "money", iconNode: icon("piggy"), label: "Saved", value: fmtMoney(totals.savings) }));
  container.className = `tiles tiles-${tiles.length}`;
  container.replaceChildren(...tiles);
}
