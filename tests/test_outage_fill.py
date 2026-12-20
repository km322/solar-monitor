"""Logger outages filled with PG&E's hourly data (``outage_fill``), and every place the fill shows.

``FillOutageTests`` set a few PG&E hours by hand, with the panels' power the day before setting each
hour's solar cap. ``DaysTestCase.write`` logs Nov 10-12, 2026 every 5 minutes around an outage, with
PG&E's hours 2% above the PVS. ``ScenarioTests`` use an outage on Nov 11 from 7:45 AM to 4:10 PM: its
whole hours, 8 AM to 4 PM, are filled; 7 AM and 4 PM, logged for a few minutes, stay estimated.
"""

import json
import math
import random
import unittest
from datetime import date, datetime

from solar_monitor import api, billing, outage_fill, store
from solar_monitor.api import common, history_view, pge_view
from solar_monitor.energy import SITE_MAX_KW, Bucket, local_date, midnight, span_buckets
from solar_monitor.outage_fill import (
    CAP_NOISE_KWH,
    HOUR_LOOKBACK_SECONDS,
    SLACK_KWH,
    Piece,
    add_pieces,
    fill_outage,
)
from tests.helpers import LA, DatabaseTestCase, local_ts, readings

HOUR = 3600
DAY = 86400
NOV_11 = local_ts(2026, 11, 11)
FIRST_DAY, OUTAGE_DAY, LAST_DAY = date(2026, 11, 10), date(2026, 11, 11), date(2026, 11, 12)
OUTAGE_HOURS, WHOLE_HOURS, EDGE_HOURS = list(range(7, 17)), list(range(8, 16)), [7, 16]
SOLAR = {8: 0.5, 9: 1.5, 10: 2.5, 11: 3.0, 12: 3.0, 13: 2.5, 14: 1.5, 15: 0.5}
HOUSEHOLD = billing.Household(baseline_territory="T", heat_source="B")


def at(hour: int, minute: int = 0, day: int = NOV_11) -> int:
    """Unix time of ``hour``:``minute`` on Nov 11, 2026, or on the day that starts at ``day``."""
    return day + hour * HOUR + minute * 60


def write_pge(conn, start: int, hours: list, split: bool = True) -> None:
    """PG&E hours from ``start``, one per ``(bought, sent out)``; ``split=False`` keeps only the net."""
    rows = [
        {
            "start": start + i * HOUR,
            "end": start + (i + 1) * HOUR,
            "net_kwh": bought - sent,
            "imported_kwh": bought if split else None,
            "exported_kwh": sent if split else None,
        }
        for i, (bought, sent) in enumerate(hours)
    ]
    store.upsert_utility_hours(conn, rows, fetched=0)


def truth(hour: int) -> dict[str, float]:
    """What the house made, used, bought and sent out in one local hour of ``DaysTestCase`` (kWh)."""
    solar = SOLAR.get(hour, 0.0)
    home = 1.0 if 7 <= hour < 18 else 2.0 if 18 <= hour < 22 else 0.6
    return {"solar": solar, "home": home, "imported": max(home - solar, 0), "exported": max(solar - home, 0)}


