/** The landscape of the picture: a stack of layers, all drawn from one moment. */

import { el } from "../dom.js";
import { house } from "./house.js";
import { bareTree, broadleaf, bush, conifer, foreground, land } from "./land.js";
import { daylight } from "./light.js";
import { camera, clamp, colors, mix, poly, random, Sheet, svg, times } from "./paint.js";
import { halfWidth, panels, tower, wires } from "./power.js";
import { air, birds, clouds, mist, moonAndStars, sunshine } from "./sky.js";

/**
 * In pixels; k: a meter at the house. Objects stand at [x, y, turn], plants at [x, y, meters], pines also with a seed. solo:
 * how far to move without a grid.
 */
const LAYOUTS = {
  compact: {
    w: 362, h: 264, horizon: 172, k: 8.6, focal: 330, moon: [304, 45], flow: 8, drops: 4, solo: 46,
    panels: [59, 224, 0.2], house: [180, 215, 0.5], tower: [306, 192.5, 0.17], tree: [250, 201, 9.4],
    pines: [[119, 199, 9.6, 3], [105, 201, 7.4, 4]],
    solar: [[66, 237], [111, 255], [151, 231]], grid: [[214, 230], [260, 239], [298, 199]],
  },
  wide: {
    w: 1072, h: 440, horizon: 268, k: 20, focal: 760, moon: [788, 66], flow: 13, drops: 6, solo: 172,
    panels: [172, 392, 0.2], house: [536, 368, 0.5], tower: [900, 313, 0.6], tree: [690, 336, 9.6],
    pines: [[66, 318, 9.5, 3], [26, 324, 11, 4], [101, 314, 7, 6]],
    solar: [[196, 412], [343, 443], [466, 402]], grid: [[618, 398], [750, 409], [882, 324]],
    figures: { solar: [359, 306], home: [536, 116], grid: [800, 292] },
  },
};

const [SAND] = colors("e2d8c2");

/** Bushes at the house, in meters: right, down, size. */
const BUSHES = [[-5.7, 0, 0.9], [-4.5, 0.75, 0.65], [5.3, 1, 0.85], [6.3, 0.2, 0.75]];

/** The places of a layout. Without a grid the panels and the house stand in the middle. */
export function layoutOf(isWide, hasGrid) {
  const L = { ...LAYOUTS[isWide ? "wide" : "compact"] };
  const eye = camera(L);
  const near = eye.scale(L.solar[1][1]);
  Object.assign(L, { eye, shrink: (y) => Math.sqrt(eye.scale(y) / near) });
  if (hasGrid) return L;
  const move = ([x, ...rest]) => [x + L.solo, ...rest];
  for (const name of ["panels", "house", "tree"]) L[name] = move(L[name]);
  for (const name of ["pines", "solar"]) L[name] = L[name].map(move);
  if (isWide) L.figures = { solar: move(L.figures.solar) };
  return L;
}

/** A trail of pale sand in the grass between two rows of points. stops: its light from one point to another, as [offset, lit, opacity]. */
function trail(art, L, { tone, grass, shadow }, left, right, from, to, stops) {
  const sand = mix(grass, SAND, 0.75);
  const shape = poly([...left, ...right.reverse()]);
  const rough = art.ruffle(L.k * 4, 7, 0.025);
  art.line(shape, art.linear(from, to, ...stops.map(([offset, , alpha]) => [offset, shadow, alpha])), L.k * 0.4, { opacity: 0.45, ...art.blur(L.k * 0.14) });
  art.path(shape, art.linear(from, to, ...stops.map(([offset, lit, alpha]) => [offset, tone(sand, lit), alpha])), rough);
}

/** The trail that a flow of energy follows. Its ends get lost in the grass. */
function way(art, L, light, path) {
  const points = times(25, (i) => {
    const t = i / 24;
    const [a, b] = [mix(path[0], path[1], t), mix(path[1], path[2], t)];
    const [x, y] = mix(a, b, t);
    const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
    const half = (L.flow * 0.68 * L.shrink(y)) / Math.hypot(dx, dy);
    return [[x + dy * half, y - dx * half], [x - dy * half, y + dx * half]];
  });
  trail(art, L, light, points.map(([p]) => p), points.map(([, p]) => p), path[0], path[2], [[0, 0.7, 0], [0.22, 0.7], [0.75, 0.7], [1, 0.7, 0]]);
}

