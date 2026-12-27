/** The sky: air, sun, moon, stars, clouds, mist and birds. */

import { el, uid } from "../dom.js";
import { colors, mix, noise, ramp, random, Sheet, svg, times } from "./paint.js";

const [WHITE, DISC, DUST, STAR] = colors("ffffff fffcf1 96928a e9eeff");

/** Paint masses [x, y, r] with small lobes on their upper rims: clouds, crowns, bushes. */
export function billow(art, rnd, masses, light, tones, { buds = 8, twigs = 1, size = 0.38, fade = 0 } = {}) {
  const depth = ([x, y]) => -x * light[0] - y * light[1];
  const depths = masses.map(depth);
  const at = (t) => (t < 0.5 ? mix(tones[0], tones[1], t * 2) : mix(tones[1], tones[2], t * 2 - 1));
  const place = { cx: 0.5 + light[0] * 0.17, cy: 0.5 + light[1] * 0.17, r: 0.78 };
  const fills = times(6, (i) => art.gradient("radial", place, [[0.1, at(i * 0.12)], [0.42, at(i * 0.13 + 0.06)], [0.68, at(i * 0.12 + 0.4), Math.max(fade, 0.85)], [0.92, at(i * 0.08 + 0.62), fade]]));
  const lobe = ([x, y], r, shade) => art.oval(x, y, fills[Math.round(shade * 5)], r);
  const reach = ([x, y], angle, far) => [x + Math.cos(angle) * far, y + Math.sin(angle) * far];
  for (const mass of [...masses].sort((a, b) => a[1] - b[1])) {
    const shade = ramp(depth(mass), Math.min(...depths), Math.max(...depths));
    times(buds, (i) => {
      const turn = ((i + rnd(0.1, 0.9)) / buds) * 2 - 1;
      const angle = turn * 2.3 - Math.PI / 2;
      const r = mass[2] * size * rnd(0.7, 1.35) * (1 - 0.35 * Math.abs(turn));
      const bud = reach(mass, angle, mass[2] - r * 0.45);
      times(twigs, () => {
        const small = r * rnd(0.45, 0.7);
        lobe(reach(bud, angle + rnd(-1.1, 1.1), r - small * 0.45), small, shade * 0.85);
      });
      lobe(bud, r, shade * 0.85);
    });
    lobe(mass, mass[2], shade);
  }
}

export function air(L, light) {
  const { w, h, horizon, sun: [x, y] } = L;
  const art = new Sheet(L);
  const box = `M0 0H${w}V${h}H0Z`;
  art.path(box, art.linear([0, 0], [0, horizon], [0, light.high], [0.55, light.middle], [1, light.low]));
  art.oval(x, y, art.spot(mix(light.low, light.cloud[0], 0.5), 0.75 * (1 - light.night) * (1 - light.deck * 0.65)), w * 0.75, h * 0.7);
  if (light.fair && !light.glow) {
    const ice = art.filter(noise([(1.5 / w).toFixed(4), (6 / horizon).toFixed(3)], 5, 11), ["feColorMatrix", { values: "0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 3.4 0 0 0 -1.55" }]);
    const veil = art.gradient("radial", { cx: 0.62, cy: 0.22, r: 0.5 }, [[0, WHITE, 0.65], [0.5, WHITE, 0.4], [1, WHITE, 0]]);
    art.group({ mask: art.define("mask", {}, [["path", { d: box, fill: veil }]]) }, () =>
      art.path(svg`M${w * 0.01} ${-horizon * 0.24}h${w * 1.07}v${horizon * 1.29}h${-w * 1.07}z`, WHITE, { transform: "rotate(-9)", ...ice })
    );
  }
  return art.done();
}

export function sunshine(L, { low, glow, deck }) {
  const { k, sun: [x, y] } = L;
  const art = new Sheet(L);
  const [clear, hot] = [1 - deck, mix(DISC, low, glow * 0.3)];
  art.oval(x, y, art.spot(mix(hot, low, glow / 2), clear / 2), k * 8.5);
  art.oval(x, y, art.spot(hot, 0.95 * clear, 0.22), k * 3.2);
  art.oval(x, y, art.gradient("radial", {}, [[0.84, hot, clear], [1, hot, 0]]), k * 1.25);
  return art.done("breathe");
}

/** phase: 0 new, 0.5 full, 1 new again. */
export function moonAndStars(L, light, phase) {
  const { w, k, horizon, moon: [x, y] } = L;
  const art = new Sheet(L);
  const rnd = random(31);
  const sow = (target, count, low, high) => times(count, () => {
    const star = [rnd(0, w), rnd() ** 1.3 * horizon * 0.86];
    const [color, size] = [mix(light.middle, STAR, rnd(0.4, 1)), rnd(low, high)];
    if (Math.hypot(star[0] - x, star[1] - y) > 2 * k) target.oval(...star, color, size);
  });
  art.line(svg`M${w * 0.12} ${horizon}Q${w * 0.3} ${horizon * 0.4} ${w * 0.62} ${-k * 2}`, STAR, k * 3.4, { opacity: 0.09, ...art.blur(k * 1.2) });
  sow(art, 60 + w / 10, 0.2, 0.8);
  const r = k * 1.27;
  const bulge = Math.cos(phase * 2 * Math.PI) * r;
  const waxing = phase < 0.5;
  const lit = svg`M${x} ${y - r}A${r} ${r} 0 0 ${+waxing} ${x} ${y + r}A${Math.abs(bulge)} ${r} 0 0 ${+(bulge > 0 !== waxing)} ${x} ${y - r}Z`;
  art.oval(x, y, art.spot(light.cloud[0], 0.2 + 0.45 * Math.sin(phase * Math.PI)), r * 6);
  art.oval(x, y, mix(mix(light.high, light.middle, 0.5), light.cloud[0], 0.1), r);
  art.path(lit, DISC);
  const dust = art.spot(DUST, 0.5, 0.45);
  art.group(art.clip(lit), () => {
    for (const [dx, dy, size] of [[0.28, -0.34, 0.31], [0.56, 0, 0.2], [0.16, 0.12, 0.36], [0.42, 0.42, 0.24]]) art.oval(x + dx * r, y + dy * r, dust, size * r);
  });
  const twinkling = new Sheet(L);
  sow(twinkling, 16 + w / 35, 0.6, 1.1);
  return [art.done(), twinkling.done("twinkle")];
}

