"""What the dashboard's answers share: energy from the site counters, panel numbers, number precision."""

from __future__ import annotations

import bisect
import logging
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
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
from ..outage_fill import Piece, add_pieces, fill_outages
from ..store import window_samples

PRODUCING_KW = 0.05
STALE_SITE_SECONDS = 20 * 60
PANEL_REPLACED_SILENT_SECONDS = 24 * 3600
SITE_SERIES = ("production", "consumption", "net")
SITE_COUNTERS = ("pv_en", "site_load_en", "net_en")
SITE_PIECE_VALUES = {"production": "solar", "consumption": "home", "net": "net"}
PRECISION = 6
"""Decimal places of every kW and kWh in an answer: the PVS's own resolution, so only float noise is lost."""
WATT_DECIMALS = PRECISION - 3
SHOWN_DECIMALS = 2
"""Decimal places of a kW or kWh in a text (``6.86 kW``)."""
SHOWN_WATT_DECIMALS = 0
log = logging.getLogger("solar_monitor.api")
Deltas = list[tuple[int, int, float]]
Filled = dict[tuple[int, int], list[Piece]]


def precise(value: float | None) -> float | None:
    """A kW or kWh value without its float noise."""
    return None if value is None else _no_negative_zero(round(value, PRECISION))


def precise_watts(watts: float | None) -> float | None:
    """A power in watts without its float noise."""
    return None if watts is None else _no_negative_zero(round(watts, WATT_DECIMALS))


def fmt_precise(value: float, decimals: int = SHOWN_DECIMALS) -> str:
    """Text for a kW or kWh value: ``1,234.57``, never ``-0.00``."""
    return f"{_no_negative_zero(round(value, decimals)):,.{decimals}f}"


def _no_negative_zero(value: float) -> float:
    return value + 0.0 if value == 0 else value


def first_site_ts(conn: sqlite3.Connection) -> int | None:
    """When the first whole-system reading was stored."""
    return conn.execute("SELECT MIN(ts) FROM site").fetchone()[0]


