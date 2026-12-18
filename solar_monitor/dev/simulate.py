"""Generate a realistic demo history so the dashboard can be built and tested without a PVS.

Readings are produced in the PVS's own response shapes and stored through
``store.record_poll``, the same path the real logger uses. The demo includes:

* 16 panels with slightly different orientation, two shaded in the afternoon,
* day-to-day cloud cover and a seasonal day length (southern California),
* a home load with morning and evening peaks,
* a 6-hour Wi-Fi outage 10 days ago (shows as an "estimated" gap),
* one panel that stopped producing 3 days ago (red) and one that stopped
  communicating 3 days ago (orange),
* two polls 2 days ago at 8 PM where home usage reads about -7 kW (a current
  sensor reading backwards while the car charges), so the Home screen's "below
  zero" banner can be seen. Only the power readings are wrong; the energy
  counters keep counting the real usage.
"""

from __future__ import annotations

import argparse
import math
import random
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import store
from ..config import PROJECT_ROOT
from ..pvs import MSMT_FORMAT

STEP = 300
PANEL_COUNT = 16
PANEL_PEAK_KW = 0.33
DEAD_PANEL = 5
SILENT_PANEL = 11
SHADED_PANELS = (14, 15)
DEMO_HOST = "192.168.1.50"
SEED = 7
REVERSED_DAYS_AGO = 2
REVERSED_HOUR = 20
REVERSED_POLLS = 2
CHARGER_KW = 7.0


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime(MSMT_FORMAT)


def _sun_factor(ts: int, tz: ZoneInfo, shift_hours: float = 0.0) -> float:
    """Clear-sky output fraction (0-1) for a moment, with a seasonal day length."""
    local = datetime.fromtimestamp(ts, tz)
    day_of_year = local.timetuple().tm_yday
    day_length = 12 + 2.2 * math.sin(2 * math.pi * (day_of_year - 80) / 365)
    noon = 12.75 if local.dst() else 11.75
    hour = local.hour + local.minute / 60 - shift_hours
    x = (hour - (noon - day_length / 2)) / day_length
    if not 0 < x < 1:
        return 0.0
    return math.sin(math.pi * x) ** 1.4


def _home_load_kw(ts: int, tz: ZoneInfo, rng: random.Random) -> float:
    hour = datetime.fromtimestamp(ts, tz).hour + datetime.fromtimestamp(ts, tz).minute / 60
    morning = 0.9 * math.exp(-((hour - 7.5) ** 2) / 1.5)
    evening = 1.8 * math.exp(-((hour - 19) ** 2) / 4)
    return 0.35 + morning + evening + rng.uniform(0, 0.25)


def generate(db_path: Path, days: int, tz_name: str, end_ts: int | None = None) -> int:
    """Write ``days`` of 5-minute readings ending at ``end_ts``. Returns polls written."""
    tz = ZoneInfo(tz_name)
    rng = random.Random(SEED)
    end_ts = int(end_ts or time.time())
    end_ts -= end_ts % STEP
    start_ts = end_ts - days * 86400
    outage = (end_ts - 10 * 86400 + 9 * 3600, end_ts - 10 * 86400 + 15 * 3600)
    fault_start = end_ts - 3 * 86400
    reversed_day = datetime.fromtimestamp(end_ts, tz).date() - timedelta(days=REVERSED_DAYS_AGO)
    reversed_start = int(datetime(*reversed_day.timetuple()[:3], REVERSED_HOUR, tzinfo=tz).timestamp())
    reversed_polls = range(reversed_start, reversed_start + REVERSED_POLLS * STEP, STEP)

    if db_path.exists():
        db_path.unlink()
    conn = store.connect(db_path)

    panels = _make_panels(rng)
    counters = _Counters()
    clouds = {}
    uptime = 3600.0
    written = 0

    for ts in range(start_ts, end_ts + 1, STEP):
        day_key = datetime.fromtimestamp(ts, tz).date()
        if day_key not in clouds:
            clouds[day_key] = rng.choice([1.0, 1.0, 1.0, 0.95, 0.85, 0.6, 0.35])
        cloud = clouds[day_key] * rng.uniform(0.96, 1.0)
        inverters, total_kw = _panel_readings(panels, ts, tz, cloud, fault_start)
        load_kw = _home_load_kw(ts, tz, rng)
        counters.add(total_kw, load_kw)
        uptime += STEP
        if datetime.fromtimestamp(ts, UTC).hour == 7 and datetime.fromtimestamp(ts, UTC).minute == 0:
            uptime = 60.0

        if outage[0] <= ts < outage[1]:
            store.record_poll(conn, ts, DEMO_HOST, None, error="PVSUnreachable: demo outage")
            continue
        readings = _site_readings(ts, total_kw, load_kw, counters, uptime)
        if ts in reversed_polls:
            _read_charger_backwards(readings, total_kw, load_kw)
        readings["inverters"] = inverters
        store.record_poll(conn, ts, DEMO_HOST, readings)
        written += 1
    store.add_event(conn, outage[0], "unreachable", "demo outage")
    store.add_event(conn, outage[1], "reconnected", f"after {(outage[1] - outage[0]) // 60} min")
    conn.execute("UPDATE polls SET raw = NULL")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    return written


