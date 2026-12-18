/** The Troubleshoot window: runs the connection test on the solar computer and explains what it found. */

import { $, el, icon, setChildren } from "./dom.js";
import { fmtKw, fmtKwh, fmtSince, fmtWatts, isNum, plural } from "./format.js";
import { postJSON } from "./state.js";

const dialog = $("check-dialog");
const TONE = { ok: "good", warn: "serious", fail: "critical" };
const MARK = { ok: "check", warn: "exclaim", fail: "cross" };
let checkRequest = 0;

export const isOpen = () => dialog.open;

/** Open the window and run a new check. The answer is dropped if the window closed or another run started. */
export async function runCheck() {
  const request = ++checkRequest;
  if (dialog.open && $("cd-body").contains(document.activeElement)) $("cd-close").focus();
  showLoading();
  if (!dialog.open) dialog.showModal();
  let result;
  try {
    result = await postJSON("/api/check");
  } catch (error) {
    console.warn(error);
    if (request === checkRequest && dialog.open) showError(error);
    return;
  }
  if (request === checkRequest && dialog.open) render(result);
}

function statusBadge(kind, size = "") {
  return el("span", { className: `badge tone-${TONE[kind]} ${size}`.trim(), "aria-hidden": "true" }, [icon(MARK[kind])]);
}

/** The worst of a step's results: fail, warn or ok. */
function worst(items) {
  if (items.some((item) => item.kind === "fail")) return "fail";
  if (items.some((item) => item.kind === "warn")) return "warn";
  return "ok";
}

/** "just now", "12 min ago", "3 hours ago" or "2 days ago". */
function fmtAgo(seconds) {
  if (seconds < 60) return "just now";
  if (seconds < 7200) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 172800) return `${Math.round(seconds / 3600)} hours ago`;
  return `${Math.round(seconds / 86400)} days ago`;
}

const at = (ts, nowTs) => `${fmtSince(ts, nowTs)} (${fmtAgo(Math.max(0, nowTs - ts))})`;

function showLoading() {
  $("cd-body").setAttribute("aria-busy", "true");
  setChildren($("cd-status"), [el("span", { text: "Checking..." })]);
  setChildren($("cd-body"), [
    el("div", { className: "cd-loading" }, [
      el("span", { className: "spinner", "aria-hidden": "true" }),
      el("p", { className: "cd-loading-title", text: "Checking the connection to the solar system" }),
      el("p", { className: "cd-loading-note", text: "This takes a few seconds, or up to a minute when it has to search the network for the PVS." }),
    ]),
  ]);
}

/** No answer at all (the solar computer is off or unreachable), or an error answer from it. */
function showError(error) {
  $("cd-body").removeAttribute("aria-busy");
  const text = error && error.status
    ? "The solar computer answered with an error. Try again; if it keeps happening, look at logs/solar.log on the Mac."
    : "The solar computer did not answer. Check that it is on and connected to the Wi-Fi, then try again.";
  setChildren($("cd-status"), [el("span", { text: "Could not run the check" })]);
  setChildren($("cd-body"), [verdictCard("fail", "Could not run the check", text), foot(null)]);
}

function verdictCard(kind, title, text, note = null) {
  return el("section", { className: `health cd-verdict health-${TONE[kind]}` }, [
    el("div", { className: "health-head" }, [
      el("span", { className: "health-icon" }, [icon(MARK[kind])]),
      el("div", {}, [el("p", { className: "health-title", text: title }), el("p", { className: "cd-verdict-text", text }), note]),
    ]),
  ]);
}

/** The headline: the connection test's result, or a warning when it passed but the logger has a problem. */
function verdict(result, logger) {
  const { failures, warnings, steps } = result;
  if (failures) {
    const stopped = steps.findIndex((step) => worst(step.items) === "fail");
    const helped = stopped >= 0 && steps[stopped].items.some((item) => item.kind === "help");
    const where = stopped >= 0 ? `Step ${stopped + 1}, ${steps[stopped].title}, failed. ` : "";
    return ["fail", `${failures} ${plural(failures, "problem", "problems")} found`, `${where}${helped ? "What to try is under it." : "The details are under it."}`];
  }
  if (logger.headline) return ["warn", ...logger.headline];
  if (result.logger && result.logger.home_below_zero) {
    return ["warn", "Working, but home use read below zero", "The connection test passed, but a sensor has been reading wrong. The background service section below says what that means."];
  }
  if (warnings) {
    return ["warn", `Working, with ${warnings} ${plural(warnings, "warning", "warnings")}`, "The solar computer reached the PVS and read its data. Some warnings are normal at night."];
  }
  return ["ok", "Everything is working", "The solar computer reached the PVS, signed in, and read the live numbers and every panel."];
}