class FillOutageTests(DatabaseTestCase):
    def assertFilled(self, pieces, t0, t1, solar, slack=0.0, **totals):
        """The pieces run from ``t0`` to ``t1`` without a hole and add up to the totals; none is below
        zero, and each has at least as much solar as it sent out (but for ``slack``)."""
        self.assertIsNotNone(pieces)
        self.assertEqual([p.start for p in pieces] + [t1], [t0] + [p.end for p in pieces])
        self.assertAlmostEqual(sum(p.solar for p in pieces), solar, places=9)
        for name, total in totals.items():
            self.assertAlmostEqual(sum(getattr(p, name) for p in pieces), total, places=9, msg=name)
        for p in pieces:
            self.assertGreaterEqual(min(p.solar, p.imported, p.exported), 0.0)
            self.assertGreaterEqual(p.solar, p.exported - slack - 1e-9)

    def sun(self, ts: int, kw: float) -> None:
        self.poll(ts, pv_kw=kw, load_kw=1.0, pv_en=100.0, load_en=100.0, net_en=0.0)

    def forget(self) -> None:
        """Forget PG&E's hours and every reading."""
        for table in ("utility_hours", "site"):
            self.conn.execute(f"DELETE FROM {table}")

    def fill(self, first, pge, kws, solar, grid):
        """An outage over PG&E's ``pge`` hours from ``first`` o'clock, the panels making ``kws`` at half
        past each the day before; ``grid`` is the PVS's (bought, sent out) or its net. Each hour's solar."""
        self.forget()
        write_pge(self.conn, at(first), pge)
        for index, kw in enumerate(kws):
            self.sun(at(first + index, 30, NOV_11 - DAY), kw)
        t0, t1 = at(first), at(first + len(pge))
        totals = {"imported": grid[0], "exported": grid[1]} if isinstance(grid, tuple) else {"net": grid}
        pieces = fill_outage(self.conn, t0, t1, solar, **totals)
        if pieces is None:
            return None
        self.assertFilled(pieces, t0, t1, solar, max(0, sum(p.exported for p in pieces) - solar), **totals)
        return [round(p.solar, 6) for p in pieces]

    def test_the_pieces_keep_the_totals_in_both_grid_modes(self):
        write_pge(self.conn, at(9), [(1.0, 0.0), (0.2, 1.5), (0.0, 3.0), (0.0, 2.5), (0.8, 0.0)])
        for hour in range(9, 14):
            self.sun(at(hour, 30, NOV_11 - DAY), 3.0)
        t0, t1 = at(9, 20), at(13, 40)
        for solar in (10.0, 15.0):
            for totals in ({"imported": 1.1, "exported": 6.3}, {"net": -5.2}):
                with self.subTest(solar=solar, **totals):
                    pieces = fill_outage(self.conn, t0, t1, solar, **totals)
                    self.assertFilled(pieces, t0, t1, solar, **totals)
                    self.assertEqual([p.whole for p in pieces], [False, True, True, True, False])

    def test_only_whole_clock_hours_are_filled(self):
        write_pge(self.conn, at(1), [(0.6, 0.0)] * 4)
        for t0, t1, whole in (
            (at(2, 10), at(2, 50), None),
            (at(1, 30), at(2, 30), None),
            (at(2) + 1, at(3), None),
            (at(2), at(3), [True]),
            (at(1, 20), at(4, 40), [False, True, True, False]),
        ):
            with self.subTest(t0=t0, t1=t1):
                kwh = 0.6 * (t1 - t0) / HOUR
                pieces = fill_outage(self.conn, t0, t1, 0.0, net=kwh)
                if whole is not None:
                    self.assertFilled(pieces, t0, t1, 0.0, net=kwh)
                self.assertEqual(pieces and [p.whole for p in pieces], whole)

    def test_worked_cases(self):
        """Solar between what went out and the caps, at one home level; None where PVS and PG&E disagree."""
        both, sky, room = (
            [(0.4, 1), (0.3, 2), (0.6, 0.5)],
            [(0.5, 0), (0, 2), (0.5, 0)],
            [(0, 2), (1, 0), (3, 0)],
        )
        dawn, night, sent = [(1, 0)] * 3, [(0.5, 0)] * 3, [(0, 2), (0, 3), (0, 2)]
        mixed, trace, long_night = (
            [(1, 0), (0, 1), (0.5, 0.5)],
            [(0.5, 0.01), (0.5, 0), (0.5, 0.01)],
            [(0.6, 0)] * 12,
        )
        short = 7 - SLACK_KWH
        for name, first, pge, kws, solar, grid, expected in (
            ("at least what was sent out", 10, both, [4] * 3, 3.5, (1.3, 3.5), [1, 2, 0.5]),
            ("one home level", 11, sky, [0.8, 4, 0.8], 3, (1, 2), [1 / 6, 8 / 3, 1 / 6]),
            ("the level against the caps", 11, sky, [0.8, 4, 0.8], 5, (1, 2), [0.8, 3.4, 0.8]),
            ("Dec 9 dawn: no more than its cap", 7, dawn, [0.05, 1, 2], 2, (3, 0), [0.05, 0.975, 0.975]),
            ("a dim dawn cap takes the rest", 7, [(1, 0)], [0.045], 0.1, (1, 0), [0.1]),
            ("beyond the room, by the caps", 9, dawn, [0.5, 1, 0.5], 4, (3, 0), [1, 2, 1]),
            ("just under the room", 10, room, [1, 2, 2], 6 - 1e-9, (4, 2), [2, 2, 2]),
            ("just over the room", 10, room, [1, 2, 2], 6 + 1e-9, (4, 2), [2, 2, 2]),
            ("well over the room", 10, room, [1, 2, 2], 10, (4, 2), [2.8, 3.6, 3.6]),
            ("no readings: only hours that sent out", 11, sky, [], 3, (1, 2), [0, 3, 0]),
            ("no readings, more: by what went out", 9, mixed, [], 3, (1.5, 1.5), [0, 2, 1]),
            ("less solar than sent out", 10, sent, [], short - 1e-4, (0, 7), None),
            ("less by the slack", 10, sent, [], short, (0, 7), [v * short / 7 for v in (2, 3, 2)]),
            ("the PVS sent out at night", 1, night, [], 0, (1.5, 0.5), None),
            ("the PVS's net sent out at night", 1, night, [], 0, -0.5, None),
            ("the PVS bought, PG&E saw only exports", 11, [(0, 2)] * 2, [5, 5], 5, (0.5, 4), None),
            ("solar without sun", 1, night, [], 0.2, (1.5, 0), None),
            ("solar where the days around made none", 1, night, [CAP_NOISE_KWH / 2] * 3, 0.2, (1.5, 0), None),
            ("counter noise without sun: by time", 1, night, [], SLACK_KWH, 1.5, [SLACK_KWH / 3] * 3),
            ("trace exports at night draw no solar", 1, trace, [], 1, (1.5, 0.02), None),
            ("a long night lets more creep through", 18, long_night, [], 0.1, (7.2, 0), [0.1 / 12] * 12),
            ("but no more than its slack", 18, long_night, [], 0.13, (7.2, 0), None),
        ):
            with self.subTest(name):
                shares = self.fill(first, pge, kws, solar, grid)
                self.assertEqual(shares, expected and [round(v, 6) for v in expected])

    def test_the_net_alone_keeps_each_way_pge_saw(self):
        """At night the PVS's net can be below PG&E's (Dec 11): nothing goes out where PG&E saw none."""
        write_pge(self.conn, at(1), [(1.0, 0.0)] * 3)
        for net in (2.5, 3.5):
            pieces = fill_outage(self.conn, at(1), at(4), 0.0, net=net)
            self.assertFilled(pieces, at(1), at(4), 0.0, imported=net, exported=0.0)
        write_pge(self.conn, at(11), [(1.0, 0.0), (0.0, 3.0)])
        pieces = fill_outage(self.conn, at(11), at(13), 4.0, net=-1.5)
        self.assertFilled(pieces, at(11), at(13), 4.0, imported=1.125, exported=2.625)

    def test_hours_without_pges_split_take_it_from_their_net(self):
        write_pge(self.conn, at(10), [(1.0, 0.0), (0.0, 2.0), (0.0, 3.0), (0.5, 0.0)], split=False)
        pieces = fill_outage(self.conn, at(10), at(14), 6.0, imported=1.5, exported=5.0)
        self.assertFilled(pieces, at(10), at(14), 6.0, imported=1.5, exported=5.0)
        self.assertEqual([round(p.exported, 9) for p in pieces], [0.0, 2.0, 3.0, 0.0])

    def test_none_unless_pge_has_every_hour_with_sound_numbers(self):
        good = {"net_kwh": 1.0, "imported_kwh": 1.0, "exported_kwh": 0.0}
        no_split = {"imported_kwh": None, "exported_kwh": None}
        for name, hour, change in (
            ("first hour missing", 1, None),
            ("an hour missing", 2, None),
            ("last hour missing", 3, None),
            ("net unknown", 2, {**no_split, "net_kwh": None}),
            ("bought below zero", 2, {"imported_kwh": -0.5, "net_kwh": -0.5}),
            ("bought not finite", 2, {"imported_kwh": math.inf}),
            ("net not finite", 2, {"net_kwh": math.inf}),
            ("net not finite, no split", 2, {**no_split, "net_kwh": -math.inf}),
            ("overlapping", 0, {"start": at(1, 30), "end": at(2, 30)}),
            ("sound", 2, {}),
        ):
            with self.subTest(name):
                self.forget()
                rows = {h: {"start": at(h), "end": at(h + 1), **good} for h in (1, 2, 3)}
                if change is None:
                    del rows[hour]
                else:
                    rows[hour] = {**rows.get(hour, good), **change}
                store.upsert_utility_hours(self.conn, list(rows.values()), fetched=0)
                pieces = fill_outage(self.conn, at(1), at(4), 0.0, net=3.0)
                self.assertEqual(pieces is None, name != "sound")

    def test_none_for_totals_that_make_no_sense(self):
        write_pge(self.conn, at(1), [(1.0, 0.0)] * 3)
        for args, totals in (
            ((at(4), at(1), 0.0), {"net": 3.0}),
            ((at(1), at(4), -0.1), {"net": 3.0}),
            ((at(1), at(4), math.nan), {"net": 3.0}),
            ((at(1), at(4), 0.0), {"imported": 3.0, "exported": math.inf}),
        ):
            with self.subTest(args=args, **totals):
                self.assertIsNone(fill_outage(self.conn, *args, **totals))

    def test_a_cap_is_what_the_panels_made_then_on_nearby_days(self):
        """The day's mean power over the hour, the second best of three days or more, at most the site's."""
        write_pge(self.conn, at(10), [(1.0, 0.0)])
        slices = outage_fill._pge_slices(self.conn, at(10), at(11))
        before = NOV_11 - DAY
        for name, sun, cap in (
            ("the mean of the day before", {at(10, 10, before): 0.2, at(10, 40, before): 1.0}, 0.6),
            ("a week after", {at(10, 30, NOV_11 + 7 * DAY): 0.6}, 0.6),
            ("eight days before", {at(10, 30, NOV_11 - 8 * DAY): 0.6}, None),
            ("another time of day", {at(14, 30, before): 0.6}, None),
            ("the outage's own day", {at(10, 30): 0.6}, None),
            ("under the noise", {at(10, 30, before): CAP_NOISE_KWH * 0.99}, 0.0),
            ("a spike", {at(10, 30, before): 1000.0}, SITE_MAX_KW),
            (
                "second best of three",
                {at(10, 30, before + d * DAY): kw for d, kw in ((0, 1), (3, 5), (-2, 2))},
                2,
            ),
        ):
            with self.subTest(name):
                self.conn.execute("DELETE FROM site")
                for ts, kw in sun.items():
                    self.sun(ts, kw)
                found = outage_fill._solar_caps(self.conn, slices, at(10), at(11))[0]
                self.assertEqual(found if found is None else round(found, 9), cap)

    def test_the_sun_keeps_its_time_of_day_across_the_clock_change(self):
        """10:30 AM on Oct 31 (daylight time) and 9:30 AM on Nov 2 (standard time) share one UTC time."""
        nov_2 = local_ts(2026, 11, 2)
        write_pge(self.conn, at(9, day=nov_2), [(1.0, 0.0)] * 3)
        self.sun(local_ts(2026, 10, 31, 10, 30), 1.0)
        pieces = fill_outage(self.conn, at(9, day=nov_2), at(12, day=nov_2), 0.6, imported=3.0, exported=0.0)
        self.assertEqual([round(p.solar, 9) for p in pieces], [0.6, 0.0, 0.0])

    def test_the_pge_lookup_is_bounded_by_the_primary_key(self):
        """It finds the hour an outage starts in, but reads no row ``HOUR_LOOKBACK_SECONDS`` before it."""
        write_pge(self.conn, at(1) - 30 * HOUR, [(0.5, 0.0)] * 32)
        statements = []
        self.conn.set_trace_callback(statements.append)
        pieces = fill_outage(self.conn, at(1, 59), at(3), 0.0, imported=0.51, exported=0.0)
        self.conn.set_trace_callback(None)
        self.assertEqual([p.whole for p in pieces], [False, True])
        lookup = next(s for s in statements if "FROM utility_hours" in s)
        plan = " ".join(row[3] for row in self.conn.execute("EXPLAIN QUERY PLAN " + lookup))
        self.assertIn("USING INTEGER PRIMARY KEY (rowid>? AND rowid<?)", plan)
        self.forget()
        long_row = {"start": at(1) - HOUR_LOOKBACK_SECONDS, "end": at(3), "net_kwh": 1.0}
        store.upsert_utility_hours(self.conn, [long_row], fetched=0)
        self.assertIsNone(fill_outage(self.conn, at(1), at(2), 0.0, net=0.1))

    def test_random_outages_keep_their_totals_and_bounds(self):
        rng = random.Random(20261211)
        for _ in range(100):
            self.forget()
            count, first = rng.randint(1, 6), rng.randint(0, 18)
            hours = [(rng.uniform(0, 2), rng.choice((0.0, rng.uniform(0, 3)))) for _ in range(count)]
            write_pge(self.conn, at(first), hours)
            for hour in range(first, first + count):
                if rng.random() < 0.6:
                    self.sun(at(hour, 30, NOV_11 + rng.choice((-7, -1, 1, 7)) * DAY), rng.uniform(0, 3))
            t0, t1 = at(first) + rng.choice((0, 600, 1500)), at(first + count) - rng.choice((0, 900, 1800))
            shares = [max(0, min(at(h + 1), t1) - max(at(h), t0)) / HOUR for h in range(first, first + count)]
            seen_in = sum(s * h[0] for s, h in zip(shares, hours, strict=True))
            seen_out = sum(s * h[1] for s, h in zip(shares, hours, strict=True))
            solar = seen_out * 1.2 + rng.uniform(0, 4)
            if rng.random() < 0.5:
                totals = {
                    "imported": seen_in * rng.uniform(0.8, 1.2),
                    "exported": seen_out * rng.uniform(0.8, 1.1),
                }
            else:
                totals = {"net": (seen_in - seen_out) * rng.uniform(0.8, 1.2)}
            pieces = fill_outage(self.conn, t0, t1, solar, **totals)
            if 1.0 not in shares:
                self.assertIsNone(pieces)
            elif pieces is not None:
                self.assertFilled(pieces, t0, t1, solar, **totals)
                self.assertEqual([p.whole for p in pieces], [s == 1.0 for s in shares if s > 0])

    def test_add_pieces_leaves_out_pieces_outside_the_buckets(self):
        buckets = [Bucket(HOUR, 2 * HOUR, "b")]
        pieces = [Piece(0, HOUR, 1, 0, 0, True), Piece(2 * HOUR, 3 * HOUR, 1, 0, 0, True)]
        add_pieces({(0, 3 * HOUR): pieces}, buckets, {"production": "solar"})
        self.assertEqual((buckets[0].values, buckets[0].has_data), ({}, False))


