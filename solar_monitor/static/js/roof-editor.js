/**
 * The roof editor on the Panels screen. Everything happens on a copy of the layout, which only Save sends to the
 * server. A panel is placed by dragging it, or by choosing it and then its place, with a tap or the keyboard.
 */

import { $, el, icon, setChildren } from "./dom.js";
import { plural } from "./format.js";
import { hasHalfRows, templateRoof, writeRoof } from "./roof-csv.js";
import * as roofDialog from "./roof-dialog.js";
import { initDragging } from "./roof-drag.js";
import { gridStep, settle, toGrid, turnOf } from "./roof-geometry.js";
import {
  changeSection,
  DIRECTIONS,
  directionName,
  emptyGrid,
  extend,
  findPanel,
  freeName,
  LIMITS,
  newSection,
  nudge,
  putPanel,
  removePlace,
  serialsOf,
  shiftRow,
  shorten,
  snap,
  startingRoof,
  takeOff,
  toLayout,
  toSections,
  USUAL_TILT,
} from "./roof-layout.js";
import { compass, drawRoof, placeOn } from "./roof-map.js";
import { panelIcon } from "./panel-status.js";
import { getJSON, saveJSON, state } from "./state.js";

const root = $("roof-editor");
const TEXT_PX = 11;
/** Metres around the roof, so that sections and panels can be moved outwards. */
const MARGIN = 1.2;
/** Metres that an arrow key moves a section. */
const SECTION_STEP = 0.5;
/** Rows and columns of the layouts to start a section with. */
const SHAPES = [[1, 4], [1, 8], [2, 3], [2, 5], [2, 8], [3, 4], [3, 6], [4, 5]];
const ARROWS = { ArrowLeft: { right: -1, down: 0 }, ArrowRight: { right: 1, down: 0 }, ArrowUp: { right: 0, down: -1 }, ArrowDown: { right: 0, down: 1 } };
const HELP = "Drag a panel to its place. Or tap a panel, then tap its place.";

/** The parts of the open editor that are drawn again after every change. */
let parts = null;
/** The sections being edited, the ones before each change, and the ones the editor opened with. */
let sections = [];
let history = [];
let opened = [];
/** The layout the server had when the editor opened, to notice one that somebody else saved since. */
let known = null;
/** What was tapped: a panel as {sn}, or an empty place as {section, row, col}. */
let chosen = null;
/** The index of the section whose settings show. */
let current = 0;
let isAdding = false;
/** The slope direction for the next section that is added. */
let addFaces = 180;
let view = null;
let drawnWidth = 0;
let stopDrag = () => false;
let onClosed = () => {};

export const isOpen = () => parts !== null;
const isShown = () => isOpen() && !$("view-panels").hidden;
const isChanged = () => isOpen() && sections !== opened;

const allPanels = () => [...state.panels.panels].sort((a, b) => a.number - b.number);
const loosePanels = () => {
  const placed = new Set(serialsOf(sections));
  return allPanels().filter((panel) => !placed.has(panel.sn));
};
/** The panel with this serial; undefined when it no longer reports. */
const reportingPanel = (sn) => state.panels.panels.find((panel) => panel.sn === sn);
const panelName = (sn) => {
  const panel = reportingPanel(sn);
  return panel ? `Panel ${panel.number}` : `The panel ${sn}, which no longer reports,`;
};

/** Every serial that can be on the roof: the panels that report, and those that were placed and no longer do. */
const knownPanels = () => {
  const reporting = allPanels().map(({ sn, number }) => ({ sn, number }));
  const known = new Set(reporting.map((panel) => panel.sn));
  return [...reporting, ...serialsOf(sections).filter((sn) => !known.has(sn)).map((sn) => ({ sn }))];
};
const knownSerials = () => knownPanels().map((panel) => panel.sn);

function button(label, onclick, { className = "btn btn-quiet", iconName = null, ...attrs } = {}) {
  return el("button", { type: "button", className, onclick, ...attrs }, [iconName ? icon(iconName) : null, label ? el("span", { text: label }) : null]);
}

export function open() {
  known = state.roof;
  sections = opened = known ? toSections(known) : startingRoof(allPanels().map((panel) => panel.sn));
  history = [];
  chosen = null;
  current = 0;
  isAdding = false;
  build();
  $("panels-shown").hidden = true;
  root.hidden = false;
  draw(known ? HELP : `Your panels are in the order of their numbers. ${HELP}`);
  root.scrollIntoView();
  $("re-title").focus({ preventScroll: true });
}

