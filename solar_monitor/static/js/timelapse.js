/** One day of panel readings (/api/timelapse) as the steps of a clock. Pure, so the tests in tests/js can import it. */

import { isNum } from "./format.js";

/** Seconds from one step of the clock to the next. */
export const STEP = 300;
/** The most hours named below the curve. */
const MAX_MARKS = 5;

/** The sum of the known values, null when none is known. */
function total(values) {
  const known = values.filter(isNum);
  return known.length ? known.reduce((sum, value) => sum + value, 0) : null;
}

/**
 * Every 5 minutes from the first reading to the last, also those without any reading: {t, panels, power_w, energy_kwh}.
 * Readings can be 10 minutes apart, so a single step without one repeats the step before; a longer outage stays empty.
 * panels: as in /api/panels, with today_kwh for the energy so far; power_w and energy_kwh: of all panels together.
 */
export function daySteps({ panels, frames }) {
  if (!frames.length) return [];
  const start = frames[0].t;
  const steps = Array.from({ length: (frames.at(-1).t - start) / STEP + 1 }, (_, i) => ({ t: start + i * STEP, panels, power_w: null, energy_kwh: null }));
  frames.forEach(({ t, power_w, energy_kwh }, n) => {
    const index = (t - start) / STEP;
    steps[index] = {
      t,
      panels: panels.map((panel, i) => ({ ...panel, power_w: power_w[i], today_kwh: energy_kwh[i] })),
      power_w: total(power_w),
      energy_kwh: total(energy_kwh),
    };
    if (frames[n + 1]?.t === t + 2 * STEP) steps[index + 1] = { ...steps[index], t: t + STEP };
  });
  return steps;
}

/** The step at a time, else the last one. */
export const stepAt = (steps, t) => steps.find((step) => step.t === t) || steps.at(-1);

/** How far into the day a step is, in percent. */
const share = (steps, index) => (100 * index) / Math.max(1, steps.length - 1);

/**
 * The power of all panels through the day as SVG paths in a box of 100 by 100, interrupted where there is no reading.
 * top: the power at the full height.
 */
export function powerCurve(steps, top) {
  const runs = [];
  steps.forEach((step, i) => {
    if (step.power_w === null) return;
    if (!i || steps[i - 1].power_w === null) runs.push([]);
    runs.at(-1).push([share(steps, i).toFixed(2), (100 - (100 * step.power_w) / top).toFixed(2)]);
  });
  return {
    line: runs.map((run) => `M${run[0]}L${run.join("L")}`).join(""),
    area: runs.map((run) => `M${run[0][0]},100L${run.join("L")}L${run.at(-1)[0]},100Z`).join(""),
  };
}

/** The hours to name below the curve, as {t, at}; at: how far into the day, in percent. */
export function hourMarks(steps) {
  const every = [1, 3, 6].find((hours) => (steps.length * STEP) / 3600 / hours <= MAX_MARKS);
  const isMark = (time) => time.getMinutes() === 0 && time.getHours() % every === 0;
  return steps.map(({ t }, i) => ({ t, at: share(steps, i) })).filter(({ t }) => isMark(new Date(t * 1000)));
}
