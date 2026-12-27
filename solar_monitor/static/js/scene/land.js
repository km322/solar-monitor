/** The country around the house: mountains, hills, meadow, trees. */

import { clamp, colors, mix, poly, random, Sheet, svg, times } from "./paint.js";
import { billow } from "./sky.js";

const [STONE, BARK] = colors("7089a6 8a6f58");

/** Mountains, far to near: seed, height, haze. Heights are in meters at the house. */
const RANGES = [[5, 7, 0.8], [2, 5, 0.64]];
/** Hills, far to near: middle, half width, height, haze, dry grass. */
const HILLS = [
  [0.1, 0.32, 4, 0.52, 0.1], [0.74, 0.34, 3.9, 0.47, 0.35], [0.47, 0.24, 2.9, 0.4, 0.6],
  [1, 0.28, 3, 0.32, 0.12], [0, 0.32, 2.2, 0.26, 0.5], [0.58, 0.36, 1.3, 0.18, 0.1],
];

export function land({ w, h, horizon, k, eye }, light) {
  const art = new Sheet({ w, h });
  const { tone, haze, grass, straw, pine, leaf, sign } = light;
  for (const [seed, height, far] of RANGES) {
    const rnd = random(seed);
    const summits = times(9, (i) => [(i + rnd(-0.1, 0.7)) * w * 0.125, height * k * rnd(0.55, 1.05)]).sort((a, b) => b[1] - a[1]);
    const [bright, shaded] = [[0.85, 0.6], [0.2, 0.2]].map(([lit, low]) => art.linear([0, horizon - height * k], [0, horizon], [0, tone(STONE, lit, far - 0.08)], [1, tone(STONE, low, far + 0.2)]));
    for (const [x, high] of summits) {
      const line = (reach, rough) => times(12, (i) => [x + (reach * i) / 11 + (i && rnd(-rough, rough) * high), horizon + k - (high + k) * (1 - i / 11) + (i && rnd(-rough, rough) * high * 0.6)]);
      const flank = line(-sign * high * 1.9, 0.035);
      art.path(poly([...line(sign * high * 1.9, 0.035).reverse(), ...flank]), bright);
      art.path(poly([...flank, ...line(-sign * high * 0.35, 0.09).reverse()]), shaded);
    }
  }

  const rnd = random(4);
  for (const [middle, half, height, far, dry] of HILLS) {
    const crest = (x) => [x, horizon + k * 1.4 - k * (height + 1.4) * Math.exp(-(((x / w - middle) / half) ** 2) * 1.7) * (1 + 0.05 * Math.sin(x / k / 3))];
    const shape = poly(times(91, (i) => crest((i * w) / 90)), `V${h}H0Z`);
    const field = mix(grass, straw, dry);
    art.path(shape, art.linear([(middle + sign * half * 0.7) * w, horizon - height * k], [(middle - sign * half * 0.6) * w, horizon + k], [0, tone(field, 0.95, far)], [1, tone(mix(field, pine, 0.25), 0.1, far)]));
    art.group(art.ruffle(k, 3, 0.16), () => times(3, () => {
      let x = (middle + rnd(-0.85, 0.85) * half) * w;
      const masses = times(rnd(3, 13), () => {
        const r = k * rnd(0.16, 0.4) * (1.35 - far);
        x += r * rnd(0.8, 1.6);
        return [x, crest(x)[1] - r * 0.55, r];
      });
      billow(art, rnd, masses, light.leaves, [1, 0.4, 0].map((lit) => tone(mix(pine, leaf, 0.4), lit, far)), { buds: 3, twigs: 0, size: 0.6, fade: 0.9 });
    }));
    art.path(shape, art.linear([0, horizon - height * k * 0.6], [0, horizon + k], [0, haze, 0], [1, haze, 0.55 * (1 - 0.4 * light.night)]));
  }

  const top = horizon + k;
  const deep = h - top;
  art.path(poly(times(91, (i) => [(i * w) / 90, top + k * 0.3 * Math.sin(i * 0.12)]), `V${h}H0Z`), art.linear([0, top], [0, h], [0, tone(mix(grass, straw, 0.25), 0.85, 0.2)], [0.35, tone(grass, 0.7, 0.04)], [1, tone(mix(grass, pine, 0.42), 0.4)]));
  /** Gives each thing a place and the pixels of a meter there. */
  const scatter = (count, from, draw) => times(count, () => {
    const y = top + deep * rnd(from, 1.04);
    return draw(rnd(0, w), y, eye.scale(y));
  });
  const [deeper, lighter] = [tone(mix(grass, pine, 0.6), 0.2), tone(mix(grass, straw, 0.45), 1.05)];
  art.oval((0.5 + light.to[0] * 0.4) * w, top + deep * 0.3, art.spot(lighter, 0.55 * light.direct), w * 0.55, deep * 0.4);
  for (const color of [deeper, lighter]) {
    const patch = art.spot(color, 0.42);
    scatter(13, 0.1, (x, y, s) => art.oval(x, y, patch, s * rnd(2.5, 7), s * 0.45));
    const blades = scatter(w / 10, 0.2, (x, y, s) => times(4, (j) => {
      const size = s * rnd(0.16, 0.36);
      return svg`M${x + j * s * 0.06} ${y}q0 ${-size * 0.6} ${s * rnd(-0.2, 0.2)} ${-size}`;
    }).join(""));
    art.line(blades.join(""), color, k * 0.05, { opacity: 0.52 });
  }
  scatter(7, 0.3, (x, y, s) => times(13, () => art.oval(x + rnd(-3, 3) * s, y + rnd(-0.5, 0.5) * s, tone(light.bloom, 0.9), s * rnd(0.025, 0.05))));
  return art.done();
}

