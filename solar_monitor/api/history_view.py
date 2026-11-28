"""GET /api/history: chart buckets, totals, navigation and the money overlay for one range."""

from __future__ import annotations

import sqlite3
from datetime import date
from zoneinfo import ZoneInfo

from .. import billing
from ..energy import RANGES, Bucket, end_of_day, local_date, make_buckets, shift_anchor
from .common import energy_totals, fill_site_buckets, first_year, has_consumption, rounded, safe_money
from .scales import history_extent


def history(
    conn: sqlite3.Connection,
    range_kind: str,
    anchor: date,
    tz: ZoneInfo,
    today: date,
    household: billing.Household | None = None,
) -> dict:
    """Chart data for one range (day/week/month/year/lifetime) containing ``anchor``.

    With a ``household`` (PG&E plan details), buckets and totals also carry
    estimated savings in dollars.
    """
    if range_kind not in RANGES:
        raise ValueError(f"unknown range {range_kind!r}")
    buckets = make_buckets(range_kind, anchor, tz, first_year(conn, tz))
    fill_site_buckets(conn, buckets)
    max_kwh, min_net = history_extent(conn, range_kind, tz, today)
    previous, following = _neighbours(range_kind, anchor, tz, today)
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
    if household is not None:
        _add_money(result, conn, household, tz, buckets, max_kwh, min_net, today)
    return result


def _bucket_json(bucket: Bucket) -> dict:
    return {
        "label": bucket.label,
        "start": bucket.start,
        "end": bucket.end,
        "production": rounded(bucket.values.get("production")),
        "consumption": rounded(bucket.values.get("consumption")),
        "net": rounded(bucket.values.get("net")),
        "estimated": bucket.estimated,
        "has_data": bucket.has_data,
    }


def _neighbours(range_kind: str, anchor: date, tz: ZoneInfo, today: date) -> tuple[str | None, str | None]:
    """Anchors of the previous and next ranges (None for lifetime, and for a next range after today)."""
    if range_kind == "lifetime":
        return None, None
    following = shift_anchor(range_kind, anchor, 1)
    starts_in_future = make_buckets(range_kind, following, tz)[0].start > end_of_day(today, tz)
    return (
        shift_anchor(range_kind, anchor, -1).isoformat(),
        None if starts_in_future else following.isoformat(),
    )


def _add_money(
    result: dict,
    conn: sqlite3.Connection,
    household: billing.Household,
    tz: ZoneInfo,
    buckets: list[Bucket],
    max_kwh: float | None,
    min_net: float | None,
    today: date,
) -> None:
    """Add dollars to each bucket, the totals and the scale, unless money cannot be estimated."""
    money = safe_money(lambda: billing.bucket_money(conn, household, tz, buckets))
    if not money:
        return
    per_bucket, totals = money
    for bucket, dollars in zip(result["buckets"], per_bucket, strict=True):
        for key in billing.BUCKET_MONEY_KEYS:
            bucket[key] = dollars[key] if dollars else None
    result["totals"].update(totals)
    usd = safe_money(lambda: billing.money_scale(household, max_kwh, min_net, today))
    if usd:
        result["scale"].update(usd)


def _range_title(range_kind: str, anchor: date, buckets: list[Bucket], tz: ZoneInfo) -> str:
    if range_kind == "day":
        return anchor.strftime("%A, %B %-d, %Y")
    if range_kind == "week":
        first = local_date(buckets[0].start, tz)
        last = local_date(buckets[-1].start, tz)
        return f"{first.strftime('%b %-d')} - {last.strftime('%b %-d, %Y')}"
    if range_kind == "month":
        return anchor.strftime("%B %Y")
    if range_kind == "year":
        return str(anchor.year)
    return "Since the logger started"
