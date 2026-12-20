"""Logger outages filled with PG&E's hourly meter data: the shares, the totals, and every place they show.

``FillOutageTests`` work ``outage_fill`` through on a few PG&E hours set by hand, with the panels'
power on the days around (``FillTestCase.sun``) setting each hour's solar cap. ``SolarCapTests``,
``PgeLookupTests`` and ``ShareSolarTests`` look at the caps, PG&E's hours and the solar split on
their own. The classes after them use ``write_days``: Nov 10-12, 2026 logged every 5 minutes, with
an outage on Nov 11 from 7:25 AM to 4:40 PM (``OUTAGE``), and PG&E's hours for all three days
reading 2% above the PVS (``PGE_HIGH``). Only the whole hours it covers, 8 AM to 4 PM (``WHOLE_HOURS``),
are filled; 7 AM and 4 PM (``EDGE_HOURS``), partly logged, keep their share as before, estimated.
"""

import itertools
import json
import math
import random
import unittest
from datetime import date, datetime
from pathlib import Path

from solar_monitor import api, billing, outage_fill, store
from solar_monitor.api import common, pge_view
from solar_monitor.energy import SITE_MAX_KW, Bucket, local_date, make_buckets, midnight, span_buckets
from solar_monitor.outage_fill import (
    CAP_NOISE_KWH,
    HOUR_LOOKBACK_SECONDS,
    SLACK_KWH,
    SLACK_KWH_PER_HOUR,
    SOLAR_CAP_DAYS,
    Piece,
    add_pieces,
    clear_cap_cache,
    fill_outage,
)
from tests.helpers import LA, DatabaseTestCase, local_ts, readings

HOUR = 3600
DAY = 86400
NOV_11 = local_ts(2026, 11, 11)
FIRST_DAY, OUTAGE_DAY, LAST_DAY = date(2026, 11, 10), date(2026, 11, 11), date(2026, 11, 12)
OUTAGE = (local_ts(2026, 11, 11, 7, 25), local_ts(2026, 11, 11, 16, 40))
OUTAGE_HOURS = range(7, 17)
WHOLE_HOURS = range(8, 16)
EDGE_HOURS = (7, 16)
OUTAGE_SOLAR = 15.0
SOLAR = {8: 0.5, 9: 1.5, 10: 2.5, 11: 3.0, 12: 3.0, 13: 2.5, 14: 1.5, 15: 0.5}
PGE_HIGH = 1.02
HOUSEHOLD = billing.Household(baseline_territory="T", heat_source="B")


def at(hour: int, minute: int = 0, day: int = NOV_11) -> int:
    """Unix time of ``hour``:``minute`` on Nov 11, 2026, or on the day that starts at ``day``."""
    return day + hour * HOUR + minute * 60


def write_pge(conn, start: int, hours: list[tuple[float, float] | None], split: bool = True) -> None:
    """PG&E hours from ``start``, one per ``(imported, exported)``; None leaves that hour out.

    Without ``split`` only the net is stored, as when PG&E leaves the import/export split out.
    """
    rows = []
    for index, hour in enumerate(hours):
        if hour is None:
            continue
        imported, exported = hour
        begin = start + index * HOUR
        rows.append(
            {
                "start": begin,
                "end": begin + HOUR,
                "net_kwh": imported - exported,
                "imported_kwh": imported if split else None,
                "exported_kwh": exported if split else None,
            }
        )
    store.upsert_utility_hours(conn, rows, fetched=0)


def truth(hour: int) -> dict[str, float]:
    """What the house made, used, bought and sent out in one local clock hour of ``write_days`` (kWh).

    Home use is even through the day (7 AM to 6 PM), so with PG&E's shape the fill gets every hour back.
    """
    solar = SOLAR.get(hour, 0.0)
    home = 1.0 if 7 <= hour < 18 else 2.0 if 18 <= hour < 22 else 0.6
    imported, exported = max(home - solar, 0.0), max(solar - home, 0.0)
    return {"solar": solar, "home": home, "imported": imported, "exported": exported}


def write_days(conn, first_day: date, days: int, outage: tuple[int, int] = OUTAGE) -> None:
    """Readings every 5 minutes for ``days`` days from ``first_day``, except strictly inside ``outage``.

    Each local hour runs at the even power ``truth`` gives it. The consumption meter also sends its
    gross import and export counters, as the real PVS does, so money can be estimated.
    """
    start = midnight(first_day, LA)
    pv, load, imported, exported = 1000.0, 2000.0, 500.0, 300.0
    for step in range(days * 288 + 1):
        ts = start + step * 300
        if step:
            hour = truth(datetime.fromtimestamp(ts - 300, LA).hour)
            pv += hour["solar"] / 12
            load += hour["home"] / 12
            imported += hour["imported"] / 12
            exported += hour["exported"] / 12
        if outage[0] < ts < outage[1]:
            continue
        now = truth(datetime.fromtimestamp(ts, LA).hour)
        data = readings(ts, pv_kw=now["solar"], load_kw=now["home"], pv_en=pv, load_en=load, net_en=load - pv)
        data["meters"][1].update(posLtea3phsumKwh=str(imported), negLtea3phsumKwh=str(exported))
        store.record_poll(conn, ts, "h", data)


def write_pge_days(conn, first_day: date, days: int, scale: float = PGE_HIGH) -> None:
    """PG&E's hours for ``write_days``: ``truth`` times ``scale``."""
    start = midnight(first_day, LA)
    hours = []
    for index in range(days * 24):
        hour = truth(datetime.fromtimestamp(start + index * HOUR, LA).hour)
        hours.append((hour["imported"] * scale, hour["exported"] * scale))
    write_pge(conn, start, hours)


def covered_share(start: int, t0: int, t1: int) -> float:
    """The part of the hour from ``start`` that ``t0``-``t1`` covers."""
    return max(0, min(start + HOUR, t1) - max(start, t0)) / HOUR


def solar_of(pieces) -> list[float]:
    """Each piece's solar, rounded to 9 places."""
    return [round(p.solar, 9) for p in pieces]


class FillTestCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        clear_cap_cache()

    def assertFilled(self, pieces, t0, t1, solar, imported=None, exported=None, net=None, slack=0.0):
        """The pieces run from ``t0`` to ``t1`` with no hole, add up to the totals and none is below zero.

        Every piece's solar is at least what it sent out, so its home use is at least what it bought,
        except by up to ``slack`` altogether when there is that little less solar than was sent out.
        """
        self.assertIsNotNone(pieces)
        self.assertEqual((pieces[0].start, pieces[-1].end), (t0, t1))
        for before, after in itertools.pairwise(pieces):
            self.assertEqual(before.end, after.start)
        self.assertAlmostEqual(sum(p.solar for p in pieces), solar, places=9)
        for name, total in (("imported", imported), ("exported", exported), ("net", net)):
            if total is not None:
                self.assertAlmostEqual(sum(getattr(p, name) for p in pieces), total, places=9, msg=name)
        for piece in pieces:
            self.assertGreaterEqual(piece.solar, 0.0)
            self.assertGreaterEqual(piece.imported, 0.0)
            self.assertGreaterEqual(piece.exported, 0.0)
            self.assertGreaterEqual(piece.home, -slack - 1e-9)
            self.assertGreaterEqual(piece.solar, piece.exported - slack - 1e-9)
            self.assertGreaterEqual(piece.home, piece.imported - slack - 1e-9)

    def sun(self, ts: int, kw: float = 1.0) -> None:
        """A reading at ``ts`` with the panels making ``kw``."""
        self.poll(ts, pv_kw=kw, load_kw=1.0, pv_en=100.0, load_en=100.0, net_en=0.0)

    def sun_hours(self, first: int, kws: list[float], days: tuple[int, ...] = (-1,)) -> None:
        """Half past each hour from ``first`` o'clock, ``days`` from Nov 11, the panels make ``kws``."""
        for offset in days:
            for index, kw in enumerate(kws):
                self.sun(at(first + index, 30, NOV_11 + offset * DAY), kw)

    def clear_site(self) -> None:
        """Forget every reading and the solar caps cached from them."""
        self.conn.execute("DELETE FROM site")
        self.conn.commit()
        clear_cap_cache()

    def clear(self) -> None:
        """Forget PG&E's hours, every reading and the cached solar caps."""
        self.conn.execute("DELETE FROM utility_hours")
        self.clear_site()


