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
    PANEL_MAX_KW,
    PRIOR_SAMPLES,
    Bucket,
    counter_deltas,
    distribute,
    end_of_day,
    local_date,
    midnight,
)
from .common import PRODUCING_KW, STALE_SITE_SECONDS, producing_since, rounded
from .scales import panel_scale

PANEL_FRESH_SECONDS = 15 * 60
SUNRISE_GRACE_SECONDS = 3600
GREY_TO_ORANGE_SECONDS = 48 * 3600
RED_AFTER_SECONDS = 24 * 3600
ASSUMED_POLL_SECONDS = 300
RED_PRODUCING_POLLS = RED_AFTER_SECONDS // ASSUMED_POLL_SECONDS
PEER_PRODUCING_KW = 0.01
PEER_TODAY_KWH = 0.2
IDLE_KW = 0.001
NO_ENERGY_KWH = 0.001
PANEL_LOOKBACK_SECONDS = 3 * 86400

STATUS_TEXT = {
    "green": "Operating normally",
    "grey": "Temporarily not producing or not communicating",
    "orange": "Stopped communicating",
    "red": "Stopped producing",
    "resting": "Resting (no sun)",
    "waking": "Waking up",
    "unknown": "No recent data",
}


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

    Checked in order: unknown (the logger is offline), resting (no sun), sunrise
    grace, stale (grey, then orange after 48 hours), idle while peers produce,
    and otherwise green. Microinverters report only in daylight and come online
    one by one, hence the grace hour. ``produced_last_day`` means the panel made
    energy during the last 24 hours of producing time (or there is not yet that
    much history), so red needs a full day of sunshine with no output.
    """
    if not fleet.site_fresh:
        return "unknown"
    fresh = is_fresh(fleet.newest_msmt, panel["msmt"])
    if not fleet.producing:
        return "resting"
    if fleet.producing_since is not None and fleet.now_ts - fleet.producing_since < SUNRISE_GRACE_SECONDS:
        return "green" if fresh else "waking"
    if not fresh:
        return "orange" if fleet.now_ts - panel["msmt"] > GREY_TO_ORANGE_SECONDS else "grey"
    idle_now = (panel["p_kw"] or 0.0) <= IDLE_KW and fleet.peer_median_kw > PEER_PRODUCING_KW
    idle_today = (today_kwh or 0.0) <= NO_ENERGY_KWH and fleet.peer_median_today_kwh > PEER_TODAY_KWH
    if idle_now or idle_today:
        return "grey" if produced_last_day else "red"
    return "green"


def panels(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int) -> dict:
    """Per-panel cards for the Panels screen.

    Each panel keeps a stable number (by when it was first seen, then serial) so
    "Panel 5" always means the same physical panel; cards are sorted by the UI.
    """
    rows = _panel_latest(conn)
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
            "counts": {},
            "scale": {"power_w_max": None, "today_kwh_max": None},
        }
    fleet, today_energy = _fleet(conn, rows, latest_site, tz, now_ts)
    red_start = _red_window_start(conn) if fleet.producing else None
    red_energy = _panel_energy(conn, red_start, now_ts) if red_start else {}
    numbers = _panel_numbers(conn)
    cards = [
        _card(
            row,
            fleet,
            numbers.get(row["sn"], 0),
            today_energy.get(row["sn"], (None, False)),
            red_energy.get(row["sn"], (None, False))[0],
            red_start,
        )
        for row in rows
    ]
    cards.sort(key=lambda c: c["number"])
    scale = panel_scale(conn, tz, now_ts)
    return {
        "state": "offline" if not fleet.site_fresh else "producing" if fleet.producing else "resting",
        "panels": cards,
        "total_power_w": sum(c["power_w"] for c in cards) if fleet.site_fresh else None,
        "today_kwh": rounded(sum(c["today_kwh"] or 0.0 for c in cards)),
        "today_estimated": any(c["today_estimated"] for c in cards),
        "updated": fleet.newest_msmt,
        "last_site_update": last_site_update,
        "counts": {s: sum(1 for c in cards if c["status"] == s) for s in STATUS_TEXT},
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
    known_today = [kwh for kwh, _ in today_energy.values() if kwh is not None]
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


def _panel_numbers(conn: sqlite3.Connection) -> dict[str, int]:
    """Stable panel numbers from 1, by when each panel was first seen, then serial."""
    rows = conn.execute("SELECT sn FROM panels ORDER BY first_seen, sn").fetchall()
    return {row["sn"]: index for index, row in enumerate(rows, 1)}


def _card(
    row: sqlite3.Row,
    fleet: Fleet,
    number: int,
    today: tuple[float | None, bool],
    red_kwh: float | None,
    red_start: int | None,
) -> dict:
    """One panel's card: its latest reading, energy today and status."""
    today_kwh, estimated = today
    status = panel_status(
        row,
        fleet,
        produced_last_day=red_start is None or (red_kwh or 0.0) > NO_ENERGY_KWH,
        today_kwh=today_kwh,
    )
    reporting_now = fleet.site_fresh and fleet.producing and is_fresh(fleet.newest_msmt, row["msmt"])
    return {
        "sn": row["sn"],
        "number": number,
        "model": row["model"],
        "power_w": round((row["p_kw"] or 0.0) * 1000) if reporting_now else 0,
        "today_kwh": rounded(today_kwh),
        "today_estimated": estimated,
        "lifetime_kwh": rounded(row["lifetime_kwh"], 1),
        "temp_c": row["temp_c"],
        "last_report": row["msmt"],
        "status": status,
        "status_text": STATUS_TEXT[status],
    }


