/** History's charts, with their legends and tables: a month by its weeks, and what the marks for estimates say. */

import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { $ } from "./page.mjs";
import * as history from "../../solar_monitor/static/js/history.js";
import { state } from "../../solar_monitor/static/js/state.js";

const PHONE_CHART = { clientWidth: 304, clientHeight: 250 };
const WEEKS = [[1, 5], [6, 12], [13, 19], [20, 26], [27, 31]];
const seconds = (day) => new Date(2026, 11, day).getTime() / 1000;

const bucket = (label, first, last, fields) => ({
  label, start: seconds(first), end: seconds(last + 1), has_data: true, complete: true, estimated: false, filled: null, production: 100, consumption: 80, net: -20,
  without_solar: 30, net_cost: -5, bought: 10, solar_credit: -15, savings: 35, money_estimated: false, money_filled: null, ...fields,
});
const month = (fields = {}) => WEEKS.map(([first, last]) => bucket(`${first}-${last}`, first, last, fields[first]));
const week = (fields = {}) => ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((label, i) => bucket(label, 6 + i, 6 + i, fields[6 + i]));

function show(range, buckets, histMode = "energy") {
  const totals = { production: 500, consumption: 400, to_grid: 200, from_grid: 100, self_powered_pct: 60, net_cost: -25, without_solar: 150, savings: 175 };
  Object.assign(state, { range, histMode, history: { range, title: "", anchor: "2026-12-10", has_consumption: true, totals, buckets, scale: { max_kwh: 200, max_usd: 40, min_usd: -10 } } });
  history.redraw();
}

/** The nodes in the chart of which an attribute has this text. */
function drawn(attribute, text, node = $("hist-chart")) {
  const isIt = node.getAttribute(attribute)?.includes(text);
  return [...(isIt ? [node] : []), ...node.children.flatMap((child) => drawn(attribute, text, child))];
}

const xLabels = () => drawn("text-anchor", "middle").map((node) => node.textContent);

beforeEach(() => {
  Object.assign($("hist-chart"), PHONE_CHART);
  Object.assign(state, { view: "history", now: { now: seconds(24) + 43200, state: "producing", last_update: seconds(24) + 43200 } });
});

test("a month shows its weeks, with solar and home side by side on a phone", () => {
  show("month", month());
  assert.equal($("hist-chart-title").textContent, "Energy by week");
  assert.equal($("hist-legend").textContent, "SolarHome use");
  assert.equal(drawn("class", "bar-solar").length, WEEKS.length);
  assert.equal(drawn("class", "bar-home").length, WEEKS.length);
  assert.deepEqual(xLabels(), ["1", "6", "13", "20", "27"]);
  assert.match($("hist-table").textContent, /^Week.*Dec 6-12100/);
  assert.equal(drawn("aria-label", "Dec 20-26: Solar 100").length, 1);
});

test("a week and a day keep their dates in a browser far west or east of the home", () => {
  for (const hours of [-11, 17]) {
    const seenFromThere = (b) => ({ ...b, start: b.start + hours * 3600, end: b.end + hours * 3600 });
    show("month", month().map(seenFromThere));
    assert.match($("hist-table").textContent, /Dec 1-5/);
    show("week", week().map(seenFromThere));
    assert.match($("hist-table").textContent, /Sunday, Dec 6100.*Saturday, Dec 12100/);
    assert.equal(drawn("aria-label", "Sunday, Dec 6: Solar 100").length, 1);
  }
});

test("a week cut short by a lost connection says on which day", () => {
  Object.assign(state.now, { state: "offline", last_update: seconds(23) + 43200 });
  show("month", month());
  assert.equal(drawn("aria-label", "So far, as of Dec 23, 12:00 PM").length, 1);
});

test("a month's dollars are by week too", () => {
  show("month", month(), "money");
  assert.equal($("hist-chart-title").textContent, "Cost by week");
  assert.equal($("hist-legend").textContent, "Without solarYour cost");
  assert.equal(drawn("class", "bar-nosolar").length, WEEKS.length);
  assert.equal(drawn("class", "bar-cost").length, WEEKS.length);
});

test("PG&E's estimates have their own colors, and a month only notes the others", () => {
  const estimates = { 6: { estimated: true }, 13: { filled: { production: 20, consumption: 0, net: -20 } } };
  show("month", month(estimates));
  assert.equal(drawn("style", "fill:url").length, 1);
  assert.equal(drawn("class", "bar-filled-1").length, 1);
  assert.equal($("hist-legend").textContent, "SolarHome usePG&E estimate");
  assert.match($("hist-table").textContent, /Dec 6-12 \(estimated\).*Dec 13-19 \(estimated\)/);
  assert.equal(drawn("aria-label", "With estimates from PG&E's data").length, 1);

  show("week", week({ 6: { estimated: true }, 8: { filled: { production: 20, consumption: 0, net: -20 } } }));
  assert.equal(drawn("style", "fill:url").length, 3);
  assert.equal($("hist-legend").textContent, "SolarHome useEstimatedPG&E estimate");
});

test("only a day of a week can have a low-solar mark", () => {
  show("month", month({ 6: { production: 10 } }));
  assert.equal(drawn("class", "low-mark").length, 0);
  show("week", week({ 6: { production: 10 } }));
  assert.equal(drawn("class", "low-mark").length, 1);
});
