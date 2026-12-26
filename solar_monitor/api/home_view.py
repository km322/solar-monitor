"""GET /api/now: right-now power, the status line, today's totals, money and warnings for the Home screen."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from zoneinfo import ZoneInfo

from .. import billing, store
from ..energy import Bucket, local_date, midnight
from .common import (
    PRODUCING_KW,
    STALE_SITE_SECONDS,
    energy_totals,
    fill_site_buckets,
    has_consumption,
    log,
    precise,
    safe_money,
)
from .pge_view import pge_check

FLOW_KW = 0.05
HOME_ALERT_DAYS = 7
POWER_CYCLE_HINT_SECONDS = 24 * 3600
POWER_CYCLE_HINT = (
    "Still no connection after a day. Restarting the solar monitoring box often fixes this: "
    "switch its breaker off for 10 seconds, then back on."
)
READINGS_LOOK_WRONG = "The home and grid readings look wrong right now (see the warning above)."


def reads_below_zero(load: float | None) -> bool:
    """Whether home usage reads below zero by more than meter noise, which only a sensor fault does."""
    return load is not None and load < store.NEGATIVE_HOME_KW


def status_sentence(pv: float | None, net: float | None, load: float | None) -> str:
    """Where power is flowing, in one sentence.

    Home usage is solar plus grid, and solar has its own meter. So while home usage reads below zero the
    grid reading is wrong too, and only the solar half still holds.
    """
    producing = pv is not None and pv > PRODUCING_KW
    if reads_below_zero(load):
        panels = "Your panels are producing power." if producing else "Your panels are resting."
        return f"{panels} {READINGS_LOOK_WRONG}"
    if producing:
        if net is None:
            return "Your panels are producing power."
        if net < -FLOW_KW:
            return "Solar is powering your home and exporting to the grid."
        if net > FLOW_KW:
            return "Solar is powering part of your home. The rest is coming from the grid."
        return "Solar is powering your home."
    if net is None:
        return "Your panels are resting. They will start again when the sun is up."
    return "Your panels are resting. Your home is using power from the grid."


def grid_direction(net: float | None) -> str | None:
    """``importing``, ``exporting`` or ``idle`` for a net grid power (kW, positive is import)."""
    if net is None:
        return None
    if net > FLOW_KW:
        return "importing"
    if net < -FLOW_KW:
        return "exporting"
    return "idle"


def power_now(pv: float | None, net: float | None, load: float | None) -> dict:
    """Home's right-now numbers (kW, ``net`` positive is import), for a stored reading or a live one.

    Home usage below zero is passed on as read, so that a sensor fault stays visible.
    """
    return {
        "state": "producing" if pv is not None and pv > PRODUCING_KW else "resting",
        "message": status_sentence(pv, net, load),
        "solar_kw": precise(max(pv, 0.0) if pv is not None else None),
        "home_kw": precise(load),
        "grid_kw": precise(abs(net)) if net is not None else None,
        "grid_direction": grid_direction(net),
    }


def home_alert(conn: sqlite3.Connection, now_ts: int, latest_below: bool) -> dict | None:
    """The home usage below zero of the past ``HOME_ALERT_DAYS`` days, for Home's warning about the sensor."""
    found = store.home_below_zero(conn, now_ts - HOME_ALERT_DAYS * 86400)
    if found is None:
        return None
    return {
        "now": latest_below,
        "count": found["count"],
        "lowest_kw": precise(found["lowest"]),
        "last_ts": found["last_ts"],
        "days": HOME_ALERT_DAYS,
    }


def home_pge_check(
    conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int, read_pge_status: Callable[[], dict] | None
) -> dict | None:
    """The warnings of the check against PG&E, or None while it is off or fails, so that Home still loads."""
    if read_pge_status is None:
        return None
    try:
        return pge_check(conn, tz, now_ts, read_pge_status(), HOME_ALERT_DAYS)
    except Exception:
        log.exception("PG&E check for Home failed")
        return None


def today_totals(conn: sqlite3.Connection, tz: ZoneInfo, now_ts: int) -> dict:
    """Energy totals from local midnight up to ``now_ts``."""
    bucket = Bucket(midnight(local_date(now_ts, tz), tz), now_ts + 1, "Today")
    fill_site_buckets(conn, [bucket])
    return energy_totals([bucket])


def now(
    conn: sqlite3.Connection,
    tz: ZoneInfo,
    now_ts: int,
    site_name: str = "",
    household: billing.Household | None = None,
    read_pge_status: Callable[[], dict] | None = None,
) -> dict:
    """Everything the Home screen shows.

    ``reading_ts`` is the reading's time by the PVS's own clock, so that the page can tell whether a live
    reading is newer. ``read_pge_status`` is ``PgeSync.status``, or None while the check against PG&E is off.
    """
    latest = conn.execute("SELECT * FROM site ORDER BY ts DESC LIMIT 1").fetchone()
    result = {
        "site_name": site_name,
        "now": now_ts,
        "has_consumption": has_consumption(conn),
        "last_update": latest["ts"] if latest else None,
        "reading_ts": None,
        "state": "waiting",
        "message": None,
        "solar_kw": None,
        "home_kw": None,
        "grid_kw": None,
        "grid_direction": None,
        "today": None,
        "lifetime_production": None,
        "home_alert": None,
        "pge_check": home_pge_check(conn, tz, now_ts, read_pge_status),
    }
    if latest is None:
        last_poll = conn.execute("SELECT ok FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
        if last_poll is not None and not last_poll["ok"]:
            result["state"] = "offline"
        return result

    result["lifetime_production"] = precise(latest["pv_en"])
    result["reading_ts"] = latest["pvs_time"] if latest["pvs_time"] is not None else latest["ts"]
    age = now_ts - latest["ts"]
    current = age <= STALE_SITE_SECONDS
    if current:
        result.update(power_now(latest["pv_p"], latest["net_p"], latest["site_load_p"]))
    else:
        result["state"] = "offline"
        if age > POWER_CYCLE_HINT_SECONDS:
            result["message"] = POWER_CYCLE_HINT
    result["home_alert"] = home_alert(conn, now_ts, current and reads_below_zero(latest["site_load_p"]))
    result["today"] = today_totals(conn, tz, now_ts)
    if household is not None:
        money = safe_money(lambda: billing.money(conn, household, tz, now_ts))
        if money:
            result["money"] = money
    return result
