/**
 * The geometry of the column charts' bars. A bar is made of segments that share their edges: {x, width, from, to, round,
 * inset}, where "from" is the end nearer the zero line and only "to" can be rounded.
 */

/** Corner radius at a bar's data end. */
const BAR_RADIUS = 4;
/** Room between two bars of one bucket. */
const BAR_GAP = 2;
/** Half the outline of a "so far" bar (CSS .bar-partial stroke-width: 2): its path is inset by this much. */
const OUTLINE_PX = 1;
/** An outlined part needs at least this much room; a smaller one is drawn solid. */
const MIN_OUTLINE_W = 5;
const MIN_OUTLINE_H = 4;

/** The SVG path of a segment, shrunk by inset on every side so that an outline twice as wide ends at the segment's edges. */
export function segmentPath({ x, width, from, to, round, inset = 0 }) {
  const dir = to < from ? -1 : 1;
  const x0 = x + inset;
  const w = width - 2 * inset;
  const f = from + dir * inset;
  const t = to - dir * inset;
  const r = round ? Math.max(0, Math.min(BAR_RADIUS - inset, Math.abs(t - f) / 2, w / 2)) : 0;
  if (!(r > 0)) return `M${x0},${f}V${t}H${x0 + w}V${f}Z`;
  const turn = t - dir * r;
  return `M${x0},${f}V${turn}Q${x0},${t} ${x0 + r},${t}H${x0 + w - r}Q${x0 + w},${t} ${x0 + w},${turn}V${f}Z`;
}

/**
 * How the bars of a bucket sit in its band, in whole pixels. overlap: the second series is a narrower bar in front of the
 * first, frontInset in from each of its sides.
 */
export function barSlots(band, count, overlap, maxBar) {
  const slots = overlap ? 1 : count;
  const barW = Math.max(2, Math.floor(Math.min(maxBar, (band * 0.78 - BAR_GAP * (slots - 1)) / slots)));
  const frontInset = overlap && barW >= 4 ? Math.round(barW / 4) : 0;
  return { barW, gap: BAR_GAP, groupW: barW * slots + BAR_GAP * (slots - 1), frontInset };
}

/** Where a bucket's group of bars starts: centered in its band, on a whole pixel. */
export const groupX = (left, band, index, groupW) => Math.round(left + index * band + (band - groupW) / 2);

/**
 * The segments of the bar from zero (the zero line) to end, or null when it is too thin to draw:
 * - own, the logged part, next to the zero line.
 * - filled, the share (0 to 1) estimated from PG&E's hourly data, at the end. The two meet on a whole pixel, so there is no
 *   seam, and a part under half a pixel is left to the other.
 * - stripes over own when the bucket is estimated (with estCap only over its far end), filledStripes over filled.
 * - halo, a card-colored edge around a front bar.
 * partial: the parts with room for one get an outline.
 */
export function barParts({ x, width, zero, end, share = 0, partial = false, estimated = false, estCap = false, front = false }) {
  const height = Math.abs(zero - end);
  if (!(height >= 0.5)) return null;
  const dir = end < zero ? -1 : 1;
  const px = share * height;
  const r = Math.round(end - dir * px);
  const cut = px < 0.5 || (end - r) * dir < 0.5 ? end : (r - zero) * dir < 0.5 ? zero : r;
  const outline = (from, to) => (partial && width >= MIN_OUTLINE_W && Math.abs(to - from) >= MIN_OUTLINE_H ? OUTLINE_PX : 0);
  const segment = (from, to, round) => ({ x, width, from, to, round, inset: outline(from, to) });
  const own = cut !== zero ? segment(zero, cut, cut === end) : null;
  const filled = cut !== end ? segment(cut, end, true) : null;
  let stripes = null;
  if (estimated && own) {
    const ownH = Math.abs(cut - zero);
    const capH = estCap ? Math.min(ownH, Math.max(10, Math.min(26, height * 0.22))) : ownH;
    stripes = { ...own, from: cut - dir * capH, inset: 2 * own.inset };
  }
  const filledStripes = filled ? { ...filled, inset: 2 * filled.inset } : null;
  const halo = front ? { x: x - 1, width: width + 2, from: zero, to: end + dir, round: true, inset: 0 } : null;
  return { own, filled, stripes, filledStripes, halo };
}
