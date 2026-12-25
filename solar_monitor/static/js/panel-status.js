/** Panel status vocabulary, peer checks, the health card, and the panel icon and color ramp. */

import { el, icon, setChildren, svgEl, uid } from "./dom.js";
import { fmtKwh, fmtSince, fmtWatts, isNum, median, plural } from "./format.js";

export const STATUS = {
  green: { label: "Normal", icon: "check", tone: "good", long: "Working normally." },
  grey: { label: "Paused", icon: "dash", tone: "neutral", long: "Not producing or not reporting for now. This is usually normal; allow 48 hours." },
  orange: { label: "No signal", icon: "exclaim", tone: "serious", long: "Has stopped talking to the solar system." },
  red: { label: "Not producing", icon: "cross", tone: "critical", long: "Has stopped making power." },
  resting: { label: "Resting", icon: "moon", tone: "neutral", long: "Resting until the sun is up." },
  waking: { label: "Waking up", icon: "sunrise", tone: "neutral", long: "Waking up with the sun." },
  unknown: { label: "No recent data", icon: "question", tone: "neutral", long: "No recent reading from the solar system." },
};
export const STATUS_ORDER = ["red", "orange", "grey", "unknown", "waking", "resting", "green"];
export const PROBLEM_STATUSES = new Set(["red", "orange", "grey"]);
export const FLAGS = {
  zero: { label: "Made nothing today", short: "Made nothing", icon: "down", tone: "serious" },
  low: { label: "Low today", short: "Low", icon: "down", tone: "serious" },
  nodata: { label: "No data today", short: "No data", icon: "question", tone: "serious" },
};
const TONE_RANK = { critical: 0, serious: 1, neutral: 2, good: 3 };
/** Peers must typically reach this much (kWh today, W now) before a panel can be called low. */
const PEER_MIN = { today: 0.2, power: 30 };
/** A panel below this share of its peers' typical value is "low". */
const LOW_PANEL_SHARE = 0.5;
/** Today's energy at or below this (kWh) counts as "made nothing". */
const ZERO_KWH = 0.001;

export function badge(name, size = "") {
  const info = STATUS[name] || FLAGS[name] || STATUS.unknown;
  return el("span", { className: `badge tone-${info.tone} ${size}`.trim(), "aria-hidden": "true" }, [icon(info.icon)]);
}

/** A panel's value for the chosen metric; null means "we don't know" (never shown as 0). */
function panelValue(panel, metric) {
  if (metric === "today") return isNum(panel.today_kwh) ? panel.today_kwh : null;
  if (panel.status === "orange" || panel.status === "unknown") return null;
  return isNum(panel.power_w) ? panel.power_w : null;
}

/**
 * Median value of the panels that are not already flagged by the API, for peer comparison.
 * Panels whose live status is unknown (logger offline) still count with their last values.
 */
export function peerTypical(data, metric) {
  const values = data.panels
    .filter((p) => !PROBLEM_STATUSES.has(p.status))
    .map((p) => panelValue(p, metric))
    .filter((v) => v !== null);
  return median(values);
}

/**
 * Client-side peer check: a panel far below its peers (or with no data while its
 * peers produced) is worth a look even when the API calls it normal, resting, or
 * unknown (offline: the comparison then uses the last numbers the logger saw).
 */
export function panelFlag(panel, metric, typical) {
  if (PROBLEM_STATUSES.has(panel.status)) return null;
  if (!(typical >= PEER_MIN[metric])) return null;
  const value = panelValue(panel, metric);
  if (value === null) return metric === "today" ? "nodata" : null;
  if (value <= (metric === "today" ? ZERO_KWH : 0)) return "zero";
  return value < typical * LOW_PANEL_SHARE ? "low" : null;
}

export function panelIssues(data) {
  const typical = peerTypical(data, "today");
  const issues = [];
  for (const panel of data.panels) {
    if (PROBLEM_STATUSES.has(panel.status)) {
      issues.push({ panel, key: panel.status, ...STATUS[panel.status] });
    } else {
      const flag = panelFlag(panel, "today", typical);
      if (flag) issues.push({ panel, key: flag, ...FLAGS[flag] });
    }
  }
  issues.sort((a, b) => TONE_RANK[a.tone] - TONE_RANK[b.tone] || a.panel.number - b.panel.number);
  return issues;
}

/** The flag a panel tile shows: the metric's own peer check, else today's (so a ring never vanishes on toggle). */
function tileFlag(data, panel, metric) {
  const own = panelFlag(panel, metric, peerTypical(data, metric));
  if (own || metric === "today") return own;
  return panelFlag(panel, "today", peerTypical(data, "today"));
}

/** "5:20 PM" when the panel numbers are from before the logger lost contact, else null. */
export function panelsAsOf(data, nowTs) {
  if (!data || data.state !== "offline") return null;
  const ts = data.last_site_update || data.updated;
  return isNum(ts) ? fmtSince(ts, nowTs) : null;
}

