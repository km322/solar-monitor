/** Dollar figures: History's money tiles and table, the Home money card and its price strip. */

import { $, el, icon } from "./dom.js";
import { fmtHourTs, fmtMoney, hourRange, isNum, LOCALE, minutesLabel, minutesOfDay, RANGE_WORDS, toMinutes } from "./format.js";
import { costLines, dataTable, defList, infoButton, rowTitle, tile } from "./ui.js";

/** What every money figure means; shared by the Home money card and History's money view. */
const MONEY_TERMS = [
  ["Without solar", "What the same electricity would have cost with no panels."],
  ["Your cost", "What you paid for power from the grid, minus credit for solar you sent out."],
  ["Saved", "Without solar minus your cost. In month, year and lifetime totals, the baseline adjustment counts too."],
  ["Fixed charge", "PG&E's Base Services Charge. It is charged every day, whatever you use, and solar can't lower it."],
  ["Baseline adjustment", "PG&E's monthly credit on usage up to your baseline allowance. In months when you send out more than you use, it is a small charge instead. It is worked out per month, so it shows only in month, year and lifetime totals, where Without solar also gets the credit a home with no panels would."],
];
const MONEY_ESTIMATE =
  "These are estimates from PG&E's time-of-day prices. Taxes and some small fees are left out, so your bill can differ by a few dollars. Solar charges and credits are settled once a year, at true-up.";
const MONEY_COLUMNS = ["without_solar", "bought", "solar_credit", "net_cost", "savings"];
/** History's money chart series; they also decide a table row's "from PG&E" words, as they decide the chart's PG&E colors. */
export const MONEY_KEYS = ["without_solar", "net_cost"];

const termsFor = (names) => MONEY_TERMS.filter(([term]) => names.includes(term));

/** History's money info. filled: the period has dollars estimated from PG&E's hourly data, so its colors are explained. */
export function moneyInfo(kind, { filled = false } = {}) {
  const { piece } = RANGE_WORDS[kind];
  const pge = ["Gold or blue stripes", "Estimated from PG&E's hourly meter data, for hours the logger missed completely. Gold is without solar, blue is your cost."];
  return () => [
    el("p", { text: `Gray bars show what each ${piece} would have cost without solar, green bars what it cost you. The gap is what solar saved. Below zero means a credit.` }),
    el("p", { text: "The scale fits the amounts shown, so check the dollar labels when comparing periods." }),
    defList(filled ? [...MONEY_TERMS, pge] : MONEY_TERMS),
    el("p", { className: "muted", text: MONEY_ESTIMATE }),
  ];
}

/** Money mode needs dollars from the API (a grid meter and PG&E plan details). */
export const hasMoney = (data) => Boolean(data && data.totals && isNum(data.totals.net_cost));

/** History's money tiles. Credits show as minus amounts; "|| 0" turns -0 into 0, which Intl would print as "-$0.00". */
export function renderMoneyTotals(container, totals) {
  const credits = isNum(totals.solar_credit) ? -totals.solar_credit || 0 : null;
  const baseline = isNum(totals.baseline_credit) ? -totals.baseline_credit || 0 : null;
  const tiles = [
    tile({ kind: "nosolar", iconNode: icon("tower"), label: "Without solar", value: fmtMoney(totals.without_solar) }),
    tile({
      kind: "cost",
      iconNode: icon("receipt"),
      label: "Your cost",
      value: fmtMoney(totals.net_cost),
      extra: costLines([
        ["Bought", fmtMoney(totals.bought)],
        ["Credits", fmtMoney(credits)],
      ]),
    }),
    tile({
      kind: "fixed",
      iconNode: icon("calendar"),
      label: "With fixed charge",
      value: fmtMoney(totals.total_cost),
      extra: isNum(baseline)
        ? costLines([
            ["Fixed charge", fmtMoney(totals.fixed)],
            ["Baseline adjustment", fmtMoney(baseline)],
          ])
        : el("p", { className: "tile-sub", text: `Includes ${fmtMoney(totals.fixed)} fixed` }),
    }),
    tile({ kind: "money", iconNode: icon("piggy"), label: "Saved", value: fmtMoney(totals.savings) }),
  ];
  container.className = `tiles tiles-${tiles.length}`;
  container.replaceChildren(...tiles);
}

