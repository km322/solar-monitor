/** Pure text formatting: numbers, money, times and dates. No imports, no state. */

export const LOCALE = "en-US";

export const isNum = (value) => typeof value === "number" && Number.isFinite(value);

export function fmtKw(value) {
  if (!isNum(value)) return "--";
  if (value === 0) return "0";
  return Math.abs(value) < 1 ? value.toFixed(2) : value.toFixed(1);
}

export function fmtKwh(value) {
  if (!isNum(value)) return "--";
  const abs = Math.abs(value);
  if (abs >= 1000) return Math.round(value).toLocaleString(LOCALE);
  if (value === 0) return "0";
  return value.toFixed(abs < 10 ? 2 : 1);
}

export function fmtWatts(watts) {
  if (!isNum(watts)) return { value: "--", unit: "" };
  if (watts >= 1000) return { value: (watts / 1000).toFixed(2), unit: "kW" };
  return { value: Math.round(watts).toLocaleString(LOCALE), unit: "W" };
}

export function fmtMoney(value, currency = "USD") {
  if (!isNum(value)) return "--";
  return new Intl.NumberFormat(LOCALE, { style: "currency", currency }).format(value);
}

export const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "numeric", minute: "2-digit" });
export const fmtHourTs = (ts) => new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "numeric" });

const fmtShortDay = (date) => date.toLocaleDateString(LOCALE, { month: "short", day: "numeric" });

/** "Friday, Nov 20". */
export const fmtLongDay = (date) => date.toLocaleDateString(LOCALE, { weekday: "long", month: "short", day: "numeric" });

const isSameDay = (ts, nowTs) => new Date(ts * 1000).toDateString() === new Date(nowTs * 1000).toDateString();

/** "today at 10:08 AM", or "Nov 26 at 10:08 AM" when ts is not on nowTs's day. */
export function fmtWhen(ts, nowTs) {
  if (isSameDay(ts, nowTs)) return `today at ${fmtTime(ts)}`;
  return `${fmtShortDay(new Date(ts * 1000))} at ${fmtTime(ts)}`;
}

/**
 * "today at 5:40 AM", "yesterday at 5:40 AM", or "Tue, Dec 9 at 5:40 AM": for times in the past week or so,
 * where a weekday alone could also be today's.
 */
export function fmtRecent(ts, nowTs) {
  if (isSameDay(ts, nowTs)) return `today at ${fmtTime(ts)}`;
  const yesterday = new Date(nowTs * 1000);
  yesterday.setDate(yesterday.getDate() - 1);
  if (isSameDay(ts, yesterday.getTime() / 1000)) return `yesterday at ${fmtTime(ts)}`;
  return `${new Date(ts * 1000).toLocaleDateString(LOCALE, { weekday: "short", month: "short", day: "numeric" })} at ${fmtTime(ts)}`;
}

/** "10:08 AM" on nowTs's day, "Nov 26, 10:08 AM" otherwise. */
export function fmtSince(ts, nowTs) {
  if (isSameDay(ts, nowTs)) return fmtTime(ts);
  return `${fmtShortDay(new Date(ts * 1000))}, ${fmtTime(ts)}`;
}

export function median(list) {
  if (!list.length) return 0;
  const sorted = [...list].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export function plural(n, one, many) {
  return n === 1 ? one : many;
}

export function localHour(ts) {
  return new Date(ts * 1000).getHours();
}

/** Minutes since local midnight for a timestamp. */
export function minutesOfDay(ts) {
  const date = new Date(ts * 1000);
  return date.getHours() * 60 + date.getMinutes();
}

/** "16:00" to 960. */
export function toMinutes(hhmm) {
  const [h, m] = String(hhmm).split(":").map(Number);
  return h * 60 + (m || 0);
}

export function minutesLabel(minutes) {
  const h = Math.floor(minutes / 60) % 24;
  return `${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`;
}

/** "4-9 PM" (or "10 AM-2 PM" when the halves differ); joiner " to " gives "4 to 9 PM". */
export function hourRange(startMin, endMin, joiner = "-") {
  const a = minutesLabel(startMin);
  const b = minutesLabel(endMin);
  return `${a.slice(-2) === b.slice(-2) ? a.slice(0, -3) : a}${joiner}${b}`;
}

/** "2026-11-20" in the browser's local time. */
export const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** A "2026-11-20" date at local noon, so no time zone shift can move it to another day. */
export const parseLocalDate = (iso) => new Date(`${iso}T12:00:00`);

export const midDate = (bucket) => new Date(((bucket.start + bucket.end) / 2) * 1000);

/** The words for a history range: its bars ("piece") and the span it compares ("period"). */
export const RANGE_WORDS = {
  day: { piece: "hour", period: "day" },
  week: { piece: "day", period: "week" },
  month: { piece: "day", period: "month" },
  year: { piece: "month", period: "year" },
  lifetime: { piece: "year", period: "year" },
};
