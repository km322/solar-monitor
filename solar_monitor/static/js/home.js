/**
 * The Home view: status line, energy-flow scene, warnings (one card: sensor warning, the check against PG&E's
 * warnings while that check is on, and panel health), today's totals and chart, money, lifetime. The power
 * numbers (and what follows from them: the status line, the scene's flows and the sensor warning) also move with
 * live readings between refreshes (showLive), and go back to the 5-minute numbers when live readings stop
 * (live.js decides when a reading is too old to show).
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

/** Fetch and render Home. Only the first load shows as busy; later refreshes keep the last numbers on screen. */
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

/** /api/now states that have right-now numbers a live reading may replace. */
const CURRENT_STATES = new Set(["producing", "resting"]);
/** What a live reading replaces: the power numbers and what is worded from them. */
const LIVE_FIELDS = ["solar_kw", "home_kw", "grid_kw", "grid_direction", "state", "message", "home_below_zero"];

/**
 * /api/now with the live reading's power over it while that reading is fresh and the newer one (both times
 * are the PVS's own clock), so a refresh never puts older numbers back. liveTs is set when live numbers show.
 */
function shownNow() {
  const now = state.now;
  const live = freshReading();
  if (!now || !live || !CURRENT_STATES.has(now.state) || !(live.ts > (now.reading_ts || 0))) return now;
  const shown = { ...now, liveTs: live.ts };
  for (const key of LIVE_FIELDS) shown[key] = live[key];
  return shown;
}

/**
 * The live reading changed (live.js): a newer one arrived, or there is none to show any more. Redraw what
 * follows the power numbers, so the 5-minute numbers, their "Updated" time and the stored reading's warning
 * come back when live readings stop.
 */
export function showLive() {
  if (state.view !== "home" || !state.now) return;
  const shown = shownNow();
  renderWarnings(shown);
  renderStatus(shown);
  updateScene($("scene-holder"), $("readout"), shown, state.panels);
}

function render() {
  const { now, todayChart: day } = state;
  if (!now) return;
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
  if (day) renderEnergyTable($("today-table"), day, "Hour");
  renderLifetime(now);
}

const BELOW_ZERO_WHY = [
  "A home can't use less than nothing, so a sensor is reading wrong: usually a current sensor on the PVS reading backwards, often while the car charger runs.",
  "Home and Grid numbers here are off while it happens. PG&E's meter and your bill are not affected.",
];

/** kW with a true minus sign: below-zero readings are shown as read, never made positive. */
const signedKw = (value) => fmtKw(value).replace("-", "\u2212");

/** Whether home usage reads below zero right now: the live reading's flag, else the newest stored reading's. */
const belowZeroNow = (now) => (now.liveTs ? Boolean(now.home_below_zero) : Boolean(now.home_alert && now.home_alert.now));

/** The sensor warning's short text, or null: below zero right now, or in the past week's stored readings. */
function belowZeroText(now) {
  const alert = now.home_alert;
  if (belowZeroNow(now)) return { label: `${signedKw(now.home_kw)} kW right now`, asOf: "" };
  if (!alert) return null;
  const times = alert.count === 1 ? "Once" : `${alert.count} times`;
  const period = alert.days === 7 ? "this week" : `in ${alert.days} days`;
  return { label: `${times} ${period}, lowest ${signedKw(alert.lowest_kw)} kW`, asOf: `last ${fmtRecent(alert.last_ts, serverNow())}` };
}

/** What Home says while an ESP32's SD card is not getting the readings, by /api/now's card: the row's label and what to do. */
const CARD_PROBLEMS = {
  missing: ["No card found", "Push the card all the way in. If it is in, check the wires of the card reader."],
  format: ["Can't be read", "Format the card as FAT32 on a computer. That deletes everything on it."],
  full: ["Full", "Copy the card's files to a computer, then delete the old ones from the card."],
  failing: ["Not saving", "Check the wires of the card reader, or try another card."],
};
const CARD_SAFE = "The board keeps saving your readings in its own memory. Once the card works, it gets what it missed.";

let warningsKey = null;

/**
 * A warning row's button: badge, name, label and time (when there is one), then the trailing icon. key goes in
 * data-warning, so a redraw can find the same row again; said is its spoken label; attrs are added as given.
 */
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

/** A warning row that explains itself when it is tapped. */
function whyRow({ said, ...row }, lines) {
  const button = warningButton({ ...row, said: `${said}. Why?`, trailing: "info" });
  return el("li", {}, [wirePopover(button, row.name, () => lines.map((line) => el("p", { text: line })))]);
}

/** A row for one of the check against PG&E's warnings (pge-warnings.js homeRows); it opens the PG&E window. */
function pgeRow(row) {
  const said = `${row.name}: ${row.label}${row.asOf ? `, ${row.asOf}` : ""}. Open Check against PG&E.`;
  return el("li", {}, [warningButton({ ...row, said, trailing: "chevron", "aria-haspopup": "dialog", onclick: () => openPgeWindow() })]);
}

/** After the card is redrawn, put focus on the row with the same data-warning, else on its first control, never the page. */
function refocus(box, key) {
  const target = (key && box.querySelector(`[data-warning="${CSS.escape(key)}"]`)) || box.querySelector("button, a[href]");
  if (target) target.focus({ preventScroll: true });
}

/**
 * The one warnings card under the picture: the sensor and SD card warnings (tap for why), the check against PG&E's warnings
 * (tap to open its window; only while that check is on) and panel problems, or one calm panel line. Live
 * readings redraw it only when the sensor warning's text changes (force: always). Focus on the card stays on it.
 */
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

/** The status line's headline. While home usage reads below zero the grid's direction is wrong too, so none is named. */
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
  const cutoff = offlineCutoffTs();
  legend($("today-legend"), chartLegend(day, keys, { nowTs, cutoffTs: cutoff, narrow: $("today-chart").clientWidth < NARROW_CHART_PX }));
  columnChart($("today-chart"), day.buckets, keys, {
    fixedMax: day.scale && day.scale.max_kwh,
    nowTs,
    cutoffTs: cutoff,
    tooltipExtra: energyTooltipRows,
    label: "Energy by hour today",
  });
}

/** Re-fit the scene and today's chart to a new window size. */
export function redraw() {
  drawScene($("scene-holder"), $("readout"), shownNow(), state.panels);
  drawToday();
}
