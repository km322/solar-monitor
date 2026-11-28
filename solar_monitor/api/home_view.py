"""GET /api/now: right-now power, the status line, today's totals and money for the Home screen."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import billing
from ..energy import Bucket, local_date, midnight
from .common import (
    PRODUCING_KW,
    STALE_SITE_SECONDS,
    energy_totals,
    fill_site_buckets,
    has_consumption,
    rounded,
    safe_money,
)

FLOW_KW = 0.05


def status_sentence(pv: float | None, net: float | None) -> str:
    """One-line summary of where power is flowing, in the app's style."""
    if pv is not None and pv > PRODUCING_KW:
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
    """``importing``, ``exporting`` or ``idle`` for a net grid power (kW, positive = import)."""
    if net is None:
        return None
    if net > FLOW_KW:
        return "importing"
    if net < -FLOW_KW:
        return "exporting"
    return "idle"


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
) -> dict:
    """Everything the Home screen needs: right-now power, status, today's totals and money."""
    latest = conn.execute("SELECT * FROM site ORDER BY ts DESC LIMIT 1").fetchone()
    result = {
        "site_name": site_name,
        "now": now_ts,
        "has_consumption": has_consumption(conn),
        "last_update": latest["ts"] if latest else None,
        "state": "waiting",
        "message": "Waiting for the first reading from the solar system.",
        "solar_kw": None,
        "home_kw": None,
        "grid_kw": None,
        "grid_direction": None,
        "today": None,
        "lifetime_production": None,
    }
    if latest is None:
        last_poll = conn.execute("SELECT ok FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
        if last_poll is not None and not last_poll["ok"]:
            result["state"] = "offline"
            result["message"] = "Can't reach the solar system yet. Check that it is on the home Wi-Fi."
        return result

    pv, net = latest["pv_p"], latest["net_p"]
    result["lifetime_production"] = rounded(latest["pv_en"], 1)
    if now_ts - latest["ts"] > STALE_SITE_SECONDS:
        when = datetime.fromtimestamp(latest["ts"], tz).strftime("%-I:%M %p on %b %-d")
        result["state"] = "offline"
        result["message"] = (
            f"Can't reach the solar system since {when}. The panels keep working; "
            "the numbers will catch up when the connection is back."
        )
    else:
        result.update(
            {
                "state": "producing" if pv is not None and pv > PRODUCING_KW else "resting",
                "message": status_sentence(pv, net),
                "solar_kw": rounded(max(pv, 0.0) if pv is not None else None),
                "home_kw": rounded(latest["site_load_p"]),
                "grid_kw": rounded(abs(net)) if net is not None else None,
                "grid_direction": grid_direction(net),
            }
        )
    result["today"] = today_totals(conn, tz, now_ts)
    if household is not None:
        money = safe_money(lambda: billing.money(conn, household, tz, now_ts))
        if money:
            result["money"] = money
    return result