function close() {
  stopDrag();
  parts = null;
  root.hidden = true;
  root.replaceChildren();
  $("panels-shown").hidden = false;
  onClosed();
  $("roof-edit").focus();
}

function cancel() {
  if (!isChanged()) close();
  else roofDialog.ask("Leave without saving?", "The changes you made to the roof will be lost.", "Keep editing", "Leave without saving", close);
}

/** Save, also a roof that is right as it started. Ask first when that loses the empty places of a roof with panels still to place. */
function finish() {
  const count = sections.flatMap((section) => section.cells).filter((cell) => !cell.sn).length;
  if (known && !isChanged()) close();
  else if (!count || !loosePanels().length) save();
  else {
    const text = `Only panels are saved. The ${plural(count, "empty place is", `${count} empty places are`)} not kept, but you can add places again later with Add a row or Add a column.`;
    roofDialog.ask("Save the unfinished roof?", text, "Keep editing", "Save", save);
  }
}

async function save() {
  const layout = toLayout(sections);
  parts.save.disabled = true;
  try {
    const { layout: newest } = await getJSON("/api/roof");
    if (!isOpen()) return;
    if ([known, layout].every((expected) => JSON.stringify(expected) !== JSON.stringify(newest))) {
      parts.save.disabled = false;
      askToReplace(newest);
      return;
    }
    state.roof = (await saveJSON("/api/roof", { layout })).layout;
    if (isOpen()) close();
  } catch (error) {
    console.warn(error);
    if (!isOpen()) return;
    parts.save.disabled = false;
    say(error.status ? `The roof was not saved: ${error.data?.error || `error ${error.status}`}.` : "The roof was not saved, because the solar computer did not answer. Try again in a moment.", true);
  }
}

function askToReplace(newest) {
  const replace = () => {
    known = newest;
    save();
  };
  roofDialog.ask("Replace the other roof?", "Somebody changed the saved roof after you opened the editor. If you save yours, their changes are lost.", "Keep editing", "Replace it", replace);
}

/** Take over changed sections; undo goes back to the ones before. */
function change(next, message, focusKey = null) {
  if (next !== sections) {
    history.push(sections);
    sections = next;
  }
  draw(message, focusKey);
}

function undo() {
  if (!history.length) return;
  sections = history.pop();
  chosen = null;
  draw("The last change is undone.");
}

function say(message, isProblem = false) {
  parts.message.textContent = message;
  parts.message.classList.toggle("is-problem", isProblem);
}

/** The parts that stay while the editor is open: the bar, the roof, the panels to place, and the settings below. */
function build() {
  const file = el("input", { type: "file", accept: ".csv,.tsv,.txt,text/csv,text/plain", className: "sr-only", tabindex: "-1", "aria-hidden": "true" });
  file.addEventListener("change", () => {
    if (file.files.length) readFile(file.files[0]);
    file.value = "";
  });
  parts = {
    file,
    undo: button("Undo", undo, { iconName: "undo", "data-key": "undo" }),
    save: button("Save", finish, { className: "btn" }),
    message: el("p", { className: "re-message", role: "status" }),
    actions: el("div", { className: "re-actions" }),
    canvas: el("div", { className: "roof-map" }),
    tray: el("div", { className: "re-tray" }),
    settings: el("div", { className: "re-settings" }),
    files: el("section", { className: "card re-card" }),
  };
  parts.scroller = el("div", { className: "roof-scroll" }, [parts.canvas]);
  parts.bar = el("div", { className: "re-bar" }, [
    el("h2", { id: "re-title", tabindex: "-1", text: "Your roof" }),
    parts.undo,
    button("Cancel", cancel),
    parts.save,
    parts.message,
  ]);
  setChildren(root, [
    parts.bar,
    el("div", { className: "card roof-card" }, [el("div", { className: "roof-bar" }, [compass()]), parts.scroller]),
    parts.tray,
    parts.settings,
    parts.files,
    file,
  ]);
}

