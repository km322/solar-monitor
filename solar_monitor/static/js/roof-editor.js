/**
 * The roof editor on the Panels screen. It changes a copy of the layout, which only Save sends to the server. Dragging
 * moves a panel or a section, and a tap chooses it: only what can be done with that shows below the roof. Move does the
 * same as dragging with two taps or the keyboard.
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
  isAt,
  LIMITS,
  newSection,
  nudge,
  putPanel,
  readingOrder,
  removePlace,
  serialsOf,
  shiftRow,
  shorten,
  snap,
  startingRoof,
  swapNumber,
  takeOff,
  toLayout,
  toSections,
  USUAL_TILT,
} from "./roof-layout.js";
import { compass, drawRoof, placeOn } from "./roof-map.js";
import { panelIcon } from "./panel-status.js";
import { getJSON, saveJSON, state } from "./state.js";
import { field } from "./ui.js";

const root = $("roof-editor");
const TEXT_PX = 11;
/** Metres around the roof, so that sections and panels can be moved outwards. */
const MARGIN = 1.2;
/** Metres that an arrow key moves a section. */
const SECTION_STEP = 0.5;
/** Rows and columns of the shapes to start a section with. */
const SHAPES = [[1, 4], [1, 8], [2, 3], [2, 5], [2, 8], [3, 4], [3, 6], [4, 5]];
/** Room around something focused on the roof, for the frame that shows it. */
const FOCUS_GAP_PX = 12;
const ARROWS = { ArrowLeft: { right: -1, down: 0 }, ArrowRight: { right: 1, down: 0 }, ArrowUp: { right: 0, down: -1 }, ArrowDown: { right: 0, down: 1 } };
const HELP = "Tap a panel or the roof's name, then drag it or change it below.";

/** The parts of the editor that are drawn again after every change; null while it is closed. */
let parts = null;
/** The sections being edited, and the serials in the order of their panels' numbers. */
let sections = [];
let numbers = [];
/** What both were before each change. */
let history = [];
/** What both are on the server, or were when the editor opened. */
let saved = {};
/** The layout the server has, as far as the editor knows, to notice one that somebody else saved since. */
let known = null;
/**
 * What was tapped: a panel as {sn}, with isMoving while its new place is asked for; an empty place as {section, row,
 * col}; a section as {section}; or {isAdding} for a new one.
 */
let chosen = null;
/** The slope direction for the next section that is added. */
let addFaces = 180;
/** What takes over the values typed in fields, once the click or key that ended the typing is over. */
let typed = [];
/** What drawRoof returned for the drawing; null without sections. */
let view = null;
let drawnWidth = 0;
let isSaving = false;
let stopDrag;
let onClosed;

export const isOpen = () => parts !== null;
const isShown = () => isOpen() && !$("view-panels").hidden;
const isChosenSection = (index) => chosen !== null && chosen.section === index && chosen.row === undefined;
const isChanged = () => isOpen() && (sections !== saved.sections || numbers !== saved.numbers);

/** The panels that report, with the numbers they have here. One that is new since the editor opened has the server's. */
const allPanels = (order = numbers) => state.panels.panels.map((panel) => ({ ...panel, number: order.indexOf(panel.sn) + 1 || panel.number })).sort((a, b) => a.number - b.number);
const loosePanels = () => allPanels().filter((panel) => !findPanel(sections, panel.sn));
/** The panel with this serial; undefined when it no longer reports. */
const reportingPanel = (sn) => allPanels().find((panel) => panel.sn === sn);
const panelName = (sn) => {
  const panel = reportingPanel(sn);
  return panel ? `Panel ${panel.number}` : `The panel ${sn}, which no longer reports,`;
};

/** The panels that can be on the roof: those that report, and as {sn} those that were placed and no longer do. */
const knownPanels = () => [...allPanels(), ...serialsOf(sections).filter((sn) => !reportingPanel(sn)).map((sn) => ({ sn }))];

function button(label, onclick, { className = "btn btn-quiet", iconName, ...attrs } = {}) {
  return el("button", { type: "button", className, onclick, ...attrs }, [iconName ? icon(iconName) : null, label ? el("span", { text: label }) : null]);
}

