/**
 * The Updates window: looks for a newer version, starts the update and shows how it goes until the server is back. The page
 * then reloads itself (state.js), and the window opens once more to say how the update ended.
 */

import { $, el, icon, setChildren } from "./dom.js";
import { getJSON, isLeaving, postJSON } from "./state.js";
import { CHECK_MARK, againButton, closeOnOutsideClick, errorText, loadingView, setDialogStatus, verdictCard } from "./ui.js";

const GUIDE_URL = "https://github.com/km322/solar-monitor/blob/main/docs/maintenance.md#update";
const NOTES_START = "https://github.com/";
const STEPS = { download: "Download", test: "Test", save: "Save a copy", restart: "Restart" };
const TARGET_KEY = "updateTarget";
const POLL_MS = 2000;
/** A server that stops may leave a request without an answer, so a poll waits only this long for one. */
const ANSWER_LIMIT_MS = 10_000;
const RESTART_LIMIT_MS = 5 * 60_000;

const dialog = $("update-dialog");
/** The version of the update that this browser started or saw running, until the window has said how it ended; else null. */
let target = null;
/** The step on screen, or null while the window shows something else. */
let step = null;
/** The request that the window waits for, or null. */
let current = null;
/** Ends a poll that waits too long for its answer, or starts the next one. */
let timer = null;
/** Since when an update gives no answers (ms), or null. */
let silentSince = null;

export const isOpen = () => dialog.open;

/** Keep the target, also for loadTarget after a reload; null forgets it. The browser may not let the page store it. */
function setTarget(version) {
  target = version;
  try {
    if (version) sessionStorage.setItem(TARGET_KEY, version);
    else sessionStorage.removeItem(TARGET_KEY);
  } catch (error) {
    console.warn(error);
  }
}

function loadTarget() {
  try {
    return sessionStorage.getItem(TARGET_KEY);
  } catch (error) {
    console.warn(error);
    return null;
  }
}

/** Drop the request that the window waits for, and the next poll. The server goes on. */
function stop() {
  clearTimeout(timer);
  current?.abort();
  current = null;
}

/** Hand a request's answer or its error on, unless it was dropped meanwhile or the page is about to reload. */
async function ask(send, onAnswer, onError, limitMs = null) {
  stop();
  const request = new AbortController();
  current = request;
  if (limitMs) timer = setTimeout(() => request.abort(), limitMs);
  let answer = null;
  let failure = null;
  try {
    answer = await send(request.signal);
  } catch (error) {
    failure = error;
  }
  if (request !== current || isLeaving()) return;
  clearTimeout(timer);
  if (failure) onError(failure);
  else onAnswer(answer);
}

function open() {
  if (target) follow();
  else check();
  if (!dialog.open) dialog.showModal();
}

function check() {
  showLoading("Looking for a newer version", true);
  ask(() => postJSON("/api/update/check"), show, showError);
}

function install(version) {
  setTarget(version);
  showStep("download");
  ask(() => postJSON("/api/update/install", { version }), show, showError);
}

/** Show how the update goes. A step that is still on screen stays until the answer. */
function follow() {
  silentSince = null;
  if (!step) showLoading("Checking the update", false);
  poll();
}

const poll = () => ask((signal) => getJSON("/api/update", signal), show, waitForServer, ANSWER_LIMIT_MS);

function pollLater() {
  if (!document.hidden) timer = setTimeout(poll, POLL_MS);
}

/** An update restarts the server, so a poll without an answer is no error until that takes too long. */
function waitForServer(error) {
  if (error.status && error.status < 500) {
    showError(error);
    return;
  }
  silentSince ??= Date.now();
  if (Date.now() - silentSince >= RESTART_LIMIT_MS) {
    const text = "Go and look at it. Is it on and connected to the Wi-Fi? If it is, restart it, then try again.";
    showCard("fail", "The solar computer did not come back", text, [againButton("Try again", open)]);
    return;
  }
  if (step !== "download") showStep("restart");
  pollLater();
}

function show(answer) {
  silentSince = null;
  if (answer.step) {
    setTarget(answer.latest);
    showStep(answer.step);
    pollLater();
    return;
  }
  if (answer.by_hand) showByHand(answer);
  else if (answer.problem) showProblem(answer.problem);
  else if (target) showEnd(answer);
  else if (answer.available) showOffer(answer);
  else showCard("ok", "You have the newest version", `Version ${answer.version}`);
  setTarget(null);
}