class FillOutageTests(FillTestCase):
    DAYTIME = [(1.0, 0.0), (0.2, 1.5), (0.0, 3.0), (0.0, 2.5), (0.8, 0.0)]

    def daytime(self) -> tuple[int, int]:
        """PG&E's ``DAYTIME`` hours from 9 AM, 3 kW of sun the day before, an outage from 9:20 AM to 1:40 PM.

        The caps are 2, 3, 3, 3 and 2 kWh: 13 kWh in all.
        """
        write_pge(self.conn, at(9), self.DAYTIME)
        self.sun_hours(9, [3.0] * 5)
        return at(9, 20), at(13, 40)

    def test_pieces_add_up_to_the_meters_totals(self):
        t0, t1 = self.daytime()
        for solar in (10.0, 15.0):
            with self.subTest(solar=solar):
                pieces = fill_outage(self.conn, t0, t1, solar, imported=1.1, exported=6.3)
                self.assertFilled(pieces, t0, t1, solar, imported=1.1, exported=6.3)
                self.assertEqual(
                    [(p.start, p.end) for p in pieces],
                    [(t0, at(10)), (at(10), at(11)), (at(11), at(12)), (at(12), at(13)), (at(13), t1)],
                )
                self.assertEqual([p.whole for p in pieces], [False, True, True, True, False])

    def test_pieces_add_up_to_the_net_alone(self):
        t0, t1 = self.daytime()
        for solar in (10.0, 15.0):
            with self.subTest(solar=solar):
                pieces = fill_outage(self.conn, t0, t1, solar, net=-5.2)
                self.assertFilled(pieces, t0, t1, solar, net=-5.2)
                self.assertAlmostEqual(sum(p.home for p in pieces), solar - 5.2, places=9)

    def test_piece_properties(self):
        piece = Piece(0, HOUR, solar=2.0, imported=0.5, exported=1.25)
        self.assertEqual((piece.net, piece.home), (-0.75, 1.25))
        self.assertTrue(piece.whole)
        self.assertFalse(Piece(0, 1800, 0.0, 0.0, 0.0, whole=False).whole)

    def test_none_when_the_outage_covers_no_whole_hour(self):
        """A 40-minute night outage, or one across an hour's end that holds no whole hour, is not filled."""
        write_pge(self.conn, at(1), [(0.6, 0.0), (0.6, 0.0), (0.6, 0.0)])
        self.sun_hours(1, [0.0] * 3, days=(-1, 1))
        for t0, t1 in (
            (at(2, 10), at(2, 50)),
            (at(2), at(2, 59) + 59),
            (at(2, 0) + 1, at(3)),
            (at(1, 30), at(2, 30)),
            (at(1, 1), at(2, 59)),
        ):
            with self.subTest(t0=t0, t1=t1):
                kwh = 0.6 * (t1 - t0) / HOUR
                self.assertIsNone(fill_outage(self.conn, t0, t1, 0.0, net=kwh))
                self.assertIsNone(fill_outage(self.conn, t0, t1, 0.0, imported=kwh, exported=0.0))

    def test_only_hours_the_outage_covers_all_of_are_whole(self):
        write_pge(self.conn, at(1), [(0.6, 0.0)] * 4)
        self.sun_hours(1, [0.0] * 4, days=(-1, 1))
        for t0, t1, spans, whole in (
            (at(2), at(3), [(at(2), at(3))], [True]),
            (at(1, 59), at(3), [(at(1, 59), at(2)), (at(2), at(3))], [False, True]),
            (at(2), at(3, 1), [(at(2), at(3)), (at(3), at(3, 1))], [True, False]),
            (at(1), at(5), [(at(h), at(h + 1)) for h in range(1, 5)], [True] * 4),
            (
                at(1, 20),
                at(4, 40),
                [(at(1, 20), at(2)), (at(2), at(3)), (at(3), at(4)), (at(4), at(4, 40))],
                [False, True, True, False],
            ),
        ):
            with self.subTest(t0=t0, t1=t1):
                kwh = 0.6 * (t1 - t0) / HOUR
                pieces = fill_outage(self.conn, t0, t1, 0.0, net=kwh)
                self.assertFilled(pieces, t0, t1, 0.0, net=kwh)
                self.assertEqual([(p.start, p.end) for p in pieces], spans)
                self.assertEqual([p.whole for p in pieces], whole)
                edges = outage_fill.edge_deltas(pieces, "imported")
                self.assertEqual(edges, [(p.start, p.end, p.imported) for p in pieces if not p.whole])
                whole = sum(p.imported for p in pieces if p.whole)
                self.assertAlmostEqual(sum(kwh for _, _, kwh in edges) + whole, kwh, places=12)

    def test_none_unless_pge_has_published_every_hour_of_the_outage(self):
        hours = [(1.0, 0.0)] * 5
        for name, published in (
            ("nothing", [None] * 5),
            ("first hour", [None, *hours[1:]]),
            ("last hour", [*hours[:4], None]),
            ("an hour in between", [*hours[:2], None, *hours[3:]]),
        ):
            with self.subTest(missing=name):
                self.clear()
                write_pge(self.conn, at(1), published)
                pieces = fill_outage(self.conn, at(1, 20), at(5, 40), 0.0, imported=4.0, exported=0.0)
                self.assertIsNone(pieces)
        self.clear()
        write_pge(self.conn, at(1), hours)
        self.assertIsNotNone(fill_outage(self.conn, at(1, 20), at(5, 40), 0.0, imported=4.0, exported=0.0))

    def test_none_when_pges_hours_are_unknown_or_overlap(self):
        write_pge(self.conn, at(1), [(1.0, 0.0)] * 3)
        store.upsert_utility_hours(self.conn, [{"start": at(2), "end": at(3), "net_kwh": None}], fetched=1)
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.0, imported=3.0, exported=0.0))
        self.clear()
        write_pge(self.conn, at(1), [(1.0, 0.0)] * 3)
        overlapping = {"start": at(1, 30), "end": at(2, 30), "net_kwh": 1.0}
        store.upsert_utility_hours(self.conn, [overlapping], fetched=1)
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.0, imported=3.0, exported=0.0))
        self.clear()
        write_pge(self.conn, at(1), [(1.0, 0.0), (-0.5, 0.0), (1.0, 0.0)])
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.0, imported=1.5, exported=0.0))
        self.clear()
        write_pge(self.conn, at(1), [(1.0, 0.0), (0.0, -0.5), (1.0, 0.0)])
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.0, imported=2.0, exported=0.0))

    def test_none_when_a_pge_number_is_not_finite(self):
        good = {"net_kwh": 1.0, "imported_kwh": 1.0, "exported_kwh": 0.0}
        for name, change in (
            ("bought", {"imported_kwh": math.inf}),
            ("sent out", {"exported_kwh": math.inf}),
            ("bought, below zero", {"imported_kwh": -math.inf}),
            ("net", {"net_kwh": math.inf}),
            ("net, below zero", {"net_kwh": -math.inf}),
            ("net without the split", {"net_kwh": math.inf, "imported_kwh": None, "exported_kwh": None}),
            ("net below zero, no split", {"net_kwh": -math.inf, "imported_kwh": None, "exported_kwh": None}),
            ("nothing wrong", {}),
        ):
            with self.subTest(name):
                self.clear()
                rows = [{"start": at(hour), "end": at(hour + 1), **good} for hour in (1, 2, 3)]
                rows[1].update(change)
                store.upsert_utility_hours(self.conn, rows, fetched=0)
                stored = self.conn.execute("SELECT net_kwh, imported_kwh, exported_kwh FROM utility_hours")
                self.assertIn(tuple(rows[1][k] for k in good), [tuple(row) for row in stored])
                by_split = fill_outage(self.conn, at(1), at(4), 0.0, imported=3.0, exported=0.0)
                by_net = fill_outage(self.conn, at(1), at(4), 0.0, net=3.0)
                if change:
                    self.assertIsNone(by_split)
                    self.assertIsNone(by_net)
                else:
                    self.assertFilled(by_split, at(1), at(4), 0.0, imported=3.0, exported=0.0)
                    self.assertFilled(by_net, at(1), at(4), 0.0, net=3.0)

    def test_none_for_totals_that_make_no_sense(self):
        write_pge(self.conn, at(1), [(1.0, 0.0)] * 3)
        for name, args, totals in (
            ("ends before it starts", (at(4), at(1), 0.0), {"net": 3.0}),
            ("no time at all", (at(2), at(2), 0.0), {"net": 3.0}),
            ("negative solar", (at(1), at(4), -0.1), {"net": 3.0}),
            ("negative import", (at(1), at(4), 0.0), {"imported": -1.0, "exported": 0.0}),
            ("negative export", (at(1), at(4), 0.0), {"imported": 3.0, "exported": -1.0}),
            ("no grid totals", (at(1), at(4), 0.0), {}),
            ("only one way", (at(1), at(4), 0.0), {"imported": 3.0}),
            ("endless solar", (at(1), at(4), math.inf), {"net": 3.0}),
            ("solar not a number", (at(1), at(4), math.nan), {"net": 3.0}),
            ("endless import", (at(1), at(4), 0.0), {"imported": math.inf, "exported": 0.0}),
            ("endless export", (at(1), at(4), 0.0), {"imported": 3.0, "exported": math.inf}),
            ("import not a number", (at(1), at(4), 0.0), {"imported": math.nan, "exported": 0.0}),
            ("endless net", (at(1), at(4), 0.0), {"net": math.inf}),
            ("endless net sent out", (at(1), at(4), 0.0), {"net": -math.inf}),
            ("net not a number", (at(1), at(4), 0.0), {"net": math.nan}),
        ):
            with self.subTest(name):
                self.assertIsNone(fill_outage(self.conn, *args, **totals))

    def test_none_when_there_is_less_solar_than_pge_saw_sent_out(self):
        """More than ``SLACK_KWH`` less solar than was sent out is a contradiction; within it, noise."""
        write_pge(self.conn, at(10), [(0.0, 2.0), (0.0, 3.0), (0.0, 2.0)])
        self.assertIsNone(fill_outage(self.conn, at(10), at(13), 6.0, imported=0.0, exported=7.0))
        self.assertIsNone(fill_outage(self.conn, at(10), at(13), 6.0, net=-7.0))
        short = 7.0 - SLACK_KWH - 1e-4
        self.assertIsNone(fill_outage(self.conn, at(10), at(13), short, imported=0.0, exported=7.0))
        for solar in (7.0, 7.0 - 1e-7, 7.0 - 1e-5, 7.0 - SLACK_KWH):
            with self.subTest(solar=solar):
                pieces = fill_outage(self.conn, at(10), at(13), solar, imported=0.0, exported=7.0)
                totals = {"imported": 0.0, "exported": 7.0}
                self.assertFilled(pieces, at(10), at(13), solar, **totals, slack=7.0 - solar)
                self.assertEqual([p.exported for p in pieces], [2.0, 3.0, 2.0])
                for piece in pieces:
                    self.assertAlmostEqual(piece.solar, piece.exported * solar / 7.0, places=12)
                    self.assertLessEqual(piece.home, 0.0)
                    self.assertGreaterEqual(piece.home, solar - 7.0 - 1e-12)

    def test_solar_a_rounding_error_below_what_was_sent_out_still_adds_up(self):
        """Solar under 1e-6 kWh below the export is let through, and the pieces keep the solar's total."""
        write_pge(self.conn, at(10), [(0.0, 2.0), (0.0, 3.0), (0.0, 2.0)])
        solar = 7.0 - 1e-7
        pieces = fill_outage(self.conn, at(10), at(13), solar, imported=0.0, exported=7.0)
        self.assertAlmostEqual(sum(p.solar for p in pieces), solar, places=12)

    def test_none_when_the_pvs_saw_a_way_the_energy_went_that_pge_never_saw(self):
        """Sending out at night, or buying in hours PG&E saw only energy sent out."""
        write_pge(self.conn, at(1), [(0.5, 0.0)] * 3)
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.0, imported=1.5, exported=0.5))
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.0, net=-0.5))
        noise = fill_outage(self.conn, at(1), at(4), SLACK_KWH, imported=1.5, exported=SLACK_KWH)
        self.assertFilled(noise, at(1), at(4), SLACK_KWH, imported=1.5, exported=SLACK_KWH)
        self.clear()
        write_pge(self.conn, at(11), [(0.0, 2.0)] * 2)
        self.sun_hours(11, [5.0, 5.0])
        self.assertIsNone(fill_outage(self.conn, at(11), at(13), 5.0, imported=0.5, exported=4.0))

    def test_none_when_solar_comes_without_any_sun(self):
        """No reading on the days around and nothing sent out: only counter noise may be solar."""
        write_pge(self.conn, at(1), [(0.5, 0.0)] * 3)
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.2, imported=1.5, exported=0.0))
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), SLACK_KWH + 0.001, net=1.5))
        noise = fill_outage(self.conn, at(1, 30), at(4), SLACK_KWH, net=1.25)
        self.assertFilled(noise, at(1, 30), at(4), SLACK_KWH, net=1.25)
        self.assertEqual([round(p.solar / SLACK_KWH, 9) for p in noise], [0.2, 0.4, 0.4])

    def test_a_night_outage_makes_no_solar_and_home_use_is_the_grid(self):
        write_pge(self.conn, at(1), [(0.9, 0.0), (0.6, 0.0), (1.2, 0.0)])
        self.sun_hours(1, [0.0] * 3, days=(-1, 1))
        t0, t1 = at(1, 20), at(3, 40)
        for totals, expected in (
            ({"net": 2.0}, [0.6, 0.6, 0.8]),
            ({"imported": 1.0, "exported": 0.0}, [0.3, 0.3, 0.4]),
        ):
            with self.subTest(**totals):
                pieces = fill_outage(self.conn, t0, t1, 0.0, **totals)
                self.assertFilled(pieces, t0, t1, 0.0, imported=sum(expected), exported=0.0)
                spans = [(t0, at(2)), (at(2), at(3)), (at(3), t1)]
                self.assertEqual([(p.start, p.end) for p in pieces], spans)
                for piece, imported in zip(pieces, expected, strict=True):
                    self.assertEqual((piece.solar, piece.exported), (0.0, 0.0))
                    self.assertAlmostEqual(piece.imported, imported, places=12)
                    self.assertEqual(piece.home, piece.net)

    def test_a_long_night_outage_lets_more_counter_creep_through(self):
        """11.6 hours from 6 PM: 0.0586 kWh of solar (and of export) is noise, though above ``SLACK_KWH``."""
        creep = 0.0586
        t0 = at(18)
        t1 = t0 + int(11.6 * HOUR)
        write_pge(self.conn, t0, [(0.6, 0.0)] * 12)
        self.sun_hours(18, [0.0] * 12)
        self.assertGreater(creep, SLACK_KWH)
        self.assertAlmostEqual(outage_fill._slack(t0, t1), 11.6 * SLACK_KWH_PER_HOUR, places=12)
        self.assertEqual(outage_fill._slack(at(1), at(4)), SLACK_KWH)
        for totals in (
            {"imported": 6.9, "exported": 0.0},
            {"net": 6.9},
            {"imported": 6.9, "exported": creep},
        ):
            with self.subTest(**totals):
                pieces = fill_outage(self.conn, t0, t1, creep, **totals)
                self.assertFilled(pieces, t0, t1, creep, **totals)
                for piece in pieces:
                    share = (piece.end - piece.start) / (t1 - t0)
                    self.assertAlmostEqual(piece.solar, creep * share, places=12)
        self.assertIsNone(fill_outage(self.conn, t0, t1, 2 * creep, imported=6.9, exported=0.0))
        self.assertIsNone(fill_outage(self.conn, t0, t1, creep, imported=6.9, exported=2 * creep))
        self.assertIsNone(fill_outage(self.conn, t0, t0 + 3 * HOUR, creep, imported=1.8, exported=0.0))

    def test_solar_is_at_least_what_was_sent_out_and_home_use_at_least_what_was_bought(self):
        """Hours where PG&E saw energy go both ways: neither may be netted away."""
        write_pge(self.conn, at(10), [(0.4, 1.0), (0.3, 2.0), (0.6, 0.5)])
        self.sun_hours(10, [4.0, 4.0, 4.0])
        for solar in (3.5, 5.0, 14.0):
            for totals in (
                {"imported": 1.3, "exported": 3.5},
                {"imported": 1.0, "exported": 3.2},
                {"net": -2.2},
            ):
                with self.subTest(solar=solar, **totals):
                    pieces = fill_outage(self.conn, at(10), at(13), solar, **totals)
                    self.assertFilled(pieces, at(10), at(13), solar, **totals)
                    self.assertTrue(all(p.imported > 0 and p.exported > 0 for p in pieces))
        pieces = fill_outage(self.conn, at(10), at(13), 3.5, imported=1.3, exported=3.5)
        self.assertEqual(solar_of(pieces), [1.0, 2.0, 0.5])
        self.assertEqual([round(p.home, 9) for p in pieces], [0.4, 0.3, 0.6])

    def test_home_use_is_one_level_between_the_bounds(self):
        """PG&E: 0.5 bought at 11, 2 sent out at 12, 0.5 bought at 1. Caps 0.8, 4 and 0.8 kWh."""
        write_pge(self.conn, at(11), [(0.5, 0.0), (0.0, 2.0), (0.5, 0.0)])
        self.sun_hours(11, [0.8, 4.0, 0.8])
        for solar, shares, home in (
            (3.0, [1 / 6, 8 / 3, 1 / 6], [2 / 3, 2 / 3, 2 / 3]),
            (5.0, [0.8, 3.4, 0.8], [1.3, 1.4, 1.3]),
        ):
            with self.subTest(solar=solar):
                pieces = fill_outage(self.conn, at(11), at(14), solar, imported=1.0, exported=2.0)
                self.assertFilled(pieces, at(11), at(14), solar, imported=1.0, exported=2.0)
                self.assertEqual(solar_of(pieces), [round(v, 9) for v in shares])
                self.assertEqual([round(p.home, 9) for p in pieces], [round(v, 9) for v in home])
        solar = 5.6 - 1e-6
        pieces = fill_outage(self.conn, at(11), at(14), solar, imported=1.0, exported=2.0)
        self.assertFilled(pieces, at(11), at(14), solar, imported=1.0, exported=2.0)
        for piece, cap, home in zip(pieces, (0.8, 4.0, 0.8), (1.3, 2.0, 1.3), strict=True):
            self.assertLessEqual(piece.solar, cap + 1e-12)
            self.assertAlmostEqual(piece.solar, cap, places=5)
            self.assertAlmostEqual(piece.home, home, places=5)

    def test_solar_exactly_filling_the_caps_puts_every_hour_at_its_cap(self):
        """Hours of ``test_home_use_is_one_level_between_the_bounds``: at 5.6 kWh each is at its cap.

        Solar beyond the room under the caps goes on top of them, so the shares carry on from the level
        solve just under 5.6 (0.8, 4 and 0.8) and no hour stays under its cap once solar passes it.
        """
        write_pge(self.conn, at(11), [(0.5, 0.0), (0.0, 2.0), (0.5, 0.0)])
        self.sun_hours(11, [0.8, 4.0, 0.8])
        caps = [0.8, 4.0, 0.8]
        for solar in (sum(caps), sum(caps) + 0.3):
            with self.subTest(solar=solar):
                pieces = fill_outage(self.conn, at(11), at(14), solar, imported=1.0, exported=2.0)
                self.assertFilled(pieces, at(11), at(14), solar, imported=1.0, exported=2.0)
                for piece, cap in zip(pieces, caps, strict=True):
                    self.assertGreaterEqual(piece.solar, cap - 1e-9)
                if solar == sum(caps):
                    self.assertEqual(solar_of(pieces), caps)

    def test_no_hour_gets_more_solar_than_the_days_around_made_then(self):
        """Dec 9, 7 AM: a dim dawn hour on the days around gets only that little, not an even share."""
        write_pge(self.conn, at(7), [(1.0, 0.0)] * 3)
        self.sun_hours(7, [0.05, 1.0, 2.0], days=(-1,))
        self.sun_hours(7, [0.03, 0.5, 1.5], days=(1,))
        pieces = fill_outage(self.conn, at(7), at(10), 2.0, imported=3.0, exported=0.0)
        self.assertFilled(pieces, at(7), at(10), 2.0, imported=3.0, exported=0.0)
        self.assertEqual(solar_of(pieces), [0.05, 0.975, 0.975])
        for piece, cap in zip(pieces, (0.05, 1.0, 2.0), strict=True):
            self.assertLessEqual(piece.solar, cap + 1e-9)
        self.clear_site()
        self.sun_hours(7, [CAP_NOISE_KWH / 2, 1.0, 2.0], days=(-1, 1))
        pieces = fill_outage(self.conn, at(7), at(10), 2.0, imported=3.0, exported=0.0)
        self.assertEqual(solar_of(pieces), [0.0, 1.0, 1.0])

    def test_with_less_room_under_the_caps_than_solar_it_is_shared_by_them(self):
        write_pge(self.conn, at(9), [(1.0, 0.0)] * 3)
        self.sun_hours(9, [0.5, 1.0, 0.5])
        pieces = fill_outage(self.conn, at(9), at(12), 4.0, imported=3.0, exported=0.0)
        self.assertFilled(pieces, at(9), at(12), 4.0, imported=3.0, exported=0.0)
        self.assertEqual(solar_of(pieces), [1.0, 2.0, 1.0])
        self.clear()
        write_pge(self.conn, at(11), [(0.0, 2.0), (1.0, 0.0)])
        self.sun_hours(11, [1.0, 0.5])
        pieces = fill_outage(self.conn, at(11), at(13), 5.0, imported=1.0, exported=2.0)
        self.assertFilled(pieces, at(11), at(13), 5.0, imported=1.0, exported=2.0)
        self.assertEqual(solar_of(pieces), [round(2.0 + 2.5 * 2 / 3, 9), round(0.5 + 2.5 / 3, 9)])

    def test_a_dim_dawn_hour_takes_solar_beyond_its_small_cap(self):
        """7 AM: the days around made 0.045 kWh then, nothing was sent out, and the PVS counted 0.1 kWh.

        A cap below ``SLACK_KWH`` still says the sun was up, so the solar beyond it goes there.
        """
        write_pge(self.conn, at(7), [(1.0, 0.0)])
        self.sun(at(7, 30, NOV_11 - DAY), kw=0.045)
        slices = outage_fill._pge_slices(self.conn, at(7), at(8))
        self.assertAlmostEqual(outage_fill._solar_caps(self.conn, slices, at(7), at(8))[0], 0.045, places=12)
        pieces = fill_outage(self.conn, at(7), at(8), 0.1, imported=1.0, exported=0.0)
        self.assertFilled(pieces, at(7), at(8), 0.1, imported=1.0, exported=0.0)
        self.assertEqual(solar_of(pieces), [0.1])
        self.assertEqual([round(p.home, 9) for p in pieces], [1.1])

    def test_caps_of_none_take_no_more_than_counter_noise(self):
        """The panels made nothing at that time on the days around."""
        write_pge(self.conn, at(1), [(0.5, 0.0)] * 3)
        self.sun_hours(1, [0.0, CAP_NOISE_KWH / 2, 0.0], days=(-1, 1))
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), 0.2, imported=1.5, exported=0.0))
        self.assertIsNone(fill_outage(self.conn, at(1), at(4), SLACK_KWH + 0.001, net=1.5))
        noise = fill_outage(self.conn, at(1), at(4), 0.03, imported=1.5, exported=0.0)
        self.assertFilled(noise, at(1), at(4), 0.03, imported=1.5, exported=0.0)
        self.assertEqual(solar_of(noise), [0.01, 0.01, 0.01])

    def test_without_readings_on_the_days_around_only_hours_that_sent_out_get_solar(self):
        write_pge(self.conn, at(11), [(0.5, 0.0), (0.0, 2.0), (0.5, 0.0)])
        pieces = fill_outage(self.conn, at(11), at(14), 3.0, imported=1.0, exported=2.0)
        self.assertFilled(pieces, at(11), at(14), 3.0, imported=1.0, exported=2.0)
        self.assertEqual(solar_of(pieces), [0.0, 3.0, 0.0])
        self.assertEqual([round(p.home, 9) for p in pieces], [0.5, 1.0, 0.5])
        self.clear()
        write_pge(self.conn, at(9), [(1.0, 0.0), (0.0, 1.0), (0.5, 0.5)])
        for solar, shares in ((1.5, [0.0, 1.0, 0.5]), (3.0, [0.0, 2.0, 1.0])):
            with self.subTest(solar=solar):
                pieces = fill_outage(self.conn, at(9), at(12), solar, imported=1.5, exported=1.5)
                self.assertFilled(pieces, at(9), at(12), solar, imported=1.5, exported=1.5)
                self.assertEqual(solar_of(pieces), shares)
        self.sun(at(9, 30, NOV_11 - DAY))
        pieces = fill_outage(self.conn, at(9), at(12), 2.0, imported=1.5, exported=1.5)
        self.assertFilled(pieces, at(9), at(12), 2.0, imported=1.5, exported=1.5)
        self.assertEqual(solar_of(pieces), [0.5, 1.0, 0.5])

    def test_hours_with_sun_on_the_days_around_get_solar_without_any_export(self):
        """A cloudy morning: PG&E saw only imports, but the panels made power at 10 and 11 on other days."""
        write_pge(self.conn, at(9), [(1.0, 0.0), (0.8, 0.0), (0.8, 0.0), (1.2, 0.0), (1.0, 0.0)])
        for kw in (0.3, 1.0):
            with self.subTest(kw=kw):
                self.clear_site()
                self.sun(at(10, 30, NOV_11 - 2 * DAY), kw=kw)
                self.sun(at(11, 30, NOV_11 + 2 * DAY), kw=kw)
                pieces = fill_outage(self.conn, at(9), at(14), 1.0, imported=4.8, exported=0.0)
                self.assertFilled(pieces, at(9), at(14), 1.0, imported=4.8, exported=0.0)
                self.assertEqual(solar_of(pieces), [0.0, 0.5, 0.5, 0.0, 0.0])
                self.assertEqual([round(p.home, 9) for p in pieces], [1.0, 1.3, 1.3, 1.2, 1.0])

    def test_only_power_within_solar_cap_days_at_that_time_of_day_counts(self):
        """10 AM's cap from one reading, and whether 0.6 kWh of solar can go there.

        A cap of just ``CAP_NOISE_KWH`` counts, and any cap above zero takes the solar beyond the room
        under the caps; with every cap zero or unknown, no more than counter noise fits.
        """
        write_pge(self.conn, at(9), [(1.0, 0.0)] * 3)
        for name, ts, kw, cap in (
            ("exactly the days searched before", at(10, 30, NOV_11 - SOLAR_CAP_DAYS * DAY), 1.0, 1.0),
            ("exactly the days searched after", at(10, 30, NOV_11 + SOLAR_CAP_DAYS * DAY), 1.0, 1.0),
            ("a day too early", at(10, 30, NOV_11 - (SOLAR_CAP_DAYS + 1) * DAY), 1.0, None),
            ("a day too late", at(10, 30, NOV_11 + (SOLAR_CAP_DAYS + 1) * DAY), 1.0, None),
            ("too little power", at(10, 30, NOV_11 - DAY), CAP_NOISE_KWH * 0.99, 0.0),
            ("just enough power", at(10, 30, NOV_11 - DAY), CAP_NOISE_KWH, CAP_NOISE_KWH),
            ("another time of day", at(14, 30, NOV_11 - DAY), 1.0, None),
            ("the outage's own day", at(10, 30), 1.0, None),
        ):
            with self.subTest(name):
                self.clear_site()
                self.sun(ts, kw)
                slices = outage_fill._pge_slices(self.conn, at(9), at(12))
                caps = outage_fill._solar_caps(self.conn, slices, at(9), at(12))
                self.assertEqual(caps[0::2], [None, None])
                if cap is None:
                    self.assertIsNone(caps[1])
                else:
                    self.assertAlmostEqual(caps[1], cap, places=12)
                pieces = fill_outage(self.conn, at(9), at(12), 0.6, imported=3.0, exported=0.0)
                if cap:
                    self.assertEqual(solar_of(pieces), [0.0, 0.6, 0.0])
                else:
                    self.assertIsNone(pieces)
                if cap == CAP_NOISE_KWH:
                    little = CAP_NOISE_KWH / 2
                    pieces = fill_outage(self.conn, at(9), at(12), little, imported=3.0, exported=0.0)
                    self.assertEqual(solar_of(pieces), [0.0, little, 0.0])

    def test_the_sun_keeps_its_time_of_day_across_the_clock_change(self):
        """10:30 AM on Oct 31 (daylight time) and 9:30 AM on Nov 2 (standard time) share one UTC time."""
        nov_2 = local_ts(2026, 11, 2)
        write_pge(self.conn, at(9, day=nov_2), [(1.0, 0.0)] * 3)
        self.sun(local_ts(2026, 10, 31, 10, 30))
        pieces = fill_outage(self.conn, at(9, day=nov_2), at(12, day=nov_2), 0.6, imported=3.0, exported=0.0)
        self.assertEqual(solar_of(pieces), [0.6, 0.0, 0.0])

    def test_hours_without_pges_split_take_it_from_their_net(self):
        write_pge(self.conn, at(10), [(1.0, 0.0), (0.0, 2.0), (0.0, 3.0), (0.5, 0.0)], split=False)
        self.sun_hours(11, [5.0, 5.0])
        pieces = fill_outage(self.conn, at(10), at(14), 8.0, imported=1.5, exported=5.0)
        self.assertFilled(pieces, at(10), at(14), 8.0, imported=1.5, exported=5.0)
        self.assertEqual([round(p.imported, 9) for p in pieces], [1.0, 0.0, 0.0, 0.5])
        self.assertEqual([round(p.exported, 9) for p in pieces], [0.0, 2.0, 3.0, 0.0])
        self.assertEqual(solar_of(pieces), [0.0, 3.5, 4.5, 0.0])
        self.assertEqual([round(p.home, 9) for p in pieces], [1.0, 1.5, 1.5, 0.5])

    def test_the_net_alone_sends_nothing_out_when_pge_saw_nothing_sent_out(self):
        """The PVS's net at night can be below PG&E's (Dec 11): the difference stays on the imports."""
        write_pge(self.conn, at(1), [(1.0, 0.0)] * 3)
        for net in (2.5, 3.0, 3.5):
            with self.subTest(net=net):
                pieces = fill_outage(self.conn, at(1), at(4), 0.0, net=net)
                self.assertFilled(pieces, at(1), at(4), 0.0, imported=net, exported=0.0)
                for piece in pieces:
                    self.assertEqual(piece.exported, 0.0)
                    self.assertAlmostEqual(piece.imported, net / 3, places=12)
                    self.assertEqual(piece.home, piece.imported)

    def test_the_net_alone_shares_the_difference_by_what_pge_saw_each_way(self):
        """PG&E: 1 kWh in, 3 out (net -2). The PVS's net, -1.5, leaves 0.5 to share: a quarter on imports."""
        write_pge(self.conn, at(11), [(1.0, 0.0), (0.0, 3.0)])
        pieces = fill_outage(self.conn, at(11), at(13), 4.0, net=-1.5)
        self.assertFilled(pieces, at(11), at(13), 4.0, imported=1.125, exported=2.625)
        self.assertEqual(solar_of(pieces), [0.0, 4.0])
        self.assertEqual([round(p.home, 9) for p in pieces], [1.125, 1.375])

    def test_both_1_am_hours_of_the_night_clocks_go_back(self):
        start = local_ts(2026, 11, 1)
        write_pge(self.conn, start, [(0.5, 0.0), (0.6, 0.0), (0.7, 0.0), (0.8, 0.0), (0.9, 0.0)])
        t0 = local_ts(2026, 11, 1, 0, 30)
        t1 = t0 + 4 * HOUR
        pieces = fill_outage(self.conn, t0, t1, 0.0, imported=2.8, exported=0.0)
        self.assertFilled(pieces, t0, t1, 0.0, imported=2.8, exported=0.0)
        self.assertEqual([datetime.fromtimestamp(p.start, LA).hour for p in pieces], [0, 1, 1, 2, 3])
        self.assertEqual(len({p.start for p in pieces}), 5)
        self.assertEqual([p.end - p.start for p in pieces], [1800, HOUR, HOUR, HOUR, 1800])
        self.assertEqual([round(p.imported, 9) for p in pieces], [0.25, 0.6, 0.7, 0.8, 0.45])
        self.assertEqual([p.home for p in pieces], [p.imported for p in pieces])

    def test_any_fill_adds_up_stays_within_its_bounds_and_never_goes_below_zero(self):
        rng = random.Random(20261211)
        filled = {"level": 0, "by caps": 0, "by exports": 0, "by time": 0, "no whole hour": 0}
        for _ in range(600):
            self.clear()
            count = rng.randint(1, 6)
            first = rng.randint(0, 24 - count)
            hours = [
                (rng.uniform(0.0, 2.0), 0.0)
                if rng.random() < 0.5
                else (rng.uniform(0.0, 1.0), rng.uniform(0.0, 3.0))
                for _ in range(count)
            ]
            write_pge(self.conn, at(first), hours)
            for hour in range(first, first + count):
                for offset in (-SOLAR_CAP_DAYS, -1, 1, SOLAR_CAP_DAYS):
                    if rng.random() < 0.3:
                        self.sun(at(hour, rng.randint(0, 59), NOV_11 + offset * DAY), rng.uniform(0.0, 3.0))
            t0 = at(first) + rng.choice((0, 600, 1500))
            t1 = at(first + count) - rng.choice((0, 900, 1800))
            if t1 <= t0:
                continue
            shares = [covered_share(at(first + i), t0, t1) for i in range(count)]
            seen_in = sum(share * hour[0] for share, hour in zip(shares, hours, strict=True))
            seen_out = sum(share * hour[1] for share, hour in zip(shares, hours, strict=True))
            sunny = seen_out > 0 or self.conn.execute("SELECT COUNT(*) FROM site").fetchone()[0] > 0
            if sunny:
                solar = seen_out * 1.2 + rng.uniform(0.0, 4.0)
            else:
                solar = rng.uniform(0.0, SLACK_KWH)
            if rng.random() < 0.5:
                totals = {
                    "imported": seen_in * rng.uniform(0.8, 1.2),
                    "exported": seen_out * rng.uniform(0.8, 1.1),
                }
            else:
                totals = {"net": (seen_in - seen_out) * rng.uniform(0.8, 1.2)}
            pieces = fill_outage(self.conn, t0, t1, solar, **totals)
            if not any(share == 1.0 for share in shares):
                filled["no whole hour"] += 1
                self.assertIsNone(pieces)
                continue
            if pieces is None:
                continue
            self.assertFilled(pieces, t0, t1, solar, **totals)
            self.assertEqual([p.whole for p in pieces], [share == 1.0 for share in shares if share > 0])
            caps = outage_fill._solar_caps(self.conn, pieces, t0, t1)
            floors = [p.exported for p in pieces]
            tops = [max(cap or 0.0, floor) for cap, floor in zip(caps, floors, strict=True)]
            if solar < sum(tops):
                filled["level"] += 1
                for piece, top in zip(pieces, tops, strict=True):
                    self.assertLessEqual(piece.solar, top + 1e-9)
                continue
            sun = [max(cap or 0.0, 0.0) for cap in caps]
            slack = outage_fill._slack(t0, t1)
            if sum(sun) > 0:
                filled["by caps"] += 1
                weights = sun
            elif sum(floors) > slack:
                filled["by exports"] += 1
                weights = floors
            else:
                filled["by time"] += 1
                self.assertLessEqual(solar - sum(tops), slack)
                weights = [p.end - p.start for p in pieces]
            excess = solar - sum(tops)
            for piece, top, weight in zip(pieces, tops, weights, strict=True):
                self.assertGreaterEqual(piece.solar, top - 1e-9)
                self.assertAlmostEqual(piece.solar, top + excess * weight / sum(weights), places=9)
        self.assertGreater(filled["level"], 200)
        self.assertGreater(filled["by caps"], 150)
        self.assertGreater(filled["by exports"], 0)
        self.assertGreater(filled["by time"], 0)
        self.assertGreater(filled["no whole hour"], 100)


