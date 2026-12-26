/** The warnings of the check against PG&E, for its window and for Home's warnings card: when each applies, and its words. */

import { fmtRecent, fmtWhen, isNum, plural } from "./format.js";

/**
 * What is wrong with the PG&E sign-in or the last pull. The window shows title, text and note; Home shows label and asOf,
 * and leaves out a warning without a label.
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

/** Home's rows for /api/now's pge_check, which is null while the check is off or can't run. */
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
