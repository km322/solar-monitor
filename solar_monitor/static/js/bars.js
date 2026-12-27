/**
 * The geometry of the column charts' bars. A bar is made of segments that share their edges: {x, width, from, to, round,
 * inset}, where "from" is the end nearer the zero line and only "to" can be rounded.
 */

/** Corner radius at a bar's data end. */
const BAR_RADIUS = 4;
/** Room between two bars of one bucket, and the width below which a bucket has half of it, as 24 hours do on a phone. */
const BAR_GAP = 2;
const NARROW_BAND = 16;
/** Half the outline of a "so far" bar (CSS .bar-partial stroke-width: 2): its path is inset by this much. */
const OUTLINE_PX = 1;
/** An outlined part needs at least this much room; a smaller one is drawn solid. */
const MIN_OUTLINE_W = 5;
const MIN_OUTLINE_H = 4;

/** The SVG path of a segment, shrunk by inset on every side so that an outline twice as wide ends at the segment's edges. */
export function segmentPath({ x, width, from, to, round, inset }) {
  const dir = to < from ? -1 : 1;
  const x0 = x + inset;
  const w = width - 2 * inset;
  const f = from + dir * inset;
  const t = to - dir * inset;
  if (!round) return `M${x0},${f}V${t}H${x0 + w}V${f}Z`;
  const r = Math.min(BAR_RADIUS - inset, Math.abs(t - f) / 2, w / 2);
  const turn = t - dir * r;
  return `M${x0},${f}V${turn}Q${x0},${t} ${x0 + r},${t}H${x0 + w - r}Q${x0 + w},${t} ${x0 + w},${turn}V${f}Z`;
}

/** How the bars of a bucket sit side by side in its band, in whole pixels. */
export function barSlots(band, count, maxBar) {
  const gap = band < NARROW_BAND ? BAR_GAP / 2 : BAR_GAP;
  const barW = Math.max(2, Math.floor(Math.min(maxBar, (band * 0.82 - gap * (count - 1)) / count)));
  return { barW, gap, groupW: barW * count + gap * (count - 1) };
}

/** Where a bucket's group of bars starts: centered in its band, on a whole pixel. */
export const groupX = (left, band, index, groupW) => Math.round(left + index * band + (band - groupW) / 2);

/**
 * The segments of the bar from zero (the zero line) to end, or null when it is too thin to draw. Each has an outline when it
 * is partial and has room for one:
 * - own, the logged part, next to the zero line.
 * - filled, the share (0 to 1) estimated from PG&E's hourly data, at the end. The two meet on a whole pixel, so there is no
 *   seam, and a part under half a pixel is left to the other.
 * - stripes, inside the outline of filled and, when the bucket is estimated, of own.
 */
export function barParts({ x, width, zero, end, share = 0, estimated = false, partial = false }) {
  const height = Math.abs(zero - end);
  if (!(height >= 0.5)) return null;
  const meet = Math.round(end + share * (zero - end));
  const cut = share * height < 0.5 || Math.abs(end - meet) < 0.5 ? end : Math.abs(zero - meet) < 0.5 ? zero : meet;
  const segment = (from, to) => {
    const inset = partial && width >= MIN_OUTLINE_W && Math.abs(to - from) >= MIN_OUTLINE_H ? OUTLINE_PX : 0;
    return from === to ? null : { x, width, from, to, round: to === end, inset };
  };
  const own = segment(zero, cut);
  const filled = segment(cut, end);
  const stripes = [estimated && own, filled].filter(Boolean).map((part) => ({ ...part, inset: 2 * part.inset }));
  return { own, filled, stripes };
}
