"""GET /api/history: chart buckets, totals, navigation and the money overlay for one range."""

from __future__ import annotations

import sqlite3
from datetime import date
from zoneinfo import ZoneInfo

from .. import billing
from ..energy import Bucket, end_of_day, local_date, long_date, make_buckets, shift_anchor
from .common import (
    energy_totals,
    fill_site_buckets,
    first_older_hour,
    first_site_ts,
    has_consumption,
    older_grid,
    precise,
    safe_money,
)
from .past import fill_chart
from .scales import history_extent, older_grid_extent

FILLED_SERIES = ("production", "consumption")


def history(
    conn: sqlite3.Connection,
    range_kind: str,
    anchor: date,
    tz: ZoneInfo,
    today: date,
    household: billing.Household | None = None,
) -> dict:
    """The chart of the range that contains ``anchor``; with a ``household``, also in dollars.

    A bucket is ``complete`` when readings, or an outage filled with PG&E's data, cover all of it. ``filled``
    is the part of its values that came from filling an outage.

    A period with hours that PG&E metered before the first reading also has ``older``: when readings start,
    the net grid energy of those hours per bucket and in total, and the ends of its scale. Solar and home
    use are unknown there.
    """
    logged = first_site_ts(conn)
    first = first_older_hour(conn, tz) or logged
    buckets = make_buckets(range_kind, anchor, tz, local_date(first, tz).year if first else None)
    if range_kind == "day":
        fill_site_buckets(conn, buckets)
    else:
        fill_chart(conn, tz, buckets)
    max_kwh = history_extent(conn, range_kind, tz, today)
    previous, following = _neighbours(range_kind, anchor, tz, today, first)
    result = {
        "range": range_kind,
        "anchor": anchor.isoformat(),
        "title": _range_title(range_kind, anchor, buckets, tz),
        "prev": previous,
        "next": following,
        "has_consumption": has_consumption(conn),
        "scale": {"max_kwh": max_kwh},
        "buckets": [_bucket_json(b) for b in buckets],
        "totals": energy_totals(buckets),
    }
    nets = older_grid(conn, buckets, tz)
    known = [net for net in nets if net is not None]
    if known:
        result["older"] = {
            "until": logged,
            "net": [precise(net) for net in nets],
            "total": precise(sum(known)),
            **older_grid_extent(conn, range_kind, tz, local_date(first, tz), local_date(logged, tz)),
        }
    if household is not None:
        _add_money(result, conn, household, tz, buckets)
    return result


def _bucket_json(bucket: Bucket) -> dict:
    return {
        "label": bucket.label,
        "start": bucket.start,
        "end": bucket.end,
        "production": precise(bucket.values.get("production")),
        "consumption": precise(bucket.values.get("consumption")),
        "net": precise(bucket.values.get("net")),
        "estimated": bucket.estimated,
        "has_data": bucket.has_data,
        "complete": bucket.covered >= bucket.end - bucket.start,
        "filled": {s: precise(bucket.filled[s]) for s in FILLED_SERIES if s in bucket.filled} or None,
    }


def _neighbours(
    range_kind: str, anchor: date, tz: ZoneInfo, today: date, first_ts: int | None
) -> tuple[str | None, str | None]:
    """The dates that open the previous and next ranges, None where there is nothing to show."""
    if range_kind == "lifetime":
        return None, None
    previous = shift_anchor(range_kind, anchor, -1)
    following = shift_anchor(range_kind, anchor, 1)
    ends_before_data = first_ts is None or make_buckets(range_kind, previous, tz)[-1].end <= first_ts
    starts_in_future = make_buckets(range_kind, following, tz)[0].start > end_of_day(today, tz)
    return (
        None if ends_before_data else previous.isoformat(),
        None if starts_in_future else following.isoformat(),
    )


def _add_money(
    result: dict,
    conn: sqlite3.Connection,
    household: billing.Household,
    tz: ZoneInfo,
    buckets: list[Bucket],
) -> None:
    """Add dollars to each bucket, the totals and the scale, if they can be estimated."""
    money = safe_money(lambda: billing.bucket_money(conn, household, tz, buckets))
    if not money:
        return
    per_bucket, totals = money
    for bucket, dollars in zip(result["buckets"], per_bucket, strict=True):
        for key in billing.BUCKET_MONEY_KEYS:
            bucket[key] = dollars[key] if dollars else None
    result["totals"].update(totals)
    usd = safe_money(lambda: billing.money_scale(per_bucket))
    if usd:
        result["scale"].update(usd)


def _range_title(range_kind: str, anchor: date, buckets: list[Bucket], tz: ZoneInfo) -> str:
    if range_kind == "day":
        return f"{anchor:%A}, {long_date(anchor)}"
    if range_kind == "week":
        first = local_date(buckets[0].start, tz)
        last = local_date(buckets[-1].start, tz)
        return f"{first:%b} {first.day} - {last:%b} {last.day}, {last.year}"
    if range_kind == "month":
        return anchor.strftime("%B %Y")
    if range_kind == "year":
        return str(anchor.year)
    return "Since the logger started"
