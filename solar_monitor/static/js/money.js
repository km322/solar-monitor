/** Dollars: History's money tiles and table, and Home's money card. */

import { $, el, icon } from "./dom.js";
import { fmtHourTs, fmtMoney, fmtShortDay, hourRange, isNum, minutesLabel, minutesOfDay, toMinutes } from "./format.js";
import { costLines, dataTable, defList, infoButton, rowTitle, tile } from "./ui.js";

const FIXED_CHARGE = ["Fixed charge", "Charged every day. Solar can't lower it."];
const LEFT_OUT = "Taxes and small fees are left out, so your bill can differ by a few dollars.";
const MONEY_COLUMNS = ["without_solar", "bought", "solar_credit", "net_cost", "savings"];

/** What History's money chart shows. filled: some of it is from PG&E's data. PG&E works out its baseline adjustment per month. */
export function moneyInfo(kind, filled) {
  const last =
    kind === "day" || kind === "week"
      ? ["Striped bar", "Estimated, because the connection was lost."]
      : ["Baseline adjustment", "A monthly PG&E credit, or a small charge when you send out more than you use. It is in the totals, not in the bars."];
  const pge = ["Gold or blue stripes", "Estimated from PG&E's data. Gold is without solar, blue is your cost."];
  return () => [
    el("p", { text: "The gap between the bars is what solar saved. Below zero is a credit." }),
    defList([["Your cost", "What you bought minus credits."], FIXED_CHARGE, last, ...(filled ? [pge] : [])]),
    el("p", { className: "muted", text: `These are estimates. ${LEFT_OUT}` }),
  ];
}

/** Dollars need a grid meter and the details of a PG&E plan. */
export const hasMoney = (data) => isNum(data.totals.net_cost);

/** History's money tiles. The server sends credits as positive amounts; the page shows them as minus. */
export function renderMoneyTotals(container, totals) {
  const tiles = [
    tile({ kind: "nosolar", iconNode: icon("tower"), label: "Without solar", value: fmtMoney(totals.without_solar) }),
    tile({
      kind: "cost",
      iconNode: icon("receipt"),
      label: "Your cost",
      value: fmtMoney(totals.net_cost),
      extra: costLines([
        ["Bought", fmtMoney(totals.bought)],
        ["Credits", fmtMoney(-totals.solar_credit)],
      ]),
    }),
    tile({
      kind: "fixed",
      iconNode: icon("calendar"),
      label: "Total cost",
      value: fmtMoney(totals.total_cost),
      extra: costLines([
        ["Fixed charge", fmtMoney(totals.fixed)],
        isNum(totals.baseline_credit) ? ["Baseline adjustment", fmtMoney(-totals.baseline_credit)] : null,
      ]),
    }),
    tile({ kind: "money", iconNode: icon("piggy"), label: "Saved", value: fmtMoney(totals.savings) }),
  ];
  container.className = `tiles tiles-${tiles.length}`;
  container.replaceChildren(...tiles);
}

/** The rows a tooltip adds below the money bars' own values. */
export function moneyTooltipRows(bucket) {
  const rows = [];
  if (isNum(bucket.bought)) rows.push({ label: "Bought", value: fmtMoney(bucket.bought) });
  if (bucket.solar_credit > 0) rows.push({ label: "Credits", value: fmtMoney(-bucket.solar_credit) });
  if (isNum(bucket.savings)) rows.push({ label: "Saved", value: fmtMoney(bucket.savings) });
  return rows;
}

export function renderMoneyTable(container, data, firstHeader) {
  const t = data.totals;
  const cells = (row) => MONEY_COLUMNS.map((k) => fmtMoney(k === "solar_credit" && isNum(row[k]) ? -row[k] : row[k]));
  const table = dataTable({
    head: [firstHeader, "Without solar", "Bought", "Credits", "Your cost", "Saved"],
    rows: data.buckets.map((b) => [rowTitle(b), ...cells(b)]),
    foot: ["Total", ...cells(t)],
  });
  const baseline = isNum(t.baseline_credit) ? " and the baseline adjustment" : "";
  const note = el("p", { className: "muted table-note", text: `Your cost leaves out the fixed charge${baseline}.` });
  container.replaceChildren(table, note);
}

function moneyHead(m) {
  return el("div", { className: "card-head" }, [
    el("h2", { className: "card-title money-title", id: "money-title" }, [icon("coins"), "Money"]),
    infoButton("Money", () => [
      defList([
        ["Saved today", "What solar took off your bill today, credits included."],
        ["Credits", "What PG&E gives you for solar you send out."],
        FIXED_CHARGE,
        ["True-up", "Once a year PG&E settles your solar account. Unused credit then expires, and some fees can't be paid with credit."],
      ]),
      el("p", { className: "muted", text: m.note }),
      el("p", { className: "muted", text: LEFT_OUT }),
    ]),
    el("span", { className: "estimate-tag", text: "Estimates" }),
  ]);
}

function savedItem(m) {
  return el("div", { className: "money-item" }, [
    el("p", { className: "m-label" }, [icon("piggy"), "Saved today"]),
    el("p", { className: "m-big", text: fmtMoney(m.saved_today) }),
    isNum(m.saved_today) ? null : el("p", { className: "m-sub", text: "No readings yet today" }),
  ]);
}

