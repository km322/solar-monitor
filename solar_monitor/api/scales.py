"""Fixed chart axes, so flipping between periods never rescales a chart.

Scales scan up to two years of counters, so each result is cached per database
for ``SCALE_CACHE_SECONDS``.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from ..energy import GAP_SECONDS, PANEL_MAX_KW, counter_deltas, local_date, span_buckets
from .common import fill_site_buckets, first_site_ts, rounded

SCALE_CACHE_SECONDS = 15 * 60
SCALE_HISTORY_DAYS = 730
PANEL_SCALE_DAYS = 30
PANEL_RATED_KW = 0.32
SUNNY_DAY_HOURS = 6
FULL_SUN_HOURS = {"day": 1, "month": SUNNY_DAY_HOURS, "year": SUNNY_DAY_HOURS * 31, "lifetime": 1700}
SCALE_GRANULARITY = {"day": "day", "week": "month", "month": "month", "year": "year", "lifetime": "lifetime"}

_scale_cache: dict[tuple, tuple[float, object]] = {}
_scale_cache_lock = threading.Lock()


def clear_scale_cache() -> None:
    """Forget every cached scale (for tests and after changing the data underneath)."""
    with _scale_cache_lock:
        _scale_cache.clear()


def _cached(conn: sqlite3.Connection, key: tuple, compute):
    """Cache an expensive scale computation per database for ``SCALE_CACHE_SECONDS``.

    Keys include the date or the 15-minute slot, so the service would collect
    new ones forever; expired entries are dropped whenever a new one is stored.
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


def history_extent(
    conn: sqlite3.Connection, range_kind: str, tz: ZoneInfo, today: date
) -> tuple[float | None, float | None]:
    """Fixed y-axis maximum (kWh) and the lowest bucket net (kWh) for this range kind.

    The maximum is the largest hourly (day view), daily (week and month views) or monthly
    (year view) production or consumption ever logged (up to two years back),
    so flipping between periods never rescales. For hourly and daily scales,
    estimated gap buckets are ignored because one catch-up lump could dominate.

    The maximum never drops below what the panels can make in a sunny hour, day,
    month or year (``system_floor_kwh``), so the scale is already full size while
    only a few days are logged instead of growing for weeks. The lowest net
    (most negative = biggest net export) sizes the money chart's credit side.
    """

    def compute():
        first = first_site_ts(conn)
        if first is None:
            return None, None
        start = max(local_date(first, tz), today - timedelta(days=SCALE_HISTORY_DAYS))
        granularity = SCALE_GRANULARITY[range_kind]
        buckets = span_buckets(granularity, start, today, tz)
        fill_site_buckets(conn, buckets)
        counted = [b for b in buckets if not (granularity in ("day", "month") and b.estimated)]
        values = [
            b.values[series]
            for b in counted
            for series in ("production", "consumption")
            if b.values.get(series) is not None
        ]
        if not values:
            return None, None
        nets = [b.values["net"] for b in counted if b.values.get("net") is not None]
        max_kwh = rounded(max(max(values), system_floor_kwh(conn, granularity)))
        return max_kwh, rounded(min(nets)) if nets else None

    return _cached(conn, ("history", range_kind, str(tz), today.isoformat()), compute)


def system_floor_kwh(conn: sqlite3.Connection, granularity: str) -> float:
    """Energy all known panels make at full output over one bucket of ``granularity``.

    Uses ``PANEL_RATED_KW`` per panel (SunPower AC modules are rated about 320 W)
    and typical full-sun hours per bucket. Zero when no panels are known.
    """
    count = conn.execute("SELECT COUNT(*) FROM panels").fetchone()[0]
    return count * PANEL_RATED_KW * FULL_SUN_HOURS[granularity]


def panel_scale(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int) -> dict:
    """Fixed references for panel visuals and charts over the last ``PANEL_SCALE_DAYS`` days.

    ``power_w_max``: highest single-panel power seen. ``daily_kwh_max``: best
    single-panel day (gap intervals excluded), so a cloudy day looks dim and a
    weak panel stands out against a stable reference. Neither drops below one
    panel's rating (power) or a sunny day at that rating (energy), so a new
    install or a night start does not make a tiny output look like a full one.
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
            "power_w_max": round(max(power or 0.0, PANEL_RATED_KW) * 1000),
            "daily_kwh_max": rounded(max(best, PANEL_RATED_KW * SUNNY_DAY_HOURS)),
        }

    return _cached(conn, ("panels", str(tz), now_ts // SCALE_CACHE_SECONDS), compute)