function render(result) {
  $("cd-body").removeAttribute("aria-busy");
  const nowTs = result.ran_at;
  const logger = loggerSummary(result.logger || {}, nowTs);
  const [kind, title, text] = verdict(result, logger);
  const practice = result.practice ? el("p", { className: "cd-verdict-note", text: "Practice run: demo mode talks to a fake PVS." }) : null;
  setChildren($("cd-status"), [el("span", { text: `Checked ${fmtSince(nowTs, nowTs)}` }), el("span", { className: "sr-only", text: `: ${title}` })]);
  const steps = result.steps || [];
  setChildren($("cd-body"), [
    verdictCard(kind, title, text, practice),
    section("Background service", [loggerRow(logger), belowZeroRow((result.logger || {}).home_below_zero, nowTs)]),
    section("Connection test", [
      el("ol", { className: "cd-steps" }, steps.map((step, index) => stepRow(step, index, nowTs))),
      result.finished === false ? el("p", { className: "cd-stopped", text: "The test stopped here, so the remaining steps did not run." }) : null,
    ]),
    result.tips && result.tips.length ? section("Still stuck?", [el("ul", { className: "cd-tips" }, result.tips.map((tip) => el("li", { text: tip })))]) : null,
    foot(result),
  ]);
}

function section(title, children) {
  return el("section", { className: "cd-section" }, [el("h3", { text: title }), ...children]);
}

function stepRow(step, index, nowTs) {
  return el("li", { className: "cd-step" }, [
    statusBadge(worst(step.items)),
    el("div", { className: "cd-step-main" }, [
      el("h4", { className: "cd-step-title" }, [el("span", { className: "cd-step-num", text: `${index + 1}.` }), step.title]),
      ...stepItems(step.items, nowTs),
    ]),
  ]);
}

/** A step's results in order; neighbouring readings share one list. */
function stepItems(items, nowTs) {
  const nodes = [];
  let readings = null;
  for (const item of items) {
    if (item.kind === "reading") {
      if (!readings) nodes.push((readings = el("dl", { className: "cd-readings" })));
      readings.append(el("dt", { text: item.label }), el("dd", { text: item.value }));
      continue;
    }
    readings = null;
    if (item.kind in MARK) nodes.push(el("p", { className: `cd-line cd-line-${item.kind}` }, [icon(MARK[item.kind]), el("span", { text: item.text })]));
    else if (item.kind === "help") nodes.push(el("div", { className: "cd-help" }, [el("strong", { text: "What to try" }), el("p", { text: item.text })]));
    else if (item.kind === "panels") nodes.push(panelTable(item, nowTs));
    else nodes.push(el("p", { className: "cd-note", text: item.text }));
  }
  return nodes;
}

const watts = (value) => {
  const text = fmtWatts(value);
  return isNum(value) ? `${text.value} ${text.unit}` : "--";
};

/** Every panel the PVS listed: its serial under its number, then power, last report, temperature and lifetime. */
function panelTable(item, nowTs) {
  const cell = (text, className = "") => el("td", { className, text });
  const rows = item.rows.map((row) =>
    el("tr", {}, [
      el("th", { scope: "row" }, [el("span", { className: "cd-panel-name", text: `Panel ${row.number}` }), el("span", { className: "cd-serial", text: row.serial })]),
      cell(watts(row.watts)),
      cell(isNum(row.last_report) ? `${fmtSince(row.last_report, nowTs)}${row.older ? " (older)" : ""}` : "--", row.older ? "cd-older" : ""),
      cell(isNum(row.temp_c) ? `${Math.round(row.temp_c)} °C` : "--"),
      cell(isNum(row.lifetime_kwh) ? `${fmtKwh(row.lifetime_kwh)} kWh` : "--"),
    ])
  );
  const table = el("table", {}, [
    el("thead", {}, el("tr", {}, ["Panel", "Power now", "Last report", "Temp", "Lifetime"].map((text) => el("th", { scope: "col", text })))),
    el("tbody", {}, rows),
    el("tfoot", {}, el("tr", {}, [el("th", { scope: "row", text: "Total" }), cell(watts(item.total_w)), cell(""), cell(""), cell("")])),
  ]);
  return el("details", { className: "table-view cd-panels" }, [
    el("summary", { text: `Show all ${item.rows.length} ${plural(item.rows.length, "panel", "panels")}` }),
    el("div", {}, [table]),
  ]);
}

