"""Dashboard queries against a database filled through the real storage path."""

import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from solar_monitor import api, billing, store
from solar_monitor.api import scales
from tests.helpers import LA, LEDGER_DAY, DatabaseTestCase, local_ts, readings, write_ledger_day

DAY = date(2026, 6, 10)
MIDNIGHT = local_ts(2026, 6, 10)
NOON = MIDNIGHT + 12 * 3600


class ApiTestCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        api.clear_scale_cache()


class NowTests(ApiTestCase):
    def test_waiting_before_any_reading(self):
        self.assertEqual(api.now(self.conn, LA, NOON)["state"], "waiting")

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
        self.assertIn("Can't reach the solar system", result["message"])
        self.assertIsNone(result["solar_kw"])
        self.assertIsNone(result["grid_direction"])
        self.assertEqual(result["last_update"], NOON)

    def test_reading_just_inside_twenty_minutes_is_live(self):
        self.poll(NOON, pv_kw=3.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        result = api.now(self.conn, LA, NOON + 19 * 60)
        self.assertEqual(result["state"], "producing")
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


class HistoryTests(ApiTestCase):
    def test_day_history_totals_and_estimated_gap(self):
        self.poll(MIDNIGHT + 6 * 3600, pv_kw=1, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(MIDNIGHT + 6 * 3600 + 300, pv_kw=1, load_kw=1, pv_en=10.1, load_en=10.1, net_en=0.0)
        self.poll(MIDNIGHT + 14 * 3600, pv_kw=1, load_kw=1, pv_en=15.1, load_en=13.1, net_en=-2.0)
        data = api.history(self.conn, "day", DAY, LA, DAY)
        self.assertAlmostEqual(data["totals"]["production"], 5.1)
        self.assertTrue(data["totals"]["estimated"])
        estimated = [b for b in data["buckets"] if b["estimated"]]
        self.assertEqual(len(estimated), 1)
        self.assertEqual(estimated[0]["label"], "1 PM")
        self.assertIsNone(data["next"])
        self.assertEqual(data["prev"], "2026-06-09")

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


class EnergyIntegrityTests(ApiTestCase):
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

    def test_bad_read_just_before_midnight_does_not_inflate_the_next_day(self):
        for i, value in enumerate([1000.0, 1000.0, 0.0]):
            self.poll(MIDNIGHT - 900 + i * 300, pv_kw=0, load_kw=1, pv_en=value, load_en=50, net_en=0)
        for i in range(1, 4):
            self.poll(MIDNIGHT + i * 300, pv_kw=0, load_kw=1, pv_en=1000.0, load_en=50, net_en=0)
        self.assertAlmostEqual(api.history(self.conn, "day", DAY, LA, DAY)["totals"]["production"], 0.0)


class FixedScaleTests(ApiTestCase):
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

    def test_gap_lumps_do_not_stretch_the_hourly_scale(self):
        self.poll(MIDNIGHT + 6 * 3600, pv_kw=1, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(MIDNIGHT + 6 * 3600 + 300, pv_kw=1, load_kw=1, pv_en=10.1, load_en=10.1, net_en=0.0)
        self.poll(MIDNIGHT + 14 * 3600, pv_kw=1, load_kw=1, pv_en=30.1, load_en=13.1, net_en=-17.0)
        self.poll(MIDNIGHT + 14 * 3600 + 300, pv_kw=1, load_kw=1, pv_en=30.2, load_en=13.2, net_en=-17.0)
        scale = api.history(self.conn, "day", DAY, LA, DAY)["scale"]["max_kwh"]
        self.assertLess(scale, 2.0)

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
        expected = {"day": 3.2, "month": 19.2, "year": 595.2, "lifetime": 5440.0}
        for range_kind, kwh in expected.items():
            with self.subTest(range_kind=range_kind):
                scale = api.history(self.conn, range_kind, DAY, LA, DAY)["scale"]["max_kwh"]
                self.assertAlmostEqual(scale, kwh, places=1)


class ScaleCacheTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.poll(NOON, pv_kw=1, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(NOON + 300, pv_kw=1, load_kw=1, pv_en=10.1, load_en=10.1, net_en=0.0)
        self.clock = mock.patch.object(scales.time, "monotonic", return_value=1000.0).start()
        self.addCleanup(mock.patch.stopall)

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

    def test_clear_scale_cache(self):
        api.history(self.conn, "day", DAY, LA, DAY)
        self.assertTrue(scales._scale_cache)
        api.clear_scale_cache()
        self.assertFalse(scales._scale_cache)


class DaylightSavingTests(ApiTestCase):
    def test_no_next_day_into_the_future_on_dst_days(self):
        for today in (date(2026, 3, 8), date(2026, 11, 1)):
            with self.subTest(today=today):
                self.assertIsNone(api.history(self.conn, "day", today, LA, today)["next"])
                yesterday = today - timedelta(days=1)
                self.assertEqual(
                    api.history(self.conn, "day", yesterday, LA, today)["next"], today.isoformat()
                )


class PanelStatusTests(ApiTestCase):
    def fill_day(self, until, panels_fn, start=MIDNIGHT + 6 * 3600):
        life = {}
        for ts in range(start, until + 1, 300):
            panels = {}
            for sn, kw in panels_fn(ts).items():
                if kw is None:
                    continue
                life[sn] = life.get(sn, 1000.0) + kw * 300 / 3600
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

    def test_fresh_panel_with_no_energy_today_while_peers_produce_is_flagged(self):
        self.fill_day(NOON, lambda ts: {"A": 0.3, "B": 0.3, "C": 0.0})
        self.assertIn(self.statuses(NOON)["C"], ("grey", "red"))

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


class HistoryMoneyTests(ApiTestCase):
    """History with a household, over the billing ledger day (see ``tests.helpers.write_ledger_day``)."""

    DAY = LEDGER_DAY

    def setUp(self):
        super().setUp()
        write_ledger_day(self.conn)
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
        self.assertAlmostEqual(totals["total_cost"], round(totals["net_cost"] + 0.79, 2))
        parts = totals["bought"] - totals["solar_credit"] - totals["baseline_credit"]
        self.assertAlmostEqual(totals["net_cost"], parts, delta=0.015)
        self.assertAlmostEqual(totals["savings"], totals["without_solar"] - totals["net_cost"], delta=0.015)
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
            ["production", "consumption", "net", "energy_mix", "estimated", *billing.HISTORY_TOTAL_KEYS],
        )
        for bucket in data["buckets"]:
            self.assertEqual(
                {key: bucket[key] for key in billing.BUCKET_MONEY_KEYS},
                dict.fromkeys(billing.BUCKET_MONEY_KEYS),
            )

    def test_history_has_a_money_scale(self):
        self.assertNotIn("max_usd", self.history("day")["scale"])
        start = local_ts(2026, 11, 10, 12)
        for step in range(13):
            self.conn.execute(
                "INSERT INTO site (ts, source, pv_en, net_en, site_load_en) VALUES (?, 'livedata', ?, ?, ?)",
                (start + step * 300, 100 + step * 0.5, 50 - step * 0.4, 20 + step * 0.1),
            )
        self.conn.commit()
        api.clear_scale_cache()
        data = self.history("day")
        top_rate = 0.52240
        self.assertAlmostEqual(data["scale"]["max_usd"], round(data["scale"]["max_kwh"] * top_rate, 2))
        biggest_export = 12 * 0.4
        self.assertGreater(biggest_export, data["scale"]["max_kwh"] / 2)
        self.assertAlmostEqual(data["scale"]["min_usd"], round(-biggest_export * top_rate, 2))

    def test_history_hourly_money_adds_up(self):
        data = self.history("day")
        hourly = [b["savings"] for b in data["buckets"] if b.get("savings") is not None]
        self.assertAlmostEqual(sum(hourly), data["totals"]["savings"], places=1)
        costs = [b["net_cost"] for b in data["buckets"] if b.get("net_cost") is not None]
        self.assertAlmostEqual(sum(costs), data["totals"]["net_cost"], places=1)


if __name__ == "__main__":
    unittest.main()