class DaysTestCase(DatabaseTestCase):
    def write(self, t0: int, t1: int) -> None:
        """Readings every 5 minutes over Nov 10-12 as ``truth`` gives each hour, with the consumption meter's
        gross counters, but none strictly inside ``t0``-``t1``; and PG&E's hours, 2% above."""
        start = midnight(FIRST_DAY, LA)
        pv, load, imported, exported = 1000.0, 2000.0, 500.0, 300.0
        for step in range(3 * 288 + 1):
            ts = start + step * 300
            if step:
                hour = truth(datetime.fromtimestamp(ts - 300, LA).hour)
                pv, load = pv + hour["solar"] / 12, load + hour["home"] / 12
                imported, exported = imported + hour["imported"] / 12, exported + hour["exported"] / 12
            if not t0 < ts < t1:
                now = truth(datetime.fromtimestamp(ts, LA).hour)
                data = readings(ts, now["solar"], now["home"], pv, load, load - pv)
                data["meters"][1].update(posLtea3phsumKwh=str(imported), negLtea3phsumKwh=str(exported))
                store.record_poll(self.conn, ts, "h", data)
        hours = [truth(datetime.fromtimestamp(start + i * HOUR, LA).hour) for i in range(72)]
        write_pge(self.conn, start, [(h["imported"] * 1.02, h["exported"] * 1.02) for h in hours])

    def history(self, range_kind: str = "day", household=None) -> list[dict]:
        return api.history(self.conn, range_kind, OUTAGE_DAY, LA, LAST_DAY, household)["buckets"]

    def snapshot(self):
        """Hourly and daily energy buckets over Nov 10-12, their covered seconds, and billing's hours."""
        hourly, daily = (span_buckets(span, FIRST_DAY, LAST_DAY, LA) for span in ("day", "month"))
        covered = [common.fill_site_buckets(self.conn, buckets) for buckets in (hourly, daily)]
        return (
            hourly,
            daily,
            covered,
            billing.hours(self.conn, billing.Tariff(HOUSEHOLD), LA, FIRST_DAY, LAST_DAY),
        )


