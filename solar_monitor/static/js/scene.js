/** The energy-flow illustration on Home (sky, array, house, grid, flows) and the phone readout under it. */

import { el, ICONS, icon, svgEl, svgText, uid } from "./dom.js";
import { fmtKw, fmtKwh, isNum, localHour } from "./format.js";
import { panelIssues } from "./panel-status.js";

const LAYOUTS = {
  wide: {
    w: 960,
    h: 400,
    ground: 330,
    sun: { x: 146, y: 90, r: 34, r1: 47, r2: 60 },
    duskSun: { x: 350, y: 352, r: 40 },
    moon: { x: 906, y: 70, r: 28 },
    clouds: [[150, 92, 1.25], [420, 56, 0.85], [780, 96, 1]],
    array: { cx: 142, face: [[58, 238], [226, 238], [248, 300], [36, 300]], posts: [86, 198], postW: 8 },
    house: { cx: 530, body: [462, 240, 136, 90], roof: [[444, 246], [530, 172], [616, 246]], chimney: [570, 188, 18, 40], door: [514, 280, 32, 50], windows: [[476, 260, 30, 28], [554, 260, 30, 28]] },
    tower: { cx: 852, base: 330, top: 150, peak: 126, legBase: 30, legTop: 8, arms: [[168, 44], [206, 32]] },
    solarPath: [258, 454, 300],
    gridPath: [606, 818, 300],
    chips: { solar: [350, 206], home: [530, 76], grid: [712, 206], h: 80 },
    labelY: 376,
    flowW: 8,
    badge: { y: 112, r: 36 },
    stars: [[48, 40, 1.6], [230, 34, 2], [300, 82, 1.4], [372, 30, 1.8], [610, 40, 1.6], [668, 96, 1.4], [720, 34, 2.2], [790, 70, 1.6], [940, 150, 1.6], [840, 30, 1.4], [92, 150, 1.4], [26, 220, 1.6], [430, 110, 1.3], [940, 250, 1.3]],
  },
  compact: {
    w: 400,
    h: 272,
    ground: 236,
    sun: { x: 58, y: 54, r: 22, r1: 31, r2: 41 },
    duskSun: { x: 128, y: 254, r: 22 },
    moon: { x: 352, y: 46, r: 18 },
    clouds: [[70, 56, 0.7], [250, 40, 0.5]],
    array: { cx: 67, face: [[27, 172], [107, 172], [119, 214], [15, 214]], posts: [38, 90], postW: 6 },
    house: { cx: 200, body: [164, 168, 72, 68], roof: [[152, 172], [200, 126], [248, 172]], chimney: [218, 136, 11, 24], door: [191, 204, 18, 32], windows: [[172, 182, 16, 15], [212, 182, 16, 15]] },
    tower: { cx: 333, base: 236, top: 112, peak: 94, legBase: 16, legTop: 5, arms: [[124, 25], [152, 19]] },
    solarPath: [124, 158, 222],
    gridPath: [242, 314, 222],
    chips: null,
    labelY: null,
    flowW: 6,
    badge: { y: 70, r: 26 },
    stars: [[24, 30, 1.2], [120, 22, 1.5], [168, 64, 1.1], [236, 26, 1.4], [270, 78, 1.1], [300, 30, 1.2], [384, 98, 1.2], [110, 96, 1.1], [20, 120, 1.2]],
  },
};

/** The scene switches to the wide layout (with value chips) from this holder width. */
const WIDE_SCENE_PX = 620;
/** A resting system during these local hours is drawn as cloudy rather than night. */
const CLOUDY_HOURS = [8, 16];
/** Below this solar output (kW) the sun is drawn setting. */
const DUSK_KW = 0.15;
/** Above this solar output (kW) solar is drawn as flowing. */
const FLOWING_KW = 0.01;
/** The chip label's color key and the gap after it. */
const CHIP_KEY_W = 22;
/** A chip's value text (number and unit) at full size, and the widest it may get before it shrinks to fit. */
const CHIP_VALUE_SIZE = 34;
const CHIP_UNIT_SIZE = 20;
const CHIP_VALUE_MAX_W = 170;