def _make_panels(rng: random.Random) -> list[dict]:
    """Panels with a slightly different orientation, efficiency and lifetime each."""
    return [
        {
            "sn": f"E00122{140000000 + i * 7919:09d}",
            "shift": rng.uniform(-0.6, 0.6),
            "scale": rng.uniform(0.93, 1.03),
            "lifetime": 4800 + rng.uniform(0, 300),
        }
        for i in range(PANEL_COUNT)
    ]


def _panel_readings(
    panels: list[dict], ts: int, tz: ZoneInfo, cloud: float, fault_start: int
) -> tuple[list[dict], float]:
    """Advance every panel by one step. Returns the reporting inverters and the total kW.

    The dead panel keeps reporting 0 W once any panel up to it produces; the
    silent panel stops reporting altogether.
    """
    hour = datetime.fromtimestamp(ts, tz).hour
    inverters = []
    total_kw = 0.0
    for index, panel in enumerate(panels):
        kw = PANEL_PEAK_KW * panel["scale"] * cloud * _sun_factor(ts, tz, panel["shift"])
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
    """One microinverter's values in the PVS's own shape."""
    return {
        "sn": panel["sn"],
        "prodMdlNm": "AC_Module_Type_H",
        "msmtEps": _iso(ts),
        "p3phsumKw": f"{kw:.6f}",
        "ltea3phsumKwh": f"{panel['lifetime']:.6f}",
        "tHtsnkDegc": str(round(18 + 45 * kw / PANEL_PEAK_KW)),
        "vMppt1V": f"{55 + 4 * kw / PANEL_PEAK_KW:.2f}",
        "iMppt1A": f"{kw * 1000 / 57:.2f}",
        "pMppt1Kw": f"{kw * 1.03:.6f}",
        "vln3phavgV": "240.100000",
        "i3phsumA": f"{kw * 1000 / 240:.3f}",
        "freqHz": "59.990000",
    }


class _Counters:
    """The site's lifetime kWh counters, advanced one step at a time."""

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


def _site_readings(ts: int, total_kw: float, load_kw: float, counters: _Counters, uptime: float) -> dict:
    """Gateway, live data and both meters in the PVS's own shapes (no inverters)."""
    net_kw = load_kw - total_kw
    return {
        "gateway": {
            "/sys/info/sw_rev": "2025.09.04.61845",
            "/sys/info/uptime": f"{uptime:.2f}",
            "/sys/info/sys_type": "PV-only",
        },
        "livedata": {
            "/sys/livedata/time": str(ts),
            "/sys/livedata/pv_p": f"{total_kw:.6f}",
            "/sys/livedata/pv_en": f"{counters.pv_en:.6f}",
            "/sys/livedata/net_p": f"{net_kw:.6f}",
            "/sys/livedata/net_en": f"{counters.net_en:.6f}",
            "/sys/livedata/site_load_p": f"{load_kw:.6f}",
            "/sys/livedata/site_load_en": f"{counters.load_en:.6f}",
            "/sys/livedata/ess_p": "nan",
            "/sys/livedata/ess_en": "nan",
            "/sys/livedata/soc": "nan",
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
    """Make the power readings look like a consumption sensor reading the car charger backwards.

    The PVS then reports about 7 kW sent to the grid and, since home usage is solar plus grid,
    home usage of about -7 kW (it is evening, so solar is about zero).
    """
    net_kw = -CHARGER_KW + 0.05 * load_kw
    home_kw = total_kw + net_kw
    readings["livedata"]["/sys/livedata/site_load_p"] = f"{home_kw:.6f}"
    readings["livedata"]["/sys/livedata/net_p"] = f"{net_kw:.6f}"
    readings["meters"][1]["p3phsumKw"] = f"{net_kw:.6f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a demo database with simulated solar data.")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--timezone", default="America/Los_Angeles")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "data" / "demo.db"))
    args = parser.parse_args(argv)
    count = generate(Path(args.out), args.days, args.timezone)
    print(f"Wrote {count} simulated readings to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
