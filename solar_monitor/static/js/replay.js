/** The replay on the Panels screen: one day of every panel, 5 minutes at a time, with a clock to play or to slide. */

import { $, el, icon } from "./dom.js";
import { fmtHourTs, fmtTime, isoDate } from "./format.js";
import { panelFullScale, panelMetricText, valueLook } from "./panel-status.js";
import { fetchWithNow, serverNow, state } from "./state.js";
import { daySteps, hourMarks, powerCurve, STEP, stepAt, strongestStep } from "./timelapse.js";
import { dayTitle, reportLoadError, setBanner, setSiteName } from "./ui.js";

/** Milliseconds for each step of 5 minutes: a day of sun plays in about 20 seconds. */
const STEP_MS = 140;

/** The day that shows, as the server sent it; null while the replay is closed. */
let day = null;
/** The date to load next, also when loading it failed. Null is today. */
let wanted = null;
let steps = [];
/** The step that shows; undefined on a day without readings. */
let shown;
/** The next animation frame while the replay plays, else null. */
let nextFrame = null;
/** The day shows the moment it opened on, so it plays from its start. */
let justOpened = false;
let lastRequest = 0;
let drawPanels;
/** Shows other values on the drawn panels. */
let repaint;
let onClosed;

export const isOpen = () => day !== null;

/**
 * Load the wanted day. The one that shows already keeps its moment and goes on playing; another one starts paused at its
 * end, or with power at its strongest moment, because a day ends with every panel at zero. Before today's first reading the
 * replay opens on the last day that has some.
 */
export async function load() {
  const request = ++lastRequest;
  const view = $("view-panels");
  if (!day || wanted !== day.date) view.setAttribute("aria-busy", "true");
  try {
    const { data, now } = await fetchWithNow(`/api/timelapse${wanted ? `?date=${wanted}` : ""}`);
    if (request !== lastRequest) return;
    if (!day && !data.frames.length && data.prev) {
      wanted = data.prev;
      return load();
    }
    if (now) state.now = now;
    setSiteName(state.now);
    setBanner("");
    if (!day || data.date !== day.date) {
      pause();
      shown = undefined;
    }
    day = { ...data, panels: withNewestNumbers(data.panels) };
    wanted = day.date;
    steps = daySteps(day);
    redraw();
  } finally {
    if (request === lastRequest) view.removeAttribute("aria-busy");
  }
}

/** Somebody can have changed the numbers since an ESP32 put this day on its card. */
function withNewestNumbers(panels) {
  const numbers = new Map(state.panels?.panels.map(({ sn, number }) => [sn, number]));
  return panels.map((panel) => ({ ...panel, number: numbers.get(panel.sn) ?? panel.number }));
}

async function open() {
  wanted = null;
  await load();
  $("panels-shown").scrollIntoView();
  $(steps.length ? "replay-play" : "replay-close").focus({ preventScroll: true });
}

function close() {
  pause();
  lastRequest++;
  day = null;
  $("view-panels").removeAttribute("aria-busy");
  $("panels-shown").classList.remove("is-replay");
  onClosed();
  $("replay-open").focus();
}

/** Draw the day again, for example for another width or color choice, at the moment that shows. */
export function redraw() {
  $("panels-shown").classList.add("is-replay");
  $("replay-title").textContent = dayTitle(day.title, day.date);
  $("replay-prev").disabled = !day.prev;
  $("replay-next").disabled = !day.next;
  showDate();
  $("replay-empty").hidden = steps.length > 0;
  $("replay-clock").hidden = !steps.length;
  const readings = { panels: steps.flatMap((step) => step.panels), scale: day.scale };
  const fullScale = panelFullScale(readings, state.metric);
  const lookOf = (panel) => valueLook(panel, state.metric, fullScale, state.metric === "today" ? "so far" : "then");
  repaint = drawPanels(day.panels, fullScale, lookOf);
  if (!steps.length) return;
  drawClock(panelFullScale(readings, "power") * day.panels.length);
  const step = stepAt(steps, shown?.t);
  if (!step) justOpened = true;
  show(step || (state.metric === "power" ? strongestStep(steps) : steps.at(-1)));
}

/** Leaves the date alone while someone is typing one: browsers report every part of it as a change. */
function showDate() {
  const input = $("replay-date");
  if (input === document.activeElement) return;
  input.min = day.first;
  input.max = isoDate(new Date(serverNow() * 1000));
  input.value = day.date;
}

