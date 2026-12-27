/** Home's picture of the energy's way between the panels, the house and the grid, with its numbers. */

import { el, icon } from "./dom.js";
import { fmtKw, fmtKwh, isNum } from "./format.js";
import { panelIssues } from "./panel-status.js";
import { layoutOf, paintArt } from "./scene/art.js";
import { mix, times } from "./scene/paint.js";

/** From this width on the wide layout is used, with the numbers in the picture. */
const WIDE_PX = 700;
/** Above this solar power (kW) it is drawn as flowing. */
const FLOWING_KW = 0.01;
/** A drop's time from end to end at no power, and how a change of the picture fades in, in milliseconds. */
const FLOW_MS = 6000;
const FADE_MS = 1500;
const OFF_ICONS = { offline: ["wifiOff", "serious"], waiting: ["hourglass", "neutral"] };

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const arts = el("div");
const ways = el("div");
const over = el("div");
const picture = el("div", { role: "img" }, [arts, ways, over]);
/** What each layer shows now, by its name; for a flow also its element and motions. */
const drawn = { flows: {} };
let isSeen = true;

/** Clouds and all else that repeats go by the page's clock, so a new drawing goes on where the last one was. A start time would set still ones in motion. */
function keepTime() {
  for (const motion of arts.getAnimations({ subtree: true })) if (motion.playState !== "paused") motion.startTime = 0;
}

function runFlows() {
  const act = isSeen && !calm.matches ? "play" : "pause";
  for (const { motions } of Object.values(drawn.flows)) for (const motion of motions) motion[act]();
}

/** Nothing moves while the picture is off the screen or on a hidden view. */
new IntersectionObserver((entries) => {
  isSeen = entries.at(-1).isIntersecting;
  picture.classList.toggle("is-away", !isSeen);
  if (isSeen) keepTime();
  runFlows();
}).observe(picture);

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
  const node = el("div", { className: `flow flow-${kind}`, style: `font-size:${(L.flow / L.w) * 50}cqw` }, [...drops, el("i", { className: "tip", style: `transform:${place(0.98)}` })]);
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
  if (nodes.length !== ways.children.length || nodes.some((node, i) => node !== ways.children[i])) ways.replaceChildren(...nodes);
  runFlows();
}

/** Paint the landscape again only when it looks different, and fade over to it unless the layout changed. Moving a drawing in the page would start its clouds again. */
function showArt(L, view) {
  const key = JSON.stringify(view);
  if (drawn.key === key) return;
  const art = el("div", { className: "art" }, paintArt(view, L));
  const fades = drawn.w === L.w && !calm.matches;
  Object.assign(drawn, { key, w: L.w });
  if (!fades) arts.replaceChildren(art);
  else arts.append(art);
  keepTime();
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
  picture.className = `scene ${moment.look === "night" ? "is-dark" : ""} ${off ? "is-off" : ""} ${isSeen ? "" : "is-away"}`;
  showArt(L, { isWide, hasGrid: now.has_consumption, ...moment, count: panels.length || 16, marks: off ? [] : marks({ ...panelsData, panels }) });

  const flows = [];
  if (now.state === "producing" && now.solar_kw > FLOWING_KW) flows.push(["solar", L.solar, now.solar_kw]);
  if (!off && now.has_consumption && now.grid_direction === "exporting") flows.push(["grid", L.grid, now.grid_kw]);
  if (!off && now.has_consumption && now.grid_direction === "importing") flows.push(["grid", [...L.grid].reverse(), now.grid_kw]);
  showFlows(L, flows);

  const numbers = off ? [] : figures(now);
  const badge = off && el("span", { className: `scene-badge tone-${off[1]}`, style: at(L, [L.house[0], L.h * 0.27]) }, [icon(off[0])]);
  over.replaceChildren(...(isWide ? numbers.map((number) => figure(number, at(L, L.figures[number[0]]))) : []), ...(badge ? [badge] : []));
  picture.style.aspectRatio = `${L.w} / ${L.h}`;
  picture.setAttribute("aria-label", sceneLabel(now));
  if (!holder.contains(picture)) holder.replaceChildren(picture);
  readout.hidden = isWide || Boolean(off);
  readout.replaceChildren(...(isWide ? [] : numbers.map((number) => figure(number))));
}
