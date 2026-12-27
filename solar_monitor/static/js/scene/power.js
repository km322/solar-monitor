/** The solar panels and the tower of the grid. */

import { ICONS } from "../dom.js";
import { colors, mix, poly, times } from "./paint.js";

const [NAVY, STEEL, METAL, CHINA, WIRE, BURNT] = colors("1d3a66 dfe5ea 8d99a6 f4efe6 5c6875 3b3436");

/** Meters: width and length of a panel, height of the lower edge; cosine and sine of the slope. */
const [WIDE, LONG, LOW, COS, SIN] = [1.12, 1.95, 0.75, 0.74, 0.67];
/** A point of the glass: right, down the slope, lifted off it. */
const on = (x, down, lift = 0) => [x, LOW + (2 * LONG - down) * SIN + lift * COS, (down - LONG) * COS + lift * SIN];
const area = (x0, x1, y0, y1) => [on(x0, y0), on(x1, y0), on(x1, y1), on(x0, y1)];

/** Half the width of all the panels, in meters. */
export const halfWidth = (count) => (Math.min(9, Math.ceil(count / 2)) * WIDE) / 2;

/** Two rows of panels, narrower when there are many. meter: its pixels where they stand. marks: [index, tone, icon]. */
export function panels(art, meter, light, at, { count, marks, glint }) {
  const { tone, direct, shadow } = light;
  const line = (...points) => poly(points.map(at), "");
  const shape = (...points) => poly(points.map(at));
  const rows = [Math.floor(count / 2), Math.ceil(count / 2)];
  const top = rows[0] ? 0 : LONG;
  const half = halfWidth(count);
  const wide = (2 * half) / rows[1];
  art.oval(...at([0, 0, 0]), art.spot(shadow, 0.8, 0.4), half * 1.15 * meter, 1.5 * meter);
  art.path(poly(area(-half, half, top, 2 * LONG).map((p) => at.shadow(p, light.cast))), shadow, { opacity: 0.5 * direct, ...art.blur(meter * 0.15) });
  for (const t of [-0.82, -0.27, 0.29, 0.84]) {
    const [[x, y, z], foot] = [on(t * half, top + 0.5), on(t * half, 2 * LONG - 0.5)];
    art.line(line([x, 0, z], [x, y, z]) + line([x, 0, z], foot, [x, 0, foot[2]]), tone(STEEL, 0.2), 0.13 * meter);
  }
  const deep = tone(NAVY, 0.35 + at.facing([0, COS, SIN], light.to) * direct * 0.5);
  const glass = art.linear(at(on(-half, 0)), at(on(half, 2 * LONG)), ...[[0, 0.4], [0.34, 0.08], [0.52, 0.28], [0.6, 0.06], [1, 0]].map(([t, sky]) => [t, mix(deep, light.low, sky * (1 + glint * 0.2))]));
  const outlines = [];
  rows.forEach((columns, row) => {
    if (!columns) return;
    const [x, y, z] = [(columns * wide) / 2, row * LONG, (row + 1) * LONG];
    art.path(shape(...area(-x, x + 0.06, y, z + 0.14)), tone(STEEL, 0.15));
    art.path(shape(...area(-x, x, y, z)), tone(STEEL, 0.8));
    times(columns, (i) => {
      const spot = (across, down) => on(i * wide - x + 0.05 + (wide - 0.1) * across, y + 0.06 + 1.83 * down);
      const cell = shape(spot(0, 0), spot(1, 0), spot(1, 1), spot(0, 1));
      const mark = marks.find(([index]) => index === row * rows[0] + i);
      art.path(cell, mark ? tone(BURNT, 0.4) : glass);
      const wafers = [0.25, 0.5, 0.75].map((t) => line(spot(t, 0), spot(t, 1)) + line(spot(0, t), spot(1, t)));
      art.line(wafers.join(""), mix(deep, light.low, 0.5), 0.025 * meter, { opacity: 0.4 });
      if (mark) {
        const [[x0, y0], [x1, y1], [x2, y2]] = [spot(0.1, 0.2), spot(0.9, 0.2), spot(0.1, 0.8)].map(at);
        outlines.push([cell, mark, [x1 - x0, y1 - y0, x2 - x0, y2 - y0].map((v) => (v / 24).toFixed(4)).join(" ") + ` ${x0} ${y0}`]);
      }
    });
  });
  for (const [cell, [, name, icon], place] of outlines) {
    art.line(cell, `var(--${name})`, 0.2 * meter);
    art.line(ICONS[icon], "#fff", 3.6, { transform: `matrix(${place})` });
  }
}

/** Meters: the heights where braces meet, the half width at a height, the arms by height and reach. */
const LEVELS = [0, 5.2, 9.4, 13, 16, 18.4, 20.6, 22.8, 25.5];
const girth = (y) => (y < 16 ? 2.7 - (1.7 * y) / 16 : 1 - (0.45 * (y - 16)) / 9.5);
const ARMS = [[17.2, 6.2], [21.2, 5], [25, 3.7]].flatMap(([y, reach]) => [[-1, y, reach], [1, y, reach]]);
const CORNERS = [[-1, 1], [1, 1], [1, -1], [-1, -1]];

export function tower(art, meter, { tone, shadow }, at, far = 0) {
  const line = (...points) => poly(points.map(at), "");
  const corner = (y, [sx, sz]) => [girth(y) * sx, y, girth(y) * sz];
  const legs = CORNERS.map((c) => line(corner(0, c), corner(16, c), corner(25.5, c), [0, 28, 0]));
  const braces = CORNERS.map((a, n) => LEVELS.slice(1).map((top, i) => {
    const [y, b] = [LEVELS[i], CORNERS[(n + 1) % 4]];
    return line(corner(y, a), corner(top, b), corner(top, a), corner(y, b));
  }).join(""));
  const arms = ARMS.map(([s, y, reach]) => {
    const joint = (t, up) => [s * (girth(y) + (reach - girth(y)) * t), y + up * 1.5 * (1 - t), 0];
    return [-1, 1].map((z) => line(corner(y, [s, z]), joint(1, 0), corner(y + 1.5, [s, z]))).join("") + line(joint(0.3, 0), joint(0.3, 1), joint(0.6, 0), joint(0.6, 1), joint(0.85, 0));
  });
  const strings = ARMS.map(([s, y, reach]) => line([s * reach, y, 0], [s * reach, y - 1.7, 0]));
  const shade = tone(METAL, 0, far);
  if (!far) art.oval(...at([0, 0, 0]), art.spot(shadow, 0.7), meter * 5, meter * 0.9);
  art.line(braces.join(""), tone(METAL, 0.4, far), meter * 0.11);
  art.line(legs.join(""), shade, meter * 0.3);
  art.line(arms.join(""), shade, meter * 0.17);
  art.line(strings.join(""), tone(CHINA, 0.9, far), meter * 0.42, { "stroke-linecap": "butt", "stroke-dasharray": `${meter * 0.2} ${meter * 0.12}` });
}

/** Wires from the arms to where goal maps their hooks. */
export function wires(art, light, at, goal, sag, far, width) {
  const d = ARMS.map(([s, y, reach]) => {
    const hook = [s * reach, y - 1.7, 0];
    return poly(times(17, (i) => {
      const t = (i / 16) ** 0.8;
      const [a, b, c] = mix(hook, goal(hook), t);
      return at([a, b - sag * 4 * t * (1 - t), c]);
    }), "");
  });
  art.line(d.join(""), light.tone(WIRE, 0.2, far), width, { opacity: 0.75 });
}