const GROUP_ORDER = ["green", "resting", "waking", "grey", "unknown"];
const GROUP_WORDS = { green: "working normally", resting: "resting", waking: "waking up", grey: "paused", unknown: "with no recent data" };

/** The health card's head when nothing needs a look. */
function calmLook(groups, n) {
  const paused = groups.find(([status]) => status === "grey");
  const only = groups.length === 1 ? groups[0][0] : null;
  if (paused) return { icon: "dash", tone: "neutral", text: `${paused[1]} ${plural(paused[1], "panel", "panels")} paused` };
  if (only === "resting") return { icon: "moon", tone: "night", text: `All ${n} panels resting` };
  if (only === "waking") return { icon: "sunrise", tone: "neutral", text: "Panels waking up" };
  return { icon: "check", tone: "good", text: `All ${n} panels working` };
}

/**
 * The one place for warnings: a card listing what needs a look (the caller's warnings first, then panel problems),
 * or one calm line when nothing does. warnings: ready-made <li> rows from the caller (Home's sensor warning and
 * the check against PG&E's). linkToPanels: the calm line links to the Panels view. onOpenPanel(panel): a panel row
 * was chosen. A panel row's button carries data-warning "panel-" and the serial, so a redraw can find it again.
 */
export function renderHealth(container, data, { linkToPanels, onOpenPanel, nowTs, warnings = [] }) {
  const panels = data && data.panels && data.panels.length ? data.panels : null;
  if (!panels && !warnings.length) {
    container.hidden = true;
    container.replaceChildren();
    return;
  }
  container.hidden = false;
  const headIcon = (name) => el("span", { className: "health-icon" }, [icon(name)]);
  const urgent = panels ? panelIssues(data).filter((issue) => issue.tone === "critical" || issue.tone === "serious") : [];
  const listed = new Set(urgent.map((issue) => issue.panel.sn));
  const rest = panels ? panels.filter((p) => !listed.has(p.sn)) : [];
  const groups = GROUP_ORDER.map((s) => [s, rest.filter((p) => p.status === s).length]).filter(([, count]) => count > 0);
  const foot = () => el("p", { className: "health-foot" }, groups.map(([status, count]) => el("span", { className: "health-group" }, [badge(status, "badge-sm"), `${count} ${GROUP_WORDS[status]}`])));
  const asOf = panels ? panelsAsOf(data, nowTs) : null;
  const panelRow = (issue) => {
    const label = asOf ? `${issue.label}, as of ${asOf}` : issue.label;
    return el("li", {}, [
      el(
        "button",
        {
          type: "button",
          className: "health-row",
          "data-warning": `panel-${issue.panel.sn}`,
          "aria-label": `Panel ${issue.panel.number}: ${label}. Open details.`,
          onclick: () => onOpenPanel(issue.panel),
        },
        [
          badge(issue.key),
          el("span", { className: "hr-text" }, [
            el("span", { className: "hr-name", text: `Panel ${issue.panel.number}` }),
            el("span", { className: "hr-label", text: issue.label }),
            asOf ? el("span", { className: "hr-asof", text: `as of ${asOf}` }) : null,
          ]),
          icon("chevron", "icon chev"),
        ]
      ),
    ]);
  };
  const list = (issues) => el("ul", { className: "health-list" }, [...warnings, ...issues.map(panelRow)]);

  if (data && data.state === "offline" && !warnings.length) {
    container.className = `health health-${urgent.length ? urgent[0].tone : "neutral"}`;
    setChildren(container, [
      el("div", { className: "health-head" }, [headIcon("question"), el("p", { className: "health-title", text: "Panel status unknown" })]),
      urgent.length ? list(urgent) : null,
      urgent.length && groups.length ? foot() : null,
    ]);
    return;
  }

  if (!urgent.length && !warnings.length) {
    const look = calmLook(groups, panels.length);
    const head = [headIcon(look.icon), el("p", { className: "health-title", text: look.text })];
    container.className = `health health-${look.tone}`;
    setChildren(container, [
      linkToPanels ? el("a", { className: "health-head health-link", href: "#panels" }, [...head, icon("chevron", "icon chev")]) : el("div", { className: "health-head" }, head),
      groups.some(([status]) => status === "grey") ? foot() : null,
    ]);
    return;
  }
  const count = urgent.length + warnings.length;
  const worst = urgent.length && urgent[0].tone === "critical" ? "critical" : "serious";
  const title = warnings.length ? `${count} ${plural(count, "thing needs", "things need")} a look` : `${count} ${plural(count, "panel needs", "panels need")} a look`;
  container.className = `health health-${worst}`;
  setChildren(container, [
    el("div", { className: "health-head" }, [headIcon(worst === "critical" ? "cross" : "exclaim"), el("p", { className: "health-title", text: title })]),
    list(urgent),
    groups.length ? foot() : null,
  ]);
}

export const RAMP = ["#8f4a18", "#b35d1e", "#d77826", "#f39b3b", "#ffc56e"];