/** The slider's length, the curve behind it and the hours below. top: the power at the curve's full height. */
function drawClock(top) {
  $("replay-slider").max = steps.length - 1;
  const { line, area } = powerCurve(steps, top);
  $("replay-line").setAttribute("d", line);
  $("replay-area").setAttribute("d", area);
  $("replay-hours").replaceChildren(...hourMarks(steps).map(({ t, at }) => el("span", { text: fmtHourTs(t), style: `left:${at}%` })));
}

/** "3.43 kW" or "14.49 kWh", or "--" when it is not known. */
function amount(value, metric) {
  if (value === null) return "--";
  const { num, unit } = panelMetricText(value, metric);
  return `${num} ${unit}`;
}

function show(step) {
  shown = step;
  const time = fmtTime(step.t);
  $("replay-slider").value = steps.indexOf(step);
  $("replay-slider").setAttribute("aria-valuetext", time);
  $("replay-time").textContent = time;
  $("replay-power").textContent = amount(step.power_w, "power");
  $("replay-energy").textContent = amount(step.energy_kwh, "today");
  repaint(step.panels);
}

/** On a phone the player can cover the panels: scroll until it doesn't, or until they reach the top of the screen. */
function uncoverPanels() {
  const { top, bottom } = $("all-panels").getBoundingClientRect();
  const covered = bottom - $("replay-player").getBoundingClientRect().top;
  window.scrollBy(0, Math.max(0, Math.min(covered, top)));
}

function play() {
  uncoverPanels();
  if (justOpened || shown === steps.at(-1)) show(steps[0]);
  justOpened = false;
  const first = steps.indexOf(shown);
  const started = performance.now();
  $("replay-slider").step = "any";
  const glide = (now) => {
    const position = Math.min(first + Math.max(0, now - started) / STEP_MS, steps.length - 1);
    const step = steps[Math.round(position)];
    if (step !== shown) show(step);
    $("replay-slider").value = position;
    $("replay-time").textContent = fmtTime(steps[0].t + position * STEP);
    if (position < steps.length - 1) nextFrame = requestAnimationFrame(glide);
    else pause();
  };
  nextFrame = requestAnimationFrame(glide);
  showPlaying();
}

/** Stop at the step that shows: while playing, the knob and the time also pass between two steps. */
function pause() {
  if (nextFrame !== null) {
    cancelAnimationFrame(nextFrame);
    nextFrame = null;
    $("replay-slider").step = "1";
    show(shown);
  }
  showPlaying();
}

function goTo(step) {
  justOpened = false;
  pause();
  uncoverPanels();
  show(step);
}

/** Go to where the curve was clicked. Most browsers have done so already, but on an iPhone only the knob can be dragged. */
function goToClick({ clientX }) {
  const { left, width } = $("replay-curve").getBoundingClientRect();
  const share = Math.max(0, Math.min(1, (clientX - left) / width));
  const index = Math.round(share * (steps.length - 1));
  if (Math.abs(index - steps.indexOf(shown)) > 1) goTo(steps[index]);
}

function showPlaying() {
  const button = $("replay-play");
  button.replaceChildren(icon(nextFrame ? "pause" : "play"));
  button.setAttribute("aria-label", nextFrame ? "Pause" : "Play");
}

/**
 * Wire the replay's controls. draw(panels, fullScale, lookOf) draws the panels and returns repaint(panels), which only
 * shows other values on them; onClose runs after the replay closes.
 */
export function init(draw, onClose) {
  drawPanels = draw;
  onClosed = onClose;
  showPlaying();
  const go = (date) => {
    wanted = date;
    load().catch(reportLoadError);
  };
  const dateInput = $("replay-date");
  const isDate = () => dateInput.value && dateInput.validity.valid;
  dateInput.addEventListener("change", () => {
    if (isDate()) go(dateInput.value);
  });
  dateInput.addEventListener("blur", () => {
    if (!isDate()) dateInput.value = day.date;
  });
  $("replay-prev").addEventListener("click", () => go(day.prev));
  $("replay-next").addEventListener("click", () => go(day.next));
  $("replay-open").addEventListener("click", () => open().catch(reportLoadError));
  $("replay-close").addEventListener("click", close);
  $("replay-play").addEventListener("click", () => (nextFrame ? pause() : play()));
  $("replay-slider").addEventListener("input", (event) => goTo(steps[Math.round(event.target.value)]));
  $("replay-slider").addEventListener("click", goToClick);
  window.addEventListener("hashchange", pause);
  document.addEventListener("visibilitychange", pause);
}
