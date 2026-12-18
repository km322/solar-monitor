/**
 * Run by tests/test_pge.py with JavaScriptCore (jsc -m) in Los Angeles time: the check against PG&E's
 * warnings, as Home's warnings card lists them and as the "Check against PG&E" window words them.
 */

import { homeRows, statusWarnings } from "../../solar_monitor/static/js/pge-warnings.js";

const failures = [];
function same(actual, expected, what) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) failures.push(`${what}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}

/** Dec 18, 2026 at noon in Los Angeles, and two moments before it. */
const NOW = Date.UTC(2026, 11, 18, 20) / 1000;
const YESTERDAY_5_AM = Date.UTC(2026, 11, 17, 13) / 1000;
const TODAY_9_AM = Date.UTC(2026, 11, 18, 17) / 1000;

const CLEAN = { last_sync: TODAY_9_AM, last_attempt: TODAY_9_AM, last_error: null, needs_code: false, auth_failed: false };
const check = (fields = {}, status = {}) => ({ days: 7, flagged: 0, last_ts: null, ...fields, status: { ...CLEAN, ...status } });
const row = (key, label, asOf = null) => ({ key, name: "PG&E check", label, asOf });
const mismatch = (label, asOf) => ({ key: "pge-mismatch", name: "Doesn't match PG&E", label, asOf });

same(homeRows(null, NOW), [], "check off");
same(homeRows(undefined, NOW), [], "older answer without pge_check");
same(homeRows(check(), NOW), [], "all clean");
same(homeRows({ days: 7, flagged: 0, last_ts: null }, NOW), [], "no status");

same(homeRows(check({ flagged: 3, last_ts: YESTERDAY_5_AM }), NOW), [mismatch("3 hours this week", "last yesterday at 5:00 AM")], "hours off");
same(homeRows(check({ flagged: 1, last_ts: TODAY_9_AM }), NOW), [mismatch("1 hour this week", "last today at 9:00 AM")], "one hour off");
same(homeRows(check({ days: 10, flagged: 2, last_ts: YESTERDAY_5_AM }), NOW), [mismatch("2 hours in 10 days", "last yesterday at 5:00 AM")], "other period");
same(homeRows(check({ flagged: 2 }), NOW), [mismatch("2 hours this week", null)], "no time for the newest");

same(homeRows(check({}, { auth_failed: true }), NOW), [row("pge-sign-in", "Sign-in not accepted")], "sign-in rejected");
same(homeRows(check({}, { last_error: "PG&E is down." }), NOW), [row("pge-pull", "Last pull didn't work", "tried today at 9:00 AM")], "pull failed");
same(homeRows(check({}, { last_error: "PG&E is down.", last_attempt: null }), NOW), [row("pge-pull", "Last pull didn't work")], "pull failed, no time");
same(homeRows(check({}, { needs_code: true }), NOW), [row("pge-code", "Needs a sign-in code")], "needs a code");
same(
  homeRows(check({}, { auth_failed: true, last_error: "PG&E did not accept the password.", needs_code: true }), NOW),
  [row("pge-sign-in", "Sign-in not accepted")],
  "a rejected sign-in stands for the failed pull and the code"
);
same(
  homeRows(check({ flagged: 2, last_ts: YESTERDAY_5_AM }, { last_error: "PG&E is down.", last_attempt: YESTERDAY_5_AM, needs_code: true }), NOW),
  [mismatch("2 hours this week", "last yesterday at 5:00 AM"), row("pge-pull", "Last pull didn't work", "tried yesterday at 5:00 AM"), row("pge-code", "Needs a sign-in code")],
  "hours off first, then the window's order"
);
same(homeRows(check({}, { problem: "Install opower." }), NOW), [], "a problem is never a Home row");

const words = (status) => statusWarnings(status, NOW).map(({ key, title, text, note }) => ({ key, title, text, note }));
same(words({}), [], "window: nothing wrong");
same(
  words({ problem: "Install opower.", last_error: "Install opower." }),
  [{ key: "pge-problem", title: "The PG&E check can't run yet", text: "Install opower.", note: null }],
  "window: problem"
);
same(
  words({ problem: "Install opower.", last_error: "PG&E is down.", last_attempt: TODAY_9_AM }),
  [
    { key: "pge-problem", title: "The PG&E check can't run yet", text: "Install opower.", note: null },
    { key: "pge-pull", title: "The last pull from PG&E didn't work", text: "PG&E is down.", note: "Tried today at 9:00 AM." },
  ],
  "window: problem and another error"
);
same(
  words({ auth_failed: true }),
  [
    {
      key: "pge-sign-in",
      title: "PG&E didn't accept the sign-in",
      text: "Check PGE_USERNAME and PGE_PASSWORD in .env, then restart the service.",
      note: "The daily check is paused until a pull from here works or the service is restarted.",
    },
  ],
  "window: sign-in rejected"
);
same(words({ auth_failed: true, last_error: "Wrong password.", needs_code: true })[0].text, "Wrong password.", "window: rejected, with the error");
same(words({ auth_failed: true, last_error: "Wrong password.", needs_code: true }).length, 1, "window: rejected stands alone");
same(
  words({ last_error: "PG&E is down.", last_attempt: YESTERDAY_5_AM }),
  [{ key: "pge-pull", title: "The last pull from PG&E didn't work", text: "PG&E is down.", note: "Tried Dec 17 at 5:00 AM." }],
  "window: pull failed"
);
same(words({ last_error: "PG&E is down." })[0].note, null, "window: pull failed, no time");
same(
  words({ needs_code: true }),
  [{ key: "pge-code", title: "The daily check needs a sign-in code", text: "Press Pull from PG&E now, then enter the code PG&E sends you.", note: null }],
  "window: needs a code"
);

if (failures.length) {
  print(failures.join("\n"));
  throw new Error(`${failures.length} PG&E warning check(s) failed`);
}
print("ok");
