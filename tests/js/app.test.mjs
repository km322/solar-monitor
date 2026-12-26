/** The page as a whole: what it asks the server for once. */

import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { $, request, requested, settle } from "./page.mjs";

const SESSION = { signin_enabled: false, check: true, pge: true, live: false, version: "1.2.3" };

mock.timers.enable({ apis: ["setInterval"] });
await import("../../solar_monitor/static/app.js");

test("the footer's links come with the next refresh when the server did not answer the first time", async () => {
  $("footer-tools").hidden = $("pge-open").hidden = true;
  request("/api/session").fail();
  await settle();
  assert.ok($("footer-tools").hidden);
  mock.timers.tick(60_000);
  request("/api/session").answer(SESSION);
  await settle();
  assert.deepEqual([$("footer-tools").hidden, $("pge-open").hidden, $("app-version").textContent], [false, false, "Version 1.2.3"]);
  mock.timers.tick(60_000);
  assert.ok(!requested().includes("/api/session"));
});
