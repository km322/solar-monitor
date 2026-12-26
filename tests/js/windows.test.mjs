/** The windows over the page: Troubleshoot, Check against PG&E and a panel's details. */

import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { $, request, requested, settle } from "./page.mjs";
import * as checkDialog from "../../solar_monitor/static/js/check-dialog.js";
import * as panelDialog from "../../solar_monitor/static/js/panel-dialog.js";
import * as pgeDialog from "../../solar_monitor/static/js/pge-dialog.js";

const RAN_AT = new Date(2026, 11, 24, 12).getTime() / 1000;
const CHECK = {
  ran_at: RAN_AT, seconds: 2, failures: 0, warnings: 0, finished: true, tips: [],
  steps: [{ title: "Reaching it", items: [{ kind: "ok", text: "<b>It</b> answered." }] }],
  logger: { running: false, polls: null, error: null, failures_in_a_row: 0, address: null, home_below_zero: null },
};
const PGE = {
  status: { state: "idle", options: [], problem: null, last_sync: null, last_attempt: null, last_error: null, account: null, needs_code: false, auth_failed: false },
  has_grid_meter: true, tolerance_kwh: 0.1, tolerance_pct: 10, summary: null, days: [], flagged: [], flagged_total: 0,
};
const PANEL = { sn: "A1", number: 1, status: "green", power_w: 200, today_kwh: 1.5 };
const DETAIL = {
  sn: "A1", model: "SPR", last_report: RAN_AT, daily: [{ date: "2026-12-24", label: "Thu", kwh: 1.5, estimated: false }],
  seven_day_average_kwh: 1.2, peak_w_today: 250, scale: { power_w_max: 400, daily_kwh_max: 2 }, today_curve: [], details: null,
};
const WINDOWS = [
  { name: "Troubleshoot", id: "check", body: "cd-body", close: "cd-close", open: () => $("check-open").click(), url: "/api/check", answer: CHECK, text: "Everything is working" },
  { name: "Check against PG&E", id: "pge", body: "pg-body", close: "pg-close", open: () => pgeDialog.open(), url: "/api/pge", answer: PGE, text: "Not checked yet" },
  { name: "A panel", id: "panel", body: "pd-body", close: "pd-close", open: () => panelDialog.openPanel(PANEL), url: "/api/panels/A1", answer: DETAIL, text: "7-day average" },
];

for (const { init } of [checkDialog, pgeDialog, panelDialog]) init(() => {});

beforeEach(async () => {
  for (const { id } of WINDOWS) if ($(`${id}-dialog`).open) $(`${id}-dialog`).close();
  for (const url of requested()) request(url).fail();
  await settle();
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