/**
 * What the logger is doing: a status (ok, warn or fail), a title, facts, an optional note, and the
 * headline [title, text] to show when the connection test passed but the logger has a problem.
 */
function loggerSummary(logger, nowTs) {
  const polls = logger.polls;
  const facts = [];
  let kind = "ok";
  let title = "Recording normally";
  let note = null;
  let headline = null;
  if (!logger.running) {
    kind = "warn";
    title = "Not recording";
    note = "The logger does not run in demo mode or with --no-logger, so only the connection test ran.";
  } else if (logger.error && !polls) {
    kind = "fail";
    title = "Could not read what the logger recorded";
    headline = ["Working now, but the logger's records could not be read", "The connection test passed. The background service section below says what went wrong."];
  } else if (!polls) {
    title = "Waiting for the first reading";
  } else if (polls.ok) {
    facts.push(["Last reading", `OK, ${at(polls.ts, nowTs)}`]);
  } else {
    kind = "fail";
    title = "The last reading failed";
    headline = ["Working now, but the last reading failed", "The connection test passed, so the problem has cleared or comes and goes. The logger tries again on its own."];
    facts.push(["Last try", at(polls.ts, nowTs)], ["Error", polls.error || "--"], ["Last good reading", polls.last_good ? at(polls.last_good, nowTs) : "None yet"]);
  }
  if (logger.running && logger.failures_in_a_row) facts.push(["Failed in a row", String(logger.failures_in_a_row)]);
  if (logger.running && logger.address) facts.push(["PVS address", logger.address]);
  if (logger.error) facts.push(["Database", logger.error]);
  return { kind, title, facts, note, headline };
}

function loggerRow({ kind, title, facts, note }) {
  const list = el("dl", { className: "cd-readings" }, facts.flatMap(([term, text]) => [el("dt", { text: term }), el("dd", { text })]));
  return el("div", { className: "cd-step" }, [
    statusBadge(kind),
    el("div", { className: "cd-step-main" }, [
      el("h4", { className: "cd-step-title", text: title }),
      facts.length ? list : null,
      note ? el("p", { className: "cd-note", text: note }) : null,
    ]),
  ]);
}

/** Home usage the logger stored below zero this past week (a current sensor reading backwards), if any. */
function belowZeroRow(found, nowTs) {
  if (!found) return null;
  const period = found.days === 7 ? "past week" : `past ${found.days} days`;
  return loggerRow({
    kind: "warn",
    title: "Home use read below zero",
    facts: [
      [`Times in the ${period}`, String(found.count)],
      ["Lowest", `${fmtKw(found.lowest_kw).replace("-", "\u2212")} kW`],
      ["Last seen", at(found.last_ts, nowTs)],
    ],
    note: found.explanation,
  });
}

function foot(result) {
  const took = result && isNum(result.seconds) ? `Took ${result.seconds < 1 ? "under a second" : `${Math.round(result.seconds)} ${plural(Math.round(result.seconds), "second", "seconds")}`}.` : "";
  return el("div", { className: "cd-foot" }, [
    el("p", { className: "cd-took", text: took }),
    el("button", { type: "button", className: "btn", onclick: runCheck }, [icon("refresh"), el("span", { text: "Run again" })]),
  ]);
}

/**
 * Wire the footer link and the window's close controls; onClose runs after it closes.
 * A click outside the box closes it only as a single click pressed and released there: the second
 * click of a double-click on Troubleshoot or Run again would otherwise land outside the box and close it.
 */
export function init(onClose) {
  $("check-open").addEventListener("click", runCheck);
  $("cd-close").addEventListener("click", () => dialog.close());
  let pressedOutside = false;
  dialog.addEventListener("pointerdown", (event) => {
    pressedOutside = event.target === dialog && event.detail <= 1;
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog && pressedOutside && event.detail <= 1) dialog.close();
    pressedOutside = false;
  });
  dialog.addEventListener("close", () => {
    checkRequest++;
    onClose();
  });
}
