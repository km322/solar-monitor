/** The light of a moment, from one sun or moon. */

import { colors, mix, ramp } from "./paint.js";

/** By height of the sun: sky (high, middle, low), direct light, air, haze, clouds (lit, body, shaded). */
const HOURS = [
  [-14, "0a1230 152450 2f4274 475062 39435f 26365f 6f82b4 33436f 1a2547"],
  [-5, "1f2a5c 64548f e08a72 6a4a5c 5a5688 7d668f f0957f 8a638f 443f72"],
  [2, "44619c d3a0a0 ffcb86 c4703a 8b7ba2 e2a893 ffd9a0 eb9f8c 80709c"],
  [16, "4f8fcb a5cbe2 fae6c4 9c7a48 a3aec4 d9dcd2 fffaf0 f4efec a6b1cc"],
  [45, "2f7ecb 74b4e6 dceef6 83735a adbbd0 c3dbe8 ffffff f3f8fd 93b1d2"],
];
/** The same under closed clouds at noon. */
const DECK = "8a97a6 abb6c0 d9dddc 1c1a16 c2c8cf c2cacf e6eaed bac3cc 8794a3";
/** Grass, dry grass, leaves, flowers, needles, crowns. */
const SEASONS = {
  spring: "a3cf6e d6dc8c 8cc063 f6cfd6 4f8a63 f4b9cb",
  summer: "9cc265 e0d489 6aa352 f4e3a0 43795a 6aa352",
  autumn: "b4ae66 dcc07c c08a48 e8b25c 4d7a5c e2873a",
  winter: "abb08e d5cfb0 9a9678 dcd9c4 517867 8a6f58",
};

const unit = (v) => v.map((n) => n / Math.hypot(...v));

/** moonX: where the light comes from when the sun is down. */
export function daylight({ sun: { height, x }, clouds, season }, moonX) {
  const next = Math.max(1, HOURS.findIndex(([h]) => h >= Math.min(height, 45)));
  const [[from, before], [to, after]] = [HOURS[next - 1], HOURS[next]];
  const deck = ramp(clouds, 0.5, 1);
  const gray = colors(DECK).map((c) => mix([18, 27, 52], c, 0.18 + 0.82 * ramp(height, -9, 14)));
  const later = colors(after);
  const [high, middle, low, sun, air, haze, ...cloud] = colors(before).map((c, i) => mix(mix(c, later[i], ramp(height, from, to)), gray[i], deck));
  const [grass, straw, leaf, bloom, pine, crown] = colors(SEASONS[season]);
  const night = 1 - ramp(height, -9, -2);
  const dark = night > 0.5;
  const glow = (1 - ramp(height, 4, 22)) * (1 - night) * (1 - deck);
  const side = (dark ? moonX : x) - 0.5;
  const up = Math.sin((Math.max(dark ? 38 : height, 7) * Math.PI) / 180);
  /** A surface in this light. lit: 0 in shade to 1. far: 0 near to 1 lost in haze. */
  const tone = (surface, lit = 0.6, far = 0) => mix(surface.map((v, i) => Math.min(255, (v / 255) * (air[i] + sun[i] * lit * 1.15))), haze, far);
  return {
    high, middle, low, haze, cloud, grass, straw, leaf, bloom, pine, crown, season, night, deck, dark, glow, tone,
    shadow: tone(mix(grass, pine, 0.75), 0),
    fair: !dark && !deck,
    lamps: 1 - ramp(height, 2, 10),
    direct: (1 - deck) * (1 - 0.35 * night),
    sign: side < 0 ? -1 : 1,
    /** Directions to the light: for surfaces and shadows in space, for clouds and leaves in the plane. */
    to: unit([side * 2.1, up, glow - 0.5]),
    cast: unit([side * 2.1, Math.max(up, 0.36), 0.12 + glow * 0.2]),
    above: unit([side * 0.45, dark ? -1 : 0.34 - height / 38]),
    leaves: unit([side * 1.7, -up - 0.2]),
  };
}
