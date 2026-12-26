/**
 * The "Check against PG&E" window: pulls PG&E's hourly meter data, with a sign-in code when PG&E asks for one, and shows the
 * hours where the PVS's grid reading does not match it. It can also pull all the hours PG&E has, for History.
 */

import { $, el, icon, setChildren } from "./dom.js";
import { LOCALE, fmtFullDay, fmtKwh, fmtMoney, fmtShortDay, fmtWhen, hourRange, isNum, isZeroPrecise, minutesOfDay, parseLocalDate, plural } from "./format.js";
import { statusWarnings } from "./pge-warnings.js";
import { getJSON, postJSON, serverNow } from "./state.js";
import { closeOnOutsideClick, dialogSection, loadingView, readings, verdictCard } from "./ui.js";

const dialog = $("pge-dialog");
/** While a pull that was started elsewhere runs, look again this often, for about 4 minutes. */
const POLL_MS = 3000;
const POLL_LIMIT = 80;
/** The title and the note that each request shows while it waits. */
const LOADING = {
  open: ["Loading", ""],
  pull: ["Pulling from PG&E", "Signing in to PG&E and downloading your hourly meter data. This can take up to a minute."],
  full: ["Pulling all historical data", "Signing in to PG&E and downloading every hour of meter data it has. This can take up to a minute."],
  wait: ["Pulling from PG&E", "A pull from PG&E is already running. This can take up to a minute."],
  option: ["Asking PG&E to send a code", "This takes a few seconds."],
  code: ["Checking the code", "Then downloading your hourly meter data from PG&E. This can take up to a minute."],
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

function setStatus(text, title = null) {
  setChildren($("pg-status"), [el("span", { text }), title ? el("span", { className: "sr-only", text: `: ${title}` }) : null]);
}

function showLoading(kind) {
  const [title, note] = LOADING[kind];
  $("pg-body").setAttribute("aria-busy", "true");
  setStatus(`${title}...`);
  setChildren($("pg-body"), [loadingView(title, note)]);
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
  setStatus(title);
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
  setStatus("PG&E wants a sign-in code");
  if (!options.length) {
    setChildren($("pg-body"), [
      top,
      verdictCard("none", "PG&E wants to confirm it's you", "But it didn't say where it can send a code. Try again in a few minutes.", { mark: "lock" }),
      foot(status, serverNow()),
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
 * new code; the server's messages name that button.
 */
function renderCode(problem, top = null) {
  setStatus("Waiting for the code from PG&E");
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
      el("label", { className: "pg-code-label", for: "pg-code", text: "Enter the code PG&E sent" }),
      el("div", { className: "pg-code-row" }, [input, el("button", { type: "submit", className: "btn", text: "Submit" })]),
    ]
  );
  setChildren($("pg-body"), [
    top,
    verdictCard("none", "PG&E sent you a code", "Look for an email or text message from PG&E with a short number in it.", { mark: "lock" }),
    problem ? warnBlock("Code not accepted", problem) : null,
    form,
    el("p", { className: "cd-note pg-later", text: "You won't need a code again for about 6 months." }),
    el("div", { className: "cd-foot" }, [
      el("p", { className: "cd-took", text: "No code after a few minutes? Get a new one." }),
      el("button", { type: "button", className: "btn btn-quiet", onclick: pull }, [icon("refresh"), el("span", { text: "Pull from PG&E now" })]),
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
      return ["none", "No hourly data from PG&E yet", "PG&E hasn't published hourly meter data for these days yet. It is usually 1 to 2 days behind, so check again tomorrow."];
    }
    return ["none", "Not checked yet", "Press Pull from PG&E now to download PG&E's hourly meter data and compare it with the PVS."];
  }
  const { flagged } = summary;
  if (flagged > 0) {
    const reversed = report.flagged.some((hour) => hour.kind === "reversed");
    const text = reversed
      ? "In some of them the PVS has the power going the wrong way. A current sensor that reads backwards does this."
      : "The PVS reading is off for these hours. They are listed below.";
    return ["warn", `${flagged} ${plural(flagged, "hour doesn't", "hours don't")} match PG&E`, text];
  }
  const checked = checkedHours(summary);
  if (!checked) {
    return ["none", "Not checked yet", `PG&E sent ${summary.hours} ${plural(summary.hours, "hour", "hours")}, but the PVS has no readings to compare them with.`];
  }
  const when = checkedWhen(report.days);
  let text = checked === 1 ? `The one hour checked${when} matches.` : `All ${checked} hours checked${when} match.`;
  const unchecked = summary.no_pvs + summary.estimated;
  if (unchecked) {
    text += ` ${unchecked} more ${plural(unchecked, "hour", "hours")} from PG&E couldn't be checked, because the PVS has no reading of its own for ${plural(unchecked, "it", "them")}.`;
  }
  return ["ok", "PG&E's meter and the PVS agree", text];
}

/** The comparison. top: a node to show first, or null. */
function renderReport(report, top) {
  const { status, summary, days, flagged } = report;
  const nowTs = serverNow();
  const [kind, title, text] = verdict(report);
  setStatus(isNum(status.last_sync) ? `Last pulled ${fmtWhen(status.last_sync, nowTs)}` : "Not pulled from PG&E yet", title);
  setChildren($("pg-body"), [
    top,
    ...statusWarnings(status, nowTs).map((warning) => warnBlock(warning.title, warning.text, warning.note)),
    verdictCard(kind, title, text),
    explanation(report),
    summary ? summarySection(report) : null,
    days.length ? daysSection(days) : null,
    flagged.length ? flaggedSection(report) : null,
    status.problem ? null : allDataSection(report),
    foot(status, nowTs),
  ]);
}

function explanation(report) {
  return dialogSection("What this checks", [
    el(
      "ul",
      { className: "cd-tips" },
      [
        "PG&E's meter records how much power your home takes from the grid or sends to it, hour by hour. This compares each hour with what the PVS measured.",
        `An hour counts as off when the two differ by more than ${fmtKwh(report.tolerance_kwh)} kWh or ${report.tolerance_pct}%, whichever is bigger.`,
        "PG&E's data is 1 to 2 days behind, so the last day or two aren't here yet.",
        "PG&E's meter is the one on the bill, so when they disagree, the PVS reading is the one that's off.",
      ].map((text) => el("li", { text }))
    ),
  ]);
}

/** The kWh add up only the hours checked, and are null, not 0, when there are none. */
function summarySection({ summary, status }) {
  const count = (n) => `${n} ${plural(n, "hour", "hours")}`;
  const facts = [
    ["Hours checked", String(checkedHours(summary))],
    ["Hours that match", String(summary.matched)],
    ["Hours off", String(summary.flagged)],
    summary.no_pvs ? ["No PVS reading", count(summary.no_pvs)] : null,
    summary.estimated ? ["Skipped, gap in PVS data", count(summary.estimated)] : null,
    ["Dates", dateRange(new Date(summary.first * 1000), new Date(summary.last * 1000))],
    ["Latest PG&E hour", hourLabel(summary.last)],
    isNum(summary.pge_net) ? ["PG&E's meter, hours checked", gridWords(summary.pge_net, "net ")] : null,
    isNum(summary.pvs_net) ? ["The PVS, hours checked", gridWords(summary.pvs_net, "net ")] : null,
    isNum(summary.pge_cost) ? ["PG&E's cost", fmtMoney(summary.pge_cost)] : null,
    isNum(summary.app_cost) ? ["This app's estimate", fmtMoney(summary.app_cost)] : null,
    status.account ? ["Signed in to", `PG&E, ${status.account}`] : null,
  ];
  const costs = isNum(summary.pge_cost) || isNum(summary.app_cost);
  return dialogSection("Summary", [
    readings(facts.filter(Boolean)),
    costs ? el("p", { className: "cd-note", text: "Costs are shown for reference; a minus amount is a credit. Only kWh are checked." }) : null,
  ]);
}

function daysSection(days) {
  const costs = days.some((day) => isNum(day.pge_cost) || isNum(day.app_cost));
  const cell = (text, className = null) => el("td", { className, text });
  const head = ["Day", "Hours checked", "PG&E kWh", "PVS kWh", "Difference", "Hours off", costs ? "PG&E cost" : null, costs ? "App estimate" : null];
  const rows = days.map((day) => {
    const checked = checkedHours(day);
    return el("tr", { className: day.flagged ? "pg-day-off" : null }, [
      el("th", { scope: "row" }, [
        el("span", { className: "pg-day", text: weekDay(parseLocalDate(day.date)) }),
        day.no_pvs ? el("span", { className: "cd-serial", text: `No PVS reading for ${day.no_pvs} ${plural(day.no_pvs, "hour", "hours")}` }) : null,
        day.estimated ? el("span", { className: "cd-serial", text: `Gap in PVS data for ${day.estimated} ${plural(day.estimated, "hour", "hours")}` }) : null,
      ]),
      cell(checked === day.hours ? String(checked) : `${checked} of ${day.hours}`),
      cell(fmtKwh(day.pge_net)),
      cell(fmtKwh(day.pvs_net)),
      cell(signedKwh(day.diff)),
      cell(String(day.flagged), day.flagged ? "pg-off" : null),
      costs ? cell(fmtMoney(day.pge_cost)) : null,
      costs ? cell(fmtMoney(day.app_cost)) : null,
    ]);
  });
  const table = el("table", { className: "pg-days" }, [
    el("thead", {}, el("tr", {}, head.filter((text) => text !== null).map((text) => el("th", { scope: "col", text })))),
    el("tbody", {}, rows),
  ]);
  return dialogSection("Day by day", [
    el("p", {
      className: "cd-note",
      text: "The kWh add up only the hours checked. Positive numbers are power taken from the grid, negative numbers are power sent to it. Difference is the PVS minus PG&E.",
    }),
    el("div", { className: "pg-table" }, [table]),
  ]);
}

/** Why an hour is off, in words. Net amounts count power from the grid, so while power goes out a higher one is less. */
function why(hour) {
  if (hour.kind === "reversed") {
    const pgeIn = hour.pge_net > 0;
    const pge = pgeIn ? "coming in from" : "going out to";
    const pvs = pgeIn ? "going out" : "coming in";
    return `PG&E's meter shows power ${pge} the grid, but the PVS counted it as ${pvs}. A current sensor that reads backwards does this.`;
  }
  const amount = `${fmtKwh(Math.abs(hour.diff))} kWh`;
  if (hour.pge_net >= 0 && hour.pvs_net >= 0) {
    return `The PVS counted ${amount} ${hour.diff > 0 ? "more" : "less"} coming in from the grid than PG&E's meter did.`;
  }
  if (hour.pge_net <= 0 && hour.pvs_net <= 0) {
    return `The PVS counted ${amount} ${hour.diff < 0 ? "more" : "less"} going out to the grid than PG&E's meter did.`;
  }
  return `The PVS reading is ${amount} off from PG&E's meter for this hour.`;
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
      el("p", { className: "cd-note", text: why(hour) }),
    ]),
  ]);
}

/** The hours that don't match. The server sends only the newest ones when there are many. */
function flaggedSection({ flagged: hours, flagged_total: total }) {
  return el("details", { className: "table-view pg-flagged" }, [
    el("summary", { text: total === 1 ? "Show the hour that doesn't match" : `Show the ${total} hours that don't match` }),
    el("div", {}, [
      total > hours.length ? el("p", { className: "cd-note", text: `Showing the newest ${hours.length} of ${total}.` }) : null,
      el("ul", { className: "cd-steps" }, hours.map(flaggedRow)),
    ]),
  ]);
}

/** The button for every hour PG&E has, and what History has of them. */
function allDataSection({ status, older_since: since }) {
  let text = "Adds every hour of grid use that PG&E still has, usually about 3 years, to History. Once is enough.";
  if (isNum(status.last_full_sync) && isNum(since)) text = `History has PG&E's hourly grid use since ${fmtFullDay(new Date(since * 1000))}.`;
  else if (isNum(status.last_full_sync)) text = "PG&E has no hourly data from before Solar Monitor started.";
  return dialogSection("All historical data", [
    el("p", { className: "cd-note", text }),
    el("p", { className: "cd-note", text: "Solar and home use stay blank before Solar Monitor started, because PG&E's meter can't see them." }),
    el("button", { type: "button", className: "btn btn-quiet pg-later", onclick: pullAll }, [icon("chart"), el("span", { text: "Pull all historical data" })]),
  ]);
}

/** The Pull button is left out while a problem stops every pull. */
function foot(status, nowTs) {
  const pulled = isNum(status.last_sync) ? `Last pulled from PG&E ${fmtWhen(status.last_sync, nowTs)}.` : "Not pulled from PG&E yet.";
  return el("div", { className: "cd-foot" }, [
    el("p", { className: "cd-took", text: pulled }),
    status.problem ? null : el("button", { type: "button", className: "btn", onclick: pull }, [icon("down"), el("span", { text: "Pull from PG&E now" })]),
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
