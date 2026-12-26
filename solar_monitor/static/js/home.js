/**
 * The Home view. Its power numbers, and what follows from them, move with live readings between refreshes; without a live
 * reading that is fresh enough they are the last stored ones, up to 5 minutes old.
 */

import { chartLegend, columnChart, energySeries, legend, NARROW_CHART_PX } from "./charts.js";
import { $, el, icon } from "./dom.js";
import { fmtKw, fmtKwh, fmtRecent, fmtSince, fmtTime, isNum, LOCALE } from "./format.js";
import { energyTooltipRows, renderEnergyTable, renderTotals, scaleInfo, totalsDefinitions } from "./energy.js";
import { showHistoryDay } from "./history.js";
import { freshReading } from "./live.js";
import { renderMoney } from "./money.js";
import { openPanel } from "./panel-dialog.js";
import { renderHealth } from "./panel-status.js";
import { open as openPgeWindow } from "./pge-dialog.js";
import { homeRows } from "./pge-warnings.js";
import { drawScene, scenePhase, updateScene } from "./scene.js";
import { getJSON, loadLatest, offlineCutoffTs, serverNow, state } from "./state.js";
import { closePopoverIn, infoButton, scalePill, setBanner, setSiteName, wirePopover } from "./ui.js";

/** Only the first load dims the view; a refresh leaves the last numbers as they are until the new ones come. */
export function load() {
  const view = $("view-home");
  if (!state.todayChart) view.setAttribute("aria-busy", "true");
  return loadLatest(
    () =>
      Promise.all([
        getJSON("/api/now"),
        getJSON("/api/history?range=day"),
        getJSON("/api/panels").catch((error) => {
          console.warn(error);
          return null;
        }),
      ]),
    ([now, day, panels]) => {
      Object.assign(state, { now, todayChart: day, panels: panels || state.panels });
      setBanner("");
      render();
    },
    () => view.removeAttribute("aria-busy")
  );
}

/** The states of /api/now in which a live reading may replace its numbers. */
const CURRENT_STATES = new Set(["producing", "resting"]);
const LIVE_FIELDS = ["solar_kw", "home_kw", "grid_kw", "grid_direction", "state", "message", "home_below_zero"];

/** /api/now, with the live reading's fields and its time as liveTs while that is the newer one, by the PVS's own clock. */
function shownNow() {
  const now = state.now;
  const live = freshReading();
  if (!now || !live || !CURRENT_STATES.has(now.state) || live.ts <= now.reading_ts) return now;
  const shown = { ...now, liveTs: live.ts };
  for (const key of LIVE_FIELDS) shown[key] = live[key];
  return shown;
}

/** The live reading changed or is gone: redraw what follows from the power numbers. */
export function showLive() {
  if (state.view !== "home" || !state.now) return;
  const shown = shownNow();
  renderWarnings(shown);
  renderStatus(shown);
  updateScene($("scene-holder"), $("readout"), shown, state.panels);
}

function render() {
  const { now, todayChart: day } = state;
  const shown = shownNow();
  setSiteName(now);
  renderStatus(shown);
  drawScene($("scene-holder"), $("readout"), shown, state.panels);
  renderWarnings(shown, true);
  const offline = now.state === "offline" && now.last_update;
  $("today-title").textContent = offline ? `Today, as of ${fmtSince(now.last_update, serverNow())}` : "Today";
  $("today-info").replaceChildren(infoButton("Today's totals", () => [totalsDefinitions(now.has_consumption)]));
  if (now.today) renderTotals($("today-tiles"), now.today, now.has_consumption);
  else $("today-tiles").replaceChildren(el("p", { className: "empty-line", text: "No totals yet today." }));
  renderMoney(now.money, now.now);
  $("today-scale").replaceChildren(scalePill("Today by hour", scaleInfo("day", { openHistory: showHistoryDay, hasConsumption: now.has_consumption })));
  drawToday();
  renderEnergyTable($("today-table"), day, "Hour");
  renderLifetime(now);
}

const BELOW_ZERO_WHY = [
  "A home can't use less than nothing, so a sensor is reading wrong: usually a current sensor on the PVS reading backwards, often while the car charger runs.",
  "Home and Grid numbers here are off while it happens. PG&E's meter and your bill are not affected.",
];

