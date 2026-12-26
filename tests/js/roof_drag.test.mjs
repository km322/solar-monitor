/** When a drag in the roof editor starts, scrolls, ends and drops. */

import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { $, fire, nextFrame } from "./roof_page.mjs";
import { initDragging } from "../../solar_monitor/static/js/roof-drag.js";

const root = $("drag-root");
const scroller = { getBoundingClientRect: () => ({ left: 0, right: 800 }), scrollBy() {} };
let calls = [];
const item = Object.fromEntries(["onStart", "onMove", "onEnd", "onDrop"].map((name) => [name, () => calls.push(name)]));
const stopDrag = initDragging(root, () => item, () => scroller, () => ({ top: 0, bottom: 600 }));
const at = (clientX, clientY, members = {}) => ({ pointerId: 1, button: 0, buttons: 1, clientX, clientY, ...members });

beforeEach(() => {
  stopDrag();
  calls = [];
  window.scrolled = 0;
});

test("a press that hardly moves is a click, not a drag", () => {
  fire(root, "pointerdown", at(100, 300));
  fire(root, "pointermove", at(103, 304));
  fire(root, "pointerup", at(103, 304));
  assert.deepEqual(calls, []);
});

test("a drag ends with a drop, and the click after it chooses nothing", () => {
  let clicks = 0;
  root.addEventListener("click", () => clicks++);
  fire(root, "pointerdown", at(100, 300));
  fire(root, "pointermove", at(110, 300));
  fire(root, "pointerup", at(110, 300));
  fire(root, "click");
  assert.deepEqual([calls, clicks], [["onStart", "onMove", "onEnd", "onDrop"], 0]);
});

test("a drag that is stopped, or whose button was let go outside the window, drops nothing", () => {
  for (const stop of [stopDrag, () => fire(root, "pointercancel", at(110, 300)), () => fire(root, "pointermove", at(120, 300, { buttons: 0 }))]) {
    calls = [];
    fire(root, "pointerdown", at(100, 300));
    fire(root, "pointermove", at(110, 300));
    stop();
    fire(root, "pointerup", at(110, 300));
    assert.deepEqual(calls, ["onStart", "onMove", "onEnd"]);
  }
});

test("a palm's touch that the browser cancels does not stop the drag of a pen", () => {
  fire(root, "pointerdown", at(100, 300));
  fire(root, "pointermove", at(110, 300));
  fire(root, "pointercancel", at(400, 500, { pointerId: 2 }));
  fire(root, "pointerup", at(110, 300));
  assert.deepEqual(calls, ["onStart", "onMove", "onEnd", "onDrop"]);
});

test("the page scrolls near an edge, but not before a drag that began there has left it", () => {
  fire(root, "pointerdown", at(100, 580));
  fire(root, "pointermove", at(110, 580));
  nextFrame(16);
  assert.equal(window.scrolled, 0);
  fire(root, "pointermove", at(110, 300));
  nextFrame(16);
  fire(root, "pointermove", at(110, 590));
  nextFrame(16);
  assert.ok(window.scrolled > 0);
});
