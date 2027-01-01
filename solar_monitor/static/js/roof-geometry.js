/**
 * Where things are on the roof drawing. Pure numbers, no DOM.
 *
 * A section's grid is as seen from the ground in front of the slope: columns to the right, rows down the slope. From
 * above with north up, it is upright for a slope that goes down to the south, and turned clockwise for any other.
 */

/** A home solar panel, and the space between two, in metres. */
const SHORT_SIDE = 1.0;
const LONG_SIDE = 1.7;
const GAP = 0.03;
/** How far a section's roof reaches past its panels, and the room next to it for its name, in metres. */
const ROOF_EDGE = 0.35;
const NAME_ROOM = 1.2;
/** Metres that a section moves out at a time to find a free place. */
const SETTLE_STEP = 0.25;
const EPSILON = 1e-6;

const radians = (degrees) => (degrees * Math.PI) / 180;

/** Degrees clockwise that a section's grid is turned on the drawing. */
export const turnOf = (section) => (section.faces + 180) % 360;

/** One panel of a section as seen from above: the slope makes it shorter from top to bottom. */
export function panelSize({ panels, tilt }) {
  const [width, height] = panels === "portrait" ? [SHORT_SIDE, LONG_SIDE] : [LONG_SIDE, SHORT_SIDE];
  return { width, height: height * Math.cos(radians(tilt)) };
}

function pitch(section) {
  const { width, height } = panelSize(section);
  return { width: width + GAP, height: height + GAP };
}

/** The first and last row and column of the cells; one place when there are none. */
export function gridBox(cells) {
  if (!cells.length) return { top: 0, bottom: 0, left: 0, right: 0 };
  const rows = cells.map((cell) => cell.row);
  const cols = cells.map((cell) => cell.col);
  return { top: Math.min(...rows), bottom: Math.max(...rows), left: Math.min(...cols), right: Math.max(...cols) };
}

/** A section's piece of roof, in metres: across the slope, and down it as seen from above. */
export function roofSize(section) {
  const box = gridBox(section.cells);
  const step = pitch(section);
  return {
    width: (box.right - box.left + 1) * step.width - GAP + 2 * ROOF_EDGE,
    height: (box.bottom - box.top + 1) * step.height - GAP + 2 * ROOF_EDGE,
  };
}

/** The middle of a grid spot, in metres from the section's centre: across to the right, and down the slope. */
export function spotOffset(section, { row, col }) {
  const box = gridBox(section.cells);
  const step = pitch(section);
  return { across: (col - (box.left + box.right) / 2) * step.width, down: (row - (box.top + box.bottom) / 2) * step.height };
}

/** From metres across and down a section to metres east and north on the drawing. */
export function toDrawing(section, { across, down }) {
  const turn = radians(turnOf(section));
  return {
    x: section.x + across * Math.cos(turn) - down * Math.sin(turn),
    y: section.y - across * Math.sin(turn) - down * Math.cos(turn),
  };
}

/** The row and column (with fractions) of a point on the drawing. */
export function toGrid(section, { x, y }) {
  const turn = radians(turnOf(section));
  const east = x - section.x;
  const south = section.y - y;
  const box = gridBox(section.cells);
  const step = pitch(section);
  return {
    row: (south * Math.cos(turn) - east * Math.sin(turn)) / step.height + (box.top + box.bottom) / 2,
    col: (east * Math.cos(turn) + south * Math.sin(turn)) / step.width + (box.left + box.right) / 2,
  };
}

/** The step in a section's grid that goes the most towards a direction on the screen. */
export function gridStep(section, { right, down }) {
  const turn = radians(turnOf(section));
  const col = right * Math.cos(turn) + down * Math.sin(turn);
  const row = down * Math.cos(turn) - right * Math.sin(turn);
  return Math.abs(col) >= Math.abs(row) ? { row: 0, col: Math.sign(col) } : { row: Math.sign(row), col: 0 };
}

