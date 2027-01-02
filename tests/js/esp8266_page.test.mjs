/** The ESP8266's small page, run with the readings a board would send. */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const html = readFileSync(new URL("../../esp/esp8266/index.html", import.meta.url), "utf8");
const nodes = {};
const newNode = () => ({ textContent: "", style: {}, clientWidth: 400, clientHeight: 220, classList: { toggle() {}, add() {} }, addEventListener() {}, setAttribute() {} });
let readings = new ArrayBuffer(0);
Object.assign(globalThis, {
  document: { getElementById: (id) => (nodes[id] ??= newNode()), addEventListener() {} },
  addEventListener() {},
  setInterval() {},
  fetch: async () => ({ arrayBuffer: async () => readings }),
});
const refresh = new Function(`${html.slice(html.indexOf("<script>") + 8, html.indexOf("</script>"))}; return refresh;`)();

/** Show one reading of a minute ago with this grid power. */
async function show(grid) {
  readings = new ArrayBuffer(16);
  new Uint32Array(readings)[0] = Date.now() / 1000 - 60;
  new Float32Array(readings).set([2, 1, grid], 1);
  await refresh();
  return `${nodes.direction.textContent} ${nodes.grid.textContent}`;
}

test("the grid's tile says which way the power goes, and neither way without a value", async () => {
  assert.equal(await show(-1), "To grid 1.00 kW");
  assert.equal(await show(1), "From grid 1.00 kW");
  assert.equal(await show(NaN), "Grid \u2013");
});
