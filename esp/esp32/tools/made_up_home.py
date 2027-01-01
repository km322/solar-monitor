"""A made-up home whose counters grow through days and nights, for the tests in this folder.

Every value is a whole number of millionths, the PVS's own resolution, so the Python app and the board
read exactly the same text.
"""

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from random import Random
from zoneinfo import ZoneInfo

POLL_SECONDS = 300
POLL_OFFSET = 45
UNIT = 1_000_000
PANEL_KW = 330_000


def text(value: int | None) -> str:
    """``value`` millionths as the PVS writes it; None is its ``nan``."""
    if value is None:
        return "nan"
    whole, rest = divmod(abs(value), UNIT)
    return f"{'-' if value < 0 else ''}{whole}.{rest:06d}"


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Panel:
    share: float
    kwh: int
    kw: int = 0
    measured: int = 0
    works: bool = True
    reports: bool = True


@dataclass
class Reading:
    """What the PVS says at one poll. A test may change it before both sides get it."""

    ts: int
    live_time: int
    solar_kw: int | None
    home_kw: int | None
    grid_kw: int | None
    solar_kwh: int | None
    home_kwh: int | None
    grid_kwh: int | None
    bought_kwh: int
    sold_kwh: int
    panels: dict[str, tuple[int, int | None, int | None]]
    has_live: bool = True
    has_consumption_meter: bool = True

    def live(self) -> dict[str, str]:
        if not self.has_live:
            return {}
        values = {
            "time": str(self.live_time),
            "pv_p": text(self.solar_kw),
            "net_p": text(self.grid_kw),
            "site_load_p": text(self.home_kw),
            "pv_en": text(self.solar_kwh),
            "net_en": text(self.grid_kwh),
            "site_load_en": text(self.home_kwh),
        }
        return {f"/sys/livedata/{name}": value for name, value in values.items()}

    def meters(self) -> list[dict[str, str]]:
        meters = [("p", self.solar_kw, self.solar_kwh, self.solar_kwh, 0)]
        if self.has_consumption_meter:
            meters.append(("c", self.grid_kw, self.grid_kwh, self.bought_kwh, self.sold_kwh))
        return [
            {
                "sn": f"PVS6M0001{role}",
                "prodMdlNm": f"PVS6M0400{role}",
                "msmtEps": iso(self.ts),
                "p3phsumKw": text(kw),
                "netLtea3phsumKwh": text(kwh),
                "posLtea3phsumKwh": text(positive),
                "negLtea3phsumKwh": text(negative),
            }
            for role, kw, kwh, positive, negative in meters
        ]

    def inverters(self) -> list[dict[str, str]]:
        return [
            {
                "sn": serial,
                "prodMdlNm": "AC_Module_Type_H",
                "msmtEps": iso(measured),
                "p3phsumKw": text(kw),
                "ltea3phsumKwh": text(kwh),
                "tHtsnkDegc": "31.5",
                "vMppt1V": "54.25",
            }
            for serial, (measured, kw, kwh) in self.panels.items()
        ]

    def for_python(self) -> dict:
        return {"livedata": self.live(), "meters": self.meters(), "inverters": self.inverters()}

    def for_board(self) -> tuple[str, str, str]:
        """The PVS's replies: live data, meters, panels. An empty one is its 400, for nothing found."""

        def devices(kind: str, found: list[dict[str, str]]) -> str:
            variables = {
                f"/sys/devices/{kind}/{index}/{name}": value
                for index, device in enumerate(found)
                for name, value in device.items()
            }
            return json.dumps(variables) if variables else ""

        live = self.live()
        return (
            json.dumps(live) if live else "",
            devices("meter", self.meters()),
            devices("inverter", self.inverters()),
        )


@dataclass
class Home:
    now: int
    zone: ZoneInfo
    panel_count: int
    solar_kwh: int = 23_000 * UNIT
    home_kwh: int = 41_000 * UNIT
    grid_kwh: int = 18_000 * UNIT
    bought_kwh: int = 25_000 * UNIT
    sold_kwh: int = 7_000 * UNIT
    solar_kw: int = 0
    home_kw: int = 0
    source_live: bool = True
    grid_sensor_is_backwards: bool = False
    panels: dict[str, Panel] = field(default_factory=dict)
    random: Random = field(default_factory=lambda: Random(11))

    def __post_init__(self):
        for number in range(self.panel_count):
            self.add_panel(f"E{number + 1:014d}", 700 * UNIT + number * 1_234_567)

    def add_panel(self, serial: str, kwh: int = 0) -> None:
        self.panels[serial] = Panel(1 - 0.004 * (len(self.panels) % 48), kwh)

    def sun(self, ts: int) -> float:
        """From 0 at night to 1 at noon on a clear summer day."""
        local = datetime.fromtimestamp(ts, self.zone)
        season = math.cos((local.timetuple().tm_yday - 172) / 365 * 2 * math.pi)
        half_day = 6 + season
        hours = local.hour + local.minute / 60 + local.second / 3600 - 12
        if abs(hours) >= half_day:
            return 0.0
        return math.cos(hours / half_day * math.pi / 2) * (0.8 + 0.2 * season)

    def pass_to(self, ts: int, step: int = POLL_SECONDS) -> None:
        """Use and make energy until ``ts``."""
        while self.now < ts:
            seconds = min(step, ts - self.now)
            self.now += seconds
            sun = self.sun(self.now) * self.random.uniform(0.7, 1.0)
            evening = 1.5 if datetime.fromtimestamp(self.now, self.zone).hour in range(17, 22) else 0.0
            self.home_kw = int((0.4 + evening + self.random.random()) * UNIT)
            self.solar_kw = 0
            for number, panel in enumerate(self.panels.values()):
                awake = sun > 0.01 + 0.3 * number / len(self.panels)
                panel.kw = int(PANEL_KW * panel.share * sun) if awake and panel.works else 0
                panel.kwh += panel.kw * seconds // 3600
                self.solar_kw += panel.kw
                if awake and panel.reports:
                    panel.measured = self.now - POLL_OFFSET + 5
            made, used = self.solar_kw * seconds // 3600, self.home_kw * seconds // 3600
            grid = made - used if self.grid_sensor_is_backwards else used - made
            self.solar_kwh += made
            self.home_kwh += made + grid
            self.grid_kwh += grid
            self.bought_kwh += max(0, grid)
            self.sold_kwh += max(0, -grid)

    def reading(self) -> Reading:
        return Reading(
            ts=self.now,
            live_time=self.now - 3,
            solar_kw=self.solar_kw,
            home_kw=self.home_kw,
            grid_kw=self.home_kw - self.solar_kw,
            solar_kwh=self.solar_kwh,
            home_kwh=self.home_kwh,
            grid_kwh=self.grid_kwh,
            bought_kwh=self.bought_kwh,
            sold_kwh=self.sold_kwh,
            panels={s: (p.measured, p.kw, p.kwh) for s, p in self.panels.items() if p.measured},
            has_live=self.source_live,
        )