/** kW with a real minus sign. */
const signedKw = (value) => fmtKw(value).replace("-", "\u2212");

/** Whether home use reads below zero in the numbers that show. */
const belowZeroNow = (now) => (now.liveTs ? now.home_below_zero : Boolean(now.home_alert?.now));

/** The sensor warning's label and time, for home use below zero right now or in the past week; null without any. */
function belowZeroText(now) {
  const alert = now.home_alert;
  if (belowZeroNow(now)) return { label: `${signedKw(now.home_kw)} kW right now`, asOf: "" };
  if (!alert) return null;
  const times = alert.count === 1 ? "Once" : `${alert.count} times`;
  const period = alert.days === 7 ? "this week" : `in ${alert.days} days`;
  return { label: `${times} ${period}, lowest ${signedKw(alert.lowest_kw)} kW`, asOf: `last ${fmtRecent(alert.last_ts, serverNow())}` };
}

/** The label and the help for an ESP32's SD card that is not getting the readings, by /api/now's card. */
const CARD_PROBLEMS = {
  missing: ["No card found", "Push the card all the way in. If it is in, check the wires of the card reader."],
  format: ["Can't be read", "Format the card as FAT32 on a computer. That deletes everything on it."],
  full: ["Full", "Copy the card's files to a computer, then delete the old ones from the card."],
  failing: ["Not saving", "Check the wires of the card reader, or try another card."],
};
const CARD_SAFE = "The board keeps saving your readings in its own memory. Once the card works, it gets what it missed.";

let warningsKey = null;

/** A warning row's button. said: its label for screen readers. data-warning names the row, so focus can return to it. */
function warningButton({ key, name, label, asOf, said, trailing, ...attrs }) {
  return el("button", { type: "button", className: "health-row", "data-warning": key, "aria-label": said, ...attrs }, [
    el("span", { className: "badge tone-serious", "aria-hidden": "true" }, [icon("exclaim")]),
    el("span", { className: "hr-text" }, [
      el("span", { className: "hr-name", text: name }),
      el("span", { className: "hr-label", text: label }),
      asOf ? el("span", { className: "hr-asof", text: asOf }) : null,
    ]),
    icon(trailing, "icon chev"),
  ]);
}

/** A warning that explains itself in a popover. */
function whyRow({ said, ...row }, lines) {
  const button = warningButton({ ...row, said: `${said}. Why?`, trailing: "info" });
  return el("li", {}, [wirePopover(button, row.name, () => lines.map((line) => el("p", { text: line })))]);
}

/** A warning that opens the PG&E window. */
function pgeRow(row) {
  const said = `${row.name}: ${row.label}${row.asOf ? `, ${row.asOf}` : ""}. Open Check against PG&E.`;
  return el("li", {}, [warningButton({ ...row, said, trailing: "chevron", "aria-haspopup": "dialog", onclick: openPgeWindow })]);
}

/** Focus the row with this data-warning, or else the card's first control, so that the focus never leaves the card. */
function refocus(box, key) {
  const target = (key && box.querySelector(`[data-warning="${CSS.escape(key)}"]`)) || box.querySelector("button, a[href]");
  target?.focus({ preventScroll: true });
}

/** The card with every warning, or one calm line. Without force it is drawn again only when the sensor warning changed. */
function renderWarnings(now, force = false) {
  const text = belowZeroText(now);
  const key = JSON.stringify(text);
  if (!force && key === warningsKey) return;
  warningsKey = key;
  const box = $("home-health");
  closePopoverIn(box);
  const focused = box.contains(document.activeElement) ? document.activeElement : null;
  const warnings = [];
  if (text) {
    const said = `Home use below zero: ${text.label}${text.asOf ? `, ${text.asOf}` : ""}`;
    warnings.push(whyRow({ key: "below-zero", name: "Home use below zero", said, ...text }, BELOW_ZERO_WHY));
  }
  if (CARD_PROBLEMS[now.card]) {
    const [label, help] = CARD_PROBLEMS[now.card];
    warnings.push(whyRow({ key: "card", name: "SD card", label, said: `SD card: ${label}` }, [help, CARD_SAFE]));
  }
  warnings.push(...homeRows(now.pge_check, serverNow()).map(pgeRow));
  renderHealth(box, now.state === "waiting" ? null : state.panels, { linkToPanels: true, onOpenPanel: openPanel, nowTs: serverNow(), warnings });
  if (focused) refocus(box, focused.dataset.warning);
}

