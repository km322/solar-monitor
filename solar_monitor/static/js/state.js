/** The one shared, mutable app state, plus the API fetch helpers and clocks that read it. */

import { isNum } from "./format.js";

export const state = {
  view: "home",
  range: "day",
  anchor: null,
  metric: "today",
  histMode: "energy",
  now: null,
  /**
   * The newest good /api/live reading plus receivedAt (this browser's clock, ms), or null after a failure.
   * Shown over now's power numbers while it is fresh and the newer one (live.js freshReading).
   */
  live: null,
  todayChart: null,
  history: null,
  panels: null,
  /** The saved roof layout, or null; undefined until the server has said which. */
  roof: undefined,
  lifetimeSince: undefined,
};

/** The server's X-Dashboard-Version from the first API answer; null until one arrives with it. */
let dashboardVersion = null;
/** True once a reload (or the move to the sign-in page) has started, so answers still in flight do not start another. */
let reloading = false;

/** Reload the page (once) when the server's dashboard files changed since this page loaded them. */
function checkVersion(response) {
  const version = response.headers.get("X-Dashboard-Version");
  if (!version) return;
  if (dashboardVersion === null) dashboardVersion = version;
  else if (version !== dashboardVersion && !reloading) {
    reloading = true;
    location.reload();
  }
}

/** Sign-in is on and this browser's session ended: open the sign-in page (once). */
function checkSignedIn(response) {
  if (response.status !== 401) return;
  if (!reloading) {
    reloading = true;
    location.assign("/login");
  }
}

/**
 * Fetch JSON. An error answer throws an Error carrying its HTTP status and, when the server
 * explained itself, its JSON body as `data` (for example {"error": "That code didn't work"}).
 */
async function requestJSON(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options });
  checkVersion(response);
  checkSignedIn(response);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw Object.assign(new Error(`${url}: HTTP ${response.status}`), { status: response.status, data });
  }
  return response.json();
}

export const getJSON = (url) => requestJSON(url);

/**
 * Ask the server to do something: run the connection test, or pull from PG&E.
 * fields, when given, go as an application/x-www-form-urlencoded form.
 */
export const postJSON = (url, fields = null) => requestJSON(url, { method: "POST", body: fields && new URLSearchParams(fields) });

/** Send a value as JSON, for the server to keep. */
export const saveJSON = (url, value) => requestJSON(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });

/** Fetch a view's data together with a fresh /api/now; now is null when that second request fails. */
export async function fetchWithNow(url) {
  const [data, now] = await Promise.all([getJSON(url), getJSON("/api/now").catch(() => null)]);
  return { data, now };
}

let lastLoad = 0;

/**
 * Show what fetchData gets, unless another load, of any screen, has started since: a slow old answer never replaces a newer
 * one, and neither does its error. done runs after the newest load, also when it failed.
 */
export async function loadLatest(fetchData, show, done = () => {}) {
  const load = ++lastLoad;
  const isLatest = () => load === lastLoad;
  try {
    const data = await fetchData();
    if (isLatest()) show(data);
  } catch (error) {
    if (isLatest()) throw error;
  } finally {
    if (isLatest()) done();
  }
}

/** Server clock (the API's "now"), falling back to the browser clock. */
export function serverNow() {
  return state.now && isNum(state.now.now) ? state.now.now : Date.now() / 1000;
}

/** Offline: the last reading's time, which cuts its bucket short. */
export function offlineCutoffTs() {
  const now = state.now;
  return now && now.state === "offline" && isNum(now.last_update) ? now.last_update : null;
}

const HIST_MODE_KEY = "histMode";

/** The History unit the family last chose ("energy" or "money"); storage can be unavailable. */
export function loadHistMode() {
  try {
    if (localStorage.getItem(HIST_MODE_KEY) === "money") return "money";
  } catch (error) {
    console.warn(error);
  }
  return "energy";
}

export function saveHistMode(mode) {
  try {
    localStorage.setItem(HIST_MODE_KEY, mode);
  } catch (error) {
    console.warn(error);
  }
}
