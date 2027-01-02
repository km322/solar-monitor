/** The windows over the page: Troubleshoot, Check against PG&E, Updates and a panel's details. */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { beforeEach, test } from "node:test";
import { $, failAll, request, requested, settle } from "./page.mjs";
import * as checkDialog from "../../solar_monitor/static/js/check-dialog.js";
import * as panelDialog from "../../solar_monitor/static/js/panel-dialog.js";
import * as pgeDialog from "../../solar_monitor/static/js/pge-dialog.js";
import * as updateDialog from "../../solar_monitor/static/js/update-dialog.js";

const RAN_AT = new Date(2026, 11, 24, 12).getTime() / 1000;
const CHECK = {
  ran_at: RAN_AT, failures: 0, warnings: 0, finished: true, tips: [],
  steps: [{ title: "Reaching it", items: [{ kind: "ok", text: "<b>It</b> answered." }] }],
  logger: { running: false, polls: null, error: null, failures_in_a_row: 0, address: null, home_below_zero: null },
};
const PGE = {
  status: { state: "idle", options: [], problem: null, last_sync: null, last_attempt: null, last_error: null, needs_code: false, auth_failed: false },
  has_grid_meter: true, tolerance_kwh: 0.1, tolerance_pct: 10, summary: null, days: [], flagged: [], flagged_total: 0, older_since: null, can_pull_all: true,
};
const UPDATE = { version: "0.10.0", latest: "0.10.0", available: false, step: null, problem: null, by_hand: false, notes: null, last: null };
const PANEL = { sn: "A1", number: 1, status: "green", power_w: 200, today_kwh: 1.5 };
const DETAIL = {
  sn: "A1", model: "SPR", last_report: RAN_AT, daily: [{ date: "2026-12-24", label: "Thu", kwh: 1.5, estimated: false }],
  seven_day_average_kwh: 1.2, peak_w_today: 250, scale: { power_w_max: 400, daily_kwh_max: 2 }, today_curve: [], details: null,
};
const WINDOWS = [
  { name: "Troubleshoot", id: "check", body: "cd-body", close: "cd-close", open: () => $("check-open").click(), url: "/api/check", answer: CHECK, text: "Everything is working" },
  { name: "Check against PG&E", id: "pge", body: "pg-body", close: "pg-close", open: () => pgeDialog.open(), url: "/api/pge", answer: PGE, text: "Not checked yet" },
  { name: "Updates", id: "update", body: "ud-body", close: "ud-close", open: () => $("update-open").click(), url: "/api/update/check", answer: UPDATE, text: "You have the newest version" },
  { name: "A panel", id: "panel", body: "pd-body", close: "pd-close", open: () => panelDialog.openPanel(PANEL), url: "/api/panels/A1", answer: DETAIL, text: "7-day average" },
];

for (const { init } of [checkDialog, pgeDialog, updateDialog, panelDialog]) init(() => {});

beforeEach(async () => {
  for (const { id } of WINDOWS) if ($(`${id}-dialog`).open) $(`${id}-dialog`).close();
  await failAll();
});

for (const { name, id, body, close, open, url, answer, text } of WINDOWS) {
  test(`${name}: closing the window and opening it again at once still shows the answer`, async () => {
    open();
    request(url).answer(answer);
    await settle();
    $(close).click();
    open();
    await settle();
    request(url).answer(answer);
    await settle();
    assert.ok($(body).textContent.includes(text), $(body).textContent);
  });

  test(`${name}: an answer that comes after the window closed, or that a newer one replaced, is left out`, async () => {
    open();
    const old = request(url);
    $(close).click();
    await settle();
    open();
    request(url).answer(answer);
    await settle();
    const shown = $(body).textContent;
    old.fail();
    await settle();
    assert.equal($(body).textContent, shown);
  });

  test(`${name}: a click beside it closes it, but not the second one of the double-click that opened it`, () => {
    open();
    $(`${id}-dialog`).click(2);
    assert.ok($(`${id}-dialog`).open);
    $(`${id}-dialog`).click();
    assert.ok(!$(`${id}-dialog`).open);
  });
}

test("Troubleshoot shows what the server sends as text, never as HTML", async () => {
  $("check-open").click();
  request("/api/check").answer(CHECK);
  await settle();
  assert.ok($("cd-body").textContent.includes("<b>It</b> answered."));
});

