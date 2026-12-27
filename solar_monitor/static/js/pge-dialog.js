/**
 * The "Check against PG&E" window: pulls PG&E's hourly meter data, with a sign-in code when PG&E asks for one, and shows the
 * hours where the PVS's grid reading does not match it. It can also pull all the hours PG&E has, for History.
 */

import { $, el, icon, setChildren } from "./dom.js";
import { LOCALE, fmtFullDay, fmtKwh, fmtMoney, fmtShortDay, fmtWhen, hourRange, isNum, isZeroPrecise, minutesOfDay, parseLocalDate, plural } from "./format.js";
import { statusWarnings } from "./pge-warnings.js";
import { getJSON, postJSON, serverNow } from "./state.js";
import { closeOnOutsideClick, loadingView, readings, setDialogStatus, verdictCard } from "./ui.js";

const dialog = $("pge-dialog");
/** While a pull that was started elsewhere runs, look again this often, for about 4 minutes. */
const POLL_MS = 3000;
const POLL_LIMIT = 80;
/** What each request shows while it waits. */
const LOADING = {
  open: "Loading",
  pull: "Pulling from PG&E",
  full: "Pulling all historical data",
  wait: "A pull from PG&E is already running",
  option: "Asking PG&E to send a code",
  code: "Checking the code",
};
let pgeRequest = 0;
let pollTimer = null;
/** PG&E's data or its sign-in may have changed since the window opened. */
let changed = false;
/** What had the focus when the window opened. */
let opener = null;

export const isOpen = () => dialog.open;

const getReport = () => getJSON("/api/pge");
/** Open the window and show where the check stands. */
export const open = () => send("open", getReport);
const pull = () => send("pull", () => postJSON("/api/pge/sync"));
const pullAll = () => send("full", () => postJSON("/api/pge/sync", { full: 1 }));
const chooseOption = (id) => send("option", () => postJSON("/api/pge/mfa", { option: id }));
const submitCode = (code) => send("code", () => postJSON("/api/pge/mfa", { code }));

function send(kind, request) {
  const id = ++pgeRequest;
  clearTimeout(pollTimer);
  if (dialog.open && $("pg-body").contains(document.activeElement)) $("pg-close").focus();
  showLoading(kind);
  if (kind !== "open") changed = true;
  if (!dialog.open) {
    opener = document.activeElement;
    dialog.showModal();
  }
  return answer(id, kind, request);
}

/**
 * Show a request's answer, unless the window closed or a newer request started meanwhile. A sign-in step that no longer fits
 * (409: its code timed out, or another browser moved on) shows where things stand now, with the server's message on top.
 */
async function answer(id, kind, request, polls = 0, notice = "") {
  const isWanted = () => id === pgeRequest && dialog.open;
  let report;
  try {
    report = await request();
  } catch (error) {
    console.warn(error);
    if (!isWanted()) return;
    if (error.status === 409) await answer(id, "open", getReport, 0, serverMessage(error));
    else showError(error, kind);
    return;
  }
  if (isWanted()) show(report, id, polls, notice);
}

/** The server's own explanation of an error answer, or "". */
const serverMessage = (error) => error.data?.error ?? "";

/** polls: how often it was asked already whether another pull is done. notice: what went wrong before this answer. */
function show(report, id, polls, notice = "") {
  const { status } = report;
  if (status.state === "running" && polls < POLL_LIMIT) {
    waitForPull(id, polls);
    return;
  }
  $("pg-body").removeAttribute("aria-busy");
  const top = notice ? warnBlock("That didn't go through", notice) : null;
  if (status.state === "choose") renderChoose(status, top);
  else if (status.state === "code") renderCode(status.last_error, top);
  else renderReport(report, top);
}

function waitForPull(id, polls) {
  changed = true;
  if (polls === 0) showLoading("wait");
  pollTimer = setTimeout(() => answer(id, "open", getReport, polls + 1), POLL_MS);
}

function showLoading(kind) {
  $("pg-body").setAttribute("aria-busy", "true");
  setDialogStatus("pg-status", `${LOADING[kind]}...`);
  setChildren($("pg-body"), [loadingView(LOADING[kind], kind !== "open")]);
}

