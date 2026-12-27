/** The Updates window: looking for a newer version, following an update through the restart, and what it says after that. */

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { $, clearPage, failAll, request, requested, settle } from "./page.mjs";

const CHECK = "/api/update/check";
const INSTALL = "/api/update/install";
const STATUS = "/api/update";
const NOTES = "https://github.com/km322/solar-monitor/releases/tag/v0.11.0";
const GUIDE = "https://github.com/km322/solar-monitor/blob/main/docs/maintenance.md#update";
const NONE = { version: "0.10.0", latest: null, available: false, step: null, problem: null, by_hand: false, notes: null, last: null };
const FOUND = { ...NONE, latest: "0.11.0", available: true, notes: NOTES };
const LAST = { from: "0.10.0", to: "0.11.0", ok: true };
const POLL_MS = 2000;
const MINUTE_MS = 60_000;

const shown = () => $("ud-body").textContent;
const heard = () => $("ud-status").textContent;
const press = (text) => $("ud-body").find("button", text).click();
const running = (step) => ({ ...FOUND, step });
const stepOnScreen = () => $("ud-body").find("ol")?.children.find((row) => row.getAttribute("aria-current") === "step").textContent;

async function answer(url, body, options) {
  request(url).answer(body, options);
  await settle();
}

async function fail(url) {
  request(url).fail();
  await settle();
}

/** Open the window and answer its check. */
async function openWith(body) {
  $("update-open").click();
  await answer(CHECK, body);
}

async function close() {
  $("ud-close").click();
  await settle();
}

function setHidden(isHidden) {
  document.hidden = isHidden;
  document.dispatchEvent(new Event("visibilitychange"));
}

/** Let the next poll start, and return whether one did. */
function nextPoll(t) {
  t.mock.timers.tick(POLL_MS);
  return requested().includes(STATUS);
}

/** Start the update on a clock that the test moves. */
async function startUpdate(t) {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  await openWith(FOUND);
  press("Update");
  await answer(INSTALL, running("download"));
}

/** Load the page, or load it again: only what the browser stores for it stays. */
async function load(onClose = () => {}) {
  clearPage();
  const updateDialog = await import(`../../solar_monitor/static/js/update-dialog.js?${Math.random()}`);
  updateDialog.init(onClose);
}

beforeEach(async () => {
  sessionStorage.removeItem("updateTarget");
  await load();
});

afterEach(async () => {
  await close();
  await failAll();
});

test("it says that it looks, and then that this is the newest version", async () => {
  $("update-open").click();
  assert.match(shown(), /Looking for a newer version/);
  await answer(CHECK, { ...NONE, latest: "0.10.0" });
  assert.match(shown(), /You have the newest version.*Version 0\.10\.0/);
  assert.equal(heard(), "You have the newest version");
  assert.ok(!$("ud-body").find("button"));
});

test("a newer version comes with the Update button and a link to what is new", async () => {
  await openWith(FOUND);
  assert.match(shown(), /Version 0\.11\.0 is available.*about a minute/);
  assert.ok($("ud-body").find("button", "Update"));
  const link = $("ud-body").find("a", "What's new");
  assert.deepEqual(["href", "target", "rel"].map((name) => link.getAttribute(name)), [NOTES, "_blank", "noopener noreferrer"]);
});

test("notes that are not on GitHub get no link, and the version is only text", async () => {
  for (const notes of [null, "javascript:alert(1)", "http://github.com/km322", "https://github.com.example.com/", "https://github.com@example.com/"]) {
    await openWith({ ...FOUND, latest: "<b>9</b>", notes });
    assert.ok(!$("ud-body").find("a"), notes);
    assert.match(shown(), /Version <b>9<\/b> is available/);
    await close();
  }
});

test("a version that the button can't install shows the guide in place of it, with the reason when there is one", async () => {
  await openWith({ ...FOUND, by_hand: true });
  assert.match(shown(), /Version 0\.11\.0 is available.*Update this one by hand/);
  assert.ok(!$("ud-body").find("button"));
  assert.equal($("ud-body").find("a", "How to update").getAttribute("href"), GUIDE);
  await close();
  await openWith({ ...FOUND, by_hand: true, problem: "This version needs a new container." });
  assert.match(shown(), /needs a new container\. Update this one by hand/);
});

test("Try again repeats a check that did not work", async () => {
  await openWith({ ...NONE, problem: "Could not reach GitHub." });
  assert.match(shown(), /Could not check for updates.*Could not reach GitHub\./);
  press("Try again");
  await answer(CHECK, { error: "internal error" }, { status: 500 });
  assert.match(shown(), /Could not check for updates.*answered with an error/);
  press("Try again");
  await fail(CHECK);
  assert.match(shown(), /No answer from the solar computer/);
  press("Try again");
  await answer(CHECK, FOUND);
  assert.match(shown(), /is available/);
});