/** A layer that drifts one round and starts again: its end looks like its start. put(x, reach, draw) draws where it can be seen. */
function drifting({ w, h }, seconds, fill) {
  const art = new Sheet({ w: w * 2.6, h });
  const round = w * 1.3;
  fill(art, round, (x, reach, draw) => {
    const [first, ...copies] = [-1, 0, 1, 2].map((turn) => x + turn * round).filter((place) => place > -reach && place < w + round + reach);
    const id = uid("cloud");
    art.group({ id }, () => draw(first));
    for (const place of copies) art.add("use", { href: `#${id}`, x: place - first });
  });
  return el("div", { className: "drift", style: `animation-duration:${seconds}s` }, [art.done()]);
}

/** Clouds, far to near: seed, height, size, cover from which they come, count, haze, seconds of a round. */
const FLEETS = [[6, 0.66, 0.62, 0.05, 5, 0.34, 420], [14, 0.4, 1, 0.3, 3, 0.12, 280], [21, 0.16, 1.35, 0.55, 4, 0, 190]];

export const clouds = (L, light, cover) => FLEETS.map(([seed, high, large, from, most, haze, seconds]) => {
  const amount = ramp(cover, from - 0.12, from + 0.5);
  if (!amount) return null;
  const tones = light.cloud.map((c) => mix(c, light.haze, haze));
  const count = Math.ceil(most * (0.35 + amount * 0.65) * (1 + light.deck * 0.5));
  return drifting(L, seconds, (art, round, put) => times(count, (i) => {
    const rnd = random(seed + i * 9);
    const size = L.k * 8.5 * large * rnd(0.6, 1.1) * (0.7 + amount * 0.3) * (1 + light.deck * 0.6);
    const x = ((i + rnd(0.2, 0.8)) / count) * round;
    const y = L.horizon * (high + rnd(-0.1, 0.12) - light.deck * 0.08);
    put(x, size * 1.3, (place) => art.place(place, y, size, () => cloud(art, rnd, tones, light)));
  }));
});

/** Towers on a flat, shaded base. */
function cloud(art, rnd, tones, { above, deck }) {
  const masses = [];
  const peak = rnd(-0.4, 0.3);
  times(9, (i) => {
    const u = i / 4 - 1;
    const bell = Math.exp(-(((u - peak) / 0.5) ** 2));
    const [x, r] = [Math.sin(u * 1.45) * 80, (11 + 13 * bell) * rnd(0.85, 1.2)];
    masses.push([x, -r * 0.7, r]);
    if (bell > 0.3) masses.push([x + rnd(-6, 6), -r - 20 * bell, r * rnd(0.8, 1.05)]);
    if (bell > 0.75) masses.push([peak * 70 + rnd(-12, 12), -r - rnd(32, 42), r * rnd(0.6, 0.85)]);
  });
  const top = Math.min(...masses.map(([, y, r]) => y - r));
  const floor = times(9, () => svg`q-16 ${rnd(-6, 12)} -32 0`).join("");
  const body = masses.map(([x, y, r]) => svg`M${x - r} ${y}a${r} ${r} 0 1 1 ${2 * r} 0a${r} ${r} 0 1 1 ${-2 * r} 0`).join("");
  const [from, to] = above[1] < 0 ? [top * 0.55, 0] : [top * 0.3, top];
  art.group(deck < 0.5 ? art.ruffle(100, 2.6, 0.1) : art.blur(deck * 1.8), () => art.group(art.clip(`M140-200V0${floor}V-200Z`), () => {
    art.path(body, tones[1]);
    billow(art, rnd, masses, above, tones, deck < 0.5 ? {} : { buds: 5, twigs: 0, size: 0.46 });
    art.path("M-120-110h240v120h-240Z", art.linear([0, from], [0, to], [0, tones[2], 0], [1, tones[2], 0.8]), art.clip(body));
  }));
}

export const mist = (L, light) => drifting(L, 210, (art, round, put) => {
  const fill = art.spot(light.haze, 0.6, 0.25);
  for (const [x, y, wide] of [[-0.1, 3, 9], [0.24, -0.4, 13], [0.45, 4.6, 12], [0.7, 0.4, 11]]) put(x * round, wide * L.k, (place) => art.oval(place, L.horizon + y * L.k, fill, wide * L.k, L.k));
});

export function birds(L, light) {
  const { w, k, horizon } = L;
  const art = new Sheet(L);
  const rnd = random(8);
  times(5, (i) => art.place(w * 0.1 + (i + rnd(-0.3, 0.3)) * k * 1.4, horizon * 0.36 + rnd() * k, rnd(0.38, 0.55) * k, () => art.line("M0 0q60-25 100 36q35-62 100-42", light.tone(DUST, 0), 20)));
  return art.done("fly");
}