/** Try again repeats only a pull. Anything else starts over from where the check stands, so no code is sent twice. */
function showError(error, kind) {
  $("pg-body").removeAttribute("aria-busy");
  const said = serverMessage(error);
  const { status } = error;
  if (kind === "code" && status === 400) {
    renderCode(said || "That code didn't look right. Enter just the numbers PG&E sent.");
    return;
  }
  let title = "Something went wrong";
  let text = "The solar computer answered with an error. Try again; if it keeps happening, look at its log (logs/solar.log, or docker compose logs in Docker).";
  if (status === 404) {
    title = "The PG&E check is off";
    text = "The solar computer no longer has a PG&E sign-in, so there is nothing to check. Reload the page.";
  } else if (said && status === 400) {
    title = "That didn't go through";
    text = said;
  } else if (!status) {
    title = "No answer from the solar computer";
    text = "The solar computer did not answer. Check that it is on and connected to the Wi-Fi, then try again.";
  }
  const retry = (!(status >= 400 && status < 500) && { pull, full: pullAll }[kind]) || open;
  setDialogStatus("pg-status", title);
  setChildren($("pg-body"), [
    verdictCard("fail", title, text),
    el("div", { className: "cd-foot" }, [
      el("button", { type: "button", className: "btn", onclick: retry }, [icon("refresh"), el("span", { text: "Try again" })]),
    ]),
  ]);
}

function warnBlock(title, text, note = null) {
  return el("div", { className: "cd-help pg-alert" }, [
    el("strong", {}, [icon("exclaim"), el("span", { text: title })]),
    el("p", { text }),
    note ? el("p", { className: "pg-alert-note", text: note }) : null,
  ]);
}

/** Asks where PG&E should send the code. top: a node to show first, or null. */
function renderChoose(status, top) {
  const { options } = status;
  setDialogStatus("pg-status", "PG&E wants a sign-in code");
  if (!options.length) {
    setChildren($("pg-body"), [
      top,
      verdictCard("none", "PG&E wants to confirm it's you", "But it didn't say where it can send a code. Try again in a few minutes.", { mark: "lock" }),
      foot(status),
    ]);
    return;
  }
  setChildren($("pg-body"), [
    top,
    verdictCard("none", "PG&E wants to confirm it's you", "Where should it send a code?", { mark: "lock" }),
    el(
      "div",
      { className: "pg-choices" },
      options.map((option) =>
        el("button", { type: "button", className: "pg-choice", onclick: () => chooseOption(option.id) }, [
          ["Email", "Phone"].includes(option.id) ? el("strong", { text: option.id }) : null,
          el("span", { text: option.label }),
        ])
      )
    ),
    el("p", { className: "cd-note pg-later", text: "After this, you won't need a code again for about 6 months." }),
  ]);
}

/**
 * The form for the code. problem: why the last one was not accepted, or null. Pulling again starts the sign-in over with a
 * new code.
 */
function renderCode(problem, top = null) {
  setDialogStatus("pg-status", "Waiting for the code from PG&E");
  const input = el("input", {
    id: "pg-code",
    className: "pg-code-input",
    name: "code",
    type: "text",
    inputmode: "numeric",
    autocomplete: "one-time-code",
    pattern: "[0-9 ]*",
    title: "Numbers only",
    maxlength: "16",
    spellcheck: "false",
    required: true,
  });
  const form = el(
    "form",
    {
      className: "pg-code-form",
      onsubmit: (event) => {
        event.preventDefault();
        submitCode(input.value.trim());
      },
    },
    [
      el("label", { className: "pg-code-label", for: "pg-code", text: "Code" }),
      el("div", { className: "pg-code-row" }, [input, el("button", { type: "submit", className: "btn", text: "Submit" })]),
    ]
  );
  setChildren($("pg-body"), [
    top,
    verdictCard("none", "PG&E sent you a code", "Check your email or texts.", { mark: "lock" }),
    problem ? warnBlock("Code not accepted", problem) : null,
    form,
    el("div", { className: "cd-foot" }, [
      el("button", { type: "button", className: "btn btn-quiet", onclick: pull }, [icon("refresh"), el("span", { text: "Get a new code" })]),
    ]),
  ]);
  input.focus();
}

const signedKwh = (value) => (isNum(value) && value > 0 && !isZeroPrecise(value) ? `+${fmtKwh(value)}` : fmtKwh(value));

/** "3.20 kWh from the grid", "1.05 kWh to the grid" or "0.00 kWh". */
function gridWords(value, net = "") {
  if (!isNum(value)) return "--";
  if (isZeroPrecise(value)) return `${fmtKwh(0)} kWh`;
  return `${fmtKwh(Math.abs(value))} kWh ${net}${value > 0 ? "from" : "to"} the grid`;
}

const weekDay = (date) => date.toLocaleDateString(LOCALE, { weekday: "short", month: "short", day: "numeric" });

/** "Tue, Dec 15, 3-4 PM" for the clock hour starting at ts. */
function hourLabel(ts) {
  const start = minutesOfDay(ts);
  return `${weekDay(new Date(ts * 1000))}, ${hourRange(start, start + 60)}`;
}