export function scenePhase(now) {
  if (now.state === "offline") return "offline";
  if (now.state === "waiting") return "waiting";
  const hour = localHour(now.now || Date.now() / 1000);
  if (now.state === "resting") return hour >= CLOUDY_HOURS[0] && hour < CLOUDY_HOURS[1] ? "cloudy" : "night";
  if ((now.solar_kw || 0) < DUSK_KW) return "dusk";
  return "day";
}

const isLive = (phase) => phase !== "offline" && phase !== "waiting";
const madeTodayMode = (now) => now.state === "resting" && now.today && isNum(now.today.production);

function flowWords(now) {
  return {
    solar: madeTodayMode(now) ? "Made today" : "Making",
    home: "Using",
    grid: { exporting: "Sending", importing: "Buying", idle: "Idle" }[now.grid_direction] || "Grid",
  };
}

function sceneLabel(now, phase) {
  if (phase === "offline") return "No connection to the solar system. No live numbers.";
  if (phase === "waiting") return "Waiting for the first reading.";
  const parts = [now.message || ""];
  parts.push(madeTodayMode(now) ? `Solar made ${fmtKwh(now.today.production)} kilowatt hours today` : `Solar making ${fmtKw(now.solar_kw)} kilowatts`);
  if (now.has_consumption) {
    parts.push(`home using ${fmtKw(now.home_kw)} kilowatts`);
    if (now.grid_direction === "exporting") parts.push(`sending ${fmtKw(now.grid_kw)} kilowatts to the grid`);
    else if (now.grid_direction === "importing") parts.push(`buying ${fmtKw(now.grid_kw)} kilowatts from the grid`);
  }
  return parts.filter(Boolean).join(" ");
}

/** Sky gradient, then stars and moon, the sun, the low sun, or clouds for the phase. */
function drawSky(svg, L, phase, id) {
  svg.append(
    svgEl("defs", {}, [
      svgEl("linearGradient", { id: `${id}-sky`, x1: 0, y1: 0, x2: 0, y2: 1 }, [
        svgEl("stop", { offset: "0", class: "sky-1" }),
        svgEl("stop", { offset: "0.62", class: "sky-2" }),
        svgEl("stop", { offset: "1", class: "sky-3" }),
      ]),
      svgEl("radialGradient", { id: `${id}-glow` }, [svgEl("stop", { offset: "0.35", class: "glow-1" }), svgEl("stop", { offset: "1", class: "glow-2" })]),
      svgEl("mask", { id: `${id}-moon` }, [
        svgEl("rect", { x: 0, y: 0, width: L.w, height: L.h, fill: "#fff" }),
        svgEl("circle", { cx: L.moon.x + L.moon.r * 0.5, cy: L.moon.y - L.moon.r * 0.32, r: L.moon.r * 0.88, fill: "#000" }),
      ]),
    ]),
    svgEl("rect", { x: 0, y: 0, width: L.w, height: L.h, fill: `url(#${id}-sky)` })
  );

  if (phase === "night" || phase === "dusk") {
    const stars = svgEl("g", { class: "stars" });
    L.stars.forEach(([x, y, r], i) => {
      if (phase === "dusk" && y > L.h * 0.3) return;
      stars.append(svgEl("circle", { cx: x, cy: y, r, class: i % 3 === 0 ? "star twinkle" : "star", style: `animation-delay:${(i % 5) * 0.7}s` }));
    });
    svg.append(stars, svgEl("circle", { cx: L.moon.x, cy: L.moon.y, r: L.moon.r, class: "moon", mask: `url(#${id}-moon)` }));
  }
  if (phase === "day") {
    const { x, y, r, r1, r2 } = L.sun;
    const rays = svgEl("g", { class: "sun-rays" });
    for (let i = 0; i < 12; i++) {
      const a = (i * Math.PI) / 6;
      rays.append(svgEl("line", { x1: x + Math.cos(a) * r1, y1: y + Math.sin(a) * r1, x2: x + Math.cos(a) * r2, y2: y + Math.sin(a) * r2 }));
    }
    svg.append(svgEl("circle", { cx: x, cy: y, r: r * 2.1, fill: `url(#${id}-glow)` }), rays, svgEl("circle", { cx: x, cy: y, r, class: "sun" }));
  }
  if (phase === "dusk") {
    const { x, y, r } = L.duskSun;
    svg.append(svgEl("circle", { cx: x, cy: y, r: r * 2.4, fill: `url(#${id}-glow)` }), svgEl("circle", { cx: x, cy: y, r, class: "sun sun-low" }));
  }
  if (phase === "cloudy") {
    for (const [cx, cy, s] of L.clouds) {
      svg.append(svgEl("path", { class: "cloud", d: `M${cx - 50 * s} ${cy + 16 * s}a${22 * s} ${22 * s} 0 0 1 ${10 * s}-${36 * s}a${30 * s} ${30 * s} 0 0 1 ${56 * s}-${6 * s}a${22 * s} ${22 * s} 0 0 1 ${34 * s} ${42 * s}Z` }));
    }
  }
}