/** Draw everything again, and keep the keyboard where it was (or move it to focusKey). */
function draw(message, focusKey = null) {
  const key = focusKey || (root.contains(document.activeElement) ? document.activeElement.dataset.key : null);
  current = Math.max(0, Math.min(current, sections.length - 1));
  parts.undo.disabled = !history.length;
  say(message);
  drawActions();
  drawSections();
  drawTray();
  drawSettings();
  drawFiles();
  if (key) root.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus({ preventScroll: !focusKey });
}

/** Fit the open editor to a new window width. The height alone changes while a phone scrolls. */
export function redraw() {
  if (!isOpen() || parts.scroller.clientWidth === drawnWidth) return;
  stopDrag();
  drawSections();
}

function drawSections() {
  drawnWidth = parts.scroller.clientWidth;
  if (!sections.length) {
    view = null;
    parts.canvas.style.cssText = "";
    setChildren(parts.canvas, [el("p", { className: "re-empty", text: "Your roof is empty. Add its first section below, or read a file." })]);
    return;
  }
  view = drawRoof(parts.canvas, sections, { width: drawnWidth, textPx: TEXT_PX, margin: MARGIN, cell: placeNode, name: nameButton });
  if (sections.length > 1) for (const node of sectionNodes(current)) node.classList.add("is-current");
}

/** A section's piece of roof and its name on the drawing. */
const sectionNodes = (index) => [parts.canvas.children[index], parts.canvas.children[sections.length + index]];

const placeKey = (index, { row, col }) => `place-${index}-${row}-${col}`;

function placeNode(cell, section) {
  const index = sections.indexOf(section);
  const spot = { section: index, row: cell.row, col: cell.col };
  if (cell.sn) return panelButton(cell.sn, `, ${section.name}`, () => tapPanel(cell.sn, spot));
  const isChosen = chosen && chosen.section === index && chosen.row === cell.row && chosen.col === cell.col;
  return el(
    "button",
    {
      type: "button",
      className: "re-place",
      "data-key": placeKey(index, cell),
      "aria-pressed": String(Boolean(isChosen)),
      "aria-label": `Empty place, ${section.name}, row ${cell.row + 1}, place ${cell.col + 1}`,
      onclick: () => tapPlace(spot),
    },
    [icon("plus")]
  );
}

/** A panel in the editor, on the roof or waiting beside it: its number and the end of its serial number. */
function panelButton(sn, where, onclick) {
  const panel = reportingPanel(sn);
  return el(
    "button",
    {
      type: "button",
      className: "rp ink-light",
      title: sn,
      "data-sn": sn,
      "data-key": `panel-${sn}`,
      "aria-pressed": String(chosen !== null && chosen.sn === sn),
      "aria-label": `${panel ? `Panel ${panel.number}` : "Panel that no longer reports"}${where}, serial number ${sn}`,
      onclick,
    },
    [
      panelIcon("zero"),
      el("span", { className: "rp-text" }, [el("span", { className: "rp-value", text: panel ? String(panel.number) : "?" }), el("span", { className: "rp-serial", text: sn.slice(-4) })]),
    ]
  );
}

function nameButton(section) {
  const index = sections.indexOf(section);
  return el(
    "button",
    { type: "button", "data-section": index, "data-key": `name-${index}`, "aria-label": `Section ${section.name}. Arrow keys move it.`, onclick: () => chooseSection(index) },
    [el("strong", { text: section.name })]
  );
}

function chooseSection(index) {
  current = index;
  chosen = null;
  isAdding = false;
  draw(`${sections[index].name} is chosen. Drag it, or change it below.`);
}

function choose(what, message) {
  chosen = what;
  draw(message);
}

/** Tap on a panel: choose it, or put the chosen one in its place. */
function tapPanel(sn, spot = null) {
  if (chosen && chosen.sn === sn) choose(null, HELP);
  else if (chosen && !chosen.sn) put(sn, chosen);
  else if (chosen && chosen.sn && spot) put(chosen.sn, spot);
  else {
    if (spot) current = spot.section;
    choose({ sn }, spot ? `${panelName(sn)} is chosen. Tap its new place, or drag it.` : `${panelName(sn)} is chosen. Tap its place on the roof.`);
  }
}

function tapPlace(spot) {
  if (chosen && chosen.sn) put(chosen.sn, spot);
  else {
    current = spot.section;
    choose(spot, "This place is chosen. Tap the panel that belongs here.");
  }
}

