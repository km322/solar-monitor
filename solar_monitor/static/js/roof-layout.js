/**
 * The roof layout and the changes the editor makes to it. Pure: a change returns new sections, or the same ones when it
 * is not possible. A cell without a serial (sn null) is an empty place, which is not saved.
 */

import { boundsOf, gridBox, readingSigns, withCells } from "./roof-geometry.js";

export const LIMITS = { sections: 12, panels: 64, name: 40, faces: 359, tilt: 60, step: 63, metres: 100 };
export const USUAL_TILT = 20;
/** Clockwise from north, 45 degrees apart. */
export const DIRECTIONS = ["North", "North-east", "East", "South-east", "South", "South-west", "West", "North-west"];
/** The nearest existing place is preferred to a new spot, and being in line with the others to half a panel beside them, by this much of a panel. */
const PLACE_PULL = 0.2;
const HALF_STEP_PUSH = 0.15;

/** "South-west", or "200°" for a direction without a name. */
export const directionName = (faces) => DIRECTIONS[faces / 45] || `${faces}°`;

export const shorten = (name) => [...name].slice(0, LIMITS.name).join("");

/** Panels in rows of this many; the last row can be shorter. */
export const inRows = (serials, cols) => serials.map((sn, i) => ({ sn, row: Math.floor(i / cols), col: i % cols }));

/** Empty places in full rows and columns. */
export const emptyGrid = (rows, cols) => inRows(Array(rows * cols).fill(null), cols);

export const newSection = (name, faces, cells) => ({ name, faces, tilt: USUAL_TILT, panels: "portrait", x: 0, y: 0, cells });

export const serialsOf = (sections) => sections.flatMap((section) => section.cells.map((cell) => cell.sn)).filter(Boolean);

/** The serials on the roof in the order to read them on the drawing: section by section, row by row. */
export const readingOrder = (sections) =>
  sections.flatMap((section) => {
    const { row, col } = readingSigns(section);
    return serialsOf([{ cells: [...section.cells].sort((a, b) => row * (a.row - b.row) || col * (a.col - b.col)) }]);
  });

/** The serials in the order of their numbers, after this panel swapped with the one that has the number it gets. */
export function swapNumber(serials, sn, number) {
  const other = serials[number - 1];
  return serials.map((each) => (each === sn ? other : each === other ? sn : each));
}

export const isAt = (cell, { row, col }) => cell.row === row && cell.col === col;
const overlaps = (cell, { row, col }) => Math.abs(cell.row - row) < 1 && Math.abs(cell.col - col) < 1;

/** Whether this panel would cover another one here. */
const isTaken = (cells, spot, sn) => cells.some((cell) => cell.sn && cell.sn !== sn && overlaps(cell, spot));

/** Where a panel is: its section's index, row and column; null when it is not on the roof. */
export function findPanel(sections, sn) {
  for (const [section, { cells }] of sections.entries()) {
    const cell = cells.find((candidate) => candidate.sn === sn);
    if (cell) return { section, row: cell.row, col: cell.col };
  }
  return null;
}

export const changeSection = (sections, index, changes) => sections.map((section, i) => (i === index ? { ...section, ...changes } : section));

/** Nothing changes when the cells would need a larger grid than a layout can have. */
function changeCells(sections, index, change) {
  const cells = change(sections[index].cells);
  const box = gridBox(cells);
  if (Math.max(box.bottom - box.top, box.right - box.left) > LIMITS.step) return sections;
  return changeSection(sections, index, withCells(sections[index], cells));
}

/**
 * Put a panel on a spot. The panel that was there goes where this one came from. A new spot takes away the empty
 * places it covers, and the panel's old place goes with it.
 */
export function putPanel(sections, sn, spot) {
  const from = findPanel(sections, sn);
  const place = sections[spot.section].cells.find((cell) => isAt(cell, spot));
  if (place && place.sn === sn) return sections;
  if (place) {
    const swap = (cell) => (cell === place ? { ...cell, sn } : cell.sn === sn ? { ...cell, sn: place.sn } : cell);
    return sections.map((section) => ({ ...section, cells: section.cells.map(swap) }));
  }
  const added = changeCells(sections, spot.section, (cells) => [...cells.filter((cell) => cell.sn !== sn && (cell.sn || !overlaps(cell, spot))), { sn, row: spot.row, col: spot.col }].sort((a, b) => a.row - b.row || a.col - b.col));
  return from && from.section !== spot.section ? changeCells(added, from.section, (cells) => cells.filter((cell) => cell.sn !== sn)) : added;
}

/** Take a panel off the roof; its place stays. */
export const takeOff = (sections, sn) => sections.map((section) => ({ ...section, cells: section.cells.map((cell) => (cell.sn === sn ? { ...cell, sn: null } : cell)) }));

export const removePlace = (sections, spot) => changeCells(sections, spot.section, (cells) => cells.filter((cell) => !isAt(cell, spot)));