/** The wide scene's value chips; "--" with an offline or waiting glyph when there are no live numbers. */
function drawChips(stage, L, now, phase) {
  const live = isLive(phase);
  const words = flowWords(now);
  const chips = svgEl("g", { class: `chips${live ? "" : " chips-off"}` });
  const off = live ? null : phase === "offline" ? "wifiOff" : "hourglass";
  if (!live) chips.append(sceneChip(L, "solar", "No data", "--", "", off));
  else if (madeTodayMode(now)) chips.append(sceneChip(L, "solar", words.solar, fmtKwh(now.today.production), "kWh"));
  else chips.append(sceneChip(L, "solar", words.solar, fmtKw(now.solar_kw), "kW"));
  if (now.has_consumption) {
    chips.append(live ? sceneChip(L, "home", words.home, fmtKw(now.home_kw), "kW") : sceneChip(L, "home", "No data", "--", "", off));
    chips.append(live ? sceneChip(L, "grid", words.grid, fmtKw(now.grid_kw), "kW") : sceneChip(L, "grid", "No data", "--", "", off));
  }
  stage.append(chips);
}

function drawNodeLabels(stage, L, now) {
  const labels = [[L.array.cx, "Solar"], [L.house.cx, "Home"]];
  if (now.has_consumption) labels.push([L.tower.cx, "Grid"]);
  for (const [x, text] of labels) stage.append(svgText({ x, y: L.labelY, "text-anchor": "middle", class: "node-label", "font-size": 24 }, text));
}

/** Phones have no chips in the scene: a badge over the house says why there are no numbers. */
function drawStatusBadge(svg, L, phase, shift) {
  const { y, r } = L.badge;
  const cx = L.house.cx + shift;
  const s = r * 1.15;
  const glyph = svgEl("svg", { x: cx - s / 2, y: y - s / 2, width: s, height: s, viewBox: "0 0 24 24", class: "scene-badge-icon" }, [svgEl("path", { d: ICONS[phase === "offline" ? "wifiOff" : "hourglass"] })]);
  svg.append(svgEl("circle", { cx, cy: y, r: r + 4, class: "scene-badge-ring" }), svgEl("circle", { cx, cy: y, r, class: `scene-badge tone-${phase === "offline" ? "serious" : "neutral"}` }), glyph);
}

/**
 * The whole scene for one layout. problems: panel sn to {tone, iconName} for problem cells;
 * panels: the panels sorted by number (one array cell each), or null when unknown.
 */
function buildScene(now, mode, problems, panels) {
  const L = LAYOUTS[mode];
  const phase = scenePhase(now);
  const live = isLive(phase);
  const svg = svgEl("svg", { viewBox: `0 0 ${L.w} ${L.h}`, class: `scene scene-${mode} phase-${phase}`, role: "img", "aria-label": sceneLabel(now, phase) });
  drawSky(svg, L, phase, uid("s"));

  svg.append(svgEl("rect", { x: 0, y: L.ground, width: L.w, height: L.h - L.ground, class: "ground" }));
  svg.append(svgEl("rect", { x: 0, y: L.ground, width: L.w, height: 4, class: "ground-edge" }));

  // Without a consumption meter there is no grid: center the array and the house instead.
  const stage = svgEl("g", { class: "stage" });
  const left = Math.min(...L.array.face.map((p) => p[0]));
  const right = Math.max(...L.house.roof.map((p) => p[0]));
  const shift = now.has_consumption ? 0 : L.w / 2 - (left + right) / 2;
  if (shift) stage.setAttribute("transform", `translate(${shift.toFixed(1)} 0)`);
  svg.append(stage);

  drawArray(stage, L, phase, live ? problems : null, panels);
  drawHouse(stage, L);
  if (now.has_consumption) drawTower(stage, L);

  drawFlow(stage, L, L.solarPath, "solar", solarFlowing(now, live), false, now.solar_kw);
  if (now.has_consumption) {
    const gridOn = live && (now.grid_direction === "exporting" || now.grid_direction === "importing");
    drawFlow(stage, L, L.gridPath, "grid", gridOn, now.grid_direction === "importing", now.grid_kw);
  }

  if (L.chips) drawChips(stage, L, now, phase);
  if (L.labelY) drawNodeLabels(stage, L, now);
  if (!live && !L.chips) drawStatusBadge(svg, L, phase, shift);
  return svg;
}

