/** The roof file: reading what spreadsheet programs write, matching serials, problems in words, and writing it. */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { decode, endingOf, hasHalfRows, readRoof, templateRoof, writeRoof } from "../../solar_monitor/static/js/roof-csv.js";
import { withCells } from "../../solar_monitor/static/js/roof-geometry.js";

const SERIALS = ["E00122050011234", "E00122050011235", "E00122050011236", "E00122050011237", "E00122050011238", "E00122050021234", "E00122050010042"];
const [A, B, C, D, E] = SERIALS;
const GARAGE = "Section,Garage\nFaces,South\nTilt,20\nPanels,Portrait\nLayout\n11234,1235,,1236\nhalf,1237,1238\n";
const GARAGE_CELLS = [
  { sn: A, row: 0, col: 0 },
  { sn: B, row: 0, col: 1 },
  { sn: C, row: 0, col: 3 },
  { sn: D, row: 1, col: 0.5 },
  { sn: E, row: 1, col: 1.5 },
];
const GARAGE_SECTION = { name: "Garage", faces: 180, tilt: 20, panels: "portrait", x: 0, y: 0, cells: GARAGE_CELLS };

const block = (rows, settings = "Faces,S\nPanels,Portrait\n") => `Section,Garage\n${settings}Layout\n${rows}\n`;
const onlyProblem = (text, serials = SERIALS) => {
  const { problems } = readRoof(text, serials);
  assert.equal(problems.length, 1, JSON.stringify(problems));
  return problems[0];
};

test("reads the file of the instructions", () => {
  assert.deepEqual(readRoof(GARAGE, SERIALS), { sections: [GARAGE_SECTION], problems: [] });
});

test("reads what spreadsheet programs make of it", () => {
  const variants = {
    semicolons: GARAGE.replaceAll(",", ";"),
    tabs: GARAGE.replaceAll(",", "\t"),
    "byte order mark": `\ufeff${GARAGE}`,
    "Windows line ends": GARAGE.replaceAll("\n", "\r\n"),
    "old Mac line ends": GARAGE.replaceAll("\n", "\r"),
    "upper case": GARAGE.toUpperCase().replace("GARAGE", "Garage"),
    "blank lines": `\n${GARAGE.replaceAll("\n", "\n\n")}\n`,
    "rows filled up to the same length": GARAGE.replaceAll("\n", ",,,\n"),
    "quoted cells": GARAGE.replace(/[^,\n]+/g, '"$&"'),
    spaces: GARAGE.replaceAll(",", " , "),
    "no line end": GARAGE.trimEnd(),
  };
  for (const [name, text] of Object.entries(variants)) assert.deepEqual(readRoof(text, SERIALS), { sections: [GARAGE_SECTION], problems: [] }, name);
});

test("reads quoted names with separators, quotes and other separators in them", () => {
  assert.equal(readRoof(GARAGE.replace("Garage", '"The ""old"" one, left; west"'), SERIALS).sections[0].name, 'The "old" one, left; west');
});

test("reads every way to write a direction", () => {
  const written = { N: 0, ne: 45, East: 90, "south-east": 135, Southwest: 225, "north west": 315, 200: 200, "200°": 200, "12,5 degrees": 12.5, 360: 0 };
  for (const [text, faces] of Object.entries(written)) {
    const { sections, problems } = readRoof(block("1235", `Faces,"${text}"\nPanels,Landscape\n`), SERIALS);
    assert.deepEqual([sections[0].faces, problems], [faces, []], text);
  }
});

test("a row or column of empty cells is a gap, an empty line is not", () => {
  const spots = (rows) => readRoof(block(rows), SERIALS).sections[0].cells.map(({ row, col }) => [row, col]);
  assert.deepEqual(spots("1235\n,,\n1236"), [[0, 0], [2, 0]]);
  assert.deepEqual(spots("1235\n\n1236"), [[0, 0], [1, 0]]);
  assert.deepEqual(spots(",,\n,1235\n,,1236"), [[0, 0], [1, 1]]);
  assert.deepEqual(spots("1235,half,1236,half,,1237"), [[0, 0], [0, 1.5], [0, 4]]);
});