function priceItem(m, periods, nowTs) {
  const price = m.price_now;
  const isPeak = price.period === "peak";
  return el("div", { className: "money-item money-price" }, [
    el("p", { className: "m-label" }, [icon("clock"), "Price now"]),
    el("p", { className: "m-period" }, [
      el("span", { className: `period-dot ${isPeak ? "is-peak" : "is-off"}`, "aria-hidden": "true" }),
      el("span", { text: isPeak ? "Peak" : "Off-peak" }),
      el("span", { className: "m-until", text: `until ${fmtHourTs(price.until)}` }),
    ]),
    el("p", { className: "m-rate", text: `${fmtMoney(price.rate)} per kWh` }),
    priceStrip(periods, nowTs),
  ]);
}

/** Today's cost and what it is made of; null while it is unknown. */
function costItem(m) {
  if (!isNum(m.net_cost_today)) return null;
  return el("div", { className: "money-item" }, [
    el("p", { className: "m-label" }, [icon("receipt"), "Cost today"]),
    el("p", { className: "m-big", text: fmtMoney(m.net_cost_today + m.fixed_today) }),
    costLines([
      ["Bought", fmtMoney(m.bought_today)],
      m.earned_today ? ["Credits", fmtMoney(-m.earned_today)] : null,
      m.fixed_today ? ["Fixed charge", fmtMoney(m.fixed_today)] : null,
    ]),
  ]);
}

/** The days since the last bill that the logger did not record, or null. */
function missingDays(trueUp) {
  if (!trueUp.partial) return null;
  const from = fmtShortDay(new Date(trueUp.logger_from * 1000));
  if (!isNum(trueUp.since)) return `Missing days: all since ${from}`;
  const last = new Date(trueUp.since * 1000);
  last.setDate(last.getDate() - 1);
  const to = fmtShortDay(last);
  return from === to ? `Missing day: ${from}` : `Missing days: ${from} to ${to}`;
}

/** The balance so far; null without the last bill's. Fees still due get their own box: credit can't pay all of them. */
function trueUpItem(trueUp) {
  if (!trueUp) return null;
  const credit = trueUp.balance <= 0;
  const due = trueUp.estimated_due;
  const paidOut = trueUp.nsc_paid_out;
  const [monthName] = trueUp.month.split(" ");
  const expires = trueUp.balance < 0 && trueUp.credit_may_expire > 0;
  const missing = missingDays(trueUp);
  return el("div", { className: "money-item" }, [
    el("p", { className: "m-label" }, [icon("calendar"), "True-up balance"]),
    el("p", { className: "m-big" }, [
      fmtMoney(Math.abs(trueUp.balance)),
      el("span", { className: `pill pill-${credit ? "good" : "serious"}` }, [icon(credit ? "check" : "exclaim"), credit ? "Credit" : "Owed"]),
    ]),
    el("p", { className: "m-sub", text: `${expires ? "Unused credit expires" : "Settles"} ${trueUp.month}` }),
    missing ? el("p", { className: "m-sub", text: missing }) : null,
    paidOut > 0 ? el("p", { className: "m-sub", text: `PG&E pays ${fmtMoney(paidOut)} for extra power` }) : null,
    due > 0
      ? el("div", { className: "m-due" }, [
          el("span", { className: "m-due-icon", "aria-hidden": "true" }, [icon("receipt")]),
          el("div", {}, [
            el("p", { text: `Due in ${monthName}` }),
            el("p", { className: "m-due-amount", text: fmtMoney(due) }),
          ]),
        ])
      : null,
  ]);
}

/** Home's money card. With "Cost today" the price goes last, on a row of its own under the three amounts. */
export function renderMoney(m, nowTs) {
  const box = $("money");
  if (!m) {
    box.hidden = true;
    box.replaceChildren();
    return;
  }
  box.hidden = false;
  const periods = m.periods_today;
  const cost = costItem(m);
  const price = priceItem(m, periods, nowTs);
  const balance = trueUpItem(m.true_up);
  const items = (cost ? [savedItem(m), cost, balance, price] : [savedItem(m), price, balance]).filter(Boolean);
  box.replaceChildren(
    moneyHead(m),
    el("div", { className: `money-grid money-grid-${items.length}${cost ? " money-grid-cost" : ""}` }, items),
    ...m.caveats.map((text) => el("p", { className: "muted table-note", text }))
  );
}

/** This close to an end of the strip, "Now" is aligned with it instead of centered. */
const NOW_LABEL_EDGE_PCT = 7;

function priceStrip(periods, nowTs) {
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
  const peak = periods.find((p) => p.period === "peak");
  const key = el("p", { className: "strip-key legend-item" }, [
    el("span", { className: "sw sw-peak", "aria-hidden": "true" }),
    `Peak ${hourRange(toMinutes(peak.start), toMinutes(peak.end))}`,
  ]);
  return el("div", { className: "strip-wrap" }, [el("div", { className: "strip-box" }, [strip, marker]), key]);
}