class ScenarioTests(DaysTestCase):
    def setUp(self):
        super().setUp()
        self.write(at(7, 45), at(16, 10))

    def test_whole_hours_are_filled_and_the_edges_estimated(self):
        for hour, bucket in enumerate(self.history()):
            with self.subTest(hour=hour):
                self.assertEqual(
                    (bucket["estimated"], bucket["complete"]), (hour in EDGE_HOURS, hour not in EDGE_HOURS)
                )
                self.assertAlmostEqual(bucket["production"], truth(hour)["solar"], delta=0.05)
                self.assertAlmostEqual(bucket["consumption"], truth(hour)["home"], delta=0.05)
                shown = {key: bucket[key] for key in history_view.FILLED_SERIES}
                filled = shown if hour in WHOLE_HOURS else None
                self.assertEqual(bucket["filled"], filled)
        days = [b for b in self.history("week") if b["filled"]]
        self.assertEqual([local_date(b["start"], LA) for b in days], [OUTAGE_DAY])
        self.assertAlmostEqual(days[0]["filled"]["production"], sum(SOLAR.values()), places=5)

    def test_the_fill_only_moves_energy_between_hours(self):
        hourly, daily, _, priced = self.snapshot()
        self.conn.execute("DELETE FROM utility_hours")
        lumped_hourly, lumped_daily, _, spread = self.snapshot()
        for after, before in [
            *zip(daily, lumped_daily, strict=True),
            *zip(hourly, lumped_hourly, strict=True),
        ]:
            if after.end - after.start > HOUR or local_date(after.start, LA) != OUTAGE_DAY:
                for series in common.SITE_SERIES:
                    self.assertAlmostEqual(
                        after.values.get(series, 0), before.values.get(series, 0), places=9
                    )
        for name in ("solar", "imported", "exported"):
            self.assertAlmostEqual(
                sum(getattr(h, name) for h in priced), sum(getattr(h, name) for h in spread), places=9
            )

    def test_without_every_pge_hour_the_outage_stays_as_before(self):
        self.conn.execute("DELETE FROM utility_hours WHERE start = ?", (at(12),))
        with_hole = self.snapshot()
        self.conn.execute("DELETE FROM utility_hours")
        self.assertEqual(self.snapshot(), with_hole)

    def test_money_prices_filled_hours_from_pges_import_and_export(self):
        priced = billing.hours(self.conn, billing.Tariff(HOUSEHOLD), LA, OUTAGE_DAY, OUTAGE_DAY)
        for item in priced:
            hour = datetime.fromtimestamp(item.start, LA).hour
            with self.subTest(hour=hour):
                self.assertEqual((item.estimated, item.filled), (hour in EDGE_HOURS, hour in WHOLE_HOURS))
                for name in ("solar", "imported", "exported"):
                    self.assertAlmostEqual(getattr(item, name), truth(hour)[name], places=6, msg=name)
        buckets = self.history("day", HOUSEHOLD)
        json.dumps(buckets, allow_nan=False)
        for hour, bucket in enumerate(buckets):
            money = {key: bucket[key] for key in billing.FILLED_MONEY_KEYS} if hour in WHOLE_HOURS else None
            self.assertEqual((bucket["money_filled"], bucket["money_estimated"]), (money, hour in EDGE_HOURS))
        day = next(b for b in self.history("week", HOUSEHOLD) if b["money_filled"])
        for key in billing.FILLED_MONEY_KEYS:
            self.assertAlmostEqual(
                day["money_filled"][key], sum(getattr(h, key) for h in priced if h.filled), delta=0.005
            )

    def test_filling_writes_nothing_to_the_database(self):
        before = self.conn.total_changes
        for range_kind in ("day", "week", "month", "year", "lifetime"):
            self.history(range_kind, HOUSEHOLD)
        pge_view.pge_report(self.conn, LA, local_ts(2026, 11, 13, 12), {"state": "idle"}, HOUSEHOLD)
        self.assertEqual(self.conn.total_changes, before)

    def test_the_check_against_pge_never_compares_filled_hours(self):
        report = pge_view.pge_report(self.conn, LA, local_ts(2026, 11, 13, 12), {"state": "idle"}, HOUSEHOLD)
        self.assertEqual((report["summary"]["estimated"], report["summary"]["flagged"]), (10, 0))
        hours = pge_view.pvs_hours(self.conn, LA, FIRST_DAY, LAST_DAY)
        self.assertEqual(
            [datetime.fromtimestamp(t, LA).hour for t, h in hours.items() if h["estimated"]], OUTAGE_HOURS
        )


