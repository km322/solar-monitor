"""Shared reads and helpers for the dashboard queries: site counters, energy totals, number precision."""

from __future__ import annotations

import bisect
import itertools
import logging
import sqlite3
from zoneinfo import ZoneInfo

from ..energy import (
    GAP_SECONDS,
    SITE_MAX_KW,
    Bucket,
    counter_deltas,
    distribute,
    local_date,
    midnight,
    split_by_source,
)
from ..outage_fill import Piece, add_pieces, edge_deltas, fill_outage
from ..store import window_samples

PRODUCING_KW = 0.05
STALE_SITE_SECONDS = 20 * 60
PANEL_REPLACED_SILENT_SECONDS = 24 * 3600
SITE_SERIES = ("production", "consumption", "net")
SITE_PIECE_VALUES = {"production": "solar", "consumption": "home", "net": "net"}
log = logging.getLogger("solar_monitor.api")


PRECISION = 6
"""Decimal places of every kW and kWh number the dashboard sends and shows: the PVS's own resolution.

The PVS reports power and energy to the millionth (``6.856726``), so nothing is rounded away: a value
the PVS sent comes back unchanged, and one made by adding or subtracting readings loses only the
floating-point noise past that (``34.241000000000014`` becomes ``34.241``). Watts, a thousand times
the kW, carry ``WATT_DECIMALS`` places for the same resolution.
"""
WATT_DECIMALS = PRECISION - 3

SHOWN_DECIMALS = 2
"""Decimal places a kW or kWh number is shown with as text (``6.86 kW``). The data keeps ``PRECISION``."""
SHOWN_WATT_DECIMALS = 0
"""Decimal places a power in watts is shown with as text (``312 W``)."""


def precise(value: float | None) -> float | None:
    """A kW or kWh value at the full ``PRECISION``, only float noise removed; None (unknown) stays None."""
    return None if value is None else _no_negative_zero(round(value, PRECISION))


def precise_watts(watts: float | None) -> float | None:
    """A power in watts at the same resolution (``WATT_DECIMALS`` places), only float noise removed."""
    return None if watts is None else _no_negative_zero(round(watts, WATT_DECIMALS))


def fmt_precise(value: float, decimals: int = SHOWN_DECIMALS) -> str:
    """Text for a kW or kWh value at ``SHOWN_DECIMALS`` places: ``1,234.57``, never ``-0.00``."""
    return f"{_no_negative_zero(round(value, decimals)):,.{decimals}f}"


def _no_negative_zero(value: float) -> float:
    return value + 0.0 if value == 0 else value


def first_site_ts(conn: sqlite3.Connection) -> int | None:
    """Time of the oldest whole-system reading, or None before the first one."""
    return conn.execute("SELECT MIN(ts) FROM site").fetchone()[0]