test("Update installs the version on screen, and each step is said once", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  await openWith(FOUND);
  press("Update");
  assert.equal(stepOnScreen(), "Download, current");
  const installing = request(INSTALL);
  assert.equal(String(installing.sent), "version=0.11.0");
  installing.answer(running("download"));
  await settle();
  const said = $("ud-status").children[0];
  assert.ok(nextPoll(t));
  await answer(STATUS, running("download"));
  assert.equal($("ud-status").children[0], said);
  nextPoll(t);
  await answer(STATUS, running("save"));
  assert.equal(heard(), "Updating to 0.11.0: Save a copy");
  assert.match(shown(), /Download, done.*Test, done.*Save a copy, current.*Restart, waiting/);
});

test("a version that is no longer the newest one is not installed, and Try again looks for that one", async () => {
  await openWith(FOUND);
  press("Update");
  await answer(INSTALL, { error: "That is no longer the newest version." }, { status: 409 });
  assert.match(shown(), /Version 0\.11\.0 was not installed.*That is no longer the newest version\./);
  press("Try again");
  assert.deepEqual(requested(), [CHECK]);
});

test("Try again does not start an update twice when nobody knows whether it started", async () => {
  await openWith(FOUND);
  press("Update");
  await fail(INSTALL);
  assert.match(shown(), /No answer from the solar computer/);
  press("Try again");
  assert.deepEqual(requested(), [STATUS]);
  await answer(STATUS, running("test"));
  assert.equal(stepOnScreen(), "Test, current");
});

test("an update that someone else started is joined", async () => {
  await openWith(running("test"));
  assert.match(shown(), /Updating to 0\.11\.0/);
  assert.equal(stepOnScreen(), "Test, current");
  assert.equal(sessionStorage.getItem("updateTarget"), "0.11.0");
});

test("an update that stops says why, or that it needs a person", async (t) => {
  await startUpdate(t);
  nextPoll(t);
  await answer(STATUS, { ...FOUND, problem: "There is not enough free space." });
  assert.match(shown(), /Version 0\.11\.0 was not installed.*There is not enough free space\./);
  assert.ok(!nextPoll(t));
  press("Try again");
  await answer(CHECK, FOUND);
  press("Update");
  await answer(INSTALL, { ...FOUND, by_hand: true, problem: "This version needs a new container." });
  assert.match(shown(), /is available.*needs a new container/);
  assert.equal(sessionStorage.getItem("updateTarget"), null);
});

test("a closed window asks for nothing, and shows the progress when it opens again", async (t) => {
  await startUpdate(t);
  await close();
  assert.ok(!nextPoll(t));
  $("update-open").click();
  assert.equal(stepOnScreen(), "Download, current");
  assert.deepEqual(requested(), [STATUS]);
  $("ud-close").click();
  $("update-open").click();
  await settle();
  assert.deepEqual(requested(), [STATUS]);
  await answer(STATUS, running("test"));
  assert.equal(stepOnScreen(), "Test, current");
  assert.ok(nextPoll(t));
});

test("a hidden page asks for nothing, and asks at once when it is back", async (t) => {
  await startUpdate(t);
  setHidden(true);
  assert.ok(!nextPoll(t));
  setHidden(false);
  assert.deepEqual(requested(), [STATUS]);
  setHidden(true);
  assert.deepEqual(requested(), []);
  setHidden(false);
  await answer(STATUS, running("test"));
  assert.ok(nextPoll(t));
  await close();
  setHidden(true);
  setHidden(false);
  assert.deepEqual(requested(), []);
});

test("an update that starts while the page is hidden is followed when it is back", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  $("update-open").click();
  setHidden(true);
  await answer(CHECK, running("download"));
  assert.ok(!nextPoll(t));
  setHidden(false);
  assert.deepEqual(requested(), [STATUS]);
});

test("the next question waits for the last answer, but not for longer than 10 seconds", async (t) => {
  await startUpdate(t);
  nextPoll(t);
  for (let i = 0; i < 4; i++) {
    assert.ok(nextPoll(t));
    assert.deepEqual(requested(), [STATUS]);
  }
  t.mock.timers.tick(POLL_MS);
  assert.deepEqual(requested(), []);
  await settle();
  assert.ok(nextPoll(t));
  assert.equal(stepOnScreen(), "Download, current");
});

test("the server may be away for the restart, whichever step came last", async (t) => {
  await startUpdate(t);
  nextPoll(t);
  await answer(STATUS, running("test"));
  nextPoll(t);
  await fail(STATUS);
  assert.equal(stepOnScreen(), "Restart, current");
  nextPoll(t);
  await answer(STATUS, null, { status: 502 });
  assert.equal(stepOnScreen(), "Restart, current");
  nextPoll(t);
  await answer(STATUS, { ...NONE, last: { ...LAST, ok: false } });
  assert.match(shown(), /Version 0\.11\.0 did not start.*Version 0\.10\.0 is back/);
  assert.ok(!nextPoll(t));
});