/** The array in the scene: one cell per real panel (when known), problem panels tinted. */
function drawArray(svg, L, phase, problems, panels) {
  const A = L.array;
  const [tl, tr, br, bl] = A.face;
  const g = svgEl("g", { class: "pv" });
  for (const px of A.posts) g.append(svgEl("rect", { x: px - A.postW / 2, y: br[1] - 2, width: A.postW, height: L.ground - br[1] + 2, class: "post" }));
  const face = A.face.map((p) => p.join(",")).join(" ");
  g.append(svgEl("polygon", { points: face, class: "pv-face" }));
  const rows = 2;
  const cols = panels ? Math.max(3, Math.min(10, Math.ceil(panels.length / rows))) : 4;
  const at = (u, v) => {
    const top = [tl[0] + (tr[0] - tl[0]) * u, tl[1] + (tr[1] - tl[1]) * u];
    const bottom = [bl[0] + (br[0] - bl[0]) * u, bl[1] + (br[1] - bl[1]) * u];
    return [top[0] + (bottom[0] - top[0]) * v, top[1] + (bottom[1] - top[1]) * v];
  };
  const alerts = [];
  if (panels && problems && problems.size) {
    panels.forEach((panel, index) => {
      const problem = problems.get(panel.sn);
      if (!problem) return;
      const i = index % cols;
      const j = Math.floor(index / cols);
      if (j >= rows) return;
      const quad = [at(i / cols, j / rows), at((i + 1) / cols, j / rows), at((i + 1) / cols, (j + 1) / rows), at(i / cols, (j + 1) / rows)];
      g.append(svgEl("polygon", { points: quad.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" "), class: "pv-dead" }));
      alerts.push({ quad, ...problem });
    });
  }
  let d = "";
  for (let i = 1; i < cols; i++) {
    const [x1, y1] = at(i / cols, 0);
    const [x2, y2] = at(i / cols, 1);
    d += `M${x1.toFixed(1)} ${y1}L${x2.toFixed(1)} ${y2}`;
  }
  const [mx1, my] = at(0, 0.5);
  const [mx2] = at(1, 0.5);
  d += `M${mx1} ${my}H${mx2}`;
  g.append(svgEl("path", { d, class: "pv-cells" }));
  if (phase === "day") {
    const w = tr[0] - tl[0];
    g.append(svgEl("polygon", { class: "pv-glare", points: `${tl[0] + w * 0.1},${tl[1] + 2} ${tl[0] + w * 0.3},${tl[1] + 2} ${tl[0] + w * 0.12},${br[1] - 2} ${bl[0] + w * 0.02},${br[1] - 2}` }));
  }
  g.append(svgEl("polygon", { points: face, class: "pv-frame" }));
  // Problem cells: dark (not lit) with the tile badge's outline color and glyph.
  for (const { quad, tone, iconName } of alerts) {
    const inset = L.flowW > 6 ? 2.5 : 1.5;
    const [p0, p1, p2, p3] = quad;
    const box = [[p0[0] + inset, p0[1] + inset], [p1[0] - inset, p1[1] + inset], [p2[0] - inset, p2[1] - inset], [p3[0] + inset, p3[1] - inset]];
    g.append(svgEl("polygon", { points: box.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" "), class: `pv-alert pv-alert-${tone}` }));
    const cx = (p0[0] + p1[0] + p2[0] + p3[0]) / 4;
    const cy = (p0[1] + p1[1] + p2[1] + p3[1]) / 4;
    const s = Math.min(p1[0] - p0[0], p3[1] - p0[1]) * 0.78;
    g.append(svgEl("svg", { x: cx - s / 2, y: cy - s / 2, width: s, height: s, viewBox: "0 0 24 24", class: `pv-glyph pv-alert-${tone}` }, [svgEl("path", { d: ICONS[iconName] })]));
  }
  svg.append(g);
}

