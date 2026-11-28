/** The one shared, mutable app state, plus the API fetch helpers and clocks that read it. */

import { isNum } from "./format.js";

export const state = {
  view: "home",
  range: "day",
  anchor: null,
  metric: "today",
  histMode: "energy",
  now: null,
  todayChart: null,
  history: null,
  panels: null,
  lifetimeSince: undefined,
};

export async function getJSON(url) {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return response.json();
}

/** Fetch a view's data together with a fresh /api/now; now is null when that second request fails. */
export async function fetchWithNow(url) {
  const [data, now] = await Promise.all([getJSON(url), getJSON("/api/now").catch(() => null)]);
  return { data, now };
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