test("after 5 minutes without an answer it says to look at the solar computer, and Try again waits anew", async (t) => {
  await startUpdate(t);
  for (let waited = 0; waited <= 5 * MINUTE_MS; waited += POLL_MS) {
    assert.doesNotMatch(shown(), /did not come back/);
    assert.ok(nextPoll(t));
    await fail(STATUS);
  }
  assert.match(shown(), /The solar computer did not come back.*look at it/);
  assert.ok(!nextPoll(t));
  press("Try again");
  await fail(STATUS);
  assert.equal(stepOnScreen(), "Restart, current");
  nextPoll(t);
  await answer(STATUS, { ...NONE, last: LAST, version: "0.11.0" });
  assert.match(shown(), /Updated to 0\.11\.0/);
});

test("the time that the window was closed does not count as time without an answer", async (t) => {
  await startUpdate(t);
  nextPoll(t);
  await fail(STATUS);
  await close();
  t.mock.timers.tick(10 * MINUTE_MS);
  $("update-open").click();
  await fail(STATUS);
  assert.doesNotMatch(shown(), /did not come back/);
});

test("any answer starts the 5 minutes anew", async (t) => {
  await startUpdate(t);
  for (let i = 0; i < 2; i++) {
    nextPoll(t);
    await fail(STATUS);
    t.mock.timers.tick(4 * MINUTE_MS);
    await settle();
    nextPoll(t);
    await answer(STATUS, running("restart"));
  }
  nextPoll(t);
  await fail(STATUS);
  assert.equal(stepOnScreen(), "Restart, current");
});

test("how an older update ended is not shown", async () => {
  for (const ok of [true, false]) {
    await openWith({ ...NONE, version: "0.11.0", latest: "0.11.0", last: { ...LAST, ok } });
    assert.match(shown(), /You have the newest version/);
    await close();
  }
  await openWith(running("test"));
  await close();
  $("update-open").click();
  await answer(STATUS, { ...NONE, last: { from: "0.9.0", to: "0.10.0", ok: true } });
  assert.match(shown(), /Version 0\.11\.0 was not installed.*Version 0\.10\.0 still runs/);
});

test("closing the window lets the page catch up", async () => {
  let closes = 0;
  await load(() => closes++);
  await openWith(FOUND);
  assert.equal(closes, 0);
  await close();
  assert.equal(closes, 1);
});

test("after the reload the window opens once and says how the update ended", async () => {
  for (const [body, text] of [
    [{ ...NONE, version: "0.11.0", last: LAST }, /Updated to 0\.11\.0/],
    [{ ...NONE, last: { ...LAST, ok: false } }, /Version 0\.11\.0 did not start.*Version 0\.10\.0 is back/],
  ]) {
    await openWith(running("restart"));
    await close();
    await load();
    assert.deepEqual([$("update-dialog").open, requested()], [true, [STATUS]]);
    await answer(STATUS, body);
    assert.match(shown(), text);
    await close();
    await load();
    assert.deepEqual([$("update-dialog").open, requested()], [false, []]);
  }
});

test("a browser that may not store anything still follows the update", async (t) => {
  const refuse = () => {
    throw new Error("not allowed");
  };
  t.mock.method(sessionStorage, "getItem", refuse);
  t.mock.method(sessionStorage, "setItem", refuse);
  t.mock.method(sessionStorage, "removeItem", refuse);
  t.mock.method(console, "warn", () => {});
  await openWith(running("test"));
  assert.equal(stepOnScreen(), "Test, current");
  await close();
  await load();
  assert.ok(!$("update-dialog").open);
});

test("closing the window right after Update does not lose the update", async () => {
  await openWith(FOUND);
  press("Update");
  await close();
  await load();
  await answer(STATUS, { ...NONE, version: "0.11.0", last: LAST });
  assert.match(shown(), /Updated to 0\.11\.0/);
});

/** This one comes last: the page that it leaves drops every later answer. */
test("a page that is about to reload keeps the step on screen and the update in mind", async (t) => {
  const reloaded = t.mock.method(location, "reload");
  await openWith(running("restart"));
  await close();
  $("update-open").click();
  await answer(STATUS, { ...NONE, version: "0.11.0", last: LAST }, { version: "2" });
  assert.equal(reloaded.mock.callCount(), 1);
  assert.equal(stepOnScreen(), "Restart, current");
  assert.equal(sessionStorage.getItem("updateTarget"), "0.11.0");
});
