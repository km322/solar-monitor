"""Fixed chart axes, so that going from one period to the next never rescales a chart."""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from ..energy import GAP_SECONDS, PANEL_MAX_KW, counter_deltas, local_date, span_buckets
from .common import fill_site_buckets, first_site_ts, older_grid, panel_numbers, precise, precise_watts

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
        buckets = span_buckets(range_kind, start, today, tz)
        fill_site_buckets(conn, buckets)
        counted = [b for b in buckets if not (range_kind in ("day", "week") and b.estimated)]
        values = [
            b.values[series]
            for b in counted
            for series in ("production", "consumption")
            if series in b.values
        ]
        if not values:
            return None
        return precise(max(max(values), system_floor_kwh(conn, range_kind)))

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
    """

    def compute():
        since = now_ts - PANEL_SCALE_DAYS * 86400
        power = conn.execute("SELECT MAX(p_kw) FROM panel_readings WHERE msmt >= ?", (since,)).fetchone()[0]
        rows = conn.execute(
            "SELECT sn, msmt, lifetime_kwh FROM panel_readings WHERE msmt >= ? ORDER BY sn, msmt", (since,)
        ).fetchall()
        if not rows:
            return {"power_w_max": None, "daily_kwh_max": None}
        series: dict[str, list[tuple[int, float | None]]] = {}
        for sn, msmt, lifetime in rows:
            series.setdefault(sn, []).append((msmt, lifetime))
        best = 0.0
        for points in series.values():
            per_day: dict[date, float] = {}
            for t0, t1, kwh in counter_deltas(points, True, PANEL_MAX_KW):
                if t1 - t0 > GAP_SECONDS:
                    continue
                day = local_date(t1, tz)
                per_day[day] = per_day.get(day, 0.0) + kwh
            if per_day:
                best = max(best, max(per_day.values()))
        return {
            "power_w_max": precise_watts(max(power or 0.0, PANEL_RATED_KW) * 1000),
            "daily_kwh_max": precise(max(best, PANEL_RATED_KW * SUNNY_DAY_HOURS)),
        }

    return _cached(conn, ("panels", str(tz), now_ts // SCALE_CACHE_SECONDS), compute)
