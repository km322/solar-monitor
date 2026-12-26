"""A made-up history for the demo, stored the way the logger stores real readings.

It shows everything the dashboard can:

* 16 panels: ten on the house, and six on a garage that faces west and peaks later, two of
  them shaded in the afternoon
* passing clouds, more on some days than on others, and southern California's day length
* a home load with morning and evening peaks
* a 6-hour outage 10 days ago (an "estimated" gap)
* a panel that stopped producing 3 days ago (red) and one that stopped reporting (orange)
* two polls at 8 PM 2 days ago with home usage of about -7 kW, as when a current sensor reads
  the car charger backwards (the "below zero" banner); the energy counters stay right
"""

from __future__ import annotations

import json
import math
import random
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import roof, store

STEP = 300
PANEL_COUNT = 16
PANEL_PEAK_KW = 0.33
DEAD_PANEL = 5
SILENT_PANEL = 11
GARAGE_PANELS = range(10, 16)
WEST_LEAN = 0.2
SHADED_PANELS = (14, 15)
DEMO_HOST = "192.168.1.50"
SEED = 7
REVERSED_DAYS_AGO = 2
REVERSED_HOUR = 20
REVERSED_POLLS = 2
CHARGER_KW = 7.0


def _iso(ts: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _sun_factor(ts: int, tz: ZoneInfo, lean: float) -> float:
    """The share of a panel's full power that a clear sky gives now.

    ``lean`` is 1 for a panel that peaks at noon, and more for one that faces west and peaks later.
    """
    local = datetime.fromtimestamp(ts, tz)
    day_of_year = local.timetuple().tm_yday
    day_length = 12 + 2.2 * math.sin(2 * math.pi * (day_of_year - 80) / 365)
    noon = 12.75 if local.dst() else 11.75
    hour = local.hour + local.minute / 60
    x = (hour - (noon - day_length / 2)) / day_length
    if not 0 < x < 1:
        return 0.0
    return math.sin(math.pi * x**lean) ** 1.4


def _light_through_clouds(ts: int, day_share: float) -> float:
    """The share of the sunlight that gets through now, on a day when ``day_share`` does on average."""
    hours = ts / 3600
    return day_share + day_share * (1 - day_share) * math.sin(5 * hours) * math.sin(1.7 * hours)


def _home_load_kw(ts: int, tz: ZoneInfo, rng: random.Random) -> float:
    local = datetime.fromtimestamp(ts, tz)
    hour = local.hour + local.minute / 60
    morning = 0.9 * math.exp(-((hour - 7.5) ** 2) / 1.5)
    evening = 1.8 * math.exp(-((hour - 19) ** 2) / 4)
    return 0.35 + morning + evening + rng.uniform(0, 0.25)


def generate(db_path: Path, days: int, tz_name: str, end_ts: int | None = None) -> None:
    """Replace ``db_path`` with ``days`` of 5-minute readings up to ``end_ts`` (default: now).

    They are made in memory and saved once: saving each one takes over a minute on Windows.
    """
    tz = ZoneInfo(tz_name)
    rng = random.Random(SEED)
    end_ts = int(end_ts or time.time())
    end_ts -= end_ts % STEP
    start_ts = end_ts - days * 86400
    outage = (end_ts - 10 * 86400 + 9 * 3600, end_ts - 10 * 86400 + 15 * 3600)
    fault_start = end_ts - 3 * 86400
    evening = datetime.fromtimestamp(end_ts, tz).replace(hour=REVERSED_HOUR, minute=0)
    reversed_start = int((evening - timedelta(days=REVERSED_DAYS_AGO)).timestamp())
    reversed_polls = range(reversed_start, reversed_start + REVERSED_POLLS * STEP, STEP)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    conn = store.connect(Path(":memory:"))

    panels = _make_panels(rng)
    counters = _Counters()
    clouds = {}

    for ts in range(start_ts, end_ts + 1, STEP):
        day_key = datetime.fromtimestamp(ts, tz).date()
        if day_key not in clouds:
            clouds[day_key] = rng.choice([1.0, 1.0, 1.0, 0.95, 0.85, 0.6, 0.35])
        light = _light_through_clouds(ts, clouds[day_key]) * rng.uniform(0.96, 1.0)
        inverters, total_kw = _panel_readings(panels, ts, tz, light, fault_start)
        load_kw = _home_load_kw(ts, tz, rng)
        counters.add(total_kw, load_kw)

        if outage[0] <= ts < outage[1]:
            store.record_poll(conn, ts, DEMO_HOST, None, error="PVSUnreachable: demo outage")
            continue
        readings = _site_readings(ts, total_kw, load_kw, counters)
        if ts in reversed_polls:
            _read_charger_backwards(readings, total_kw, load_kw)
        readings["inverters"] = inverters
        store.record_poll(conn, ts, DEMO_HOST, readings)
    conn.execute("UPDATE polls SET raw = NULL")
    conn.commit()
    conn.execute("VACUUM INTO ?", (str(db_path),))
    conn.close()


def draw_roof(db_path: Path) -> None:
    """Save a roof drawing with the demo's panels: the house, and a garage to the west."""
    serials = map(_serial, range(PANEL_COUNT))
    house = [{"sn": next(serials), "row": row, "col": col} for row in range(2) for col in range(5)]
    garage = [{"sn": next(serials), "row": row, "col": col + row / 2} for row in range(2) for col in range(3)]
    south = {"faces": 180, "tilt": 20, "panels": "portrait", "x": 0, "y": 0}
    west = {"faces": 270, "tilt": 15, "panels": "landscape", "x": -5.5, "y": -1}
    sections = [{"name": "House", **south, "cells": house}, {"name": "Garage", **west, "cells": garage}]
    roof.save(roof.file_for(db_path), json.dumps({"layout": {"sections": sections}}).encode())


def _serial(index: int) -> str:
    return f"E00122{140000000 + index * 7919:09d}"


def _make_panels(rng: random.Random) -> list[dict]:
    """Panels that each face, perform and have aged a little differently."""
    return [
        {
            "sn": _serial(i),
            "lean": rng.uniform(0.97, 1.03) + (WEST_LEAN if i in GARAGE_PANELS else 0),
            "scale": rng.uniform(0.93, 1.03),
            "lifetime": 4800 + rng.uniform(0, 300),
        }
        for i in range(PANEL_COUNT)
    ]


def _panel_readings(
    panels: list[dict], ts: int, tz: ZoneInfo, light: float, fault_start: int
) -> tuple[list[dict], float]:
    """Advance every panel by one step. Returns what the inverters report and the total kW.

    By day the dead panel reports 0 W and the silent one nothing.
    """
    hour = datetime.fromtimestamp(ts, tz).hour
    inverters = []
    total_kw = 0.0
    for index, panel in enumerate(panels):
        kw = PANEL_PEAK_KW * panel["scale"] * light * _sun_factor(ts, tz, panel["lean"])
        if index in SHADED_PANELS and hour >= 14:
            kw *= 0.45
        if index == DEAD_PANEL and ts >= fault_start:
            kw = 0.0
        panel["lifetime"] += kw * STEP / 3600
        total_kw += kw
        reporting = kw > 0.002 or (index == DEAD_PANEL and ts >= fault_start and total_kw > 0)
        if index == SILENT_PANEL and ts >= fault_start:
            reporting = False
        if reporting:
            inverters.append(_inverter_reading(panel, ts, kw))
    return inverters, total_kw


def _inverter_reading(panel: dict, ts: int, kw: float) -> dict:
    """What one microinverter reports, in the PVS's own shape."""
    return {
        "sn": panel["sn"],
        "prodMdlNm": "AC_Module_Type_H",
        "msmtEps": _iso(ts),
        "p3phsumKw": f"{kw:.6f}",
        "ltea3phsumKwh": f"{panel['lifetime']:.6f}",
        "tHtsnkDegc": str(round(18 + 45 * kw / PANEL_PEAK_KW)),
        "vMppt1V": f"{55 + 4 * kw / PANEL_PEAK_KW:.2f}",
    }


class _Counters:
    """The whole system's lifetime kWh counters."""

    def __init__(self):
        self.pv_en, self.load_en, self.net_en = 23000.0, 31000.0, 8000.0
        self.import_en, self.export_en = 20000.0, 12000.0

    def add(self, total_kw: float, load_kw: float) -> None:
        net_kw = load_kw - total_kw
        self.pv_en += total_kw * STEP / 3600
        self.load_en += load_kw * STEP / 3600
        self.net_en += net_kw * STEP / 3600
        self.import_en += max(net_kw, 0.0) * STEP / 3600
        self.export_en += max(-net_kw, 0.0) * STEP / 3600


def _site_readings(ts: int, total_kw: float, load_kw: float, counters: _Counters) -> dict:
    """The live data and both meters, in the PVS's own shapes."""
    net_kw = load_kw - total_kw
    return {
        "livedata": {
            "/sys/livedata/time": str(ts),
            "/sys/livedata/pv_p": f"{total_kw:.6f}",
            "/sys/livedata/pv_en": f"{counters.pv_en:.6f}",
            "/sys/livedata/net_p": f"{net_kw:.6f}",
            "/sys/livedata/net_en": f"{counters.net_en:.6f}",
            "/sys/livedata/site_load_p": f"{load_kw:.6f}",
            "/sys/livedata/site_load_en": f"{counters.load_en:.6f}",
        },
        "meters": [
            {
                "sn": "PVS6M20260001p",
                "prodMdlNm": "PVS6M0400p",
                "msmtEps": _iso(ts),
                "p3phsumKw": f"{total_kw:.6f}",
                "netLtea3phsumKwh": f"{counters.pv_en:.6f}",
            },
            {
                "sn": "PVS6M20260001c",
                "prodMdlNm": "PVS6M0400c",
                "msmtEps": _iso(ts),
                "p3phsumKw": f"{net_kw:.6f}",
                "netLtea3phsumKwh": f"{counters.net_en:.6f}",
                "posLtea3phsumKwh": f"{counters.import_en:.6f}",
                "negLtea3phsumKwh": f"{counters.export_en:.6f}",
            },
        ],
    }


def _read_charger_backwards(readings: dict, total_kw: float, load_kw: float) -> None:
    """Make the power readings those of a sensor that reads the car charger backwards.

    The PVS works out home usage as solar plus grid, so in the evening that is about -7 kW too.
    """
    net_kw = -CHARGER_KW + 0.05 * load_kw
    home_kw = total_kw + net_kw
    readings["livedata"]["/sys/livedata/site_load_p"] = f"{home_kw:.6f}"
    readings["livedata"]["/sys/livedata/net_p"] = f"{net_kw:.6f}"
    readings["meters"][1]["p3phsumKw"] = f"{net_kw:.6f}"