/** Fill the window. status: what a screen reader says; shownStep: the update's step that the children show. */
function render(status, children, shownStep = null) {
  step = shownStep;
  if ($("ud-body").contains(document.activeElement)) $("ud-close").focus();
  setDialogStatus("ud-status", status);
  setChildren($("ud-body"), children);
}

const showLoading = (title, isSlow) => render(`${title}...`, [loadingView(title, isSlow)]);

function showCard(kind, title, text, actions = [], mark = CHECK_MARK[kind]) {
  render(title, [verdictCard(kind, title, text, { mark }), actions.length ? el("div", { className: "cd-foot" }, actions) : null]);
}

/** Only a new step is drawn, so that a screen reader says each one once. */
function showStep(next) {
  if (next === step) return;
  const title = `Updating to ${target}`;
  const names = Object.keys(STEPS);
  const rows = names.map((name) => stepRow(STEPS[name], Math.sign(names.indexOf(name) - names.indexOf(next))));
  render(
    `${title}: ${STEPS[next]}`,
    [
      el("h3", { className: "ud-title", text: title }),
      el("ol", { className: "cd-steps" }, rows),
      el("p", { className: "cd-stopped", text: "You can close this window. The update goes on." }),
    ],
    next
  );
}

/** place: below 0 for a step that is done, 0 for the current one, above 0 for one that waits. */
function stepRow(label, place) {
  let mark = el("span", { className: "spinner", "aria-hidden": "true" });
  if (place < 0) mark = el("span", { className: "badge tone-good", "aria-hidden": "true" }, [icon(CHECK_MARK.ok)]);
  else if (place > 0) mark = el("span", { className: "ud-waiting", "aria-hidden": "true" });
  const state = ["done", "current", "waiting"][place + 1];
  return el("li", { className: "cd-step", "aria-current": place === 0 && "step" }, [
    mark,
    el("p", { className: "cd-step-title" }, [label, el("span", { className: "sr-only", text: `, ${state}` })]),
  ]);
}

const link = (href, text, className) => el("a", { href, className, target: "_blank", rel: "noopener noreferrer", text });

/** action: the button or the link that gets the newer version. */
function showNewer({ latest, notes }, text, action) {
  const news = notes?.startsWith(NOTES_START) ? link(notes, "What's new", "ud-link") : null;
  showCard("none", `Version ${latest} is available`, text, [news, action], "down");
}

function showOffer(answer) {
  const button = el("button", { type: "button", className: "btn", onclick: () => install(answer.latest), text: "Update" });
  showNewer(answer, "Solar Monitor restarts, which takes about a minute.", button);
}

/** A problem that comes with it says why the button can't install this version. */
function showByHand(answer) {
  const text = [answer.problem, "Update this one by hand."].filter(Boolean).join(" ");
  showNewer(answer, text, link(GUIDE_URL, "How to update", "btn"));
}

/** What did not work: the update that this browser follows, or else the check for one. */
function showProblem(text) {
  const title = target ? `Version ${target} was not installed` : "Could not check for updates";
  showCard("fail", title, text, [againButton("Try again", open)]);
}

/** Without any answer the update may still run, so its target stays for Try again. */
function showError(error) {
  console.warn(error);
  if (!error.status) {
    showCard("fail", "No answer from the solar computer", errorText(error), [againButton("Try again", open)]);
    return;
  }
  showProblem(error.status === 409 ? error.data.error : errorText(error));
  setTarget(null);
}

/** How the update that this browser followed ended. The server says nothing about one that it could not finish. */
function showEnd({ version, last }) {
  if (last?.to !== target) showProblem(`The update stopped before it was done. Version ${version} still runs.`);
  else if (last.ok) showCard("ok", `Updated to ${target}`);
  else showCard("warn", `Version ${target} did not start`, `Version ${version} is back.`);
}

/** onClose runs after the window closes. The close event comes late: the window may be open again by then. */
export function init(onClose) {
  $("update-open").addEventListener("click", open);
  $("ud-close").addEventListener("click", () => dialog.close());
  closeOnOutsideClick(dialog);
  dialog.addEventListener("close", () => {
    if (!dialog.open) stop();
    onClose();
  });
  document.addEventListener("visibilitychange", () => {
    if (!dialog.open || !target) return;
    if (document.hidden) stop();
    else follow();
  });
  target = loadTarget();
  if (target) open();
}
