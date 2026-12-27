/** The page as a whole: the address, what it asks for once, a session that ended, a new version, and no text as HTML. */

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { mock, test } from "node:test";
import { $, request, requested, settle } from "./page.mjs";
import { state } from "../../solar_monitor/static/js/state.js";

const SESSION = { signin_enabled: false, check: true, pge: true, live: false, version: "1.2.3", update: true };

mock.timers.enable({ apis: ["setInterval"] });
await import("../../solar_monitor/static/app.js");

test("the footer's links come with the next refresh when the server did not answer the first time", async () => {
  $("footer-tools").hidden = $("pge-open").hidden = $("update-open").hidden = true;
  request("/api/session").fail();
  await settle();
  assert.ok($("footer-tools").hidden && $("update-open").hidden);
  mock.timers.tick(60_000);
  request("/api/session").answer(SESSION);
  await settle();
  assert.deepEqual([$("footer-tools").hidden, $("pge-open").hidden, $("update-open").hidden, $("app-version").textContent], [false, false, false, "Version 1.2.3"]);
  mock.timers.tick(60_000);
  assert.ok(!requested().includes("/api/session"));
});

test("the address opens its screen, or Home when it names none", () => {
  for (const [hash, view] of [["#history", "history"], ["", "home"], ["#panels", "panels"], ["#constructor", "home"]]) {
    location.hash = hash;
    window.dispatchEvent(new Event("hashchange"));
    assert.equal(state.view, view, hash);
  }
});

test("no module can turn text into HTML or code", () => {
  const folder = new URL("../../solar_monitor/static/", import.meta.url);
  const modules = readdirSync(folder, { recursive: true }).filter((name) => name.endsWith(".js"));
  assert.ok(modules.length > 20);
  for (const name of modules) assert.doesNotMatch(readFileSync(new URL(name, folder), "utf8"), /innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|DOMParser|srcdoc|\beval\(|new Function/, name);
});
