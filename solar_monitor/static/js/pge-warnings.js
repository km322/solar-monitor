/**
 * The check against PG&E's warnings, in one place for the "Check against PG&E" window and Home's warnings
 * card: when each one applies and its words. No DOM, so it also runs outside a browser (tests/js).
 */

import { fmtRecent, fmtWhen, isNum, plural } from "./format.js";

/**
 * Problems with the PG&E sign-in or the last pull, in the window's order. Each has a key, the window's
 * title, text and note (or null), and Home's short label and asOf (or null). The check can't run at all
 * while status.problem is set; that one has no Home label, because Home leaves the check out then.
 */
export function statusWarnings(status, nowTs) {
  const list = [];
  if (status.problem) {
    list.push({ key: "pge-problem", title: "The PG&E check can't run yet", text: status.problem, note: null, label: null, asOf: null });
  }
  const error = status.last_error && status.last_error !== status.problem ? status.last_error : null;
  if (status.auth_failed) {
    list.push({
      key: "pge-sign-in",
      title: "PG&E didn't accept the sign-in",
      text: error || "Check PGE_USERNAME and PGE_PASSWORD in .env, then restart the service.",
      note: "The daily check is paused until a pull from here works or the service is restarted.",
      label: "Sign-in not accepted",
      asOf: null,
    });
  } else if (error) {
    const tried = isNum(status.last_attempt);
    list.push({
      key: "pge-pull",
      title: "The last pull from PG&E didn't work",
      text: error,
      note: tried ? `Tried ${fmtWhen(status.last_attempt, nowTs)}.` : null,
      label: "Last pull didn't work",
      asOf: tried ? `tried ${fmtRecent(status.last_attempt, nowTs)}` : null,
    });
  }
  if (status.needs_code && !status.auth_failed) {
    list.push({
      key: "pge-code",
      title: "The daily check needs a sign-in code",
      text: "Press Pull from PG&E now, then enter the code PG&E sends you.",
      note: null,
      label: "Needs a sign-in code",
      asOf: null,
    });
  }
  return list;
}

/**
 * Home's rows for the check against PG&E (/api/now's pge_check), each {key, name, label, asOf}: the hours
 * that don't match first, then the sign-in and pull warnings. None when the check is off or can't run.
 */
export function homeRows(check, nowTs) {
  if (!check) return [];
  const rows = [];
  const flagged = check.flagged || 0;
  if (flagged > 0) {
    const period = check.days === 7 ? "this week" : `in ${check.days} days`;
    rows.push({
      key: "pge-mismatch",
      name: "Doesn't match PG&E",
      label: `${flagged} ${plural(flagged, "hour", "hours")} ${period}`,
      asOf: isNum(check.last_ts) ? `last ${fmtRecent(check.last_ts, nowTs)}` : null,
    });
  }
  for (const warning of statusWarnings(check.status || {}, nowTs)) {
    if (warning.label) rows.push({ key: warning.key, name: "PG&E check", label: warning.label, asOf: warning.asOf });
  }
  return rows;
}
