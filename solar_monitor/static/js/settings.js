/**
 * The Settings view: shows and changes the settings in .env that are no secrets. Of the secrets it only says whether they
 * are set. Saving restarts the server, and the page loads again once that is back.
 */

import { $, el, setChildren } from "./dom.js";
import { fetchWithNow, getJSON, isLeaving, loadLatest, postJSON, saveJSON, sendPDF, state } from "./state.js";
import { errorText, field, loadingView, readings, setBanner, setSiteName, verdictCard } from "./ui.js";

const GUIDE = "https://github.com/km322/solar-monitor/blob/main/docs/";
const POLL_MS = 1000;
/** A server that stops may leave a request without an answer, so each one waits only this long. */
const ANSWER_LIMIT_MS = 10_000;
/** The server reads no larger file. */
const BILL_LIMIT_BYTES = 5_000_000;
const RESTART_LIMIT_MS = 3 * 60_000;

/** The cards. fields: [variable, label, help, the choices of a menu]; secrets: [variable, label]. */
const CARDS = [
  {
    title: "PVS, the monitoring box",
    fields: [
      ["PVS_HOST", "Address", "Such as 192.168.1.50. Empty: Solar Monitor looks for it."],
      ["PVS_MAC", "MAC address", "Finds the PVS faster when its address changes. Troubleshoot shows it."],
    ],
    secrets: [["PVS_SERIAL", "Serial number"]],
  },
  {
    title: "Dashboard",
    fields: [["SOLAR_SITE_NAME", "Name", "Shown at the top of every screen."]],
    secrets: [
      ["DASHBOARD_USERNAME", "Sign-in username"],
      ["DASHBOARD_PASSWORD", "Sign-in password"],
    ],
  },
  {
    title: "Email alerts",
    text: "One email when there has been no reading for an hour or a panel stops working, from your Gmail address to itself.",
    guide: "settings.md#email-alerts",
    fields: [["GMAIL_ADDRESS", "Gmail address", "Empty: no emails."]],
    secrets: [["GMAIL_APP_PASSWORD", "App password"]],
    hasTest: true,
  },
  {
    title: "Your PG&E bill",
    text: "For the money estimates. Fill in this card and the next one from the PDF of your latest bill, or copy them yourself. All empty: no estimates.",
    guide: "money.md",
    hasBill: true,
    fields: [
      ["BILLING_SCHEDULE", "Rate schedule", "Only E-TOU-C has rates so far."],
      ["BILLING_PROGRAM", "Net metering program", "NEM2, under Enrolled Programs. If it only says NEM, check the date of your Permission to Operate."],
      ["BILLING_PROVIDER", "Electric generation company", "The one under Electric Generation Charges, or PG&E."],
      ["BILLING_UTILITY", "Utility", "Only PG&E has rates so far."],
      ["BILLING_TRUE_UP_MONTH", "True-up month", "As MM/YYYY. See the note on your annual True-Up statement on page 1."],
      ["BILLING_BASELINE_TERRITORY", "Baseline territory", "A letter, in the Service Information box."],
      ["BILLING_HEAT_SOURCE", "Heat source", "In the Service Information box.", [["B", "Basic"], ["H", "All-electric"]]],
      ["BILLING_INCOME_TIER", "Discount", null, [["1", "CARE"], ["2", "FERA"], ["3", "Neither"]]],
      ["BILLING_MEDICAL_BASELINE", "Medical baseline", null, [["true", "Yes"], ["false", "No"]]],
      ["BILLING_UTILITY_USERS_TAX_PCT", "Utility Users' Tax, in percent", "Empty: none."],
    ],
  },
  {
    title: "Year-to-date numbers",
    text: "From your latest NEM statement, for the true-up balance. A credit is negative.",
    guide: "money.md",
    fields: [
      ["BILLING_SEED_PERIOD_END", "Last day of the statement", "As MM/DD/YYYY."],
      ["BILLING_SEED_YTD_NEM_BEFORE_TAXES", "YTD NEM Charges Before Taxes"],
      ["BILLING_SEED_YTD_NBC", "Non-bypassable charges", "YTD State Mandated Non-Bypassable Charges."],
      ["BILLING_SEED_YTD_MDC", "Minimum delivery charges", "Total Electric Minimum Delivery Charges."],
      ["BILLING_SEED_YTD_NET_KWH", "Net kWh", "The total of the Net Usage column. Negative: you sent out more than you used."],
    ],
  },
  {
    title: "Check against PG&E",
    text: "Compares the readings with PG&E's own meter.",
    guide: "pge-check.md",
    secrets: [
      ["PGE_USERNAME", "pge.com username"],
      ["PGE_PASSWORD", "pge.com password"],
      ["PGE_ACCOUNT", "Account number"],
    ],
  },
];