/** Tooltip rows under the money bars: what was bought, credited and saved. */
export function moneyTooltipRows(bucket) {
  const rows = [];
  if (isNum(bucket.bought)) rows.push({ label: "Bought from grid", value: fmtMoney(bucket.bought) });
  if (isNum(bucket.solar_credit) && bucket.solar_credit > 0) rows.push({ label: "Credit for solar sent out", value: fmtMoney(-bucket.solar_credit) });
  if (isNum(bucket.savings)) rows.push({ label: "Saved", value: fmtMoney(bucket.savings) });
  return rows;
}

export function renderMoneyTable(container, data, firstHeader) {
  const t = data.totals;
  const table = dataTable({
    head: [firstHeader, "Without solar", "Bought", "Solar credit", "Your cost", "Saved"],
    rows: data.buckets.map((b) => [rowTitle(b, MONEY_KEYS), ...MONEY_COLUMNS.map((k) => fmtMoney(b[k]))]),
    foot: ["Total", ...MONEY_COLUMNS.map((k) => fmtMoney(t[k]))],
  });
  const baseline = isNum(t.baseline_credit) ? ` and the baseline adjustment (${fmtMoney(-t.baseline_credit || 0)})` : "";
  const note = el("p", { className: "muted table-note", text: `Your cost leaves out the fixed charge (${fmtMoney(t.fixed)} for this period)${baseline}.` });
  container.replaceChildren(table, note);
}

/** The Peak and Off-peak definitions, built from today's periods ("4 to 9 PM every day"). */
function periodTerms(periods) {
  const peaks = periods.filter((p) => p.period === "peak");
  if (!peaks.length) return [];
  const hours = peaks.map((p) => hourRange(toMinutes(p.start), toMinutes(p.end), " to ")).join(" and ");
  return [
    ["Peak", `${hours} every day. Power costs the most.`],
    ["Off-peak", "All other hours. Power costs less."],
  ];
}

function moneyHead(m, periods) {
  return el("div", { className: "card-head" }, [
    el("h2", { className: "card-title money-title", id: "money-title" }, [icon("coins"), "Money"]),
    infoButton("Money", () => [
      defList([
        ["Saved today", "What solar took off your electric bill today."],
        ["Power sent out", "Part of Saved: credit from the utility for solar sent to the grid today."],
        ["Cost today", "Your cost for grid power today plus the fixed charge."],
        ...termsFor(["Your cost", "Fixed charge"]),
        ...periodTerms(periods),
        ["True-up", "Once a year the utility settles your solar account. Credit means you are ahead so far, but credit left over then expires and PG&E pays only a small amount for extra power. Some charges can't be paid with credit, so a small bill is still possible."],
      ]),
      m.note ? el("p", { className: "muted", text: m.note }) : null,
      el("p", { className: "muted", text: MONEY_ESTIMATE }),
    ]),
    el("span", { className: "estimate-tag", text: "Estimates" }),
  ]);
}

/** "Saved today" and the part of it credited for power sent out, or "--" before today's first reading. */
function savedItem(m, cur) {
  const known = isNum(m.saved_today);
  return el("div", { className: "money-item" }, [
    el("p", { className: "m-label" }, [icon("piggy"), "Saved today"]),
    el("p", { className: "m-big", text: fmtMoney(m.saved_today, cur) }),
    known ? null : el("p", { className: "m-sub", text: "No readings yet today" }),
    known && isNum(m.earned_today) && m.earned_today > 0 && m.earned_today <= m.saved_today
      ? el("p", { className: "m-sub" }, [
          el("span", { className: "m-sub-icon", "aria-hidden": "true" }, [icon("arrowRight")]),
          el("span", { className: "m-sub-text" }, [el("span", {}, ["Includes ", el("strong", { text: fmtMoney(m.earned_today, cur) })]), el("span", { text: "for power sent out" })]),
        ])
      : null,
  ]);
}

