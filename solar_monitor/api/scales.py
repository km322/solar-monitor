"""Fixed chart axes, so that going from one period to the next never rescales a chart."""

from __future__ import annotations

import functools
import itertools
import sqlite3
import threading
import time
from datetime import date, timedelta
from operator import itemgetter
from zoneinfo import ZoneInfo

from ..energy import GAP_SECONDS, PANEL_MAX_KW, counter_deltas, local_date, span_buckets
from .common import first_site_ts, older_grid, panel_numbers, precise, precise_watts
from .past import fill_chart, highest, highest_hour

SCALE_CACHE_SECONDS = 15 * 60
SCALE_HISTORY_DAYS = 730
PANEL_SCALE_DAYS = 30
PANEL_RATED_KW = 0.32
"""What a SunPower AC module is rated at, about."""
SUNNY_DAY_HOURS = 6
FULL_SUN_HOURS = {
    "day": 1,
    "week": SUNNY_DAY_HOURS,
    "month": SUNNY_DAY_HOURS * 7,
    "year": SUNNY_DAY_HOURS * 31,
    "lifetime": 1700,
}
"""The most hours of full sun that one bucket of each kind of chart gets, about."""

_scale_cache: dict[tuple, tuple[float, object]] = {}
_scale_cache_lock = threading.Lock()


def _cached(conn: sqlite3.Connection, key: tuple, compute):
    """The result of ``compute``, which reads years of data, kept for ``SCALE_CACHE_SECONDS``.

    The keys change with the time, so expired results are dropped whenever a new one is stored.
    """
    database = conn.execute("PRAGMA database_list").fetchone()[2]
    full_key = (database, *key)
    with _scale_cache_lock:
        hit = _scale_cache.get(full_key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    value = compute()
    now = time.monotonic()
    with _scale_cache_lock:
        for expired in [k for k, (expires, _) in _scale_cache.items() if expires <= now]:
            del _scale_cache[expired]
        _scale_cache[full_key] = (now + SCALE_CACHE_SECONDS, value)
    return value


def history_extent(conn: sqlite3.Connection, range_kind: str, tz: ZoneInfo, today: date) -> float | None:
    """The most energy (kWh) of any bucket of this kind of chart in the last ``SCALE_HISTORY_DAYS`` days.

    An estimated hour or day is left out: it can hold the energy of a whole outage. The longer buckets count
    all the same. The result is at least ``system_floor_kwh``, so that a new install doesn't start with a
    tiny scale.
    """

    def compute():
        first = first_site_ts(conn)
        if first is None:
            return None
        start = max(local_date(first, tz), today - timedelta(days=SCALE_HISTORY_DAYS))
        if range_kind == "day":
            most = highest_hour(conn, tz, start, today)
        else:
            buckets = span_buckets(range_kind, start, today, tz)
            fill_chart(conn, tz, buckets)
            most = highest(buckets, with_estimated=range_kind != "week")
        return None if most is None else precise(max(most, system_floor_kwh(conn, range_kind)))

    return _cached(conn, ("history", range_kind, str(tz), today.isoformat()), compute)


def older_grid_extent(
    conn: sqlite3.Connection, range_kind: str, tz: ZoneInfo, first_day: date, last_day: date
) -> dict:
    """The highest and lowest net grid energy (kWh) of any bucket, from before the first reading."""

    def compute():
        buckets = span_buckets(range_kind, first_day, last_day, tz)
        nets = [net for net in older_grid(conn, buckets, tz) if net is not None]
        return {"max_kwh": precise(max(nets)), "min_kwh": precise(min(nets))}

    return _cached(conn, ("older", range_kind, str(tz), first_day.isoformat()), compute)


def system_floor_kwh(conn: sqlite3.Connection, range_kind: str) -> float:
    """What all panels on the roof make at their rating in one sunny bucket of this kind of chart."""
    return len(panel_numbers(conn)) * PANEL_RATED_KW * FULL_SUN_HOURS[range_kind]


def panel_scale(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int) -> dict:
    """The most power and the best day (without outages) of any one panel in ``PANEL_SCALE_DAYS`` days.

    They are at least a panel's rating and a sunny day at it, so that a tiny output never looks big.
    ``CROSS JOIN`` makes SQLite read each panel's last days instead of the whole history.
    """

    def compute():
        since = now_ts - PANEL_SCALE_DAYS * 86400
        cursor = conn.cursor()
        cursor.row_factory = None
        rows = cursor.execute(
            "SELECT r.sn, r.msmt, r.lifetime_kwh, r.p_kw FROM panels p CROSS JOIN panel_readings r"
            " ON r.sn = p.sn AND r.msmt >= ? ORDER BY p.sn, r.msmt",
            (since,),
        ).fetchall()
        if not rows:
            return {"power_w_max": None, "daily_kwh_max": None}
        power = max(row[3] or 0.0 for row in rows)
        day_of = functools.cache(functools.partial(local_date, tz=tz))
        best = 0.0
        for _, panel in itertools.groupby(rows, key=itemgetter(0)):
            per_day: dict[date, float] = {}
            for t0, t1, kwh in counter_deltas([row[1:3] for row in panel], True, PANEL_MAX_KW):
                if t1 - t0 > GAP_SECONDS:
                    continue
                day = day_of(t1)
                per_day[day] = per_day.get(day, 0.0) + kwh
            best = max(best, max(per_day.values(), default=0.0))
        return {
            "power_w_max": precise_watts(max(power, PANEL_RATED_KW) * 1000),
            "daily_kwh_max": precise(max(best, PANEL_RATED_KW * SUNNY_DAY_HOURS)),
        }

    return _cached(conn, ("panels", str(tz), now_ts // SCALE_CACHE_SECONDS), compute)
