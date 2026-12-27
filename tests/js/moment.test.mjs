/** What Home's picture shows at a moment: the sun, the clouds that the solar power tells of, the moon and the season. */

import assert from "node:assert/strict";
import { test } from "node:test";
import { momentOf, moonAt, sunAt } from "../../solar_monitor/static/js/scene/moment.js";

process.env.TZ = "America/Los_Angeles";

const PANELS = 17;
const at = (text) => new Date(text).getTime() / 1000;
const near = (actual, expected, off) => assert.ok(Math.abs(actual - expected) <= off, `${actual} is not near ${expected}`);
const moment = (time, fields = {}, hours = [], panels = PANELS) => momentOf({ now: at(time), state: "producing", solar_kw: 1, home_kw: 1, ...fields }, hours, panels);
const hour = (time, production, fields) => ({ start: at(time), end: at(time) + 3600, production, has_data: true, filled: null, ...fields });

test("the sun rises, stands high at noon and sets, by summer time too", () => {
  near(sunAt(at("2026-12-26T12:00")).height, 29.6, 0.3);
  near(sunAt(at("2026-06-21T13:00")).height, 76.4, 0.3);
  near(sunAt(at("2026-03-20T07:00")).height, 0, 1);
  near(sunAt(at("2026-03-20T07:00")).x, 0.2, 0.01);
  near(sunAt(at("2026-03-20T19:00")).x, 0.76, 0.01);
});

test("a browser in another time zone shows the home's day to the hour, also when the clocks change", () => {
  for (const [day, noon] of [["2026-12-26", 12], ["2026-03-08", 11], ["2026-11-01", 12]]) {
    const midnight = at(`${day}T00:00`);
    const seen = ["America/Los_Angeles", "America/New_York", "Asia/Tokyo"].map((zone) => {
      process.env.TZ = zone;
      return sunAt(midnight + noon * 3600, midnight);
    });
    process.env.TZ = "America/Los_Angeles";
    for (const { height } of seen) near(height, seen[0].height, 8);
    assert.ok(seen[0].height > 29);
  }
});

test("thick clouds in the afternoon are clouds, not evening", () => {
  for (const [kw, clouds, look] of [[0.05, 1, "cloudy"], [0.25, 1, "cloudy"], [0.8, 0.5, "partly"], [2, 0, "sunny"]]) {
    const { clouds: shown, look: word } = moment("2026-12-26T14:30", { solar_kw: kw });
    assert.deepEqual([shown, word], [clouds, look], `${kw} kW`);
  }
  assert.equal(moment("2026-12-26T14:30", { state: "resting", solar_kw: 0 }).look, "cloudy");
});

test("the day goes from sunrise to night", () => {
  const looks = ["06:30", "07:30", "16:30", "17:00", "18:30", "03:00"].map((time) => moment(`2026-12-26T${time}`, { state: "resting", solar_kw: 0 }).look);
  assert.deepEqual(looks, ["night", "sunrise", "sunset", "sunset", "night", "night"]);
});

test("without evidence the sky is fair", () => {
  assert.equal(moment("2026-12-26T14:30", { solar_kw: 0.1 }, [], 0).clouds, 0.25);
  assert.equal(moment("2026-12-26T14:30", { solar_kw: null }).clouds, 0.25);
  assert.equal(moment("2026-12-26T14:30", { state: "resting", solar_kw: null }).clouds, 0.25);
  assert.equal(moment("2026-12-26T08:00", { solar_kw: 0 }).clouds, 0.25);
});

test("in the evening the clouds of the last measured hour stay, thinner at night", () => {
  const hours = [hour("2026-12-26T00:00", 0), hour("2026-12-26T12:00", 2.6), hour("2026-12-26T13:00", 0.1), hour("2026-12-26T14:00", 2.4, { filled: { production: 2.4 } }), hour("2026-12-26T19:00", null, { has_data: false })];
  assert.equal(moment("2026-12-26T16:30", { solar_kw: 0.05 }, hours).look, "cloudy");
  assert.equal(moment("2026-12-26T18:30", { solar_kw: 0 }, hours).clouds, 0.5);
});

test("nothing in the picture changes during the night, or within ten minutes of a day", () => {
  assert.deepEqual(moment("2026-12-26T23:00"), moment("2026-12-26T23:40"));
  assert.deepEqual(moment("2026-12-26T11:58", { solar_kw: 3 }), moment("2026-12-26T12:03", { solar_kw: 3.02 }));
});

test("the moon and the seasons follow the date", () => {
  near(moonAt(at("2026-12-23T17:30")), 0.5, 0.034);
  near(moonAt(at("2026-12-16T21:00")), 0.25, 0.034);
  assert.deepEqual(["2026-01-15", "2026-04-15", "2026-07-15", "2026-10-15", "2026-12-15"].map((day) => moment(`${day}T12:00`).season), ["winter", "spring", "summer", "autumn", "winter"]);
});

test("more power glints more, and more lamps are on in a home that uses a lot", () => {
  assert.deepEqual([0.1, 1, 2, 5].map((kw) => moment("2026-06-21T13:00", { solar_kw: kw }).glint), [0, 1, 2, 3]);
  assert.deepEqual([0.4, 1, 3].map((kw) => moment("2026-12-26T20:00", { home_kw: kw }).lit), [1, 2, 3]);
});

test("without readings the picture is the same at any hour", () => {
  assert.deepEqual(moment("2026-12-26T02:00", { state: "offline" }), moment("2026-12-26T12:00", { state: "offline" }));
  assert.equal(moment("2026-12-26T12:00", { state: "waiting" }).look, "waiting");
});
