/**
 * Live Home numbers: asks /api/live every 5 seconds while Home is on screen. A reading that failed or got too old is
 * dropped, and Home goes back to its 5-minute numbers: numbers that stopped moving never show as live.
 */

import { getJSON, state } from "./state.js";

const LIVE_MS = 5000;
/** How long a reading counts as live after it arrived, by this browser's clock. */
const STALE_MS = 4 * LIVE_MS;
let available = false;
let timer = null;
let waiting = false;
/** The newest reading time seen (the PVS's clock). Only a newer one is taken, even after a drop. */
let newestTs = 0;
let onChange;

/** onLiveChange runs when a newer reading arrived, or when there is none to show any more. */
export function init(onLiveChange) {
  onChange = onLiveChange;
}

/** Say whether the server has a live feed (/api/session). */
export function setAvailable(value) {
  available = value;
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

/** Start or stop asking. Call it when the view or the page's visibility changed. */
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

function drop() {
  if (!state.live) return;
  state.live = null;
  onChange();
}

/**
 * Ask for a newer reading. The age is checked first and every time, because nothing else tells of a request that hangs or a
 * PVS whose clock stopped. An error shows no banner: the page's own refresh reports a server that stopped answering.
 */
async function poll() {
  if (state.live && !freshReading()) drop();
  if (waiting) return;
  waiting = true;
  try {
    const reading = await getJSON("/api/live");
    if (!reading.ok) drop();
    else if (wanted()) take(reading);
  } catch (error) {
    drop();
  } finally {
    waiting = false;
  }
}