function renderLifetime(now) {
  const life = $("lifetime");
  life.replaceChildren();
  if (!isNum(now.lifetime_production)) return;
  life.append(
    icon("sun"),
    el("span", { text: "System lifetime" }),
    el("strong", { text: `${fmtKwh(now.lifetime_production)} kWh` }),
    infoButton("System lifetime", () => [
      el("p", { text: "Everything your panels have made since they were installed, from the solar system's own counter." }),
      el("p", { text: `History counts only ${state.lifetimeSince ? `since ${state.lifetimeSince}` : "since this monitor was set up"}, so its Lifetime total is smaller.` }),
    ])
  );
}

/** The status line's text. While home use reads below zero the grid's direction is wrong too, so it names none. */
function statusHeadline(now, phase) {
  if (phase === "waiting") return "Waiting for the first reading";
  if (phase === "night") return "Panels resting for the night";
  if (phase === "cloudy") return "Panels resting";
  if (!now.has_consumption || belowZeroNow(now)) return "Panels are making power";
  return { exporting: "Making more than you use", importing: "Using solar and grid", idle: "Solar covers your home" }[now.grid_direction] || "Panels are making power";
}

const STATUS_LOOKS = {
  day: { icon: "sun", tone: "solar" },
  dusk: { icon: "sunset", tone: "solar" },
  night: { icon: "moon", tone: "night" },
  cloudy: { icon: "cloud", tone: "neutral" },
  offline: { icon: "wifiOff", tone: "serious" },
  waiting: { icon: "hourglass", tone: "neutral" },
};

function renderStatus(now) {
  const phase = scenePhase(now);
  const look = STATUS_LOOKS[phase];
  const text = el("div", { className: "status-text" });
  if (phase === "offline") {
    text.append(
      el("p", { className: "status-main", text: "No connection" }),
      el("p", { className: "status-sub", text: `${now.last_update ? `Since ${fmtSince(now.last_update, serverNow())}. ` : ""}The panels keep working.` })
    );
    if (now.message) text.append(el("p", { className: "status-sub", text: now.message }));
  } else {
    text.append(el("p", { className: "status-main", text: statusHeadline(now, phase) }));
  }
  const children = [el("span", { className: `status-icon look-${look.tone}`, "aria-hidden": "true" }, [icon(look.icon)]), text];
  if (now.liveTs) {
    const at = new Date(now.liveTs * 1000).toLocaleTimeString(LOCALE, { hour: "numeric", minute: "2-digit", second: "2-digit" });
    children.push(el("p", { className: "status-time", title: `Live numbers from ${at}, updated every few seconds` }, [el("span", { className: "live-dot", "aria-hidden": "true" }), "Live"]));
  } else if (now.last_update && phase !== "offline") {
    children.push(el("p", { className: "status-time" }, [icon("clock"), `Updated ${fmtTime(now.last_update)}`]));
  }
  $("status-line").replaceChildren(...children);
}

function drawToday() {
  const day = state.todayChart;
  if (!day || state.view !== "home") return;
  const keys = energySeries(day);
  const nowTs = serverNow();
  const cutoffTs = offlineCutoffTs();
  legend($("today-legend"), chartLegend(day, keys, { nowTs, cutoffTs, narrow: $("today-chart").clientWidth < NARROW_CHART_PX }));
  columnChart($("today-chart"), day.buckets, keys, {
    fixedMax: day.scale.max_kwh,
    nowTs,
    cutoffTs,
    tooltipExtra: energyTooltipRows,
    label: "Energy by hour today",
  });
}

export function redraw() {
  drawScene($("scene-holder"), $("readout"), shownNow(), state.panels);
  drawToday();
}
