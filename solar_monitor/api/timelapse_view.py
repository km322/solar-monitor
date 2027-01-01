"""GET /api/timelapse: every panel's power and energy through one day, for the Panels screen's replay."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import date
from zoneinfo import ZoneInfo

from ..energy import (
    PANEL_MAX_KW,
    Bucket,
    counter_deltas,
    distribute,
    end_of_day,
    local_date,
    long_date,
    midnight,
)
from .common import panel_numbers, precise, precise_watts
from .panels_view import panel_samples
from .scales import panel_scale

FRAME_SECONDS = 300


def timelapse(
    conn: sqlite3.Connection, day: date, tz: ZoneInfo, now_ts: int, order: Iterable[str] = ()
) -> dict:
    """One frame for each ``FRAME_SECONDS`` of ``day`` in which any panel has a reading.

    The lists of every frame follow the order of ``panels``. A panel without a reading in a frame has no
    power there and keeps the energy it had. ``prev`` and ``next`` skip days without readings. ``order`` has
    the serials that somebody numbered, as in ``panel_numbers``.
    """
    start, end = midnight(day, tz), min(end_of_day(day, tz), now_ts)
    numbers = panel_numbers(conn, order)
    samples = panel_samples(conn, start, end)
    columns = [_panel_frames(samples.get(sn, []), start, end) for sn in numbers]
    frames = []
    energy: list[float | None] = [None] * len(columns)
    for t in sorted(set().union(*columns)):
        power: list[float | None] = [None] * len(columns)
        energy = energy.copy()
        for index, column in enumerate(columns):
            if t in column:
                power[index], energy[index] = column[t]
        frames.append({"t": t, "power_w": power, "energy_kwh": energy})
    first, previous, following = conn.execute(
        """
        SELECT (SELECT MIN(msmt) FROM panel_readings),
               (SELECT MAX(msmt) FROM panel_readings WHERE msmt < ?),
               (SELECT MIN(msmt) FROM panel_readings WHERE msmt > ? AND msmt <= ?)
        """,
        (start, end, now_ts),
    ).fetchone()
    scale = panel_scale(conn, tz, now_ts)
    return {
        "date": day.isoformat(),
        "title": f"{day:%A}, {long_date(day)}",
        "first": _iso_date(first, tz),
        "prev": _iso_date(previous, tz),
        "next": _iso_date(following, tz),
        "panels": [{"sn": sn, "number": number} for sn, number in numbers.items()],
        "frames": frames,
        "scale": {"power_w_max": scale["power_w_max"], "today_kwh_max": scale["daily_kwh_max"]},
    }


def _panel_frames(
    samples: list[tuple[int, float | None, float | None]], start: int, end: int
) -> dict[int, tuple[float, float | None]]:
    """``{frame time: (W, kWh since start)}`` for one panel's ``panel_samples``.

    The energy is worked out like the day's total on the Panels screen, so it ends at the same number. It is
    None until there is an earlier reading to measure from.
    """
    bucket = Bucket(start, end + 1, "")
    energy_at = {}
    for delta in counter_deltas([(t, lifetime) for t, lifetime, _ in samples], True, PANEL_MAX_KW):
        distribute([delta], [bucket], "energy")
        energy_at[delta[1]] = precise(bucket.values.get("energy", 0.0))
    frames = {}
    kwh = None
    for t, _, p_kw in samples:
        kwh = energy_at.get(t, kwh)
        if t >= start:
            frames[t - t % FRAME_SECONDS] = (precise_watts((p_kw or 0.0) * 1000), kwh)
    return frames


def _iso_date(ts: int | None, tz: ZoneInfo) -> str | None:
    return None if ts is None else local_date(ts, tz).isoformat()