function objects(L, light, view) {
  const art = new Sheet(L);
  const { eye, k } = L;
  const home = eye.stand(...L.house);
  const plant = ([x, y, size, seed], kind) => art.place(x, y, size * eye.scale(y), () => kind(art, light, seed));
  const grow = () => {
    for (const pine of L.pines) plant(pine, conifer);
    plant([...L.tree, 16], view.season === "winter" ? bareTree : broadleaf);
  };
  if (view.hasGrid) {
    const pylon = eye.stand(...L.tower);
    const meter = eye.scale(L.tower[1]);
    const [reach, turn] = [L.focal / meter - 12, L.tower[2] - 0.06];
    const next = ([a, b, f]) => [a, b, f - 130];
    wires(art, light, pylon, next, 5, 0.45, k * 0.05);
    tower(art, meter * 0.42, light, (p) => pylon(next(p)), 0.55);
    grow();
    tower(art, meter, light, pylon);
    wires(art, light, pylon, ([a, b, f]) => [a + reach * Math.sin(turn), b, f + reach * Math.cos(turn)], 3, 0.1, k * 0.07);
  } else grow();
  const curb = (side) => times(30, (i) => {
    const [z, half] = [2.3 + (i / 6) ** 2, side * (0.55 + i / 90)];
    const bend = clamp((z - 2) / 15);
    return home([1.5 + 9 * bend * bend * (3 - 2 * bend) + half, 0, z - half * 0.7]);
  });
  trail(art, L, light, curb(-1), curb(1), [0, L.house[1]], [0, L.h], [[0, 0.3], [0.4, 0.6], [1, 0.45]]);
  way(art, L, light, L.solar);
  if (view.hasGrid) way(art, L, light, L.grid);
  house(art, k, light, home, view.lit);
  BUSHES.forEach(([x, y, size], i) => art.place(L.house[0] + x * k, L.house[1] + y * k, size * k, () => bush(art, light, i + 5)));
  panels(art, eye.scale(L.panels[1]), light, eye.stand(...L.panels), view);
  foreground(art, L, light);
  return art.done();
}

/** Small things that move on their own. place(random number maker) gives a point, seconds: from one to the next. */
function motes({ w, h }, name, count, seconds, place, color) {
  const rnd = random(7);
  return times(count, (i) => {
    const [x, y] = place(rnd);
    return el("i", { className: name, style: svg`left:${(x / w) * 100}%;top:${(y / h) * 100}%;animation-delay:${-seconds * i}s;--c:${color}` });
  });
}

/** The parts of a view, from far to near: see momentOf, and isWide, hasGrid, count and marks of the panels. */
export function paintArt(view, layout) {
  const { sun, season, look } = view;
  const { eye, w, h, horizon, k, tree } = layout;
  const L = { ...layout, sun: [sun.x * w, horizon - k * 4.6 - (horizon - k * 7) * Math.min(1, sun.height / 24)] };
  const light = daylight(view, L.moon[0] / w);
  const { deck, dark, fair, glow, low } = light;
  const isOff = look === "offline" || look === "waiting";
  const isUp = sun.height > -4 && !isOff;
  const tall = tree[2] * eye.scale(tree[1]);
  return [
    air(L, light),
    light.night && moonAndStars(L, light, view.moon),
    isUp && glow > 0.3 && el("div", { className: "beams", style: svg`--x:${sun.x * 100}%;--y:${(L.sun[1] / h) * 100}%;--c:${low}` }),
    isUp && deck < 1 && sunshine(L, light),
    clouds(L, light, view.clouds),
    fair && birds(L, light),
    land(L, light),
    (deck > 0.5 || isOff) && mist(L, light),
    objects(L, light, view),
    season === "winter" && motes(L, "puff", 4, 3, () => eye.stand(...L.house)([3.2, 9.4, -4.2]), light.cloud[1]),
    season === "autumn" && motes(L, "leaf", 5, 2.6, (rnd) => [tree[0] + rnd(-0.25, 0.25) * tall, tree[1] - rnd(0.35, 0.75) * tall], light.tone(light.crown, 0.9)),
    season === "summer" && dark && motes(L, "firefly", 9, 1.7, (rnd) => [rnd(0.04, 0.96) * w, horizon + rnd(0.2, 0.85) * (h - horizon)]),
    !view.marks.length && motes(L, "glint", view.glint * 2, 0.9, (rnd) => eye.stand(...L.panels)([rnd(-0.87, 0.87) * halfWidth(view.count), 1.2 + rnd(0, 1.9), 0])),
  ].flat();
}