/** "Nov 2 to Dec 15", or "Dec 15" for a single day. */
function dateRange(first, last) {
  const a = fmtShortDay(first);
  const b = fmtShortDay(last);
  return a === b ? a : `${a} to ${b}`;
}

/** The hours of the summary or a day that both sides have. */
const checkedHours = (group) => group.matched + group.flagged;

/** " from Nov 2 to Dec 13" or " on Dec 13". days: newest first. */
function checkedWhen(days) {
  const checked = days.filter((day) => checkedHours(day) > 0);
  if (!checked.length) return "";
  const span = dateRange(parseLocalDate(checked.at(-1).date), parseLocalDate(checked[0].date));
  return span.includes(" to ") ? ` from ${span}` : ` on ${span}`;
}

/**
 * The headline's [kind, title, text]. When every hour checked matches, it also counts those that could not be checked: it
 * would seem to cover them otherwise.
 */
function verdict(report) {
  const { status, summary } = report;
  if (!report.has_grid_meter) {
    return ["none", "Nothing to compare", "The PVS isn't measuring what goes to and from the grid, so there is no PVS reading to check against PG&E's."];
  }
  if (!summary) {
    if (status.problem) return ["none", "Not checked yet", "The check can't run until the problem above is fixed."];
    if (isNum(status.last_sync)) {
      return ["none", "No hourly data from PG&E yet", "PG&E is usually 1 to 2 days behind. Check again tomorrow."];
    }
    return ["none", "Not checked yet", "Press Pull from PG&E now to compare its meter with the PVS."];
  }
  const { flagged } = summary;
  if (flagged > 0) {
    const reversed = report.flagged.some((hour) => hour.kind === "reversed");
    const text = reversed
      ? "The PVS has power going the wrong way. A sensor that reads backwards does this."
      : "PG&E's meter is the one on your bill, so the PVS is off.";
    return ["warn", `${flagged} ${plural(flagged, "hour doesn't", "hours don't")} match PG&E`, text];
  }
  const checked = checkedHours(summary);
  if (!checked) {
    return ["none", "Not checked yet", `PG&E sent ${summary.hours} ${plural(summary.hours, "hour", "hours")}, but the PVS has no readings to compare them with.`];
  }
  const when = checkedWhen(report.days);
  let text = checked === 1 ? `The one hour checked${when} matches.` : `All ${checked} hours checked${when} match.`;
  const unchecked = summary.no_pvs + summary.estimated;
  if (unchecked) text += ` ${unchecked} more couldn't be checked.`;
  return ["ok", "PG&E's meter and the PVS agree", text];
}

/** The comparison. top: a node to show first, or null. */
function renderReport(report, top) {
  const { status, summary, flagged } = report;
  const nowTs = serverNow();
  const [kind, title, text] = verdict(report);
  setDialogStatus("pg-status", title, isNum(status.last_sync) ? `Last pulled ${fmtWhen(status.last_sync, nowTs)}` : "");
  setChildren($("pg-body"), [
    top,
    ...statusWarnings(status, nowTs).map((warning) => warnBlock(warning.title, warning.text, warning.note)),
    verdictCard(kind, title, text),
    flagged.length ? flaggedSection(report) : null,
    summary ? daysSection(report) : null,
    status.problem ? null : allDataSection(report),
    foot(status),
  ]);
}

/** The kWh and the costs add up only the hours checked, and are null, not 0, when there are none. */
function summaryFacts(summary) {
  const unchecked = summary.no_pvs + summary.estimated;
  return [
    ["Hours checked", String(checkedHours(summary))],
    ["Hours off", String(summary.flagged)],
    unchecked ? ["Not checked", `${unchecked} ${plural(unchecked, "hour", "hours")}, not counted here`] : null,
    ["Dates", dateRange(new Date(summary.first * 1000), new Date(summary.last * 1000))],
    isNum(summary.pge_net) ? ["PG&E's meter", gridWords(summary.pge_net, "net ")] : null,
    isNum(summary.pvs_net) ? ["The PVS", gridWords(summary.pvs_net, "net ")] : null,
    isNum(summary.pge_cost) ? ["PG&E's cost", fmtMoney(summary.pge_cost)] : null,
    isNum(summary.app_cost) ? ["App estimate", fmtMoney(summary.app_cost)] : null,
  ].filter(Boolean);
}

