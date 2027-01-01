/** The geometry of the roof drawing and the changes that the editor makes to a layout. */

import assert from "node:assert/strict";
import { test } from "node:test";
import { boundsOf, collide, fontRoom, gridStep, panelSize, roofSize, settle, settleAll, spotOffset, toDrawing, toGrid, topRightCorner, turnOf, withCells } from "../../solar_monitor/static/js/roof-geometry.js";
import { directionName, emptyGrid, extend, findPanel, freeName, nudge, putPanel, readingOrder, removePlace, serialsOf, shiftRow, snap, startingRoof, swapNumber, takeOff, toLayout, toSections } from "../../solar_monitor/static/js/roof-layout.js";

const section = (changes = {}) => ({ name: "Roof", faces: 180, tilt: 0, panels: "portrait", x: 0, y: 0, cells: emptyGrid(2, 3), ...changes });
const cell = (sn, row, col) => ({ sn, row, col });
const round = (value) => Math.round(value * 1000) / 1000 || 0;
const place = (roof, spot) => {
  const { x, y } = toDrawing(roof, spotOffset(roof, spot));
  return [round(x), round(y)];
};
const row = section({ cells: [cell("A", 0, 0), cell("B", 0, 1), cell(null, 0, 2)] });

test("the grid is turned so that it goes down towards where the section faces", () => {
  const half = Math.SQRT1_2;
  const directions = { 0: [0, 1], 45: [half, half], 90: [1, 0], 135: [half, -half], 180: [0, -1], 225: [-half, -half], 270: [-1, 0], 315: [-half, half] };
  for (const [faces, [east, north]] of Object.entries(directions)) {
    const roof = section({ faces: Number(faces) });
    assert.equal(turnOf(roof), (Number(faces) + 180) % 360);
    const [down, right] = [toDrawing(roof, { across: 0, down: 1 }), toDrawing(roof, { across: 1, down: 0 })];
    assert.deepEqual([round(down.x), round(down.y)], [round(east), round(north)], `down, facing ${faces}`);
    assert.deepEqual([round(right.x), round(right.y)], [round(-north), round(east)], `right, facing ${faces}`);
  }
});

test("the first panel is at the top left of a south roof, bottom right of a north one, and so on", () => {
  const firstPanel = (faces) => place(section({ faces }), { row: 0, col: 0 }).map(Math.sign);
  assert.deepEqual([180, 0, 90, 270].map(firstPanel), [[-1, 1], [1, -1], [-1, -1], [1, 1]]);
});

test("panels are read from the top left of the drawing, wherever their section faces", () => {
  const grid = section({ cells: [cell("D", 1, 1), cell(null, 0, 2), cell("A", 0, 0), cell("B", 0, 1), cell("C", 1, 0)] });
  const orders = { 180: "ABCD", 225: "ABCD", 270: "CDAB", 315: "CDAB", 0: "DCBA", 45: "BADC", 90: "BADC", 135: "ABCD" };
  for (const [faces, order] of Object.entries(orders)) assert.equal(readingOrder([{ ...grid, faces: Number(faces) }]).join(""), order, `facing ${faces}`);
  assert.deepEqual(readingOrder([row, { ...grid, faces: 0 }]), ["A", "B", "D", "C", "B", "A"]);
});

test("two panels swap their numbers", () => {
  assert.deepEqual(swapNumber(["A", "B", "C"], "C", 1), ["C", "B", "A"]);
  assert.deepEqual(swapNumber(["A", "B"], "A", 1), ["A", "B"]);
});

test("a point on the drawing leads back to its row and column", () => {
  for (const faces of [0, 33, 90, 200, 315]) {
    const roof = section({ faces, tilt: 35, x: 4, y: -7, panels: "landscape" });
    const { row: r, col } = toGrid(roof, toDrawing(roof, spotOffset(roof, { row: 1, col: 2.5 })));
    assert.deepEqual([round(r), round(col)], [1, 2.5]);
  }
});

test("panels have their real size, shorter by the tilt", () => {
  assert.deepEqual(panelSize({ panels: "portrait", tilt: 0 }), { width: 1, height: 1.7 });
  assert.deepEqual(Object.values(panelSize({ panels: "landscape", tilt: 60 })).map(round), [1.7, 0.5]);
});

test("adding or removing cells leaves the others where they are", () => {
  const roof = section({ faces: 250, tilt: 25, x: 3, y: 2 });
  const larger = withCells(roof, [...roof.cells, cell("A", -1.5, 4)]);
  assert.deepEqual(place(larger, { row: 1.5, col: 0 }), place(roof, { row: 0, col: 0 }));
  assert.equal(Math.min(...larger.cells.map((one) => one.row)), 0);
});