export function open() {
  known = state.roof;
  numbers = [...state.panels.panels].sort((a, b) => a.number - b.number).map((panel) => panel.sn);
  sections = known ? toSections(known) : startingRoof(numbers);
  saved = { sections, numbers };
  history = [];
  chosen = null;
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
  else roofDialog.ask("Leave without saving?", "Your changes will be lost.", "Keep editing", "Leave without saving", close);
}

/** Save, also a roof that is right as it started. Ask first when that loses the empty places of a roof with panels still to place. */
function finish() {
  const hasEmpty = sections.some((section) => section.cells.some((cell) => !cell.sn));
  if (known && !isChanged()) close();
  else if (!hasEmpty || !loosePanels().length) save();
  else roofDialog.ask("Save the unfinished roof?", "Empty places are not kept.", "Keep editing", "Save", save);
}

/** Save the roof and close the editor, which stays open for what was changed while the server was saving. */
async function save() {
  if (isSaving) return;
  const saving = { sections, numbers };
  const layout = toLayout(sections, numbers);
  isSaving = true;
  try {
    const { layout: newest } = await getJSON("/api/roof");
    if (!isOpen()) return;
    if ([known, layout].every((expected) => JSON.stringify(expected) !== JSON.stringify(newest))) askToReplace(newest);
    else {
      state.roof = known = (await saveJSON("/api/roof", { layout })).layout;
      state.panels = { ...state.panels, panels: allPanels(saving.numbers) };
      saved = saving;
      if (isOpen() && !isChanged()) close();
    }
  } catch (error) {
    console.warn(error);
    if (isOpen()) say(error.status ? `The roof was not saved: ${error.data?.error || `error ${error.status}`}.` : "The roof was not saved, because the solar computer did not answer. Try again in a moment.", true);
  } finally {
    isSaving = false;
  }
}

function askToReplace(newest) {
  const replace = () => {
    known = newest;
    save();
  };
  roofDialog.ask("Replace the other roof?", "Somebody else changed the roof meanwhile. Saving yours replaces it.", "Keep editing", "Replace it", replace);
}

/** Take over changed sections or numbers, unless they are the same ones. */
function change(next, message, focusKey = null, nextNumbers = numbers) {
  if (next !== sections || nextNumbers !== numbers) {
    history.push({ sections, numbers });
    sections = next;
    numbers = nextNumbers;
  }
  draw(message, focusKey);
}

function undo() {
  if (!history.length) return;
  ({ sections, numbers } = history.pop());
  chosen = null;
  draw("The last change is undone.");
}

function say(message, isProblem = false) {
  parts.message.textContent = message;
  parts.message.classList.toggle("is-problem", isProblem);
}

/** The parts that stay while the editor is open. */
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
    tools: el("div", { className: "re-tools" }),
    canvas: el("div", { className: "roof-map" }),
    tray: el("div"),
  };
  parts.below = el("div", { className: "re-below" }, [parts.tray, parts.tools]);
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
    parts.below,
    file,
  ]);
}

/**
 * Draw everything again. The keyboard's focus stays where it was, or goes to focusKey. After a new number its menu stays
 * the same one, so that a number with two digits can be typed.
 */
function draw(message, focusKey = null) {
  const key = focusKey || focusedKey();
  parts.undo.disabled = !history.length;
  say(message);
  if (focusKey !== "number") drawTools();
  drawSections();
  drawTray();
  focusOn(key);
}

/** The data-key of what has the focus in the editor: empty for something without one, null when the focus is elsewhere. */
const focusedKey = () => (root.contains(document.activeElement) ? document.activeElement.dataset.key || "" : null);

/** Give the focus back after drawing, where it can be seen. It goes to the title when what had it is gone. */
function focusOn(key) {
  if (key === null) return;
  const found = key && root.querySelector(`[data-key="${CSS.escape(key)}"]`);
  const node = found && !found.disabled ? found : $("re-title");
  node.focus({ preventScroll: true });
  if (!parts.canvas.contains(node)) {
    if (parts.below.contains(node)) node.scrollIntoView({ block: "nearest" });
    return;
  }
  const box = node.getBoundingClientRect();
  const { top, bottom } = roofView();
  window.scrollBy(0, Math.min(box.top - top - FOCUS_GAP_PX, Math.max(0, box.bottom - bottom + FOCUS_GAP_PX)));
}

