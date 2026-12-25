"""Turn lifetime energy counters into energy per hour/day/month/year.

The PVS reports cumulative counters (lifetime kWh). Energy over a period is the
change in a counter, so a Wi-Fi outage loses only the timeline, not the total:

* Between two samples at most ``GAP_SECONDS`` apart, the change is spread over
  the buckets the interval overlaps, in proportion to time. This covers the
  PVS's nightly reboot (about 10 minutes, so 15-20 minutes between readings).
* Across a longer gap, the whole change is put in the bucket where the data
  resumes and that bucket is flagged ``estimated``. Gaps are never zero-filled.
  With ``spread_gaps`` (used for money, so energy is priced at the hours it
  most likely flowed) the change is instead spread in proportion to time like a
  normal interval, and every bucket it touches is flagged ``estimated``.
* For counters that only go up (production, home usage, panel lifetime):

  - a dip below 10% of the last good value that later recovers to within 10% of
    it is a run of bad reads and is skipped (however many samples it lasts),
  - a drop that never recovers is a counter reset: no energy across the reset,
  - tiny decreases (float jitter) count as zero,
  - an increase faster than ``max_kw`` (an impossible rate) is discarded:
    ``SITE_MAX_KW`` for whole-system counters, ``PANEL_MAX_KW`` for one panel.
* Counter series are split wherever the data source changes (PVS livedata vs
  meters), because the two can differ by a constant offset.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

GAP_SECONDS = 25 * 60
JITTER_KWH = 0.01
BAD_READ_RATIO = 0.1
ESTIMATE_MIN_KWH = 0.001
PRIOR_SAMPLES = 3
SITE_MAX_KW = 100.0
PANEL_MAX_KW = 1.0

RANGES = ("day", "week", "month", "year", "lifetime")


@dataclass
class Bucket:
    """One time slot of a chart, with energy totals per series (kWh).

    ``filled`` holds the part of each series' value that came from filling a logger outage
    with PG&E's hourly data (``outage_fill``): an estimate, already counted in ``values``.
    """

    start: int
    end: int
    label: str
    values: dict[str, float] = field(default_factory=dict)
    estimated: bool = False
    has_data: bool = False
    filled: dict[str, float] = field(default_factory=dict)


def clean_samples(samples: list[tuple[int, float | None]], monotonic: bool) -> list[tuple[int, float]]:
    """Drop missing values and, for monotonic counters, runs of bad reads (see module docstring)."""
    points = [(t, v) for t, v in samples if v is not None]
    if not monotonic or not points:
        return points
    if len(points) > 1 and points[1][1] > 1.0 and points[0][1] < BAD_READ_RATIO * points[1][1]:
        points = points[1:]
    cleaned: list[tuple[int, float]] = []
    index = 0
    while index < len(points):
        t, v = points[index]
        if cleaned:
            baseline = cleaned[-1][1]
            if baseline > 1.0 and v < BAD_READ_RATIO * baseline:
                recovery = next(
                    (
                        j
                        for j in range(index + 1, len(points))
                        if points[j][1] >= (1 - BAD_READ_RATIO) * baseline
                    ),
                    None,
                )
                if recovery is not None:
                    index = recovery
                    continue
        cleaned.append((t, v))
        index += 1
    return cleaned


def counter_deltas(
    samples: list[tuple[int, float | None]],
    monotonic: bool,
    max_kw: float,
) -> list[tuple[int, int, float]]:
    """Return ``(t0, t1, kWh)`` for each pair of consecutive good samples.

    ``max_kw`` caps the believable average power of an interval; faster increases
    are bad data and are dropped.
    """
    points = clean_samples(samples, monotonic)
    deltas = []
    for (t0, v0), (t1, v1) in zip(points, points[1:], strict=False):
        if t1 <= t0:
            continue
        delta = v1 - v0
        if monotonic and delta < 0:
            if delta < -JITTER_KWH:
                continue
            delta = 0.0
        if abs(delta) > max_kw * (t1 - t0) / 3600 + JITTER_KWH:
            continue
        deltas.append((t0, t1, delta))
    return deltas


def split_by_source(samples: list[tuple[int, float | None, str]]) -> list[list[tuple[int, float | None]]]:
    """Split ``(t, value, source)`` samples into runs that share one data source."""
    runs: list[list[tuple[int, float | None]]] = []
    previous = object()
    for t, value, source in samples:
        if source != previous:
            runs.append([])
            previous = source
        runs[-1].append((t, value))
    return runs


def distribute(
    deltas: list[tuple[int, int, float]],
    buckets: list[Bucket],
    series: str,
    gap_seconds: int = GAP_SECONDS,
    spread_gaps: bool = False,
) -> None:
    """Add each interval's energy into the overlapping buckets (see module docstring)."""
    starts = [b.start for b in buckets]
    for t0, t1, delta in deltas:
        gap = t1 - t0 > gap_seconds
        if gap and not spread_gaps:
            index = bisect.bisect_right(starts, t1 - 1) - 1
            if 0 <= index < len(buckets) and t1 <= buckets[index].end:
                bucket = buckets[index]
                bucket.values[series] = bucket.values.get(series, 0.0) + delta
                bucket.has_data = True
                if abs(delta) >= ESTIMATE_MIN_KWH:
                    bucket.estimated = True
            continue
        estimated = gap and abs(delta) >= ESTIMATE_MIN_KWH
        for index in range(max(0, bisect.bisect_right(starts, t0) - 1), len(buckets)):
            bucket = buckets[index]
            if bucket.start >= t1:
                break
            overlap = min(t1, bucket.end) - max(t0, bucket.start)
            if overlap <= 0:
                continue
            bucket.values[series] = bucket.values.get(series, 0.0) + delta * overlap / (t1 - t0)
            bucket.has_data = True
            if estimated:
                bucket.estimated = True


