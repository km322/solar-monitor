/**
 * The "Check against PG&E" window: pulls PG&E's hourly meter data (with a one-time sign-in code when
 * PG&E asks for one) and shows the hours where the PVS's own grid reading disagrees with it. PG&E's
 * meter is the one on the bill, so when the two disagree it is the PVS reading that is off.
 */

import { $, el, icon, setChildren } from "./dom.js";
import { LOCALE, fmtKwh, fmtMoney, fmtWhen, hourRange, isNum, isZeroPrecise, minutesOfDay, parseLocalDate, plural } from "./format.js";
import { statusWarnings } from "./pge-warnings.js";
import { getJSON, postJSON, serverNow } from "./state.js";

const dialog = $("pge-dialog");
const TONE = { ok: "good", warn: "serious", none: "neutral", fail: "critical" };
const MARK = { ok: "check", warn: "exclaim", none: "dash", fail: "cross" };
/** While a pull started elsewhere (the daily one, another browser) runs, look again this often, for about 4 minutes. */
const POLL_MS = 3000;
const POLL_LIMIT = 80;
/** What each request shows while it waits: a title and a note. */
const LOADING = {
  open: ["Loading", ""],
  pull: ["Pulling from PG&E", "Signing in to PG&E and downloading your hourly meter data. This can take up to a minute."],
  wait: ["Pulling from PG&E", "A pull from PG&E is already running. This can take up to a minute."],
  option: ["Asking PG&E to send a code", "This takes a few seconds."],
  code: ["Checking the code", "Then downloading your hourly meter data from PG&E. This can take up to a minute."],
};
const OPTION_NAMES = { Email: "Email", Phone: "Phone" };
let pgeRequest = 0;
let pollTimer = null;
/** The last answer shown, so a code the server turned down can be asked for again on the same screen. */
let lastReport = null;
/**
 * Whether a pull or sign-in step was sent, or a pull started elsewhere was waited for, since the window
 * opened: what Home shows about the check may have changed (init's onClose is told).
 */
let changed = false;
/** What had focus when the window opened, so focus can find its redrawn twin on close (see init). */
let opener = null;

export const isOpen = () => dialog.open;

/** Open the window (from the footer link or a Home warning) and load where the check stands. */
export const open = () => send("open", () => getJSON("/api/pge"));
const pull = () => send("pull", () => postJSON("/api/pge/sync"));
const chooseOption = (id) => send("option", () => postJSON("/api/pge/mfa", { option: id }));
const submitCode = (code) => send("code", () => postJSON("/api/pge/mfa", { code }));

/** Run one request behind its loading view. The answer is dropped if the window closed or a newer request started. */
async function send(kind, request) {
  const id = ++pgeRequest;
  clearTimeout(pollTimer);
  if (dialog.open && $("pg-body").contains(document.activeElement)) $("pg-close").focus();
  showLoading(kind);
  if (kind !== "open") changed = true;
  if (!dialog.open) {
    opener = document.activeElement;
    dialog.showModal();
  }
  let report;
  try {
    report = await request();
  } catch (error) {
    console.warn(error);
    if (id !== pgeRequest || !dialog.open) return;
    if (error && error.status === 409) reloadAfterConflict(id, serverMessage(error));
    else showError(error, kind);
    return;
  }
  if (id === pgeRequest && dialog.open) show(report, id, 0);
}

/** The server's own explanation of an error answer, or "". */
function serverMessage(error) {
  return error && error.data && typeof error.data.error === "string" ? error.data.error : "";
}

/**
 * A sign-in step that no longer fits (the code timed out, or another browser moved the sign-in on): show where
 * things stand now, with the buttons the server's message names, and the message on top.
 */
async function reloadAfterConflict(id, notice) {
  let report;
  try {
    report = await getJSON("/api/pge");
  } catch (error) {
    console.warn(error);
    if (id === pgeRequest && dialog.open) showError(error, "open");
    return;
  }
  if (id === pgeRequest && dialog.open) show(report, id, 0, notice);
}

/** Show an answer: a wait while another pull runs, the sign-in code screens, or the comparison. notice goes on top. */
function show(report, id, polls, notice = "") {
  const status = report.status || {};
  if (status.state === "running" && polls < POLL_LIMIT) {
    waitForPull(id, polls);
    return;
  }
  lastReport = report;
  $("pg-body").removeAttribute("aria-busy");
  const top = notice ? warnBlock("That didn't go through", notice) : null;
  if (status.state === "choose") renderChoose(status, top);
  else if (status.state === "code") renderCode(status, status.last_error, top);
  else renderReport(report, top);
}