/** The signs to sort rows and columns by, for panels in the order one reads them on the drawing: from the top left. */
export function readingSigns(section) {
  const turn = radians(turnOf(section));
  const sign = (value) => (value > -EPSILON ? 1 : -1);
  return { row: sign(Math.cos(turn) - Math.sin(turn)), col: sign(Math.cos(turn) + Math.sin(turn)) };
}

/** The section with other cells, counted from row and column 0, while everything stays where it is on the roof. */
export function withCells(section, cells) {
  if (!cells.length) return { ...section, cells };
  const box = gridBox(cells);
  const centre = toDrawing(section, spotOffset(section, { row: (box.top + box.bottom) / 2, col: (box.left + box.right) / 2 }));
  return { ...section, ...centre, cells: cells.map((cell) => ({ ...cell, row: cell.row - box.top, col: cell.col - box.left })) };
}

/** The corners of a section's roof on the drawing, with room added at the sides and below; never above, at the ridge. */
function corners(section, room = 0) {
  const { width, height } = roofSize(section);
  const side = width / 2 + room;
  const bottom = height / 2 + room;
  return [
    [-side, -height / 2],
    [side, -height / 2],
    [side, bottom],
    [-side, bottom],
  ].map(([across, down]) => toDrawing(section, { across, down }));
}

/** The box around sections on the drawing, in metres east and north. */
export function boundsOf(sections) {
  const points = sections.flatMap((section) => corners(section));
  const xs = points.map((point) => point.x);
  const ys = points.map((point) => point.y);
  return { west: Math.min(...xs), east: Math.max(...xs), south: Math.min(...ys), north: Math.max(...ys) };
}

/** Whether two sections cover each other or leave no room for their names. Two ridges may touch. */
export function collide(a, b) {
  const shapes = [corners(a, NAME_ROOM / 2), corners(b, NAME_ROOM / 2)];
  return [a, b].every((section) =>
    [0, 90].every((quarter) => {
      const angle = radians(section.faces + quarter);
      const [one, other] = shapes.map((points) => points.map((point) => point.x * Math.sin(angle) + point.y * Math.cos(angle)));
      return Math.max(...one) > Math.min(...other) + EPSILON && Math.max(...other) > Math.min(...one) + EPSILON;
    })
  );
}

/** The section moved to the side of the house it faces: its ridge at the middle, or as far out as the others need. */
export function settle(section, others) {
  const angle = radians(section.faces);
  for (let distance = roofSize(section).height / 2; ; distance += SETTLE_STEP) {
    const moved = { ...section, x: distance * Math.sin(angle), y: distance * Math.cos(angle) };
    if (!others.some((other) => collide(moved, other))) return moved;
  }
}

/** Settle all sections, the first one nearest to the middle of the house. */
export const settleAll = (sections) => sections.reduce((placed, section) => [...placed, settle(section, placed)], []);

/** The largest font size, in metres, at which upright text of this size in ems fits on a section's panels. */
export function fontRoom(section, { width, height }) {
  const panel = panelSize(section);
  const turn = radians(turnOf(section));
  const cos = Math.abs(Math.cos(turn));
  const sin = Math.abs(Math.sin(turn));
  return Math.min(panel.width / (width * cos + height * sin), panel.height / (width * sin + height * cos));
}

/** The corner of a section's panels that is at the top right on the drawing, as shares of their width and height. */
export function topRightCorner(section) {
  const panel = panelSize(section);
  const turn = radians(turnOf(section));
  const rank = ([x, y]) => (x - 0.5) * panel.width * (Math.cos(turn) - Math.sin(turn)) - (y - 0.5) * panel.height * (Math.sin(turn) + Math.cos(turn));
  const [x, y] = [[1, 0], [1, 1], [0, 1], [0, 0]].reduce((best, corner) => (rank(corner) > rank(best) + EPSILON ? corner : best));
  return { x, y };
}