/** Put a panel on a spot. A panel that was waiting makes the next one chosen, so a row fills up tap by tap. */
function put(sn, spot, choosesNext = true) {
  if (!findPanel(sections, sn) && serialsOf(sections).length >= LIMITS.panels) {
    draw(`A roof can have ${LIMITS.panels} panels.`);
    return;
  }
  const waiting = loosePanels();
  const index = waiting.findIndex((panel) => panel.sn === sn);
  const there = sections[spot.section].cells.find((cell) => cell.row === spot.row && cell.col === spot.col);
  const next = choosesNext && chosen && chosen.sn && index >= 0 ? waiting[index + 1] || (index > 0 && waiting[0]) : null;
  chosen = next ? { sn: next.sn } : null;
  current = spot.section;
  isAdding = false;
  const replaced = there && there.sn !== sn ? there.sn : null;
  const outcome = index < 0 ? "took its old place" : reportingPanel(replaced) ? "waits below the roof" : "is off the roof";
  change(putPanel(sections, sn, spot), `${panelName(sn)} is in ${sections[spot.section].name}.${replaced ? ` ${panelName(replaced)} ${outcome}.` : ""}${next ? ` ${panelName(next.sn)} is next: tap its place.` : ""}`, `panel-${sn}`);
}

function remove(sn) {
  chosen = null;
  change(takeOff(sections, sn), `${panelName(sn)} is off the roof.`, `panel-${sn}`);
}

/** What can be done with the chosen panel or place, besides moving it. */
function drawActions() {
  const spot = chosen && (chosen.sn ? findPanel(sections, chosen.sn) : chosen);
  parts.actions.hidden = !spot;
  if (!spot) return;
  const shift = (name, by) => {
    const node = button("", () => moveRow(spot, by), { className: "icon-btn", iconName: name, "data-key": `shift-${by}`, "aria-label": `Move the row by half a panel, ${by < 0 ? "back" : "forward"}` });
    node.firstChild.style.rotate = `${turnOf(sections[spot.section])}deg`;
    return node;
  };
  setChildren(parts.actions, [
    el("span", { text: "Row" }),
    shift("arrowLeft", -0.5),
    shift("arrowRight", 0.5),
    chosen.sn
      ? button("Take off", () => remove(chosen.sn))
      : button("Remove this place", () => {
          chosen = null;
          change(removePlace(sections, spot), "The place is removed.");
        }),
  ]);
}

function moveRow(spot, by) {
  const cells = sections[spot.section].cells;
  const next = shiftRow(sections, spot, by);
  if (next !== sections && !chosen.sn) {
    const index = cells.filter((cell) => cell.row !== spot.row).length + cells.filter((cell) => cell.row === spot.row).findIndex((cell) => cell.col === spot.col);
    const { row, col } = next[spot.section].cells[index];
    chosen = { section: spot.section, row, col };
  }
  change(next, next === sections ? "There is no room to move this row." : "The row moved by half a panel.");
}

function drawTray() {
  const waiting = loosePanels();
  const scrolled = parts.tray.querySelector(".re-chips")?.scrollLeft || 0;
  const chips = el("div", { className: "re-chips" }, waiting.map((panel) => panelButton(panel.sn, ", not placed yet", () => tapPanel(panel.sn))));
  setChildren(parts.tray, [
    el("p", { className: "re-tray-title" }, waiting.length ? [el("strong", { text: "Not placed yet: " }), String(waiting.length)] : [icon("check"), "All panels are on the roof."]),
    waiting.length ? chips : null,
    parts.actions,
  ]);
  chips.scrollLeft = scrolled;
}

function field(label, control, help = null) {
  return el("label", { className: "re-field" }, [el("span", { className: "re-label", text: label }), control, help ? el("span", { className: "re-help", text: help }) : null]);
}

/** The eight directions, and the exact one when a file gave another. */
function directionSelect(faces, onChoose, key) {
  const choices = DIRECTIONS.map((name, index) => [index * 45, name]);
  if (faces % 45) choices.push([faces, directionName(faces)]);
  const node = el("select", { "data-key": key }, choices.map(([value, name]) => el("option", { value, text: name, selected: value === faces })));
  node.addEventListener("change", () => onChoose(Number(node.value)));
  return node;
}

/**
 * Use what was typed after the click or key that ended the typing has done its own work: drawing before that would
 * replace the button that is being pressed, or the field that is next.
 */
