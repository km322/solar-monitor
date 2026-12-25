/**
 * The roof file: a CSV shaped like the roof, one block of rows for each section. Pure text, no DOM.
 *
 *   Section,Garage
 *   Faces,South          the direction the slope goes down towards: N, north-east or degrees
 *   Tilt,20              degrees; may be left out
 *   Panels,Portrait      or Landscape
 *   Layout
 *   1234,1235,,1236      endings of serial numbers; an empty cell is a gap
 *   half,1237,1238       "half" moves the rest of the row by half a panel
 */

import { DIRECTIONS, directionName, emptyGrid, LIMITS, shorten, USUAL_TILT } from "./roof-layout.js";

/** Text that starts as a spreadsheet writes the first row of a section; what follows the word is the separator. */
const SEPARATOR = /^[ "]*section[ ":]*([,;\t])/im;
/** 1.22E+11, or 1,22E11: what a spreadsheet makes of a long number. */
const SCIENTIFIC = /^\d+([.,]\d+)?e[+-]\d+$|^\d+[.,]\d+e\d+$/i;
const DEGREES = /^(\d+(?:[.,]\d+)?) ?(?:°|deg|degrees)?$/i;
/** An ending that a spreadsheet keeps as it is: no zero or minus sign first, and not like 1E05. */
const SAFE_ENDING = /^(?!\d+e\d+$)[1-9a-z]/i;
/** An apostrophe goes before text that a spreadsheet would run as a formula, and comes off again when it is read. */
const FORMULA = /^'*[=+@-]/;
const ENDING_LENGTH = 4;
const TEMPLATE_COLUMNS = 8;

/**
 * The file's text; null for a spreadsheet program's own kind of file, which starts like a zip or an old Office file.
 * The programs write CSV in UTF-8, UTF-16 or, the older ones, in Windows' own characters.
 */
export function decode(bytes) {
  const [first, second] = new Uint8Array(bytes);
  if ((first === 0x50 && second === 0x4b) || (first === 0xd0 && second === 0xcf)) return null;
  if (first === 0xff && second === 0xfe) return new TextDecoder("utf-16le").decode(bytes);
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}

const tidy = (text) => text.replace(/\s+/g, " ").trim();

/** Every row of the text as trimmed cells. A quoted cell may hold separators, line ends and doubled quotes. */
function splitRows(text) {
  const source = text.replace(/^\ufeff/, "").replace(/\r\n?/g, "\n");
  const separator = (source.match(SEPARATOR) || [null, ","])[1];
  const rows = [];
  let row = [];
  let cell = "";
  let quoted = false;
  const endCell = () => {
    const text = tidy(cell);
    row.push(text[0] === "'" && FORMULA.test(text) ? text.slice(1) : text);
    cell = "";
  };
  const endRow = () => {
    endCell();
    rows.push(row);
    row = [];
  };
  for (let i = 0; i < source.length; i++) {
    const char = source[i];
    if (quoted && char === '"' && source[i + 1] === '"') {
      cell += char;
      i++;
    } else if (char === '"' && (quoted || !cell.trim())) quoted = !quoted;
    else if (!quoted && char === separator) endCell();
    else if (!quoted && char === "\n") endRow();
    else cell += char;
  }
  endRow();
  return rows;
}

const asNumber = (text) => {
  const match = text.match(DEGREES);
  return match ? Number(match[1].replace(",", ".")) : NaN;
};

function readDirection(text) {
  const degrees = asNumber(text);
  if (degrees <= LIMITS.faces || degrees === 360) return degrees % 360;
  const word = text.toLowerCase().replace(/[ -]/g, "");
  const index = DIRECTIONS.map((name) => name.toLowerCase().split("-")).findIndex((parts) => [parts.join(""), parts.map((part) => part[0]).join("")].includes(word));
  return index < 0 ? null : index * 45;
}

/** What each row above the layout sets: its member, how to read it, and what to say when it can't be read. */
const SETTINGS = {
  faces: {
    read: readDirection,
    help: "Write the direction the slope goes down towards, such as South, SW or 200. South is used for now.",
  },
  tilt: {
    read: (text) => (text === "" ? USUAL_TILT : asNumber(text) <= LIMITS.tilt ? asNumber(text) : null),
    help: `Write the slope in degrees, from 0 to ${LIMITS.tilt}. ${USUAL_TILT} is used for now.`,
  },
  panels: {
    read: (text) => (["portrait", "landscape"].includes(text.toLowerCase()) ? text.toLowerCase() : null),
    help: "Write Portrait (upright panels) or Landscape (panels on their side). Portrait is used for now.",
  },
};

