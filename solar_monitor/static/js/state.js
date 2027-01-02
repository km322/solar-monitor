/** The state the views share, the requests to the server, and the clocks that read that state. */

export const state = {
  view: "home",
  range: "day",
  anchor: null,
  metric: "power",
  histMode: "energy",
  now: null,
  /** The newest live reading and receivedAt (this browser's clock, ms), or null. live.js says whether it still counts. */
  live: null,
  todayChart: null,
  history: null,
  panels: null,
  /** The saved roof layout, or null; undefined until the server has said which. */
  roof: undefined,
  /** The first month of History's Lifetime ("Sep 2026"), or null while it is not known. */
  lifetimeSince: null,
};

/** The version of the page's files, from the first answer that names it. */
let dashboardVersion = null;
/** The page is reloading or on its way to the sign-in page, so other answers must not start that again. */
let leaving = false;

/** Whether the page is about to go: what it shows now would only flash. */
export const isLeaving = () => leaving;

/** Reload the page when the server has other page files than the ones it runs. */
function checkVersion(response) {
  const version = response.headers.get("X-Dashboard-Version");
  if (!version) return;
  if (dashboardVersion === null) dashboardVersion = version;
  else if (version !== dashboardVersion && !leaving) {
    leaving = true;
    location.reload();
  }
}

/** Open the sign-in page when this browser's session ended. */
function checkSignedIn(response) {
  if (response.status !== 401 || leaving) return;
  leaving = true;
  location.assign("/login");
}

/** The JSON answer. An error answer throws an Error with its status and its JSON body (data), null without one. */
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

/** A request of a refresh ends before the next refresh, so that a server that is gone is reported. */
const ANSWER_LIMIT_MS = 30_000;

/** signal: ends the request early, instead of the usual limit. */
export const getJSON = (url, signal = AbortSignal.timeout?.(ANSWER_LIMIT_MS)) => requestJSON(url, { signal });

/** Ask the server to do something. fields go as a form. */
export const postJSON = (url, fields = null) => requestJSON(url, { method: "POST", body: fields && new URLSearchParams(fields) });

/** Send a value for the server to keep. */
export const saveJSON = (url, value) => requestJSON(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });

/** Send a file of type PDF for the server to read. */
export const sendPDF = (url, file) => requestJSON(url, { method: "POST", headers: { "Content-Type": "application/pdf" }, body: file });

/** A view's data and a fresh /api/now, which is null when only that one failed. */
export async function fetchWithNow(url) {
  const [data, now] = await Promise.all([getJSON(url), getJSON("/api/now").catch(() => null)]);
  return { data, now };
}

let lastLoad = 0;

/**
 * Show what fetchData gets, unless a newer load has started: a slow old answer never replaces a newer one, and its error is
 * dropped. All screens share this, but the replay counts its own loads. done runs after the newest load, also when it failed.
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

/** The server's clock at its last answer, or this browser's before the first one. */
export function serverNow() {
  return state.now?.now ?? Date.now() / 1000;
}

/** While offline, the time of the last reading: it cuts its chart bucket short. */
export function offlineCutoffTs() {
  return state.now?.state === "offline" ? state.now.last_update : null;
}

const HIST_MODE_KEY = "histMode";

/** The History unit chosen last ("energy" or "money"). The browser may not let the page store it. */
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