function onTyped(node, use) {
  node.addEventListener("change", () => {
    if (document.querySelector(":active")) window.addEventListener("click", use, { capture: true, once: true });
    else setTimeout(use);
  });
}

function numberInput(value, max, key, onSet) {
  const node = el("input", { type: "number", min: 0, max, step: "any", value, inputmode: "decimal", "data-key": key });
  onTyped(node, () => {
    if (node.value !== "" && node.checkValidity()) onSet(Number(node.value));
    else {
      node.value = value;
      say(`Write a number from 0 to ${max}.`, true);
    }
  });
  return node;
}

function drawSettings() {
  parts.settings.replaceChildren(sections.length && !isAdding ? sectionCard(sections[current]) : addCard());
}

function sectionCard(section) {
  const index = current;
  const set = (changes, message) => change(changeSection(sections, index, changes), message);
  const name = el("input", { type: "text", maxlength: LIMITS.name, value: section.name, autocomplete: "off", "data-key": "name" });
  onTyped(name, () => {
    const text = shorten(name.value.trim());
    if (text && text !== section.name) set({ name: text }, `The section is called ${text} now.`);
    else name.value = section.name;
  });
  const turn = (faces) => set({ faces }, `${section.name} slopes down to the ${directionName(faces).toLowerCase()} now.`);
  const way = (panels, label) =>
    el("button", { type: "button", "aria-pressed": String(section.panels === panels), "data-key": panels, onclick: () => set({ panels }, `The panels of ${section.name} are ${label.toLowerCase()} now.`) }, [label]);
  const grow = (what, label) => button(label, () => change(extend(sections, current, what), "The new places are empty. Tap a panel, then its place."), { iconName: "plus", "data-key": what });
  return el("section", { className: "card re-card", "aria-label": `Section ${section.name}` }, [
    el("div", { className: "re-card-head" }, [
      el("h3", { text: section.name }),
      button("Add another section", () => {
        isAdding = true;
        draw("Choose the shape of the new section.", "add-faces");
      }, { iconName: "plus", disabled: sections.length >= LIMITS.sections }),
    ]),
    el("div", { className: "re-fields" }, [
      field("Name", name),
      field("Slopes down to the", directionSelect(section.faces, turn, "faces")),
      field("Exact direction, in degrees", numberInput(section.faces, LIMITS.faces, "degrees", turn), "South is 180, west is 270."),
      field("Steepness, in degrees", numberInput(section.tilt, LIMITS.tilt, "tilt", (tilt) => set({ tilt }, `${section.name} has a slope of ${tilt} degrees now.`)), `Not sure? ${USUAL_TILT} is usual.`),
    ]),
    el("div", { className: "re-row" }, [
      el("div", { className: "segmented", role: "group", "aria-label": "How the panels are put on" }, [way("portrait", "Upright"), way("landscape", "On their side")]),
      grow("row", "Add a row"),
      grow("column", "Add a column"),
      button("Remove section", removeSection, { "data-key": "remove-section" }),
    ]),
  ]);
}

function removeSection() {
  const { name, cells } = sections[current];
  const count = cells.filter(({ sn }) => reportingPanel(sn)).length;
  chosen = null;
  change(
    sections.filter((_, index) => index !== current),
    `${name} is removed.${count ? ` ${count} ${plural(count, "panel waits", "panels wait")} below the roof.` : ""}`
  );
}

function addCard() {
  const shape = ([rows, cols]) => {
    const grid = el("span", { className: "re-shape-grid", "aria-hidden": "true" }, Array.from({ length: rows * cols }, () => el("i")));
    grid.style.setProperty("--cols", cols);
    return el("button", { type: "button", className: "re-shape", onclick: () => addSection(rows, cols) }, [grid, el("span", { text: `${rows} ${plural(rows, "row", "rows")} of ${cols}` })]);
  };
  return el("section", { className: "card re-card", "aria-label": "Add a section" }, [
    el("div", { className: "re-card-head" }, [
      el("h3", { text: "Add a section of the roof" }),
      sections.length
        ? button("Close", () => {
            isAdding = false;
            draw(HELP);
          })
        : null,
    ]),
    el("div", { className: "re-fields" }, [
      field(
        "It slopes down to the",
        directionSelect(addFaces, (faces) => (addFaces = faces), "add-faces"),
        "Stand in front of this side of the house and look at the panels: this is the direction behind you."
      ),
    ]),
    el("p", { className: "re-label", text: "Choose the shape that is the most like it. You can change it later." }),
    el("div", { className: "re-shapes" }, SHAPES.map(shape)),
  ]);
}

