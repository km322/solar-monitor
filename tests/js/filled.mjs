/** Run by tests/test_outage_fill.py with JavaScriptCore (jsc -m): the shapes of a chart's bars, to the pixel. */

import { barParts, barSlots, groupX, segmentPath } from "../../solar_monitor/static/js/bars.js";
import { filledShare, isFilled } from "../../solar_monitor/static/js/filled.js";

const failures = [];
function same(actual, expected, what) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) failures.push(`${what}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}

same(segmentPath({ x: 10, width: 8, from: 100, to: 60, round: false, inset: 0 }), "M10,100V60H18V100Z", "square where it meets the next segment");
same(segmentPath({ x: 10, width: 8, from: 100, to: 60, round: true, inset: 0 }), "M10,100V64Q10,60 14,60H14Q18,60 18,64V100Z", "rounded at the data end, above zero");
same(segmentPath({ x: 10, width: 8, from: 100, to: 130, round: true, inset: 0 }), "M10,100V126Q10,130 14,130H14Q18,130 18,126V100Z", "rounded at the data end, below zero");
same(segmentPath({ x: 10, width: 8, from: 100, to: 97, round: true, inset: 0 }), "M10,100V98.5Q10,97 11.5,97H16.5Q18,97 18,98.5V100Z", "radius at most half the height: the zero end stays square");
same(segmentPath({ x: 10, width: 8, from: 100, to: 60, round: true, inset: 1 }), "M11,99V64Q11,61 14,61H14Q17,61 17,64V99Z", "outlined: inset on every side, outline ends at the segment's edges");

same(barSlots(40, 2, 24), { barW: 15, gap: 2, groupW: 32 }, "two bars side by side on whole pixels");
same(barSlots(12.3, 2, 24), { barW: 4, gap: 1, groupW: 9 }, "a narrow band: half the gap");
same(barSlots(600, 1, 40), { barW: 40, gap: 2, groupW: 40 }, "capped width");
same(groupX(56, 12.3, 3, 9), 95, "group start on a whole pixel");

const box = { x: 10, width: 8, zero: 300 };
const seg = (from, to, { round = true, inset = 0, width = 8 } = {}) => ({ x: 10, width, from, to, round, inset });
const square = { round: false };
same(barParts({ ...box, end: 299.7 }), null, "under half a pixel: nothing drawn");
same(barParts({ ...box, end: 200 }), { own: seg(300, 200), filled: null, stripes: [] }, "measured bar");
same(barParts({ ...box, end: 200, estimated: true }), { own: seg(300, 200), filled: null, stripes: [seg(300, 200)] }, "all of it estimated");
same(barParts({ ...box, end: 200, share: 0.25 }), { own: seg(300, 225, square), filled: seg(225, 200), stripes: [seg(225, 200)] }, "a quarter from PG&E: the parts share the cut");
same(barParts({ ...box, end: 200, share: 1 }), { own: null, filled: seg(300, 200), stripes: [seg(300, 200)] }, "all from PG&E");
same(barParts({ ...box, end: 400, share: 0.25 }).filled, seg(375, 400), "below zero: PG&E's part at the bottom");
same(barParts({ ...box, end: 200, share: 0.25, estimated: true }).stripes, [seg(300, 225, square), seg(225, 200)], "both parts estimated");
same(barParts({ ...box, end: 200, share: 0.002 }).filled, null, "a PG&E part under half a pixel is not drawn");
same(barParts({ ...box, end: 200, share: 0.999 }).own, null, "a logged part under half a pixel: the bar is all PG&E");
same(barParts({ ...box, end: 100.4, share: 0.499 }).own, seg(300, 200, square), "the cut is on a whole pixel");

const partial = barParts({ ...box, end: 200, share: 0.25, partial: true });
same(partial, { own: seg(300, 225, { round: false, inset: 1 }), filled: seg(225, 200, { inset: 1 }), stripes: [seg(225, 200, { inset: 2 })] }, "so far: each part outlined, stripes inside the outline");
same(barParts({ ...box, end: 297, partial: true }).own, seg(300, 297), "so far: a part too short for an outline is solid");
same(barParts({ ...box, width: 4, end: 200, partial: true }).own, seg(300, 200, { width: 4 }), "so far: a bar too narrow for an outline is solid");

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