def midnight(day: date, tz: ZoneInfo) -> int:
    """Unix time of the local midnight that starts ``day``."""
    return int(datetime(day.year, day.month, day.day, tzinfo=tz).timestamp())


def end_of_day(day: date, tz: ZoneInfo) -> int:
    """Last second of a local day (23 or 25 hours long on daylight-saving days)."""
    return midnight(day + timedelta(days=1), tz) - 1


def local_date(ts: float, tz: ZoneInfo) -> date:
    """The local calendar date of a unix time."""
    return datetime.fromtimestamp(ts, tz).date()


def long_date(day: date) -> str:
    """A date such as ``November 5, 2026`` (``%-d``, a day without its zero, does not exist on Windows)."""
    return f"{day:%B} {day.day}, {day.year}"


def add_months(day: date, months: int) -> date:
    """The first day of the month ``months`` after (or before, if negative) ``day``'s month."""
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def make_buckets(range_kind: str, anchor: date, tz: ZoneInfo, first_year: int | None = None) -> list[Bucket]:
    """Build chart buckets in local time for a range containing ``anchor``.

    * ``day``: 24 hourly buckets (23 or 25 on daylight-saving days).
    * ``week``: Sunday to Saturday, daily.
    * ``month``: each day of the month.
    * ``year``: each month.
    * ``lifetime``: each year from ``first_year`` to ``anchor``'s year.
    """
    if range_kind == "day":
        end = midnight(anchor + timedelta(days=1), tz)
        buckets = []
        t = midnight(anchor, tz)
        while t < end:
            hour = datetime.fromtimestamp(t, tz)
            buckets.append(Bucket(t, t + 3600, f"{hour.hour % 12 or 12} {hour:%p}"))
            t += 3600
        return buckets
    if range_kind == "week":
        sunday = anchor - timedelta(days=(anchor.weekday() + 1) % 7)
        days = [sunday + timedelta(days=i) for i in range(7)]
        return [_day_bucket(day, tz, f"{day:%a}") for day in days]
    if range_kind == "month":
        first = anchor.replace(day=1)
        days = [first + timedelta(days=i) for i in range((add_months(first, 1) - first).days)]
        return [_day_bucket(day, tz, str(day.day)) for day in days]
    if range_kind == "year":
        months = [date(anchor.year, month, 1) for month in range(1, 13)]
        return [
            Bucket(midnight(first, tz), midnight(add_months(first, 1), tz), first.strftime("%b"))
            for first in months
        ]
    if range_kind == "lifetime":
        start_year = min(first_year or anchor.year, anchor.year)
        return [
            Bucket(midnight(date(year, 1, 1), tz), midnight(date(year + 1, 1, 1), tz), str(year))
            for year in range(start_year, anchor.year + 1)
        ]
    raise ValueError(f"unknown range {range_kind!r}")


def span_buckets(range_kind: str, first_day: date, last_day: date, tz: ZoneInfo) -> list[Bucket]:
    """The buckets of every ``range_kind`` range from the one containing ``first_day`` to ``last_day``'s.

    ``day`` gives hours, ``month`` days, ``year`` months and ``lifetime`` years,
    exactly as ``make_buckets`` would for each range in turn.
    """
    buckets: list[Bucket] = []
    if range_kind == "day":
        day = first_day
        while day <= last_day:
            buckets += make_buckets("day", day, tz)
            day += timedelta(days=1)
    elif range_kind == "month":
        month = first_day.replace(day=1)
        while month <= last_day:
            buckets += make_buckets("month", month, tz)
            month = add_months(month, 1)
    elif range_kind == "year":
        for year in range(first_day.year, last_day.year + 1):
            buckets += make_buckets("year", date(year, 1, 1), tz)
    elif range_kind == "lifetime":
        buckets = make_buckets("lifetime", last_day, tz, first_day.year)
    else:
        raise ValueError(f"unknown span {range_kind!r}")
    return buckets


def _day_bucket(day: date, tz: ZoneInfo, label: str) -> Bucket:
    return Bucket(midnight(day, tz), midnight(day + timedelta(days=1), tz), label)


def shift_anchor(range_kind: str, anchor: date, steps: int) -> date:
    """Move the anchor date by whole ranges (for previous/next navigation)."""
    if range_kind == "day":
        return anchor + timedelta(days=steps)
    if range_kind == "week":
        return anchor + timedelta(weeks=steps)
    if range_kind == "month":
        return add_months(anchor, steps)
    if range_kind == "year":
        return date(anchor.year + steps, 1, 1)
    return anchor
