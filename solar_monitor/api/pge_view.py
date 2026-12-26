"""GET /api/pge: PG&E's hourly meter data side by side with the PVS's.

PG&E's meter is the one on the bill. The PVS measures the same grid flow with its own current sensors,
and one that reads a circuit backwards turns that circuit's import into export. Comparing every hour
shows such a fault within a day or two; a monthly bill would hide it for weeks.

Only hours the PVS measured itself are compared. The hours of a logger outage are counted as
``estimated``: they are never filled from PG&E's data here, which would compare PG&E with itself.
Totals cover only the hours compared, so both sides add up the same hours. Costs are for information
only and never flag an hour.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from .. import billing
from ..energy import SITE_MAX_KW, counter_deltas, distribute, local_date, midnight, span_buckets
from ..store import window_samples
from .common import first_older_hour, precise, safe_money

TOLERANCE_KWH = 0.5
TOLERANCE_PCT = 10
REVERSED_MIN_KWH = 1.0
REPORT_DAYS = 60
MAX_FLAGGED = 200
COMPARED = ("matched", "flagged")
OUTCOMES = (*COMPARED, "no_pvs", "estimated")
HOME_STATUS_FIELDS = ("last_attempt", "last_error", "needs_code", "auth_failed")
GRID_SERIES = tuple(
    (series, column) for series, role, column in billing.METER_SERIES if role == "consumption"
)


def pvs_hours(conn: sqlite3.Connection, tz: ZoneInfo, first_day: date, last_day: date) -> dict[int, dict]:
    """The PVS's grid energy (kWh) by hour start, for the hours with data between two local dates (inclusive).

    Built like ``billing.hours``, but an outage is always spread evenly by time and ``estimated``.
    """
    buckets = span_buckets("day", first_day, last_day, tz)
    if not buckets:
        return {}
    start, end = buckets[0].start, buckets[-1].end
    for series, column in GRID_SERIES:
        samples = window_samples(
            conn, "meter_readings", "msmt", (column,), start, end, "role = ?", ("consumption",)
        )
        distribute(counter_deltas(samples, True, SITE_MAX_KW), buckets, series, spread_gaps=True)
    hours = {}
    for bucket in buckets:
        if "imported" not in bucket.values and "exported" not in bucket.values:
            continue
        imported = bucket.values.get("imported", 0.0)
        exported = bucket.values.get("exported", 0.0)
        hours[bucket.start] = {
            "imported": imported,
            "exported": exported,
            "net": imported - exported,
            "estimated": bucket.estimated,
        }
    return hours


def tolerance(pge_net: float, pvs_net: float) -> float:
    """How far apart (kWh) the two readings of one hour may be before the hour is flagged."""
    return max(TOLERANCE_KWH, TOLERANCE_PCT / 100 * max(abs(pge_net), abs(pvs_net)))


def mismatch_kind(pge_net: float, pvs_net: float) -> str:
    """``reversed`` when one says import and the other export (both 1 kWh or more), else the higher side."""
    if pge_net * pvs_net < 0 and min(abs(pge_net), abs(pvs_net)) >= REVERSED_MIN_KWH:
        return "reversed"
    return "pvs_high" if pvs_net > pge_net else "pvs_low"


def grid_reading_span(conn: sqlite3.Connection) -> tuple[int | None, int | None]:
    """When the consumption meter's counters were first and last logged (None, None: never).

    One subquery each, because SQLite finds a lone MIN or MAX in the index and scans every row for both.
    """
    readings = "FROM meter_readings WHERE role = 'consumption' AND pos_kwh IS NOT NULL"
    return tuple(
        conn.execute(f"SELECT (SELECT MIN(msmt) {readings}), (SELECT MAX(msmt) {readings})").fetchone()
    )


def first_day_checked(conn: sqlite3.Connection, tz: ZoneInfo, since: int) -> int:
    """``since``, or the midnight before the PVS's first grid reading if that is later.

    PG&E's hours from before then, kept for History, have nothing to be compared with.
    """
    first, _ = grid_reading_span(conn)
    return since if first is None else max(since, midnight(local_date(first, tz), tz))


def _app_costs(
    conn: sqlite3.Connection,
    household: billing.Household | None,
    tz: ZoneInfo,
    first_day: date,
    last_day: date,
) -> dict[int, float]:
    """The app's own cost ($) by hour start, for the hours it can price (none without money).

    It leaves out the baseline credit, as PG&E's hourly cost does: that is worked out per month.
    """
    if household is None:
        return {}

    def compute() -> dict[int, float]:
        tariff = billing.Tariff(household)
        return {hour.start: hour.net_cost for hour in billing.hours(conn, tariff, tz, first_day, last_day)}

    return safe_money(compute) or {}


class _Group:
    """The hours of the summary or of one day: how many had each outcome, and the compared ones' totals."""

    def __init__(self):
        self.counts = dict.fromkeys(OUTCOMES, 0)
        self.pge_net = self.pvs_net = 0.0
        self.pge_costs: list[float | None] = []
        self.app_costs: list[float | None] = []

    def add(
        self, outcome: str, pge_net: float, pvs_net: float | None, cost: float | None, app_cost: float | None
    ) -> None:
        self.counts[outcome] += 1
        if outcome in COMPARED:
            self.pge_net += pge_net
            self.pvs_net += pvs_net
            self.pge_costs.append(cost)
            self.app_costs.append(app_cost)

    @staticmethod
    def _total(costs: list[float | None]) -> float | None:
        """The sum in dollars and cents, or None unless every hour has a cost: part of it would mislead."""
        return None if not costs or None in costs else billing.cents(sum(costs))

    def numbers(self) -> dict:
        """The counts and totals. Without a compared hour the kWh are None: 0 would read as a match."""
        compared = any(self.counts[outcome] for outcome in COMPARED)
        return {
            "hours": sum(self.counts.values()),
            **self.counts,
            "pge_net": precise(self.pge_net) if compared else None,
            "pvs_net": precise(self.pvs_net) if compared else None,
            "pge_cost": self._total(self.pge_costs),
            "app_cost": self._total(self.app_costs),
        }


