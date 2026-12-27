/** A farmhouse with a front gable, a porch and a chimney, built from true surfaces. */

import { colors, mix, poly, ramp } from "./paint.js";

/** Meters: right, up and forward from the front wall. */
const [LEFT, RIGHT, BACK, EAVES, RIDGE, OUT, OVER] = [-4.6, 5, -6.6, 4.2, 7.5, 2, 0.34];
const [PEAK, MIDDLE, LOW] = [BACK / 2, LEFT / 2, EAVES - OVER];
const [WALL, TRIM, ROOF, BRICK, WOOD, STONE, GLASS, LAMP, FLAME, INK] = colors("f3e8d9 ffffff 547099 b98468 a4593c c4bcae 35506e ffd88a faa84a 33415f");
const [FRONT, END] = [[0, 0, 1], [1, 0, 0]];

/** Walls map [across, up] to space. */
const front = (z) => (x, y) => [x, y, z];
const end = (x) => (z, y) => [x, y, z];
const rect = (on, x, y, w, h) => [on(x, y), on(x + w, y), on(x + w, y + h), on(x, y + h)];
const gable = (on, from, to) => [on(from, 0), on(from, EAVES), on((from + to) / 2, RIDGE), on(to, EAVES), on(to, 0)];

/** k: pixels of a meter. lit: how many windows have their lamps on in the dark, from 1 to 3. */
export function house(art, k, light, at, lit) {
  const { tone, lamps, direct, glow, cast, shadow } = light;
  const flat = (points, color, more) => art.path(poly(points.map(at)), color, more);
  const side = (points, normal, color) => flat(points, tone(color, at.facing(normal, light.to) * direct * 0.72 + 0.12 + (1 - direct) * 0.4));
  const stroke = (points, color, width, more) => art.line(poly(points.map(at), ""), color, width * k, more);
  const shade = (points, alpha) => flat(points, tone(INK, 0), { opacity: alpha });
  const shine = (point, width, alpha) => lamps > 0.5 && art.oval(...at(point), art.spot(LAMP, alpha * lamps), width * k, width * k * 0.8);

  /** The two sides of a box that the eye sees. */
  const box = (x, y, z, wide, tall, color, deep = wide) => {
    side(rect(front(z), x, y, wide, tall), FRONT, color);
    side(rect(end(x + wide), z - deep, y, deep, tall), END, color);
  };

  const wall = (on, normal, from, to, peaked) => {
    side(peaked ? gable(on, from, to) : rect(on, from, 0, to - from, EAVES), normal, WALL);
    for (let y = 0.6; y < (peaked ? RIDGE - 0.3 : EAVES); y += 0.34) {
      const cut = (ramp(y, EAVES, RIDGE) * (to - from)) / 2;
      stroke([on(from + cut, y), on(to - cut, y)], tone(INK, 0.6), 0.03, { opacity: 0.24 });
    }
    side(rect(on, from, 0, to - from, 0.26), normal, STONE);
    if (peaked) shade([...gable(on, from, to).slice(1, 4), on(to, EAVES - 0.65), on((from + to) / 2, RIDGE - 0.72), on(from, EAVES - 0.65)], 0.17);
  };

  /** A slope from its ridge to its eaves with rows of uneven shingles. */
  const roof = (ridge, eaves, normal, rows) => {
    side([...ridge, eaves[1], eaves[0]], normal, ROOF);
    for (let i = 1; i < rows; i++) {
      const row = (t) => ridge.map((p, n) => mix(p, eaves[n], t / rows));
      stroke(row(i), tone(INK, 0.3), 0.045, { opacity: 0.5 });
      stroke(row(i + 0.5), i % 2 ? INK : TRIM, 0.3, { opacity: 0.08, "stroke-linecap": "butt", "stroke-dasharray": [3, 7, 2, 11, 4, 5].map((v) => ((v + (i % 3)) * k * 0.16).toFixed(1)).join(" "), "stroke-dashoffset": i * 7 });
    }
  };

  /** level: from which lit on the lamp is on. */
  const pane = (level, on, x, y, w, h, columns = 2) => {
    const lamp = lit < level ? 0 : lamps;
    const [low, , high] = rect(on, x, y, w, h).map(at);
    if (lamp) shine(on(x + w / 2, y + h / 2), Math.max(w, h) * 1.5, 0.5);
    flat(rect(on, x - 0.16, y - 0.16, w + 0.32, h + 0.32), tone(TRIM, 0.75));
    const sky = mix(tone(GLASS, 0.6), light.middle, 0.35);
    flat(rect(on, x, y, w, h), art.linear([0, high[1]], [0, low[1]], [0, mix(sky, LAMP, lamp)], [1, mix(tone(GLASS, 0.2), FLAME, lamp)]));
    flat([on(x + w * 0.1, y), on(x + w * 0.35, y), on(x + w * 0.55, y + h), on(x, y + h)], light.low, { opacity: 0.22 * (1 - lamp) });
    const bar = (a, b, c, d, width) => stroke([on(a, b), on(c, d)], tone(TRIM, 0.7), width);
    for (let i = 1; i < columns; i++) bar(x + (w * i) / columns, y, x + (w * i) / columns, y + h, 0.075);
    bar(x, y + h / 2, x + w, y + h / 2, 0.075);
    bar(x - 0.25, y - 0.22, x + w + 0.25, y - 0.22, 0.13);
  };

  /** The edge of a roof over a gable and its underside. */
  const rake = (points, out, lit) => {
    const edge = points.map((p) => p.map((v, i) => v + out[i] * OVER));
    flat([...points, ...[...edge].reverse()], tone(TRIM, 0.05));
    stroke(edge, tone(TRIM, lit), 0.25);
  };

  art.oval(...at([0.4, 0, -0.4]), art.spot(shadow, 0.6, 0.35), k * 8.4, k * 1.9);
  art.group({ opacity: 0.5 * direct, ...art.blur(k * 0.16) }, () => {
    const slope = [[LEFT, EAVES, 0], [RIGHT, EAVES, 0], [RIGHT, RIDGE, PEAK], [LEFT, RIDGE, PEAK]];
    for (const part of [gable(end(RIGHT), BACK, 0), gable(front(OUT), LEFT, 0), rect(front(0), LEFT, 0, 9.6, EAVES), slope]) art.path(poly(part.map((p) => at.shadow(p, cast))), shadow);
  });
  if (lamps > 0.5) {
    for (const [from, to, long, alpha] of [[-3.6, -0.8, 8, 0.75], [0.6, 4.6, 6.4, 0.55]]) {
      const pool = [[from, 0, OUT], [to, 0, OUT], [to + 0.9, 0, long], [from - 0.9, 0, long]].map(at);
      art.path(poly(pool), art.linear(pool[0], [pool[0][0] - k * 1.5, pool[2][1]], [0, LAMP, alpha * lamps], [1, LAMP, 0]), art.blur(k * 0.22));
    }
  }

  box(2.7, 6, -3.7, 1, 3, BRICK);
  box(2.58, 9, -3.58, 1.24, 0.25, STONE);
  for (let up = 6.9; up < 9; up += 0.24) stroke([[2.7, up, -3.7], [3.7, up, -3.7], [3.7, up, -4.7]], tone(BRICK, 1.1), 0.03, { opacity: 0.35 });

  wall(end(RIGHT), END, BACK, 0, true);
  pane(2, end(RIGHT), -5.5, 1.1, 1.3, 1.7);
  pane(3, end(RIGHT), -2.5, 1.1, 1.3, 1.7);
  pane(3, end(RIGHT), -3.85, 4.1, 1.1, 1.4);
  wall(front(0), FRONT, 0, RIGHT);
  shade(rect(front(0), 0, 0.3, RIGHT, 2.85), 0.26);
  pane(1, front(0), 2.75, 1.05, 1.15, 1.5);
  flat(rect(front(0), 0.89, 0.3, 1.22, 2.3), tone(TRIM, 0.7));
  flat(rect(front(0), 1, 0.3, 1, 2.2), tone(WOOD, 0.45));
  flat(rect(front(0), 1.2, 1.7, 0.6, 0.55), mix(tone(GLASS, 0.5), LAMP, lamps));

  side(rect(end(0), 0, 0, OUT, EAVES), END, WALL);
  side([[0, 0.3, 0], [RIGHT, 0.3, 0], [RIGHT, 0.3, OUT], [0, 0.3, OUT]], [0, 1, 0], STONE);
  box(0, 0, OUT, RIGHT, 0.3, STONE, OUT);
  shine([2.3, 1.6, 1], 3, 0.55);
  for (const post of [0.35, 3.4, 4.85]) stroke([[post, 0.3, 1.85], [post, 2.65, 1.85]], tone(TRIM, 0.85), 0.2);

  const main = [[MIDDLE, RIDGE, PEAK], [RIGHT + OVER, RIDGE, PEAK]];
  const cross = [[MIDDLE, RIDGE, OUT + OVER], main[0]];
  const gutter = [[OVER, LOW, OVER], [RIGHT + OVER, LOW, OVER]];
  roof(main, [[LEFT, LOW, OVER], gutter[1]], [0, 0.71, 0.71], 13);
  shade([[0, LOW, OVER], [1.5, LOW, OVER], [-0.9, 7, -2.8], main[0]], 0.22 * direct);
  roof([[0, 3.3, 0.1], [5.3, 3.3, 0.1]], [[0, 2.65, 2.3], [5.3, 2.65, 2.3]], [0, 0.95, 0.3], 5);
  stroke([[0, 2.65, 2.3], [5.3, 2.65, 2.3], [5.3, 3.3, 0.1]], tone(TRIM, 0.8), 0.17);
  stroke(gutter, tone(TRIM, 0.8), 0.16);
  rake([[RIGHT, LOW, OVER], [RIGHT, RIDGE, PEAK], [RIGHT, EAVES, BACK]], END, 0.45);
  wall(front(OUT), FRONT, LEFT, 0, true);
  pane(1, front(OUT), LEFT + 0.95, 0.95, 2.7, 1.75, 3);
  pane(2, front(OUT), MIDDLE - 0.55, 3.9, 1.1, 1.4);
  roof(cross, [[OVER, LOW, OUT + OVER], gutter[0]], [0.82, 0.57, 0], 11);
  rake([[LEFT - OVER, LOW, OUT], [MIDDLE, RIDGE, OUT], [OVER, LOW, OUT]], FRONT, 0.95);
  for (const edge of [main, cross]) stroke(edge, mix(tone(ROOF, 1.1), light.low, glow), 0.14);
}