/** One more row of empty places below the last one, or one more place at the end of every row. */
export function extend(sections, index, way) {
  return changeCells(sections, index, (cells) => {
    if (!cells.length) return emptyGrid(1, 1);
    const last = gridBox(cells).bottom;
    const added =
      way === "row"
        ? cells.filter((cell) => cell.row === last).map((cell) => ({ sn: null, row: last + 1, col: cell.col }))
        : [...new Set(cells.map((cell) => cell.row))].map((row) => ({ sn: null, row, col: Math.max(...cells.filter((cell) => cell.row === row).map((cell) => cell.col)) + 1 }));
    return [...cells, ...added.filter((spot) => !cells.some((cell) => overlaps(cell, spot)))];
  });
}

/** Move a whole row to the side; nothing changes when it would cover a panel of another row. */
export function shiftRow(sections, { section: index, row }, by) {
  const cells = sections[index].cells.map((cell) => (cell.row === row ? { ...cell, col: cell.col + by } : cell));
  const isCovered = cells.some((cell) => cell.row === row && cells.some((other) => other.row !== row && overlaps(other, cell)));
  return isCovered ? sections : changeCells(sections, index, () => cells);
}

/** Whether a spot is at most one panel outside the section's places, and within the largest grid. */
function isNear(cells, { row, col }) {
  const box = gridBox(cells);
  const isWithin = (value, low, high) => value >= Math.max(low - 1, high - LIMITS.step) && value <= Math.min(high + 1, low + LIMITS.step);
  return isWithin(row, box.top, box.bottom) && isWithin(col, box.left, box.right);
}

/** The spot nearest to a point of a section's grid where a panel can go, with how far off it is; null when none is near. */
export function snap({ cells }, point, sn) {
  const halfSteps = (value) => [-0.5, 0, 0.5].map((step) => Math.round(value * 2) / 2 + step);
  const distance = (spot) => Math.max(Math.abs(spot.row - point.row), Math.abs(spot.col - point.col));
  const isInLine = (spot) => cells.every((cell) => cell.sn === sn || cell.row !== spot.row || Number.isInteger(cell.col - spot.col));
  const places = cells.map((cell) => ({ row: cell.row, col: cell.col, off: distance(cell) - PLACE_PULL }));
  const spots = halfSteps(point.row)
    .flatMap((row) => halfSteps(point.col).map((col) => ({ row, col })))
    .filter((spot) => isNear(cells, spot) && !isTaken(cells, spot, sn))
    .map((spot) => ({ ...spot, off: distance(spot) + (Number.isInteger(spot.row) ? 0 : HALF_STEP_PUSH) + (isInLine(spot) ? 0 : HALF_STEP_PUSH) }));
  const [nearest = null] = [...places, ...spots].filter((spot) => distance(spot) <= 1).sort((a, b) => a.off - b.off);
  return nearest;
}

/** Move a panel by half steps in one direction of its grid, past any panel that is in the way. */
export function nudge(sections, sn, { row, col }) {
  const from = findPanel(sections, sn);
  const { cells } = sections[from.section];
  for (let steps = 1; ; steps++) {
    const spot = { section: from.section, row: from.row + (row * steps) / 2, col: from.col + (col * steps) / 2 };
    if (!isNear(cells, spot)) return sections;
    if (!isTaken(cells, spot, sn)) return putPanel(sections, sn, spot);
  }
}

/** A name for a new section that no other one has. */
export function freeName(sections) {
  for (let number = 1; ; number++) {
    const name = `Roof ${number}`;
    if (!sections.some((section) => section.name === name)) return name;
  }
}

/** The roof until one is saved: the panels in this order, in one section a little wider than it is high. */
export function startingRoof(serials) {
  const placed = serials.slice(0, LIMITS.panels);
  const rows = Math.ceil(placed.length / Math.ceil(Math.sqrt(2 * placed.length)));
  return [newSection(freeName([]), 180, inRows(placed, Math.ceil(placed.length / rows)))];
}

/**
 * The layout to save: without empty places, and drawn around its own middle. numbers: the serials in the order of their
 * numbers. Null when no section is left.
 */
export function toLayout(sections, numbers) {
  if (!sections.length) return null;
  const kept = sections.map((section) => withCells(section, section.cells.filter((cell) => cell.sn)));
  const box = boundsOf(kept);
  const metres = (value, middle) => Math.max(-LIMITS.metres, Math.min(LIMITS.metres, Math.round((value - middle) * 100) / 100));
  return {
    sections: kept.map(({ name, faces, tilt, panels, x, y, cells }) => ({
      name,
      faces,
      tilt,
      panels,
      x: metres(x, (box.west + box.east) / 2),
      y: metres(y, (box.south + box.north) / 2),
      cells: cells.map(({ sn, row, col }) => ({ sn, row, col })),
    })),
    numbers: numbers.slice(0, LIMITS.panels),
  };
}

/** A saved layout's sections for the editor; one without panels gets a place to start with. */
export const toSections = (layout) => layout.sections.map((section) => (section.cells.length ? section : { ...section, cells: emptyGrid(1, 1) }));