function drawHouse(svg, L) {
  const H = L.house;
  const g = svgEl("g", { class: "house" });
  const [cx, cy, cw, ch] = H.chimney;
  g.append(svgEl("rect", { x: cx, y: cy, width: cw, height: ch, class: "chimney" }));
  const [bx, by, bw, bh] = H.body;
  g.append(svgEl("rect", { x: bx, y: by, width: bw, height: bh, class: "wall" }));
  g.append(svgEl("polygon", { points: H.roof.map((p) => p.join(",")).join(" "), class: "roof" }));
  const [dx, dy, dw, dh] = H.door;
  g.append(svgEl("rect", { x: dx, y: dy, width: dw, height: dh, rx: 3, class: "door" }));
  for (const [wx, wy, ww, wh] of H.windows) {
    g.append(svgEl("rect", { x: wx, y: wy, width: ww, height: wh, rx: 3, class: "win" }));
    g.append(svgEl("path", { d: `M${wx + ww / 2} ${wy}V${wy + wh}M${wx} ${wy + wh / 2}H${wx + ww}`, class: "win-bars" }));
  }
  svg.append(g);
}

function drawTower(svg, L) {
  const T = L.tower;
  const { cx, base, top, peak, legBase, legTop } = T;
  const xl = (y) => cx - legTop - ((legBase - legTop) * (y - top)) / (base - top);
  const xr = (y) => 2 * cx - xl(y);
  let d = `M${cx - legBase} ${base}L${cx - legTop} ${top}L${cx} ${peak}L${cx + legTop} ${top}L${cx + legBase} ${base}`;
  const lastArm = T.arms[T.arms.length - 1][0];
  const levels = [top, ...T.arms.map((a) => a[0]), (lastArm + base) / 2, base];
  for (let i = 0; i < levels.length - 1; i++) {
    const y0 = levels[i];
    const y1 = levels[i + 1];
    d += `M${xl(y0)} ${y0}L${xr(y1)} ${y1}M${xr(y0)} ${y0}L${xl(y1)} ${y1}`;
  }
  let wires = "";
  for (const [y, half] of T.arms) {
    d += `M${cx - half} ${y}H${cx + half}M${cx - half} ${y}v7M${cx + half} ${y}v7`;
    const sx = cx + half;
    wires += `M${sx} ${y + 7}Q${(sx + L.w) / 2} ${y + 30} ${L.w + 2} ${y + 10}`;
  }
  svg.append(svgEl("path", { d: wires, class: "wire" }), svgEl("path", { d, class: "pylon" }));
}

/** Solar is drawn as flowing only while the panels are awake; a resting system's meter noise is not power. */
function solarFlowing(now, live) {
  return Boolean(live) && now.state !== "resting" && (now.solar_kw || 0) > FLOWING_KW;
}

function drawFlow(svg, L, [x1, x2, y], kind, active, reverse, kw) {
  const g = svgEl("g", { class: `flowline flow-${kind}${active ? " is-on" : ""}` });
  g.append(svgEl("path", { d: `M${x1} ${y}H${x2}`, class: "track", "stroke-width": L.flowW + 6 }));
  if (active) {
    const [a, b] = reverse ? [x2, x1] : [x1, x2];
    const duration = Math.max(0.55, 1.5 - 0.3 * (kw || 0));
    g.append(svgEl("path", { d: `M${a} ${y}H${b}`, class: "flow", "stroke-width": L.flowW, style: `animation-duration:${duration.toFixed(2)}s` }));
    const dir = b > a ? 1 : -1;
    const s = L.flowW * 1.3;
    const tip = b - dir * 2;
    g.append(svgEl("path", { d: `M${tip - dir * s} ${y - s}L${tip} ${y}L${tip - dir * s} ${y + s}`, class: "chev", "stroke-width": L.flowW * 0.62 }));
  }
  svg.append(g);
}