test("the bounds hold a turned section", () => {
  const { width, height } = roofSize(section());
  const box = boundsOf([section({ faces: 90, x: 10 })]);
  assert.deepEqual([box.east - box.west, box.north - box.south, box.east + box.west].map(round), [height, width, 20].map(round));
});

test("sections from a file go to the side they face without covering each other", () => {
  const roofs = settleAll([0, 90, 180, 270, 180, 45].map((faces) => section({ faces, tilt: 20 })));
  const [north, east, south, west, secondSouth] = roofs;
  assert.ok(north.y > 0 && south.y < 0 && east.x > 0 && west.x < 0 && secondSouth.y < south.y);
  roofs.forEach((one, i) => roofs.slice(i + 1).forEach((other) => assert.equal(collide(one, other), false)));
  assert.equal(round(north.y - roofSize(north).height / 2), round(south.y + roofSize(south).height / 2));
});

test("a long garage goes beside the house that comes before it in the file", () => {
  const [front, back, garage] = settleAll([section(), section({ faces: 0 }), section({ faces: 270, cells: emptyGrid(2, 9) })]);
  assert.equal(round(back.y - roofSize(back).height / 2), round(front.y + roofSize(front).height / 2));
  assert.ok(boundsOf([garage]).east < boundsOf([front, back]).west);
});

test("collide tells sections that cover each other apart, whatever their direction", () => {
  assert.equal(collide(section(), section({ faces: 225, x: 2 })), true);
  assert.equal(collide(section(), section({ faces: 225, x: 9 })), false);
  assert.equal(round(settle(section(), []).x), 0);
});

test("text fits on a panel of any direction, and the badge goes to its top right corner", () => {
  const text = { width: 2, height: 2 };
  assert.equal(round(fontRoom(section(), text)), 0.5);
  assert.equal(round(fontRoom(section({ faces: 90 }), text)), 0.5);
  assert.equal(round(fontRoom(section({ faces: 135 }), text)), round(1 / (4 * Math.SQRT1_2)));
  const corner = (faces) => Object.values(topRightCorner(section({ faces })));
  assert.deepEqual([180, 90, 0, 270].map(corner), [[1, 0], [1, 1], [0, 1], [0, 0]]);
});

test("a panel moves to an empty place, swaps with another panel, or gets a new spot", () => {
  const cellsAfter = (sn, spot) => putPanel([row], sn, { section: 0, ...spot })[0].cells;
  assert.deepEqual(cellsAfter("A", { row: 0, col: 2 }), [cell(null, 0, 0), cell("B", 0, 1), cell("A", 0, 2)]);
  assert.deepEqual(cellsAfter("A", { row: 0, col: 1 }), [cell("B", 0, 0), cell("A", 0, 1), cell(null, 0, 2)]);
  assert.deepEqual(cellsAfter("A", { row: 0, col: 0 }), row.cells);
  assert.deepEqual(cellsAfter("C", { row: 0, col: 1 }), [cell("A", 0, 0), cell("C", 0, 1), cell(null, 0, 2)]);
  assert.deepEqual(cellsAfter("A", { row: 0, col: 2.5 }), [cell("B", 0, 0), cell("A", 0, 1.5)]);
  assert.deepEqual(cellsAfter("C", { row: 1, col: 0.5 }), [...row.cells, cell("C", 1, 0.5)]);
});

test("a panel moves to another section and is there only once", () => {
  const moved = putPanel([row, section({ x: 9 })], "A", { section: 1, row: 2, col: 1 });
  assert.deepEqual(serialsOf(moved), ["B", "A"]);
  assert.deepEqual(findPanel(moved, "A"), { section: 1, row: 2, col: 1 });
  assert.equal(findPanel(takeOff(moved, "A"), "A"), null);
});

test("dropping snaps to places first, then to half steps, never onto part of another panel", () => {
  const at = (r, col, sn = "C") => {
    const spot = snap(row, { row: r, col }, sn);
    return spot && [spot.row, spot.col];
  };
  assert.deepEqual(at(0.2, 2.3), [0, 2]);
  assert.deepEqual(at(0, 2.5), [0, 2.5]);
  assert.deepEqual(at(1.1, 0.6), [1, 0.5]);
  assert.deepEqual(at(0, 2.7, "B"), [0, 3]);
  assert.deepEqual(at(0, 0.5, "A"), [0, 0]);
  assert.deepEqual(at(0.1, 1.4), [0, 1]);
  assert.equal(at(5, 0), null);
  const tall = section({ cells: [cell("A", 0, 0), cell("B", 63, 0)] });
  assert.equal(snap(tall, { row: 64, col: 0 }, "C").row, 63);
  assert.equal(snap(tall, { row: 64, col: 0 }, "B").row, 63);
});

