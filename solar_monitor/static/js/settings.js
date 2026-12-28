/**
 * The Settings view: shows and changes the settings in .env that are no secrets. Of the secrets it only says whether they
 * are set. Saving restarts the server, and the form stays on screen until that is back.
 */

import { $, el, setChildren } from "./dom.js";
import { fetchWithNow, getJSON, isLeaving, loadLatest, postJSON, saveJSON, state } from "./state.js";
import { errorText, field, loadingView, readings, reportLoadError, setBanner, setSiteName, verdictCard } from "./ui.js";

const GUIDE = "https://github.com/km322/solar-monitor/blob/main/docs/";
const POLL_MS = 1000;
/** A server that stops may leave a request without an answer, so each one waits only this long. */
const ANSWER_LIMIT_MS = 10_000;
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
    text: "One email when there has been no reading for an hour, from your Gmail address to itself.",
    guide: "settings.md#email-alerts",
    fields: [["GMAIL_ADDRESS", "Gmail address", "Empty: no emails."]],
    secrets: [["GMAIL_APP_PASSWORD", "App password"]],
    hasTest: true,
  },
  {
    title: "Your PG&E bill",
    text: "For the money estimates. Copy these from your bill.",
    guide: "money.md",
    fields: [
      ["BILLING_SCHEDULE", "Rate schedule", "Only E-TOU-C has rates so far."],
      ["BILLING_PROGRAM", "Net metering program", "NEM2 or NEM2S."],
      ["BILLING_PROVIDER", "Electric generation company", "The one under Electric Generation Charges, or PG&E."],
      ["BILLING_UTILITY", "Utility", "Only PG&E has rates so far."],
      ["BILLING_TRUE_UP_MONTH", "True-up month", "As MM/YYYY."],
      ["BILLING_BASELINE_TERRITORY", "Baseline territory", "A letter."],
      ["BILLING_HEAT_SOURCE", "Heat source", null, [["B", "Basic"], ["H", "All-electric"]]],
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
      ["BILLING_SEED_PERIOD_END", "Last day of the statement period", "As MM/DD/YYYY."],
      ["BILLING_SEED_YTD_NEM_BEFORE_TAXES", "YTD NEM Charges Before Taxes"],
      ["BILLING_SEED_YTD_NBC", "Non-bypassable charges", "All State Mandated Non-Bypassable Charge lines since the last true-up."],
      ["BILLING_SEED_YTD_MDC", "Minimum delivery charges", "Total Electric Minimum Delivery Charges."],
      ["BILLING_SEED_YTD_NET_KWH", "Net kWh", "The sum of the monthly table. Negative: you sent out more than you used."],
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

/** The server's last answer, or null. */
let settings = null;
/** By variable: its control, the value that had at first, and the line that says what is wrong with it. */
let controls = new Map();
let isRestarting = false;

const changes = () => Object.fromEntries([...controls].filter(([, { control, initial }]) => control.value !== initial).map(([variable, { control }]) => [variable, control.value]));

const isInUse = () => isRestarting || Object.keys(changes()).length > 0 || $("settings-body").contains(document.activeElement);

/** What someone is typing stays. */
export const load = async () => isInUse() || refresh();

/** A server without settings, such as the ESP32 board, shows Home instead. */
async function refresh() {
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
  setBanner("");
  settings = data;
  controls = new Map();
  const save = el("button", { type: "submit", className: "btn", text: "Save and restart" });
  const form = el("form", { autocomplete: "off", onsubmit }, [
    el("fieldset", { className: "set-form", id: "settings-fields" }, [introCard(), ...CARDS.map(card), data.editable ? el("div", { className: "set-actions" }, [save]) : null]),
  ]);
  setChildren($("settings-body"), [form]);
  setChildren($("settings-note"), []);
}

const guideLink = (page, text) => el("a", { href: GUIDE + page, className: "ud-link", target: "_blank", rel: "noopener noreferrer", text });

function introCard() {
  const how = settings.editable
    ? "Passwords, sign-ins and the serial number can only be changed in the .env file on the solar computer. Then press Save and restart here."
    : "These settings can't be changed here. Change them in the .env file on the solar computer, then restart Solar Monitor.";
  return el("section", { className: "card set-card" }, [el("h2", { text: "Settings" }), el("p", { text: how }), guideLink("settings.md", "Guide")]);
}

function card({ title, text, guide, fields = [], secrets = [], hasTest = false }) {
  const isSet = ([variable, label]) => [label, settings.secrets[variable] ? "Set in .env" : "Not set"];
  return el("section", { className: "card set-card" }, [
    el("h2", { text: title }),
    text ? el("p", { text }) : null,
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
  controls.set(variable, { control, initial: control.value, problem });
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

function testRow() {
  const result = el("span", { role: "status" });
  const button = el("button", { type: "button", className: "btn btn-quiet", text: "Send a test email" });
  button.addEventListener("click", async () => {
    button.disabled = true;
    result.textContent = "Sending...";
    try {
      const { problem } = await postJSON("/api/settings/test-email");
      result.textContent = problem ?? "Sent. Look in your inbox.";
    } catch (error) {
      result.textContent = errorText(error);
    }
    button.disabled = false;
  });
  return el("div", { className: "set-actions" }, [button, result]);
}

async function onsubmit(event) {
  event.preventDefault();
  if (isRestarting) return;
  setRestarting(true);
  showProblems({});
  try {
    await saveJSON("/api/settings", changes());
  } catch (error) {
    setRestarting(false);
    setChildren($("settings-note"), [verdictCard("fail", "Not saved", error.data?.error ?? errorText(error))]);
    showProblems(error.data?.problems ?? {});
    return;
  }
  setChildren($("settings-note"), [loadingView("Saved. Restarting Solar Monitor")]);
  const isBack = await serverIsBack();
  if (isLeaving()) return;
  setRestarting(false);
  if (isBack) await showSaved();
  else setChildren($("settings-note"), [verdictCard("fail", "The solar computer did not come back", "The settings are saved. Look at the solar computer, and restart Solar Monitor there.")]);
}

function setRestarting(isOn) {
  isRestarting = isOn;
  $("settings-fields").disabled = isOn;
}

/** Mark the fields with something wrong, and go to the first one. */
function showProblems(problems) {
  for (const [variable, { control, problem }] of controls) {
    problem.textContent = problems[variable] ?? "";
    control.setAttribute("aria-invalid", String(variable in problems));
  }
  [...controls].find(([variable]) => variable in problems)?.[1].control.focus();
}

/** Wait until the server answers after its restart; false if that takes too long. */
async function serverIsBack() {
  const since = Date.now();
  while (Date.now() - since < RESTART_LIMIT_MS) {
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    const answer = await getJSON("/api/settings", AbortSignal.timeout(ANSWER_LIMIT_MS)).catch(() => null);
    if (isLeaving()) return false;
    if (answer && answer.started !== settings.started) return true;
  }
  return false;
}

/** Show what the server has now. On another screen, that waits until this one opens again. */
async function showSaved() {
  controls = new Map();
  if (state.view !== "settings") return;
  try {
    await refresh();
    setChildren($("settings-note"), [verdictCard("ok", "Settings saved")]);
  } catch (error) {
    reportLoadError(error);
  }
}