class SolarCapTests(FillTestCase):
    """``_solar_caps``: what the panels made in each slice's window on the best days, and their cache."""

    SPANS = [(at(9), at(10)), (at(10), at(11)), (at(11), at(11, 1))]

    def slices(self):
        return [outage_fill._Slice(start, end, 1.0, 0.0, 0.0) for start, end in self.SPANS]

    def caps(self, conn=None):
        return outage_fill._solar_caps(conn or self.conn, self.slices(), at(9), at(11, 1))

    def test_a_cap_is_the_best_days_mean_power_over_the_slice(self):
        self.sun(at(9, 10, NOV_11 - DAY), 1.0)
        self.sun(at(9, 20, NOV_11 - DAY), 3.0)
        self.sun(at(9, 50, NOV_11 + 3 * DAY), 0.5)
        self.sun(at(10, 30, NOV_11 - 2 * DAY), -0.4)
        self.sun(at(11, 0, NOV_11 - 5 * DAY), 6.0)
        self.assertEqual([round(cap, 12) for cap in self.caps()], [2.0, 0.0, 0.1])

    def test_a_short_slice_looks_at_least_cap_min_window_seconds_around_it(self):
        widen = (outage_fill.CAP_MIN_WINDOW_SECONDS - 60) // 2
        for name, ts, found in (
            ("first second", at(11, 0, NOV_11 - DAY) - widen, True),
            ("last second", at(11, 1, NOV_11 - DAY) + widen - 1, True),
            ("a second early", at(11, 0, NOV_11 - DAY) - widen - 1, False),
            ("at the end", at(11, 1, NOV_11 - DAY) + widen, False),
        ):
            with self.subTest(name):
                self.clear_site()
                self.sun(ts, 6.0)
                cap = self.caps()[2]
                if found:
                    self.assertAlmostEqual(cap, 0.1, places=12)
                else:
                    self.assertIsNone(cap)

    def test_a_short_slice_at_the_edge_widens_into_the_last_day_searched_too(self):
        """Readings are read up to ``t1`` plus the days searched and the widening, so it is not cut there."""
        self.sun(at(11, 3, NOV_11 + (SOLAR_CAP_DAYS - 1) * DAY), 6.0)
        self.assertAlmostEqual(self.caps()[2], 0.1, places=12)
        self.clear_site()
        self.sun(at(11, 3, NOV_11 + SOLAR_CAP_DAYS * DAY), 6.0)
        self.assertEqual(self.caps()[2], 0.1)

    def test_caps_are_kept_once_every_day_searched_is_past(self):
        self.sun(at(9, 30, NOV_11 - DAY), 2.0)
        self.sun(at(9, 30, NOV_11 + (SOLAR_CAP_DAYS + 1) * DAY), 0.0)
        first = self.caps()
        self.assertEqual(first, [2.0, None, None])
        self.sun(at(10, 30, NOV_11 - DAY), 2.0)
        self.assertEqual(self.caps(), first)
        self.assertEqual(len(outage_fill._cap_cache), 1)
        clear_cap_cache()
        self.assertEqual(outage_fill._cap_cache, {})
        self.assertEqual(self.caps(), [2.0, 2.0, None])

    def test_caps_are_not_kept_while_a_day_searched_is_still_to_come(self):
        self.sun(at(9, 30, NOV_11 - DAY), 2.0)
        self.sun(at(8, 30, NOV_11 + SOLAR_CAP_DAYS * DAY), 0.0)
        self.assertEqual(self.caps(), [2.0, None, None])
        self.sun(at(10, 30, NOV_11 + DAY), 2.0)
        self.assertEqual(self.caps(), [2.0, 2.0, None])
        self.assertEqual(outage_fill._cap_cache, {})
        self.sun(at(11, 1, NOV_11 + SOLAR_CAP_DAYS * DAY), 0.0)
        self.assertEqual(self.caps(), [2.0, 2.0, 0.0])
        self.assertEqual(outage_fill._cap_cache, {})
        widened = at(11, 1, NOV_11 + SOLAR_CAP_DAYS * DAY) + outage_fill.CAP_MIN_WINDOW_SECONDS
        self.sun(widened - 1, 0.0)
        self.assertEqual(self.caps(), [2.0, 2.0, 0.0])
        self.assertEqual(outage_fill._cap_cache, {})
        self.sun(widened, 0.0)
        self.assertEqual(self.caps(), [2.0, 2.0, 0.0])
        self.assertEqual(len(outage_fill._cap_cache), 1)

    def test_with_three_days_or_more_the_cap_is_the_second_best_day(self):
        """One day with a spurious reading cannot lift the cap once ``CAP_ROBUST_DAYS`` days have readings."""
        self.assertEqual(outage_fill.CAP_ROBUST_DAYS, 3)
        for name, days, cap in (
            ("one day", {-1: 5.0}, 5.0),
            ("two days", {-1: 1.0, 2: 5.0}, 5.0),
            ("three days", {-1: 1.0, 2: 5.0, -3: 2.0}, 2.0),
            ("four days", {-1: 1.0, 2: 5.0, -3: 2.0, 4: 3.0}, 3.0),
            ("the best two alike", {-1: 1.0, 2: 5.0, -3: 5.0}, 5.0),
            ("a day without sun among them", {-1: 0.0, 2: 5.0, -3: 0.0}, 0.0),
        ):
            with self.subTest(name):
                self.clear_site()
                for day, kw in days.items():
                    self.sun(at(9, 30, NOV_11 + day * DAY), kw)
                self.assertEqual(self.caps()[0], cap)

    def test_a_reading_beyond_what_the_site_can_make_counts_as_the_most_it_can(self):
        """``pv_p`` is clamped to 0 to ``SITE_MAX_KW``: a spike of 1000 kW caps an hour at the site's most."""
        spike = 1000.0
        self.assertGreater(spike, SITE_MAX_KW)
        self.sun(at(9, 10, NOV_11 - DAY), spike)
        self.sun(at(9, 40, NOV_11 - DAY), 1.0)
        self.sun(at(10, 30, NOV_11 + DAY), -spike)
        caps = self.caps()
        self.assertAlmostEqual(caps[0], (SITE_MAX_KW + 1.0) / 2, places=12)
        self.assertEqual(caps[1], 0.0)
        self.clear_site()
        for day, kw in ((-1, spike), (1, 2.0), (2, 1.5)):
            self.sun(at(9, 30, NOV_11 + day * DAY), kw)
        self.assertEqual(self.caps()[0], 2.0)

    def test_caps_are_not_kept_for_a_database_in_memory(self):
        conn = store.connect(Path(":memory:"))
        self.addCleanup(conn.close)
        for ts, kw in ((at(9, 30, NOV_11 - DAY), 2.0), (at(9, 30, NOV_11 + (SOLAR_CAP_DAYS + 1) * DAY), 0.0)):
            store.record_poll(conn, ts, "h", readings(ts, kw, 1.0, 1.0, 1.0, 0.0))
        self.assertEqual(self.caps(conn), [2.0, None, None])
        self.assertEqual(outage_fill._cap_cache, {})
        ts = at(10, 30, NOV_11 - DAY)
        store.record_poll(conn, ts, "h", readings(ts, 2.0, 1.0, 1.0, 1.0, 0.0))
        self.assertEqual(self.caps(conn), [2.0, 2.0, None])

    def test_a_kept_cap_is_only_for_its_own_database_and_outage(self):
        self.sun(at(9, 30, NOV_11 - DAY), 2.0)
        self.sun(at(9, 30, NOV_11 + (SOLAR_CAP_DAYS + 1) * DAY), 0.0)
        self.caps()
        other = outage_fill._solar_caps(self.conn, self.slices()[:2], at(9), at(11))
        self.assertEqual(other, [2.0, None])
        self.assertEqual(len(outage_fill._cap_cache), 2)
        path = Path(self.conn.execute("PRAGMA database_list").fetchone()[2])
        sibling = store.connect(path.with_name("u.db"))
        self.addCleanup(sibling.close)
        self.assertEqual(self.caps(sibling), [None, None, None])