/** A value chip in the wide scene. glyph: an icon name drawn in place of the color key (no live numbers). */
function sceneChip(L, kind, word, value, unit, glyph = null) {
  const [cx, top] = L.chips[kind];
  const h = L.chips.h;
  const labelSize = 20;
  const fullW = value.length * CHIP_VALUE_SIZE * 0.58 + (unit ? 6 + unit.length * CHIP_UNIT_SIZE * 0.62 : 0);
  // Full-precision numbers ("6.856726") are long: the value shrinks rather than run into the house.
  const shrink = Math.min(1, CHIP_VALUE_MAX_W / fullW);
  const valueSize = CHIP_VALUE_SIZE * shrink;
  const unitSize = CHIP_UNIT_SIZE * shrink;
  const labelW = word.length * labelSize * 0.56;
  const valueW = fullW * shrink;
  const w = Math.round(Math.max(labelW + CHIP_KEY_W, valueW) + 40);
  const g = svgEl("g", { class: `chip chip-${kind}`, "data-cx": cx });
  g.append(svgEl("rect", { x: cx - w / 2, y: top, width: w, height: h, rx: 20, class: "chip-bg" }));
  const startX = cx - (CHIP_KEY_W + labelW) / 2;
  if (glyph) {
    g.append(svgEl("svg", { x: startX - 3, y: top + 15, width: 20, height: 20, viewBox: "0 0 24 24", class: "key chip-glyph" }, [svgEl("path", { d: ICONS[glyph] })]));
  } else {
    g.append(svgEl("circle", { cx: startX + 7, cy: top + 25, r: 7, class: `key key-${kind}` }));
  }
  g.append(svgText({ x: startX + CHIP_KEY_W, y: top + 32, class: "chip-label", "font-size": labelSize }, word));
  const valueText = svgText({ x: cx, y: top + 67, "text-anchor": "middle", class: "chip-value", "font-size": valueSize }, value);
  if (unit) {
    const unitSpan = svgEl("tspan", { class: "chip-unit", "font-size": unitSize, dx: 6 });
    unitSpan.textContent = unit;
    valueText.append(unitSpan);
  }
  g.append(valueText);
  return g;
}

/** Shrink a chip's value text to CHIP_VALUE_MAX_W if it is wider at full size; returns its width. */
function fitChipValue(value) {
  const unit = value.querySelector(".chip-unit");
  value.setAttribute("font-size", CHIP_VALUE_SIZE);
  if (unit) unit.setAttribute("font-size", CHIP_UNIT_SIZE);
  const fullW = value.getComputedTextLength();
  if (fullW <= CHIP_VALUE_MAX_W) return fullW;
  const shrink = CHIP_VALUE_MAX_W / fullW;
  value.setAttribute("font-size", CHIP_VALUE_SIZE * shrink);
  if (unit) unit.setAttribute("font-size", CHIP_UNIT_SIZE * shrink);
  return value.getComputedTextLength();
}

/** Size each chip to its measured text once the scene is in the document. */
function fitChips(svg) {
  for (const chip of svg.querySelectorAll(".chip")) {
    const label = chip.querySelector(".chip-label");
    const value = chip.querySelector(".chip-value");
    const labelW = label.getComputedTextLength();
    const valueW = labelW ? fitChipValue(value) : 0;
    if (!labelW || !valueW) continue;
    const cx = Number(chip.dataset.cx);
    const w = Math.max(labelW + CHIP_KEY_W, valueW) + 40;
    const rect = chip.querySelector(".chip-bg");
    rect.setAttribute("x", cx - w / 2);
    rect.setAttribute("width", w);
    const startX = cx - (labelW + CHIP_KEY_W) / 2;
    const key = chip.querySelector(".key");
    if (key.tagName === "circle") key.setAttribute("cx", startX + 7);
    else key.setAttribute("x", startX - 3);
    label.setAttribute("x", startX + CHIP_KEY_W);
  }
}

