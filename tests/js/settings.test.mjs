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

/** The first node with this attribute. */
function withAttribute(name, value, node = body()) {
  return node.getAttribute(name) === value ? node : node.children.map((child) => withAttribute(name, value, child)).find(Boolean);
}

const control = (name) => withAttribute("name", name);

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

/** Choose a file as the bill, and answer the request that sends it. */
async function chooseBill(answer, options) {
  const file = Object.assign(withAttribute("type", "file"), { files: [new File(["%PDF-1.7"], "bill.pdf")] });
  file.dispatchEvent(new Event("change"));
  const sent = request("/api/settings/bill");
  assert.equal(sent.sent, file.files[0]);
  sent.answer(answer, options);
  await settle();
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

test("a save sends only what changed, and loads the page again once the server is back", async (t) => {
  const reloaded = t.mock.method(location, "reload");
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
  assert.equal(reloaded.mock.callCount(), 0);
  await settings.load();
  assert.ok(!requested().includes(URL));
  await tick(t);
  request(URL).answer({ ...ANSWER, started: 2 });
  await settle();
  assert.equal(reloaded.mock.callCount(), 1);
});

test("Save works without a change too, for one that was made in .env by hand", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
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
});

test("the refresh each minute and coming back to the screen keep what was typed", async () => {
  await load();
  control("PVS_HOST").value = "192.168.1.6";
  await settings.load();
  assert.ok(!requested().includes(URL));
  assert.equal(control("PVS_HOST").value, "192.168.1.6");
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
  assert.ok(!body().find("button", "Save") && !body().find("button", "Fill in from a bill"));
  assert.equal(control("PVS_HOST").getAttribute("disabled"), "");
  assert.match(body().textContent, /can't be changed here/);
});

test("without alerts there is no button for a test email", async () => {
  await load({ ...ANSWER, alerts: false });
  assert.ok(!body().find("button", "Send a test email"));
});

test("the test email says how it went", async () => {
  await load();
  const button = body().find("button", "Send a test email");
  for (const [problem, words] of [[null, /Look in your inbox/], ["Gmail refused the sign-in.", /Gmail refused/]]) {
    button.click();
    request("/api/settings/test-email").answer({ problem });
    await settle();
    assert.match(body().textContent, words);
  }
});

test("a bill fills in what it says, and nothing is saved before Save", async () => {
  await load();
  control("BILLING_PROVIDER").value = "typed";
  await chooseBill({ values: { BILLING_SCHEDULE: "E-TOU-C", BILLING_PROVIDER: "", BILLING_HEAT_SOURCE: "b", BILLING_SEED_YTD_NBC: "8.25" } });
  assert.match(body().textContent, /Filled in: Rate schedule, Electric generation company, Non-bypassable charges\. Check them/);
  assert.match(body().textContent, /Not found on the bill, so not changed: Net metering program, .*Net kWh\./);
  assert.equal(control("BILLING_HEAT_SOURCE").value, "B");
  assert.equal(control("BILLING_MEDICAL_BASELINE").value, "yes");
  assert.deepEqual(requested(), []);
  assert.deepEqual(await save({}), { BILLING_SCHEDULE: "E-TOU-C", BILLING_SEED_YTD_NBC: "8.25" });
});

test("the same bill again before Save still says what to save", async () => {
  await load();
  for (let time = 0; time < 2; time++) {
    await chooseBill({ values: { BILLING_SCHEDULE: "E-TOU-C" } });
    assert.match(body().textContent, /Filled in: Rate schedule\. Check them, then press Save/);
  }
});

test("a bill with nothing new says so, and one that can't be used says why", async () => {
  await load();
  await chooseBill({ values: { BILLING_HEAT_SOURCE: "b" } });
  assert.match(body().textContent, /You already have everything that this bill says\./);
  await chooseBill({ error: "This is not a PG&E bill." }, { status: 400 });
  assert.match(body().textContent, /This is not a PG&E bill\./);
  assert.ok(!body().find("button", "Fill in from a bill").disabled);
});

test("a file that is too large for a bill is not sent", async () => {
  await load();
  const file = Object.assign(withAttribute("type", "file"), { files: [new File([new Uint8Array(5_000_001)], "scan.pdf")] });
  file.dispatchEvent(new Event("change"));
  await settle();
  assert.match(body().textContent, /This file is too large\. A bill from pge\.com is under 5 MB\./);
  assert.deepEqual(requested(), []);
});

test("a server without settings shows Home", async () => {
  location.hash = "#settings";
  const done = settings.load();
  request(URL).answer({ error: "not found" }, { status: 404 });
  await done;
  assert.equal(location.hash, "#home");
});
