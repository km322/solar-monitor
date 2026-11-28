/** The Home view: status line, energy-flow scene, panel health, today's totals and chart, money, lifetime. */

import { chartLegend, columnChart, energySeries, legend, NARROW_CHART_PX } from "./charts.js";
import { $, el, icon } from "./dom.js";
import { fmtKwh, fmtSince, fmtTime, isNum } from "./format.js";
import { energyTooltipRows, renderEnergyTable, renderTotals, scaleInfo, totalsDefinitions } from "./energy.js";
import { showHistoryDay } from "./history.js";
import { renderMoney } from "./money.js";
import { openPanel } from "./panel-dialog.js";
import { renderHealth } from "./panel-status.js";
import { drawScene, scenePhase } from "./scene.js";
import { getJSON, offlineCutoffTs, serverNow, state } from "./state.js";
import { infoButton, scalePill, setBanner, setSiteName } from "./ui.js";

/** Fetch and render Home. Only the first load shows as busy; later refreshes keep the last numbers on screen. */
export async function load() {
  const view = $("view-home");
  if (!state.todayChart) view.setAttribute("aria-busy", "true");
  try {
    const [now, day, panels] = await Promise.all([
      getJSON("/api/now"),
      getJSON("/api/history?range=day"),
      getJSON("/api/panels").catch((error) => {
        console.warn(error);
        return null;
      }),
    ]);
    Object.assign(state, { now, todayChart: day, panels: panels || state.panels });
    setBanner("");
    render();
  } finally {
    view.removeAttribute("aria-busy");
  }
}

function render() {
  const { now, todayChart: day } = state;
  if (!now) return;
  setSiteName(now);
  renderStatus(now);
  drawScene($("scene-holder"), $("readout"), now, state.panels);
  renderHealth($("home-health"), now.state === "waiting" ? null : state.panels, { linkToPanels: true, onOpenPanel: openPanel, nowTs: serverNow() });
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

function statusHeadline(now, phase) {
  if (phase === "waiting") return "Waiting for the first reading";
  if (phase === "night") return "Panels resting for the night";
  if (phase === "cloudy") return "Panels resting";
  if (!now.has_consumption) return "Panels are making power";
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
  if (now.last_update && phase !== "offline") children.push(el("p", { className: "status-time" }, [icon("clock"), `Updated ${fmtTime(now.last_update)}`]));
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
  drawScene($("scene-holder"), $("readout"), state.now, state.panels);
  drawToday();
}
