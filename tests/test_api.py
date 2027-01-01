"""Dashboard queries against a database filled through the real storage path."""

import contextlib
import itertools
import sqlite3
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from solar_monitor import api, billing, store
from solar_monitor.api import home_view, past, scales
from solar_monitor.api.home_view import POWER_CYCLE_HINT, READINGS_LOOK_WRONG, power_now, status_sentence
from solar_monitor.energy import RANGES, local_date
from tests.helpers import LA, LEDGER_DAY, DatabaseTestCase, local_ts, readings, write_meter_days

DAY = date(2026, 6, 10)
MIDNIGHT = local_ts(2026, 6, 10)
NOON = MIDNIGHT + 12 * 3600


class NowTests(DatabaseTestCase):
    def test_waiting_before_any_reading(self):
        result = api.now(self.conn, LA, NOON)
        self.assertEqual(result["state"], "waiting")
        self.assertIsNone(result["message"])

    def test_unreachable_before_first_reading(self):
        store.record_poll(self.conn, NOON, "h", None, error="PVSUnreachable: x")
        self.assertEqual(api.now(self.conn, LA, NOON)["state"], "offline")

    def test_producing_and_exporting(self):
        self.poll(NOON, pv_kw=3.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 60)
        self.assertEqual(result["state"], "producing")
        self.assertEqual(result["message"], "Solar is powering your home and exporting to the grid.")
        self.assertEqual((result["solar_kw"], result["home_kw"], result["grid_kw"]), (3.0, 1.0, 2.0))
        self.assertEqual(result["grid_direction"], "exporting")

    def test_importing_and_resting(self):
        self.poll(NOON, pv_kw=0.5, load_kw=2.0, pv_en=100, load_en=50, net_en=-50)
        self.assertIn("coming from the grid", api.now(self.conn, LA, NOON)["message"])
        self.poll(NOON + 300, pv_kw=0.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 300)
        self.assertEqual(result["state"], "resting")
        self.assertEqual(result["grid_direction"], "importing")

    def test_stale_reading_is_offline_and_not_shown_as_right_now(self):
        self.poll(NOON, pv_kw=3.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 21 * 60)
        self.assertEqual(result["state"], "offline")
        self.assertIsNone(result["message"])
        self.assertIsNone(result["solar_kw"])
        self.assertIsNone(result["grid_direction"])
        self.assertEqual(result["last_update"], NOON)

    def test_a_day_offline_suggests_restarting_the_monitoring_box(self):
        self.poll(NOON, pv_kw=3.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        self.assertIsNone(api.now(self.conn, LA, NOON + 23 * 3600)["message"])
        result = api.now(self.conn, LA, NOON + 25 * 3600)
        self.assertEqual(result["state"], "offline")
        self.assertEqual(result["message"], POWER_CYCLE_HINT)
        self.assertIn("breaker off for 30 seconds", result["message"])

    def test_reading_just_inside_twenty_minutes_is_live(self):
        self.poll(NOON, pv_kw=3.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 19 * 60)
        self.assertEqual(result["state"], "producing")
        self.assertEqual(result["solar_kw"], 3.0)

    def test_no_home_alert_while_home_usage_is_normal(self):
        self.poll(NOON, pv_kw=0.0, load_kw=-0.1, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 60)
        self.assertIsNone(result["home_alert"])
        self.assertEqual(result["home_kw"], -0.1)

    def test_home_alert_for_readings_below_zero_this_week(self):
        for i, load in enumerate((-6.86, -7.5, -6.9)):
            self.poll(NOON - 3 * 86400 + i * 300, pv_kw=0.0, load_kw=load, pv_en=100, load_en=50, net_en=-50)
        self.poll(NOON, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        alert = api.now(self.conn, LA, NOON + 60)["home_alert"]
        self.assertEqual(alert, {"now": False, "count": 3, "days": 7})

    def test_home_alert_now_shows_the_negative_number_as_read(self):
        self.poll(NOON, pv_kw=0.0, load_kw=-6.86, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 60)
        self.assertEqual(result["home_alert"]["now"], True)
        self.assertEqual((result["home_kw"], result["grid_kw"]), (-6.86, 6.86))
        self.assertEqual(result["reading_ts"], NOON)
        offline = api.now(self.conn, LA, NOON + 21 * 60)["home_alert"]
        self.assertEqual((offline["now"], offline["count"]), (False, 1))

    def test_readings_older_than_a_week_raise_no_home_alert(self):
        self.poll(NOON - 7 * 86400 - 60, pv_kw=0.0, load_kw=-6.86, pv_en=100, load_en=50, net_en=-50)
        self.poll(NOON, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        self.assertIsNone(api.now(self.conn, LA, NOON)["home_alert"])
        self.poll(NOON - 7 * 86400, pv_kw=0.0, load_kw=-0.11, pv_en=100, load_en=50, net_en=-50)
        self.assertEqual(api.now(self.conn, LA, NOON)["home_alert"]["count"], 1)

    def test_the_check_against_pge_only_while_it_is_on(self):
        self.poll(NOON, pv_kw=3.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        self.assertIsNone(api.now(self.conn, LA, NOON + 60)["pge_check"])
        idle = {"state": "idle", "problem": None}
        check = api.now(self.conn, LA, NOON + 60, read_pge_status=lambda: idle)["pge_check"]
        self.assertEqual((check["days"], check["flagged"]), (7, 0))
        problem = {"state": "idle", "problem": "Install opower, then restart."}
        self.assertIsNone(api.now(self.conn, LA, NOON + 60, read_pge_status=lambda: problem)["pge_check"])
        without_problem = api.now(self.conn, LA, NOON, read_pge_status=lambda: {"state": "idle"})
        self.assertEqual(without_problem["pge_check"]["flagged"], 0)

    def test_a_failing_check_against_pge_leaves_the_rest_of_home_alone(self):
        self.poll(NOON, pv_kw=3.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        failing_check = mock.patch.object(home_view, "pge_check", side_effect=RuntimeError("boom"))
        failing_status = mock.Mock(side_effect=sqlite3.OperationalError("disk I/O error"))
        for name, failing, read_status in (
            ("checking the hours", failing_check, lambda: {"state": "idle"}),
            ("reading the status", contextlib.nullcontext(), failing_status),
        ):
            with self.subTest(name), failing, self.assertLogs("solar_monitor.api", "ERROR"):
                result = api.now(self.conn, LA, NOON + 60, read_pge_status=read_status)
            self.assertIsNone(result["pge_check"])
            self.assertEqual((result["state"], result["solar_kw"]), ("producing", 3.0))
        failing_status.assert_called_once_with()

    def test_status_names_no_direction_while_home_usage_reads_below_zero(self):
        self.poll(NOON, pv_kw=0.0, load_kw=-6.86, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 60)
        self.assertEqual(result["message"], f"Your panels are resting. {READINGS_LOOK_WRONG}")
        self.assertEqual((result["home_kw"], result["grid_kw"]), (-6.86, 6.86))
        self.assertEqual(result["grid_direction"], "exporting")
        self.poll(NOON + 300, pv_kw=3.0, load_kw=-2.0, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 360)
        self.assertEqual(result["message"], f"Your panels are producing power. {READINGS_LOOK_WRONG}")
        self.assertEqual(result["solar_kw"], 3.0)

    def test_today_totals_from_counters(self):
        self.poll(MIDNIGHT - 300, pv_kw=0, load_kw=1, pv_en=100.0, load_en=200.0, net_en=50.0)
        for i in range(1, 10):
            ts = MIDNIGHT + 8 * 3600 + i * 300
            self.poll(ts, pv_kw=2, load_kw=1, pv_en=100.0 + i, load_en=200.0 + i * 0.5, net_en=50.0 - i * 0.5)
        today = api.now(self.conn, LA, MIDNIGHT + 9 * 3600)["today"]
        self.assertAlmostEqual(today["production"], 9.0)
        self.assertAlmostEqual(today["consumption"], 4.5)
        self.assertAlmostEqual(today["net"], -4.5)
        self.assertEqual(today["energy_mix"], 200)

    def test_energy_mix_is_zero_when_solar_made_nothing(self):
        for i in range(4):
            self.poll(
                MIDNIGHT + 3600 + i * 300,
                pv_kw=0,
                load_kw=1,
                pv_en=100.0,
                load_en=50 + i * 0.1,
                net_en=i * 0.1,
            )
        today = api.now(self.conn, LA, MIDNIGHT + 2 * 3600)["today"]
        self.assertEqual(today["production"], 0.0)
        self.assertEqual(today["energy_mix"], 0)


class StatusSentenceTests(unittest.TestCase):
    """The status sentence, shared by /api/now and the live feed (both go through power_now)."""

    RESTING_BUYING = "Your panels are resting. Your home is using power from the grid."
    LOOKS_WRONG = f"Your panels are resting. {READINGS_LOOK_WRONG}"

    def test_a_live_reading_below_zero_says_the_readings_look_wrong(self):
        live = power_now(0.0, -6.86, -6.86)
        self.assertEqual(live["message"], self.LOOKS_WRONG)
        self.assertEqual((live["home_kw"], live["grid_direction"]), (-6.86, "exporting"))

    def test_the_threshold_itself_and_missing_home_usage_word_as_before(self):
        self.assertEqual(status_sentence(0.0, 0.5, -0.1), self.RESTING_BUYING)
        self.assertEqual(status_sentence(0.0, 0.5, -0.11), self.LOOKS_WRONG)
        self.assertIn("exporting to the grid", status_sentence(3.0, -2.0, None))
        self.assertIn("start again when the sun is up", status_sentence(0.0, None, None))

    def test_solar_alone_and_no_grid_reading(self):
        balanced = power_now(3.0, 0.05, 3.05)
        self.assertEqual(balanced["message"], "Solar is powering your home.")
        self.assertEqual((balanced["grid_kw"], balanced["grid_direction"]), (0.05, "idle"))
        no_grid = power_now(3.0, None, None)
        self.assertEqual(no_grid["message"], "Your panels are producing power.")
        self.assertEqual((no_grid["grid_kw"], no_grid["grid_direction"]), (None, None))

    def test_the_threshold_comes_from_the_store(self):
        with mock.patch.object(store, "NEGATIVE_HOME_KW", -1.0):
            self.assertEqual(status_sentence(0.0, 0.5, -0.5), self.RESTING_BUYING)
            self.assertEqual(status_sentence(0.0, 0.5, -1.5), self.LOOKS_WRONG)


class HistoryTests(DatabaseTestCase):
    def test_day_history_totals_and_estimated_gap(self):
        self.poll(MIDNIGHT + 6 * 3600, pv_kw=1, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(MIDNIGHT + 6 * 3600 + 300, pv_kw=1, load_kw=1, pv_en=10.1, load_en=10.1, net_en=0.0)
        self.poll(MIDNIGHT + 14 * 3600, pv_kw=1, load_kw=1, pv_en=15.1, load_en=13.1, net_en=-2.0)
        data = api.history(self.conn, "day", DAY, LA, DAY)
        self.assertAlmostEqual(data["totals"]["production"], 5.1)
        estimated = [b for b in data["buckets"] if b["estimated"]]
        self.assertEqual(len(estimated), 1)
        self.assertEqual(estimated[0]["label"], "1 PM")
        self.assertIsNone(data["next"])

    def test_previous_stops_at_the_first_reading(self):
        self.assertIsNone(api.history(self.conn, "day", DAY, LA, DAY)["prev"])
        self.poll(MIDNIGHT - 3600, pv_kw=0, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(MIDNIGHT + 3600, pv_kw=0, load_kw=1, pv_en=10.0, load_en=12.0, net_en=2.0)
        self.assertEqual(api.history(self.conn, "day", DAY, LA, DAY)["prev"], "2026-06-09")
        self.assertIsNone(api.history(self.conn, "day", DAY - timedelta(days=1), LA, DAY)["prev"])
        self.assertEqual(api.history(self.conn, "month", date(2026, 7, 1), LA, DAY)["prev"], "2026-06-01")
        self.assertIsNone(api.history(self.conn, "month", DAY, LA, DAY)["prev"])
        self.assertIsNone(api.history(self.conn, "year", DAY, LA, DAY)["prev"])
        self.assertIsNone(api.history(self.conn, "year", date(2000, 1, 1), LA, DAY)["prev"])
        self.assertIsNone(api.history(self.conn, "lifetime", DAY, LA, DAY)["prev"])

    def test_only_fully_logged_buckets_are_complete(self):
        start = local_ts(2026, 6, 6, 16)
        resume = local_ts(2026, 6, 9, 8)
        times = [*range(start, local_ts(2026, 6, 8, 11) + 1, 300), *range(resume, NOON + 1, 300)]
        for i, ts in enumerate(times):
            self.poll(ts, pv_kw=1, load_kw=1, pv_en=100 + i * 0.1, load_en=50 + i * 0.1, net_en=0.0)
        days = {b["label"]: b for b in api.history(self.conn, "week", DAY, LA, DAY)["buckets"]}
        self.assertEqual([label for label, day in days.items() if day["complete"]], ["Sun"])
        self.assertTrue(days["Mon"]["has_data"])
        self.assertTrue(days["Tue"]["estimated"])

    def test_unknown_range_rejected(self):
        with self.assertRaises(ValueError):
            api.history(self.conn, "decade", DAY, LA, DAY)

    def test_no_consumption_meter(self):
        ts = NOON
        store.record_poll(
            self.conn,
            ts,
            "h",
            {
                "meters": [
                    {
                        "sn": "M1p",
                        "prodMdlNm": "PVS6M0400p",
                        "msmtEps": "2026-06-10T19:00:00Z",
                        "p3phsumKw": "2",
                        "netLtea3phsumKwh": "10",
                    }
                ]
            },
        )
        self.assertFalse(api.history(self.conn, "day", DAY, LA, DAY)["has_consumption"])


class EnergyIntegrityTests(DatabaseTestCase):
    def test_switching_to_meters_and_back_adds_no_fake_home_usage(self):
        base = MIDNIGHT + 10 * 3600
        for i in range(6):
            ts = base + i * 300
            data = readings(
                ts, pv_kw=1, load_kw=1, pv_en=40747.8 + i * 0.1, load_en=46378.7 + i * 0.1, net_en=6121.3
            )
            if i == 3:
                data["livedata"]["/sys/livedata/time"] = str(ts - 3600)
            store.record_poll(self.conn, ts, "h", data)
        sources = [r[0] for r in self.conn.execute("SELECT source FROM site ORDER BY ts")]
        self.assertIn("meters", sources)
        self.assertLess(api.history(self.conn, "day", DAY, LA, DAY)["totals"]["consumption"], 1.0)

    def test_a_data_source_switch_marks_its_hour_estimated(self):
        base = MIDNIGHT + 10 * 3600
        for i in range(12):
            ts = base + i * 300
            data = readings(ts, pv_kw=1, load_kw=1, pv_en=100 + i * 0.1, load_en=50 + i * 0.1, net_en=0.0)
            if 4 <= i < 7:
                data["livedata"]["/sys/livedata/time"] = str(ts - 3600)
            store.record_poll(self.conn, ts, "h", data)
        buckets = {b["label"]: b for b in api.history(self.conn, "day", DAY, LA, DAY)["buckets"]}
        self.assertTrue(buckets["10 AM"]["estimated"])
        self.assertFalse(buckets["10 AM"]["complete"])
        self.assertFalse(buckets["9 AM"]["estimated"])

    def test_a_source_switch_across_the_hour_marks_both_hours_estimated(self):
        base = MIDNIGHT + 10 * 3600 + 47 * 60 + 30
        for i in range(6):
            ts = base + i * 300
            data = readings(ts, pv_kw=1, load_kw=1, pv_en=100 + i * 0.1, load_en=50 + i * 0.1, net_en=0.0)
            if i >= 3:
                data["livedata"]["/sys/livedata/time"] = str(ts - 3600)
            store.record_poll(self.conn, ts, "h", data)
        buckets = {b["label"]: b for b in api.history(self.conn, "day", DAY, LA, DAY)["buckets"]}
        self.assertTrue(buckets["10 AM"]["estimated"])
        self.assertTrue(buckets["11 AM"]["estimated"])
        self.assertFalse(buckets["9 AM"]["estimated"])

    def test_counter_restart_after_a_long_gap_adds_no_fake_grid_energy(self):
        pv, load, net = 40000.0, 46000.0, 6000.0
        before = MIDNIGHT - 6 * 86400
        for i in range(13):
            self.poll(
                before + i * 300, pv_kw=1, load_kw=1, pv_en=pv + i * 0.1, load_en=load + i * 0.1, net_en=net
            )
        for i in range(13):
            self.poll(NOON + i * 300, pv_kw=2, load_kw=1, pv_en=i * 0.2, load_en=i * 0.1, net_en=-i * 0.1)
        totals = api.history(self.conn, "month", DAY, LA, DAY)["totals"]
        self.assertAlmostEqual(totals["production"], 1.2 + 2.4)
        self.assertAlmostEqual(totals["net"], -1.2)
        self.assertAlmostEqual(totals["consumption"], totals["production"] + totals["net"])

    def test_a_bad_net_read_keeps_consumption_equal_to_solar_plus_grid(self):
        for i in range(13):
            net_en = 0.0 if i == 6 else 5000.0 - i * 0.05
            self.poll(
                NOON + i * 300, pv_kw=1, load_kw=1, pv_en=100 + i * 0.1, load_en=50 + i * 0.05, net_en=net_en
            )
        totals = api.history(self.conn, "day", DAY, LA, DAY)["totals"]
        self.assertAlmostEqual(totals["net"], -0.6)
        self.assertAlmostEqual(totals["consumption"], totals["production"] + totals["net"])

    def test_bad_read_just_before_midnight_does_not_inflate_the_next_day(self):
        for i, value in enumerate([1000.0, 1000.0, 0.0]):
            self.poll(MIDNIGHT - 900 + i * 300, pv_kw=0, load_kw=1, pv_en=value, load_en=50, net_en=0)
        for i in range(1, 4):
            self.poll(MIDNIGHT + i * 300, pv_kw=0, load_kw=1, pv_en=1000.0, load_en=50, net_en=0)
        self.assertAlmostEqual(api.history(self.conn, "day", DAY, LA, DAY)["totals"]["production"], 0.0)


class MonthTests(DatabaseTestCase):
    """November 2026, whose first day has 25 hours: every hour makes 1 kWh and uses 2."""

    def setUp(self):
        super().setUp()
        start = local_ts(2026, 11, 1)
        for ts in range(start, local_ts(2026, 12, 1) + 1, 20 * 60):
            hours = (ts - start) / 3600
            self.poll(ts, pv_kw=1, load_kw=2, pv_en=100 + hours, load_en=100 + 2 * hours, net_en=hours)

    def history(self, range_kind):
        return api.history(self.conn, range_kind, date(2026, 11, 20), LA, date(2026, 11, 30))

    def test_its_weeks_add_up_to_its_totals(self):
        month = self.history("month")
        self.assertEqual([b["production"] for b in month["buckets"]], [169, 168, 168, 168, 48])
        for series in ("production", "consumption", "net"):
            self.assertAlmostEqual(sum(b[series] for b in month["buckets"]), month["totals"][series])
        self.assertTrue(all(b["complete"] for b in month["buckets"]))

    def test_the_scale_is_its_best_week_and_that_of_the_week_its_best_day(self):
        self.assertAlmostEqual(self.history("month")["scale"]["max_kwh"], 2 * 169)
        self.assertAlmostEqual(self.history("week")["scale"]["max_kwh"], 2 * 25)


class FixedScaleTests(DatabaseTestCase):
    def test_day_charts_share_one_scale(self):
        yesterday = DAY - timedelta(days=1)
        y_mid = local_ts(2026, 6, 9)
        pv = 0.0
        for start, kw in ((y_mid + 12 * 3600, 5.0), (MIDNIGHT + 12 * 3600, 1.0)):
            for i in range(13):
                pv += kw * 300 / 3600 if i else 0.0
                self.poll(
                    start + i * 300, pv_kw=kw, load_kw=0.5, pv_en=100 + pv, load_en=50 + i * 0.04, net_en=0
                )
        strong = api.history(self.conn, "day", yesterday, LA, DAY)
        weak = api.history(self.conn, "day", DAY, LA, DAY)
        self.assertEqual(strong["scale"], weak["scale"])
        self.assertAlmostEqual(weak["scale"]["max_kwh"], 5.0, places=1)
        self.assertLess(max(b["production"] or 0 for b in weak["buckets"]), 1.1)

    def test_no_scale_while_every_reading_is_from_after_today(self):
        """The computer's clock was ahead when the first one was stored."""
        self.poll(NOON + 40 * 86400, pv_kw=1, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        for range_kind in RANGES:
            with self.subTest(range_kind=range_kind):
                self.assertIsNone(api.history(self.conn, range_kind, DAY, LA, DAY)["scale"]["max_kwh"])

    def test_gap_lumps_do_not_stretch_the_hourly_scale(self):
        self.poll(MIDNIGHT + 6 * 3600, pv_kw=1, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(MIDNIGHT + 6 * 3600 + 300, pv_kw=1, load_kw=1, pv_en=10.1, load_en=10.1, net_en=0.0)
        self.poll(MIDNIGHT + 14 * 3600, pv_kw=1, load_kw=1, pv_en=30.1, load_en=13.1, net_en=-17.0)
        self.poll(MIDNIGHT + 14 * 3600 + 300, pv_kw=1, load_kw=1, pv_en=30.2, load_en=13.2, net_en=-17.0)
        scale = api.history(self.conn, "day", DAY, LA, DAY)["scale"]["max_kwh"]
        self.assertLess(scale, 2.0)

    def test_an_outage_counts_in_the_best_week_but_not_in_the_best_day(self):
        start = local_ts(2026, 6, 7)
        for i in range(73):
            self.poll(start + i * 1200, pv_kw=1, load_kw=0, pv_en=100 + i / 3, load_en=0, net_en=0)
        self.poll(MIDNIGHT + 300, pv_kw=1, load_kw=0, pv_en=324, load_en=0, net_en=0)
        for range_kind, kwh in (("week", 24), ("month", 224)):
            scale = api.history(self.conn, range_kind, DAY, LA, DAY)["scale"]["max_kwh"]
            self.assertAlmostEqual(scale, kwh, places=5)

    def test_empty_database_has_no_scale(self):
        self.assertIsNone(api.history(self.conn, "day", DAY, LA, DAY)["scale"]["max_kwh"])

    def test_panel_scale_uses_best_single_panel_day_and_power(self):
        life = {"A": 1000.0, "B": 1000.0}
        for i in range(97):
            ts = MIDNIGHT + 6 * 3600 + i * 300
            power = {"A": 0.4, "B": 0.1}
            for sn in life:
                life[sn] += power[sn] * 300 / 3600 if i else 0.0
            self.poll(
                ts,
                pv_kw=0.4,
                load_kw=1,
                pv_en=100,
                load_en=50,
                net_en=0,
                panels={sn: (power[sn], life[sn]) for sn in life},
            )
        now_ts = MIDNIGHT + 14 * 3600
        scale = api.panels(self.conn, LA, now_ts)["scale"]
        self.assertEqual(scale["power_w_max"], 400)
        self.assertAlmostEqual(scale["today_kwh_max"], 3.2, places=1)
        self.assertEqual(api.panel_detail(self.conn, "B", LA, now_ts)["scale"]["power_w_max"], 400)

    def test_a_new_install_starts_with_a_full_size_panel_scale(self):
        for i in range(3):
            self.poll(
                MIDNIGHT + 17 * 3600 + i * 300,
                pv_kw=0.01,
                load_kw=1,
                pv_en=100,
                load_en=50,
                net_en=0,
                panels={"A": (0.002, 500.0 + i * 0.0002)},
            )
        scale = api.panels(self.conn, LA, MIDNIGHT + 18 * 3600)["scale"]
        self.assertEqual(scale["power_w_max"], 320)
        self.assertAlmostEqual(scale["today_kwh_max"], 1.92, places=2)

    def test_a_new_install_starts_with_scales_sized_to_the_panels(self):
        panels = {sn: (0.0, 100.0) for sn in "ABCDEFGHIJ"}
        for i in range(3):
            self.poll(
                MIDNIGHT + 18 * 3600 + i * 300,
                pv_kw=0,
                load_kw=1,
                pv_en=100,
                load_en=50 + i * 0.08,
                net_en=0,
                panels=panels,
            )
        expected = {"day": 3.2, "week": 19.2, "month": 134.4, "year": 595.2, "lifetime": 5440.0}
        for range_kind, kwh in expected.items():
            with self.subTest(range_kind=range_kind):
                scale = api.history(self.conn, range_kind, DAY, LA, DAY)["scale"]["max_kwh"]
                self.assertAlmostEqual(scale, kwh, places=1)


class ScaleCacheTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.poll(NOON, pv_kw=1, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(NOON + 300, pv_kw=1, load_kw=1, pv_en=10.1, load_en=10.1, net_en=0.0)
        self.clock = mock.patch.object(scales.time, "monotonic", return_value=1000.0).start()
        self.addCleanup(mock.patch.stopall)
        self.enterContext(mock.patch.dict(scales._scale_cache, clear=True))

    def test_a_cached_scale_is_reused_until_it_expires(self):
        first = api.history(self.conn, "day", DAY, LA, DAY)["scale"]
        self.poll(NOON + 600, pv_kw=40, load_kw=1, pv_en=13.1, load_en=10.2, net_en=0.0)
        self.assertEqual(api.history(self.conn, "day", DAY, LA, DAY)["scale"], first)
        self.clock.return_value += scales.SCALE_CACHE_SECONDS
        self.assertGreater(api.history(self.conn, "day", DAY, LA, DAY)["scale"]["max_kwh"], first["max_kwh"])

    def test_expired_entries_are_dropped_so_the_cache_stays_small(self):
        for days in range(30):
            today = DAY + timedelta(days=days)
            api.history(self.conn, "day", today, LA, today)
            api.panels(self.conn, LA, NOON + days * 86400)
            self.clock.return_value += scales.SCALE_CACHE_SECONDS
            self.assertLessEqual(len(scales._scale_cache), 2)


class KeptPastTests(DatabaseTestCase):
    """What is kept of the settled past never changes an answer: from a copy of the database in memory, for
    which nothing is kept, they are the same to the last digit.

    ``log`` stores a reading every 20 minutes. The panels work from 10 AM to 4 PM, and make 18 kWh a day.
    The home always uses 1 kW.
    """

    START = local_ts(2026, 9, 26)
    HOUSEHOLD = billing.Household(
        true_up_month="2026-09",
        baseline_territory="T",
        heat_source="B",
        seed={"period_end": date(2026, 9, 27)},
    )

    def setUp(self):
        super().setUp()
        self.end = self.START
        self.enterContext(mock.patch.object(past, "_past", None))
        self.enterContext(mock.patch.object(billing, "_past", None))

    def read(self, ts, counters=1.0):
        """Store the readings of ``ts``, with ``counters`` times what the PVS's counters should say."""
        day, second = divmod(ts - self.START, 86400)
        hour, used = second / 3600, (ts - self.START) / 3600
        sun = 6 * day + min(max(hour - 10, 0), 6)
        power = 3 + day / 10 if 10 <= hour < 16 else 0.0
        made, load, bought, sent = (counters * (1000 + kwh) for kwh in (3 * sun, used, used - sun, 2 * sun))
        data = readings(ts, power, 1.0, made, load, load - made)
        data["meters"][1].update(posLtea3phsumKwh=str(bought), negLtea3phsumKwh=str(sent))
        store.record_poll(self.conn, ts, "h", data)

    def log(self, days, counters=1.0):
        """Store the readings of the next ``days``."""
        start, self.end = self.end, self.end + int(days * 86400)
        for ts in range(start, self.end, 1200):
            self.read(ts, counters)

    def pull(self, busiest):
        """Store PG&E's hours, in which most goes out ``busiest`` hours after 10 AM."""
        hours = []
        for start in range(self.START, self.end, 3600):
            sun = (start - self.START) % 86400 // 3600 - 10
            sent = 3.0 - abs(sun - busiest) / 2 if 0 <= sun < 6 else 0.0
            hours.append({"start": start, "end": start + 3600, "net_kwh": 0.0 if sent else 1.0})
            hours[-1] |= {"imported_kwh": hours[-1]["net_kwh"], "exported_kwh": sent}
        store.upsert_utility_hours(self.conn, hours, self.end)

    def answers(self, conn):
        today = local_date(self.end, LA)
        with mock.patch.dict(scales._scale_cache, clear=True):
            charts = {
                (kind, back): api.history(conn, kind, today - timedelta(back), LA, today, self.HOUSEHOLD)
                for kind, back in (*((kind, 0) for kind in RANGES), ("week", 9), ("month", 20))
            }
            return {"now": api.now(conn, LA, self.end, household=self.HOUSEHOLD), **charts}

    def check(self):
        """The answers, once they are the same as from the copy."""
        with contextlib.closing(sqlite3.connect(":memory:")) as copy:
            self.conn.backup(copy)
            copy.row_factory = sqlite3.Row
            expected = self.answers(copy)
        answers = self.answers(self.conn)
        for name, answer in answers.items():
            self.assertEqual(answer, expected[name], name)
        return answers

    def test_a_growing_history(self):
        """With bad reads around the first of a month, an outage, and counters that start again at zero.

        At the first check, the last settled reading is one of the bad ones.
        """
        self.log(4.98)
        self.log(0.04, counters=0.01)
        self.log(7.99)
        self.check()
        self.log(0.4)
        self.end += 86400
        self.log(5)
        self.pull(busiest=2)
        for days in (4.5, 1, 1, 6):
            self.log(days, counters=0.001)
            self.check()
        self.assertGreater(past._past.cut, self.START + 20 * 86400)
        self.assertGreater(billing._past.until, date(2026, 10, 15))

    def test_readings_without_a_value_or_all_too_low(self):
        """Nothing is split off in the middle of them, also not at the end of a chart of the past."""
        self.log(9.4)
        for ts in range(self.end, self.end + 10 * 86400, 1200):
            self.read(ts)
            self.conn.execute("UPDATE meter_readings SET neg_kwh = NULL WHERE msmt = ?", (ts,))
            self.conn.execute("UPDATE site SET site_load_en = NULL WHERE ts = ?", (ts,))
        self.end += 10 * 86400
        for days, counters in ((1, 1), (6, 1), (3.2, 0.01), (2, 1), (5, 1), (5, 1)):
            self.log(days, counters=counters)
            self.check()
        self.assertGreater(billing._past.until, date(2026, 10, 15))

    def test_an_outage_longer_than_it_takes_to_settle(self):
        """The week after it still changes how its solar is shared out."""
        self.log(9.4)
        self.end += 10 * 86400
        self.log(0.2)
        self.pull(busiest=2)
        for _ in range(9):
            self.check()
            self.log(1)

    def test_what_changes_the_settled_past(self):
        """A PG&E pull with other hours for an outage, or a late reading."""
        self.log(9.4)
        self.end += 86400
        self.log(20)
        self.pull(busiest=2)
        answers = [self.check()]
        self.pull(busiest=5)
        answers.append(self.check())
        self.read(self.START + 5 * 86400 + 600, counters=1.001)
        answers.append(self.check())
        for before, after in itertools.pairwise(answers):
            self.assertNotEqual(before["lifetime", 0], after["lifetime", 0])
            self.assertNotEqual(before["month", 20], after["month", 20])

    def test_a_backup_in_the_databases_place(self):
        """What was logged since the backup is gone, and other readings have come instead."""
        self.log(2)
        with contextlib.closing(sqlite3.connect(":memory:")) as backup:
            self.conn.backup(backup)
            self.log(10)
            before = self.check()
            backup.backup(self.conn)
        self.end -= 9 * 86400
        self.log(12)
        self.assertNotEqual(before["lifetime", 0], self.check()["lifetime", 0])


class DaylightSavingTests(DatabaseTestCase):
    def test_day_totals_on_dst_days_follow_the_clock(self):
        for offset, (day, hours) in enumerate(
            ((date(2026, 3, 8), 23), (date(2026, 6, 10), 24), (date(2026, 11, 1), 25))
        ):
            with self.subTest(day=day):
                start = local_ts(day.year, day.month, day.day)
                base = offset * 100
                for i in range(hours * 12 + 1):
                    used = base + i / 12
                    self.poll(start + i * 300, pv_kw=0, load_kw=1, pv_en=10.0, load_en=used, net_en=used)
                data = api.history(self.conn, "day", day, LA, day)
                self.assertEqual(len(data["buckets"]), hours)
                self.assertAlmostEqual(data["totals"]["consumption"], hours)
                self.assertTrue(all(b["consumption"] == 1.0 for b in data["buckets"]))

    def test_dst_day_hour_labels(self):
        spring = [b["label"] for b in api.history(self.conn, "day", date(2026, 3, 8), LA, DAY)["buckets"]]
        self.assertEqual(spring[:3], ["12 AM", "1 AM", "3 AM"])
        fall = [b["label"] for b in api.history(self.conn, "day", date(2026, 11, 1), LA, DAY)["buckets"]]
        self.assertEqual(fall[:4], ["12 AM", "1 AM", "1 AM", "2 AM"])

    def test_no_next_day_into_the_future_on_dst_days(self):
        for today in (date(2026, 3, 8), date(2026, 11, 1)):
            with self.subTest(today=today):
                self.assertIsNone(api.history(self.conn, "day", today, LA, today)["next"])
                yesterday = today - timedelta(days=1)
                self.assertEqual(
                    api.history(self.conn, "day", yesterday, LA, today)["next"], today.isoformat()
                )


def daylight(panels):
    """A profile with ``panels`` (serial -> kW) from 7 AM to 6 PM and nothing at night."""
    return lambda ts: panels if 7 <= datetime.fromtimestamp(ts, LA).hour < 18 else {}


class PanelStatusTests(DatabaseTestCase):
    def fill_day(self, until, panels_fn, start=MIDNIGHT + 6 * 3600, step=300):
        life = self.life = getattr(self, "life", {})
        for ts in range(start, until + 1, step):
            panels = {}
            for sn, kw in panels_fn(ts).items():
                if kw is None:
                    continue
                life[sn] = life.get(sn, 1000.0) + kw * step / 3600
                panels[sn] = (kw, life[sn])
            total = sum(kw for kw, _ in panels.values())
            self.poll(ts, pv_kw=total, load_kw=1.0, pv_en=100 + ts / 1e6, load_en=50, net_en=0, panels=panels)

    def statuses(self, now_ts):
        return {p["sn"]: p["status"] for p in api.panels(self.conn, LA, now_ts)["panels"]}

    def test_all_normal(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3})
        self.assertEqual(self.statuses(NOON), {"A": "green", "B": "green"})

    def test_panel_idle_now_but_productive_recently_is_grey(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3, "C": 0.0 if ts > NOON - 1800 else 0.3})
        self.assertEqual(self.statuses(NOON)["C"], "grey")

    def test_night_means_resting_not_alarms(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3})
        evening = MIDNIGHT + 21 * 3600
        self.poll(evening, pv_kw=0.0, load_kw=1.0, pv_en=200, load_en=50, net_en=0)
        self.assertEqual(set(self.statuses(evening).values()), {"resting"})

    def test_panel_with_no_reading_today_has_unknown_energy(self):
        self.fill_day(MIDNIGHT - 3600, lambda ts: {"A": 0.3, "B": 0.3}, start=MIDNIGHT - 7200)
        self.fill_day(NOON, lambda ts: {"A": 0.3})
        cards = {p["sn"]: p for p in api.panels(self.conn, LA, NOON)["panels"]}
        self.assertIsNone(cards["B"]["today_kwh"])
        self.assertGreater(cards["A"]["today_kwh"], 1.0)

    def test_red_needs_24_hours_of_sunshine_without_output(self):
        fail_at = MIDNIGHT + 12 * 3600 - 3 * 86400

        def profile(ts):
            if not 7 <= datetime.fromtimestamp(ts, LA).hour < 18:
                return {}
            return {"A": 0.3, "B": 0.3, "C": 0.0 if ts >= fail_at else 0.3}

        self.fill_day(NOON, profile, start=fail_at - 86400)
        self.assertEqual(self.statuses(NOON)["C"], "red")

    def test_not_red_after_only_one_calendar_day_of_sunshine(self):
        def profile(ts):
            if not 7 <= datetime.fromtimestamp(ts, LA).hour < 18:
                return {}
            return {"A": 0.3, "B": 0.3, "C": 0.0 if ts >= NOON - 86400 else 0.3}

        self.fill_day(NOON, profile, start=NOON - 3 * 86400)
        self.assertEqual(self.statuses(NOON)["C"], "grey")

    def test_silent_panel_grey_until_48_hours_then_orange(self):
        last = NOON - 3600
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3, "C": 0.3 if ts <= last else None})
        self.assertEqual(self.statuses(NOON)["C"], "grey")
        self.fill_day(last + 47 * 3600, lambda ts: {"A": 0.3, "B": 0.3}, start=NOON + 300)
        self.assertEqual(self.statuses(last + 47 * 3600)["C"], "grey")
        self.fill_day(last + 49 * 3600, lambda ts: {"A": 0.3, "B": 0.3}, start=last + 47 * 3600 + 300)
        self.assertEqual(self.statuses(last + 49 * 3600)["C"], "orange")

    def test_stale_panel_shows_no_power(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3, "C": 0.3 if ts < NOON - 3600 else None})
        cards = {p["sn"]: p for p in api.panels(self.conn, LA, NOON)["panels"]}
        self.assertEqual(cards["C"]["power_w"], 0)

    def test_panel_reporting_power_with_a_stuck_counter_is_grey(self):
        for ts in range(MIDNIGHT + 6 * 3600, NOON + 1, 300):
            peers = 1000.0 + (ts - MIDNIGHT - 6 * 3600) * 0.3 / 3600
            panels = {"A": (0.3, peers), "B": (0.3, peers), "C": (0.3, 1000.0)}
            self.poll(ts, pv_kw=0.9, load_kw=1.0, pv_en=100 + ts / 1e6, load_en=50, net_en=0, panels=panels)
        self.assertEqual(self.statuses(NOON), {"A": "green", "B": "green", "C": "grey"})

    def test_red_after_24_hours_of_producing_time_with_slower_polls(self):
        fail_at = NOON - 3 * 86400
        healthy = daylight({"A": 0.3, "B": 0.3, "C": 0.3})
        failed = daylight({"A": 0.3, "B": 0.3, "C": 0.0})
        self.fill_day(fail_at - 600, healthy, start=fail_at - 86400, step=600)
        self.fill_day(NOON, failed, start=fail_at, step=600)
        self.assertEqual(self.statuses(NOON)["C"], "red")

    def test_sunrise_grace_keeps_a_known_fault(self):
        sunrise = MIDNIGHT + 7 * 3600
        healthy = daylight({"A": 0.3, "B": 0.3, "C": 0.3, "D": 0.3})
        broken = daylight({"A": 0.3, "B": 0.3, "C": 0.0, "D": 0.3})
        fail_at = sunrise - 3 * 86400
        silent_from = NOON - 3 * 86400
        self.fill_day(fail_at - 300, healthy, start=fail_at - 86400)
        self.fill_day(
            sunrise + 1800,
            lambda ts: {sn: kw for sn, kw in broken(ts).items() if sn != "D" or ts < silent_from},
            start=fail_at,
        )
        self.assertEqual(
            self.statuses(sunrise + 1800), {"A": "green", "B": "green", "C": "red", "D": "orange"}
        )

    def test_one_missing_solar_reading_does_not_restart_the_sunrise_grace(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3, "C": 0.3 if ts < NOON - 3600 else None})
        self.conn.execute("UPDATE site SET pv_p = NULL WHERE ts = ?", (NOON - 1800,))
        self.conn.commit()
        self.assertEqual(self.statuses(NOON)["C"], "grey")

    def test_a_panel_first_reading_has_no_energy_yet(self):
        self.fill_day(NOON - 300, lambda ts: {"A": 0.3, "B": 0.3})
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3, "N": 0.0}, start=NOON)
        cards = {p["sn"]: p for p in api.panels(self.conn, LA, NOON)["panels"]}
        self.assertIsNone(cards["N"]["today_kwh"])
        self.assertNotEqual(cards["N"]["status"], "red")

    def test_replaced_microinverter_takes_over_the_panel_number(self):
        swap = MIDNIGHT + 9 * 3600

        def profile(ts):
            return {"A": 0.3, "B": 0.3, "C" if ts < swap else "D": 0.3}

        self.fill_day(MIDNIGHT - 7 * 3600, daylight(profile(0)), start=MIDNIGHT - 17 * 3600)
        self.fill_day(MIDNIGHT + 17 * 3600, lambda ts: daylight(profile(ts))(ts), start=MIDNIGHT + 7 * 3600)
        later = NOON + 86400
        self.fill_day(later, daylight(profile(swap)), start=MIDNIGHT + 86400 + 7 * 3600)
        result = api.panels(self.conn, LA, later)
        self.assertEqual({p["sn"]: p["number"] for p in result["panels"]}, {"A": 1, "B": 2, "D": 3})
        self.assertEqual({p["status"] for p in result["panels"]}, {"green"})
        self.assertEqual(scales.system_floor_kwh(self.conn, "day"), 3 * scales.PANEL_RATED_KW)
        for order in (["C", "A"], ["D", "A"], ["gone", "C", "D", "A"]):
            result = api.panels(self.conn, LA, later, order)
            self.assertEqual(
                {p["sn"]: p["number"] for p in result["panels"]}, {"D": 1, "A": 2, "B": 3}, order
            )

    def test_a_replacement_takes_the_number_of_the_panel_it_replaced_not_a_long_dead_one(self):
        dead_from = NOON - 3 * 86400
        swap = MIDNIGHT + 9 * 3600

        def profile(ts):
            panels = {"B": 0.3, "C" if ts < swap else "D": 0.3}
            return {"A": 0.3, **panels} if ts < dead_from else panels

        self.fill_day(NOON + 86400, lambda ts: daylight(profile(ts))(ts), start=MIDNIGHT - 4 * 86400)
        result = api.panels(self.conn, LA, NOON + 86400)
        self.assertEqual({p["sn"]: p["number"] for p in result["panels"]}, {"A": 1, "B": 2, "D": 3})

    def test_a_new_serial_takes_over_only_after_a_day_of_silence(self):
        silent_from = MIDNIGHT + 9 * 3600
        appears = silent_from + 3 * 3600

        def profile(ts):
            panels = {"A": 0.3, "B": 0.3}
            if ts < silent_from:
                panels["C"] = 0.3
            if ts >= appears:
                panels["D"] = 0.3
            return panels

        self.fill_day(appears + 1800, profile, start=MIDNIGHT + 7 * 3600)
        result = api.panels(self.conn, LA, appears + 1800)
        self.assertEqual({p["sn"]: p["number"] for p in result["panels"]}, {"A": 1, "B": 2, "C": 3, "D": 4})
        self.assertEqual({p["sn"]: p["status"] for p in result["panels"]}["C"], "grey")
        later = silent_from + 25 * 3600
        self.fill_day(later, lambda ts: daylight(profile(ts))(ts), start=appears + 2100)
        result = api.panels(self.conn, LA, later)
        self.assertEqual({p["sn"]: p["number"] for p in result["panels"]}, {"A": 1, "B": 2, "D": 3})

    def test_fresh_panel_making_nothing_while_peers_produce_is_flagged(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3, "C": 0.0})
        self.assertIn(self.statuses(NOON)["C"], {"grey", "red"})

    def test_added_panel_gets_the_next_number(self):
        added = MIDNIGHT + 9 * 3600

        def profile(ts):
            return {"A": 0.3, "B": 0.3, "C": 0.3, **({"D": 0.3} if ts >= added else {})}

        self.fill_day(MIDNIGHT - 7 * 3600, daylight(profile(0)), start=MIDNIGHT - 17 * 3600)
        self.fill_day(NOON + 86400, lambda ts: daylight(profile(ts))(ts), start=MIDNIGHT + 7 * 3600)
        result = api.panels(self.conn, LA, NOON + 86400)
        self.assertEqual({p["sn"]: p["number"] for p in result["panels"]}, {"A": 1, "B": 2, "C": 3, "D": 4})
        self.assertEqual(scales.system_floor_kwh(self.conn, "day"), 4 * scales.PANEL_RATED_KW)

    def test_dusk_with_most_panels_silent_is_resting_not_grey(self):
        evening = MIDNIGHT + 19 * 3600

        def profile(ts):
            return {f"P{i}": (0.03 if i < 3 or ts < evening - 2400 else None) for i in range(10)}

        self.fill_day(evening, profile)
        self.assertEqual(api.panels(self.conn, LA, evening)["state"], "resting")
        self.assertEqual(set(self.statuses(evening).values()), {"resting"})

    def test_offline_logger_does_not_claim_night(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3})
        result = api.panels(self.conn, LA, NOON + 3 * 3600)
        self.assertEqual(result["state"], "offline")
        self.assertEqual({p["status"] for p in result["panels"]}, {"unknown"})
        self.assertIsNone(result["total_power_w"])

    def test_panel_numbers_are_stable_as_rankings_change(self):
        self.fill_day(MIDNIGHT + 9 * 3600, lambda ts: {"A": 0.1, "B": 0.3})
        first = {p["sn"]: p["number"] for p in api.panels(self.conn, LA, MIDNIGHT + 9 * 3600)["panels"]}
        self.fill_day(NOON, lambda ts: {"A": 0.5, "B": 0.05}, start=MIDNIGHT + 9 * 3600 + 300)
        second = {p["sn"]: p["number"] for p in api.panels(self.conn, LA, NOON)["panels"]}
        self.assertEqual(first, second)

    def test_sunrise_grace_then_grey(self):
        sunrise = MIDNIGHT + 6 * 3600
        self.fill_day(
            MIDNIGHT - 5 * 3600, lambda ts: {"A": 0.1, "B": 0.1, "C": 0.1}, start=MIDNIGHT - 6 * 3600
        )
        self.fill_day(sunrise + 1800, lambda ts: {"A": 0.1, "B": 0.1}, start=sunrise)
        self.assertEqual(self.statuses(sunrise + 1800)["C"], "waking")
        self.fill_day(sunrise + 3900, lambda ts: {"A": 0.1, "B": 0.1}, start=sunrise + 2100)
        self.assertEqual(self.statuses(sunrise + 3900)["C"], "grey")

    def test_panel_detail(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3})
        detail = api.panel_detail(self.conn, "A", LA, NOON)
        self.assertEqual(len(detail["daily"]), 7)
        self.assertAlmostEqual(detail["daily"][-1]["kwh"], 1.8, places=1)
        self.assertEqual(detail["peak_w_today"], 300)
        self.assertIsNone(detail["daily"][0]["kwh"])
        self.assertIsNone(detail["seven_day_average_kwh"])
        self.assertIsNone(api.panel_detail(self.conn, "missing", LA, NOON))

    def test_panel_detail_gap_day_is_empty(self):
        gap_day = DAY - timedelta(days=3)

        def profile(ts):
            moment = datetime.fromtimestamp(ts, LA)
            if moment.date() == gap_day or not 8 <= moment.hour < 16:
                return {}
            return {"A": 0.25}

        self.fill_day(NOON, profile, start=MIDNIGHT - 6 * 86400)
        daily = {d["date"]: d for d in api.panel_detail(self.conn, "A", LA, NOON)["daily"]}
        self.assertIsNone(daily[gap_day.isoformat()]["kwh"])
        self.assertAlmostEqual(daily[(gap_day + timedelta(days=1)).isoformat()]["kwh"], 2.0, places=1)

    def test_seven_day_average_uses_seven_full_days(self):
        def profile(ts):
            return {"A": 0.25} if 8 <= datetime.fromtimestamp(ts, LA).hour < 16 else {}

        self.fill_day(NOON, profile, start=MIDNIGHT - 8 * 86400)
        self.assertAlmostEqual(
            api.panel_detail(self.conn, "A", LA, NOON)["seven_day_average_kwh"], 2.0, places=1
        )

    def test_seven_day_average_counts_days_without_data(self):
        outage = MIDNIGHT - 4 * 86400
        silent_from = MIDNIGHT - 3 * 86400

        def profile(ts):
            if not 8 <= datetime.fromtimestamp(ts, LA).hour < 16:
                return {}
            return {"A": 0.25, "B": 0.25 if ts < silent_from else None}

        self.fill_day(outage - 300, profile, start=MIDNIGHT - 8 * 86400)
        self.life["A"] += 2.0
        self.fill_day(NOON, profile, start=outage + 86400)
        self.assertAlmostEqual(
            api.panel_detail(self.conn, "A", LA, NOON)["seven_day_average_kwh"], 2.0, places=2
        )
        self.assertAlmostEqual(
            api.panel_detail(self.conn, "B", LA, NOON)["seven_day_average_kwh"], 3 * 2.0 / 6, places=2
        )

    def test_seven_day_average_skips_days_the_logger_was_off(self):
        def profile(ts):
            return {"A": 0.25} if 8 <= datetime.fromtimestamp(ts, LA).hour < 16 else {}

        logger_off = MIDNIGHT - 6 * 86400
        self.fill_day(logger_off - 1, profile, start=MIDNIGHT - 8 * 86400)
        self.life["A"] += 5 * 2.0
        self.fill_day(NOON, profile, start=MIDNIGHT - 86400)
        self.assertAlmostEqual(
            api.panel_detail(self.conn, "A", LA, NOON)["seven_day_average_kwh"], 2.0, places=1
        )


