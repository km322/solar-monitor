"""GET /api/pge: PG&E's own hourly meter data side by side with the PVS's, hour by hour.

PG&E's meter is the one on the bill. The PVS measures the same grid flow with its own
current sensors (CTs) on the mains, and those can be wrong: a sensor that reads one
circuit backwards turns that circuit's import into export. Comparing every hour PG&E
has published against the PVS's net grid energy for the same clock hour shows such a
fault within a day or two, which a monthly bill would hide for weeks.

The PVS side comes from the consumption meter's gross import and export counters,
built like ``billing.hours`` but without its fill from PG&E's own hours (``outage_fill``):
hours that share out energy from a logger outage stay ``estimated`` and are counted, not
compared, so the check never compares PG&E with itself. ``_app_costs`` does use
``billing.hours``, whose outage hours are filled, but only for compared hours, which
never include an outage. An hour is flagged when the two differ
by more than ``TOLERANCE_KWH`` or ``TOLERANCE_PCT`` percent of the larger one, whichever
is more. Costs are shown for information only; nothing is flagged on cost.

The kWh and cost totals of the summary and of each day cover only the hours compared
(``matched`` plus ``flagged``), so both sides add up the same hours; with none compared
they are null rather than 0, which would read as a perfect match.

``pge_check`` is Home's short version for ``/api/now``: how many hours of the past few days
don't match, and the parts of the pull status Home warns about. Both sort every hour with
``_outcomes``, which reads the PVS's counters from a day before the first hour, so Home and
the window sort an hour the same way unless the counters read wrong for more than a day
running just before Home's days start.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .. import billing
from ..energy import SITE_MAX_KW, counter_deltas, distribute, local_date, span_buckets
from ..store import window_samples
from .common import precise, safe_money

TOLERANCE_KWH = 0.5
TOLERANCE_PCT = 10
REVERSED_MIN_KWH = 1.0
REPORT_DAYS = 60
MAX_FLAGGED = 200
HOME_STATUS_FIELDS = ("last_sync", "last_attempt", "last_error", "needs_code", "auth_failed")
GRID_SERIES = tuple(
    (series, column) for series, role, column in billing.METER_SERIES if role == "consumption"
)


def pvs_hours(conn: sqlite3.Connection, tz: ZoneInfo, first_day: date, last_day: date) -> dict[int, dict]:
    """The PVS's grid energy per local clock hour between two local dates (inclusive).

    Hour start -> ``{"imported", "exported", "net", "estimated"}`` (kWh, net = import - export),
    from the consumption meter's ``pos_kwh``/``neg_kwh`` counters as ``billing.hours`` builds them,
    except that an outage is always spread evenly and ``estimated``, never filled from PG&E's hours.
    Hours with no data are absent.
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
    """When the consumption meter's counters were first and last logged (None, None: never)."""
    first, last = conn.execute(
        "SELECT MIN(msmt), MAX(msmt) FROM meter_readings WHERE role = 'consumption' AND pos_kwh IS NOT NULL"
    ).fetchone()
    return first, last


def _app_costs(
    conn: sqlite3.Connection,
    household: billing.Household | None,
    tz: ZoneInfo,
    first_day: date,
    last_day: date,
) -> dict[int, float]:
    """The app's own cost estimate per hour start, for the hours it can price (empty without money).

    ``Hour.net_cost`` is the hour's energy cost with solar (net import at the time-of-use rate,
    net export credited at that rate minus the non-bypassable charge), which is what PG&E prices
    per hour. The baseline credit is left out: it is shared out over a whole month, so an hour's
    share depends on the rest of the month, and PG&E applies it on the bill, not per hour.
    """
    if household is None:
        return {}

    def compute() -> dict[int, float]:
        tariff = billing.Tariff(household)
        return {hour.start: hour.net_cost for hour in billing.hours(conn, tariff, tz, first_day, last_day)}

    return safe_money(compute) or {}