def panel_detail(conn: sqlite3.Connection, sn: str, tz: ZoneInfo, now_ts: int, days: int = 7) -> dict | None:
    """One panel: daily kWh for the last ``days`` days and today's power curve."""
    panel = conn.execute("SELECT sn, model, first_seen, last_seen FROM panels WHERE sn = ?", (sn,)).fetchone()
    if panel is None:
        return None
    today = local_date(now_ts, tz)
    energy = {}
    for offset in range(days, -1, -1):
        day = today - timedelta(days=offset)
        energy[day] = _panel_energy(conn, midnight(day, tz), min(end_of_day(day, tz), now_ts), sn).get(
            sn, (None, False)
        )
    recent_days = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    full_days = [today - timedelta(days=offset) for offset in range(days, 0, -1)]
    known = [energy[day][0] for day in full_days if energy[day][0] is not None]
    readings = conn.execute(
        "SELECT msmt, p_kw FROM panel_readings WHERE sn = ? AND msmt >= ? ORDER BY msmt",
        (sn, midnight(today, tz)),
    ).fetchall()
    curve = [{"t": r["msmt"], "w": round((r["p_kw"] or 0.0) * 1000)} for r in readings]
    latest = conn.execute(
        "SELECT * FROM panel_readings WHERE sn = ? ORDER BY msmt DESC LIMIT 1", (sn,)
    ).fetchone()
    return {
        "sn": sn,
        "model": panel["model"],
        "first_seen": panel["first_seen"],
        "last_report": latest["msmt"] if latest else None,
        "daily": [_day_json(day, *energy[day]) for day in recent_days],
        "seven_day_average_kwh": rounded(sum(known) / len(known)) if known else None,
        "scale": panel_scale(conn, tz, now_ts),
        "today_curve": curve,
        "peak_w_today": max((point["w"] for point in curve), default=None),
        "details": None
        if latest is None
        else {
            "lifetime_kwh": rounded(latest["lifetime_kwh"], 1),
            "temp_c": latest["temp_c"],
            "dc_volts": rounded(latest["v_dc"], 1),
            "dc_amps": rounded(latest["i_dc"], 2),
            "ac_volts": rounded(latest["v_ac"], 1),
            "frequency_hz": rounded(latest["freq_hz"], 2),
        },
    }


def _day_json(day: date, kwh: float | None, estimated: bool) -> dict:
    return {"date": day.isoformat(), "label": day.strftime("%a"), "kwh": rounded(kwh), "estimated": estimated}


def _panel_latest(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT p.sn, p.model, r.msmt, r.p_kw, r.lifetime_kwh, r.temp_c
        FROM panels p JOIN panel_readings r ON r.sn = p.sn
        AND r.msmt = (SELECT MAX(msmt) FROM panel_readings WHERE sn = p.sn)
        ORDER BY p.sn
        """
    ).fetchall()


def _panel_energy(
    conn: sqlite3.Connection, start: int, end: int, sn: str | None = None
) -> dict[str, tuple[float | None, bool]]:
    """``{serial: (kWh or None, estimated)}`` between ``start`` and ``end`` from lifetime counters.

    kWh is None when the panel has no reading inside the window (a gap, not zero).
    Up to ``PRIOR_SAMPLES`` readings from the previous few days give each panel a
    baseline and a reference for the bad-read filter.
    """
    where_sn = "AND sn = ?" if sn else ""
    params_sn = (sn,) if sn else ()
    rows = conn.execute(
        f"""
        SELECT sn, msmt, lifetime_kwh FROM (
            SELECT sn, msmt, lifetime_kwh,
                   ROW_NUMBER() OVER (PARTITION BY sn ORDER BY msmt DESC) AS rn
            FROM panel_readings WHERE msmt < ? AND msmt >= ? {where_sn}
        ) WHERE rn <= {PRIOR_SAMPLES}
        UNION ALL
        SELECT sn, msmt, lifetime_kwh FROM panel_readings WHERE msmt >= ? AND msmt <= ? {where_sn}
        ORDER BY 1, 2
        """,
        (start, start - PANEL_LOOKBACK_SECONDS, *params_sn, start, end, *params_sn),
    ).fetchall()
    samples: dict[str, list[tuple[int, float | None]]] = {}
    for row in rows:
        samples.setdefault(row[0], []).append((row[1], row[2]))
    result: dict[str, tuple[float | None, bool]] = {}
    for panel_sn, points in samples.items():
        if not any(start <= t <= end for t, _ in points):
            result[panel_sn] = (None, False)
            continue
        bucket = Bucket(start, end + 1, "")
        distribute(counter_deltas(points, True, PANEL_MAX_KW), [bucket], "energy")
        result[panel_sn] = (bucket.values.get("energy", 0.0), bucket.estimated)
    return result


def _red_window_start(conn: sqlite3.Connection) -> int | None:
    """Start of the most recent 24 hours of producing time (None if there is less history)."""
    row = conn.execute(
        "SELECT ts FROM site WHERE pv_p > ? ORDER BY ts DESC LIMIT 1 OFFSET ?",
        (PRODUCING_KW, RED_PRODUCING_POLLS - 1),
    ).fetchone()
    return row[0] if row else None