class HistoryMoneyTests(DatabaseTestCase):
    """History with a household, over the billing ledger day (see ``tests.helpers.write_meter_days``)."""

    DAY = LEDGER_DAY

    def setUp(self):
        super().setUp()
        write_meter_days(self.conn)
        self.household = billing.Household(true_up_month="2027-01", baseline_territory="T", heat_source="B")

    def history(self, range_kind):
        return api.history(self.conn, range_kind, self.DAY, LA, self.DAY, self.household)

    def test_history_money_totals_add_up(self):
        data = self.history("month")
        totals = data["totals"]
        day = [b for b in data["buckets"] if b["net_cost"] is not None]
        self.assertEqual(len(day), 1)
        self.assertAlmostEqual(day[0]["net_cost"], totals["net_cost"])
        self.assertAlmostEqual(totals["fixed"], 0.79)
        expected_total = round(totals["net_cost"] - totals["baseline_credit"] + 0.79, 2)
        self.assertAlmostEqual(totals["total_cost"], expected_total)
        self.assertAlmostEqual(totals["net_cost"], totals["bought"] - totals["solar_credit"], delta=0.015)
        with_solar = totals["net_cost"] - totals["baseline_credit"]
        self.assertAlmostEqual(totals["savings"], totals["without_solar"] - with_solar, delta=0.015)
        empty = [b for b in data["buckets"] if b["net_cost"] is None]
        self.assertTrue(all(b["savings"] is None and b["without_solar"] is None for b in empty))

    def test_a_period_with_no_priced_hours_has_unknown_money_not_zero(self):
        data = api.history(self.conn, "month", date(2026, 9, 15), LA, self.DAY, self.household)
        self.assertEqual(
            {key: data["totals"][key] for key in billing.HISTORY_TOTAL_KEYS},
            dict.fromkeys(billing.HISTORY_TOTAL_KEYS),
        )
        self.assertEqual(
            list(data["totals"]),
            ["production", "consumption", "net", "energy_mix", *billing.HISTORY_TOTAL_KEYS],
        )
        for bucket in data["buckets"]:
            self.assertEqual(
                {key: bucket[key] for key in billing.BUCKET_MONEY_KEYS},
                dict.fromkeys(billing.BUCKET_MONEY_KEYS),
            )

    def test_a_failing_money_estimate_leaves_the_energy_alone(self):
        energy = api.history(self.conn, "day", self.DAY, LA, self.DAY)
        failing = mock.patch("solar_monitor.billing.bucket_money", side_effect=RuntimeError("boom"))
        with failing, self.assertLogs("solar_monitor.api", "ERROR"):
            self.assertEqual(self.history("day"), energy)

    def test_history_money_scale_fits_the_period(self):
        data = self.history("day")
        scale = data["scale"]
        priced = [b for b in data["buckets"] if b["net_cost"] is not None]
        tallest = max(max(b["without_solar"], b["net_cost"]) for b in priced)
        deepest = min(b["net_cost"] for b in priced)
        self.assertLess(deepest, 0)
        self.assertTrue(tallest <= scale["max_usd"] <= tallest * 1.2)
        self.assertTrue(deepest * 1.2 <= scale["min_usd"] <= deepest)
        empty = api.history(self.conn, "month", date(2026, 9, 15), LA, self.DAY, self.household)
        self.assertNotIn("max_usd", empty["scale"])

    def test_history_hourly_money_adds_up(self):
        data = self.history("day")
        hourly = [b["savings"] for b in data["buckets"] if b.get("savings") is not None]
        self.assertAlmostEqual(sum(hourly), data["totals"]["savings"], places=1)
        costs = [b["net_cost"] for b in data["buckets"] if b.get("net_cost") is not None]
        self.assertAlmostEqual(sum(costs), data["totals"]["net_cost"], places=1)


if __name__ == "__main__":
    unittest.main()