test("arrow keys move a panel by half a step, past others", () => {
  assert.deepEqual(findPanel(nudge([row], "B", { row: 0, col: 1 }), "B"), { section: 0, row: 0, col: 1.5 });
  assert.deepEqual(findPanel(nudge([row], "A", { row: 0, col: 1 }), "A"), { section: 0, row: 0, col: 2 });
  assert.deepEqual(serialsOf(nudge([row], "A", { row: 0, col: 1 })), ["B", "A"]);
});

test("an arrow key means the same way on the screen for every direction", () => {
  const right = (faces) => gridStep(section({ faces }), { right: 1, down: 0 });
  assert.deepEqual([180, 90, 0, 270].map(right), [{ row: 0, col: 1 }, { row: 1, col: 0 }, { row: 0, col: -1 }, { row: -1, col: 0 }]);
});

test("rows and columns are added, shifted and removed", () => {
  const grid = [section({ cells: emptyGrid(2, 2) })];
  assert.equal(extend(grid, 0, "row")[0].cells.length, 6);
  assert.deepEqual(extend(grid, 0, "column")[0].cells.slice(4), [cell(null, 0, 2), cell(null, 1, 2)]);
  assert.equal(extend([section({ cells: [] })], 0, "row")[0].cells.length, 1);
  assert.deepEqual(shiftRow(grid, { section: 0, row: 1 }, 0.5)[0].cells.slice(2), [cell(null, 1, 0.5), cell(null, 1, 1.5)]);
  const twoRows = [section({ cells: [cell("A", 0, 0), cell("B", 0.5, 1)] })];
  assert.equal(shiftRow(twoRows, { section: 0, row: 0 }, 0.5), twoRows);
  assert.equal(removePlace(grid, { section: 0, row: 1, col: 1 })[0].cells.length, 3);
});

test("a shifted row stays where it was in the order of the panels, which the Tab key follows", () => {
  const [shifted] = shiftRow([section({ cells: emptyGrid(2, 2) })], { section: 0, row: 0 }, 0.5);
  assert.deepEqual(shifted.cells, [cell(null, 0, 0.5), cell(null, 0, 1.5), cell(null, 1, 0), cell(null, 1, 1)]);
});

test("a grid grows to the last row and column that a layout can have", () => {
  const widest = extend([section({ cells: emptyGrid(1, 63) })], 0, "column");
  assert.equal(widest[0].cells.at(-1).col, 63);
  assert.equal(extend(widest, 0, "column"), widest);
});

test("a panel put back on its own place changes nothing", () => {
  const roofs = [row];
  assert.equal(putPanel(roofs, "B", { section: 0, row: 0, col: 1 }), roofs);
});

test("the layout to save has no empty places and is drawn around its middle", () => {
  const { sections, numbers } = toLayout([{ ...row, x: 50, y: 20 }], ["B", "A"]);
  assert.deepEqual(sections, [{ name: "Roof", faces: 180, tilt: 0, panels: "portrait", x: 0, y: 0, cells: [cell("A", 0, 0), cell("B", 0, 1)] }]);
  assert.deepEqual(numbers, ["B", "A"]);
  const farApart = toLayout([{ ...row, x: -150 }, { ...row, x: 150 }], []);
  assert.deepEqual(farApart.sections.map(({ x }) => x), [-100, 100]);
  assert.equal(toLayout([], ["A"]), null);
  assert.equal(toSections({ sections: [section({ cells: [] })] })[0].cells.length, 1);
});

test("names for directions and new sections", () => {
  assert.deepEqual([directionName(225), directionName(200)], ["South-west", "200°"]);
  assert.equal(freeName([section({ name: "Roof 1" })]), "Roof 2");
});

test("the roof starts with every panel in order, in balanced rows, up to the most a layout can have", () => {
  const start = (count) => startingRoof(Array.from({ length: count }, (_, i) => `P${i + 1}`));
  const rowSizes = (count) => {
    const rows = start(count)[0].cells.map((cell) => cell.row);
    return [...new Set(rows)].map((row) => rows.filter((other) => other === row).length);
  };
  assert.deepEqual([1, 2, 4, 10, 17].map(rowSizes), [[1], [2], [2, 2], [5, 5], [6, 6, 5]]);
  assert.deepEqual(serialsOf(start(17)), Array.from({ length: 17 }, (_, i) => `P${i + 1}`));
  assert.equal(serialsOf(start(70)).length, 64);
  assert.equal(toLayout(start(70), Array(70).fill("P1")).numbers.length, 64);
});