/** A pull started elsewhere is running: say so, and look again shortly until it is done. */
function waitForPull(id, polls) {
  changed = true;
  if (polls === 0) showLoading("wait");
  pollTimer = setTimeout(async () => {
    if (id !== pgeRequest || !dialog.open) return;
    let report;
    try {
      report = await getJSON("/api/pge");
    } catch (error) {
      console.warn(error);
      if (id === pgeRequest && dialog.open) showError(error, "open");
      return;
    }
    if (id === pgeRequest && dialog.open) show(report, id, polls + 1);
  }, POLL_MS);
}

function setStatus(text, title = null) {
  setChildren($("pg-status"), [el("span", { text }), title ? el("span", { className: "sr-only", text: `: ${title}` }) : null]);
}

function showLoading(kind) {
  const [title, note] = LOADING[kind];
  $("pg-body").setAttribute("aria-busy", "true");
  setStatus(`${title}...`);
  setChildren($("pg-body"), [
    el("div", { className: "cd-loading" }, [
      el("span", { className: "spinner", "aria-hidden": "true" }),
      el("p", { className: "cd-loading-title", text: title }),
      note ? el("p", { className: "cd-loading-note", text: note }) : null,
    ]),
  ]);
}

/**
 * The request failed: the server said why, answered with an error, or did not answer at all. Try again
 * repeats a pull that got no answer or a server error; anything else starts over from the current state,
 * so a code is never sent twice.
 */
function showError(error, kind) {
  $("pg-body").removeAttribute("aria-busy");
  const said = serverMessage(error);
  const status = error ? error.status : undefined;
  if (kind === "code" && status === 400 && lastReport) {
    renderCode(lastReport.status || {}, said || "That code didn't look right. Enter just the numbers PG&E sent.");
    return;
  }
  let title = "Something went wrong";
  let text = "The solar computer answered with an error. Try again; if it keeps happening, look at logs/solar.log on the Mac.";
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
  const retry = kind === "pull" && !(status >= 400 && status < 500) ? pull : open;
  setStatus(title);
  setChildren($("pg-body"), [
    card("fail", title, text),
    el("div", { className: "cd-foot" }, [
      el("button", { type: "button", className: "btn", onclick: () => retry() }, [icon("refresh"), el("span", { text: "Try again" })]),
    ]),
  ]);
}

/** The headline box, styled like the Troubleshoot window's verdict. kind: ok, warn, none or fail. */
function card(kind, title, text, markName = MARK[kind]) {
  return el("section", { className: `health cd-verdict health-${TONE[kind]}` }, [
    el("div", { className: "health-head" }, [
      el("span", { className: "health-icon" }, [icon(markName)]),
      el("div", {}, [el("p", { className: "health-title", text: title }), text ? el("p", { className: "cd-verdict-text", text }) : null]),
    ]),
  ]);
}

/** A warning about the PG&E sign-in or the last pull, with what to do. */
function warnBlock(title, text, note = null) {
  return el("div", { className: "cd-help pg-alert" }, [
    el("strong", {}, [icon("exclaim"), el("span", { text: title })]),
    el("p", { text }),
    note ? el("p", { className: "pg-alert-note", text: note }) : null,
  ]);
}

function section(title, children) {
  return el("section", { className: "cd-section" }, [el("h3", { text: title }), ...children]);
}

function readings(facts) {
  return el("dl", { className: "cd-readings" }, facts.flatMap(([term, text]) => [el("dt", { text: term }), el("dd", { text })]));
}

/** Where PG&E should send the code; top is a notice to show first, or null. */
function renderChoose(status, top = null) {
  const options = status.options || [];
  setStatus("PG&E wants a sign-in code");
  if (!options.length) {
    setChildren($("pg-body"), [
      top,
      card("none", "PG&E wants to confirm it's you", "But it didn't say where it can send a code. Try again in a few minutes.", "lock"),
      foot(status, serverNow()),
    ]);
    return;
  }
  setChildren($("pg-body"), [
    top,
    card("none", "PG&E wants to confirm it's you", "Where should it send a code?", "lock"),
    el(
      "div",
      { className: "pg-choices" },
      options.map((option) =>
        el("button", { type: "button", className: "pg-choice", onclick: () => chooseOption(option.id) }, [
          OPTION_NAMES[option.id] ? el("strong", { text: OPTION_NAMES[option.id] }) : null,
          el("span", { text: option.label || option.id }),
        ])
      )
    ),
    el("p", { className: "cd-note pg-later", text: "After this, you won't need a code again for about 6 months." }),
  ]);
}

