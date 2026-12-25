"""GET /api/panels and /api/panels/<serial>: per-panel status, energy and detail.

Panel status thresholds are our own (the SunStrong app's logic is in the cloud).
A panel is judged against the whole fleet: only while the system is producing,
after a sunrise grace period, and against its peers' output.
"""

from __future__ import annotations

import sqlite3
import statistics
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
    """True if a panel reading is recent compared with the newest panel reading."""
    return newest_msmt - msmt <= PANEL_FRESH_SECONDS


def panel_status(
    panel: sqlite3.Row | dict, fleet: Fleet, *, produced_last_day: bool, today_kwh: float | None
) -> str:
    """Status color for one panel (see docs/research-brief.md section 3).

    Checked in order: unknown (the logger is offline), resting (no sun), orange
    (silent for over 48 hours), sunrise grace, grey (silent), idle while peers
    produce, and otherwise green. Microinverters report only in daylight and
    come online one by one, hence the grace hour, which holds back new alarms
    but keeps a known fault: a fresh panel that made nothing for a day of
    sunshine stays red. ``produced_last_day`` means the panel made energy during
    the last 24 hours of producing time (or there is not yet that much history,
    or no baseline to measure it), so red needs a full day of sunshine with no
    output. ``today_kwh`` None (no baseline yet) is unknown, not zero.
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


def panels(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int) -> dict:
    """Per-panel cards for the Panels screen.

    Each panel keeps a stable number (see ``common.panel_numbers``) so "Panel 5"
    always means the same physical panel, even after its microinverter is
    replaced; a replaced serial gets no card. Cards are sorted by the UI.
    """
    numbers = panel_numbers(conn)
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
    red_energy = _panel_energy(conn, red_start, now_ts) if red_start else {}
    cards = [
        _card(
            row,
            fleet,
            numbers[row["sn"]],
            today_energy.get(row["sn"], (None, False))[0],
            red_energy.get(row["sn"], (None, False))[0],
            red_start,
        )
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
    """The fleet snapshot each panel is judged against, plus every panel's energy today.

    The system counts as producing only while the site reading is fresh, solar is
    above ``PRODUCING_KW`` and at least half the panels have reported recently.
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
    known_today = [
        kwh for kwh, _ in (today_energy.get(r["sn"], (None, False)) for r in rows) if kwh is not None
    ]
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
    row: sqlite3.Row,
    fleet: Fleet,
    number: int,
    today_kwh: float | None,
    red_kwh: float | None,
    red_start: int | None,
) -> dict:
    """One panel's card: its latest power, energy today and status."""
    status = panel_status(
        row,
        fleet,
        produced_last_day=red_start is None or red_kwh is None or red_kwh > NO_ENERGY_KWH,
        today_kwh=today_kwh,
    )
    reporting_now = fleet.site_fresh and fleet.producing and is_fresh(fleet.newest_msmt, row["msmt"])
    return {
        "sn": row["sn"],
        "number": number,
        "power_w": precise_watts((row["p_kw"] or 0.0) * 1000) if reporting_now else 0,
        "today_kwh": precise(today_kwh),
        "status": status,
    }


def panel_detail(conn: sqlite3.Connection, sn: str, tz: ZoneInfo, now_ts: int) -> dict | None:
    """One panel: daily kWh for the last ``DETAIL_DAYS`` days and today's power curve.

    The average spreads the full days' energy over every full day since the
    panel was first seen while the logger was running, so a day the panel was
    silent (its energy arrives later as an estimated lump, or never) does not
    inflate it, and a day the logger was off does not count as zero.
    """
    panel = conn.execute("SELECT sn, model, first_seen FROM panels WHERE sn = ?", (sn,)).fetchone()
    if panel is None:
        return None
    today = local_date(now_ts, tz)
    energy = {}
    for offset in range(DETAIL_DAYS, -1, -1):
        day = today - timedelta(days=offset)
        energy[day] = _panel_energy(conn, midnight(day, tz), min(end_of_day(day, tz), now_ts), sn).get(
            sn, (None, False)
        )
    recent_days = [today - timedelta(days=offset) for offset in range(DETAIL_DAYS - 1, -1, -1)]
    first_day = local_date(panel["first_seen"], tz)
    full_days = [today - timedelta(days=offset) for offset in range(DETAIL_DAYS, 0, -1)]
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
        "daily": [_day_json(day, *energy[day]) for day in recent_days],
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
    """True if ``day`` belongs in the panel's average.

    A day with no panel energy counts when the panel was really silent (the
    logger stored whole-system readings that day) or when its energy arrived in
    the next day with data, measured from a reading before the gap. A day the
    logger was off with nothing recovered later is left out, not counted as zero.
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

    Up to ``PRIOR_SAMPLES`` readings from the previous few days come before them, to give
    each panel a baseline and a reference for the bad-read filter. ``CROSS JOIN`` makes
    SQLite look the readings up panel by panel; it would read the whole history otherwise.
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
) -> dict[str, tuple[float | None, bool]]:
    """``{serial: (kWh or None, estimated)}`` between ``start`` and ``end`` from lifetime counters.

    kWh is None when the panel has no reading inside the window (a gap, not zero)
    or no earlier reading to measure from (its first reading).
    """
    result: dict[str, tuple[float | None, bool]] = {}
    for panel_sn, samples in panel_samples(conn, start, end, sn).items():
        if samples[-1][0] < start:
            result[panel_sn] = (None, False)
            continue
        deltas = counter_deltas([(t, lifetime) for t, lifetime, _ in samples], True, PANEL_MAX_KW)
        if not deltas:
            result[panel_sn] = (None, False)
            continue
        bucket = Bucket(start, end + 1, "")
        distribute(deltas, [bucket], "energy")
        result[panel_sn] = (bucket.values.get("energy", 0.0), bucket.estimated)
    return result


def _red_window_start(conn: sqlite3.Connection) -> int | None:
    """Start of the most recent 24 hours of producing time (None if there is less history).

    Each producing site reading counts the time since the reading before it (at
    most ``GAP_SECONDS``, so an outage is not counted whole), so the window is the
    same whatever the poll interval.
    """
    producing = 0
    newer_pv = None
    newer_ts = None
    for ts, pv in conn.execute("SELECT ts, pv_p FROM site ORDER BY ts DESC"):
        if newer_pv is not None and newer_pv > PRODUCING_KW:
            producing += min(newer_ts - ts, GAP_SECONDS)
            if producing >= RED_AFTER_SECONDS:
                return ts
        newer_ts, newer_pv = ts, pv
    return None