/** The one serial a text means, or why there is none. */
function matchSerial(text, serials) {
  const wanted = text.replace(/^'/, "").toUpperCase();
  const found = serials.filter((sn) => sn.toUpperCase() === wanted);
  const endings = found.length ? found : serials.filter((sn) => sn.toUpperCase().endsWith(wanted));
  if (endings.length === 1) return { sn: endings[0] };
  if (SCIENTIFIC.test(text)) return { problem: `"${text}" is a serial number that the spreadsheet shortened. Write only its last ${ENDING_LENGTH} or 5 characters.` };
  if (!endings.length) return { problem: `No panel has a serial number that ends in "${text}".` };
  const examples = endings.slice(0, 3).join(", ");
  return { problem: `"${text}" fits ${endings.length} panels (${examples}${endings.length > 3 ? ", ..." : ""}). Write more of the serial number.` };
}

/**
 * Read a roof file. serials: every serial number a panel can have. Returns the sections, not placed on the drawing
 * yet, and the problems as {row, text}. A panel that could not be matched leaves an empty place.
 */
export function readRoof(text, serials) {
  const sections = [];
  const problems = [];
  const rowOf = new Map();
  let section = null;
  let startRow = 0;
  let given = new Set();
  let nextRow = null;
  let lostRows = false;

  const report = (row, message) => problems.push({ row, text: message });

  function start(name, row) {
    section = { name: shorten(name) || `Roof ${sections.length + 1}`, faces: 180, tilt: USUAL_TILT, panels: "portrait", x: 0, y: 0, cells: [] };
    startRow = row;
    given = new Set();
    nextRow = null;
    if (!name) report(row, `This section has no name. Write one next to the word Section. It is called "${section.name}" for now.`);
    else if (section.name !== name) report(row, `The name is too long. Only its first ${LIMITS.name} characters are used.`);
  }

  function finish() {
    if (!section) return;
    if (!section.cells.length) {
      report(startRow, `"${section.name}" has no panels. Write the word Layout, and the panels in the rows below it.`);
      return;
    }
    for (const word of ["faces", "panels"]) if (!given.has(word)) report(startRow, `"${section.name}" has no row for ${word === "faces" ? "Faces" : "Panels"}. ${SETTINGS[word].help}`);
    if (sections.length === LIMITS.sections) report(startRow, `A roof can have ${LIMITS.sections} sections. "${section.name}" is left out.`);
    else {
      const top = Math.min(...section.cells.map((cell) => cell.row));
      const left = Math.min(...section.cells.map((cell) => cell.col));
      sections.push({ ...section, cells: section.cells.map((cell) => ({ ...cell, row: cell.row - top, col: cell.col - left })) });
    }
  }

  function set(word, value, row) {
    if (given.has(word)) report(row, `This section has a second row for ${word}. The last one is used.`);
    given.add(word);
    const read = SETTINGS[word].read(value);
    if (read === null) report(row, `${value ? `"${value}" can't be used here` : "There is nothing next to this word"}. ${SETTINGS[word].help}`);
    else section[word] = read;
  }

  function place(cells, row) {
    let col = 0;
    for (const cell of cells) {
      if (cell.toLowerCase() === "half") {
        col += 0.5;
        continue;
      }
      if (cell) addPanel(cell, col, row);
      col += 1;
    }
    nextRow += 1;
  }

  function addPanel(text, col, row) {
    if (col > LIMITS.step || nextRow > LIMITS.step) {
      report(row, `"${text}" is too far away from the first panel of this section, so it is left out.`);
      return;
    }
    const { sn = null, problem } = matchSerial(text, serials);
    const isFree = sn && !rowOf.has(sn) && rowOf.size < LIMITS.panels;
    if (problem) report(row, problem);
    else if (rowOf.has(sn)) report(row, `"${text}" is panel ${sn}, which is already in row ${rowOf.get(sn)}. A panel can be in one place only.`);
    else if (!isFree) report(row, `A roof can have ${LIMITS.panels} panels. "${text}" is left out.`);
    if (isFree) rowOf.set(sn, row);
    section.cells.push({ sn: isFree ? sn : null, row: nextRow, col });
  }

  splitRows(text).forEach((cells, index) => {
    const row = index + 1;
    const [first, value = "", ...rest] = cells;
    const word = first.toLowerCase().replace(/ ?:$/, "");
    if (cells.every((cell) => !cell)) {
      if (nextRow !== null && cells.length > 1) nextRow += 1;
    } else if (word === "section") {
      finish();
      start(value, row);
    } else if (!section) {
      if (!lostRows) report(row, "Nothing can be read until there is a row with the word Section and a name, such as Section, Garage.");
      lostRows = true;
    } else if (nextRow !== null) place(cells, row);
    else if (word === "layout") {
      nextRow = 0;
      if (value || rest.some(Boolean)) report(row, "Leave the rest of the row with the word Layout empty. The panels start in the row below it.");
    } else if (Object.hasOwn(SETTINGS, word)) set(word, value, row);
    else report(row, `"${first}" is not expected here. Above the panels come rows for Faces, Tilt and Panels, and then the word Layout.`);
  });
  finish();
  if (!sections.length && !problems.length) report(1, "The file is empty.");
  return { sections, problems };
}

/** The shortest ending, of 4 characters or more, that only this serial has and that a spreadsheet leaves alone. */
export function endingOf(sn, serials) {
  for (let length = ENDING_LENGTH; length < sn.length; length++) {
    const ending = sn.slice(-length);
    if (SAFE_ENDING.test(ending) && matchSerial(ending, serials).sn === sn) return ending;
  }
  return sn;
}

function writeCell(value) {
  const text = tidy(String(value));
  const safe = FORMULA.test(text) ? `'${text}` : text;
  return /[",;]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
}

/** The rows of a section's layout. Rows that are half a panel apart are written as rows of their own. */
function layoutRows(cells, serials) {
  const lines = [];
  let last = null;
  for (const row of [...new Set(cells.map((cell) => cell.row))].sort((a, b) => a - b)) {
    if (last !== null) for (let gap = last + 2; gap <= row; gap++) lines.push(["", ""]);
    last = row;
    const line = [];
    let next = 0;
    for (const { sn, col } of cells.filter((cell) => cell.row === row).sort((a, b) => a.col - b.col)) {
      if ((col - next) % 1) {
        line.push("half");
        next += 0.5;
      }
      for (; next < col; next++) line.push("");
      line.push(endingOf(sn, serials));
      next++;
    }
    lines.push(line);
  }
  return lines;
}

/** Whether a file can't show the layout exactly: it has no half steps between rows. */
export const hasHalfRows = (sections) => sections.some(({ cells }) => cells.some((cell) => (cell.row - cells[0].row) % 1));

/** The roof file for sections with panels. The mark at its start tells Excel that it is UTF-8. */
export function writeRoof(sections, serials) {
  const blocks = sections.map(({ name, faces, tilt, panels, cells }) => [
    ["Section", name],
    ["Faces", faces % 45 ? faces : directionName(faces)],
    ["Tilt", tilt],
    ["Panels", panels === "portrait" ? "Portrait" : "Landscape"],
    ["Layout"],
    ...layoutRows(cells, serials),
  ]);
  const lines = blocks.map((rows) => rows.map((cells) => `${cells.map(writeCell).join(",")}\r\n`).join(""));
  return `\ufeff${lines.join("\r\n")}`;
}

/** A file to start from: the serials in rows, on a front and a back roof. */
export function templateRoof(serials) {
  const half = Math.ceil(serials.length / 2);
  const section = (name, faces, own) => ({
    ...{ name, faces, tilt: USUAL_TILT, panels: "portrait" },
    cells: emptyGrid(Math.ceil(own.length / TEMPLATE_COLUMNS), TEMPLATE_COLUMNS).slice(0, own.length).map((cell, i) => ({ ...cell, sn: own[i] })),
  });
  return writeRoof([section("Front roof", 180, serials.slice(0, half)), section("Back roof", 0, serials.slice(half))].filter(({ cells }) => cells.length), serials);
}
