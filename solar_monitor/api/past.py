"""What the settled site readings add up to, kept so that no answer adds them up again.

A chart of a year, and the scale of any chart, need hundreds of thousands of readings, of which only a few
are new since the last answer. ``SitePast`` keeps what the readings older than ``SETTLED_SECONDS`` put into
every day, week, month and year, so that an answer reads only the ones since.

The numbers are those of ``fill_site_buckets`` to the last digit: the same functions add the same energy in
the same order. The readings are cut in two only at one where the parts give, apart, what they give together.

The web server works out one answer at a time (``web.API_LOCK``), so nothing here has a lock of its own.
"""

from __future__ import annotations

import sqlite3
from bisect import bisect_left, bisect_right
from datetime import date
from zoneinfo import ZoneInfo

from ..energy import RANGES, Bucket, local_date, make_buckets, midnight, span_buckets
from ..outage_fill import SettledPast
from ..store import SETTLED_SECONDS, Version, version
from .common import (
    SITE_COUNTERS,
    Filled,
    SiteRun,
    add_filled,
    add_runs,
    fill_runs,
    fill_site_buckets,
    first_site_ts,
    site_rows,
    site_runs,
)

SETTLE_EVERY_SECONDS = 86400
CHUNK_SECONDS = 90 * 86400
"""How many readings are added up at a time, so that years of them don't fill the memory."""
CUT_TRIES_SECONDS = (0, *(3600 * 2**n for n in range(11)))
"""How much earlier to cut when the last settled reading is no place for it."""


class SitePast(SettledPast):
    """What the readings up to the one at ``cut`` add up to.

    ``finished`` has the buckets of every chart that end by then, but of the hours only the highest of each
    day. ``open`` has the other buckets, still without the outages in ``filled`` (``add_runs``).
    """

    def __init__(self, tz: ZoneInfo, seen: Version, first: int):
        super().__init__(tz, seen)
        self.cut = first
        day = local_date(first, tz)
        self.open = {chart: make_buckets(chart, day, tz) for chart in RANGES}
        self.finished: dict[tuple[int, int], Bucket] = {}
        self.highest_hours: dict[date, float] = {}
        self.filled: Filled = {}
        self._clean_edges: dict[int, bool] = {}

    def settle(self, conn: sqlite3.Connection) -> None:
        """Add the readings that have settled, once there is a day of them."""
        settled = conn.execute("SELECT MAX(ts) FROM site").fetchone()[0] - SETTLED_SECONDS
        while settled - self.cut >= SETTLE_EVERY_SECONDS:
            cut = self._next_cut(conn, min(settled, self.cut + CHUNK_SECONDS))
            if cut is None:
                return
            self._add(conn, cut)

    def _next_cut(self, conn: sqlite3.Connection, latest: int) -> int | None:
        for earlier in CUT_TRIES_SECONDS:
            ts = conn.execute("SELECT MAX(ts) FROM site WHERE ts <= ?", (latest - earlier,)).fetchone()[0]
            if ts is None or ts <= self.cut:
                return None
            if separable(conn, ts):
                return ts
        return None

    def _add(self, conn: sqlite3.Connection, cut: int) -> None:
        """Add the readings from the last cut to this one."""
        rows = site_rows(conn, self.cut, cut)
        runs = site_runs(rows[bisect_left(rows, (self.cut,)) : bisect_left(rows, (cut,)) + 1])
        for run in runs:
            self.note_outages(conn, run.deltas["production"])
        fill_runs(conn, runs)
        filled = self.filled
        for chart, buckets in self.open.items():
            while buckets[-1].end <= cut:
                buckets += make_buckets(chart, local_date(buckets[-1].end, self.tz), self.tz)
            self.filled = add_runs(runs, buckets, filled)
            finished = buckets[: bisect_right(buckets, cut, key=lambda bucket: bucket.end)]
            add_filled(self.filled, finished)
            del buckets[: len(finished)]
            if chart == "day":
                self._keep_highest(finished)
            else:
                self.finished.update({(bucket.start, bucket.end): bucket for bucket in finished})
        oldest = min(buckets[0].start for buckets in self.open.values())
        self.filled = {outage: pieces for outage, pieces in self.filled.items() if outage[1] > oldest}
        self.cut = cut

    def _keep_highest(self, hours: list[Bucket]) -> None:
        for hour in hours:
            kwh = highest([hour], with_estimated=False)
            if kwh is not None:
                day = local_date(hour.start, self.tz)
                self.highest_hours[day] = max(kwh, self.highest_hours.get(day, 0.0))

    def clean_edge(self, conn: sqlite3.Connection, ts: int) -> bool:
        """Whether a chart that starts or ends at ``ts`` has the same energy next to it as a longer one."""
        if ts in self._clean_edges:
            return self._clean_edges[ts]
        before, after = conn.execute(
            "SELECT (SELECT MAX(ts) FROM site WHERE ts < ?), (SELECT MIN(ts) FROM site WHERE ts > ?)",
            (ts, ts),
        ).fetchone()
        clean = None in (before, after) or (separable(conn, before) and separable(conn, after))
        if ts <= self.cut:
            self._clean_edges[ts] = clean
        return clean

    def fill(self, conn: sqlite3.Connection, buckets: list[Bucket]) -> bool:
        """Fill the buckets of a chart of at least a week; False if its ends must be read one by one."""
        start, end = buckets[0].start, buckets[-1].end
        if start >= self.cut or not (self.clean_edge(conn, start) and self.clean_edge(conn, end)):
            return False
        still_open = {(b.start, b.end): b for chart in self.open.values() for b in chart}
        for bucket in buckets:
            key = bucket.start, bucket.end
            kept = self.finished.get(key) or still_open.get(key)
            if kept:
                bucket.values, bucket.filled = kept.values.copy(), kept.filled.copy()
                bucket.has_data, bucket.estimated, bucket.covered = (
                    kept.has_data,
                    kept.estimated,
                    kept.covered,
                )
        unfinished = buckets[bisect_right(buckets, self.cut, key=lambda bucket: bucket.end) :]
        if unfinished:
            rows = site_rows(conn, self.cut, end)
            runs = site_runs(rows[bisect_left(rows, (self.cut,)) :])
            fill_runs(conn, runs)
            add_filled(add_runs(runs, unfinished, self.filled), unfinished)
        return True