class PgeLookupTests(FillTestCase):
    """``_pge_slices`` reads PG&E's hours by their start, bounded on both sides."""

    def test_an_hour_that_starts_before_the_outage_is_found(self):
        write_pge(self.conn, at(1) - 30 * HOUR, [(0.5, 0.0)] * 32)
        pieces = fill_outage(self.conn, at(1, 59), at(3), 0.0, imported=0.51, exported=0.0)
        self.assertFilled(pieces, at(1, 59), at(3), 0.0, imported=0.51, exported=0.0)
        self.assertEqual([(p.start, p.end) for p in pieces], [(at(1, 59), at(2)), (at(2), at(3))])
        self.assertEqual([p.whole for p in pieces], [False, True])
        slices = outage_fill._pge_slices(self.conn, at(1, 30), at(2, 30))
        self.assertEqual([(s.start, s.end) for s in slices], [(at(1, 30), at(2)), (at(2), at(2, 30))])
        self.assertIsNone(fill_outage(self.conn, at(1, 30), at(2, 30), 0.0, imported=0.5, exported=0.0))

    def test_a_row_starting_a_lookback_or_more_before_the_outage_is_not_read(self):
        long_row = {"start": at(1) - HOUR_LOOKBACK_SECONDS, "end": at(3), "net_kwh": 1.0}
        store.upsert_utility_hours(self.conn, [long_row], fetched=0)
        self.assertIsNone(fill_outage(self.conn, at(1), at(2), 0.0, net=0.1))

    def test_the_lookup_uses_the_primary_key_on_both_sides(self):
        write_pge(self.conn, at(0), [(0.5, 0.0)] * 24)
        statements = []
        self.conn.set_trace_callback(statements.append)
        try:
            fill_outage(self.conn, at(1, 20), at(3, 40), 0.0, net=1.0)
        finally:
            self.conn.set_trace_callback(None)
        lookups = [s for s in statements if "FROM utility_hours" in s]
        self.assertEqual(len(lookups), 1)
        plan = " ".join(row[3] for row in self.conn.execute("EXPLAIN QUERY PLAN " + lookups[0]))
        self.assertIn("USING INTEGER PRIMARY KEY (rowid>? AND rowid<?)", plan)


