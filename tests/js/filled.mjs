/**
 * Run by tests/test_outage_fill.py with JavaScriptCore (jsc -m): the geometry of a chart bar's pieces and the
 * share of a bar estimated from PG&E's hourly data (bucket.filled). The logged part, the PG&E part, the stripes
 * and a front bar's halo all come from the same x, width, zero line, cut and data end, so they line up to the
 * pixel; only the data end is rounded.
 */

import { barParts, barSlots, groupX, segmentPath } from "../../solar_monitor/static/js/bars.js";
import { filledShare, isFilled } from "../../solar_monitor/static/js/filled.js";

const failures = [];
function same(actual, expected, what) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) failures.push(`${what}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}

same(segmentPath({ x: 10, width: 8, from: 100, to: 60, round: false }), "M10,100V60H18V100Z", "square segment");
same(segmentPath({ x: 10, width: 8, from: 100, to: 60, round: true }), "M10,100V64Q10,60 14,60H14Q18,60 18,64V100Z", "rounded at the data end, above zero");
same(segmentPath({ x: 10, width: 8, from: 100, to: 130, round: true }), "M10,100V126Q10,130 14,130H14Q18,130 18,126V100Z", "rounded at the data end, below zero");
same(segmentPath({ x: 10, width: 8, from: 100, to: 97, round: true }), "M10,100V98.5Q10,97 11.5,97H16.5Q18,97 18,98.5V100Z", "radius at most half the height: the zero end stays square");
same(segmentPath({ x: 10, width: 8, from: 100, to: 60, round: true, inset: 1 }), "M11,99V64Q11,61 14,61H14Q17,61 17,64V99Z", "outlined: inset on every side, outline ends at the segment's edges");

same(barSlots(40, 2, false, 24), { barW: 14, gap: 2, groupW: 30, frontInset: 0 }, "two bars side by side on whole pixels");
same(barSlots(12.3, 2, true, 24), { barW: 9, gap: 2, groupW: 9, frontInset: 2 }, "overlap: the front bar sits in the same whole pixels from each side");
same(barSlots(600, 1, false, 40), { barW: 40, gap: 2, groupW: 40, frontInset: 0 }, "capped width");
same(groupX(56, 12.3, 3, 9), 95, "group start on a whole pixel");

const box = { x: 10, width: 8, zero: 300 };
const seg = (from, to, round, inset = 0, x = 10, width = 8) => ({ x, width, from, to, round, inset });
same(barParts({ ...box, end: 299.7 }), null, "under half a pixel: nothing drawn");
same(barParts({ ...box, end: 200 }), { own: seg(300, 200, true), filled: null, stripes: null, filledStripes: null, halo: null }, "logged bar");
same(barParts({ ...box, end: 200, share: 0.25 }), { own: seg(300, 225, false), filled: seg(225, 200, true), stripes: null, filledStripes: seg(225, 200, true), halo: null }, "a quarter from PG&E: the parts share the cut");
same(barParts({ ...box, end: 200, share: 1 }), { own: null, filled: seg(300, 200, true), stripes: null, filledStripes: seg(300, 200, true), halo: null }, "all from PG&E");
same(barParts({ ...box, end: 400, share: 0.25 }), { own: seg(300, 375, false), filled: seg(375, 400, true), stripes: null, filledStripes: seg(375, 400, true), halo: null }, "below zero: PG&E part at the bottom");
same(barParts({ ...box, end: 200, share: 0.25, estimated: true }).stripes, seg(300, 225, false), "stripes over the logged part only");
same(barParts({ ...box, end: 200, share: 1, estimated: true }).stripes, null, "no logged-part stripes on a bar all from PG&E");
same(barParts({ ...box, end: 200, estimated: true }).stripes, seg(300, 200, true), "stripes over a whole logged bar take its rounded end");
same(barParts({ ...box, end: 200, share: 0.25, estimated: true, estCap: true }).stripes, seg(247, 225, false), "estCap: a cap just below the PG&E part");

const partial = barParts({ ...box, end: 200, share: 0.25, partial: true, estimated: true });
same([partial.own.inset, partial.filled.inset, partial.stripes.inset], [1, 1, 2], "so far: each part outlined, stripes inside the outline");
same(barParts({ ...box, end: 200, share: 0.97, partial: true }).own, seg(300, 297, false), "so far: a part too short for an outline is solid");
same(barParts({ ...box, width: 4, end: 200, partial: true }).own, seg(300, 200, true, 0, 10, 4), "so far: a bar too narrow for an outline is solid");

same(barParts({ ...box, end: 200, front: true }).halo, seg(300, 199, true, 0, 9, 10), "front bar: halo 1 px around it, from the zero line");
same(barParts({ ...box, end: 400, front: true }).halo, seg(300, 401, true, 0, 9, 10), "front bar below zero: halo from the zero line down");

same(barParts({ ...box, end: 200, share: 0.002 }).filled, null, "a PG&E part under half a pixel is not drawn");
same(barParts({ ...box, end: 200, share: 0.999 }).own, null, "a logged part under half a pixel: the bar is all PG&E");
same(barParts({ ...box, zero: 300, end: 100.4, share: 0.499 }).own, seg(300, 200, false), "the cut is on a whole pixel");
same(barParts({ ...box, end: 290.6, share: 0.55 / 9.4 }).filled, null, "rounding would leave a sliver: not drawn");

same(filledShare({ production: 3.6, filled: { production: 3.6 } }, "production"), 1, "all filled");
same(filledShare({ production: 0, filled: { production: 0 } }, "production"), 0, "zero");
same(filledShare({ production: 2 }, "production"), 0, "older answer without filled");
same(Math.abs(filledShare({ net_cost: -1.9, filled: { net_cost: 0.29 } }, "net_cost") - 0.29 / 2.48) < 1e-12, true, "filled part of the other sign");
same(isFilled({ filled: { production: 0, consumption: 0.75, net: 0.75 } }), true, "night hour filled");
same(isFilled({ filled: { production: 0, consumption: 0, net: 0 } }), false, "filled with nothing");
same(isFilled({ filled: null }), false, "nothing filled");

if (failures.length) {
  print(failures.join("\n"));
  throw new Error(`${failures.length} bar check(s) failed`);
}
print("ok");