class _Group:
    """Running totals for the summary or one day.

    The sums cover only the hours compared (``matched`` or ``flagged``): an hour the PVS lacks
    has no PVS reading to add, and an ``estimated`` one only a share of an outage's energy.
    """

    COMPARED = ("matched", "flagged")

    def __init__(self):
        self.hours = self.matched = self.flagged = self.no_pvs = self.estimated = 0
        self.pge_net = self.pvs_net = 0.0
        self.pge_costs: list[float | None] = []
        self.app_costs: list[float | None] = []

    @property
    def compared(self) -> int:
        return self.matched + self.flagged

    def add(self, outcome: str, pge_net: float, pvs_net: float | None, cost, app_cost) -> None:
        self.hours += 1
        setattr(self, outcome, getattr(self, outcome) + 1)
        if outcome not in self.COMPARED:
            return
        self.pge_net += pge_net
        self.pvs_net += pvs_net
        self.pge_costs.append(cost)
        self.app_costs.append(app_cost)

    @staticmethod
    def _total(costs: list[float | None]) -> float | None:
        """The sum when every hour has a cost, else None (a partial sum would mislead)."""
        if not costs or any(cost is None for cost in costs):
            return None
        return round(sum(costs), 2)

    def numbers(self) -> dict:
        """The counts and totals; the kWh are None when no hour was compared (0 would read as a match)."""
        compared = self.compared > 0
        return {
            "matched": self.matched,
            "flagged": self.flagged,
            "no_pvs": self.no_pvs,
            "estimated": self.estimated,
            "pge_net": precise(self.pge_net) if compared else None,
            "pvs_net": precise(self.pvs_net) if compared else None,
            "pge_cost": self._total(self.pge_costs),
            "app_cost": self._total(self.app_costs),
        }


def _utility_rows(conn: sqlite3.Connection, since: int, until: int) -> list[sqlite3.Row]:
    """PG&E's hours with a net reading that start from ``since`` to ``until`` (inclusive), oldest first."""
    return conn.execute(
        'SELECT start, "end", net_kwh, imported_kwh, exported_kwh, cost FROM utility_hours'
        " WHERE start >= ? AND start <= ? AND net_kwh IS NOT NULL ORDER BY start",
        (since, until),
    ).fetchall()