function priceItem(m, cur, periods, nowTs) {
  const price = m.price_now || {};
  const isPeak = price.period === "peak";
  const until = isNum(price.until) ? fmtHourTs(price.until) : null;
  return el("div", { className: "money-item money-price" }, [
    el("p", { className: "m-label" }, [icon("clock"), "Price now"]),
    el("p", { className: "m-period" }, [
      el("span", { className: `period-dot ${isPeak ? "is-peak" : "is-off"}`, "aria-hidden": "true" }),
      el("span", { text: isPeak ? "Peak" : "Off-peak" }),
      until ? el("span", { className: "m-until", text: `until ${until}` }) : null,
    ]),
    isNum(price.rate) ? el("p", { className: "m-rate", text: `${fmtMoney(price.rate, cur)} per kWh` }) : null,
    priceStrip(periods, nowTs),
  ]);
}

/** "Cost today" with its grid power, credits and fixed charge, or null when today's cost is unknown. */
function costItem(m, cur) {
  if (!isNum(m.net_cost_today)) return null;
  const fixed = isNum(m.fixed_today) ? m.fixed_today : 0;
  const credits = m.earned_today || 0;
  return el("div", { className: "money-item money-cost" }, [
    el("p", { className: "m-label" }, [icon("receipt"), "Cost today"]),
    el("p", { className: "m-big", text: fmtMoney(m.net_cost_today + fixed, cur) }),
    costLines([
      isNum(m.bought_today) ? ["Grid power", fmtMoney(m.bought_today, cur)] : null,
      credits ? ["Credits", fmtMoney(-credits, cur)] : null,
      fixed ? ["Fixed charge", fmtMoney(fixed, cur)] : null,
    ]),
  ]);
}

/** "Nov 27". */
const fmtDay = (ts) => new Date(ts * 1000).toLocaleDateString(LOCALE, { month: "short", day: "numeric" });

/** The days since the last bill that the logger did not record ("Missing days: Nov 10 to Nov 26"), or null. */
function missingDays(trueUp) {
  if (!trueUp.partial || !isNum(trueUp.logger_from)) return null;
  const from = fmtDay(trueUp.logger_from);
  if (!isNum(trueUp.since)) return `Missing days: all since ${from}`;
  const last = new Date(trueUp.since * 1000);
  last.setDate(last.getDate() - 1);
  const to = fmtDay(last.getTime() / 1000);
  return from === to ? `Missing day: ${from}` : `Missing days: ${from} to ${to}`;
}

/**
 * The running true-up balance, what may expire or be paid out, and any fees still due; null without a balance.
 * Fees due get their own box, apart from the balance: even with credit, some fees can't be paid with it.
 */
function trueUpItem(trueUp, cur) {
  if (!trueUp || !isNum(trueUp.balance)) return null;
  const credit = trueUp.balance <= 0;
  const due = isNum(trueUp.estimated_due) && trueUp.estimated_due > 0 ? trueUp.estimated_due : null;
  const monthName = trueUp.month ? String(trueUp.month).split(" ")[0] : null;
  const when = monthName ? `in ${monthName}` : "at true-up";
  const expires = trueUp.balance < 0 && isNum(trueUp.credit_may_expire) && trueUp.credit_may_expire > 0;
  const paidOut = isNum(trueUp.nsc_paid_out) && trueUp.nsc_paid_out > 0 ? trueUp.nsc_paid_out : null;
  const missing = missingDays(trueUp);
  return el("div", { className: "money-item" }, [
    el("p", { className: "m-label" }, [icon("calendar"), "True-up balance"]),
    el("p", { className: "m-big" }, [
      fmtMoney(Math.abs(trueUp.balance), cur),
      el("span", { className: `pill pill-${credit ? "good" : "serious"}` }, [icon(credit ? "check" : "exclaim"), credit ? "Credit" : "Owed"]),
    ]),
    trueUp.month ? el("p", { className: "m-sub", text: `Settles ${trueUp.month}` }) : null,
    missing ? el("p", { className: "m-sub", text: missing }) : null,
    expires ? el("p", { className: "m-sub", text: `Unused credit expires ${when}` }) : null,
    paidOut ? el("p", { className: "m-sub", text: `PG&E pays about ${fmtMoney(paidOut, cur)} for extra power${trueUp.surplus_rate_estimated ? " (estimated rate)" : ""}` }) : null,
    due
      ? el("div", { className: "m-due" }, [
          el("span", { className: "m-due-icon", "aria-hidden": "true" }, [icon("receipt")]),
          el("div", {}, [
            el("p", { text: `${credit ? "Still to pay" : "To pay"}${monthName ? ` in ${monthName}` : " then"}` }),
            el("p", { className: "m-due-amount", text: `About ${fmtMoney(due, cur)}` }),
            credit ? el("p", { className: "m-due-sub", text: "Fees credit can't cover" }) : null,
          ]),
        ])
      : null,
  ]);
}

