/** Home's picture of the energy's way between the panels, the house and the grid, with its numbers. */

import { el, icon } from "./dom.js";
import { fmtKw, fmtKwh, isNum } from "./format.js";
import { panelIssues } from "./panel-status.js";
import { layoutOf, paintArt } from "./scene/art.js";
import { clamp, mix, times } from "./scene/paint.js";

/** From this width on the wide layout is used, with the numbers in the picture. */
const WIDE_PX = 700;
/** Above this solar power (kW) it is drawn as flowing. */
const FLOWING_KW = 0.01;
/** A drop's time from end to end at no power, and how a change of the picture fades in, in milliseconds. */
const FLOW_MS = 6000;
const FADE_MS = 1500;
/**
 * How long the picture moves after it came into view, was touched or got another flow, and how long it takes to set off and
 * to come to rest, in milliseconds. Every frame costs the same energy, however little moves in it, so an open page must rest.
 */
const AWAKE_MS = 13000;
const GLIDE_MS = 3000;
/** The longest step from one frame to the next, so that nothing jumps while the page is busy. */
const STEP_MS = 50;
/** The icon and tone without readings, by state. */
export const OFF_ICONS = { offline: ["wifiOff", "serious"], waiting: ["hourglass", "neutral"] };

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const arts = el("div");
const ways = el("div");
const over = el("div");
const picture = el("div", { role: "img" }, [arts, ways, over]);
/** What each layer shows now, by its name; for a flow also its element and motions. */
const drawn = { flows: {} };
/** pace: from 0 at rest to 1. goal: the pace it glides to. frame: the next one of a glide, else 0. timer: until it goes to rest. */
const clock = { pace: 0, goal: 0, last: 0, frame: 0, timer: 0 };
let isSeen = true;

/** All that moves without end: clouds and other small things, and the drops of the flows. */
const motionsIn = (node) => node.getAnimations({ subtree: true }).filter(({ effect }) => effect.getTiming().iterations === Infinity);

/** Whether something could move, and somebody would see it. */
const canMove = () => isSeen && !document.hidden && !drawn.isOff && !calm.matches && !document.querySelector("dialog[open]") && motionsIn(picture).length > 0;

/** At full pace the browser moves everything by itself, which costs least. Until then, and at rest, only tick does. */
function playOrPause() {
  const act = clock.pace === 1 && !clock.frame ? "play" : "pause";
  for (const motion of motionsIn(picture)) motion[act]();
}

/** One frame of a glide. */
function tick(now) {
  const step = Math.min(STEP_MS, now - clock.last);
  clock.last = now;
  clock.pace = clamp(clock.pace + (clock.goal ? step : -step) / GLIDE_MS);
  for (const motion of motionsIn(picture)) motion.currentTime += step * clock.pace * motion.playbackRate;
  clock.frame = clock.pace === clock.goal ? 0 : requestAnimationFrame(tick);
  if (!clock.frame) playOrPause();
}

function glideTo(goal) {
  clock.goal = goal;
  if (!clock.frame && clock.pace !== goal) Object.assign(clock, { last: performance.now(), frame: requestAnimationFrame(tick) });
  playOrPause();
}

function stop() {
  Object.assign(clock, { pace: 0, goal: 0 });
  playOrPause();
}

/** Move for a while from now on, or stop at once. */
function wake() {
  clearTimeout(clock.timer);
  if (!canMove()) return stop();
  glideTo(1);
  clock.timer = setTimeout(glideTo, AWAKE_MS, 0);
}

new IntersectionObserver((entries) => {
  isSeen = entries.at(-1).isIntersecting;
  wake();
}).observe(picture);
picture.addEventListener("pointerenter", wake);
document.addEventListener("visibilitychange", wake);
/** Of a dialog that opens or closes. */
document.addEventListener("toggle", wake, true);

const madeTodayMode = (now) => now.state === "resting" && now.today && isNum(now.today.production);

function sceneLabel(now) {
  if (now.state === "offline") return "No connection to the solar system. No live numbers.";
  if (now.state === "waiting") return "Waiting for the first reading.";
  const parts = [madeTodayMode(now) ? `Solar made ${fmtKwh(now.today.production)} kilowatt hours today` : `Solar making ${fmtKw(now.solar_kw)} kilowatts`];
  if (now.has_consumption) {
    parts.push(`home using ${fmtKw(now.home_kw)} kilowatts`);
    if (now.grid_direction === "exporting") parts.push(`sending ${fmtKw(now.grid_kw)} kilowatts to the grid`);
    else if (now.grid_direction === "importing") parts.push(`buying ${fmtKw(now.grid_kw)} kilowatts from the grid`);
  }
  return `${now.message} ${parts.join(", ")}.`;
}

/** The numbers as [kind, word, value, unit]. */
function figures(now) {
  const solar = madeTodayMode(now) ? ["solar", "Made today", fmtKwh(now.today.production), "kWh"] : ["solar", "Making", fmtKw(now.solar_kw), "kW"];
  if (!now.has_consumption) return [solar];
  const grid = { exporting: "Sending", importing: "Buying", idle: "Idle" }[now.grid_direction] || "Grid";
  return [solar, ["home", "Using", fmtKw(now.home_kw), "kW"], ["grid", grid, fmtKw(now.grid_kw), "kW"]];
}

const at = (L, [x, y]) => `left:${(x / L.w) * 100}%;top:${(y / L.h) * 100}%`;

