/** Colors, random numbers, SVG drawings and the camera. */

import { svgEl } from "../dom.js";

export const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
export const clamp = (v, low = 0, high = 1) => Math.min(high, Math.max(low, v));
export const ramp = (v, from, to) => clamp((v - from) / (to - from));
export const times = (count, make) => Array.from({ length: count }, (_, i) => make(i));
/** Hex numbers as [r, g, b]. */
export const colors = (list) => list.split(" ").map((hex) => [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16)));

const text = (v) => (typeof v === "number" ? Math.round(v * 100) / 100 : Array.isArray(v) ? `rgb(${v.map((c) => Math.round(clamp(c, 0, 255)))})` : v);
/** The text of a path or transform, with round numbers. */
export const svg = (parts, ...values) => parts.reduce((out, part, i) => out + text(values[i - 1]) + part);

/** Random numbers, the same in every drawing. */
export function random(seed) {
  let state = seed * 133094633;
  return (low = 0, high = 1) => low + ((high - low) * (state = (state * 16807) % 2147483647)) / 2147483647;
}

export const poly = (points, end = "Z") => `M${points.map(([x, y]) => svg`${x} ${y}`).join("L")}${end}`;

let serial = 0;
const written = (attrs) => Object.fromEntries(Object.entries(attrs).map(([name, value]) => [name, text(value)]));

/** One flat layer of shapes with their gradients and filters. */
export class Sheet {
  defs = svgEl("defs");
  known = {};

  constructor({ w, h }) {
    this.svg = svgEl("svg", { viewBox: `0 0 ${w} ${h}`, "aria-hidden": "true" }, [this.defs]);
    this.root = this.svg;
  }

  add(tag, attrs) {
    const node = svgEl(tag, written(attrs));
    this.root.append(node);
    return node;
  }

  /** What draw adds goes into this node. */
  within(node, draw) {
    const { root } = this;
    this.root = node;
    draw();
    this.root = root;
  }

  group(attrs, draw) {
    this.within(this.add("g", attrs), draw);
  }

  /** Draw something of 100 units at a point, in another size. */
  place(x, y, size, draw) {
    this.group({ transform: svg`translate(${x} ${y}) scale(${size / 100})` }, draw);
  }

  path(d, fill, more) {
    this.add("path", { d, fill, ...more });
  }

  line(d, stroke, width, more) {
    this.path(d, "none", { stroke, "stroke-width": width, ...more });
  }

  oval(cx, cy, fill, rx, ry = rx) {
    this.add("ellipse", { cx, cy, rx, ry, fill });
  }

  /** The address of a gradient, filter, clip or mask with these parts as [tag, attributes]; the same one is made once. */
  define(tag, attrs, parts) {
    const key = JSON.stringify([tag, attrs, parts]);
    if (!this.known[key]) {
      const id = `art${++serial}`;
      this.known[key] = `url(#${id})`;
      this.within(this.defs, () => this.within(this.add(tag, { id, ...attrs }), () => parts.forEach((part) => this.add(...part))));
    }
    return this.known[key];
  }

  /** stops: [offset, color, opacity]. */
  gradient(kind, attrs, stops) {
    return this.define(`${kind}Gradient`, attrs, stops.map(([offset, color, alpha = 1]) => ["stop", { offset, "stop-color": color, "stop-opacity": alpha }]));
  }

  linear([x1, y1], [x2, y2], ...stops) {
    return this.gradient("linear", { gradientUnits: "userSpaceOnUse", x1, y1, x2, y2 }, stops);
  }

  /** Fills an oval as a soft spot of light or shadow. */
  spot(color, alpha, core = 0) {
    return this.gradient("radial", {}, [[core, color, alpha], [(1 + core) / 2, color, alpha * 0.36], [1, color, 0]]);
  }

  clip(d) {
    return { "clip-path": this.define("clipPath", {}, [["path", { d }]]) };
  }

  filter(...steps) {
    return { filter: this.define("filter", { x: -0.2, y: -0.2, width: 1.4, height: 1.4 }, steps) };
  }

  blur(size) {
    return this.filter(["feGaussianBlur", { stdDeviation: size }]);
  }

  /** Roughen edges. grain: how fine, strength: how far, in parts of size. */
  ruffle(size, grain, strength) {
    return this.filter(noise([(grain / size).toFixed(3)], 3, 4), ["feDisplacementMap", { in: "SourceGraphic", scale: size * strength, xChannelSelector: "R", yChannelSelector: "G" }]);
  }

  done(name = "") {
    this.svg.setAttribute("class", `layer ${name}`);
    return this.svg;
  }
}

export const noise = (frequency, numOctaves, seed) => ["feTurbulence", { type: "fractalNoise", baseFrequency: frequency.join(" "), numOctaves, seed }];

/** One true perspective for all on the plain, seen from 5 meters up. Lengths are meters. */
export function camera({ w, horizon, focal }) {
  /** Pixels of a meter where the ground is at y. */
  const scale = (y) => (y - horizon) / 5;
  /** An object at a point of the picture: maps its [right, up, forward] to the picture. */
  const stand = (x, y, angle) => {
    const [z, c, s] = [focal / scale(y), Math.cos(angle), Math.sin(angle)];
    const turn = ([a, b, f]) => [a * c - f * s, b, -a * s - f * c];
    const at = (p) => {
      const [dx, dy, dz] = turn(p);
      const near = focal / (z + dz);
      return [w / 2 + (((x - w / 2) * z) / focal + dx) * near, horizon + (5 - dy) * near];
    };
    /** Where the light past a point meets the ground. */
    at.shadow = ([a, b, f], [sx, sy, sz]) => at([a - ((sx * c - sz * s) * b) / sy, 0, f + ((sx * s + sz * c) * b) / sy]);
    at.facing = (normal, sun) => Math.max(0, turn(normal).reduce((sum, v, i) => sum + v * sun[i], 0));
    return at;
  };
  return { scale, stand };
}
