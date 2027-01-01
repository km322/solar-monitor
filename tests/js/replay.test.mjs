/** The replay's controls: the day it opens on, its gliding clock, and answers that come late. */

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { $, fire, nextFrame, page, settled } from "./roof_page.mjs";
import * as replay from "../../solar_monitor/static/js/replay.js";
import { state } from "../../solar_monitor/static/js/state.js";

const TODAY = "2026-12-24";
const YESTERDAY = "2026-12-23";
const start = new Date(2026, 11, 24, 9).getTime() / 1000;
const slider = $("replay-slider");

/** A day with a reading every 5 minutes from 9 AM. */
const day = (date, count) => ({
  date,
  title: date,
  first: YESTERDAY,
  prev: date === TODAY ? YESTERDAY : null,
  next: date === TODAY ? null : TODAY,
  scale: { power_w_max: null, today_kwh_max: null },
  panels: [{ sn: "A", number: 1 }],
  frames: Array.from({ length: count }, (_, i) => ({ t: start + 300 * i, power_w: [100 + i], energy_kwh: [i] })),
});
const serve = (days) => (page.answer = (url) => (url === "/api/now" ? {} : days[new URL(url, "http://page").searchParams.get("date") ?? TODAY]));
const click = async (id) => {
  fire($(id), "click");
  await settled();
};

/** The panels that were drawn last, and the power of the first one on each step that was painted. */
let drawn = [];
let painted = [];
replay.init((panels) => {
  drawn = panels;
  return ([panel]) => painted.push(panel.power_w);
}, () => {});

beforeEach(() => {
  painted = [];
});

afterEach(() => {
  if (replay.isOpen()) fire($("replay-close"), "click");
});

test("it opens on today, at the last reading", async () => {
  serve({ [TODAY]: day(TODAY, 5) });
  await click("replay-open");
  assert.deepEqual([$("replay-date").value, slider.value, painted, $("replay-power").textContent], [TODAY, 4, [104], "104 W"]);
});

test("a day that was kept before the numbers changed has the new ones", async (t) => {
  t.after(() => (state.panels = null));
  state.panels = { panels: [{ sn: "A", number: 7 }] };
  serve({ [TODAY]: { ...day(TODAY, 1), panels: [{ sn: "A", number: 1 }, { sn: "B", number: 2 }] } });
  await click("replay-open");
  assert.deepEqual(drawn, [{ sn: "A", number: 7 }, { sn: "B", number: 2 }]);
});

test("it opens at the strongest moment, or at the end for energy, and plays from the start", async () => {
  const sunny = day(TODAY, 5);
  sunny.frames.forEach((frame, i) => (frame.power_w = [[0, 200, 300, 100, 0][i]]));
  serve({ [TODAY]: sunny });
  await click("replay-open");
  assert.equal(slider.value, 2);
  fire($("replay-play"), "click");
  assert.equal(slider.value, 0);
  fire($("replay-close"), "click");
  state.metric = "today";
  await click("replay-open");
  state.metric = "power";
  assert.equal(slider.value, 4);
});

test("before today's first reading it opens on the last day that has some", async () => {
  serve({ [TODAY]: day(TODAY, 0), [YESTERDAY]: day(YESTERDAY, 3) });
  await click("replay-open");
  assert.equal($("replay-date").value, YESTERDAY);
});

test("it opens on today again after an earlier try on another day failed", async (t) => {
  t.mock.method(console, "error", () => {});
  serve({ [TODAY]: day(TODAY, 0), [YESTERDAY]: { status: 503 } });
  await click("replay-open");
  assert.equal(replay.isOpen(), false);
  serve({ [TODAY]: day(TODAY, 5), [YESTERDAY]: day(YESTERDAY, 3) });
  await click("replay-open");
  assert.equal($("replay-date").value, TODAY);
});

test("while it plays the knob glides on every frame, the panels change on every step, and it stops at the end", async () => {
  serve({ [TODAY]: day(TODAY, 5) });
  await click("replay-open");
  painted = [];
  fire($("replay-play"), "click");
  const positions = [];
  for (let frame = 0; frame < 20 && $("replay-play").attributes["aria-label"] === "Pause"; frame++) {
    nextFrame(35);
    positions.push(slider.value);
  }
  assert.deepEqual(positions, Array.from({ length: 16 }, (_, i) => (i + 1) / 4));
  assert.deepEqual(painted, [100, 101, 102, 103, 104, 104]);
});

test("a pause goes back to a whole step, and playing goes on from there", async () => {
  serve({ [TODAY]: day(TODAY, 5) });
  await click("replay-open");
  fire($("replay-play"), "click");
  nextFrame(140 * 1.25);
  assert.deepEqual([slider.value, slider.step], [1.25, "any"]);
  fire($("replay-play"), "click");
  assert.deepEqual([slider.value, slider.step], [1, "1"]);
  fire($("replay-play"), "click");
  nextFrame(70);
  assert.equal(slider.value, 1.5);
});

test("a new answer for the same day keeps the moment and goes on playing", async () => {
  serve({ [TODAY]: day(TODAY, 5) });
  await click("replay-open");
  fire($("replay-play"), "click");
  nextFrame(140);
  serve({ [TODAY]: day(TODAY, 6) });
  await replay.load();
  assert.equal(slider.value, 1);
  nextFrame(140);
  assert.equal(slider.value, 2);
});

test("a late answer for a day that is no longer wanted changes nothing", async () => {
  serve({ [TODAY]: day(TODAY, 5) });
  await click("replay-open");
  let send;
  page.answer = (url) => (url === "/api/now" ? {} : new Promise((resolve) => (send = resolve)));
  await click("replay-prev");
  fire($("replay-close"), "click");
  send(day(YESTERDAY, 3));
  await settled();
  assert.equal(replay.isOpen(), false);
});
