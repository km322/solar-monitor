"""Shared reads and helpers for the dashboard queries: site counters, energy totals, rounding."""

from __future__ import annotations

import logging
import sqlite3
from zoneinfo import ZoneInfo

from ..energy import SITE_MAX_KW, Bucket, counter_deltas, distribute, local_date, midnight, split_by_source
from ..store import window_samples

PRODUCING_KW = 0.05
STALE_SITE_SECONDS = 20 * 60
SITE_SERIES = (
    ("production", "pv_en", True),
    ("consumption", "site_load_en", True),
    ("net", "net_en", False),
)
log = logging.getLogger("solar_monitor.api")


def rounded(value: float | None, digits: int = 2) -> float | None:
    """``value`` rounded to ``digits`` places, keeping None (unknown) as None."""
    return None if value is None else round(value, digits)


def first_site_ts(conn: sqlite3.Connection) -> int | None:
    """Time of the oldest whole-system reading, or None before the first one."""
    return conn.execute("SELECT MIN(ts) FROM site").fetchone()[0]


def first_year(conn: sqlite3.Connection, tz: ZoneInfo) -> int | None:
    """Local year of the oldest whole-system reading."""
    first = first_site_ts(conn)
    return local_date(first, tz).year if first else None


def has_consumption(conn: sqlite3.Connection) -> bool:
    """True if the system reports grid flow (needs consumption CTs)."""
    row = conn.execute("SELECT net_en FROM site WHERE net_en IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
    return row is not None


def fill_site_buckets(conn: sqlite3.Connection, buckets: list[Bucket]) -> None:
    """Fill production/consumption/net energy for each bucket from the site counters.

    Counters are differenced only within a run of one data source (livedata or
    meters), so a constant offset between the two never becomes fake energy.
    """
    if not buckets:
        return
    for series, column, monotonic in SITE_SERIES:
        samples = window_samples(conn, "site", "ts", (column, "source"), buckets[0].start, buckets[-1].end)
        for run in split_by_source(samples):
            distribute(counter_deltas(run, monotonic, SITE_MAX_KW), buckets, series)


def energy_totals(buckets: list[Bucket]) -> dict:
    """Total kWh per site series (None if no bucket has it), energy mix and the estimated flag."""
    totals = {}
    for series, _, _ in SITE_SERIES:
        values = [b.values[series] for b in buckets if series in b.values]
        totals[series] = rounded(sum(values)) if values else None
    totals["energy_mix"] = _energy_mix(totals["production"], totals["consumption"])
    totals["estimated"] = any(b.estimated for b in buckets)
    return totals


def _energy_mix(production: float | None, consumption: float | None) -> int | None:
    if not production or not consumption or consumption <= 0:
        return None
    return round(production / consumption * 100)


def producing_since(conn: sqlite3.Connection, now_ts: int, tz: ZoneInfo) -> int | None:
    """Start of the current run of producing samples today, if producing now."""
    rows = conn.execute(
        "SELECT ts, pv_p FROM site WHERE ts >= ? AND ts <= ? ORDER BY ts DESC",
        (midnight(local_date(now_ts, tz), tz), now_ts),
    ).fetchall()
    since = None
    for ts, pv in rows:
        if pv is None or pv <= PRODUCING_KW:
            break
        since = ts
    return since


def safe_money(compute):
    """Run a money calculation; on any error log it and return None so energy views still work."""
    try:
        return compute()
    except Exception:
        log.exception("money estimate failed")
        return None
