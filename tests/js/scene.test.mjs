/** Home's picture: new numbers don't draw the landscape again, its flows go on at a new speed, and all of it comes to rest. */

import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { $ } from "./page.mjs";
import { drawScene } from "../../solar_monitor/static/js/scene.js";
import { momentOf } from "../../solar_monitor/static/js/scene/moment.js";

const NOON = new Date(2026, 5, 21, 13).getTime() / 1000;
const NOW = { now: NOON, state: "producing", message: "", has_consumption: true, solar_kw: 4, home_kw: 1, grid_kw: 3, grid_direction: "exporting", today: { production: 12.5 } };
const panels = (status) => ({ state: "producing", panels: ["b", "a"].map((sn, i) => ({ sn, number: 2 - i, status: i ? "green" : status, today_kwh: 1 })) });

function draw(fields = {}, data = panels("green")) {
  const now = { ...NOW, ...fields };
  drawScene($("holder"), $("readout"), now, momentOf(now, [], 17), data);
  const [arts, ways] = $("holder").children[0].children;
  return { arts: arts.children, art: arts.children.at(-1), ways: ways.children, label: $("holder").children[0].getAttribute("aria-label"), numbers: $("readout").textContent };
}

/** The outlines of failing panels. */
const edges = (node) => [...(node.getAttribute("stroke") === "var(--critical)" ? [node] : []), ...node.children.flatMap(edges)];

test("new numbers keep the landscape and the flows, which only change their speed", () => {
  const first = draw();
  const drop = first.ways[1].children[0];
  const next = draw({ solar_kw: 4.1, grid_kw: 3.1 });
  assert.equal(next.art, first.art);
  assert.equal(next.ways[1].children[0], drop);
  assert.equal(next.numbers, "Making4.10kWUsing1.00kWSending3.10kW");
  assert.match(next.label, /sending 3.10 kilowatts to the grid/);
});

test("another direction turns the flow around in the same landscape", () => {
  const { art, ways: [solar, grid] } = draw();
  const next = draw({ grid_direction: "importing" });
  assert.equal(next.art, art);
  assert.equal(next.ways[0], solar);
  assert.notEqual(next.ways[1], grid);
});

test("clouds and a failing panel, in the order of the panels, draw the landscape again", () => {
  const { art } = draw();
  assert.notEqual(draw({ solar_kw: 0.3 }).art, art);
  assert.equal(edges(draw({}, panels("red")).art).length, 1);
});

test("another landscape fades in, but not over one with another layout", () => {
  draw({ has_consumption: false });
  assert.equal(draw().arts.length, 1);
  assert.equal(draw({ solar_kw: 0.3 }).arts.length, 2);
});

test("at night it says what was made today, and nothing flows from the panels", () => {
  const { ways, numbers } = draw({ now: NOON + 9 * 3600, state: "resting", solar_kw: 0.02, grid_direction: "importing" });
  assert.equal(ways.length, 1);
  assert.match(numbers, /^Made today12.50kWh/);
});

test("without a meter there is no grid, and without a connection no numbers", () => {
  assert.equal(draw({ has_consumption: false }).numbers, "Making4.00kW");
  const { ways, label } = draw({ state: "offline" });
  assert.equal(ways.length, 0);
  assert.equal($("readout").hidden, true);
  assert.equal(label, "No connection to the solar system. No live numbers.");
});

test("a touch sets the picture in motion for a while, and a window over it stops it", () => {
  const frames = [];
  let time = performance.now();
  const glide = () => {
    while (frames.length) frames.shift()((time += 16));
  };
  mock.timers.enable({ apis: ["setTimeout"] });
  mock.method(globalThis, "requestAnimationFrame", (draw) => frames.push(draw));
  draw();
  const picture = $("holder").children[0];
  const touch = () => picture.dispatchEvent(new Event("pointerenter"));
  const cloud = { currentTime: 0, playbackRate: 1, effect: { getTiming: () => ({ iterations: Infinity }) }, play: () => (cloud.runs = true), pause: () => (cloud.runs = false) };
  picture.getAnimations = () => [cloud];

  touch();
  assert.equal(cloud.runs, false);
  glide();
  assert.equal(cloud.runs, true);
  assert.ok(Math.abs(cloud.currentTime - 1500) < 60, `${cloud.currentTime} ms at half the pace on average`);

  mock.timers.tick(13_000);
  assert.equal(cloud.runs, false);
  glide();
  assert.equal(cloud.runs, false);
  assert.ok(Math.abs(cloud.currentTime - 3000) < 120, `${cloud.currentTime} ms with the way to rest`);

  touch();
  glide();
  mock.method(document, "querySelector", () => picture);
  document.dispatchEvent(new Event("toggle"));
  assert.equal(cloud.runs, false);
  touch();
  assert.equal(frames.length, 0);
});
