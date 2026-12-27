"""Turn lifetime energy counters into energy per hour, day, week, month or year.

Energy over a period is the change in a counter (lifetime kWh), so an outage loses only when the energy
flowed, not how much:

* Between two samples at most ``GAP_SECONDS`` apart, the change is spread over the buckets by time. That
  covers the PVS's nightly reboot, which leaves 15 to 20 minutes between readings.
* The change across a longer gap goes to the bucket where the data resumes, flagged ``estimated``. With
  ``spread_gaps`` (for money, which depends on the hour) it is spread by time, and every bucket is flagged.
* For counters that only go up:

  - a dip below 10% of the last good value that jumps back to within 10% of it is a run of bad reads,
    which is skipped,
  - any other drop is a counter reset, with no energy across it,
  - a tiny decrease (float jitter) counts as zero,
  - an increase faster than ``max_kw`` can't be real and is dropped.
* The PVS's live data and its meters can differ by a constant offset, so a series is split where its source
  changes.
"""

from __future__ import annotations

import bisect
import itertools
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from operator import itemgetter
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
    """One time slot of a chart, with the energy of each series (kWh).

    ``filled`` is the part of ``values`` that came from filling an outage (``outage_fill``), and ``covered``
    how many of its seconds have regular site readings or a filled outage.
    """

    start: int
    end: int
    label: str
    values: dict[str, float] = field(default_factory=dict)
    estimated: bool = False
    has_data: bool = False
    filled: dict[str, float] = field(default_factory=dict)
    covered: int = 0


def clean_samples(samples: list[tuple[int, float | None]], monotonic: bool) -> list[tuple[int, float]]:
    """The samples without missing values and, for a counter that only goes up, without runs of bad reads."""
    points = [sample for sample in samples if sample[1] is not None]
    if not monotonic:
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
                end = next(
                    (j for j in range(index + 1, len(points)) if points[j][1] >= BAD_READ_RATIO * baseline),
                    None,
                )
                if end is not None and points[end][1] >= (1 - BAD_READ_RATIO) * baseline:
                    index = end
                    continue
        cleaned.append((t, v))
        index += 1
    return cleaned


def counter_deltas(
    samples: list[tuple[int, float | None]],
    monotonic: bool,
    max_kw: float,
) -> list[tuple[int, int, float]]:
    """``(t0, t1, kWh)`` for each pair of consecutive good samples."""
    deltas = []
    for (t0, v0), (t1, v1) in itertools.pairwise(clean_samples(samples, monotonic)):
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


def split_by_source(rows: list[tuple]) -> list[list[tuple]]:
    """Split rows into runs that share one data source, which is a row's last value."""
    return [list(run) for _, run in itertools.groupby(rows, key=itemgetter(-1))]


def distribute(
    deltas: list[tuple[int, int, float]],
    buckets: list[Bucket],
    series: str,
    gap_seconds: int = GAP_SECONDS,
    spread_gaps: bool = False,
) -> None:
    """Add each interval's energy to the buckets it overlaps, as the module docstring says.

    Most are inside the same bucket as the one before: ``start``, ``end`` and ``values`` are that bucket's.
    """
    starts = [b.start for b in buckets]
    start = end = 0
    values: dict[str, float] = {}
    for t0, t1, delta in deltas:
        gap = t1 - t0 > gap_seconds
        if start <= t0 and t1 <= end and not gap:
            values[series] += delta * (t1 - t0) / (t1 - t0)
            continue
        if gap and not spread_gaps:
            index = bisect.bisect_right(starts, t1 - 1) - 1
            if index >= 0 and t1 <= buckets[index].end:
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
            start, end, values = bucket.start, bucket.end, bucket.values


def midnight(day: date, tz: ZoneInfo) -> int:
    """Unix time of the local midnight that starts ``day``."""
    return int(datetime(day.year, day.month, day.day, tzinfo=tz).timestamp())


def end_of_day(day: date, tz: ZoneInfo) -> int:
    """The last second of a local day, which can be 23 or 25 hours long."""
    return midnight(day + timedelta(days=1), tz) - 1


def local_date(ts: float, tz: ZoneInfo) -> date:
    """The local calendar date of a unix time."""
    return datetime.fromtimestamp(ts, tz).date()


def long_date(day: date) -> str:
    """A date such as ``November 5, 2026``. Windows has no ``%-d`` for a day without its zero."""
    return f"{day:%B} {day.day}, {day.year}"


def add_months(day: date, months: int) -> date:
    """The first day of the month ``months`` after ``day``'s."""
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def make_buckets(range_kind: str, anchor: date, tz: ZoneInfo, first_year: int | None = None) -> list[Bucket]:
    """The buckets of the range that contains ``anchor``, in local time.

    ``day`` gives hours, ``week`` days from Sunday, ``month`` those weeks cut at the month's ends, ``year``
    months, and ``lifetime`` the years from ``first_year`` to ``anchor``'s.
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
        days = [_sunday(anchor) + timedelta(days=i) for i in range(7)]
        return [_days_bucket(day, day + timedelta(days=1), tz, f"{day:%a}") for day in days]
    if range_kind == "month":
        buckets = []
        first, following = anchor.replace(day=1), add_months(anchor, 1)
        while first < following:
            end = min(_sunday(first) + timedelta(days=7), following)
            last = end - timedelta(days=1)
            label = str(first.day) if first == last else f"{first.day}-{last.day}"
            buckets.append(_days_bucket(first, end, tz, label))
            first = end
        return buckets
    if range_kind == "year":
        months = [date(anchor.year, month, 1) for month in range(1, 13)]
        return [_days_bucket(first, add_months(first, 1), tz, f"{first:%b}") for first in months]
    if range_kind == "lifetime":
        start_year = min(first_year or anchor.year, anchor.year)
        return [
            _days_bucket(date(year, 1, 1), date(year + 1, 1, 1), tz, str(year))
            for year in range(start_year, anchor.year + 1)
        ]
    raise ValueError(f"unknown range {range_kind!r}")


def span_buckets(range_kind: str, first_day: date, last_day: date, tz: ZoneInfo) -> list[Bucket]:
    """The buckets ``make_buckets`` gives for every range from ``first_day``'s to ``last_day``'s, in turn."""
    if range_kind == "lifetime":
        return make_buckets("lifetime", last_day, tz, first_day.year)
    buckets: list[Bucket] = []
    anchor = _sunday(first_day) if range_kind == "week" else first_day
    while anchor <= last_day:
        buckets += make_buckets(range_kind, anchor, tz)
        anchor = shift_anchor(range_kind, anchor, 1)
    return buckets


def _sunday(day: date) -> date:
    """The Sunday that starts ``day``'s week."""
    return day - timedelta(days=(day.weekday() + 1) % 7)


def _days_bucket(first: date, end: date, tz: ZoneInfo, label: str) -> Bucket:
    """The whole days from ``first`` up to, but without, ``end``."""
    return Bucket(midnight(first, tz), midnight(end, tz), label)


def shift_anchor(range_kind: str, anchor: date, steps: int) -> date:
    """The date ``steps`` whole days, weeks, months or years after ``anchor``."""
    if range_kind == "day":
        return anchor + timedelta(days=steps)
    if range_kind == "week":
        return anchor + timedelta(weeks=steps)
    if range_kind == "month":
        return add_months(anchor, steps)
    return date(anchor.year + steps, 1, 1)