test("matches a serial by its ending, in full, and without its leading zeros", () => {
  const match = (text, serials = SERIALS) => readRoof(block(text), serials).sections[0].cells[0].sn;
  assert.equal(match("1235"), B);
  assert.equal(match("5"), B);
  assert.equal(match("e00122050011235"), B);
  assert.equal(match("'11235"), B);
  assert.equal(match("42"), SERIALS[6]);
  assert.equal(match("122050010042", ["000122050010042"]), "000122050010042");
  assert.equal(match("34", ["34", "1234"]), "34");
});

test("tells every problem with its row and leaves an empty place", () => {
  const unknown = readRoof(block("1235\n9999,1236"), SERIALS);
  assert.deepEqual(unknown.problems, [{ row: 6, text: 'No panel has a serial number that ends in "9999".' }]);
  assert.deepEqual(unknown.sections[0].cells[1], { sn: null, row: 1, col: 0 });

  assert.match(onlyProblem(block("1234")).text, /"1234" fits 2 panels \(E00122050011234, E00122050021234\)/);
  assert.match(onlyProblem(block("1.22E+11")).text, /spreadsheet shortened/);
  assert.match(onlyProblem(block("1,22E+11", "Faces;S\nPanels;Portrait\n").replace("Section,", "Section;")).text, /spreadsheet shortened/);

  const repeated = readRoof(block("1235\n1236,11235"), SERIALS);
  assert.deepEqual(repeated.problems, [{ row: 6, text: `"11235" is panel ${B}, which is already in row 5. A panel can be in one place only.` }]);
  assert.equal(repeated.sections[0].cells[2].sn, null);
});

test("tells what is wrong with the rows above the panels", () => {
  const problem = (settings) => onlyProblem(block("1235", settings));
  assert.deepEqual([problem("Faces,Up\nPanels,Portrait\n").row, problem("Faces,361\nPanels,Portrait\n").row], [2, 2]);
  assert.match(problem("Faces,359.5\nPanels,Portrait\n").text, /"359.5" can't be used here/);
  assert.match(problem("Faces,\nPanels,Portrait\n").text, /nothing next to this word.*South is used for now/);
  assert.match(problem("Panels,Portrait\n").text, /no row for Faces/);
  assert.match(problem("Faces,S\n").text, /no row for Panels/);
  assert.match(problem("Faces,S\nTilt,75\nPanels,Portrait\n").text, /from 0 to 60/);
  assert.match(problem("Faces,S\nPanels,Sideways\n").text, /Portrait \(upright panels\)/);
  assert.match(problem("Faces,S\nFaces,N\nPanels,Portrait\n").text, /second row/);
  for (const word of ["Colour", "constructor", "__proto__"]) assert.match(problem(`Faces,S\n${word},Red\nPanels,Portrait\n`).text, new RegExp(`"${word}" is not expected`));
});

test("tells about missing sections, names and panels", () => {
  assert.deepEqual(readRoof("", SERIALS), { sections: [], problems: [{ row: 1, text: "The file is empty." }] });
  assert.match(onlyProblem("1234,1235\n1236\n").text, /the word Section/);
  assert.match(onlyProblem("Section,Garage\nFaces,S\n").text, /"Garage" has no panels/);
  assert.match(onlyProblem(GARAGE.replace("Garage", "")).text, /no name.*"Roof 1"/);
  assert.match(onlyProblem(GARAGE.replace("Garage", "G".repeat(41))).text, /too long/);
  assert.match(onlyProblem(GARAGE.replace("Layout", "Layout,1238")).text, /row with the word Layout/);
});

test("keeps to the limits of a layout", () => {
  const many = Array.from({ length: 65 }, (_, i) => `X${1000 + i}`);
  const rows = Array.from({ length: 9 }, (_, i) => many.slice(i * 8, i * 8 + 8).join(","));
  const panels = readRoof(block(rows.join("\n")), many);
  assert.deepEqual(panels.problems, [{ row: 13, text: 'A roof can have 64 panels. "X1064" is left out.' }]);
  assert.equal(panels.sections[0].cells.filter(({ sn }) => sn).length, 64);
  assert.match(onlyProblem(block(`1235\n${",\n".repeat(63)}1236`)).text, /too far away/);
  assert.match(onlyProblem(block(`${",".repeat(64)}1235\n1236`)).text, /too far away/);
  const sections = readRoof(many.slice(0, 13).map((sn) => block(sn)).join(""), many);
  assert.deepEqual([sections.sections.length, sections.problems.length], [12, 1]);
});

test("decodes UTF-8, UTF-16 and Windows' own characters", () => {
  const bytes = (...values) => new Uint8Array(values).buffer;
  assert.equal(decode(bytes(0xef, 0xbb, 0xbf, 0xc3, 0xa9)), "é");
  assert.equal(decode(bytes(0xe9)), "é");
  assert.equal(decode(bytes(0xff, 0xfe, 0xe9, 0)), "é");
  assert.equal(decode(bytes(0x50, 0x4b, 3, 4)), null);
  assert.equal(decode(bytes(0xd0, 0xcf, 0x11, 0xe0)), null);
});

test("writes endings that are unique and that a spreadsheet leaves alone", () => {
  assert.equal(endingOf(B, SERIALS), "1235");
  assert.equal(endingOf(A, SERIALS), "11234");
  assert.equal(endingOf(SERIALS[6], SERIALS), "10042");
  assert.equal(endingOf("A71E05", ["A71E05"]), "A71E05");
  assert.equal(endingOf("7", ["7", "17"]), "7");
});

test("writes a file that reads back as the same layout", () => {
  const layout = [
    GARAGE_SECTION,
    { ...GARAGE_SECTION, name: 'West, "left"', faces: 247.5, tilt: 0, panels: "landscape", cells: [{ sn: SERIALS[5], row: 0, col: 1.5 }, { sn: SERIALS[6], row: 3, col: 0 }] },
  ];
  assert.deepEqual(readRoof(writeRoof(layout, SERIALS), SERIALS), { sections: layout, problems: [] });
});

test("a name can't become a formula in a spreadsheet, and reads back as it was", () => {
  for (const name of ['=HYPERLINK("http://roof.example","Roof")', "+1+1", "-Garage", "@SUM(1)", "'=1+1", "'Garage'", "''-"]) {
    const layout = [{ ...GARAGE_SECTION, name }];
    const text = writeRoof(layout, SERIALS);
    assert.match(text, /^\ufeffSection,"?[^"=+@-]/);
    assert.deepEqual(readRoof(text, SERIALS), { sections: layout, problems: [] });
  }
  const text = writeRoof([{ ...GARAGE_SECTION, name: "\t=1\r=2" }], SERIALS);
  assert.ok(text.startsWith("\ufeffSection,'=1 =2\r\n"), JSON.stringify(text));
});