def has_consumption(conn: sqlite3.Connection) -> bool:
    """True if the system reports grid flow (needs consumption CTs)."""
    row = conn.execute("SELECT net_en FROM site WHERE net_en IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
    return row is not None


def fill_site_buckets(conn: sqlite3.Connection, buckets: list[Bucket]) -> list[int]:
    """Fill production/consumption/net energy for each bucket from the site counters.

    Counters are differenced only within a run of one data source (livedata or
    meters), so a constant offset between the two never becomes fake energy. The
    interval across a switch is lost, so every bucket it overlaps is flagged
    estimated. Net grid energy is consumption minus production
    wherever both counters are valid (the PVS defines it that way), so a reset or
    bad read of the net counter never becomes a fake import or export.

    A logger outage that PG&E's hourly data covers is shared over its hours instead
    (``outage_fill``): the whole clock hours it covers are not estimated, their share is in
    ``Bucket.filled``, and their seconds count as covered; the hours it covers only partly get
    their share as before, estimated. Totals are the same either way.

    Returns, per bucket, the seconds covered by regular production readings (no
    outage gap, switch or rejected reading) or by a filled outage, so callers can
    tell a whole bucket from a partly logged one.
    """
    covered = [0] * len(buckets)
    if not buckets:
        return covered
    rows = window_samples(
        conn, "site", "ts", ("pv_en", "site_load_en", "net_en", "source"), buckets[0].start, buckets[-1].end
    )
    runs = split_by_source([(ts, (pv, load, net), source) for ts, pv, load, net, source in rows])
    for run in runs:
        production = counter_deltas([(t, values[0]) for t, values in run], True, SITE_MAX_KW)
        consumption = counter_deltas([(t, values[1]) for t, values in run], True, SITE_MAX_KW)
        net = _net_deltas(run, production, consumption)
        filled = _fill_outages(conn, production, consumption)
        if filled:
            production, consumption, net = (
                [d for d in deltas if d[:2] not in filled] for deltas in (production, consumption, net)
            )
        distribute(production, buckets, "production")
        distribute(consumption, buckets, "consumption")
        distribute(net, buckets, "net")
        _add_coverage(production, buckets, covered)
        for pieces in filled.values():
            add_pieces([p for p in pieces if p.whole], buckets, SITE_PIECE_VALUES, covered)
            for series, name in SITE_PIECE_VALUES.items():
                distribute(edge_deltas(pieces, name), buckets, series, gap_seconds=0)
    for previous, run in itertools.pairwise(runs):
        lost_from, switch = previous[-1][0], run[0][0]
        for bucket in buckets:
            if bucket.start < switch and bucket.end > lost_from:
                bucket.estimated = True
    return covered


def _fill_outages(
    conn: sqlite3.Connection,
    production: list[tuple[int, int, float]],
    consumption: list[tuple[int, int, float]],
) -> dict[tuple[int, int], list[Piece]]:
    """The outages (intervals over ``GAP_SECONDS`` in both counters) that PG&E's hours can fill, with pieces.

    The grid side of an outage is consumption minus production, as ``_net_deltas`` takes it.
    """
    used = {(t0, t1): kwh for t0, t1, kwh in consumption if t1 - t0 > GAP_SECONDS}
    filled = {}
    for t0, t1, solar in production:
        if (t0, t1) not in used:
            continue
        pieces = fill_outage(conn, t0, t1, solar, net=used[t0, t1] - solar)
        if pieces is not None:
            filled[t0, t1] = pieces
    return filled


def _net_deltas(
    run: list[tuple[int, tuple]],
    production: list[tuple[int, int, float]],
    consumption: list[tuple[int, int, float]],
) -> list[tuple[int, int, float]]:
    """Net grid energy per interval of one source run: consumption minus production.

    The net counter's own change is used only where that is not available: an
    interval inside valid production and consumption intervals (one of them
    skipped a bad read), or one where those counters have no value at all.
    """
    load = {(t0, t1): kwh for t0, t1, kwh in consumption}
    derived = [(t0, t1, load[t0, t1] - kwh) for t0, t1, kwh in production if (t0, t1) in load]
    missing = {t for t, (pv, site_load, _) in run if pv is None or site_load is None}
    raw = counter_deltas([(t, values[2]) for t, values in run], False, SITE_MAX_KW)
    kept = [
        (t0, t1, kwh)
        for t0, t1, kwh in raw
        if not _overlaps(derived, t0, t1)
        and (t0 in missing or t1 in missing or (_inside(production, t0, t1) and _inside(consumption, t0, t1)))
    ]
    return sorted(derived + kept)


def _inside(intervals: list[tuple[int, int, float]], t0: int, t1: int) -> bool:
    """True if ``[t0, t1]`` lies within one of the sorted, non-overlapping ``intervals``."""
    index = bisect.bisect_right(intervals, (t0, float("inf"))) - 1
    return index >= 0 and intervals[index][1] >= t1


def _overlaps(intervals: list[tuple[int, int, float]], t0: int, t1: int) -> bool:
    """True if ``(t0, t1)`` overlaps one of the sorted, non-overlapping ``intervals``."""
    index = bisect.bisect_left(intervals, (t1,)) - 1
    return index >= 0 and intervals[index][1] > t0


def _add_coverage(deltas: list[tuple[int, int, float]], buckets: list[Bucket], covered: list[int]) -> None:
    """Add the seconds of each bucket that regular intervals (no outage gap) span."""
    starts = [b.start for b in buckets]
    for t0, t1, _ in deltas:
        if t1 - t0 > GAP_SECONDS:
            continue
        for index in range(max(0, bisect.bisect_right(starts, t0) - 1), len(buckets)):
            bucket = buckets[index]
            if bucket.start >= t1:
                break
            covered[index] += max(0, min(t1, bucket.end) - max(t0, bucket.start))


def energy_totals(buckets: list[Bucket]) -> dict:
    """Total kWh per site series (None if no bucket has it) and the energy mix."""
    totals = {}
    for series in SITE_SERIES:
        values = [b.values[series] for b in buckets if series in b.values]
        totals[series] = precise(sum(values)) if values else None
    totals["energy_mix"] = _energy_mix(totals["production"], totals["consumption"])
    return totals


def _energy_mix(production: float | None, consumption: float | None) -> int | None:
    if production is None or consumption is None or consumption <= 0:
        return None
    return round(production / consumption * 100)


def producing_since(conn: sqlite3.Connection, now_ts: int, tz: ZoneInfo) -> int | None:
    """Start of the current run of producing samples today, if producing now.

    A sample with no solar power reading is skipped, so one bad read does not
    restart the run.
    """
    rows = conn.execute(
        "SELECT ts, pv_p FROM site WHERE ts >= ? AND ts <= ? ORDER BY ts DESC",
        (midnight(local_date(now_ts, tz), tz), now_ts),
    ).fetchall()
    since = None
    for ts, pv in rows:
        if pv is None:
            continue
        if pv <= PRODUCING_KW:
            break
        since = ts
    return since


def panel_numbers(conn: sqlite3.Connection) -> dict[str, int]:
    """Stable panel numbers from 1 for the serials on the roof now, by when each was first seen, then serial.

    A replaced microinverter reports under a new serial. A serial first seen after
    a numbered serial's last report, once that one has been silent for
    ``PANEL_REPLACED_SILENT_SECONDS``, takes over its number, and the replaced
    serial is left out. Of several such serials the one heard from last is the
    one replaced, so a panel dead for longer keeps its number and its alert. So
    the panels counted stay as many as the roof holds, while a panel that is
    really added (every numbered serial still reports) gets the next number.
    """
    rows = conn.execute("SELECT sn, first_seen, last_seen FROM panels ORDER BY first_seen, sn").fetchall()
    newest = max((row["last_seen"] for row in rows), default=0)
    holders: dict[int, sqlite3.Row] = {}
    for row in rows:
        replaced = [
            number
            for number, held in holders.items()
            if held["last_seen"] < row["first_seen"]
            and newest - held["last_seen"] > PANEL_REPLACED_SILENT_SECONDS
        ]
        number = max(replaced, key=lambda n: holders[n]["last_seen"]) if replaced else len(holders) + 1
        holders[number] = row
    return {row["sn"]: number for number, row in holders.items()}


def safe_money(compute):
    """Run a money calculation; on any error log it and return None so energy views still work."""
    try:
        return compute()
    except Exception:
        log.exception("money estimate failed")
        return None