function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** Output intensity on a dark roof in both color modes: brighter always means more. */
function rampColor(t) {
  const x = Math.max(0, Math.min(1, t)) * (RAMP.length - 1);
  const i = Math.min(RAMP.length - 2, Math.floor(x));
  const a = hexToRgb(RAMP[i]);
  const b = hexToRgb(RAMP[i + 1]);
  const f = x - i;
  return `rgb(${a.map((v, k) => Math.round(v + (b[k] - v) * f)).join(",")})`;
}

/** A solar panel icon: face with a cell grid. kind: "lit" (fill = ramp), "zero" (slate) or "nodata" (hatched). */
export function panelIcon(kind, fill) {
  const node = svgEl("svg", { viewBox: "0 0 60 84", preserveAspectRatio: "none", class: "panel-icon", "data-kind": kind, "aria-hidden": "true", focusable: "false" });
  if (kind === "nodata") {
    const id = uid("pih");
    const pattern = svgEl("pattern", { id, width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
    pattern.append(svgEl("rect", { width: 8, height: 8, class: "pi-hatch-bg" }), svgEl("line", { x1: 2, y1: 0, x2: 2, y2: 8, class: "pi-hatch-line" }));
    node.append(svgEl("defs", {}, [pattern]), svgEl("rect", { x: 2, y: 2, width: 56, height: 80, rx: 6, style: `fill:url(#${id})` }));
  } else {
    node.append(svgEl("rect", { x: 2, y: 2, width: 56, height: 80, rx: 6, class: `pi-${kind}`, style: kind === "lit" ? `fill:${fill}` : null }));
  }
  node.append(svgEl("path", { class: "pi-cells", d: "M20.7 3V81M39.3 3V81M3 18H57M3 34H57M3 50H57M3 66H57" }));
  if (kind === "lit") node.append(svgEl("path", { class: "pi-glare", d: "M7 7H25L7 33Z" }));
  node.append(svgEl("rect", { x: 2, y: 2, width: 56, height: 80, rx: 6, class: "pi-frame" }));
  return node;
}

/** The value that lights a panel fully: the API's fixed maximum, stretched only if a panel exceeds it. */
export function panelFullScale(data, metric) {
  const values = data.panels.map((p) => panelValue(p, metric) || 0);
  const fixed = data.scale ? (metric === "today" ? data.scale.today_kwh_max : data.scale.power_w_max) : null;
  return Math.max(isNum(fixed) ? fixed : 0, ...values, metric === "today" ? 0.01 : 1);
}

/** The icon look for a panel: [kind, fill] for panelIcon. */
export function panelFace(panel, metric, fullScale) {
  const value = panelValue(panel, metric);
  if (value === null) return ["nodata", null];
  if (value <= 0) return ["zero", null];
  return ["lit", rampColor(value / fullScale)];
}

/** A known panel value as a number and unit: kWh for today, W or kW for power. */
export function panelMetricText(value, metric) {
  if (metric === "today") return { num: fmtKwh(value), unit: "kWh" };
  const watts = fmtWatts(value);
  return { num: watts.value, unit: watts.unit };
}

/**
 * What a panel shows and says for its value alone, without its status. when: the end of the label ("now"); text: the
 * value as {num, unit}, null when it is not known.
 */
export function valueLook(panel, metric, fullScale, when) {
  const value = panelValue(panel, metric);
  const [kind, fill] = panelFace(panel, metric, fullScale);
  const text = value === null ? null : panelMetricText(value, metric);
  const label = text === null ? "no reading" : `${text.num} ${metric === "today" ? "kilowatt hours" : text.unit === "kW" ? "kilowatts" : "watts"} ${when}`;
  return { kind, fill, text, ring: "", label };
}

/**
 * What a tile shows and says for a panel: its value (see valueLook), ring, badge and note. The badge agrees with the
 * ring and the health card: a peer flag replaces a calm status icon. note: the problem in a word or two, else null.
 */
export function panelLook(data, panel, metric, fullScale, asOf) {
  const info = STATUS[panel.status] || STATUS.unknown;
  const flag = tileFlag(data, panel, metric);
  const problem = PROBLEM_STATUSES.has(panel.status);
  const badgeKey = problem || !flag ? panel.status : flag;
  const look = valueLook(panel, metric, fullScale, metric === "today" ? "today" : "now");
  return {
    ...look,
    ring: info.tone === "critical" || info.tone === "serious" ? ` alert-${info.tone}` : flag ? " alert-serious" : "",
    badge: badge(badgeKey, badgeKey === "green" || badgeKey === "resting" ? "badge-sm" : ""),
    note: problem ? info.label : flag ? FLAGS[flag].short : null,
    noteTone: problem ? info.tone : flag ? FLAGS[flag].tone : null,
    isLow: look.text !== null && (flag === "low" || flag === "zero"),
    label: `${info.label}${flag ? `, ${FLAGS[flag].label.toLowerCase()}` : ""}. ${look.label}${asOf ? `, as of ${asOf}` : ""}.`,
  };
}