test("half steps between rows become rows of their own", () => {
  const halves = [{ ...GARAGE_SECTION, cells: [{ sn: B, row: 0, col: 0 }, { sn: C, row: 0.5, col: 1 }] }];
  assert.deepEqual([hasHalfRows([GARAGE_SECTION]), hasHalfRows(halves)], [false, true]);
  assert.deepEqual(readRoof(writeRoof(halves, SERIALS), SERIALS).sections[0].cells, [{ sn: B, row: 0, col: 0 }, { sn: C, row: 1, col: 1 }]);
});

test("the template holds every serial and reads without a problem", () => {
  for (const count of [1, 2, 7, 40]) {
    const serials = Array.from({ length: count }, (_, i) => `E0012${140000000 + i * 7919}`);
    const { sections, problems } = readRoof(templateRoof(serials), serials);
    assert.deepEqual(problems, []);
    assert.deepEqual(sections.flatMap(({ cells }) => cells.map(({ sn }) => sn)), serials);
  }
});

test("the example in the documentation reads without a problem", () => {
  const text = readFileSync(new URL("../../docs/roof-example.csv", import.meta.url), "utf8");
  const serials = Array.from({ length: 19 }, (_, i) => `E0012205000${1001 + i}`);
  const { sections, problems } = readRoof(text, serials);
  assert.deepEqual(problems, []);
  assert.deepEqual(sections.map(({ name, faces, cells }) => [name, faces, cells.length]), [["House front", 180, 10], ["House back", 0, 4], ["Garage", 270, 5]]);
  assert.deepEqual(withCells(sections[2], sections[2].cells), sections[2]);
});