export function foreground(art, { w, h, k }, { tone, grass, pine }) {
  const rnd = random(17);
  const blades = times((w / k) * 18, (i) => {
    const x = i * k * 0.057;
    const size = k * (0.35 + 11 * Math.abs(x / w - 0.5) ** 3) * rnd(0.4, 1.2);
    const lean = rnd(-0.35, 0.5) * size;
    return svg`M${x} ${h + 1}q0 ${-size * 0.7} ${lean} ${-size}q${k * 0.09 - lean * 0.5} ${size * 0.5} ${k * 0.18 - lean} ${size}z`;
  });
  art.path(blades.join(""), art.linear([0, h - k * 1.6], [0, h], [0, tone(mix(grass, pine, 0.7), 0.4)], [1, tone(pine, 0.05)]));
}

/** The shadow of a plant. Plants stand at 0, 0 and are 100 units tall. */
function shade(art, { shadow, cast, direct }, width, height) {
  const reach = clamp(0.8 / cast[1], 0.6, 1.8) * height;
  art.oval(0, 0, art.spot(shadow, 0.8), width * 0.7, width * 0.13);
  art.oval(-cast[0] * reach * 0.6, cast[2] * reach * 0.2, art.spot(shadow, 0.65 * direct, 0.3), width * 0.4 + reach * 0.55 * Math.abs(cast[0]), width * 0.17);
}

const CROWN = [[0, -55, 22], [-21, -47, 15], [21, -48, 16], [6, -76, 16], [-13, -68, 16], [17, -64, 14], [-7, -40, 13], [10, -37, 12]];
const BUSH = [[-50, -36, 40], [45, -34, 38], [0, -56, 50]];

function leaves(art, { tone, pine, leaves: to }, leaf, masses, seed) {
  const tones = [[0.12, 1.15], [0.3, 0.5], [0.62, 0]].map(([deep, lit]) => tone(mix(leaf, pine, deep), lit, 0.03));
  art.group(art.ruffle(100, 9, 0.05), () => {
    for (const [x, y, r] of masses) art.oval(x, y, tones[2], r * 0.96);
    billow(art, random(seed), masses, to, tones, { buds: 10, twigs: 1, size: 0.42, fade: 0.1 });
  });
}

export function broadleaf(art, light, seed) {
  const side = light.sign * 4;
  shade(art, light, 60, 100);
  art.path("M-4.5 0q3-16-1-40h8q-3 24 3 40z", art.linear([side, 0], [-side, 0], [0, light.tone(BARK, 0.8)], [1, light.tone(BARK, 0)]));
  leaves(art, light, light.crown, CROWN, seed);
}

/** Limbs that fork until they are twigs. */
export function bareTree(art, light, seed) {
  shade(art, light, 40, 100);
  const rnd = random(seed);
  const limbs = times(6, () => "");
  const grow = (x, y, angle, long, level) => {
    const [a, b] = [x + Math.sin(angle) * long, y - Math.cos(angle) * long];
    limbs[level] += svg`M${x} ${y}Q${(x + a) / 2 + rnd(-2, 2)} ${(y + b) / 2} ${a} ${b}`;
    if (level < 5) for (const side of [-1, 1, rnd(-0.4, 0.4)].slice(0, level ? 2 : 3)) grow(a, b, angle * 0.85 + side * rnd(0.3, 0.6), long * rnd(0.68, 0.84), level + 1);
  };
  grow(0, 0, 0.03, 27, 0);
  limbs.forEach((d, level) => art.line(d, light.tone(BARK, 0.5 - level * 0.05, level * 0.03), 6.5 * 0.62 ** level));
}

export function bush(art, light, seed) {
  shade(art, light, 200, 60);
  leaves(art, light, light.leaf, BUSH, seed);
}

export function conifer(art, light, seed) {
  const rnd = random(seed);
  const side = light.sign * 17;
  const tone = (lit) => light.tone(light.pine, lit, 0.04);
  shade(art, light, 36, 100);
  art.path("M-1.8 0h3.6L0-40z", light.tone(BARK, 0.1));
  const fill = art.linear([side, 0], [-side, 0], [0, tone(1.1)], [0.45, tone(0.45)], [1, tone(0)]);
  times(9, (tier) => {
    const y = -7 - tier * 8.7;
    const bough = (drop) => poly([[0, y - 20], ...times(11, (j) => {
      const u = 1 - j / 5;
      return [(19 * (1 - tier / 9) ** 0.9 + 1.8) * u, y + drop - (j % 2 ? 2.2 : -0.8) + rnd(-0.6, 0.6) - Math.abs(u) * 2.2];
    })]);
    if (tier) art.path(bough(1.8), tone(-0.25), { opacity: 0.5 });
    art.path(bough(0), fill);
  });
}