function addSection(rows, cols) {
  const section = newSection(freeName(sections), addFaces, emptyGrid(rows, cols));
  const next = [...sections, settle(section, sections)];
  current = next.length - 1;
  isAdding = false;
  const [first] = loosePanels();
  chosen = first ? { sn: first.sn } : null;
  change(next, `${section.name} is added.${first ? ` ${panelName(first.sn)} is chosen: tap its place, or choose another panel.` : ""}`);
  parts.scroller.scrollIntoView({ block: "nearest" });
}

function drawFiles() {
  const isPlaced = serialsOf(sections).length > 0;
  setChildren(parts.files, [
    el("h3", { text: "Or use a file" }),
    el("p", { text: "Download the file, open it in any spreadsheet program, and move the serial numbers until they look like your roof. Save it as CSV, then choose it here or drop it on this page." }),
    el("p", { className: "re-help", text: "Each row in the file is a row of panels, seen from the ground in front of that side of the house. An empty cell is a gap, and the word half moves the rest of a row by half a panel." }),
    el("div", { className: "re-row" }, [
      button("Choose a file", () => parts.file.click(), { className: "btn", "data-key": "choose-file" }),
      button("Download a file to start with", () => download("roof-template.csv", templateRoof(allPanels().map((panel) => panel.sn))), { iconName: "down" }),
      isPlaced ? button("Download this roof", downloadRoof, { iconName: "down" }) : null,
      sections.length ? button("Remove the whole roof", removeRoof) : null,
    ]),
  ]);
}

