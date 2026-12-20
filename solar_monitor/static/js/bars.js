/**
 * Geometry of the column charts' bars, kept free of the DOM so tests/js can check it. Every piece of a bar
 * (its logged part, its part estimated from PG&E's hourly data, its stripes, the halo of a front bar) is drawn
 * from the same numbers: x and width on whole pixels, the zero line, the cut between the parts and the data end.
 * A segment runs from "from" (its end nearer the zero line) to "to"; only the data end is ever rounded.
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

/**
 * The SVG path of a segment: x to x + width, from "from" to "to", rounded at "to" when round, and shrunk by
 * inset on every side (an outline of twice that width then ends exactly at the segment's edges).
 * The radius is at most half the height and half the width, so the end at "from" always stays square.
 */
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
 * How the bars of a bucket sit in its band, in whole pixels: the bar width, the gap, the group's width and,
 * when overlap draws the second series in front of the first, how far the front bar sits in from each side
 * (the same on both, so it is centered on the bar behind it).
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
 * The pieces of one bar from the zero line (zero) to its data end (end), x to x + width. share: the part of
 * the value estimated from PG&E's hourly data (0 to 1), drawn at the data end. Returns null for a bar too thin
 * to draw, otherwise { own, filled, stripes, filledStripes, halo }, each a segment for segmentPath or null:
 * own, the logged part next to the zero line, rounded only when it reaches the data end;
 * filled, the PG&E part, from the cut to the data end, rounded there. The cut is on a whole pixel, so the
 * parts meet without a seam; a part that would be under half a pixel there is left to the other;
 * stripes (estimated), over the logged part only, the same shape (inside its outline, if it has one), or with
 * estCap a cap at its far end;
 * filledStripes, over the whole PG&E part: it is always an estimate, so it is always striped;
 * halo (front), a card-colored edge 1 px wide around a front bar, from the zero line, never below it.
 * partial: outline each part (inset), when it has room for one.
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