/** The server's answer, or null before the first one. */
let settings = null;
/** By variable: its label, its control, the value that had at first, and the line that says what is wrong with it. */
const controls = new Map();

const changes = () => Object.fromEntries([...controls].filter(([, { control, initial }]) => control.value !== initial).map(([variable, { control }]) => [variable, control.value]));

/** Load the settings once: another answer would replace what someone is typing. A server without any shows Home instead. */
export async function load() {
  setBanner("");
  if (settings) return;
  try {
    await loadLatest(() => fetchWithNow("/api/settings"), show);
  } catch (error) {
    if (error.status !== 404) throw error;
    location.hash = "#home";
  }
}

export const redraw = () => {};

function show({ data, now }) {
  if (now) state.now = now;
  setSiteName(state.now);
  settings = data;
  const save = el("button", { type: "submit", className: "btn", text: "Save and restart" });
  const form = el("form", { autocomplete: "off", onsubmit }, [
    el("fieldset", { className: "set-form", id: "settings-fields" }, [introCard(), ...CARDS.map(card), data.editable ? el("div", { className: "set-actions" }, [save]) : null]),
  ]);
  setChildren($("settings-body"), [form]);
}

const guideLink = (page, text) => el("a", { href: GUIDE + page, className: "ud-link", target: "_blank", rel: "noopener noreferrer", text });

function introCard() {
  const how = settings.editable
    ? "Passwords, sign-ins and the serial number can only be changed in the .env file on the solar computer. Then press Save and restart here."
    : "These settings can't be changed here. Change them in the .env file on the solar computer, then restart Solar Monitor.";
  return el("section", { className: "card set-card" }, [el("h2", { text: "Settings" }), el("p", { text: how }), guideLink("settings.md", "Guide")]);
}

function card({ title, text, guide, fields = [], secrets = [], hasTest = false, hasBill = false }) {
  const isSet = ([variable, label]) => [label, settings.secrets[variable] ? "Set in .env" : "Not set"];
  return el("section", { className: "card set-card" }, [
    el("h2", { text: title }),
    text ? el("p", { text }) : null,
    hasBill && settings.editable ? billRow() : null,
    fields.length ? el("div", { className: "re-fields" }, fields.map(settingField)) : null,
    secrets.length ? readings(secrets.map(isSet)) : null,
    hasTest && settings.alerts ? testRow() : null,
    guide ? guideLink(guide, "How it works") : null,
  ]);
}

function settingField([variable, label, help, choices]) {
  const value = settings.values[variable];
  const attrs = { name: variable, disabled: !settings.editable };
  const control = choices ? menu(choices, value, attrs) : el("input", { type: "text", spellcheck: "false", autocapitalize: "off", ...attrs });
  if (!choices) control.value = value;
  const problem = el("span", { className: "set-problem" });
  controls.set(variable, { label, control, initial: control.value, problem });
  const node = field(label, control, help);
  node.append(problem);
  return node;
}

/** A value that .env has in another spelling than the choices, such as "yes", is a choice of its own. */
function menu(choices, value, attrs) {
  const known = [["", "Not set"], ...choices];
  let current = known.find(([choice]) => choice.toLowerCase() === value.toLowerCase());
  if (!current) known.push((current = [value, value]));
  const node = el("select", attrs, known.map(([choice, text]) => el("option", { value: choice, text })));
  node.value = current[0];
  return node;
}

