/** kWh figures shared by Home and History: total tiles, the energy table, tooltip rows and chart notes. */

import { energySeries, SERIES } from "./charts.js";
import { el, icon, svgEl } from "./dom.js";
import { fmtKwh, fmtMoney, isNum, RANGE_WORDS } from "./format.js";
import { dataTable, defList, rowTitle, tile } from "./ui.js";

/** Tooltip rows under the series values: net grid energy and, with prices, what solar saved. */
export function energyTooltipRows(bucket) {
  const rows = [];
  if (isNum(bucket.net)) {
    rows.push({ label: bucket.net < 0 ? "Sent to grid (net)" : "Bought from grid (net)", value: `${fmtKwh(Math.abs(bucket.net))} kWh`, color: "var(--grid)" });
  }
  if (isNum(bucket.savings)) rows.push({ label: "Saved", value: fmtMoney(bucket.savings) });
  return rows;
}

/** "Export" or "Import" for a net grid amount; null when it is zero or unknown. */
const netWord = (net) => (!isNum(net) || net === 0 ? null : net < 0 ? "Export" : "Import");

export function renderEnergyTable(container, data, firstHeader) {
  const keys = energySeries(data);
  const withSavings = data.buckets.some((b) => isNum(b.savings));
  const table = dataTable({
    head: [
      firstHeader,
      ...keys.map((k) => `${SERIES[k].label} (kWh)`),
      data.has_consumption ? "Net Grid Usage (kWh)" : null,
      withSavings ? "Saved" : null,
    ],
    rows: data.buckets.map((b) => [
      rowTitle(b, keys),
      ...keys.map((k) => fmtKwh(b[k])),
      data.has_consumption ? (isNum(b.net) ? [fmtKwh(Math.abs(b.net)), netWord(b.net)].filter(Boolean).join(" ") : "--") : null,
      withSavings ? fmtMoney(b.savings) : null,
    ]),
  });
  container.replaceChildren(table);
}

/**
 * The "Same scale" note for one energy chart: what the fixed axis means and only the marks that chart can show.
 * openHistory: the Home chart has no arrows, so it links to History (and calls this) instead.
 * filled: the chart can show parts estimated from PG&E's hourly data. PG&E's data comes a day or two late,
 * so only History's charts can (and only with a consumption meter, which the estimate needs).
 */
export function scaleInfo(kind, { openHistory = null, hasConsumption = true, filled = false } = {}) {
  const { piece, period } = RANGE_WORDS[kind];
  return () => {
    const marks = [["Solar Production", "Energy your panels made."]];
    if (hasConsumption) marks.push(["Home Consumption", "All the energy your home used, including solar it used directly."]);
    marks.push(["Outlined light bar", `So far. This ${piece} is not over yet, or the connection was lost.`]);
    if (kind === "year" || kind === "lifetime") marks.push(["Striped top", "Some days in it were estimated because the logger lost contact. The total is still right."]);
    else marks.push(["Striped bar", "Estimated. The logger lost contact, so energy from the gap shows up when it came back. The total is still right."]);
    if (filled && hasConsumption) {
      marks.push(["Gold or blue stripes", "Estimated from PG&E's hourly meter data, for hours the logger missed completely. Gold is solar, blue is home use. The total is still right."]);
    }
    if (kind === "week" || kind === "month") marks.push(["Yellow triangle", "Less than half the usual solar for this period. A cloudy day, or a problem."]);
    return [
      el("p", { text: `The bars use the same scale every ${period}, so a weak ${period} looks small next to a strong one.` }),
      openHistory
        ? el("a", { className: "pop-link", href: "#history", onclick: openHistory }, [icon("chart"), el("span", { text: "Open History to compare days" }), icon("chevron", "icon chev")])
        : el("p", { text: "Use the arrows to compare." }),
      defList(marks),
    ];
  };
}

/** What each total tile means (the tiles themselves carry short labels). */
export function totalsDefinitions(hasConsumption) {
  const pairs = [["Solar", "Solar Production: energy your panels made."]];
  if (hasConsumption) {
    pairs.push(
      ["Home use", "Home Consumption: all the energy your home used, including solar it used directly. Not the same as your bill."],
      ["Grid", "Net Grid Usage: bought from the utility minus sent back. Export: you sent back more. Import: you bought more."],
      ["Energy Mix", "How much of your home's use solar covered. 100% means solar made at least as much as you used; the line below says how much more."]
    );
  }
  return defList(pairs);
}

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

/** Above 100% the mix shows as full; this says by how much solar out-made the home ("Made 2x what you used"). */
function surplusText(mix) {
  const ratio = mix / 100;
  if (ratio >= 1.95) return `Made ${ratio >= 10 ? Math.round(ratio) : Number(ratio.toFixed(1))}x what you used`;
  return `Made ${Math.round(mix - 100)}% more than you used`;
}

export function renderTotals(container, totals, hasConsumption) {
  const tiles = [tile({ kind: "solar", iconNode: icon("panel"), label: "Solar", value: fmtKwh(totals.production), unit: "kWh" })];
  if (hasConsumption) {
    const net = totals.net;
    const word = netWord(net);
    tiles.push(tile({ kind: "home", iconNode: icon("home"), label: "Home use", value: fmtKwh(totals.consumption), unit: "kWh" }));
    tiles.push(
      tile({
        kind: "grid",
        iconNode: icon("tower"),
        label: "Grid",
        value: fmtKwh(isNum(net) ? Math.abs(net) : null),
        unit: "kWh",
        extra: word ? el("span", { className: "pill" }, [icon(net < 0 ? "arrowRight" : "arrowLeft"), word]) : null,
      })
    );
    const mix = totals.energy_mix;
    tiles.push(
      tile({
        kind: "mix",
        iconNode: mixRing(mix),
        label: "Energy Mix",
        value: isNum(mix) ? String(Math.min(100, mix)) : "--",
        unit: isNum(mix) ? "%" : "",
        extra: isNum(mix) && mix > 100 ? el("p", { className: "tile-sub", text: surplusText(mix) }) : null,
      })
    );
  }
  if (isNum(totals.savings)) tiles.push(tile({ kind: "money", iconNode: icon("piggy"), label: "Saved", value: fmtMoney(totals.savings) }));
  container.className = `tiles tiles-${tiles.length}`;
  container.replaceChildren(...tiles);
}