function daysSection({ summary, days }) {
  const costs = days.some((day) => isNum(day.pge_cost) || isNum(day.app_cost));
  const cell = (text, className = null) => el("td", { className, text });
  const head = ["Day", "PG&E kWh", "PVS kWh", "Difference", "Hours off", ...(costs ? ["PG&E cost", "App estimate"] : [])];
  const rows = days.map((day) =>
    el("tr", { className: day.flagged ? "pg-day-off" : null }, [
      el("th", { scope: "row" }, [
        el("span", { className: "pg-day", text: weekDay(parseLocalDate(day.date)) }),
        day.no_pvs ? el("span", { className: "cd-serial", text: `No PVS reading for ${day.no_pvs} ${plural(day.no_pvs, "hour", "hours")}` }) : null,
        day.estimated ? el("span", { className: "cd-serial", text: `Gap in PVS data for ${day.estimated} ${plural(day.estimated, "hour", "hours")}` }) : null,
      ]),
      cell(fmtKwh(day.pge_net)),
      cell(fmtKwh(day.pvs_net)),
      cell(signedKwh(day.diff)),
      cell(String(day.flagged), day.flagged ? "pg-off" : null),
      costs ? cell(fmtMoney(day.pge_cost)) : null,
      costs ? cell(fmtMoney(day.app_cost)) : null,
    ])
  );
  const table = el("table", { className: "pg-days" }, [
    el("thead", {}, el("tr", {}, head.map((text) => el("th", { scope: "col", text })))),
    el("tbody", {}, rows),
  ]);
  return el("details", { className: "table-view pg-details" }, [
    el("summary", { text: "Day by day" }),
    el("div", {}, [
      readings(summaryFacts(summary)),
      el("p", { className: "cd-note", text: "PG&E's data is 1 to 2 days behind. Minus means sent to the grid. Difference is the PVS minus PG&E." }),
      el("div", { className: "pg-table" }, [table]),
    ]),
  ]);
}

function flaggedRow(hour) {
  return el("li", { className: "cd-step" }, [
    el("span", { className: "badge tone-serious", "aria-hidden": "true" }, [icon("exclaim")]),
    el("div", {}, [
      el("h4", { className: "cd-step-title", text: hourLabel(hour.start) }),
      readings([
        ["PG&E's meter", gridWords(hour.pge_net)],
        ["The PVS", gridWords(hour.pvs_net)],
      ]),
    ]),
  ]);
}

/** The hours that don't match. The server sends only the newest ones when there are many. */
function flaggedSection({ flagged: hours, flagged_total: total, tolerance_kwh: kwh, tolerance_pct: pct }) {
  return el("details", { className: "table-view pg-details" }, [
    el("summary", { text: total === 1 ? "Show the hour that doesn't match" : `Show the ${total} hours that don't match` }),
    el("div", {}, [
      el("p", { className: "cd-note", text: `Off means a difference of more than ${fmtKwh(kwh)} kWh or ${pct}%, whichever is bigger.` }),
      total > hours.length ? el("p", { className: "cd-note", text: `Showing the newest ${hours.length} of ${total}.` }) : null,
      el("ul", { className: "cd-steps" }, hours.map(flaggedRow)),
    ]),
  ]);
}

/** The button for every hour PG&E has, and what History has of them. */
function allDataSection({ status, older_since: since }) {
  let text = "Adds about 3 years of PG&E's hourly grid use to History.";
  if (isNum(status.last_full_sync) && isNum(since)) text = `History has PG&E's hourly grid use since ${fmtFullDay(new Date(since * 1000))}.`;
  else if (isNum(status.last_full_sync)) text = "PG&E has no hourly data from before Solar Monitor started.";
  return el("section", { className: "cd-section" }, [
    el("p", { className: "cd-note", text }),
    el("button", { type: "button", className: "btn btn-quiet pg-later", onclick: pullAll }, [icon("chart"), el("span", { text: "Pull all historical data" })]),
  ]);
}

/** The Pull button is left out while a problem stops every pull. */
function foot(status) {
  if (status.problem) return null;
  return el("div", { className: "cd-foot" }, [
    el("button", { type: "button", className: "btn", onclick: pull }, [icon("down"), el("span", { text: "Pull from PG&E now" })]),
  ]);
}

/**
 * The browser gives the focus back to what opened the window. When a refresh drew that control again meanwhile, the one with
 * the same data-warning gets it.
 */
function refocusOpener() {
  const key = opener && !opener.isConnected ? opener.dataset.warning : null;
  opener = null;
  if (key) document.querySelector(`[data-warning="${CSS.escape(key)}"]`)?.focus();
}

/** onClose(changed) runs after the window closes. changed: PG&E's data or its sign-in may be different now. */
export function init(onClose) {
  $("pge-open").addEventListener("click", open);
  $("pg-close").addEventListener("click", () => dialog.close());
  closeOnOutsideClick(dialog);
  dialog.addEventListener("close", () => {
    clearTimeout(pollTimer);
    refocusOpener();
    const wasChanged = changed;
    changed = false;
    onClose(wasChanged);
  });
}