function download(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  el("a", { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

function downloadRoof() {
  const { sections: saved } = toLayout(sections);
  const filled = saved.filter((section) => section.cells.length);
  download("roof.csv", writeRoof(filled, knownSerials()));
  if (hasHalfRows(filled)) say("A file has no half steps between rows, so panels that sit half a panel lower are in a row of their own.");
}

function removeRoof() {
  const clear = () => {
    chosen = null;
    change([], "The roof is empty. Press Save to remove it, or Undo to get it back.");
  };
  roofDialog.ask("Remove the whole roof?", "All sections go, and every panel waits to be placed again. The Panels screen changes when you press Save.", "Keep it", "Remove", clear);
}

function readFile(file) {
  const use = (read) => {
    chosen = null;
    current = 0;
    isAdding = false;
    change(read, "This is the roof from the file. Drag its sections to where they belong, then press Save.");
  };
  roofDialog.previewFile(file, knownPanels(), use, () => parts.file.click());
}

/** The spot of the section nearest to the pointer where this panel can go, or null. */
function spotAt(event, sn) {
  if (!view) return null;
  const point = view.toDrawing(event.clientX, event.clientY);
  return sections
    .map((section, index) => ({ section: index, ...snap(section, toGrid(section, point), sn) }))
    .filter((spot) => spot.off !== undefined)
    .reduce((best, spot) => (!best || spot.off < best.off ? spot : best), null);
}

function dragPanel(node) {
  const { sn } = node.dataset;
  const ghost = node.cloneNode(true);
  const mark = el("span", { className: "re-drop" });
  const isOverTray = (event) => event.clientY >= parts.tray.getBoundingClientRect().top;
  let spot = null;
  return {
    onStart() {
      const [width, height] = [node.offsetWidth, node.offsetHeight];
      ghost.className = "rp ink-light re-ghost";
      ghost.style.cssText = `--w:${width}px;--h:${height}px`;
      root.append(ghost);
      node.classList.add("is-dragged");
    },
    onMove(event) {
      ghost.style.left = `${event.clientX}px`;
      ghost.style.top = `${event.clientY}px`;
      spot = isOverTray(event) ? null : spotAt(event, sn);
      mark.remove();
      if (!spot) return;
      placeOn(mark, sections[spot.section], spot, view.scale);
      parts.canvas.children[spot.section].append(mark);
    },
    onEnd() {
      ghost.remove();
      mark.remove();
      node.classList.remove("is-dragged");
    },
    onDrop(event) {
      if (spot) put(sn, spot, false);
      else if (isOverTray(event) && findPanel(sections, sn)) remove(sn);
      else say(`${panelName(sn)} stays where it was.`);
    },
  };
}

function dragSection(index, start) {
  const from = view.toDrawing(start.clientX, start.clientY);
  const nodes = sectionNodes(index);
  const { x, y, name } = sections[index];
  let to = from;
  return {
    onStart: () => nodes[0].classList.add("is-moving"),
    onMove(event) {
      to = view.toDrawing(event.clientX, event.clientY);
      for (const node of nodes) node.style.translate = `${(to.x - from.x) * view.scale}px ${(from.y - to.y) * view.scale}px`;
    },
    onEnd() {
      nodes[0].classList.remove("is-moving");
      for (const node of nodes) node.style.translate = "";
    },
    onDrop() {
      current = index;
      isAdding = false;
      change(changeSection(sections, index, { x: x + to.x - from.x, y: y + to.y - from.y }), `${name} moved.`);
    },
  };
}

/** What a press can drag. A finger drags only what is chosen, so that it can still scroll the page over the roof. */
function pick(event) {
  const isTouch = event.pointerType === "touch";
  const panel = event.target.closest(".rp");
  if (panel && (!isTouch || parts.tray.contains(panel) || panel.getAttribute("aria-pressed") === "true")) return dragPanel(panel);
  if (!view) return null;
  const surface = event.target.closest(".rm-section");
  const index = surface ? [...parts.canvas.children].indexOf(surface) : Number(event.target.closest("[data-section]")?.dataset.section ?? NaN);
  return Number.isNaN(index) || (isTouch && index !== current) ? null : dragSection(index, event);
}

/** A tap on the roof beside the places: the chosen panel goes there, else the section is chosen. */
function onSurfaceClick(event) {
  if (!event.target.matches(".rm-section, .roof-map")) return;
  const spot = chosen && chosen.sn ? spotAt(event, chosen.sn) : null;
  if (spot) put(chosen.sn, spot);
  else if (event.target.matches(".rm-section")) chooseSection([...parts.canvas.children].indexOf(event.target));
}

function onKey(event) {
  if (!isShown() || event.target.matches("input, select") || document.querySelector("dialog[open]")) return;
  const { sn, section } = event.target.dataset;
  if (event.key === "Escape") {
    if (!stopDrag() && chosen) choose(null, HELP);
  } else if (event.key.toLowerCase() === "z" && (event.metaKey || event.ctrlKey) && !event.shiftKey) {
    event.preventDefault();
    undo();
  } else if (sn && findPanel(sections, sn) && ["Delete", "Backspace"].includes(event.key)) {
    event.preventDefault();
    remove(sn);
  } else if (ARROWS[event.key] && section !== undefined) {
    event.preventDefault();
    const { x, y, name } = sections[section];
    const { right, down } = ARROWS[event.key];
    change(changeSection(sections, Number(section), { x: x + right * SECTION_STEP, y: y - down * SECTION_STEP }), `${name} moved.`);
  } else if (ARROWS[event.key] && sn && findPanel(sections, sn)) {
    event.preventDefault();
    const at = sections[findPanel(sections, sn).section];
    const next = nudge(sections, sn, gridStep(at, ARROWS[event.key]));
    if (chosen && !chosen.sn) chosen = null;
    change(next, next === sections ? `${panelName(sn)} can't go further.` : `${panelName(sn)} moved.`);
  }
}

/** The part of the window between the editor's bar and the panels to place. */
const roofView = () => ({ top: Math.max(0, parts.bar.getBoundingClientRect().bottom), bottom: Math.min(window.innerHeight, parts.tray.getBoundingClientRect().top) });

/** onClose runs after the editor closes, to show the Panels screen again. */
export function init(onClose) {
  onClosed = onClose;
  roofDialog.init();
  stopDrag = initDragging(root, pick, () => parts.scroller, roofView);
  root.addEventListener("click", onSurfaceClick);
  document.addEventListener("keydown", onKey);
  window.addEventListener("beforeunload", (event) => {
    if (isChanged()) event.preventDefault();
  });
  for (const type of ["dragover", "drop"]) {
    window.addEventListener(type, (event) => {
      if (!isOpen() || !event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      if (type === "drop" && event.dataTransfer.files.length && isShown()) readFile(event.dataTransfer.files[0]);
    });
  }
}