/**
 * The Home money card; hidden when the API sends no money (no grid meter or no plan details).
 * With "Cost today", the price strip goes last, on its own full-width row under the three amounts.
 */
export function renderMoney(m, nowTs) {
  const box = $("money");
  if (!m || typeof m !== "object") {
    box.hidden = true;
    box.replaceChildren();
    return;
  }
  box.hidden = false;
  const cur = m.currency || "USD";
  const trueUp = m.true_up && typeof m.true_up === "object" ? m.true_up : null;
  const periods = Array.isArray(m.periods_today) ? m.periods_today : [];
  const cost = costItem(m, cur);
  const price = priceItem(m, cur, periods, nowTs);
  const balance = trueUpItem(trueUp, cur);
  const items = (cost ? [savedItem(m, cur), cost, balance, price] : [savedItem(m, cur), price, balance]).filter(Boolean);
  const caveats = Array.isArray(m.caveats) ? m.caveats : [];
  box.replaceChildren(
    moneyHead(m, periods),
    el("div", { className: `money-grid money-grid-${items.length}${cost ? " money-grid-cost" : ""}` }, items),
    ...caveats.map((text) => el("p", { className: "muted table-note", text }))
  );
}

const NOW_LABEL_EDGE_PCT = 7;

/** Today's peak and off-peak hours as a strip, with a "Now" marker. */
function priceStrip(periods, nowTs) {
  const wrap = el("div", { className: "strip-wrap" });
  if (!periods.length) return wrap;
  const strip = el("div", { className: "strip", role: "img", "aria-label": periods.map((p) => `${p.label} ${minutesLabel(toMinutes(p.start))} to ${minutesLabel(toMinutes(p.end))}`).join(", ") });
  for (const p of periods) {
    const seg = el("span", { className: `seg ${p.period === "peak" ? "seg-peak" : "seg-off"}` });
    seg.style.flexGrow = String(Math.max(1, toMinutes(p.end) - toMinutes(p.start)));
    strip.append(seg);
  }
  const nowPct = (minutesOfDay(nowTs) / 1440) * 100;
  const label = el("span", { className: "now-label", text: "Now" });
  if (nowPct < NOW_LABEL_EDGE_PCT) label.classList.add("now-label-start");
  else if (nowPct > 100 - NOW_LABEL_EDGE_PCT) label.classList.add("now-label-end");
  const marker = el("span", { className: "now-mark", "aria-hidden": "true" }, [label]);
  marker.style.left = `${nowPct}%`;
  const ticks = el("div", { className: "strip-ticks", "aria-hidden": "true" });
  [0, 720, 1440].forEach((minutes, i) => {
    const t = el("span", { text: minutesLabel(minutes), className: i === 0 ? "tick-start" : i === 2 ? "tick-end" : "" });
    t.style.left = `${(minutes / 1440) * 100}%`;
    ticks.append(t);
  });
  const peaks = periods.filter((p) => p.period === "peak");
  const peakText = peaks.length === 1 ? `Peak ${hourRange(toMinutes(peaks[0].start), toMinutes(peaks[0].end))}` : "Peak";
  const key = el("div", { className: "strip-key" }, [
    el("span", { className: "legend-item" }, [el("span", { className: "sw sw-peak", "aria-hidden": "true" }), peakText]),
    el("span", { className: "legend-item" }, [el("span", { className: "sw sw-off", "aria-hidden": "true" }), "Off-peak"]),
  ]);
  wrap.append(el("div", { className: "strip-box" }, [strip, marker]), ticks, key);
  return wrap;
}
