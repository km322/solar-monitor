/**
 * Live Home numbers: while Home is shown, the page is visible and the server has a live feed
 * (/api/session "live"), ask /api/live every 5 seconds. Each newer reading goes to the Home view,
 * which updates only the Solar, Home and Grid power. A new request never starts while one is still waiting.
 *
 * A reading counts as live only while it is fresh: for STALE_MS after it arrived, by this browser's clock.
 * When the server answers "ok: false", a request fails, or no newer reading arrives in that time (a request
 * stuck waiting, or a PVS whose clock stopped), the live reading is dropped and Home goes back to the
 * 5-minute numbers and their "Updated" time, so numbers that stopped moving never show as live.
 */

import { getJSON, state } from "./state.js";

const LIVE_MS = 5000;
/** A live reading this old (about three missed polls) is no longer shown. */
const STALE_MS = 4 * LIVE_MS;
let available = false;
let timer = null;
let waiting = false;
/** The newest reading time seen (the PVS's clock). Only a newer one is taken, even after a drop. */
let newestTs = 0;
let onChange = () => {};

/** onLiveChange() runs whenever the live reading to show changes: a newer one arrived, or there is none now. */
export function init(onLiveChange) {
  onChange = onLiveChange;
}

/** Whether the server can give live readings (from /api/session). */
export function setAvailable(value) {
  available = Boolean(value);
  sync();
}

/** The live reading to show: state.live while it is fresh, else null. */
export function freshReading() {
  const live = state.live;
  if (!live) return null;
  const age = Date.now() - live.receivedAt;
  return age >= 0 && age < STALE_MS ? live : null;
}

const wanted = () => available && state.view === "home" && !document.hidden;

/** Start or stop polling to match the view, page visibility and availability. Call after each change. */
export function sync() {
  if (wanted() && timer === null) {
    timer = setInterval(poll, LIVE_MS);
    poll();
  } else if (!wanted() && timer !== null) {
    clearInterval(timer);
    timer = null;
  }
}

function take(reading) {
  if (!(reading.ts > newestTs)) return;
  newestTs = reading.ts;
  state.live = { ...reading, receivedAt: Date.now() };
  onChange();
}

/** No live reading to show any more: Home goes back to the 5-minute numbers. */
function drop() {
  if (!state.live) return;
  state.live = null;
  onChange();
}

/**
 * Ask /api/live for a newer reading. The age check runs on every tick, even while a request is still
 * waiting, because a stuck request or a stopped PVS clock sends nothing that says so. A failed request
 * only drops the live reading: the 5-minute refresh is what reports a server that stopped answering.
 */
async function poll() {
  if (state.live && !freshReading()) drop();
  if (waiting) return;
  waiting = true;
  try {
    const reading = await getJSON("/api/live");
    if (!(reading && reading.ok)) drop();
    else if (wanted()) take(reading);
  } catch (error) {
    drop();
  } finally {
    waiting = false;
  }
}