class ShareSolarTests(unittest.TestCase):
    """``_share_solar`` on slices set by hand: the gross floor, the caps and one home level between them."""

    def share(self, rows, solar, caps, slack=SLACK_KWH):
        slices = [outage_fill._Slice(0, HOUR, f, imported, exported) for f, imported, exported in rows]
        return slices, outage_fill._share_solar(slices, solar, caps, slack)

    def test_worked_cases(self):
        three = [(1.0, 0.0, 2.0), (1.0, 1.0, 0.0), (1.0, 3.0, 0.0)]
        for rows, solar, caps, expected in (
            (three, 2.0, [5.0, 5.0, 5.0], [2.0, 0.0, 0.0]),
            (three, 3.0, [5.0, 5.0, 5.0], [3.0, 0.0, 0.0]),
            (three, 6.0, [5.0, 5.0, 5.0], [4.5, 1.5, 0.0]),
            (three, 6.0, [2.5, 5.0, 5.0], [2.5, 2.75, 0.75]),
            (three, 6.0, [None, 5.0, 5.0], [2.0, 3.0, 1.0]),
            (three, 12.0, [5.0, 5.0, 5.0], [5.0, 4.5, 2.5]),
            (three, 10.0, [1.0, 2.0, 2.0], [2.8, 3.6, 3.6]),
            (three, 2.0, [None, None, None], [2.0, 0.0, 0.0]),
            (three, 4.0, [None, None, None], [4.0, 0.0, 0.0]),
            ([(0.5, 1.0, 0.0), (1.0, 1.0, 0.0)], 0.5, [9.0, 9.0], [0.0, 0.5]),
            ([(0.5, 1.0, 0.0), (1.0, 1.0, 0.0)], 1.25, [9.0, 9.0], [1 / 12, 7 / 6]),
            ([(1.0, 0.0, 0.0)], 0.04, [0.0], [0.04]),
            ([(1.0, 1.0, 0.0)], 0.1, [0.045], [0.1]),
        ):
            with self.subTest(rows=rows, solar=solar, caps=caps):
                _, shares = self.share(rows, solar, caps)
                self.assertEqual([round(v, 9) for v in shares], [round(v, 9) for v in expected])

    def test_none_when_solar_cannot_fit(self):
        rows = [(1.0, 0.0, 2.0), (1.0, 1.0, 0.0)]
        self.assertIsNone(self.share(rows, 1.9, [5.0, 5.0])[1])
        self.assertIsNone(self.share([(1.0, 1.0, 0.0)], SLACK_KWH * 2, [0.0])[1])
        self.assertIsNone(self.share([(1.0, 1.0, 0.0)], 0.2, [None], slack=0.1)[1])
        self.assertEqual(self.share([(1.0, 1.0, 0.0)], 0.2, [None], slack=0.2)[1], [0.2])

    def test_solar_beyond_the_caps_goes_by_the_caps_on_top_of_what_was_sent_out(self):
        """Known caps take the excess over the tops; a slice with an unknown cap keeps only its export."""
        rows = [(1.0, 0.0, 1.0), (1.0, 0.5, 0.0), (1.0, 0.0, 0.0)]
        _, shares = self.share(rows, 7.0, [None, 1.0, 3.0])
        self.assertEqual([round(v, 9) for v in shares], [1.0, 1.5, 4.5])
        _, shares = self.share(rows, 7.0, [0.5, 0.0, 1.5])
        self.assertEqual([round(v, 9) for v in shares], [1.0 + 1.125, 0.0, 1.5 + 3.375])

    def test_solar_beyond_exports_with_unknown_caps_goes_by_the_exports(self):
        """No reading on the days around, but energy was sent out: the excess follows what was sent out."""
        rows = [(1.0, 0.0, 1.0), (1.0, 0.5, 0.0), (1.0, 0.0, 3.0)]
        for caps in ([None, None, None], [0.0, None, 0.0]):
            with self.subTest(caps=caps):
                _, shares = self.share(rows, 6.0, caps)
                self.assertEqual([round(v, 9) for v in shares], [1.5, 0.0, 4.5])
        _, shares = self.share(rows, 6.0, [0.0, None, SLACK_KWH / 4])
        self.assertEqual([round(v, 9) for v in shares], [1.0, 0.0, 5.0])

    def test_trace_exports_at_night_cannot_take_more_than_counter_noise(self):
        """Exports adding up to no more than the slack are noise, so they do not draw solar to them."""
        rows = [(1.0, 0.5, SLACK_KWH / 5), (1.0, 0.5, 0.0), (1.0, 0.5, SLACK_KWH / 5)]
        for caps in ([None, None, None], [0.0, 0.0, 0.0]):
            with self.subTest(caps=caps):
                self.assertIsNone(self.share(rows, 1.0, caps)[1])
                self.assertIsNone(self.share(rows, 2 * SLACK_KWH / 5 + SLACK_KWH * 1.01, caps)[1])
                solar = 2 * SLACK_KWH / 5 + SLACK_KWH * 0.6
                _, shares = self.share(rows, solar, caps)
                spread = SLACK_KWH * 0.2
                expected = [SLACK_KWH / 5 + spread, spread, SLACK_KWH / 5 + spread]
                self.assertEqual([round(v, 12) for v in shares], [round(v, 12) for v in expected])

    def test_a_little_less_solar_than_was_sent_out_scales_the_exports_down(self):
        rows = [(1.0, 0.0, 1.0), (1.0, 0.5, 0.0), (1.0, 0.0, 3.0)]
        _, shares = self.share(rows, 4.0 - SLACK_KWH, [5.0, 5.0, 5.0])
        scale = (4.0 - SLACK_KWH) / 4.0
        self.assertEqual([round(v, 12) for v in shares], [round(scale, 12), 0.0, round(3.0 * scale, 12)])
        self.assertIsNone(self.share(rows, 4.0 - SLACK_KWH * 1.01, [5.0, 5.0, 5.0])[1])

    @staticmethod
    def expected_beyond(rows, caps, solar, slack=SLACK_KWH):
        """What ``_share_solar`` gives once solar fills the room under the caps, or None (see the module).

        The tops are filled and the rest goes on top of them by the caps, else by what was sent out,
        else (night, slices of one hour each) evenly when it is no more than ``slack``.
        """
        floors = [exported for _, _, exported in rows]
        sent = sum(floors)
        if solar < sent:
            return [floor * solar / sent for floor in floors] if sent - solar <= slack else None
        tops = [max(cap or 0.0, floor) for cap, floor in zip(caps, floors, strict=True)]
        sun = [max(cap or 0.0, 0.0) for cap in caps]
        if sum(sun) > 0:
            weights = sun
        elif sent > slack:
            weights = floors
        else:
            if solar - sum(tops) > slack:
                return None
            weights = [1.0] * len(rows)
        excess = solar - sum(tops)
        return [top + excess * w / sum(weights) for top, w in zip(tops, weights, strict=True)]

    def test_random_cases_add_up_and_keep_one_level_between_the_bounds(self):
        rng = random.Random(7)
        for _ in range(500):
            rows = [
                (
                    rng.uniform(0.05, 1.0),
                    rng.choice((0.0, rng.uniform(0.0, 3.0))),
                    rng.choice((0.0, rng.uniform(0.0, 3.0))),
                )
                for _ in range(rng.randint(1, 8))
            ]
            caps = [rng.choice((None, 0.0, rng.uniform(0.0, 4.0))) for _ in rows]
            floors = [exported for _, _, exported in rows]
            tops = [max(cap or 0.0, floor) for cap, floor in zip(caps, floors, strict=True)]
            if rng.random() < 0.1:
                solar = max(sum(floors) - rng.uniform(0.0, 2 * SLACK_KWH), 0.0)
            else:
                solar = sum(floors) + rng.uniform(0.0, sum(tops) - sum(floors) + 2.0)
            with self.subTest(rows=rows, caps=caps, solar=solar):
                slices, shares = self.share(rows, solar, caps)
                if sum(tops) <= 0:
                    self.assertEqual(shares is None, solar > SLACK_KWH)
                    continue
                if solar < sum(floors) or solar >= sum(tops):
                    expected = self.expected_beyond(rows, caps, solar)
                    if expected is None:
                        self.assertIsNone(shares)
                        continue
                    self.assertAlmostEqual(sum(shares), solar, places=9)
                    for share, value, floor, top in zip(shares, expected, floors, tops, strict=True):
                        self.assertAlmostEqual(share, value, places=9)
                        self.assertGreaterEqual(share, floor - SLACK_KWH - 1e-9)
                        if solar >= sum(tops):
                            self.assertGreaterEqual(share, top - 1e-9)
                    continue
                self.assertAlmostEqual(sum(shares), solar, places=9)
                levels = []
                for s, share, floor, top in zip(slices, shares, floors, tops, strict=True):
                    self.assertGreaterEqual(share, floor - 1e-9)
                    self.assertLessEqual(share, top + 1e-9)
                    if floor + 1e-6 < share < top - 1e-6:
                        levels.append((share - floor + s.imported) / s.fraction)
                if levels:
                    level = sum(levels) / len(levels)
                    for found in levels:
                        self.assertAlmostEqual(found, level, places=5)
                    for s, share, floor, top in zip(slices, shares, floors, tops, strict=True):
                        if top <= floor + 1e-6:
                            continue
                        if share <= floor + 1e-6:
                            self.assertLessEqual(level * s.fraction - s.imported, 1e-5)
                        elif share >= top - 1e-6:
                            self.assertGreaterEqual(level * s.fraction - s.imported, top - floor - 1e-5)


    def test_shares_carry_on_across_the_room_under_the_caps(self):
        """Just under and just over the room (the tops' sum), every slice's share is the same to 1e-6."""
        rng = random.Random(20261219)
        cases = [
            ([(1.0, 0.5, 0.0), (1.0, 0.0, 2.0), (1.0, 0.5, 0.0)], [0.8, 4.0, 0.8]),
            ([(1.0, 0.0, 2.0), (1.0, 1.0, 0.0), (1.0, 3.0, 0.0)], [1.0, 2.0, 2.0]),
            ([(1.0, 1.0, 0.0)], [0.045]),
            ([(1.0, 0.0, 1.0), (1.0, 0.5, 0.0), (1.0, 0.0, 3.0)], [None, None, None]),
        ]
        for _ in range(300):
            rows = [
                (
                    rng.uniform(0.05, 1.0),
                    rng.choice((0.0, rng.uniform(0.0, 3.0))),
                    rng.choice((0.0, rng.uniform(0.0, 3.0))),
                )
                for _ in range(rng.randint(1, 8))
            ]
            cases.append((rows, [rng.choice((None, 0.0, rng.uniform(0.0, 4.0))) for _ in rows]))
        checked = 0
        for rows, caps in cases:
            room = sum(max(cap or 0.0, exported) for cap, (_, _, exported) in zip(caps, rows, strict=True))
            if room <= 1e-3:
                continue
            with self.subTest(rows=rows, caps=caps):
                _, below = self.share(rows, room - 1e-9, caps)
                _, above = self.share(rows, room + 1e-9, caps)
                self.assertIsNotNone(below)
                self.assertIsNotNone(above)
                for under, over in zip(below, above, strict=True):
                    self.assertLess(abs(under - over), 1e-6)
                checked += 1
        self.assertGreater(checked, 200)