/**
 * The code form; problem is why the last code was turned down (the server's last_error unless given), top a notice.
 * Its Pull from PG&E now button starts the sign-in over, and PG&E sends a new code; the server's messages name
 * this button.
 */
function renderCode(status, problem = status.last_error, top = null) {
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
    card("none", "PG&E sent you a code", "Look for an email or text message from PG&E with a short number in it.", "lock"),
    problem ? warnBlock("Code not accepted", problem) : null,
    form,
    el("p", { className: "cd-note pg-later", text: "You won't need a code again for about 6 months." }),
    el("div", { className: "cd-foot" }, [
      el("p", { className: "cd-took", text: "No code after a few minutes? Get a new one." }),
      el("button", { type: "button", className: "btn btn-quiet", onclick: () => pull() }, [icon("refresh"), el("span", { text: "Pull from PG&E now" })]),
    ]),
  ]);
  input.focus();
}

/** kWh at 2 decimals ("2.12"); fmtKwh never prints "-0.00". */
const kwh = (value) => fmtKwh(value);
const signedKwh = (value) => (isNum(value) && value > 0 && !isZeroPrecise(value) ? `+${kwh(value)}` : kwh(value));

/** "3.20 kWh from the grid", "1.05 kWh to the grid" or "0.00 kWh". */
function gridWords(value, net = "") {
  if (!isNum(value)) return "--";
  if (isZeroPrecise(value)) return `${kwh(0)} kWh`;
  return `${kwh(Math.abs(value))} kWh ${net}${value > 0 ? "from" : "to"} the grid`;
}

const shortDay = (date) => date.toLocaleDateString(LOCALE, { month: "short", day: "numeric" });
const weekDay = (date) => date.toLocaleDateString(LOCALE, { weekday: "short", month: "short", day: "numeric" });

/** "Tue, Dec 15, 3-4 PM" for the clock hour starting at ts. */
function hourLabel(ts) {
  const start = minutesOfDay(ts);
  return `${weekDay(new Date(ts * 1000))}, ${hourRange(start, start + 60)}`;
}

/** "Nov 2 to Dec 15", or "Dec 15" when both dates are the same day. */
function dateRange(first, last) {
  const a = shortDay(first);
  const b = shortDay(last);
  return a === b ? a : `${a} to ${b}`;
}

/** The same for two timestamps. */
const dayRange = (first, last) => dateRange(new Date(first * 1000), new Date(last * 1000));

/** Hours both sides have (matched or flagged), of the summary or a day; older answers count every PG&E hour. */
function checkedHours(group) {
  return isNum(group.matched) && isNum(group.flagged) ? group.matched + group.flagged : group.hours || 0;
}

/** " from Nov 2 to Dec 13" or " on Dec 13": the days with hours checked (days is newest first). */
function checkedWhen(days) {
  const checked = days.filter((day) => checkedHours(day) > 0);
  if (!checked.length) return "";
  const span = dateRange(parseLocalDate(checked[checked.length - 1].date), parseLocalDate(checked[0].date));
  return span.includes(" to ") ? ` from ${span}` : ` on ${span}`;
}

/**
 * The headline: [kind, title, text]. When every hour checked matches, it also counts the PG&E hours the PVS
 * has no reading of its own for: they were not checked, and the headline would otherwise seem to cover them.
 */
function verdict(report) {
  const summary = report.summary;
  const status = report.status || {};
  if (report.has_grid_meter === false) {
    return ["none", "Nothing to compare", "The PVS isn't measuring what goes to and from the grid, so there is no PVS reading to check against PG&E's."];
  }
  if (!summary || !summary.hours) {
    if (status.problem) return ["none", "Not checked yet", "The check can't run until the problem above is fixed."];
    if (isNum(status.last_sync)) {
      return ["none", "No hourly data from PG&E yet", "PG&E hasn't published hourly meter data for these days yet. It is usually 1 to 2 days behind, so check again tomorrow."];
    }
    return ["none", "Not checked yet", "Press Pull from PG&E now to download PG&E's hourly meter data and compare it with the PVS."];
  }
  const flagged = summary.flagged || 0;
  if (flagged > 0) {
    const reversed = (report.flagged || []).some((hour) => hour.kind === "reversed");
    const text = reversed
      ? "In some of them the PVS has the power going the wrong way. A current sensor that reads backwards does this."
      : "The PVS reading is off for these hours. They are listed below.";
    return ["warn", `${flagged} ${plural(flagged, "hour doesn't", "hours don't")} match PG&E`, text];
  }
  const checked = checkedHours(summary);
  if (!checked) {
    return ["none", "Not checked yet", `PG&E sent ${summary.hours} ${plural(summary.hours, "hour", "hours")}, but the PVS has no readings to compare them with.`];
  }
  const when = checkedWhen(report.days || []);
  let text = checked === 1 ? `The one hour checked${when} matches.` : `All ${checked} hours checked${when} match.`;
  const unchecked = (summary.no_pvs || 0) + (summary.estimated || 0);
  if (unchecked) {
    text += ` ${unchecked} more ${plural(unchecked, "hour", "hours")} from PG&E couldn't be checked, because the PVS has no reading of its own for ${plural(unchecked, "it", "them")}.`;
  }
  return ["ok", "PG&E's meter and the PVS agree", text];
}

