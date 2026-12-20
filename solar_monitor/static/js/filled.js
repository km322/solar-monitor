/**
 * The part of a chart value that is estimated from PG&E's hourly meter data: when the logger lost contact
 * and PG&E's hours covered the gap, the server shares the gap's energy over those hours and sends that part
 * per series as bucket.filled (kWh, or dollars in money mode), already counted in the bucket's own values.
 * No DOM, so the checks in tests/js can import it.
 */

import { isNum } from "./format.js";

/**
 * The share (0 to 1) of bucket[key] that is filled: |filled| / (|filled| + |the rest|), so it also works
 * for values below zero and for a filled part whose sign differs from the rest. 0 when nothing is filled.
 */
export function filledShare(bucket, key) {
  const filled = bucket.filled ? bucket.filled[key] : null;
  if (!isNum(filled) || !isNum(bucket[key]) || filled === 0) return 0;
  return Math.abs(filled) / (Math.abs(filled) + Math.abs(bucket[key] - filled));
}

/** Whether a bucket holds any energy (or dollars) estimated from PG&E's hourly data. */
export const isFilled = (bucket) => Boolean(bucket.filled) && Object.values(bucket.filled).some((v) => isNum(v) && v !== 0);