class AddPiecesTests(unittest.TestCase):
    def test_pieces_are_shared_by_time_and_kept_apart_as_filled(self):
        buckets = [Bucket(0, HOUR, "a"), Bucket(HOUR, 2 * HOUR, "b"), Bucket(2 * HOUR, 3 * HOUR, "c")]
        buckets[0].values["production"] = 0.5
        covered = [100, 0, 0]
        pieces = [Piece(1800, 5400, solar=2.0, imported=1.0, exported=0.0)]
        add_pieces(pieces, buckets, common.SITE_PIECE_VALUES, covered)
        self.assertEqual(buckets[0].values, {"production": 1.5, "consumption": 1.5, "net": 0.5})
        self.assertEqual(buckets[0].filled, {"production": 1.0, "consumption": 1.5, "net": 0.5})
        self.assertEqual(buckets[1].filled, {"production": 1.0, "consumption": 1.5, "net": 0.5})
        self.assertEqual(buckets[1].values, buckets[1].filled)
        self.assertEqual((buckets[2].values, buckets[2].filled, buckets[2].has_data), ({}, {}, False))
        self.assertTrue(buckets[0].has_data and buckets[1].has_data)
        self.assertFalse(buckets[0].estimated or buckets[1].estimated)
        self.assertEqual(covered, [1900, 1800, 0])

    def test_pieces_outside_the_buckets_are_left_out(self):
        buckets = [Bucket(HOUR, 2 * HOUR, "b")]
        outside = [Piece(0, HOUR, 1.0, 0.0, 0.0), Piece(2 * HOUR, 3 * HOUR, 1.0, 0.0, 0.0)]
        add_pieces(outside, buckets, {"production": "solar"})
        self.assertEqual((buckets[0].values, buckets[0].has_data), ({}, False))
        add_pieces([Piece(0, 2 * HOUR, 1.0, 0.0, 0.0)], [], {"production": "solar"})


class ScenarioTestCase(DatabaseTestCase):
    """``write_days`` for Nov 10-12 and PG&E's hours for them (see the module docstring)."""

    def setUp(self):
        super().setUp()
        api.clear_scale_cache()
        clear_cap_cache()
        write_days(self.conn, FIRST_DAY, 3)
        write_pge_days(self.conn, FIRST_DAY, 3)

    def drop_pge(self, hour: int | None = None) -> None:
        """Forget PG&E's hours: all of them, or only the one at ``hour`` o'clock on Nov 11."""
        if hour is None:
            self.conn.execute("DELETE FROM utility_hours")
        else:
            self.conn.execute("DELETE FROM utility_hours WHERE start = ?", (at(hour),))
        self.conn.commit()


class FillSiteBucketsTests(ScenarioTestCase):
    def fill(self, first: date = FIRST_DAY, last: date = LAST_DAY, span: str = "day"):
        buckets = span_buckets(span, first, last, LA)
        return buckets, common.fill_site_buckets(self.conn, buckets)

    def snapshot(self):
        buckets, covered = self.fill()
        return [(b.values, b.estimated, b.has_data, b.filled) for b in buckets], covered

    def test_the_whole_hours_of_a_filled_outage_are_filled_and_its_edges_estimated(self):
        """Each hour comes back as ``truth`` gives it.

        The outage's 15 kWh of solar is exactly the room under the caps (Nov 10 and 12), so every hour
        sits at its cap (see ``test_solar_exactly_filling_the_caps_puts_every_hour_at_its_cap``). Its
        whole hours are filled, not estimated and covered; 7 and 4 o'clock hold their share as an
        estimate, with only their logged minutes covered.
        """
        buckets, covered = self.fill(OUTAGE_DAY, OUTAGE_DAY)
        for hour, bucket in enumerate(buckets):
            with self.subTest(hour=hour):
                self.assertEqual(bucket.estimated, hour in EDGE_HOURS)
                self.assertTrue(bucket.has_data)
                logged = {7: 25 * 60, 16: 20 * 60}
                self.assertEqual(covered[hour], logged.get(hour, HOUR))
                expected = truth(hour)
                self.assertAlmostEqual(bucket.values["production"], expected["solar"], delta=0.05)
                self.assertAlmostEqual(bucket.values["consumption"], expected["home"], delta=0.05)
                self.assertAlmostEqual(
                    bucket.values["net"], expected["imported"] - expected["exported"], delta=0.05
                )
                self.assertAlmostEqual(
                    bucket.values["consumption"], bucket.values["production"] + bucket.values["net"], places=9
                )
                if hour in WHOLE_HOURS:
                    self.assertEqual(bucket.filled, bucket.values)
                else:
                    self.assertEqual(bucket.filled, {})
        self.assertAlmostEqual(sum(b.filled.get("production", 0.0) for b in buckets), OUTAGE_SOLAR, places=9)
        filled_home = sum(b.filled.get("consumption", 0.0) for b in buckets)
        whole_home = sum(buckets[h].values["consumption"] for h in WHOLE_HOURS)
        self.assertAlmostEqual(filled_home, whole_home, places=9)
        self.assertAlmostEqual(filled_home, len(WHOLE_HOURS), delta=0.05)

    def test_with_pge_reading_like_the_pvs_every_hour_comes_back_exactly(self):
        """Each hour comes back as ``truth`` gives it.

        The outage's 15 kWh of solar is exactly the room under the caps (Nov 10 and 12), so every hour
        sits at its cap (see ``test_solar_exactly_filling_the_caps_puts_every_hour_at_its_cap``).
        """
        write_pge_days(self.conn, FIRST_DAY, 3, scale=1.0)
        buckets, _ = self.fill(OUTAGE_DAY, OUTAGE_DAY)
        for hour, bucket in enumerate(buckets):
            with self.subTest(hour=hour):
                expected = truth(hour)
                self.assertAlmostEqual(bucket.values["production"], expected["solar"], places=6)
                self.assertAlmostEqual(bucket.values["consumption"], expected["home"], places=6)

    def test_the_fill_only_moves_energy_between_hours(self):
        hourly, _ = self.fill()
        daily, _ = self.fill(span="month")
        self.drop_pge()
        lumped, _ = self.fill()
        lumped_daily, _ = self.fill(span="month")
        for series in common.SITE_SERIES:
            with self.subTest(series=series):
                total = sum(b.values.get(series, 0.0) for b in lumped)
                self.assertAlmostEqual(sum(b.values.get(series, 0.0) for b in hourly), total, places=9)
                for filled, before in zip(daily, lumped_daily, strict=True):
                    kwh = before.values.get(series, 0.0)
                    self.assertAlmostEqual(filled.values.get(series, 0.0), kwh, places=9)
        outage_day = next(b for b in daily if b.start == midnight(OUTAGE_DAY, LA))
        self.assertAlmostEqual(outage_day.filled["production"], OUTAGE_SOLAR, places=9)
        whole = [b for b in hourly if b.filled]
        self.assertEqual([local_date(b.start, LA) for b in whole], [OUTAGE_DAY] * len(WHOLE_HOURS))
        for series in common.SITE_SERIES:
            self.assertAlmostEqual(outage_day.filled[series], sum(b.filled[series] for b in whole), places=9)
        self.assertEqual([b for b in daily if b.estimated], [outage_day])
        self.assertEqual([b.start for b in hourly if b.estimated], [at(h) for h in EDGE_HOURS])
        self.assertFalse(any(b.filled for b in lumped + lumped_daily))

    def test_without_every_pge_hour_the_outage_stays_one_estimated_lump(self):
        self.drop_pge()
        before = self.snapshot()
        buckets, covered = before[0][24:48], before[1][24:48]
        self.assertEqual([hour for hour, (_, estimated, _, _) in enumerate(buckets) if estimated], [16])
        self.assertAlmostEqual(buckets[16][0]["production"], OUTAGE_SOLAR, places=9)
        empty = [hour for hour, (_, _, has_data, _) in enumerate(buckets) if not has_data]
        self.assertEqual(empty, list(range(8, 16)))
        self.assertEqual((covered[7], covered[16]), (25 * 60, 20 * 60))
        for hour in (7, 12, 16):
            with self.subTest(missing=hour):
                write_pge_days(self.conn, FIRST_DAY, 3)
                self.drop_pge(hour)
                self.assertEqual(self.snapshot(), before)