/** The phone readout under the compact scene: solar, home and grid values with flow arrows. */
function buildReadout(box, now) {
  const live = isLive(scenePhase(now));
  const words = flowWords(now);
  const cell = (kind, name, value, unit, word) =>
    el("div", { className: `ro ro-${kind}` }, [
      el("span", { className: "ro-name" }, [el("span", { className: `key key-${kind}`, "aria-hidden": "true" }), name]),
      el("span", { className: "ro-value" }, live ? [value, el("span", { className: "unit", text: unit })] : ["--"]),
      el("span", { className: "ro-word", text: live ? word : "No data" }),
    ]);
  const arrow = (name, slot) => el("span", { className: `ro-arrow ro-arrow-${slot}`, "aria-hidden": "true" }, [icon(name)]);
  const children = [
    madeTodayMode(now)
      ? cell("solar", "Solar", fmtKwh(now.today.production), "kWh", words.solar)
      : cell("solar", "Solar", fmtKw(now.solar_kw), "kW", words.solar),
  ];
  if (now.has_consumption) {
    children.push(cell("home", "Home", fmtKw(now.home_kw), "kW", words.home), cell("grid", "Grid", fmtKw(now.grid_kw), "kW", words.grid));
    if (solarFlowing(now, live)) children.push(arrow("arrowRight", 1));
    if (live && now.grid_direction === "exporting") children.push(arrow("arrowRight", 2));
    if (live && now.grid_direction === "importing") children.push(arrow("arrowLeft", 2));
  }
  box.className = `readout${now.has_consumption ? "" : " readout-solo"}`;
  box.replaceChildren(...children);
}

/** Panels the scene marks on the array (not while offline): sn to {tone, iconName}. */
function sceneProblems(panelsData) {
  if (!panelsData || !panelsData.panels.length || panelsData.state === "offline") return null;
  return new Map(panelIssues(panelsData).filter((issue) => issue.tone !== "neutral").map((issue) => [issue.panel.sn, { tone: issue.tone, iconName: issue.icon }]));
}

const sceneMode = (holder) => (holder.clientWidth >= WIDE_SCENE_PX ? "wide" : "compact");

/** Everything about the scene but its numbers: when this is unchanged, new numbers can be written in place. */
function sceneShape(now, mode) {
  const phase = scenePhase(now);
  return [mode, phase, now.has_consumption, madeTodayMode(now), now.grid_direction, solarFlowing(now, isLive(phase))].join("|");
}

/** Draw the scene for /api/now into holder (wide or compact by its width) and fill or hide the phone readout. */
export function drawScene(holder, readout, now, panelsData) {
  if (!now) return;
  const mode = sceneMode(holder);
  const panels = panelsData && panelsData.panels.length ? [...panelsData.panels].sort((a, b) => a.number - b.number) : null;
  const svg = buildScene(now, mode, sceneProblems(panelsData), panels);
  holder.replaceChildren(svg);
  holder.dataset.shape = sceneShape(now, mode);
  fitChips(svg);
  readout.hidden = mode !== "compact";
  if (mode === "compact") buildReadout(readout, now);
}

/**
 * Show new power numbers (a live reading). When only the numbers changed they are written into the
 * drawn scene, so the flow animations keep running smoothly; otherwise the scene is drawn again.
 */
export function updateScene(holder, readout, now, panelsData) {
  if (!now) return;
  const mode = sceneMode(holder);
  const svg = holder.querySelector("svg.scene");
  if (!svg || holder.dataset.shape !== sceneShape(now, mode)) {
    drawScene(holder, readout, now, panelsData);
    return;
  }
  const phase = scenePhase(now);
  svg.setAttribute("aria-label", sceneLabel(now, phase));
  const values = { home: fmtKw(now.home_kw), grid: fmtKw(now.grid_kw) };
  if (!madeTodayMode(now)) values.solar = fmtKw(now.solar_kw);
  for (const [kind, text] of Object.entries(values)) {
    const chipValue = svg.querySelector(`.chip-${kind} .chip-value`);
    if (chipValue && chipValue.firstChild) chipValue.firstChild.nodeValue = text;
    const readoutValue = readout.querySelector(`.ro-${kind} .ro-value`);
    if (readoutValue && readoutValue.firstChild) readoutValue.firstChild.nodeValue = text;
  }
  fitChips(svg);
}