/** The comparison; top is a notice to show first, or null. */
function renderReport(report, top = null) {
  const status = report.status || {};
  const nowTs = serverNow();
  const [kind, title, text] = verdict(report);
  const days = report.days || [];
  setStatus(isNum(status.last_sync) ? `Last pulled ${fmtWhen(status.last_sync, nowTs)}` : "Not pulled from PG&E yet", title);
  setChildren($("pg-body"), [
    top,
    ...warnings(status, nowTs),
    card(kind, title, text),
    explanation(report),
    report.summary && report.summary.hours ? summarySection(report) : null,
    days.length ? daysSection(days) : null,
    report.flagged && report.flagged.length ? flaggedSection(report) : null,
    foot(status, nowTs),
  ]);
}

/** Problems with the PG&E sign-in or the last pull, each with what to do (pge-warnings.js decides which). */
function warnings(status, nowTs) {
  return statusWarnings(status, nowTs).map((warning) => warnBlock(warning.title, warning.text, warning.note));
}

function explanation(report) {
  const tolKwh = isNum(report.tolerance_kwh) ? report.tolerance_kwh : 0.5;
  const tolPct = isNum(report.tolerance_pct) ? report.tolerance_pct : 10;
  return section("What this checks", [
    el(
      "ul",
      { className: "cd-tips" },
      [
        "PG&E's meter records how much power your home takes from the grid or sends to it, hour by hour. This compares each hour with what the PVS measured.",
        `An hour counts as off when the two differ by more than ${fmtKwh(tolKwh)} kWh or ${tolPct}%, whichever is bigger.`,
        "PG&E's data is 1 to 2 days behind, so the last day or two aren't here yet.",
        "PG&E's meter is the one on the bill, so when they disagree, the PVS reading is the one that's off.",
      ].map((text) => el("li", { text }))
    ),
  ]);
}

/**
 * The Summary readings. The kWh add up only the hours checked; with none checked the server sends null
 * rather than a misleading 0, and those rows are left out.
 */
function summarySection(report) {
  const summary = report.summary;
  const status = report.status || {};
  const count = (n) => `${n} ${plural(n, "hour", "hours")}`;
  const facts = [
    ["Hours checked", String(checkedHours(summary))],
    isNum(summary.matched) ? ["Hours that match", String(summary.matched)] : null,
    isNum(summary.flagged) ? ["Hours off", String(summary.flagged)] : null,
    summary.no_pvs ? ["No PVS reading", count(summary.no_pvs)] : null,
    summary.estimated ? ["Skipped, gap in PVS data", count(summary.estimated)] : null,
    isNum(summary.first) && isNum(summary.last) ? ["Dates", dayRange(summary.first, summary.last)] : null,
    isNum(summary.last) ? ["Latest PG&E hour", hourLabel(summary.last)] : null,
    isNum(summary.pge_net) ? ["PG&E's meter, hours checked", gridWords(summary.pge_net, "net ")] : null,
    isNum(summary.pvs_net) ? ["The PVS, hours checked", gridWords(summary.pvs_net, "net ")] : null,
    isNum(summary.pge_cost) ? ["PG&E's cost", fmtMoney(summary.pge_cost)] : null,
    isNum(summary.app_cost) ? ["This app's estimate", fmtMoney(summary.app_cost)] : null,
    status.account ? ["Signed in to", `PG&E, ${status.account}`] : null,
  ];
  const costs = isNum(summary.pge_cost) || isNum(summary.app_cost);
  return section("Summary", [
    readings(facts.filter(Boolean)),
    costs ? el("p", { className: "cd-note", text: "Costs are shown for reference; a minus amount is a credit. Only kWh are checked." }) : null,
  ]);
}