def _outcomes(
    conn: sqlite3.Connection, tz: ZoneInfo, rows: list[sqlite3.Row], has_meter: bool
) -> list[tuple[sqlite3.Row, str, dict | None]]:
    """Each PG&E hour of ``rows`` (oldest first) with its outcome and the PVS hour it was compared with.

    The outcome is ``matched``, ``flagged``, ``no_pvs`` or ``estimated``; the PVS hour is None
    for ``no_pvs``. An hour that starts before the PVS's first grid reading, or ends after its
    last one (the logger or the meter stopped and has not come back), is ``no_pvs``, because the
    PVS only measured part of it.

    The PVS hours are built over the days ``rows`` cover plus the day before. That day gives the
    counters' bad-read filter real readings to start from, so the first hours are measured the
    same however far back ``rows`` begins: a 7-day span and a 60-day one agree on every hour
    they share, unless the counters read wrong for more than a day running.
    """
    if not rows:
        return []
    first_day, last_day = local_date(rows[0]["start"], tz), local_date(rows[-1]["start"], tz)
    pvs = pvs_hours(conn, tz, first_day - timedelta(days=1), last_day) if has_meter else {}
    first_reading, last_reading = grid_reading_span(conn) if has_meter else (None, None)
    outcomes = []
    for row in rows:
        start, pge_net = row["start"], row["net_kwh"]
        measured = first_reading is not None and first_reading <= start and row["end"] <= last_reading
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
    """Everything the "Check against PG&E" window shows: the pull status and the hour-by-hour comparison.

    Only the hours PG&E has published in the last ``REPORT_DAYS`` days are compared. ``days``
    and ``flagged`` are newest first; ``flagged`` holds at most ``MAX_FLAGGED`` hours of
    ``flagged_total``. Each hour's outcome comes from ``_outcomes``.
    """
    has_meter = billing.has_grid_meter(conn)
    rows = _utility_rows(conn, now_ts - REPORT_DAYS * 86400, now_ts)
    report = {
        "status": status,
        "has_grid_meter": has_meter,
        "tolerance_kwh": TOLERANCE_KWH,
        "tolerance_pct": TOLERANCE_PCT,
        "summary": None,
        "days": [],
        "flagged": [],
        "flagged_total": 0,
    }
    if not rows:
        return report
    outcomes = _outcomes(conn, tz, rows, has_meter)
    compared = any(outcome in _Group.COMPARED for _, outcome, _ in outcomes)
    first_day, last_day = local_date(rows[0]["start"], tz), local_date(rows[-1]["start"], tz)
    app_costs = _app_costs(conn, household, tz, first_day, last_day) if compared else {}
    total, days, flagged = _Group(), {}, []
    for row, outcome, hour in outcomes:
        start = row["start"]
        if outcome == "flagged":
            flagged.append(_flagged_hour(row, hour))
        day = datetime.fromtimestamp(start, tz).date().isoformat()
        if day not in days:
            days[day] = _Group()
        pvs_net = hour["net"] if hour else None
        for group in (total, days[day]):
            group.add(outcome, row["net_kwh"], pvs_net, row["cost"], app_costs.get(start))
    report["summary"] = {
        "first": rows[0]["start"],
        "last": rows[-1]["start"],
        "hours": total.hours,
        **total.numbers(),
    }
    report["days"] = [_day(day, group) for day, group in sorted(days.items(), reverse=True)]
    report["flagged"] = flagged[::-1][:MAX_FLAGGED]
    report["flagged_total"] = len(flagged)
    return report


def pge_check(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int, status: dict, days: int) -> dict | None:
    """Home's short version of the check against PG&E, or None when the check can't run at all.

    The check can't run while ``status["problem"]`` is set (opower isn't installed); Home then
    leaves the check out, as if it were off. Otherwise ``flagged`` counts the PG&E hours that
    started in the last ``days`` days and don't match the PVS (sorted by ``_outcomes``, as
    ``pge_report`` sorts them), ``last_ts`` is the start of the newest of them (None without
    one), and ``status`` holds only the parts of the pull status Home warns about: never the
    account or the places PG&E sends a code. It reads only those days (and the PVS's day before
    them), and leaves costs out.
    """
    if status.get("problem"):
        return None
    rows = _utility_rows(conn, now_ts - days * 86400, now_ts)
    outcomes = _outcomes(conn, tz, rows, billing.has_grid_meter(conn) if rows else False)
    flagged = [row["start"] for row, outcome, _ in outcomes if outcome == "flagged"]
    return {
        "days": days,
        "flagged": len(flagged),
        "last_ts": flagged[-1] if flagged else None,
        "status": {name: status.get(name) for name in HOME_STATUS_FIELDS},
    }


def _day(day: str, group: _Group) -> dict:
    numbers = group.numbers()
    return {
        "date": day,
        "hours": group.hours,
        **numbers,
        "diff": precise(group.pvs_net - group.pge_net) if group.compared else None,
    }


def _flagged_hour(row: sqlite3.Row, hour: dict) -> dict:
    pge_net, pvs_net = row["net_kwh"], hour["net"]
    return {
        "start": row["start"],
        "pge_net": precise(pge_net),
        "pvs_net": precise(pvs_net),
        "diff": precise(pvs_net - pge_net),
        "pge_imported": precise(row["imported_kwh"]),
        "pge_exported": precise(row["exported_kwh"]),
        "pvs_imported": precise(hour["imported"]),
        "pvs_exported": precise(hour["exported"]),
        "kind": mismatch_kind(pge_net, pvs_net),
    }
