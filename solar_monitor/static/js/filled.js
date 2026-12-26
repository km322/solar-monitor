/**
 * The part of a chart value that is estimated from PG&E's hourly meter data, for hours the logger missed. The server sends
 * it per series as bucket.filled (kWh or dollars); the bucket's own values already count it.
 */

import { isNum } from "./format.js";

/** The share (0 to 1) of bucket[key] that is filled. By absolute amounts, because the two parts can have different signs. */
export function filledShare(bucket, key) {
  const filled = bucket.filled?.[key];
  if (!isNum(filled) || !isNum(bucket[key]) || filled === 0) return 0;
  return Math.abs(filled) / (Math.abs(filled) + Math.abs(bucket[key] - filled));
}

export const isFilled = (bucket) => Boolean(bucket.filled) && Object.values(bucket.filled).some((v) => isNum(v) && v !== 0);