/** Fit the open editor to a new window width. The height alone changes while a phone scrolls. */
export function redraw() {
  if (!isOpen() || parts.scroller.clientWidth === drawnWidth) return;
  const key = focusedKey();
  drawSections();
  focusOn(key);
}

/** Draw the roof. That replaces what is being dragged, so a drag ends. */
function drawSections() {
  stopDrag();
  drawnWidth = parts.scroller.clientWidth;
  if (!sections.length) {
    view = null;
    parts.canvas.style.cssText = "";
    setChildren(parts.canvas, [el("p", { className: "re-empty", text: "Your roof is empty. Add its first section below." })]);
    return;
  }
  view = drawRoof(parts.canvas, sections, { width: drawnWidth, textPx: TEXT_PX, margin: MARGIN, cell: placeNode, name: nameButton });
  sections.forEach((_, index) => {
    for (const node of sectionNodes(index)) {
      node.setAttribute("data-section", index);
      node.classList.toggle("is-current", isChosenSection(index));
    }
  });
}

/** A section's piece of roof and its name on the drawing. */
const sectionNodes = (index) => [parts.canvas.children[index], parts.canvas.children[sections.length + index]];

const placeName = ({ row, col }) => `row ${row + 1}, place ${col + 1}`;

function placeNode({ sn, row, col }, section) {
  const index = sections.indexOf(section);
  const spot = { section: index, row, col };
  if (sn) return panelButton(sn, `, ${section.name}, ${placeName(spot)}`, () => tapPanel(sn, spot));
  return el(
    "button",
    {
      type: "button",
      className: "re-place",
      "data-key": `place-${index}-${row}-${col}`,
      "aria-pressed": String(chosen?.section === index && isAt(chosen, spot)),
      "aria-label": `Empty place, ${section.name}, ${placeName(spot)}`,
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
      className: "rp",
      title: sn,
      "data-sn": sn,
      "data-key": `panel-${sn}`,
      "aria-pressed": String(chosen?.sn === sn),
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
    { type: "button", "data-key": `name-${index}`, "aria-label": `Section ${section.name}. Arrow keys move it.`, "aria-pressed": String(isChosenSection(index)), onclick: () => chooseSection(index) },
    [el("strong", { text: section.name }), icon("pencil")]
  );
}

function choose(what, message, focusKey) {
  chosen = what;
  draw(message, focusKey);
}

/** Choose nothing. The focus goes back to what was chosen, because its tools are gone. */
function chooseNothing() {
  const { sn, section, row, col } = chosen;
  choose(null, HELP, sn ? `panel-${sn}` : section === undefined ? "add" : row === undefined ? `name-${section}` : `place-${section}-${row}-${col}`);
}

const chooseSection = (index) => (isChosenSection(index) ? chooseNothing() : choose({ section: index }, `${sections[index].name} is chosen. Drag it, or change it below.`));
const choosePanel = (sn) => choose({ sn }, `${panelName(sn)} is chosen. Drag it, or change it below.`);
const startMove = (sn) => choose({ sn, isMoving: true }, `${panelName(sn)} is chosen. Now tap its new place.`);

/** Tap on a panel: choose it, or finish the move of another one. A panel that waits below the roof moves at once. */
function tapPanel(sn, spot = null) {
  if (chosen?.sn === sn) chooseNothing();
  else if (chosen?.row !== undefined) put(sn, chosen, false);
  else if (chosen?.isMoving && spot) put(chosen.sn, spot);
  else if (spot) choosePanel(sn);
  else if (sections.length) startMove(sn);
  else say("Add a section first.");
}

function tapPlace(spot) {
  if (chosen?.isMoving) put(chosen.sn, spot);
  else choose(spot, "This place is chosen. Tap the panel that belongs here.");
}

/** Put a panel on a spot. After a waiting panel the next one is chosen, if wanted, so that a row fills up tap by tap. */
function put(sn, spot, choosesNext = true) {
  if (!findPanel(sections, sn) && serialsOf(sections).length >= LIMITS.panels) {
    draw(`A roof can have ${LIMITS.panels} panels.`);
    return;
  }
  const waiting = loosePanels();
  const index = waiting.findIndex((panel) => panel.sn === sn);
  const next = choosesNext && index >= 0 ? waiting[index + 1] || (index > 0 && waiting[0]) : null;
  chosen = next ? { sn: next.sn, isMoving: true } : null;
  const { name, cells } = sections[spot.section];
  const there = cells.find((cell) => isAt(cell, spot))?.sn;
  const message = [`${panelName(sn)} is in ${name}.`];
  if (there && there !== sn) message.push(`${panelName(there)} ${index < 0 ? "took its old place" : reportingPanel(there) ? "waits below the roof" : "is off the roof"}.`);
  if (next) message.push(`${panelName(next.sn)} is next: tap its place.`);
  change(putPanel(sections, sn, spot), message.join(" "), `panel-${sn}`);
}

function remove(sn) {
  chosen = null;
  change(takeOff(sections, sn), `${panelName(sn)} is off the roof.`, `panel-${sn}`);
}

/** What can be done with what is chosen, or with the whole roof when nothing is. */
function currentTools() {
  if (!sections.length || chosen?.isAdding) return addTools();
  if (!chosen) return roofTools();
  if (chosen.sn) return panelTools(chosen.sn);
  return chosen.row === undefined ? sectionTools(chosen.section) : placeTools(chosen);
}

function drawTools() {
  const isMoreOpen = parts.tools.querySelector("details")?.open;
  setChildren(parts.tools, currentTools());
  if (isMoreOpen) parts.tools.querySelector("details")?.setAttribute("open", "");
}

const head = (title) => el("div", { className: "re-head" }, [el("h3", { text: title }), button("", chooseNothing, { className: "icon-btn", iconName: "close", "data-key": "close", "aria-label": "Close" })]);
const row = (children) => el("div", { className: "re-row" }, children);

const fileButton = () => button("Use a file", useFile, { "data-key": "file" });

function roofTools() {
  const order = numbersInOrder();
  const numberAll = () => change(sections, "The panels are numbered from the top left of each section.", "undo", order);
  return [
    row([
      order.some((sn, index) => sn !== numbers[index]) ? button("Number in order", numberAll, { "data-key": "number-all" }) : null,
      button("Add a section", () => choose({ isAdding: true }, "Choose the direction and the shape of the new section.", "add-faces"), { iconName: "plus", "data-key": "add", disabled: sections.length >= LIMITS.sections }),
      fileButton(),
    ]),
  ];
}

/** The serials in the order of their places on the roof, then those of the panels that wait. */
const numbersInOrder = () => [...new Set([...readingOrder(sections).filter(reportingPanel), ...numbers])];

function panelTools(sn) {
  const place = findPanel(sections, sn);
  return [
    head(`Panel ${sn}`),
    row([
      numbered().includes(sn) ? el("label", {}, ["Number ", numberSelect(sn)]) : null,
      place ? button("Move", () => (chosen.isMoving ? choosePanel(sn) : startMove(sn)), { "data-key": "move", "aria-pressed": String(chosen.isMoving === true) }) : null,
      place ? button("Take off", () => remove(sn)) : null,
      place ? shiftTools(place) : null,
    ]),
  ];
}

function placeTools(spot) {
  const removeIt = () => {
    chosen = null;
    change(removePlace(sections, spot), "The place is removed.", "undo");
  };
  return [head("Empty place"), row([button("Remove this place", removeIt), shiftTools(spot)])];
}

/** Move the whole row of a place by half a panel. */
function shiftTools(spot) {
  const shift = (name, by) => {
    const node = button("", () => moveRow(spot, by), { className: "icon-btn", iconName: name, "data-key": `shift-${by}`, "aria-label": `Move the row by half a panel, ${by < 0 ? "back" : "forward"}` });
    node.firstChild.style.rotate = `${turnOf(sections[spot.section])}deg`;
    return node;
  };
  return el("span", { className: "re-shift" }, ["Shift row ", shift("arrowLeft", -0.5), shift("arrowRight", 0.5)]);
}

/** The panels whose numbers a saved roof keeps. */
const numbered = () => numbers.slice(0, LIMITS.panels);

/**
 * The number of a panel. Another choice swaps it with the panel that has that one. Each choice starts from the same
 * order and is the same change for Undo, because the keyboard goes through the numbers in between.
 */
function numberSelect(sn) {
  const order = numbers;
  const number = numbers.indexOf(sn) + 1;
  const node = el("select", { "data-key": "number" }, numbered().map((_, index) => el("option", { value: index + 1, text: index + 1, selected: index + 1 === number })));
  node.addEventListener("change", () => {
    const chosenNumber = Number(node.value);
    if (numbers !== order) ({ sections, numbers } = history.pop());
    if (chosenNumber === number) draw(`This is panel ${number} again.`, "number");
    else change(sections, `Panel ${number} is panel ${chosenNumber} now, and panel ${chosenNumber} is panel ${number}.`, "number", swapNumber(order, sn, chosenNumber));
  });
  return node;
}

function moveRow(spot, by) {
  const next = shiftRow(sections, spot, by);
  if (!chosen.sn) {
    const index = sections[spot.section].cells.findIndex((cell) => isAt(cell, spot));
    const { row, col } = next[spot.section].cells[index];
    chosen = { section: spot.section, row, col };
  }
  change(next, next === sections ? "There is no room to move this row." : "The row moved by half a panel.");
}

/** The panels that are not on the roof yet. */
function drawTray() {
  const waiting = loosePanels();
  const scrolled = parts.tray.querySelector(".re-chips")?.scrollLeft || 0;
  const chips = el("div", { className: "re-chips" }, waiting.map((panel) => panelButton(panel.sn, ", not placed yet", () => tapPanel(panel.sn))));
  parts.tray.hidden = !waiting.length;
  setChildren(parts.tray, [el("p", { className: "re-tray-title" }, [el("strong", { text: "Not placed yet: " }), String(waiting.length)]), chips]);
  chips.scrollLeft = scrolled;
  chips.classList.toggle("is-wide", chips.scrollWidth > chips.clientWidth);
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
 * Use what was typed in a field, but not at once: drawing then would replace the button that is being pressed, or the
 * field that is next.
 */
function onTyped(node, use) {
  node.addEventListener("change", () => {
    typed.push(use);
    if (!document.querySelector(":active")) setTimeout(finishTyping);
  });
}

function finishTyping() {
  const uses = typed;
  typed = [];
  if (isOpen()) uses.forEach((use) => use());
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

function sectionTools(index) {
  const section = sections[index];
  const set = (changes, message) => change(changeSection(sections, index, changes), message);
  const name = el("input", { type: "text", maxlength: LIMITS.name, value: section.name, autocomplete: "off", "data-key": "name" });
  onTyped(name, () => {
    const text = shorten(name.value.trim());
    if (text && text !== section.name) set({ name: text }, `The section is called ${text} now.`);
    else name.value = section.name;
  });
  const turn = (faces) => set({ faces }, `${sections[index].name} slopes down to the ${directionName(faces).toLowerCase()} now.`);
  const way = (panels, label) =>
    el("button", { type: "button", "aria-pressed": String(section.panels === panels), "data-key": panels, onclick: () => set({ panels }, `The panels of ${sections[index].name} are ${label.toLowerCase()} now.`) }, [label]);
  const grow = (what, label) => button(label, () => change(extend(sections, index, what), "The new places are empty. Drag panels there, or tap a place and then its panel."), { iconName: "plus", "data-key": what, "aria-label": `Add a ${what}` });
  return [
    head(section.name),
    el("div", { className: "re-fields" }, [field("Name", name), field("Slopes to the", directionSelect(section.faces, turn, "faces"))]),
    row([
      el("div", { className: "segmented", role: "group", "aria-label": "How the panels are put on" }, [way("portrait", "Upright"), way("landscape", "On their side")]),
      grow("row", "Row"),
      grow("column", "Column"),
    ]),
    el("details", {}, [
      el("summary", { text: "More", "data-key": "more", onclick: toggleMore }),
      el("div", { className: "re-fields" }, [
        field("Exact direction", numberInput(section.faces, LIMITS.faces, "degrees", turn), "In degrees. 0 is north, 90 is east."),
        field("Steepness", numberInput(section.tilt, LIMITS.tilt, "tilt", (tilt) => set({ tilt }, `${sections[index].name} has a slope of ${tilt} degrees now.`)), `In degrees. ${USUAL_TILT} is usual.`),
      ]),
      button("Remove section", () => removeSection(index), { "data-key": "remove-section" }),
    ]),
  ];
}

/** Open or close More. The browser would do that with an old one, when this click also took over a typed value. */
function toggleMore(event) {
  event.preventDefault();
  parts.tools.querySelector("details").toggleAttribute("open");
}

function removeSection(index) {
  const { name, cells } = sections[index];
  const count = cells.filter(({ sn }) => reportingPanel(sn)).length;
  const next = sections.filter((_, other) => other !== index);
  const waiting = count ? ` ${count} ${plural(count, "panel waits", "panels wait")} below the roof.` : "";
  chosen = null;
  change(next, next.length ? `${name} is removed.${waiting}` : "The roof is empty. Press Save to remove it and the panels' numbers, or Undo to get it back.", "undo");
}

function addTools() {
  const shape = ([rows, cols]) => {
    const grid = el("span", { className: "re-shape-grid", "aria-hidden": "true" }, Array.from({ length: rows * cols }, () => el("i")));
    grid.style.setProperty("--cols", cols);
    return el("button", { type: "button", className: "re-shape", "aria-label": `${rows} ${plural(rows, "row", "rows")} of ${cols}`, onclick: () => addSection(rows, cols) }, [grid]);
  };
  const direction = directionSelect(addFaces, (faces) => (addFaces = faces), "add-faces");
  return [
    sections.length ? head("New section") : null,
    el("div", { className: "re-fields" }, [field("Slopes to the", direction, "The direction behind you when you look at these panels from the ground.")]),
    el("p", { className: "re-label", text: "Choose the closest shape." }),
    el("div", { className: "re-shapes" }, SHAPES.map(shape)),
    sections.length ? null : row([fileButton()]),
  ];
}

function addSection(rows, cols) {
  const section = newSection(freeName(sections), addFaces, emptyGrid(rows, cols));
  const next = [...sections, settle(section, sections)];
  const [first] = loosePanels();
  chosen = first ? { sn: first.sn, isMoving: true } : null;
  change(next, `${section.name} is added. ${first ? `${panelName(first.sn)} is first: tap its place, or choose another panel.` : "Tap a place and then its panel."}`, first ? `panel-${first.sn}` : `name-${sections.length}`);
  parts.scroller.scrollIntoView({ block: "nearest" });
}

function useFile() {
  const help = "You can also arrange the roof in a spreadsheet program. Download it, move the serial numbers until they look like the roof from the ground in front of it, save it as CSV and choose that file here.";
  roofDialog.show("Use a file", "Close", [el("p", { text: help })], [["Download the roof", download], ["Choose a file", () => parts.file.click()]]);
}

/** Save the roof as a file, or one to start from when no panel is on it. */
function download() {
  const filled = (toLayout(sections, numbers)?.sections || []).filter((section) => section.cells.length);
  const text = filled.length ? writeRoof(filled, knownPanels().map((panel) => panel.sn)) : templateRoof(numbers);
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  el("a", { href: url, download: "roof.csv" }).click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
  if (hasHalfRows(filled)) say("A file has no half steps between rows, so panels that sit half a panel lower are in a row of their own.");
}

async function readFile(file) {
  const text = await roofDialog.readText(file);
  if (!isShown()) return;
  const use = (read) => {
    chosen = null;
    change(read, "This is the roof from the file. Drag its sections to where they belong, then press Save.");
  };
  roofDialog.previewFile(file.name, text, knownPanels(), use, () => parts.file.click());
}

/** The spot nearest to the pointer where this panel can go; undefined when none is near. */
function spotAt(event, sn) {
  const point = view?.toDrawing(event.clientX, event.clientY);
  return sections
    .map((section, index) => ({ section: index, ...snap(section, toGrid(section, point), sn) }))
    .filter((spot) => spot.off !== undefined)
    .sort((a, b) => a.off - b.off)[0];
}

/** The index of the section that a node on the drawing belongs to, by its roof or its name; -1 for any other node. */
function sectionOf(node) {
  const drawn = node.closest(".rm-section, .rm-name");
  return drawn ? Number(drawn.dataset.section) : -1;
}

function moveSection(index, east, north) {
  const { x, y, name } = sections[index];
  change(changeSection(sections, index, { x: x + east, y: y + north }), `${name} moved.`);
}

function dragPanel(node) {
  const { sn } = node.dataset;
  const ghost = node.cloneNode(true);
  const mark = el("span", { className: "re-drop" });
  const isOnRoof = findPanel(sections, sn) !== null;
  let isOverTray = false;
  let spot = null;
  return {
    onStart() {
      const [width, height] = [node.offsetWidth, node.offsetHeight];
      ghost.className = "rp re-ghost";
      ghost.removeAttribute("aria-pressed");
      ghost.style.cssText = `--w:${width}px;--h:${height}px`;
      root.append(ghost);
      node.classList.add("is-dragged");
      root.style.minHeight = `${root.offsetHeight}px`;
      setChildren(parts.tools, [el("p", { text: isOnRoof ? "Drop it here to take it off the roof." : "Drop it on the roof." })]);
    },
    onMove(event) {
      ghost.style.left = `${event.clientX}px`;
      ghost.style.top = `${event.clientY}px`;
      isOverTray = event.clientY >= parts.below.getBoundingClientRect().top;
      spot = isOverTray ? null : spotAt(event, sn);
      mark.remove();
      if (!spot) return;
      placeOn(mark, sections[spot.section], spot, view.scale);
      parts.canvas.children[spot.section].append(mark);
    },
    onEnd() {
      ghost.remove();
      mark.remove();
      node.classList.remove("is-dragged");
      root.style.minHeight = "";
      drawTools();
    },
    onDrop() {
      finishTyping();
      if (spot) put(sn, spot, false);
      else if (isOverTray && isOnRoof) remove(sn);
      else say(`${panelName(sn)} stays where it was.`);
    },
  };
}

function dragSection(index, start) {
  const from = view.toDrawing(start.clientX, start.clientY);
  const nodes = sectionNodes(index);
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
      finishTyping();
      moveSection(index, to.x - from.x, to.y - from.y);
    },
  };
}

/** What a press can drag. A finger drags only what is chosen, so that it can still scroll the page over the roof. */
function pick(event) {
  const isTouch = event.pointerType === "touch";
  const panel = event.target.closest(".rp");
  if (panel && (!isTouch || parts.tray.contains(panel) || panel.getAttribute("aria-pressed") === "true")) return dragPanel(panel);
  const index = view ? sectionOf(event.target) : -1;
  return index < 0 || (isTouch && !isChosenSection(index)) ? null : dragSection(index, event);
}

/** A tap on the roof beside the places: a panel that is being moved goes there, else the section is chosen. */
function onSurfaceClick(event) {
  if (!event.target.matches(".rm-section, .roof-map")) return;
  const spot = chosen?.isMoving ? spotAt(event, chosen.sn) : null;
  if (spot) put(chosen.sn, spot);
  else if (event.target.matches(".rm-section")) chooseSection(sectionOf(event.target));
  else if (chosen) chooseNothing();
}

function onKey(event) {
  if (!isShown() || event.target.matches("input, select") || document.querySelector("dialog[open]")) return;
  const { sn, section } = event.target.dataset;
  const place = sn && findPanel(sections, sn);
  const arrow = ARROWS[event.key];
  if (event.key === "Escape") {
    if (!stopDrag() && chosen) chooseNothing();
  } else if (event.key.toLowerCase() === "z" && (event.metaKey || event.ctrlKey) && !event.shiftKey) {
    event.preventDefault();
    undo();
  } else if (place && ["Delete", "Backspace"].includes(event.key)) {
    event.preventDefault();
    remove(sn);
  } else if (arrow && section !== undefined) {
    event.preventDefault();
    moveSection(Number(section), arrow.right * SECTION_STEP, -arrow.down * SECTION_STEP);
  } else if (arrow && place) {
    event.preventDefault();
    const next = nudge(sections, sn, gridStep(sections[place.section], arrow));
    if (chosen?.row !== undefined) chosen = null;
    change(next, next === sections ? `${panelName(sn)} can't go further.` : `${panelName(sn)} moved to ${placeName(findPanel(next, sn))}.`);
  }
}

/** The part of the window between the editor's bar and the box below the roof. */
const roofView = () => ({ top: Math.max(0, parts.bar.getBoundingClientRect().bottom), bottom: Math.min(window.innerHeight, parts.below.getBoundingClientRect().top) });

/** Wire the editor. onClose runs after it closes, to show the Panels screen again. */
export function init(onClose) {
  onClosed = onClose;
  roofDialog.init();
  stopDrag = initDragging(root, pick, () => parts.scroller, roofView);
  root.addEventListener("click", onSurfaceClick);
  window.addEventListener("click", finishTyping, { capture: true });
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
