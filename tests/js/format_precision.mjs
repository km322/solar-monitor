// Run by tests/test_precision.py with JavaScriptCore (jsc -m): every kW and kWh shows six decimal places.
import { fmtKw, fmtKwh, fmtMoney, fmtPrecise, fmtWatts, isZeroPrecise, PRECISION, WATT_DECIMALS } from "../../solar_monitor/static/js/format.js";
import { panelMetricText } from "../../solar_monitor/static/js/panel-status.js";

const failures = [];
function same(actual, expected) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) failures.push(`expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}

same([PRECISION, WATT_DECIMALS], [6, 3]);
same(fmtKw(6.856726), "6.856726");
same(fmtKw(-6.856726), "-6.856726");
same(fmtKw(2.152199), "2.152199");
same(fmtKw(0), "0.000000");
same(fmtKw(0.0), "0.000000");
same(fmtKwh(34.241000000000014), "34.241000");
same(fmtKwh(0.1 + 0.2), "0.300000");
same(fmtKwh(0.88307), "0.883070");
same(fmtKwh(24453.045272), "24,453.045272");
same(fmtKwh(-12.074282), "-12.074282");
same(fmtKwh(-0.0000001), "0.000000");
same(fmtKwh(1.23456789), "1.234568");
same(fmtKwh(null), "--");
same(fmtKw(undefined), "--");
same(fmtPrecise(0.5), "0.500000");
same(fmtWatts(331.808), { value: "331.808", unit: "W" });
same(fmtWatts(0), { value: "0.000", unit: "W" });
same(fmtWatts(6856.726000000001), { value: "6.856726", unit: "kW" });
same(fmtWatts(null), { value: "--", unit: "" });
same(panelMetricText(1.836233, "today"), { num: "1.836233", unit: "kWh" });
same(panelMetricText(285.502, "power"), { num: "285.502", unit: "W" });
same([isZeroPrecise(0.0000004), isZeroPrecise(-0.0000004), isZeroPrecise(0.000001), isZeroPrecise(null)], [true, true, false, false]);
same(fmtMoney(12.987), "$12.99");

if (failures.length) {
  print(failures.join("\n"));
  throw new Error(`${failures.length} formatting check(s) failed`);
}
print("ok");
