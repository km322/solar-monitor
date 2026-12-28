/** The Settings screen: what it shows, what a save sends, wrong values, and following the restart. */

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { $, clearPage, failAll, request, requested, settle } from "./page.mjs";
import { state } from "../../solar_monitor/static/js/state.js";

const URL = "/api/settings";
const withOthersEmpty = (values) => new Proxy(values, { get: (known, name) => known[name] ?? "" });
const ANSWER = {
  editable: true,
  started: 1,
  alerts: true,
  values: withOthersEmpty({ PVS_HOST: "192.168.1.50", SOLAR_SITE_NAME: "Home", BILLING_HEAT_SOURCE: "b", BILLING_MEDICAL_BASELINE: "yes" }),
  secrets: { PVS_SERIAL: true, GMAIL_APP_PASSWORD: false },
};

let settings;
const body = () => $("settings-body");
const note = () => $("settings-note").textContent;

/** The first control with this name. */
function control(name, node = body()) {
  return node.getAttribute("name") === name ? node : node.children.map((child) => control(name, child)).find(Boolean);
}

async function load(answer = ANSWER) {
  const done = settings.load();
  request(URL).answer(answer);
  request("/api/now").fail();
  await done;
}

async function save(answer, options) {
  body().find("form").dispatchEvent(new Event("submit"));
  const sent = request(URL);
  sent.answer(answer, options);
  await settle();
  return JSON.parse(sent.sent);
}

/** Let the next look at the restarting server start. */
async function tick(t) {
  t.mock.timers.tick(1000);
  await settle();
}

beforeEach(async () => {
  clearPage();
  state.view = "settings";
  settings = await import(`../../solar_monitor/static/js/settings.js?${Math.random()}`);
});

afterEach(failAll);

test("it shows the settings, and of a secret only whether it is set", async () => {
  await load();
  assert.equal(control("PVS_HOST").value, "192.168.1.50");
  assert.equal(control("BILLING_HEAT_SOURCE").value, "B");
  assert.equal(control("BILLING_MEDICAL_BASELINE").value, "yes");
  assert.match(body().textContent, /Serial numberSet in \.env/);
  assert.match(body().textContent, /App passwordNot set/);
  assert.ok(!control("PVS_SERIAL") && !control("GMAIL_APP_PASSWORD"));
});

test("a save sends only what changed, and says so once the server is back", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  await load();
  control("SOLAR_SITE_NAME").value = "New";
  assert.deepEqual(await save({}), { SOLAR_SITE_NAME: "New" });
  assert.match(note(), /Restarting/);
  await tick(t);
  request(URL).fail();
  await settle();
  await tick(t);
  request(URL).answer(ANSWER);
  await settle();
  assert.match(note(), /Restarting/);
  await tick(t);
  const back = { ...ANSWER, started: 2, values: withOthersEmpty({ SOLAR_SITE_NAME: "New" }) };
  request(URL).answer(back);
  await settle();
  request(URL).answer(back);
  request("/api/now").fail();
  await settle();
  assert.match(note(), /Settings saved/);
  assert.equal(control("SOLAR_SITE_NAME").value, "New");
});

test("Save works without a change too, for one that was made in .env by hand", async () => {
  await load();
  assert.deepEqual(await save({}), {});
  assert.match(note(), /Restarting/);
});

test("a refused save marks the fields and keeps what was typed", async () => {
  await load();
  control("PVS_HOST").value = "nonsense";
  await save({ error: "Look at the marked fields.", problems: { PVS_HOST: "invalid address" } }, { status: 400 });
  assert.match(note(), /Not saved.*Look at the marked fields/);
  assert.match(body().textContent, /invalid address/);
  assert.equal(control("PVS_HOST").getAttribute("aria-invalid"), "true");
  assert.equal(document.activeElement, control("PVS_HOST"));
  await settings.load();
  assert.ok(!requested().includes(URL));
  assert.equal(control("PVS_HOST").value, "nonsense");
});

test("a server that does not come back is reported", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  await load();
  await save({});
  for (let second = 0; second < 180; second++) {
    await tick(t);
    request(URL).fail();
    await settle();
  }
  assert.match(note(), /did not come back/);
});

test("where nothing can be changed there is no Save button", async () => {
  await load({ ...ANSWER, editable: false });
  assert.ok(!body().find("button", "Save"));
  assert.equal(control("PVS_HOST").getAttribute("disabled"), "");
  assert.match(body().textContent, /can't be changed here/);
});

test("the test email says how it went, and is only there while alerts are on", async () => {
  await load({ ...ANSWER, alerts: false });
  assert.ok(!body().find("button", "Send a test email"));
  await load();
  const button = body().find("button", "Send a test email");
  for (const [problem, words] of [[null, /Look in your inbox/], ["Gmail refused the sign-in.", /Gmail refused/]]) {
    button.click();
    request("/api/settings/test-email").answer({ problem });
    await settle();
    assert.match(body().textContent, words);
  }
});

test("a server without settings shows Home", async () => {
  location.hash = "#settings";
  const done = settings.load();
  request(URL).answer({ error: "not found" }, { status: 404 });
  await done;
  assert.equal(location.hash, "#home");
});
