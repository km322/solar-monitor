"""Shared test helpers: PVS-shaped readings, local times, clocks, a clean environment, databases, jsc."""

import os
import socket
import stat
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from solar_monitor import store
from solar_monitor.energy import midnight

LA = ZoneInfo("America/Los_Angeles")
LEDGER_DAY = date(2026, 11, 10)
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
JS_CHECKS = Path(__file__).parent / "js"
needs_jsc = unittest.skipUnless(JSC.exists(), "needs macOS JavaScriptCore to run the page's own modules")
ENVIRONMENT_SETTINGS = (
    "PVS_SERIAL",
    "PVS_HOST",
    "PVS_MAC",
    "SOLAR_SITE_NAME",
    "SOLAR_HOSTNAME",
    "SOLAR_DATA_DIR",
    "SOLAR_IN_DOCKER",
    "TZ",
    "DASHBOARD_USERNAME",
    "DASHBOARD_PASSWORD",
    "PGE_USERNAME",
    "PGE_PASSWORD",
    "PGE_ACCOUNT",
)


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_ts(y: int, m: int, d: int, h: int = 0, minute: int = 0) -> int:
    """Unix time of a wall-clock moment in Los Angeles."""
    return int(datetime(y, m, d, h, minute, tzinfo=LA).timestamp())


class Clock:
    """A settable clock: call it for the time, assign ``now`` to move it."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self):
        return self.now


def private_to_this_user(path: Path) -> bool:
    """Whether only this user can read the file; Windows has no such file mode, so there always True."""
    return os.name == "nt" or stat.S_IMODE(path.stat().st_mode) == 0o600


def closed_port() -> int:
    """A local port with nothing listening on it."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def clean_environment():
    """Hide the real PVS, site, sign-in, PG&E, time zone and ``BILLING_*`` settings meanwhile."""
    with mock.patch.dict(os.environ):
        for name in [n for n in os.environ if n in ENVIRONMENT_SETTINGS or n.startswith("BILLING_")]:
            del os.environ[name]
        yield


def readings(
    ts: int,
    pv_kw: float,
    load_kw: float,
    pv_en: float,
    load_en: float,
    net_en: float,
    panels: dict[str, tuple[float, float]] | None = None,
) -> dict:
    """Readings as the client returns them. ``panels`` maps serial -> (kW, lifetime kWh)."""
    return {
        "gateway": {"/sys/info/sw_rev": "2025.09.04.61845", "/sys/info/uptime": "1000.0"},
        "livedata": {
            "/sys/livedata/time": str(ts),
            "/sys/livedata/pv_p": str(pv_kw),
            "/sys/livedata/net_p": str(load_kw - pv_kw),
            "/sys/livedata/site_load_p": str(load_kw),
            "/sys/livedata/pv_en": str(pv_en),
            "/sys/livedata/site_load_en": str(load_en),
            "/sys/livedata/net_en": str(net_en),
            "/sys/livedata/ess_p": "nan",
        },
        "meters": [
            {
                "sn": "M1p",
                "prodMdlNm": "PVS6M0400p",
                "msmtEps": iso(ts),
                "p3phsumKw": str(pv_kw),
                "netLtea3phsumKwh": str(pv_en),
            },
            {
                "sn": "M1c",
                "prodMdlNm": "PVS6M0400c",
                "msmtEps": iso(ts),
                "p3phsumKw": str(load_kw - pv_kw),
                "netLtea3phsumKwh": str(net_en),
            },
        ],
        "inverters": [
            {
                "sn": sn,
                "prodMdlNm": "AC_Module_Type_H",
                "msmtEps": iso(ts),
                "p3phsumKw": str(kw),
                "ltea3phsumKwh": str(life),
            }
            for sn, (kw, life) in (panels or {}).items()
        ],
    }


def write_meter_days(conn, first_day=LEDGER_DAY, days=((12.0, 10.0),)):
    """Continuous 5-minute meter counters from ``first_day``.

    ``days`` lists (solar kWh, exported kWh) made at noon each day; 2 kWh are bought at 6 PM.
    The default is the billing ledger day: 10 kWh exported (of 12 made).
    """
    start = midnight(first_day, LA)
    solar = imported = exported = 0.0
    for step in range(len(days) * 24 * 12 + 1):
        ts = start + step * 300
        if step:
            day, minute = divmod((step - 1) * 5, 24 * 60)
            made, sent = days[day]
            if minute // 60 == 12:
                solar += made / 12
                exported += sent / 12
            if minute // 60 == 18:
                imported += 2.0 / 12
        for sn, role, values in (
            ("Mp", "production", (None, None, 1000.0 + solar)),
            ("Mc", "consumption", (500.0 + imported, 300.0 + exported, None)),
        ):
            conn.execute(
                "INSERT INTO meter_readings (sn, msmt, role, p_kw, pos_kwh, neg_kwh, net_kwh)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sn, ts, role, 0.0, *values),
            )
    conn.commit()


class DatabaseTestCase(unittest.TestCase):
    """A fresh database for each test, filled through the real storage path."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = store.connect(Path(tmp.name) / "t.db")
        self.addCleanup(self.conn.close)

    def poll(self, ts, **kwargs):
        store.record_poll(self.conn, ts, "h", readings(ts, **kwargs))


def run_page_checks(test: unittest.TestCase, script: str) -> None:
    """Run ``tests/js/<script>`` with macOS JavaScriptCore (``jsc -m``), in Los Angeles time.

    The script imports the page's own DOM-free modules, prints ``ok`` when every check passes,
    and otherwise prints what failed and throws. Decorate the test case with ``needs_jsc``.
    """
    done = subprocess.run(
        [str(JSC), "-m", str(JS_CHECKS / script)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "TZ": "America/Los_Angeles"},
    )
    test.assertEqual(done.returncode, 0, done.stdout + done.stderr)
    test.assertEqual(done.stdout.strip(), "ok")