/** A button with the result of its work beside it. run does the work, which returns the words for the result. */
function actionRow(text, onclick) {
  const result = el("span", { role: "status" });
  const button = el("button", { type: "button", className: "btn btn-quiet", text, onclick });
  const run = async (waiting, work) => {
    const hadFocus = document.activeElement === button;
    button.disabled = true;
    result.textContent = waiting;
    try {
      result.textContent = await work();
    } catch (error) {
      result.textContent = error.data?.error ?? errorText(error);
    }
    button.disabled = false;
    if (hadFocus && document.activeElement === document.body) button.focus();
  };
  return { row: el("div", { className: "set-actions" }, [button, result]), run };
}

function testRow() {
  const sendTest = async () => (await postJSON("/api/settings/test-email")).problem ?? "Sent. Look in your inbox.";
  const { row, run } = actionRow("Send a test email", () => run("Sending...", sendTest));
  return row;
}

function billRow() {
  const file = el("input", { type: "file", accept: ".pdf,application/pdf", className: "sr-only", tabindex: "-1", "aria-hidden": "true" });
  const { row, run } = actionRow("Fill in from a bill (PDF)", () => file.click());
  file.addEventListener("change", () => {
    const [bill] = file.files;
    if (bill) run("Reading the bill...", async () => (bill.size > BILL_LIMIT_BYTES ? "This file is too large. A bill from pge.com is under 5 MB." : fillIn((await sendPDF("/api/settings/bill", bill)).values)));
    file.value = "";
  });
  row.append(file);
  return row;
}

/** Put what a bill says in the fields, and tell what is not saved yet and what the bill doesn't say. */
function fillIn(values) {
  const changed = [];
  const missing = [];
  for (const [variable, { label, control, initial }] of controls) {
    if (!variable.startsWith("BILLING_")) continue;
    if (!(variable in values)) {
      missing.push(label);
      continue;
    }
    const before = control.value;
    control.value = values[variable] === settings.values[variable] ? initial : values[variable];
    if (control.value !== before || control.value !== initial) changed.push(label);
  }
  return [
    changed.length ? `Filled in: ${changed.join(", ")}. Check them, then press Save and restart.` : "You already have everything that this bill says.",
    missing.length ? `Not found on the bill, so not changed: ${missing.join(", ")}.` : "",
  ].join("\n");
}

async function onsubmit(event) {
  event.preventDefault();
  $("settings-fields").disabled = true;
  showProblems({});
  try {
    await saveJSON("/api/settings", changes());
  } catch (error) {
    $("settings-fields").disabled = false;
    setChildren($("settings-note"), [verdictCard("fail", "Not saved", error.data?.error ?? errorText(error))]);
    showProblems(error.data?.problems ?? {});
    return;
  }
  setChildren($("settings-note"), [loadingView("Saved. Restarting Solar Monitor")]);
  await followRestart();
}

/** Mark the fields with something wrong, and go to the first one. */
function showProblems(problems) {
  for (const [variable, { control, problem }] of controls) {
    problem.textContent = problems[variable] ?? "";
    control.setAttribute("aria-invalid", String(variable in problems));
  }
  [...controls].find(([variable]) => variable in problems)?.[1].control.focus();
}

/** Load the page again once the server is back after its restart, or say that it takes too long. */
async function followRestart() {
  const since = Date.now();
  while (Date.now() - since < RESTART_LIMIT_MS) {
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    const answer = await getJSON("/api/settings", AbortSignal.timeout?.(ANSWER_LIMIT_MS)).catch(() => null);
    if (isLeaving()) return;
    if (answer && answer.started !== settings.started) {
      location.reload();
      return;
    }
  }
  $("settings-fields").disabled = false;
  setChildren($("settings-note"), [verdictCard("fail", "The solar computer did not come back", "The settings are saved. Look at the solar computer, and restart Solar Monitor there.")]);
}
