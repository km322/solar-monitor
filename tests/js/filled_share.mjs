/**
 * Run by tests/test_filled_page.py with JavaScriptCore (jsc -m): how much of a chart bar is estimated from
 * PG&E's hourly data (bucket.filled), where that part starts on the bar, and the words a table row gets.
 * The buckets are shaped like /api/history's, with numbers from a real outage (Dec 7-10, 2026).
 */

import { filledKind, filledShare, filledSplit, filledTag, hasFilled } from "../../solar_monitor/static/js/filled.js";

const failures = [];
function same(actual, expected, what) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) failures.push(`${what}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}
function near(actual, expected, what) {
  if (!(Math.abs(actual - expected) < 1e-9)) failures.push(`${what}: expected ${expected}, got ${actual}`);
}

const ENERGY = ["production", "consumption"];
const MONEY = ["without_solar", "net_cost"];

const sunnyHour = { production: 3.599829, consumption: 0.558583, net: -3.041246, filled: { production: 3.599829, consumption: 0.558583, net: -3.041246 } };
const nightHour = { production: 0, consumption: 0.75603, net: 0.75603, filled: { production: 0, consumption: 0.75603, net: 0.75603 } };
const resumeHour = { production: 0, consumption: 0.759, net: 0.759, filled: { production: 0, consumption: 0.508175, net: 0.508175 } };
const loggedHour = { production: 0.008, consumption: 0.634, net: 0.626, filled: null };
const nightOnlyDay = { production: 8.584202, consumption: 16.871786, net: 8.287584, filled: { production: 0, consumption: 0.641317, net: 0.641317 } };
const wholeDay = { production: 18.179687, consumption: 25.060067, net: 6.88038, filled: { production: 18.179687, consumption: 25.060067, net: 6.88038 } };

same(filledShare(sunnyHour, "production"), 1, "all solar filled");
same(filledShare(nightHour, "production"), 0, "no solar at night");
near(filledShare(resumeHour, "consumption"), 0.508175 / 0.759, "part of the hour filled");
same(filledShare(loggedHour, "consumption"), 0, "nothing filled");
same(filledShare({ production: 2 }, "production"), 0, "older answer without filled");
same(filledShare({ production: null, filled: { production: 1 } }, "production"), 0, "no value");
same(filledShare(null, "production"), 0, "no bucket");
near(filledShare({ net_cost: -0.87, filled: { net_cost: -1.81 } }, "net_cost"), 1.81 / (1.81 + 0.94), "credit day, filled part bigger than the whole");
near(filledShare({ net_cost: -1.9, filled: { net_cost: 0.29 } }, "net_cost"), 0.29 / (0.29 + 2.19), "filled part of the other sign");
same(filledShare({ net_cost: 0.2, filled: { net_cost: 0.2 } }, "net_cost"), 1, "cents, all filled");

same(filledKind(sunnyHour, ENERGY), "whole", "sunny hour");
same(filledKind(nightHour, ENERGY), "whole", "night hour: zero solar does not make it partly filled");
same(filledKind(resumeHour, ENERGY), "part", "hour the logger came back");
same(filledKind(loggedHour, ENERGY), null, "logged hour");
same(filledKind(nightOnlyDay, ENERGY), "part", "day with a short night outage");
same(filledKind(nightOnlyDay, ["production"]), "part", "phone month chart draws only solar, home use was filled");
same(filledKind(wholeDay, ENERGY), "whole", "day the logger missed entirely");
same(filledKind({ production: 1.000001, consumption: 2, filled: { production: 1.0000005, consumption: 2 } }, ENERGY), "whole", "float slack");
same(filledKind({ production: 0, consumption: 0, filled: { production: 0, consumption: 0, net: 0 } }, ENERGY), null, "filled with nothing");
same(filledKind({ without_solar: 0.28, net_cost: 0.28, filled: { without_solar: 0.28, net_cost: 0.28, savings: 0 } }, MONEY), "whole", "money night hour");
same(filledKind({ without_solar: 6.48, net_cost: -0.87, filled: { without_solar: 5.52, net_cost: -1.81 } }, MONEY), "part", "money day");

same(hasFilled([loggedHour, nightHour]), true, "period with a filled hour");
same(hasFilled([loggedHour]), false, "nothing filled");
same(hasFilled([]), false, "no buckets");
same(hasFilled([{ production: 0, consumption: 0, filled: { production: 0, consumption: 0, net: 0 } }]), false, "filled with nothing");
same(hasFilled([sunnyHour], "money_filled"), false, "kWh filled, no dollars");
same(hasFilled([{ net_cost: -0.87, money_filled: { without_solar: 5.52, net_cost: -1.81 } }], "money_filled"), true, "dollars filled");
same(hasFilled([{ net_cost: 0.1, money_filled: null }], "money_filled"), false, "money_filled null");

same(filledSplit(300, 100, 0), null, "nothing filled");
same(filledSplit(300, 100, 0.002), null, "under half a pixel");
same(filledSplit(300, 100, 1), { whole: true }, "all filled");
same(filledSplit(300, 100, 0.999), { whole: true }, "all but a sliver");
same(filledSplit(300, 100, 0.25), { whole: false, cut: 150 }, "a quarter at the top");
same(filledSplit(100, 300, 0.25), { whole: false, cut: 250 }, "a quarter at the bottom of a bar below zero");
same(filledSplit(300.4, 100.4, 0.499), { whole: false, cut: 200 }, "cut on a whole pixel");
same(filledSplit(100, 300, 0.0025), { whole: false, cut: 299.5 }, "rounding would lose the part, so it stays exact");
same(filledSplit(300, 299, 1), { whole: true }, "a one-pixel bar, all filled");
near(filledSplit(300, 290.6, 0.55 / 9.4).cut, 291.15, "rounding would leave the part under half a pixel, so it stays exact");

same(filledTag(sunnyHour, ENERGY), "from PG&E", "table: whole hour");
same(filledTag(resumeHour, ENERGY), "partly from PG&E", "table: part of the hour");
same(filledTag(loggedHour, ENERGY), null, "table: logged hour");

if (failures.length) {
  print(failures.join("\n"));
  throw new Error(`${failures.length} filled-share check(s) failed`);
}
print("ok");
