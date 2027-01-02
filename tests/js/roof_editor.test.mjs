/** The roof editor as it is used: tapping, dragging, typing, reading a file and saving. */

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { $, fire, page, settled } from "./roof_page.mjs";
import * as roofEditor from "../../solar_monitor/static/js/roof-editor.js";
import { state } from "../../solar_monitor/static/js/state.js";

const root = $("roof-editor");
const dialog = $("roof-dialog");
const SAVED = { sections: [{ name: "House", faces: 180, tilt: 20, panels: "portrait", x: 0, y: 0, cells: ["A1", "B2", "C3"].map((sn, col) => ({ sn, row: 0, col })) }] };
const OTHER = { sections: [{ ...SAVED.sections[0], name: "Other" }] };

/** The layout on the server, and every one that was sent to it. */
let onServer = null;
let sent = [];

const message = () => root.querySelector(".re-message").textContent;
const byKey = (key) => root.querySelector(`[data-key="${key}"]`);
const tap = (key) => fire(byKey(key), "click");
const press = (label, within = root) => fire(within.querySelectorAll("button").find((button) => button.textContent === label), "click");
const answer = (label) => press(label, $("rd-body"));
const onRoof = (layout) => layout.sections.flatMap(({ cells }) => cells.map(({ sn }) => sn));

/** Press on a node, move away, and let go below the roof, or do something else than letting go. */
const drag = (key, finish) => dragNode(byKey(key), finish);

function dragNode(node, finish = () => fire(root, "pointerup", { pointerId: 1, clientX: 50, clientY: 0 })) {
  fire(node, "pointerdown", { pointerId: 1, button: 0, clientX: 0, clientY: 0 });
  fire(root, "pointermove", { pointerId: 1, buttons: 1, clientX: 50, clientY: 0 });
  finish();
}

/** Move a panel without dragging it: where is a place, or the panel to swap it with. */
function move(panel, where) {
  tap(panel);
  tap("move");
  tap(where);
}

const selected = (key) => byKey(key).querySelector("option[selected]").value;

function type(key, text) {
  byKey(key).value = text;
  fire(byKey(key), "change");
}

roofEditor.init(() => {});

beforeEach(() => {
  state.panels = { panels: ["A1", "B2", "C3", "D4"].map((sn, index) => ({ sn, number: index + 1 })) };
  state.roof = onServer = SAVED;
  sent = [];
  page.isPressed = false;
  page.answer = (url, body) => {
    if (body) sent.push((onServer = body.layout));
    return { layout: onServer };
  };
  roofEditor.open();
});

/** The click that follows a drag is ignored for a moment, which must be over before the next test. */
afterEach(async () => {
  await settled();
  if (dialog.open) dialog.close();
  if (!roofEditor.isOpen()) return;
  press("Cancel");
  if (dialog.open) answer("Leave without saving");
});

test("a tap on another panel only chooses that one", () => {
  tap("panel-A1");
  tap("panel-C3");
  assert.deepEqual([message(), selected("number")], ["Panel 3 is chosen. Drag it, or change it below.", "3"]);
  press("Cancel");
  assert.deepEqual([dialog.open, roofEditor.isOpen()], [false, false]);
});

test("only what can be done with the chosen thing shows, and closing it brings the focus back to it", () => {
  const shown = () => ["add", "move", "name"].filter(byKey);
  assert.deepEqual(shown(), ["add"]);
  for (const [key, tools] of [["panel-A1", ["move"]], ["name-0", ["name"]], ["add", []]]) {
    tap(key);
    assert.deepEqual(shown(), tools);
    fire(root.querySelector('button[aria-label="Close"]'), "click");
    assert.deepEqual([shown(), document.activeElement], [["add"], byKey(key)]);
  }
});

test("a tap on an empty place moves a panel only after Move", () => {
  tap("name-0");
  tap("column");
  tap("panel-A1");
  tap("place-0-0-3");
  assert.equal(message(), "This place is chosen. Tap the panel that belongs here.");
  tap("close");
  move("panel-A1", "place-0-0-3");
  assert.equal(message(), "Panel 1 is in House.");
});

test("the focus goes to the title when what had it can't be used any more", async () => {
  drag("name-0");
  await settled();
  byKey("undo").focus();
  tap("undo");
  assert.equal(document.activeElement, $("re-title"));
});

test("Move and another panel swaps the two, and Save sends the roof and closes the editor", async () => {
  move("panel-A1", "panel-C3");
  assert.equal(message(), "Panel 1 is in House. Panel 3 took its old place.");
  press("Save");
  await settled();
  assert.deepEqual([sent.map(onRoof), roofEditor.isOpen()], [[["C3", "B2", "A1"]], false]);
  assert.deepEqual(state.roof, onServer);
});