const pge = (fields) => ({ ...PGE, status: { ...PGE.status, ...fields } });

/** Open the PG&E window where PG&E waits for a code, and send one. */
async function sendCode() {
  pgeDialog.open();
  request("/api/pge").answer(pge({ state: "code" }));
  await settle();
  $("pg-body").find("form").dispatchEvent(new Event("submit"));
  return request("/api/pge/mfa");
}

test("a code that PG&E did not accept can be entered again", async () => {
  (await sendCode()).answer({ error: "That code didn't work." }, { status: 400 });
  await settle();
  assert.ok($("pg-body").textContent.includes("That code didn't work."));
  assert.ok($("pg-body").find("form"));
});

test("a code that came too late shows where the check stands now, with the reason", async () => {
  (await sendCode()).answer({ error: "The sign-in timed out." }, { status: 409 });
  await settle();
  request("/api/pge").answer(PGE);
  await settle();
  assert.match($("pg-body").textContent, /The sign-in timed out\..*Not checked yet/);
});

test("Try again repeats a pull that got no answer, but never sends a code twice", async () => {
  (await sendCode()).fail();
  await settle();
  $("pg-body").find("button", "Try again").click();
  request("/api/pge").answer(PGE);
  await settle();
  $("pg-body").find("button", "Pull from PG&E now").click();
  assert.match($("pg-body").textContent, /Pulling from PG&E.*This can take a few minutes\./);
  request("/api/pge/sync").fail();
  await settle();
  $("pg-body").find("button", "Try again").click();
  assert.deepEqual(requested(), ["/api/pge/sync"]);
});

test("Pull all historical data says what History has, and Try again repeats it", async () => {
  pgeDialog.open();
  request("/api/pge").answer(PGE);
  await settle();
  $("pg-body").find("button", "Pull all historical data").click();
  request("/api/pge/sync").fail();
  await settle();
  $("pg-body").find("button", "Try again").click();
  const added = pge({ last_sync: RAN_AT, last_full_sync: RAN_AT });
  request("/api/pge/sync").answer({ ...added, older_since: new Date(2024, 2, 5).getTime() / 1000 });
  await settle();
  assert.match($("pg-body").textContent, /grid use since Tue, Mar 5, 2024/);
  assert.ok($("pg-body").find("button", "Pull all historical data"));
  pgeDialog.open();
  request("/api/pge").answer(added);
  await settle();
  assert.match($("pg-body").textContent, /PG&E has no hourly data from before/);
});

test("an ESP32, which answers before the pull is done, is asked again, and offers no historical data", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const board = (fields) => ({ ...pge(fields), can_pull_all: false });
  pgeDialog.open();
  request("/api/pge").answer(board({}));
  await settle();
  assert.ok(!$("pg-body").textContent.includes("historical"));
  $("pg-body").find("button", "Pull from PG&E now").click();
  request("/api/pge/sync").answer(board({ state: "running" }));
  await settle();
  assert.ok($("pg-body").textContent.includes("Pulling from PG&E"));
  t.mock.timers.tick(3000);
  request("/api/pge").answer(board({ state: "running" }));
  await settle();
  assert.ok($("pg-body").textContent.includes("Pulling from PG&E"));
  t.mock.timers.tick(3000);
  request("/api/pge").answer(board({ state: "code" }));
  await settle();
  assert.ok($("pg-body").find("form"));
});

test("a pull that runs elsewhere is waited for until the window closes", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  pgeDialog.open();
  for (let i = 0; i < 2; i++) {
    request("/api/pge").answer(pge({ state: "running" }));
    await settle();
    assert.ok($("pg-body").textContent.includes("already running"));
    assert.deepEqual(requested(), []);
    t.mock.timers.tick(3000);
  }
  request("/api/pge").answer(pge({ state: "running" }));
  await settle();
  $("pg-close").click();
  await settle();
  t.mock.timers.tick(3000);
  assert.deepEqual(requested(), []);
});

test("the spinner's slower turn for reduced motion comes after its usual one, which would undo it", () => {
  const css = readFileSync(new URL("../../solar_monitor/static/style.css", import.meta.url), "utf8");
  assert.ok(css.indexOf(".spinner { animation-duration: 3s; }") > css.indexOf("animation: spin"));
});