def has_consumption(conn: sqlite3.Connection) -> bool:
    """Whether the system has ever reported grid energy, which needs sensors on the home's mains."""
    row = conn.execute("SELECT net_en FROM site WHERE net_en IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
    return row is not None


def first_older_hour(conn: sqlite3.Connection, tz: ZoneInfo) -> int | None:
    """The start of PG&E's first stored hour if it is from a day before the first reading, else None."""
    first = first_site_ts(conn)
    start = conn.execute("SELECT MIN(start) FROM utility_hours").fetchone()[0]
    if first is None or start is None or start >= midnight(local_date(first, tz), tz):
        return None
    return start


def older_grid(conn: sqlite3.Connection, buckets: list[Bucket], tz: ZoneInfo) -> list[float | None]:
    """Each bucket's net grid energy (kWh) that PG&E metered before the first reading, None without any."""
    nets: list[float | None] = [None] * len(buckets)
    if not buckets or first_older_hour(conn, tz) is None:
        return nets
    starts = [b.start for b in buckets]
    rows = conn.execute(
        'SELECT start, net_kwh FROM utility_hours WHERE start >= ? AND start < ? AND "end" <= ?'
        " AND net_kwh IS NOT NULL",
        (buckets[0].start, buckets[-1].end, first_site_ts(conn)),
    )
    for start, net in rows:
        index = bisect.bisect_right(starts, start) - 1
        nets[index] = (nets[index] or 0.0) + net
    return nets


@dataclass
class SiteRun:
    """The energy between the readings of one data source, from ``start`` to ``end``.

    ``deltas`` has the intervals (``counter_deltas``) of each of ``SITE_SERIES``, and ``filled`` the outages
    taken out of them, shared over PG&E's hours (``fill_outages``).
    """

    start: int
    end: int
    deltas: dict[str, Deltas]
    filled: Filled = field(default_factory=dict)


def site_rows(conn: sqlite3.Connection, start: int, end: int) -> list[tuple]:
    """The site counters for ``site_runs``: the ``window_samples`` between two times."""
    return window_samples(conn, "site", "ts", (*SITE_COUNTERS, "source"), start, end)


def site_runs(rows: list[tuple]) -> list[SiteRun]:
    """The runs of ``site_rows`` that share one data source."""
    runs = []
    for run in split_by_source(rows):
        production = counter_deltas([(row[0], row[1]) for row in run], True, SITE_MAX_KW)
        consumption = counter_deltas([(row[0], row[2]) for row in run], True, SITE_MAX_KW)
        net = _net_deltas(run, production, consumption)
        deltas = {"production": production, "consumption": consumption, "net": net}
        runs.append(SiteRun(run[0][0], run[-1][0], deltas))
    return runs


def fill_runs(conn: sqlite3.Connection, runs: list[SiteRun]) -> None:
    """Fill each run's outages from PG&E's hourly data."""
    for run in runs:
        run.filled = fill_outages(conn, run.deltas["production"], run.deltas["consumption"])
        if run.filled:
            run.deltas = {
                series: [d for d in deltas if d[:2] not in run.filled]
                for series, deltas in run.deltas.items()
            }


def add_runs(runs: list[SiteRun], buckets: list[Bucket], filled: Filled) -> Filled:
    """Add the energy of ``runs`` to the buckets, without the last run's filled outages, which are returned.

    A run's filled outages come after all its other energy (``add_filled``), so ``filled`` are those that
    were returned for the readings before ``runs``.

    The interval where the data source changes is lost, so every bucket it overlaps is estimated.
    """
    for index, run in enumerate(runs):
        if index:
            add_filled(filled, buckets)
            filled = {}
            lost_from, switch = runs[index - 1].end, run.start
            for bucket in buckets:
                if bucket.start < switch and bucket.end > lost_from:
                    bucket.estimated = True
        for series, deltas in run.deltas.items():
            distribute(deltas, buckets, series)
        _add_coverage(run.deltas["production"], buckets)
        filled = {**filled, **run.filled}
    return filled


def add_filled(filled: Filled, buckets: list[Bucket]) -> None:
    """Add outages filled from PG&E's data to site buckets."""
    add_pieces(filled, buckets, SITE_PIECE_VALUES)


def fill_site_buckets(conn: sqlite3.Connection, buckets: list[Bucket]) -> None:
    """Fill each bucket's production, consumption and net energy from the site counters.

    An outage that PG&E's hourly data covers is shared over its hours by that data (``outage_fill``).
    """
    if buckets:
        runs = site_runs(site_rows(conn, buckets[0].start, buckets[-1].end))
        fill_runs(conn, runs)
        add_filled(add_runs(runs, buckets, {}), buckets)


def _net_deltas(run: list[tuple], production: Deltas, consumption: Deltas) -> Deltas:
    """Net grid energy per interval of one source run: consumption minus production, as the PVS defines it.

    So a reset or bad read of the net counter never becomes a fake import or export. Its own change is used
    only inside valid production and consumption intervals that don't match (one skipped a bad read), and
    where one of those counters has no value.
    """
    load = {(t0, t1): kwh for t0, t1, kwh in consumption}
    derived = {(t0, t1): load[t0, t1] - kwh for t0, t1, kwh in production if (t0, t1) in load}
    net = [(t0, t1, kwh) for (t0, t1), kwh in derived.items()]
    missing = {row[0] for row in run if row[1] is None or row[2] is None}
    raw = counter_deltas([(row[0], row[3]) for row in run], False, SITE_MAX_KW)
    kept = [
        (t0, t1, kwh)
        for t0, t1, kwh in raw
        if (t0, t1) not in derived
        and not _overlaps(net, t0, t1)
        and (t0 in missing or t1 in missing or (_inside(production, t0, t1) and _inside(consumption, t0, t1)))
    ]
    return sorted(net + kept) if kept else net


def _inside(intervals: Deltas, t0: int, t1: int) -> bool:
    """Whether ``[t0, t1]`` lies within one of the sorted, non-overlapping ``intervals``."""
    index = bisect.bisect_right(intervals, (t0, float("inf"))) - 1
    return index >= 0 and intervals[index][1] >= t1


def _overlaps(intervals: Deltas, t0: int, t1: int) -> bool:
    """Whether ``(t0, t1)`` overlaps one of the sorted, non-overlapping ``intervals``."""
    index = bisect.bisect_left(intervals, (t1,)) - 1
    return index >= 0 and intervals[index][1] > t0


def _add_coverage(deltas: Deltas, buckets: list[Bucket]) -> None:
    """Add the seconds of each bucket that intervals without an outage span."""
    spans: list[list[int]] = []
    for t0, t1, _ in deltas:
        if t1 - t0 > GAP_SECONDS:
            continue
        if spans and spans[-1][1] == t0:
            spans[-1][1] = t1
        else:
            spans.append([t0, t1])
    starts = [b.start for b in buckets]
    for t0, t1 in spans:
        for bucket in buckets[max(0, bisect.bisect_right(starts, t0) - 1) :]:
            if bucket.start >= t1:
                break
            bucket.covered += max(0, min(t1, bucket.end) - max(t0, bucket.start))


def energy_totals(buckets: list[Bucket]) -> dict:
    """The kWh of each site series, and the energy mix: production as a percentage of consumption."""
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
    """When the panels started producing today, if they still are. A missing reading does not end the run."""
    rows = conn.execute(
        "SELECT ts, pv_p FROM site WHERE ts >= ? AND ts <= ? AND pv_p IS NOT NULL ORDER BY ts DESC",
        (midnight(local_date(now_ts, tz), tz), now_ts),
    )
    since = None
    for ts, pv in rows:
        if pv <= PRODUCING_KW:
            break
        since = ts
    return since


def panel_numbers(conn: sqlite3.Connection, order: Iterable[str] = ()) -> dict[str, int]:
    """A stable number from 1 for each serial on the roof now: first those in ``order``, then by first seen.

    A replaced microinverter reports under a new serial. A serial first seen after another's last report,
    once that one has been silent for ``PANEL_REPLACED_SILENT_SECONDS``, takes over its number, and the old
    serial is left out. Of several silent ones it replaces the one heard from last, so a panel that has been
    dead for longer keeps its number and its alert.
    """
    rows = conn.execute("SELECT sn, first_seen, last_seen FROM panels ORDER BY first_seen, sn").fetchall()
    newest = max((row["last_seen"] for row in rows), default=0)
    holders: dict[int, sqlite3.Row] = {}
    places: dict[str, int] = {}
    for row in rows:
        replaced = [
            place
            for place, held in holders.items()
            if held["last_seen"] < row["first_seen"]
            and newest - held["last_seen"] > PANEL_REPLACED_SILENT_SECONDS
        ]
        place = max(replaced, key=lambda p: holders[p]["last_seen"]) if replaced else len(holders)
        holders[place] = row
        places[row["sn"]] = place
    ordered = dict.fromkeys([*(places[sn] for sn in order if sn in places), *holders])
    return {holders[place]["sn"]: number for number, place in enumerate(ordered, 1)}


def safe_money(compute):
    """The result of ``compute``, or None after logging an error, so that the energy still shows."""
    try:
        return compute()
    except Exception:
        log.exception("money estimate failed")
        return None