test("the panels are numbered in the order of their places, and the Panels screen has the numbers after Save", async () => {
  assert.ok(!byKey("number-all"));
  move("panel-A1", "panel-C3");
  tap("number-all");
  assert.match(message(), /numbered from the top left/);
  assert.ok(!byKey("number-all"));
  assert.match(byKey("panel-C3").textContent, /^1/);
  press("Save");
  await settled();
  assert.deepEqual(sent[0].numbers, ["C3", "B2", "A1", "D4"]);
  assert.deepEqual(state.panels.panels.map(({ sn, number }) => sn + number), ["C31", "B22", "A13", "D44"]);
});

test("another number for a panel swaps it with the one that has it, and undo takes that back", () => {
  tap("panel-C3");
  type("number", "1");
  assert.equal(message(), "Panel 3 is panel 1 now, and panel 1 is panel 3.");
  assert.match(byKey("panel-A1").textContent, /^3/);
  tap("undo");
  assert.match(byKey("panel-A1").textContent, /^1/);
  press("Cancel");
  assert.deepEqual([dialog.open, roofEditor.isOpen()], [false, false]);
});

test("going through the numbers with the keyboard swaps only with the last one", () => {
  tap("panel-A1");
  const menu = byKey("number");
  for (const number of ["2", "3", "4"]) type("number", number);
  assert.equal(byKey("number"), menu);
  const shown = () => ["A1", "B2", "C3", "D4"].map((sn) => byKey(`panel-${sn}`).textContent[0]).join("");
  assert.equal(shown(), "4231");
  type("number", "1");
  assert.deepEqual([shown(), message()], ["1234", "This is panel 1 again."]);
  press("Cancel");
  assert.deepEqual([dialog.open, roofEditor.isOpen()], [false, false]);
});

test("going through the numbers with the keyboard is one change for Undo", () => {
  tap("panel-A1");
  for (const number of ["2", "3", "4"]) type("number", number);
  tap("undo");
  assert.match(byKey("panel-A1").textContent, /^1/);
  assert.ok(byKey("undo").disabled);
});

test("only a number that a saved roof keeps can be changed", () => {
  press("Cancel");
  state.panels = { panels: Array.from({ length: 70 }, (_, index) => ({ sn: index ? `P${index + 1}` : "A1", number: index + 1 })) };
  roofEditor.open();
  tap("panel-A1");
  assert.equal(byKey("number").querySelectorAll("option").length, 64);
  tap("panel-P70");
  assert.ok(!byKey("number"));
});

test("placing a waiting panel chooses the next one", () => {
  tap("panel-A1");
  press("Take off");
  assert.equal(message(), "Panel 1 is off the roof.");
  tap("name-0");
  tap("column");
  tap("panel-A1");
  tap("place-0-0-0");
  assert.equal(message(), "Panel 1 is in House. Panel 4 is next: tap its place.");
  tap("place-0-0-3");
  assert.equal(message(), "Panel 4 is in House.");
});

test("the row of a chosen place moves by half a panel, and the place stays chosen", () => {
  tap("name-0");
  tap("column");
  tap("place-0-0-3");
  tap("shift-0.5");
  tap("shift-0.5");
  assert.equal(message(), "The row moved by half a panel.");
  tap("panel-D4");
  assert.equal(message(), "Panel 4 is in House.");
});

test("leaving asks first only when something changed, and undo takes that back", () => {
  tap("name-0");
  tap("row");
  press("Cancel");
  assert.equal(dialog.open, true);
  answer("Keep editing");
  tap("undo");
  press("Cancel");
  assert.deepEqual([dialog.open, roofEditor.isOpen()], [false, false]);
});

test("a typed name is used when the key or click that ended the typing is over", async () => {
  tap("name-0");
  type("name", "Front");
  assert.notEqual(message(), "The section is called Front now.");
  await settled();
  assert.equal(message(), "The section is called Front now.");
  page.isPressed = true;
  type("name", "Back");
  tap("panel-A1");
  tap("name-0");
  assert.equal(message(), "Back is chosen. Drag it, or change it below.");
});

test("a button that ends the typing of a name already calls the section by it", () => {
  tap("name-0");
  page.isPressed = true;
  type("name", "Front");
  tap("landscape");
  assert.equal(message(), "The panels of Front are on their side now.");
});

test("a typed name is not lost when the press that ended the typing drags a panel", () => {
  tap("name-0");
  page.isPressed = true;
  type("name", "Front");
  drag("panel-B2");
  assert.deepEqual([message(), byKey("name-0").textContent], ["Panel 2 is off the roof.", "Front"]);
});

test("values typed in two fields are both used when no click came between them", async () => {
  tap("name-0");
  page.isPressed = true;
  type("name", "Front");
  page.isPressed = false;
  type("tilt", "33");
  await settled();
  assert.deepEqual([byKey("name").value, byKey("tilt").value], ["Front", "33"]);
});