const figure = ([kind, word, value, unit], style = null) =>
  el("div", { className: "figure", style }, [
    el("span", { className: "figure-word" }, [el("span", { className: `key key-${kind}`, "aria-hidden": "true" }), word]),
    el("span", { className: "figure-value" }, [value, el("span", { className: "unit", text: unit })]),
  ]);

/** The arrow at the end of a path and the drops that move on it, smaller where the ground is farther away. */
function drawFlow(L, kind, path) {
  const point = (t) => mix(mix(path[0], path[1], t), mix(path[1], path[2], t), t);
  const place = (t) => {
    const [[x, y], [a, b]] = [point(t), point(t + 0.01)];
    const angle = Math.atan((b - y) / (a - x)) + (a < x ? Math.PI : 0);
    return `translate(${(x / L.w) * 100}cqw, ${(y / L.w) * 100}cqw) rotate(${angle}rad) scale(${L.shrink(y)})`;
  };
  const frames = times(25, (i) => ({ transform: place(0.12 + (0.83 * i) / 24), opacity: i % 24 ? 1 : 0 }));
  const drops = times(L.drops, () => el("i", { className: "drop" }));
  const node = el("div", { className: `flow-${kind}`, style: `font-size:${(L.flow / L.w) * 50}cqw` }, [...drops, el("i", { className: "tip", style: `transform:${place(0.98)}` })]);
  const motions = drops.map((drop, i) => drop.animate(frames, { duration: FLOW_MS, iterations: Infinity, delay: (-FLOW_MS * i) / L.drops }));
  return { node, motions };
}

/** Show the flows as [kind, path, kW]. One that goes on only changes its speed. */
function showFlows(L, flows) {
  const before = drawn.flows;
  drawn.flows = {};
  for (const [kind, path, kw] of flows) {
    const key = `${L.w} ${path}`;
    const flow = before[kind]?.key === key ? before[kind] : { key, ...drawFlow(L, kind, path) };
    for (const motion of flow.motions) motion.updatePlaybackRate(1 + 0.3 * Math.min(8, Math.abs(kw)));
    drawn.flows[kind] = flow;
  }
  const nodes = Object.values(drawn.flows).map(({ node }) => node);
  if (nodes.length === ways.children.length && nodes.every((node, i) => node === ways.children[i])) return;
  ways.replaceChildren(...nodes);
  wake();
}

/**
 * Paint the landscape again only when it looks different, and fade over to it unless the layout changed. Its clouds go on
 * where the last ones were.
 */
function showArt(L, view) {
  const key = JSON.stringify(view);
  if (drawn.key === key) return;
  const art = el("div", { className: "art" }, paintArt(view, L));
  const fades = drawn.house === L.house[0] && !calm.matches;
  const time = motionsIn(arts)[0]?.currentTime ?? 0;
  Object.assign(drawn, { key, house: L.house[0] });
  if (!fades) arts.replaceChildren(art);
  else arts.append(art);
  for (const motion of motionsIn(art)) motion.currentTime = time;
  playOrPause();
  if (!fades) return;
  art.animate([{ opacity: 0 }, { opacity: 1 }], FADE_MS).onfinish = () => {
    while (art.previousSibling) art.previousSibling.remove();
  };
}

/** The panels to mark, none while offline: [place in the array, tone, icon]. */
function marks({ state, panels }) {
  if (state === "offline") return [];
  const order = [...panels].sort((a, b) => a.number - b.number);
  return panelIssues({ panels }).filter((issue) => issue.tone !== "neutral").map((issue) => [order.indexOf(issue.panel), issue.tone, issue.icon]);
}

/** Draw the picture and, on a phone, the numbers under it. now: /api/now or the live numbers. moment: see moment.js. */
export function drawScene(holder, readout, now, moment, panelsData) {
  const isWide = holder.clientWidth >= WIDE_PX;
  const off = OFF_ICONS[now.state];
  const L = layoutOf(isWide, now.has_consumption);
  const panels = panelsData?.panels ?? [];
  picture.className = `scene ${moment.look === "night" ? "is-dark" : ""} ${off ? "is-off" : ""}`;
  drawn.isOff = Boolean(off);
  showArt(L, { isWide, hasGrid: now.has_consumption, ...moment, count: panels.length || 16, marks: off ? [] : marks({ ...panelsData, panels }) });

  const flows = [];
  if (now.state === "producing" && now.solar_kw > FLOWING_KW) flows.push(["solar", L.solar, now.solar_kw]);
  if (!off && now.has_consumption && now.grid_direction === "exporting") flows.push(["grid", L.grid, now.grid_kw]);
  if (!off && now.has_consumption && now.grid_direction === "importing") flows.push(["grid", [...L.grid].reverse(), now.grid_kw]);
  showFlows(L, flows);
  if (off) stop();

  const numbers = off ? [] : figures(now);
  const badge = off && el("span", { className: `scene-badge tone-${off[1]}`, style: at(L, [L.house[0], L.h * 0.27]) }, [icon(off[0])]);
  over.replaceChildren(...(isWide ? numbers.map((number) => figure(number, at(L, L.figures[number[0]]))) : []), ...(badge ? [badge] : []));
  picture.style.aspectRatio = `${L.w} / ${L.h}`;
  picture.setAttribute("aria-label", sceneLabel(now));
  if (!holder.contains(picture)) holder.replaceChildren(picture);
  readout.hidden = isWide || Boolean(off);
  readout.replaceChildren(...(isWide ? [] : numbers.map((number) => figure(number))));
}
