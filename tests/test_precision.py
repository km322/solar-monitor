"""The data keeps the PVS's full precision (six places); the text shows kW and kWh at
two places, watts whole.
"""

import subprocess
import unittest
from datetime import date
from pathlib import Path

from solar_monitor import api, check
from solar_monitor.api import pge_view
from solar_monitor.api.common import (
    PRECISION,
    SHOWN_DECIMALS,
    SHOWN_WATT_DECIMALS,
    WATT_DECIMALS,
    fmt_precise,
    precise,
    precise_watts,
)
from tests.helpers import LA, DatabaseTestCase, local_ts
from tests.test_pge import idle_status, write_grid, write_pge

DAY = date(2026, 6, 10)
MIDNIGHT = local_ts(2026, 6, 10)
NOON = MIDNIGHT + 12 * 3600


class HelperTests(unittest.TestCase):
    def test_six_places_the_pvs_resolution(self):
        self.assertEqual((PRECISION, WATT_DECIMALS), (6, 3))
        self.assertEqual((SHOWN_DECIMALS, SHOWN_WATT_DECIMALS), (2, 0))

    def test_a_reading_comes_back_unchanged(self):
        for value in (6.856726, -6.856726, 0.000001, 12345.678901):
            self.assertEqual(precise(value), value)

    def test_only_float_noise_past_six_places_is_removed(self):
        self.assertEqual(precise(34.241000000000014), 34.241)
        self.assertEqual(precise(0.1 + 0.2), 0.3)
        self.assertEqual(precise(103.123457 - 100.0), 3.123457)
        self.assertEqual(precise(1.23456789), 1.234568)

    def test_unknown_stays_unknown_and_zero_is_never_negative(self):
        self.assertIsNone(precise(None))
        self.assertIsNone(precise_watts(None))
        self.assertEqual(str(precise(-0.0000001)), "0.0")
        self.assertEqual(str(precise_watts(-0.0001)), "0.0")

    def test_watts_carry_the_same_resolution(self):
        self.assertEqual(precise_watts(0.312456 * 1000), 312.456)
        self.assertEqual(precise_watts(6856.726000000001), 6856.726)

    def test_text_shows_two_places(self):
        self.assertEqual(fmt_precise(34.241000000000014), "34.24")
        self.assertEqual(fmt_precise(6.856726), "6.86")
        self.assertEqual(fmt_precise(-6.856726), "-6.86")
        self.assertEqual(fmt_precise(12345.6789012), "12,345.68")
        self.assertEqual(fmt_precise(0.0), "0.00")
        self.assertEqual(fmt_precise(-0.001), "0.00")
        self.assertEqual(fmt_precise(312.456, SHOWN_WATT_DECIMALS), "312")


class CheckTextTests(unittest.TestCase):
    def test_troubleshoot_readings_show_two_places(self):
        self.assertEqual(check.fmt_kw(6.856726), "6.86 kW")
        self.assertEqual(check.fmt_kw(-6.856726), "-6.86 kW")
        self.assertEqual(check.fmt_kwh(11992.030273), "11,992.03 kWh")
        self.assertEqual(check.fmt_watts(381.52), "382 W")
        self.assertEqual(check.fmt_kw(None), "n/a")

    def test_grid_phrase(self):
        self.assertEqual(check.grid_phrase(1.44736), "1.45 kW buying from the grid")
        self.assertEqual(check.grid_phrase(-0.04), "0.04 kW sending to the grid")
        self.assertEqual(check.grid_phrase(-0.004), "0.00 kW (not buying or sending)")


class ApiPrecisionTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        api.clear_scale_cache()

    def test_home_numbers_right_now(self):
        self.poll(NOON, pv_kw=6.856726, load_kw=1.234567, pv_en=12345.678901, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 60)
        power = (result["solar_kw"], result["home_kw"], result["grid_kw"])
        self.assertEqual(power, (6.856726, 1.234567, 5.622159))
        self.assertEqual(result["lifetime_production"], 12345.678901)

    def test_below_zero_banner(self):
        self.poll(NOON, pv_kw=0.0, load_kw=-6.856726, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 60)
        self.assertEqual((result["home_kw"], result["grid_kw"]), (-6.856726, 6.856726))
        self.assertEqual(result["home_alert"]["lowest_kw"], -6.856726)

    def test_today_totals_and_history_add_up_without_rounding(self):
        self.poll(NOON, pv_kw=1.0, load_kw=1.0, pv_en=100.0, load_en=50.0, net_en=-50.0)
        self.poll(NOON + 300, pv_kw=1.0, load_kw=1.0, pv_en=103.123457, load_en=51.000001, net_en=-52.123456)
        today = api.now(self.conn, LA, NOON + 360)["today"]
        expected = (3.123457, 1.000001, -2.123456)
        self.assertEqual((today["production"], today["consumption"], today["net"]), expected)
        history = api.history(self.conn, "day", DAY, LA, DAY)
        noon = next(b for b in history["buckets"] if b["start"] == NOON)
        self.assertEqual((noon["production"], noon["consumption"], noon["net"]), expected)
        self.assertEqual(history["totals"]["production"], 3.123457)

    def test_panels_and_panel_dialog(self):
        life = 1000.0
        for ts in range(NOON - 3600, NOON + 1, 300):
            life += 0.312456 * 300 / 3600
            panels = {"A": (0.312456, life)}
            self.poll(ts, pv_kw=0.312456, load_kw=1.0, pv_en=100, load_en=50, net_en=0, panels=panels)
        result = api.panels(self.conn, LA, NOON)
        (card,) = result["panels"]
        self.assertEqual(card["power_w"], 312.456)
        self.assertEqual(result["total_power_w"], 312.456)
        self.assertEqual(card["today_kwh"], round(life - 1000.0 - 0.312456 * 300 / 3600, 6))
        self.assertEqual(result["today_kwh"], card["today_kwh"])
        detail = api.panel_detail(self.conn, "A", LA, NOON)
        self.assertEqual(detail["peak_w_today"], 312.456)
        self.assertEqual({point["w"] for point in detail["today_curve"]}, {312.456})
        self.assertEqual(detail["details"]["lifetime_kwh"], round(life, 6))
        self.assertEqual(detail["daily"][-1]["kwh"], card["today_kwh"])


class PgePrecisionTests(DatabaseTestCase):
    def test_summary_days_and_flagged_hours(self):
        start = local_ts(2026, 11, 10, 8)
        write_grid(self.conn, start, [(2.123456, 0.0), (0.0, 3.000001)])
        write_pge(self.conn, start, [2.654321, 4.000002], imported_kwh=4.000002, exported_kwh=0.0)
        report = pge_view.pge_report(self.conn, LA, local_ts(2026, 11, 20, 12), idle_status())
        summary = report["summary"]
        self.assertEqual((summary["pge_net"], summary["pvs_net"]), (6.654323, -0.876545))
        (day,) = report["days"]
        self.assertEqual((day["pge_net"], day["pvs_net"], day["diff"]), (6.654323, -0.876545, -7.530868))
        reversed_hour, first_hour = report["flagged"][0], report["flagged"][-1]
        nets = (reversed_hour["pge_net"], reversed_hour["pvs_net"], reversed_hour["diff"])
        self.assertEqual(nets, (4.000002, -3.000001, -7.000003))
        self.assertEqual((reversed_hour["pvs_imported"], reversed_hour["pvs_exported"]), (0.0, 3.000001))
        self.assertEqual((reversed_hour["pge_imported"], reversed_hour["pge_exported"]), (4.000002, 0.0))
        self.assertEqual(first_hour["diff"], -0.530865)


JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
JS_CHECKS = Path(__file__).parent / "js" / "format_precision.mjs"


@unittest.skipUnless(JSC.exists(), "needs macOS JavaScriptCore to run the page's own formatters")
class PageFormatterTests(unittest.TestCase):
    def test_the_pages_formatters_show_two_places(self):
        done = subprocess.run([str(JSC), "-m", str(JS_CHECKS)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