test("a drag that starts beside the roof does not move its only section", () => {
  tap("name-0");
  const before = message();
  for (const node of [root.querySelectorAll("button").find((button) => button.textContent === "Save"), byKey("name"), $("re-title")]) dragNode(node);
  assert.equal(message(), before);
  press("Cancel");
  assert.deepEqual([dialog.open, roofEditor.isOpen()], [false, false]);
});

test("undo ends a drag, so that the drop does not bring the undone move back", () => {
  drag("name-0");
  assert.equal(message(), "House moved.");
  drag("name-0", () => {
    fire(root, "keydown", { key: "z", ctrlKey: true });
    fire(root, "pointerup", { pointerId: 1, clientX: 50, clientY: 0 });
  });
  assert.equal(message(), "The last change is undone.");
});

test("a section is added with a shape, and its first place waits for a panel that is not on the roof", () => {
  tap("add");
  type("add-faces", "270");
  fire(root.querySelector('button[aria-label="2 rows of 3"]'), "click");
  assert.equal(message(), "Roof 1 is added. Panel 4 is first: tap its place, or choose another panel.");
  tap("place-1-1-2");
  assert.equal(message(), "Panel 4 is in Roof 1.");
  tap("name-1");
  assert.equal(selected("faces"), "270");
});

test("removing the last section leaves an empty roof, which Save removes", async () => {
  tap("name-0");
  press("Remove section");
  assert.match(message(), /^The roof is empty\./);
  press("Save");
  await settled();
  assert.deepEqual([sent, roofEditor.isOpen()], [[null], false]);
});

test("the roof from a file is used after it was shown", async () => {
  const [file] = root.querySelectorAll("input").filter((input) => input.attributes.type === "file");
  file.files = [new File(["Section,Garage\nFaces,W\nPanels,Portrait\nLayout\nC3,A1\n"], "roof.csv")];
  fire(file, "change");
  await settled();
  assert.match($("rd-body").textContent, /2 panels in 1 section\..*2 panels are not in the file/);
  answer("Use this file");
  press("Save");
  await settled();
  assert.deepEqual(sent.map(onRoof), [["C3", "A1"]]);
});

test("a file that is read only after the editor closed is not shown", async () => {
  const [file] = root.querySelectorAll("input").filter((input) => input.attributes.type === "file");
  file.files = [new File(["Section,Garage\nLayout\nA1\n"], "roof.csv")];
  fire(file, "change");
  press("Cancel");
  await settled();
  assert.equal(dialog.open, false);
});

test("a roof that somebody else saved is replaced only after asking", async () => {
  move("panel-A1", "panel-C3");
  onServer = OTHER;
  press("Save");
  await settled();
  assert.deepEqual([$("rd-title").textContent, sent], ["Replace the other roof?", []]);
  answer("Replace it");
  await settled();
  assert.deepEqual([sent.map(onRoof), roofEditor.isOpen()], [[["C3", "B2", "A1"]], false]);
});

test("what changes while the server saves stays in the editor for the next save", async () => {
  move("panel-A1", "panel-C3");
  press("Save");
  move("panel-A1", "panel-B2");
  await settled();
  assert.deepEqual([sent.map(onRoof), roofEditor.isOpen()], [[["C3", "B2", "A1"]], true]);
  press("Save");
  await settled();
  assert.deepEqual([onRoof(onServer), roofEditor.isOpen()], [["C3", "A1", "B2"], false]);
});

test("an undo while the server saves is kept by the next save", async () => {
  move("panel-A1", "panel-C3");
  press("Save");
  tap("undo");
  await settled();
  assert.equal(roofEditor.isOpen(), true);
  press("Save");
  await settled();
  assert.deepEqual([onRoof(onServer), roofEditor.isOpen()], [["A1", "B2", "C3"], false]);
});

test("a value still being typed when a save closes the editor is dropped", async () => {
  move("panel-A1", "panel-C3");
  press("Save");
  tap("name-0");
  page.isPressed = true;
  type("name", "Front");
  await settled();
  fire(root, "click");
  assert.deepEqual([roofEditor.isOpen(), onServer.sections[0].name], [false, "House"]);
});

test("a roof that could not be saved stays open and says why", async (t) => {
  t.mock.method(console, "warn", () => {});
  for (const [failure, text] of [
    [() => ({ status: 400, error: "that is not a valid roof layout" }), "The roof was not saved: that is not a valid roof layout."],
    [() => ({ status: 500 }), "The roof was not saved: error 500."],
    [() => Promise.reject(new TypeError("no answer")), "The roof was not saved, because the solar computer did not answer. Try again in a moment."],
  ]) {
    tap("name-0");
    tap("row");
    tap("undo");
    move("panel-A1", "panel-C3");
    page.answer = failure;
    press("Save");
    await settled();
    assert.equal(message(), text);
  }
});