_past: SitePast | None = None


def site_past(conn: sqlite3.Connection, tz: ZoneInfo) -> SitePast | None:
    """The past of this database, up to date; None without readings, or for a database in memory.

    An error while readings are added to it leaves none, as it could have some of them twice.
    """
    global _past
    now, first = version(conn), first_site_ts(conn)
    if now is None or first is None:
        return None
    past, _past = _past, None
    if past is None or not past.holds(conn, tz, now):
        past = SitePast(tz, now, first)
    past.settle(conn)
    _past = past
    return past


def separable(conn: sqlite3.Connection, ts: int) -> bool:
    """Whether the readings up to the one at ``ts``, and from it on, give apart what they give together.

    They don't when it lacks a counter that had a value before, or is one of a run of bad reads.
    """
    rows = site_rows(conn, ts - SETTLED_SECONDS, ts + SETTLED_SECONDS)
    at = bisect_left(rows, (ts,))
    for column, value in zip(SITE_COUNTERS, rows[at][1:], strict=False):
        had_one = f"SELECT 1 FROM site WHERE ts < ? AND {column} IS NOT NULL LIMIT 1"
        if value is None and conn.execute(had_one, (ts,)).fetchone():
            return False
    before, after = site_runs(rows[: at + 1]), site_runs(rows[at:])
    joined = SiteRun(
        before[-1].start,
        after[0].end,
        {series: deltas + after[0].deltas[series] for series, deltas in before[-1].deltas.items()},
    )
    return [*before[:-1], joined, *after[1:]] == site_runs(rows)


def highest(buckets: list[Bucket], with_estimated: bool) -> float | None:
    """The most energy produced or used in any of the buckets."""
    return max(
        (
            bucket.values[series]
            for bucket in buckets
            for series in ("production", "consumption")
            if series in bucket.values and (with_estimated or not bucket.estimated)
        ),
        default=None,
    )


def fill_chart(conn: sqlite3.Connection, tz: ZoneInfo, buckets: list[Bucket]) -> None:
    """``fill_site_buckets`` for a chart of at least a week, which reads only the newest readings."""
    past = site_past(conn, tz)
    if past is None or not past.fill(conn, buckets):
        fill_site_buckets(conn, buckets)


def highest_hour(conn: sqlite3.Connection, tz: ZoneInfo, first_day: date, last_day: date) -> float | None:
    """The most energy produced or used in any hour between two local dates, leaving out estimated hours."""
    kept: list[float] = []
    past = site_past(conn, tz)
    if past is not None:
        unsettled = local_date(past.cut, tz)
        if first_day < unsettled and all(
            past.clean_edge(conn, midnight(day, tz)) for day in (first_day, unsettled)
        ):
            kept = [kwh for day, kwh in past.highest_hours.items() if first_day <= day < unsettled]
            first_day = unsettled
    hours = span_buckets("day", first_day, last_day, tz)
    fill_site_buckets(conn, hours)
    newest = highest(hours, with_estimated=False)
    return max([*kept, *([] if newest is None else [newest])], default=None)