/** One row per day, newest first; days with hours off are highlighted. */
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
      cell(kwh(day.pge_net)),
      cell(kwh(day.pvs_net)),
      cell(signedKwh(day.diff)),
      cell(String(day.flagged || 0), day.flagged ? "pg-off" : null),
      costs ? cell(fmtMoney(day.pge_cost)) : null,
      costs ? cell(fmtMoney(day.app_cost)) : null,
    ]);
  });
  const table = el("table", { className: "pg-days" }, [
    el("thead", {}, el("tr", {}, head.filter((text) => text !== null).map((text) => el("th", { scope: "col", text })))),
    el("tbody", {}, rows),
  ]);
  return section("Day by day", [
    el("p", {
      className: "cd-note",
      text: "The kWh add up only the hours checked. Positive numbers are power taken from the grid, negative numbers are power sent to it. Difference is the PVS minus PG&E.",
    }),
    el("div", { className: "pg-table" }, [table]),
  ]);
}

/**
 * Why an hour is off, in words. The words follow the direction the power went: with power going out,
 * a higher PVS net (pvs_high) is less going out.
 */
function why(hour) {
  if (hour.kind === "reversed") {
    const pgeIn = hour.pge_net > 0;
    const pge = pgeIn ? "coming in from" : "going out to";
    const pvs = pgeIn ? "going out" : "coming in";
    return `PG&E's meter shows power ${pge} the grid, but the PVS counted it as ${pvs}. A current sensor that reads backwards does this.`;
  }
  const amount = `${kwh(Math.abs(hour.diff))} kWh`;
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
    el("div", { className: "cd-step-main" }, [
      el("h4", { className: "cd-step-title", text: hourLabel(hour.start) }),
      readings([
        ["PG&E's meter", gridWords(hour.pge_net)],
        ["The PVS", gridWords(hour.pvs_net)],
      ]),
      el("p", { className: "cd-note", text: why(hour) }),
    ]),
  ]);
}

/** The hours that don't match, newest first, folded away; the server sends at most 200. */
function flaggedSection(report) {
  const hours = report.flagged;
  const total = isNum(report.flagged_total) ? Math.max(report.flagged_total, hours.length) : hours.length;
  return el("details", { className: "table-view pg-flagged" }, [
    el("summary", { text: total === 1 ? "Show the hour that doesn't match" : `Show the ${total} hours that don't match` }),
    el("div", {}, [
      total > hours.length ? el("p", { className: "cd-note", text: `Showing the newest ${hours.length} of ${total}.` }) : null,
      el("ul", { className: "cd-steps" }, hours.map(flaggedRow)),
    ]),
  ]);
}

/** When it was last pulled, and the Pull button (left out while a problem stops every pull, so it never does nothing). */
function foot(status, nowTs) {
  const pulled = isNum(status.last_sync) ? `Last pulled from PG&E ${fmtWhen(status.last_sync, nowTs)}.` : "Not pulled from PG&E yet.";
  return el("div", { className: "cd-foot" }, [
    el("p", { className: "cd-took", text: pulled }),
    status.problem ? null : el("button", { type: "button", className: "btn", onclick: () => pull() }, [icon("down"), el("span", { text: "Pull from PG&E now" })]),
  ]);
}

/**
 * The browser puts focus back on what opened the window when it closes. When a redraw replaced that
 * control meanwhile (Home's warnings card redraws with live readings), focus goes to its twin: the
 * control with the same data-warning.
 */
function refocusOpener() {
  const key = opener && !opener.isConnected && opener.dataset ? opener.dataset.warning : null;
  opener = null;
  if (!key) return;
  const twin = document.querySelector(`[data-warning="${CSS.escape(key)}"]`);
  if (twin) twin.focus();
}

/**
 * Wire the footer link and the window's close controls. onClose(changed) runs after it closes; changed
 * says a pull or sign-in step ran while it was open, so Home's PG&E warnings may be out of date.
 * A click outside the box closes it only as a single click pressed and released there, not the second
 * click of a double-click.
 */
export function init(onClose) {
  $("pge-open").addEventListener("click", () => open());
  $("pg-close").addEventListener("click", () => dialog.close());
  let pressedOutside = false;
  dialog.addEventListener("pointerdown", (event) => {
    pressedOutside = event.target === dialog && event.detail <= 1;
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog && pressedOutside && event.detail <= 1) dialog.close();
    pressedOutside = false;
  });
  dialog.addEventListener("close", () => {
    pgeRequest++;
    clearTimeout(pollTimer);
    refocusOpener();
    const wasChanged = changed;
    changed = false;
    onClose(wasChanged);
  });
}