class WholeHourTests(DatabaseTestCase):
    """Only whole clock hours of an outage are filled: ``write_days`` with other outages on Nov 11."""

    def setUp(self):
        super().setUp()
        api.clear_scale_cache()
        clear_cap_cache()
        self.tariff = billing.Tariff(HOUSEHOLD)

    def write(self, t0: int, t1: int) -> None:
        """Nov 10-12 logged with an outage from ``t0`` to ``t1``, and PG&E's hours for all three days."""
        write_days(self.conn, FIRST_DAY, 3, outage=(t0, t1))
        write_pge_days(self.conn, FIRST_DAY, 3)

    def drop_pge(self) -> None:
        self.conn.execute("DELETE FROM utility_hours")
        self.conn.commit()

    def energy(self, span: str = "day"):
        buckets = span_buckets(span, FIRST_DAY, LAST_DAY, LA)
        covered = common.fill_site_buckets(self.conn, buckets)
        return buckets, covered

    def nov_11(self, buckets, covered=None):
        """The hourly buckets of Nov 11 (and their covered seconds)."""
        day = [i for i, b in enumerate(buckets) if local_date(b.start, LA) == OUTAGE_DAY]
        if covered is None:
            return [buckets[i] for i in day]
        return [buckets[i] for i in day], [covered[i] for i in day]

    def priced(self) -> dict[int, billing.Hour]:
        items = billing.hours(self.conn, self.tariff, LA, OUTAGE_DAY, OUTAGE_DAY)
        return {datetime.fromtimestamp(h.start, LA).hour: h for h in items}

    def money(self) -> list[dict]:
        per_bucket, _ = billing.bucket_money(self.conn, HOUSEHOLD, LA, make_buckets("day", OUTAGE_DAY, LA))
        return per_bucket

    def assertTotalsKept(self):
        """Every series adds up to the same per day, and per hour outside Nov 11, as with no PG&E hours."""
        hourly, _ = self.energy()
        daily, _ = self.energy("month")
        items = billing.hours(self.conn, self.tariff, LA, FIRST_DAY, LAST_DAY)
        self.drop_pge()
        lumped, _ = self.energy()
        lumped_daily, _ = self.energy("month")
        spread = billing.hours(self.conn, self.tariff, LA, FIRST_DAY, LAST_DAY)
        for series in common.SITE_SERIES:
            with self.subTest(series=series):
                total = sum(b.values.get(series, 0.0) for b in lumped)
                self.assertAlmostEqual(sum(b.values.get(series, 0.0) for b in hourly), total, places=9)
                for filled, before in zip(daily, lumped_daily, strict=True):
                    kwh = before.values.get(series, 0.0)
                    self.assertAlmostEqual(filled.values.get(series, 0.0), kwh, places=9)
                for filled, before in zip(hourly, lumped, strict=True):
                    if local_date(filled.start, LA) != OUTAGE_DAY:
                        self.assertEqual(filled.values, before.values)
        self.assertEqual([h.start for h in items], [h.start for h in spread])
        for name in ("solar", "imported", "exported"):
            with self.subTest(name):
                total = sum(getattr(h, name) for h in spread)
                self.assertAlmostEqual(sum(getattr(h, name) for h in items), total, places=9)

    def test_a_40_minute_night_outage_is_not_filled_but_estimated_as_before(self):
        self.write(at(2, 10), at(2, 50))
        buckets, covered = self.energy()
        hours, logged = self.nov_11(buckets, covered)
        self.assertEqual([h for h, b in enumerate(hours) if b.estimated], [2])
        self.assertFalse(any(b.filled for b in buckets))
        self.assertEqual(logged[2], 20 * 60)
        self.assertAlmostEqual(hours[2].values["consumption"], truth(2)["home"], places=6)
        self.assertEqual(hours[2].values["production"], 0.0)
        history = api.history(self.conn, "day", OUTAGE_DAY, LA, LAST_DAY, HOUSEHOLD)["buckets"]
        self.assertTrue(all(b["filled"] is None and b["money_filled"] is None for b in history))
        self.assertEqual([h for h, b in enumerate(history) if b["estimated"]], [2])
        self.assertEqual([h for h, b in enumerate(history) if not b["complete"]], [2])
        priced = self.priced()
        self.assertEqual(sum(h.filled for h in priced.values()), 0.0)
        self.assertEqual([hour for hour, h in priced.items() if h.estimated], [2])
        money = self.money()
        self.assertTrue(all(dollars["money_filled"] is None for dollars in money))
        self.assertEqual([h for h, dollars in enumerate(money) if dollars["money_estimated"]], [2])
        before = [(b.values, b.estimated, b.has_data, b.filled) for b in buckets], covered
        self.drop_pge()
        lumped, lumped_covered = self.energy()
        after = [(b.values, b.estimated, b.has_data, b.filled) for b in lumped], lumped_covered
        self.assertEqual(after, before)
        self.assertEqual(self.priced(), priced)

    def test_an_outage_from_10_20_to_1_40_fills_11_and_12_and_estimates_10_and_1(self):
        self.write(at(10, 20), at(13, 40))
        buckets, covered = self.energy()
        hours, logged = self.nov_11(buckets, covered)
        for hour, bucket in enumerate(hours):
            with self.subTest(hour=hour):
                self.assertEqual(bucket.estimated, hour in (10, 13))
                self.assertEqual(logged[hour], {10: 20 * 60, 13: 20 * 60}.get(hour, HOUR))
                if hour in (11, 12):
                    self.assertEqual(bucket.filled, bucket.values)
                else:
                    self.assertEqual(bucket.filled, {})
                expected = truth(hour)
                self.assertAlmostEqual(bucket.values["production"], expected["solar"], delta=0.05)
                self.assertAlmostEqual(bucket.values["consumption"], expected["home"], delta=0.05)
        self.assertEqual([b.start for b in buckets if b.filled], [at(11), at(12)])
        daily, _ = self.energy("month")
        outage_day = next(b for b in daily if b.start == midnight(OUTAGE_DAY, LA))
        self.assertTrue(outage_day.estimated)
        for series in common.SITE_SERIES:
            whole = hours[11].values[series] + hours[12].values[series]
            self.assertAlmostEqual(outage_day.filled[series], whole, places=9)
        history = api.history(self.conn, "day", OUTAGE_DAY, LA, LAST_DAY, HOUSEHOLD)["buckets"]
        self.assertEqual([h for h, b in enumerate(history) if b["filled"]], [11, 12])
        self.assertEqual([h for h, b in enumerate(history) if b["estimated"]], [10, 13])
        self.assertEqual([h for h, b in enumerate(history) if not b["complete"]], [10, 13])
        self.assertMoneyFilledOnlyForWholeHours(whole_hours=(11, 12), edges=(10, 13))
        self.assertTotalsKept()

    def test_an_outage_of_exactly_11_to_12_fills_11(self):
        self.write(at(11), at(12))
        buckets, covered = self.energy()
        hours, logged = self.nov_11(buckets, covered)
        self.assertEqual([b.start for b in buckets if b.filled], [at(11)])
        self.assertFalse(any(b.estimated for b in buckets))
        self.assertEqual(logged, [HOUR] * 24)
        self.assertEqual(hours[11].filled, hours[11].values)
        self.assertAlmostEqual(hours[11].values["production"], truth(11)["solar"], delta=0.05)
        self.assertAlmostEqual(hours[11].values["consumption"], truth(11)["home"], delta=0.05)
        self.assertMoneyFilledOnlyForWholeHours(whole_hours=(11,), edges=())
        self.assertTotalsKept()

    def assertMoneyFilledOnlyForWholeHours(self, whole_hours, edges):
        """``Hour.filled`` is 1 for whole hours, 0 elsewhere; only edges are estimated; dollars match."""
        priced = self.priced()
        for hour, item in priced.items():
            with self.subTest(hour=hour):
                self.assertEqual(item.filled, 1.0 if hour in whole_hours else 0.0)
                self.assertEqual(item.estimated, hour in edges)
        money = self.money()
        self.assertEqual([h for h, d in enumerate(money) if d["money_filled"]], list(whole_hours))
        self.assertEqual([h for h, d in enumerate(money) if d["money_estimated"]], list(edges))
        for hour in whole_hours:
            for key in billing.BUCKET_DOLLAR_KEYS:
                self.assertEqual(money[hour]["money_filled"][key], money[hour][key], key)
        week = make_buckets("week", OUTAGE_DAY, LA)
        per_day, _ = billing.bucket_money(self.conn, HOUSEHOLD, LA, week)
        day = next(d for b, d in zip(week, per_day, strict=True) if b.start == midnight(OUTAGE_DAY, LA))
        self.assertEqual(day["money_estimated"], bool(edges))
        for key in billing.BUCKET_DOLLAR_KEYS:
            share = sum(getattr(priced[hour], key) for hour in whole_hours)
            self.assertAlmostEqual(day["money_filled"][key], share, delta=0.005, msg=key)


class DaylightSavingFillTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        clear_cap_cache()

    def test_both_1_am_hours_of_the_night_clocks_go_back_get_their_own_share(self):
        """Logged from 10 PM Oct 31 to 6 AM Nov 1, 2026, using 0.1 kWh more each hour, but not 12:30-3:30.

        Both 1 AM hours and 2 AM are whole and filled; 12 AM and 3 AM are half logged and estimated.
        """
        start, end = local_ts(2026, 10, 31, 22), local_ts(2026, 11, 1, 6)
        t0 = local_ts(2026, 11, 1, 0, 30)
        t1 = t0 + 4 * HOUR
        used = [0.5 + 0.1 * index for index in range((end - start) // HOUR)]
        load = 50.0
        for ts in range(start, end + 1, 300):
            if ts > start:
                load += used[(ts - 300 - start) // HOUR] / 12
            if not t0 < ts < t1:
                self.poll(ts, pv_kw=0.0, load_kw=1.0, pv_en=10.0, load_en=load, net_en=load - 10.0)
        write_pge(self.conn, start, [(kwh * PGE_HIGH, 0.0) for kwh in used])
        day = date(2026, 11, 1)
        buckets = api.history(self.conn, "day", day, LA, day)["buckets"]
        self.assertEqual([b["label"] for b in buckets[:4]], ["12 AM", "1 AM", "1 AM", "2 AM"])
        for index, bucket in enumerate(buckets[:6]):
            with self.subTest(bucket=index):
                self.assertAlmostEqual(bucket["consumption"], used[index + 2], places=6)
                self.assertEqual(bucket["estimated"], index in (0, 4))
                self.assertEqual(bucket["complete"], index not in (0, 4))
                self.assertEqual(bucket["filled"] is not None, index in (1, 2, 3))
        for index in (1, 2, 3):
            self.assertEqual(buckets[index]["filled"]["consumption"], buckets[index]["consumption"])
            self.assertEqual(buckets[index]["filled"]["production"], 0.0)


class HistoryFillTests(ScenarioTestCase):
    def history(self, range_kind: str = "day", household: billing.Household | None = None) -> dict:
        return api.history(self.conn, range_kind, OUTAGE_DAY, LA, LAST_DAY, household)

    def test_each_bucket_says_how_much_of_it_was_filled(self):
        data = self.history()
        for hour, bucket in enumerate(data["buckets"]):
            with self.subTest(hour=hour):
                self.assertEqual(bucket["estimated"], hour in EDGE_HOURS)
                self.assertEqual(bucket["complete"], hour not in EDGE_HOURS)
                filled = bucket["filled"]
                if hour not in WHOLE_HOURS:
                    self.assertIsNone(filled)
                    continue
                self.assertEqual(set(filled), {"production", "consumption", "net"})
                for value in filled.values():
                    self.assertEqual(value, common.precise(value))
                self.assertEqual(filled, {key: bucket[key] for key in filled})
        filled_solar = sum(b["filled"]["production"] for b in data["buckets"] if b["filled"])
        self.assertAlmostEqual(filled_solar, OUTAGE_SOLAR, places=5)
        self.assertNotIn("money_filled", data["buckets"][0])

    def test_longer_ranges_carry_the_filled_share_of_each_day(self):
        for range_kind in ("week", "month", "year"):
            with self.subTest(range=range_kind):
                buckets = self.history(range_kind)["buckets"]
                filled = [b for b in buckets if b["filled"]]
                self.assertEqual(len(filled), 1)
                self.assertAlmostEqual(filled[0]["filled"]["production"], OUTAGE_SOLAR, places=5)
                self.assertTrue(all(b["filled"] is None for b in buckets if b not in filled))

    def test_without_pge_the_outage_is_an_estimated_lump_as_before(self):
        self.drop_pge()
        buckets = self.history()["buckets"]
        self.assertTrue(all(b["filled"] is None for b in buckets))
        self.assertEqual([hour for hour, b in enumerate(buckets) if b["estimated"]], [16])
        self.assertEqual([hour for hour, b in enumerate(buckets) if not b["complete"]], list(OUTAGE_HOURS))
        self.assertAlmostEqual(buckets[16]["production"], OUTAGE_SOLAR)
        self.assertTrue(all(not b["has_data"] for b in buckets[8:16]))

    def test_money_mode_also_says_how_many_dollars_were_filled(self):
        data = self.history("day", HOUSEHOLD)
        for hour, bucket in enumerate(data["buckets"]):
            with self.subTest(hour=hour):
                self.assertEqual(bucket["money_estimated"], hour in EDGE_HOURS)
                if hour in WHOLE_HOURS:
                    self.assertEqual(set(bucket["money_filled"]), set(billing.BUCKET_DOLLAR_KEYS))
                    for key in billing.BUCKET_DOLLAR_KEYS:
                        self.assertEqual(bucket["money_filled"][key], bucket[key], key)
                else:
                    self.assertIsNone(bucket["money_filled"])
        month = self.history("month", HOUSEHOLD)["buckets"]
        with_money = {local_date(b["start"], LA): b for b in month if b["net_cost"] is not None}
        self.assertEqual(sorted(with_money), [FIRST_DAY, OUTAGE_DAY, LAST_DAY])
        self.assertIsNotNone(with_money[OUTAGE_DAY]["money_filled"])
        self.assertIsNone(with_money[FIRST_DAY]["money_filled"])
        self.assertTrue(all(b["money_filled"] is None for b in month if b["net_cost"] is None))
        json.dumps(data, allow_nan=False)

    def test_filling_writes_nothing_to_the_database(self):
        before = self.conn.total_changes
        for range_kind in ("day", "week", "month", "year", "lifetime"):
            self.history(range_kind, HOUSEHOLD)
        billing.hours(self.conn, billing.Tariff(HOUSEHOLD), LA, FIRST_DAY, LAST_DAY)
        pge_view.pge_report(self.conn, LA, local_ts(2026, 11, 13, 12), {"state": "idle"}, HOUSEHOLD)
        self.assertEqual(self.conn.total_changes, before)


class BillingFillTests(ScenarioTestCase):
    def setUp(self):
        super().setUp()
        self.tariff = billing.Tariff(HOUSEHOLD)

    def hours(self, first: date = FIRST_DAY, last: date = LAST_DAY) -> list[billing.Hour]:
        return billing.hours(self.conn, self.tariff, LA, first, last)

    def test_each_filled_hour_gets_pges_shape_scaled_to_the_meters(self):
        """Each hour comes back as ``truth`` gives it; only the whole hours are filled, the edges estimated.

        The outage's 15 kWh of solar is exactly the room under the caps (Nov 10 and 12), so every hour
        sits at its cap (see ``test_solar_exactly_filling_the_caps_puts_every_hour_at_its_cap``).
        """
        for item in self.hours(OUTAGE_DAY, OUTAGE_DAY):
            hour = datetime.fromtimestamp(item.start, LA).hour
            with self.subTest(hour=hour):
                self.assertEqual(item.estimated, hour in EDGE_HOURS)
                self.assertEqual(item.filled, 1.0 if hour in WHOLE_HOURS else 0.0)
                expected = truth(hour)
                for name in ("solar", "imported", "exported"):
                    self.assertAlmostEqual(getattr(item, name), expected[name], places=6, msg=name)

    def test_the_fill_only_moves_energy_between_hours(self):
        filled = self.hours()
        self.drop_pge()
        spread = self.hours()
        self.assertEqual([h.start for h in filled], [h.start for h in spread])
        for name in ("solar", "imported", "exported"):
            with self.subTest(name):
                total = sum(getattr(h, name) for h in spread)
                self.assertAlmostEqual(sum(getattr(h, name) for h in filled), total, places=9)
        self.assertEqual(sum(h.filled for h in spread), 0.0)
        estimated = [datetime.fromtimestamp(h.start, LA).hour for h in spread if h.estimated]
        self.assertEqual(estimated, list(OUTAGE_HOURS))
        edges = [datetime.fromtimestamp(h.start, LA).hour for h in filled if h.estimated]
        self.assertEqual(edges, list(EDGE_HOURS))
        whole = [datetime.fromtimestamp(h.start, LA).hour for h in filled if h.filled]
        self.assertEqual(whole, list(WHOLE_HOURS))

    def test_an_hours_money_filled_is_its_filled_share_of_its_dollars(self):
        buckets = make_buckets("day", OUTAGE_DAY, LA)
        per_bucket, _ = billing.bucket_money(self.conn, HOUSEHOLD, LA, buckets)
        priced = {h.start: h for h in self.hours(OUTAGE_DAY, OUTAGE_DAY)}
        for hour, (bucket, dollars) in enumerate(zip(buckets, per_bucket, strict=True)):
            with self.subTest(hour=hour):
                self.assertEqual(dollars["money_estimated"], hour in EDGE_HOURS)
                filled = dollars["money_filled"]
                if hour not in WHOLE_HOURS:
                    self.assertIsNone(filled)
                    continue
                item = priced[bucket.start]
                for key in billing.BUCKET_DOLLAR_KEYS:
                    self.assertEqual(filled[key], round(getattr(item, key), 2), key)
                    self.assertEqual(filled[key], dollars[key], key)

    def test_a_days_money_filled_is_part_of_its_dollars(self):
        buckets = make_buckets("week", OUTAGE_DAY, LA)
        per_bucket, _ = billing.bucket_money(self.conn, HOUSEHOLD, LA, buckets)
        days = {local_date(b.start, LA): dollars for b, dollars in zip(buckets, per_bucket, strict=True)}
        self.assertIsNone(days[FIRST_DAY]["money_filled"])
        self.assertIsNone(days[LAST_DAY]["money_filled"])
        dollars = days[OUTAGE_DAY]
        filled = dollars["money_filled"]
        hours = self.hours(OUTAGE_DAY, OUTAGE_DAY)
        for key in billing.BUCKET_DOLLAR_KEYS:
            with self.subTest(key):
                share = sum(getattr(h, key) * h.filled for h in hours)
                self.assertAlmostEqual(filled[key], share, delta=0.005)
                if key in ("bought", "solar_credit", "without_solar"):
                    self.assertTrue(0.0 < filled[key] <= dollars[key], (filled[key], dollars[key]))
        self.assertAlmostEqual(filled["savings"], filled["without_solar"] - filled["net_cost"], delta=0.015)
        self.assertAlmostEqual(filled["net_cost"], filled["bought"] - filled["solar_credit"], delta=0.015)

    def test_without_pge_no_dollars_are_filled_and_the_outage_is_estimated(self):
        self.drop_pge()
        buckets = make_buckets("day", OUTAGE_DAY, LA)
        per_bucket, _ = billing.bucket_money(self.conn, HOUSEHOLD, LA, buckets)
        self.assertTrue(all(dollars["money_filled"] is None for dollars in per_bucket))
        estimated = [hour for hour, dollars in enumerate(per_bucket) if dollars["money_estimated"]]
        self.assertEqual(estimated, list(OUTAGE_HOURS))


class PgeCheckFillTests(ScenarioTestCase):
    """The check against PG&E reads only the PVS's readings: a filled hour would compare PG&E with itself."""

    NOW = local_ts(2026, 11, 13, 12)

    def test_the_pvs_hours_ignore_pges_hours(self):
        with_pge = pge_view.pvs_hours(self.conn, LA, FIRST_DAY, LAST_DAY)
        self.drop_pge()
        self.assertEqual(pge_view.pvs_hours(self.conn, LA, FIRST_DAY, LAST_DAY), with_pge)
        estimated = [datetime.fromtimestamp(t, LA).hour for t, hour in with_pge.items() if hour["estimated"]]
        self.assertEqual(estimated, list(OUTAGE_HOURS))

    def test_the_hours_of_a_filled_outage_are_counted_as_estimated_not_compared(self):
        priced = billing.hours(self.conn, billing.Tariff(HOUSEHOLD), LA, OUTAGE_DAY, OUTAGE_DAY)
        filled = [datetime.fromtimestamp(h.start, LA).hour for h in priced if h.filled]
        self.assertEqual(filled, list(WHOLE_HOURS))
        report = pge_view.pge_report(self.conn, LA, self.NOW, {"state": "idle"}, HOUSEHOLD)
        summary = report["summary"]
        counts = tuple(summary[name] for name in ("hours", "matched", "flagged", "estimated", "no_pvs"))
        self.assertEqual(counts, (72, 62, 0, 10, 0))
        days = {day["date"]: day for day in report["days"]}
        self.assertEqual((days["2026-11-11"]["estimated"], days["2026-11-11"]["matched"]), (10, 14))
        self.assertEqual(days["2026-11-10"]["estimated"], 0)
        check = pge_view.pge_check(self.conn, LA, self.NOW, {"state": "idle"}, 7)
        self.assertEqual(check["flagged"], 0)


if __name__ == "__main__":
    unittest.main()
