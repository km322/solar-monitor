"""GET /api/panels and /api/panels/<serial>: per-panel status, energy and detail.

The limits a panel is judged by are our own: the SunStrong app does that in the cloud.
"""

from __future__ import annotations

import itertools
import sqlite3
import statistics
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from ..energy import (
    GAP_SECONDS,
    PANEL_MAX_KW,
    PRIOR_SAMPLES,
    Bucket,
    counter_deltas,
    distribute,
    end_of_day,
    local_date,
    midnight,
)
from .common import PRODUCING_KW, STALE_SITE_SECONDS, panel_numbers, precise, precise_watts, producing_since
from .scales import panel_scale

PANEL_FRESH_SECONDS = 15 * 60
SUNRISE_GRACE_SECONDS = 3600
GREY_TO_ORANGE_SECONDS = 48 * 3600
RED_AFTER_SECONDS = 24 * 3600
PEER_PRODUCING_KW = 0.01
PEER_TODAY_KWH = 0.2
IDLE_KW = 0.001
NO_ENERGY_KWH = 0.001
PANEL_LOOKBACK_SECONDS = 3 * 86400
DETAIL_DAYS = 7


@dataclass(frozen=True)
class Fleet:
    """What the whole system is doing right now, which each panel is judged against."""

    now_ts: int
    newest_msmt: int
    site_fresh: bool
    producing: bool
    producing_since: int | None
    peer_median_kw: float
    peer_median_today_kwh: float


def is_fresh(newest_msmt: int, msmt: int) -> bool:
    """Whether a panel's reading is recent, compared with the newest of any panel."""
    return newest_msmt - msmt <= PANEL_FRESH_SECONDS


def panel_status(
    panel: sqlite3.Row | dict, fleet: Fleet, *, produced_last_day: bool, today_kwh: float | None
) -> str:
    """The status color of one panel (docs/research-brief.md, section 3).

    Microinverters report only in daylight and come online one by one, so the first hour of sun raises no
    new alarm, though a known fault stays. ``produced_last_day`` is False only once a panel is known to have
    made nothing in the last 24 hours of sunshine.
    """
    if not fleet.site_fresh:
        return "unknown"
    fresh = is_fresh(fleet.newest_msmt, panel["msmt"])
    if not fleet.producing:
        return "resting"
    if not fresh and fleet.now_ts - panel["msmt"] > GREY_TO_ORANGE_SECONDS:
        return "orange"
    if fleet.producing_since is not None and fleet.now_ts - fleet.producing_since < SUNRISE_GRACE_SECONDS:
        if not fresh:
            return "waking"
        return "green" if produced_last_day else "red"
    if not fresh:
        return "grey"
    idle_now = (panel["p_kw"] or 0.0) <= IDLE_KW and fleet.peer_median_kw > PEER_PRODUCING_KW
    idle_today = (
        today_kwh is not None and today_kwh <= NO_ENERGY_KWH and fleet.peer_median_today_kwh > PEER_TODAY_KWH
    )
    if idle_now or idle_today:
        return "grey" if produced_last_day else "red"
    return "green"


def panels(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int, order: Iterable[str] = ()) -> dict:
    """The Panels screen: one card for each panel on the roof now, which the page sorts.

    ``order`` has the serials that somebody numbered, as in ``panel_numbers``.
    """
    numbers = panel_numbers(conn, order)
    rows = [row for row in _panel_latest(conn) if row["sn"] in numbers]
    latest_site = conn.execute("SELECT ts, pv_p FROM site ORDER BY ts DESC LIMIT 1").fetchone()
    last_site_update = latest_site["ts"] if latest_site else None
    if not rows:
        return {
            "state": "waiting",
            "panels": [],
            "total_power_w": None,
            "today_kwh": None,
            "updated": None,
            "last_site_update": last_site_update,
            "scale": {"power_w_max": None, "today_kwh_max": None},
        }
    fleet, today_energy = _fleet(conn, rows, latest_site, tz, now_ts)
    red_start = _red_window_start(conn) if fleet.producing else None
    made_nothing = set()
    if red_start is not None:
        red_energy = _panel_energy(conn, red_start, now_ts)
        made_nothing = {sn for sn, (kwh, _) in red_energy.items() if kwh <= NO_ENERGY_KWH}
    cards = [
        _card(row, fleet, numbers[row["sn"]], today_energy[row["sn"]][0], row["sn"] not in made_nothing)
        for row in rows
    ]
    scale = panel_scale(conn, tz, now_ts)
    return {
        "state": "offline" if not fleet.site_fresh else "producing" if fleet.producing else "resting",
        "panels": cards,
        "total_power_w": precise_watts(sum(c["power_w"] for c in cards)) if fleet.site_fresh else None,
        "today_kwh": precise(sum(c["today_kwh"] or 0.0 for c in cards)),
        "updated": fleet.newest_msmt,
        "last_site_update": last_site_update,
        "scale": {"power_w_max": scale["power_w_max"], "today_kwh_max": scale["daily_kwh_max"]},
    }