class OtherOutageTests(DaysTestCase):
    def test_a_40_minute_night_outage_is_not_filled(self):
        self.write(at(2, 10), at(2, 50))
        filled = self.snapshot()
        self.conn.execute("DELETE FROM utility_hours")
        self.assertEqual(self.snapshot(), filled)
        self.assertEqual([b.start for b in filled[0] if b.estimated], [at(2)])

    def test_an_outage_from_10_20_to_1_40_fills_11_and_12_only(self):
        self.write(at(10, 20), at(13, 40))
        buckets = self.history("day", HOUSEHOLD)
        for key in ("filled", "money_filled", "estimated", "money_estimated"):
            hours = [11, 12] if key.endswith("filled") else [10, 13]
            self.assertEqual([h for h, b in enumerate(buckets) if b[key]], hours, key)
        self.assertEqual([h for h, b in enumerate(buckets) if not b["complete"]], [10, 13])

    def test_both_1_am_hours_of_the_night_clocks_go_back_get_their_own_share(self):
        """Logged Oct 31 10 PM to Nov 1 6 AM, 0.1 kWh more each hour, but not 12:30-3:30 (both 1 AMs)."""
        start, end = local_ts(2026, 10, 31, 22), local_ts(2026, 11, 1, 6)
        t0 = local_ts(2026, 11, 1, 0, 30)
        used = [0.5 + 0.1 * index for index in range((end - start) // HOUR)]
        load = 50.0
        for ts in range(start, end + 1, 300):
            if ts > start:
                load += used[(ts - 300 - start) // HOUR] / 12
            if not t0 < ts < t0 + 4 * HOUR:
                self.poll(ts, pv_kw=0.0, load_kw=1.0, pv_en=10.0, load_en=load, net_en=load - 10.0)
        write_pge(self.conn, start, [(kwh * 1.02, 0.0) for kwh in used])
        buckets = api.history(self.conn, "day", date(2026, 11, 1), LA, date(2026, 11, 1))["buckets"]
        self.assertEqual([b["label"] for b in buckets[:4]], ["12 AM", "1 AM", "1 AM", "2 AM"])
        for index, bucket in enumerate(buckets[:6]):
            with self.subTest(bucket=index):
                self.assertAlmostEqual(bucket["consumption"], used[index + 2], places=6)
                self.assertEqual(bucket["estimated"], index in (0, 4))
                filled = {"production": 0.0, "consumption": bucket["consumption"]}
                self.assertEqual(bucket["filled"], filled if index in (1, 2, 3) else None)


if __name__ == "__main__":
    unittest.main()
