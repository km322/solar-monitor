/** Loading the three screens: only the newest load may show its answer, or say that it failed. */

import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { $, failAll, request, settle } from "./page.mjs";
import { isoDate, midDate } from "../../solar_monitor/static/js/format.js";
import * as history from "../../solar_monitor/static/js/history.js";
import * as home from "../../solar_monitor/static/js/home.js";
import * as panels from "../../solar_monitor/static/js/panels.js";
import * as replay from "../../solar_monitor/static/js/replay.js";
import { state } from "../../solar_monitor/static/js/state.js";

const NOW = new Date(2026, 11, 24, 12).getTime() / 1000;
const TOTALS = { production: 10, consumption: 8, net_cost: null };
const nowAnswer = (fields) => ({
  now: NOW, state: "producing", message: "", site_name: "Home", last_update: NOW, reading_ts: NOW, has_consumption: true, solar_kw: 3, home_kw: 1, grid_kw: -2,
  grid_direction: "exporting", home_below_zero: false, home_alert: null, card: null, pge_check: null, today: TOTALS, money: null, lifetime_production: 100, ...fields,
});
const OFFLINE = { state: "offline", last_update: NOW - 3600 };
const historyAnswer = (range, title) => ({
  range, title, anchor: "2026-12-24", prev: null, next: null, has_consumption: true, totals: TOTALS, buckets: [], scale: { max_kwh: 5, max_usd: null, min_usd: null },
});
const panelsAnswer = (fields) => ({ state: "producing", now: NOW, last_site_update: NOW, total_power_w: 0, today_kwh: 0, panels: [], counts: {}, scale: {}, ...fields });
const DAY = { date: "2026-12-24", title: "Thursday, Dec 24", first: "2026-12-24", prev: null, next: null, panels: [], frames: [], scale: {} };

/** Take the requests a screen sends; answer(now) answers all of them. */
function sent(url, body) {
  const [data, now] = [url, "/api/now"].map(request);
  const roof = url === "/api/panels" ? request("/api/roof") : null;
  return {
    answer(fields) {
      data.answer(body);
      now.answer(nowAnswer(fields));
      roof?.answer({ layout: null });
    },
    fail: () => data.fail(),
  };
}

const sentHome = () => {
  const home = sent("/api/history?range=day", historyAnswer("day", "Today"));
  const panels = request("/api/panels");
  return { ...home, answer: (fields) => (home.answer(fields), panels.answer(panelsAnswer())) };
};

panels.init();

beforeEach(async () => {
  await failAll();
  state.view = "home";
  $("banner").hidden = true;
});

test("Home keeps the newest answer when an older one comes after it", async () => {
  const loads = [home.load()];
  const older = sentHome();
  loads.push(home.load());
  sentHome().answer({ solar_kw: 4 });
  await settle();
  older.answer({ solar_kw: 1 });
  await Promise.all(loads);
  assert.equal(state.now.solar_kw, 4);
});

test("Home dims only until its first numbers are there", async () => {
  state.todayChart = null;
  const loads = [home.load(), home.load()];
  const [first, second] = [sentHome(), sentHome()];
  assert.equal($("view-home").getAttribute("aria-busy"), "true");
  first.fail();
  await settle();
  assert.equal($("view-home").getAttribute("aria-busy"), "true");
  second.answer();
  await Promise.all(loads);
  assert.equal($("view-home").getAttribute("aria-busy"), null);
});

test("a late answer for one screen leaves the banner of the next one alone", async () => {
  state.range = "week";
  const old = history.load();
  const late = sent("/api/history?range=week", historyAnswer("week", "This week"));
  const next = home.load();
  sentHome().answer();
  await next;
  late.answer(OFFLINE);
  await old;
  assert.ok($("banner").hidden, $("banner").textContent);
});

test("a late error is dropped, the newest one is reported", async () => {
  const old = home.load();
  const late = sentHome();
  const next = panels.load();
  const newest = sent("/api/panels", panelsAnswer());
  late.fail();
  await old;
  newest.fail();
  await assert.rejects(next, /Failed to fetch/);
});

test("a load that gets no answer for half a minute fails, so that the page can say so", async (t) => {
  const limit = new AbortController();
  const timeout = t.mock.method(AbortSignal, "timeout", () => limit.signal);
  const load = home.load();
  assert.deepEqual(timeout.mock.calls[0].arguments, [30_000]);
  limit.abort(new DOMException("too late", "TimeoutError"));
  await assert.rejects(load, /too late/);
});

test("the panels' answer puts no banner over a replay that opened meanwhile", async () => {
  const load = panels.load();
  const late = sent("/api/panels", panelsAnswer({ state: "offline", last_site_update: NOW - 3600 }));
  const opened = replay.load();
  sent("/api/timelapse", DAY).answer();
  await opened;
  late.answer(OFFLINE);
  await load;
  assert.ok($("banner").hidden, $("banner").textContent);
});

test("History shows PG&E's grid use from before the logger, and says what is missing", async () => {
  Object.assign(state, { view: "history", range: "day" });
  const start = new Date(2025, 5, 1).getTime() / 1000;
  const bucket = (i) => ({ label: `${i} AM`, start: start + i * 3600, end: start + (i + 1) * 3600, has_data: false, estimated: false, complete: false, production: null, consumption: null, net: null });
  const older = { until: new Date(2026, 10, 10, 9).getTime() / 1000, net: [1.5, -2], total: -0.5, max_kwh: 6, min_kwh: -7 };
  const none = { production: null, consumption: null, net: null };
  for (const [fields, note] of [[{ older }, /^Until Nov 10, 2026 there is only grid use/], [{}, /^$/]]) {
    const load = history.load();
    sent("/api/history?range=day", { ...historyAnswer("day", "Sunday, Jun 1"), totals: none, buckets: [bucket(0), bucket(1)], ...fields }).answer();
    await load;
    assert.match($("hist-older").textContent, note);
    assert.equal($("hist-older").hidden, !fields.older);
    assert.equal(/To grid0\.50/.test($("hist-tiles").textContent), Boolean(fields.older));
    assert.equal(/1\.50 bought.*2\.00 sent/.test($("hist-table").textContent), Boolean(fields.older));
  }
});

test("Lifetime starts with PG&E's first month in kWh, and with the readings in dollars", async () => {
  Object.assign(state, { view: "history", range: "lifetime", histMode: "energy" });
  const year = { label: "2024", start: new Date(2024, 0, 1).getTime() / 1000, end: new Date(2025, 0, 1).getTime() / 1000, has_data: false, production: null, consumption: null, net: null, net_cost: 1 };
  const older = { until: new Date(2026, 10, 10).getTime() / 1000, net: [1], total: 1, max_kwh: 1, min_kwh: 0 };
  const answer = { ...historyAnswer("lifetime", ""), totals: { ...TOTALS, net_cost: 1 }, buckets: [year], older };
  const load = history.load();
  sent("/api/history?range=lifetime", answer).answer();
  await settle();
  const january = { ...year, end: new Date(2024, 1, 1).getTime() / 1000 };
  request(`/api/history?range=year&date=${isoDate(midDate(year))}`).answer({ ...answer, range: "year", buckets: [january] });
  await load;
  assert.equal($("hist-title").textContent, "Since Jan 2024");
  state.histMode = "money";
  history.redraw();
  assert.equal($("hist-title").textContent, "Since Nov 2026");
  state.histMode = "energy";
});
