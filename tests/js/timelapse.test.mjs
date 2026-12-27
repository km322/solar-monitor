/** The steps of a replayed day: its clock, its totals, the curve and the hours below it. */

import assert from "node:assert/strict";
import { test } from "node:test";
import { daySteps, hourMarks, powerCurve, stepAt, strongestStep } from "../../solar_monitor/static/js/timelapse.js";

const at = (hour, minute = 0) => new Date(2026, 11, 24, hour, minute).getTime() / 1000;
const frame = (t, power_w, energy_kwh) => ({ t, power_w, energy_kwh });
const panels = [{ sn: "A", number: 1 }, { sn: "B", number: 2 }];
const outage = daySteps({
  panels,
  frames: [frame(at(9), [100, null], [null, null]), frame(at(9, 5), [200, 50], [0.5, 1]), frame(at(9, 20), [0, 0], [0.75, 1])],
});
const dayOf = (from, to) => daySteps({ panels, frames: [frame(from, [1, 1], [1, 1]), frame(to, [1, 1], [1, 1])] });

test("an outage keeps its place on the clock, without readings", () => {
  assert.deepEqual(outage.map((step) => step.t), [0, 1, 2, 3, 4].map((i) => at(9, 5 * i)));
  assert.deepEqual(outage[2], { t: at(9, 10), panels, power_w: null, energy_kwh: null });
});

test("a single step without readings repeats the one before, as with a reading every 10 minutes", () => {
  const steps = daySteps({ panels, frames: [frame(at(9), [100, null], [0.5, null]), frame(at(9, 10), [200, 50], [0.75, 1])] });
  assert.equal(steps.length, 3);
  assert.deepEqual(steps[1], { ...steps[0], t: at(9, 5) });
});

test("a step has every panel's own values, by the order of the panels", () => {
  assert.deepEqual(outage[1].panels, [{ sn: "A", number: 1, power_w: 200, today_kwh: 0.5 }, { sn: "B", number: 2, power_w: 50, today_kwh: 1 }]);
});

test("the totals add up the panels that are known, and are not known without any", () => {
  assert.deepEqual(outage.map((step) => [step.power_w, step.energy_kwh]), [[100, null], [250, 1.5], [null, null], [null, null], [0, 1.75]]);
});

test("a moment is found by its time, else it is the last one", () => {
  assert.equal(stepAt(outage, at(9, 15)), outage[3]);
  assert.equal(stepAt(outage, undefined), undefined);
  assert.equal(stepAt(outage, at(9, 25)), undefined);
});

test("a day without readings has no steps", () => {
  assert.deepEqual(daySteps({ panels, frames: [] }), []);
});

test("the curve is interrupted by an outage and goes to the top at full power", () => {
  assert.deepEqual(powerCurve(outage, 500), {
    line: "M0.00,80.00L0.00,80.00L25.00,50.00M100.00,100.00L100.00,100.00",
    area: "M0.00,100L0.00,80.00L25.00,50.00L25.00,100ZM100.00,100L100.00,100.00L100.00,100Z",
  });
  assert.equal(powerCurve(outage.slice(1, 2), 250).line, "M0.00,0.00L0.00,0.00");
});

test("the hours below the curve are as many as fit, at their place in the day", () => {
  const hours = (steps) => hourMarks(steps).map((mark) => new Date(mark.t * 1000).getHours());
  assert.deepEqual(hours(dayOf(at(7, 10), at(17))), [9, 12, 15]);
  assert.deepEqual(hours(dayOf(at(7, 10), at(9, 30))), [8, 9]);
  assert.deepEqual(hours(dayOf(at(5, 45), at(19, 55))), [6, 9, 12, 15, 18]);
  assert.deepEqual(hours(dayOf(at(5), at(21))), [6, 12, 18]);
  assert.deepEqual(hourMarks(dayOf(at(8), at(16))), [{ t: at(9), at: 12.5 }, { t: at(12), at: 50 }, { t: at(15), at: 87.5 }]);
});

test("the strongest step is the one with the most power, also next to missing readings", () => {
  const steps = [null, 40, 90, 60, null].map((power_w) => ({ power_w }));
  assert.equal(strongestStep(steps), steps[2]);
});
