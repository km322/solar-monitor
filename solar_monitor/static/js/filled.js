/**
 * The part of a chart value that is estimated from PG&E's hourly meter data: when the logger lost contact
 * and PG&E's hours covered the gap, the server shares the gap's energy over those hours and sends that part
 * per series as bucket.filled (kWh, or dollars in money mode), already counted in the bucket's own values.
 * No DOM, so the checks in tests/js can import it.
 */

import { isNum } from "./format.js";

/** A share at least this close to 1 counts as the whole value (float and cent rounding). */
const WHOLE_SHARE = 0.999;
/** Filled parts thinner than this many pixels are not drawn, as with bars. */
const MIN_PX = 0.5;

/**
 * The share (0 to 1) of bucket[key] that is filled: |filled| / (|filled| + |the rest|), so it also works
 * for values below zero and for a filled part whose sign differs from the rest. 0 when nothing is filled.
 */
export function filledShare(bucket, key) {
  const filled = bucket && bucket.filled ? bucket.filled[key] : null;
  const value = bucket ? bucket[key] : null;
  if (!isNum(filled) || !isNum(value) || filled === 0) return 0;
  const share = Math.abs(filled) / (Math.abs(filled) + Math.abs(value - filled));
  return Math.max(0, Math.min(1, share));
}

/**
 * How much of a bucket is filled, judged by the series a chart draws (keys): "whole" when every value
 * that is not zero is all filled, "part" when some of it is, null when none is. A bucket whose drawn
 * values have no filled part but another series does (the phone's month chart draws only solar) is "part".
 */
export function filledKind(bucket, keys) {
  const shares = keys.filter((k) => isNum(bucket[k]) && bucket[k] !== 0).map((k) => filledShare(bucket, k));
  if (shares.some((s) => s > 0)) return shares.every((s) => s >= WHOLE_SHARE) ? "whole" : "part";
  const others = Object.keys((bucket && bucket.filled) || {});
  return others.some((k) => filledShare(bucket, k) > 0) ? "part" : null;
}

/**
 * Whether any bucket has a filled part that is not zero, in bucket[field]: "filled" for energy, "money_filled"
 * for dollars. Info popovers explain the PG&E colors only then.
 */
export const hasFilled = (buckets, field = "filled") =>
  buckets.some((b) => b && b[field] && Object.values(b[field]).some((v) => isNum(v) && v !== 0));

/**
 * Where a bar from the zero line (baseY) to its data end (end) splits into its logged part, next to the
 * zero line, and its filled part, at the data end. null: the filled part is too thin to draw.
 * { whole: true }: the whole bar is filled. Otherwise { whole: false, cut }: the y of the line between
 * the parts, on a whole pixel when both parts stay at least MIN_PX thick there, so they meet without a seam.
 */
export function filledSplit(baseY, end, share) {
  const height = Math.abs(baseY - end);
  const px = share * height;
  if (!(px >= MIN_PX)) return null;
  if (height - px < MIN_PX) return { whole: true };
  const exact = end < baseY ? end + px : end - px;
  const rounded = Math.round(exact);
  const keepsBoth = Math.abs(end - rounded) >= MIN_PX && Math.abs(baseY - rounded) >= MIN_PX;
  return { whole: false, cut: keepsBoth ? rounded : exact };
}

/** The words a data table adds to a row's title: "from PG&E", "partly from PG&E", or null. */
export function filledTag(bucket, keys) {
  const kind = filledKind(bucket, keys);
  if (kind === "whole") return "from PG&E";
  return kind === "part" ? "partly from PG&E" : null;
}