def _fleet(
    conn: sqlite3.Connection,
    rows: list[sqlite3.Row],
    latest_site: sqlite3.Row | None,
    tz: ZoneInfo,
    now_ts: int,
) -> tuple[Fleet, dict[str, tuple[float | None, bool]]]:
    """What each panel is judged against, and every panel's energy today.

    The system is producing only while at least half the panels report: at dusk most fall silent at once.
    """
    site_fresh = latest_site is not None and now_ts - latest_site["ts"] <= STALE_SITE_SECONDS
    newest = max(r["msmt"] for r in rows)
    fresh_rows = [r for r in rows if is_fresh(newest, r["msmt"])]
    producing = bool(
        site_fresh
        and latest_site["pv_p"] is not None
        and latest_site["pv_p"] > PRODUCING_KW
        and len(fresh_rows) * 2 >= len(rows)
    )
    today_energy = _panel_energy(conn, midnight(local_date(now_ts, tz), tz), now_ts)
    known_today = [today_energy[r["sn"]][0] for r in rows if r["sn"] in today_energy]
    fleet = Fleet(
        now_ts=now_ts,
        newest_msmt=newest,
        site_fresh=site_fresh,
        producing=producing,
        producing_since=producing_since(conn, now_ts, tz) if producing else None,
        peer_median_kw=statistics.median([r["p_kw"] or 0.0 for r in fresh_rows]) if fresh_rows else 0.0,
        peer_median_today_kwh=statistics.median(known_today) if known_today else 0.0,
    )
    return fleet, today_energy


def _card(
    row: sqlite3.Row, fleet: Fleet, number: int, today_kwh: float | None, produced_last_day: bool
) -> dict:
    reporting_now = fleet.site_fresh and fleet.producing and is_fresh(fleet.newest_msmt, row["msmt"])
    return {
        "sn": row["sn"],
        "number": number,
        "power_w": precise_watts((row["p_kw"] or 0.0) * 1000) if reporting_now else 0,
        "today_kwh": precise(today_kwh),
        "status": panel_status(row, fleet, produced_last_day=produced_last_day, today_kwh=today_kwh),
    }


def panel_detail(conn: sqlite3.Connection, sn: str, tz: ZoneInfo, now_ts: int) -> dict | None:
    """One panel: the energy of the last ``DETAIL_DAYS`` days and today's power curve.

    The average is over the whole days since the panel was first seen that ``_counts`` accepts.
    """
    panel = conn.execute("SELECT sn, model, first_seen FROM panels WHERE sn = ?", (sn,)).fetchone()
    if panel is None:
        return None
    today = local_date(now_ts, tz)
    days = [today - timedelta(days=offset) for offset in range(DETAIL_DAYS, -1, -1)]
    energy = {
        day: _panel_energy(conn, midnight(day, tz), min(end_of_day(day, tz), now_ts), sn)[sn] for day in days
    }
    first_day = local_date(panel["first_seen"], tz)
    full_days = days[:-1]
    counted = [day for day in full_days if day > first_day and _counts(conn, sn, tz, energy, full_days, day)]
    known = [energy[day][0] for day in counted if energy[day][0] is not None]
    readings = conn.execute(
        "SELECT msmt, p_kw FROM panel_readings WHERE sn = ? AND msmt >= ? ORDER BY msmt",
        (sn, midnight(today, tz)),
    ).fetchall()
    curve = [{"t": r["msmt"], "w": precise_watts((r["p_kw"] or 0.0) * 1000)} for r in readings]
    latest = conn.execute(
        "SELECT * FROM panel_readings WHERE sn = ? ORDER BY msmt DESC LIMIT 1", (sn,)
    ).fetchone()
    return {
        "sn": sn,
        "model": panel["model"],
        "last_report": latest["msmt"] if latest else None,
        "daily": [_day_json(day, *energy[day]) for day in days[1:]],
        "seven_day_average_kwh": precise(sum(known) / len(counted)) if counted else None,
        "scale": panel_scale(conn, tz, now_ts),
        "today_curve": curve,
        "peak_w_today": max((point["w"] for point in curve), default=None),
        "details": None
        if latest is None
        else {
            "lifetime_kwh": precise(latest["lifetime_kwh"]),
            "temp_c": latest["temp_c"],
            "dc_volts": None if latest["v_dc"] is None else round(latest["v_dc"], 1),
        },
    }


