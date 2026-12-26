/** Home's live numbers: they show only while a reading is fresh, and is newer than the stored one. */

import assert from "node:assert/strict";
import { beforeEach, mock, test } from "node:test";
import { $, failAll, request, requested, settle } from "./page.mjs";
import * as home from "../../solar_monitor/static/js/home.js";
import * as live from "../../solar_monitor/static/js/live.js";
import { state } from "../../solar_monitor/static/js/state.js";

const NOON = new Date(2026, 11, 24, 12).getTime();
const POWER = { solar_kw: 3, home_kw: 1, grid_kw: 2, grid_direction: "exporting", state: "producing", message: "", home_below_zero: false };
/** The PVS's clock, which only goes forward from one test to the next. */
let ts = NOON / 1000;

const statusLine = () => $("status-line").textContent;

async function answer(fields) {
  request("/api/live").answer({ ok: true, ts, ...POWER, ...fields });
  await settle();
}

mock.timers.enable({ apis: ["setInterval", "Date"], now: NOON });
live.init(home.showLive);
live.setAvailable(true);

beforeEach(async () => {
  await failAll();
  ts += 60;
  state.view = "home";
  state.now = { ...POWER, now: ts, last_update: ts - 30, reading_ts: ts - 30, has_consumption: true, home_alert: null, pge_check: null, today: null };
  live.sync();
  mock.timers.tick(5000);
});

test("a live reading takes the place of an older stored one", async () => {
  await answer({ grid_direction: "importing" });
  assert.equal(statusLine(), "Using solar and gridLive");
  state.now.reading_ts = ts;
  home.showLive();
  assert.match(statusLine(), /^Making more than you useUpdated/);
});

test("a reading that nothing newer follows for 20 seconds no longer shows as live", async () => {
  await answer();
  mock.timers.tick(15_000);
  assert.match(statusLine(), /Live$/);
  assert.deepEqual(requested(), ["/api/live"]);
  mock.timers.tick(5000);
  assert.match(statusLine(), /Updated/);
});

for (const [name, fail] of [["did not work", () => request("/api/live").fail()], ["has no reading", () => request("/api/live").answer({ ok: false })]]) {
  test(`an answer that ${name} ends the live numbers, and an older reading does not bring them back`, async () => {
    await answer();
    mock.timers.tick(5000);
    fail();
    await settle();
    assert.match(statusLine(), /Updated/);
    mock.timers.tick(5000);
    await answer({ ts: ts - 1 });
    assert.match(statusLine(), /Updated/);
  });
}

test("the page asks only while Home is on screen", async () => {
  await answer();
  state.view = "history";
  live.sync();
  mock.timers.tick(60_000);
  assert.deepEqual(requested(), []);
});

test("while home use reads below zero no direction is named, and the warning says so", async () => {
  await answer({ home_kw: -0.5, home_below_zero: true });
  assert.equal(statusLine(), "Panels are making powerLive");
  assert.match($("home-health").textContent, /Home use below zero.*0\.50 kW right now/);
});
