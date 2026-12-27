/** Run by tests/test_precision.py with JavaScriptCore (jsc -m): kW and kWh show two decimal places, watts whole. */

import { fmtKw, fmtKwh, fmtMoney, fmtPrecise, fmtWatts, isZeroPrecise, PRECISION, WATT_DECIMALS, wattsText } from "../../solar_monitor/static/js/format.js";
import { panelMetricText } from "../../solar_monitor/static/js/panel-status.js";

const failures = [];
function same(actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) failures.push(`expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}

same([PRECISION, WATT_DECIMALS], [2, 0]);
same(fmtKw(6.856726), "6.86");
same(fmtKw(-6.856726), "-6.86");
same(fmtKw(0), "0.00");
same(fmtKwh(34.241000000000014), "34.24");
same(fmtKwh(0.1 + 0.2), "0.30");
same(fmtKwh(24453.045272), "24,453.05");
same(fmtKwh(-12.074282), "-12.07");
same(fmtKwh(-0.001), "0.00");
same(fmtKwh(null), "--");
same(fmtKw(undefined), "--");
same(fmtPrecise(0.5), "0.50");
same(fmtWatts(331.808), { value: "332", unit: "W" });
same(fmtWatts(0), { value: "0", unit: "W" });
same(fmtWatts(6856.726000000001), { value: "6.86", unit: "kW" });
same(fmtWatts(null), { value: "--", unit: "" });
same(wattsText(1200), "1.20 kW");
same(wattsText(null), "--");
same(panelMetricText(1.836233, "today"), { num: "1.84", unit: "kWh" });
same(panelMetricText(285.502, "power"), { num: "286", unit: "W" });
same([isZeroPrecise(0.004), isZeroPrecise(-0.004), isZeroPrecise(0.01), isZeroPrecise(null)], [true, true, false, false]);
same(fmtMoney(12.987), "$12.99");
same(fmtMoney(-0), "$0.00");

if (failures.length) {
  print(failures.join("\n"));
  throw new Error(`${failures.length} formatting check(s) failed`);
}
print("ok");