def _counts(
    conn: sqlite3.Connection,
    sn: str,
    tz: ZoneInfo,
    energy: dict[date, tuple[float | None, bool]],
    full_days: list[date],
    day: date,
) -> bool:
    """Whether ``day`` belongs in the panel's average.

    A day without energy counts when the panel was silent while the logger ran, or when its energy arrived
    with the next day that has data. A day the logger was off and nothing was recovered is left out.
    """
    if energy[day][0] is not None:
        return True
    start, end = midnight(day, tz), end_of_day(day, tz)
    if conn.execute("SELECT 1 FROM site WHERE ts >= ? AND ts <= ? LIMIT 1", (start, end)).fetchone():
        return True
    later = next((d for d in full_days if d > day and energy[d][0] is not None), None)
    if later is None:
        return False
    resumed = midnight(later, tz)
    baseline = conn.execute(
        "SELECT 1 FROM panel_readings WHERE sn = ? AND msmt >= ? AND msmt < ? LIMIT 1",
        (sn, resumed - PANEL_LOOKBACK_SECONDS, resumed),
    ).fetchone()
    return baseline is not None


def _day_json(day: date, kwh: float | None, estimated: bool) -> dict:
    return {"date": day.isoformat(), "label": day.strftime("%a"), "kwh": precise(kwh), "estimated": estimated}


def _panel_latest(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT p.sn, r.msmt, r.p_kw
        FROM panels p JOIN panel_readings r ON r.sn = p.sn
        AND r.msmt = (SELECT MAX(msmt) FROM panel_readings WHERE sn = p.sn)
        ORDER BY p.sn
        """
    ).fetchall()


def panel_samples(
    conn: sqlite3.Connection, start: int, end: int, sn: str | None = None
) -> dict[str, list[tuple[int, float | None, float | None]]]:
    """``{serial: [(time, lifetime kWh, kW), ...]}`` between ``start`` and ``end``, oldest first.

    Up to ``PRIOR_SAMPLES`` readings from the days before give each panel something to measure from.
    ``CROSS JOIN`` makes SQLite look the readings up panel by panel instead of reading the whole history.
    """
    where_sn = "WHERE p.sn = ?" if sn else ""
    params_sn = (sn,) if sn else ()
    rows = conn.execute(
        f"""
        SELECT p.sn, r.msmt, r.lifetime_kwh, r.p_kw
        FROM panels p CROSS JOIN panel_readings r
        ON r.sn = p.sn AND r.msmt <= ? AND r.msmt >= MAX(?, COALESCE((
            SELECT msmt FROM panel_readings WHERE sn = p.sn AND msmt < ?
            ORDER BY msmt DESC LIMIT 1 OFFSET {PRIOR_SAMPLES - 1}
        ), 0))
        {where_sn}
        ORDER BY p.sn, r.msmt
        """,
        (end, start - PANEL_LOOKBACK_SECONDS, start, *params_sn),
    ).fetchall()
    samples: dict[str, list[tuple[int, float | None, float | None]]] = {}
    for panel_sn, msmt, lifetime, p_kw in rows:
        samples.setdefault(panel_sn, []).append((msmt, lifetime, p_kw))
    return samples


def _panel_energy(
    conn: sqlite3.Connection, start: int, end: int, sn: str | None = None
) -> defaultdict[str, tuple[float | None, bool]]:
    """``{serial: (kWh, estimated)}`` between ``start`` and ``end`` from lifetime counters.

    A panel with no reading in the window, or no earlier one to measure from, is not in it: its energy is
    unknown rather than zero, and looking it up gives ``(None, False)``.
    """
    result: defaultdict[str, tuple[float | None, bool]] = defaultdict(lambda: (None, False))
    for panel_sn, samples in panel_samples(conn, start, end, sn).items():
        deltas = counter_deltas([(t, lifetime) for t, lifetime, _ in samples], True, PANEL_MAX_KW)
        if deltas and samples[-1][0] >= start:
            bucket = Bucket(start, end + 1, "")
            distribute(deltas, [bucket], "energy")
            result[panel_sn] = (bucket.values.get("energy", 0.0), bucket.estimated)
    return result


def _red_window_start(conn: sqlite3.Connection) -> int | None:
    """Start of the most recent 24 hours of producing time, or None with less history.

    A producing reading counts the time since the one before it, but at most ``GAP_SECONDS``, so that an
    outage is not counted whole.
    """
    producing = 0
    newest_first = conn.execute("SELECT ts, pv_p FROM site ORDER BY ts DESC")
    for (newer_ts, newer_pv), (ts, _) in itertools.pairwise(newest_first):
        if newer_pv is not None and newer_pv > PRODUCING_KW:
            producing += min(newer_ts - ts, GAP_SECONDS)
            if producing >= RED_AFTER_SECONDS:
                return ts
    return None
