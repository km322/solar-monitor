/** What every answer can say besides its data: the session ended, or the server has other page files now. */

import assert from "node:assert/strict";
import { test } from "node:test";
import { request, settle } from "./page.mjs";

const SIGNED_OUT = { status: 401 };
const NEW_VERSION = { version: "2" };

/** Ask three times on a page that was just opened, answer with these options, and return where it goes. */
async function answered(...answers) {
  const { getJSON } = await import(`../../solar_monitor/static/js/state.js?${Math.random()}`);
  const went = [];
  Object.assign(location, { assign: (url) => went.push(url), reload: () => went.push("reload") });
  for (const options of answers) {
    getJSON("/api/now").catch(() => {});
    request("/api/now").answer({}, options);
    await settle();
  }
  return went;
}

test("a session that ended opens the sign-in page, once", async () => {
  assert.deepEqual(await answered({}, SIGNED_OUT, SIGNED_OUT), ["/login"]);
});

test("a new version of the page's files reloads the page, once", async () => {
  assert.deepEqual(await answered({}, {}, NEW_VERSION, NEW_VERSION), ["reload"]);
});

test("a page that reloads does not also open the sign-in page", async () => {
  assert.deepEqual(await answered({}, NEW_VERSION, SIGNED_OUT), ["reload"]);
});