def _utility_rows(conn: sqlite3.Connection, since: int, until: int) -> list[sqlite3.Row]:
    """PG&E's hours with a net reading that start from ``since`` to ``until`` (inclusive), oldest first."""
    return conn.execute(
        'SELECT start, "end", net_kwh, cost FROM utility_hours'
        " WHERE start >= ? AND start <= ? AND net_kwh IS NOT NULL ORDER BY start",
        (since, until),
    ).fetchall()


def _outcomes(
    conn: sqlite3.Connection, tz: ZoneInfo, rows: list[sqlite3.Row]
) -> list[tuple[sqlite3.Row, str, dict | None]]:
    """Each PG&E hour of ``rows`` (oldest first) with one of ``OUTCOMES`` and the PVS's hour.

    An hour from before the PVS's first grid reading, or from after its last one, is ``no_pvs``: the PVS
    measured only part of it or none. The PVS's hours are read from a day earlier than ``rows``, so that
    the counters' bad-read filter starts from real readings and Home's days sort like the window's.
    """
    if not rows:
        return []
    first_day, last_day = local_date(rows[0]["start"], tz), local_date(rows[-1]["start"], tz)
    first_reading, last_reading = grid_reading_span(conn)
    pvs = {}
    if first_reading is not None:
        pvs = pvs_hours(conn, tz, first_day - timedelta(days=1), last_day)
    outcomes = []
    for row in rows:
        start, pge_net = row["start"], row["net_kwh"]
        measured = pvs and first_reading <= start and row["end"] <= last_reading
        hour = pvs.get(start) if measured else None
        if hour is None:
            outcome = "no_pvs"
        elif hour["estimated"]:
            outcome = "estimated"
        elif abs(hour["net"] - pge_net) > tolerance(pge_net, hour["net"]):
            outcome = "flagged"
        else:
            outcome = "matched"
        outcomes.append((row, outcome, hour))
    return outcomes


def pge_report(
    conn: sqlite3.Connection,
    tz: ZoneInfo,
    now_ts: int,
    status: dict,
    household: billing.Household | None = None,
) -> dict:
    """Everything the "Check against PG&E" window shows, for the last ``REPORT_DAYS`` days.

    ``days`` and ``flagged`` are newest first; ``flagged`` has at most ``MAX_FLAGGED`` hours. ``older_since``
    is where History's hours from before the first reading start, None without any.
    """
    rows = _utility_rows(conn, first_day_checked(conn, tz, now_ts - REPORT_DAYS * 86400), now_ts)
    report = {
        "status": status,
        "has_grid_meter": billing.has_grid_meter(conn),
        "tolerance_kwh": TOLERANCE_KWH,
        "tolerance_pct": TOLERANCE_PCT,
        "summary": None,
        "days": [],
        "flagged": [],
        "flagged_total": 0,
        "older_since": first_older_hour(conn, tz),
    }
    if not rows:
        return report
    outcomes = _outcomes(conn, tz, rows)
    app_costs = {}
    if any(outcome in COMPARED for _, outcome, _ in outcomes):
        first_day, last_day = (local_date(row["start"], tz) for row in (rows[0], rows[-1]))
        app_costs = _app_costs(conn, household, tz, first_day, last_day)
    total, days, flagged = _Group(), defaultdict(_Group), []
    for row, outcome, hour in outcomes:
        if outcome == "flagged":
            flagged.append(_flagged_hour(row, hour))
        pvs_net = hour["net"] if hour else None
        for group in (total, days[local_date(row["start"], tz).isoformat()]):
            group.add(outcome, row["net_kwh"], pvs_net, row["cost"], app_costs.get(row["start"]))
    report["summary"] = {"first": rows[0]["start"], "last": rows[-1]["start"], **total.numbers()}
    report["days"] = [_day(day, group) for day, group in sorted(days.items(), reverse=True)]
    report["flagged"] = flagged[::-1][:MAX_FLAGGED]
    report["flagged_total"] = len(flagged)
    return report


def pge_check(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int, status: dict, days: int) -> dict | None:
    """What Home warns about: the last ``days`` days' hours that don't match, and trouble with the pulls.

    None while ``status["problem"]`` keeps the check from running. ``last_ts`` is the start of the newest
    hour that doesn't match. ``status`` leaves out the account and the places PG&E sends a code.
    """
    if status.get("problem"):
        return None
    rows = _utility_rows(conn, first_day_checked(conn, tz, now_ts - days * 86400), now_ts)
    flagged = [row["start"] for row, outcome, _ in _outcomes(conn, tz, rows) if outcome == "flagged"]
    return {
        "days": days,
        "flagged": len(flagged),
        "last_ts": flagged[-1] if flagged else None,
        "status": {name: status.get(name) for name in HOME_STATUS_FIELDS},
    }


def _day(day: str, group: _Group) -> dict:
    numbers = group.numbers()
    compared = numbers["pge_net"] is not None
    return {"date": day, **numbers, "diff": precise(group.pvs_net - group.pge_net) if compared else None}


def _flagged_hour(row: sqlite3.Row, hour: dict) -> dict:
    pge_net, pvs_net = row["net_kwh"], hour["net"]
    return {
        "start": row["start"],
        "pge_net": precise(pge_net),
        "pvs_net": precise(pvs_net),
        "diff": precise(pvs_net - pge_net),
        "kind": mismatch_kind(pge_net, pvs_net),
    }
