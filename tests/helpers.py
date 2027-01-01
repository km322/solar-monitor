"""What several test modules share."""

import base64
import os
import socket
import stat
import subprocess
import tempfile
import unittest
import zlib
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from solar_monitor import store
from solar_monitor.config import SIGN_INS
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
    "PGE_ACCOUNT",
    "GMAIL_ADDRESS",
    *SIGN_INS,
)

NEM_HEADER = """www.pge.com/MyEnergy Account No: 0000000000-0 Statement Date: 06/15/2026
Rate Schedule: Time-of-Use (Peak Pricing 4 - 9 p.m. Every Day)
"""
BILL_PAGES = [
    """www.pge.com/MyEnergy Important Messages Ask us about Medical Baseline, CARE and FERA.
Your NEM balance will be reconciled on your annual True-Up statement (04/2027) and other charges may apply.
YTD State Mandated Non-Bypassable Charges $8.25
Total Electric Minimum Delivery Charges -3.75
Your Enrolled Programs . Net Energy Metering (NEM2)""",
    NEM_HEADER
    + """Net Usage (kWh) Estimated NEM Charges Before Taxes Estimated Total NEM Charges
05/13/2026 100 -900 -800 -$700.25 -$700.50
06/12/2026 200 -900 -700 -534.25 -534.40
TOTAL 300 -1,800 -1,500 -$1,234.50 -$1,234.90
YTD NEM Charges Before Taxes -$1,234.50
YTD State Mandated Non-Bypassable Charges 8.25
Total Electric Minimum Delivery Charges -3.75
Bill Period End Date 05/13/2026 $3.75 $4.00 TOTAL $3.75 $4.00""",
    NEM_HEADER
    + """Enrolled Programs: Net Energy Metering (NEM2) 05/14/2026 to 06/12/2026
Base Services Charge 30 days @ $0.79343 $23.80
Baseline Territory T Heat Source H - Electric Serial H
As a customer who receives electricity directly from PG&E, a portion of your electric charges is a fee.""",
    """www.pge.com/MyEnergy Details of Gas Charges Rate Schedule: G1 T Residential Service
Baseline Territory P Heat Source B - Gas""",
    "",
]
"""A made-up PG&E bill, with the labels of a real one."""


def make_pdf(*pages: str) -> bytes:
    """A PDF made like PG&E's bills: each character is drawn alone, with a code that its font explains."""
    shift = 22
    characters = sorted(set("".join(pages)) - {"\n"})
    font_map = "\n".join(f"<{ord(each) - shift:04X}> <{ord(each):04X}>" for each in characters)
    escapes = {"\n": r"\n", "\r": r"\r", "\f": r"\f", "(": r"\(", ")": r"\)", "\\": r"\\"}

    def stream(text: str) -> str:
        packed = base64.a85encode(zlib.compress(text.encode("latin-1")), adobe=True).decode()
        return f"<</Filter[/ASCII85Decode /FlateDecode]>>stream\n{packed.removeprefix('<~')}\nendstream"

    def line(text: str) -> str:
        codes = (chr(ord(each) - shift) for each in text)
        return " 5 0 Td ".join(rf"(\000{escapes.get(code, code)}) Tj" for code in codes)

    def drawing(page: str) -> str:
        return f"BT /F1 9 Tf 0 700 Td {' 0 -12 Td '.join(map(line, page.splitlines()))} ET"

    objects = ["<</BaseFont/Arial/ToUnicode 2 0 R/Type/Font>>", stream(font_map), "<</Font<</F1 1 0 R>>>>"]
    for page in pages:
        contents = f"/Contents {len(objects) + 2} 0 R" if page else ""
        objects += [f"<<{contents}/Resources 3 0 R/Type/Page>>", stream(drawing(page))]
    body = "\n".join(f"{number} 0 obj\n{each}\nendobj" for number, each in enumerate(objects, 1))
    return f"%PDF-1.7\n{body}\n%%EOF\n".encode("latin-1")


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_ts(y: int, m: int, d: int, h: int = 0, minute: int = 0) -> int:
    """Unix time of a moment in Los Angeles."""
    return int(datetime(y, m, d, h, minute, tzinfo=LA).timestamp())


class Clock:
    """A clock that tells ``now``."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self):
        return self.now


def private_to_this_user(path: Path) -> bool:
    """Whether only this user can read the file; always True on Windows, which has no file modes."""
    return os.name == "nt" or stat.S_IMODE(path.stat().st_mode) == 0o600


def closed_port() -> int:
    """A local port with nothing listening on it."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def clean_environment():
    """Hide this computer's own settings meanwhile."""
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
    """Readings as the client returns them. ``panels`` is ``{serial: (kW, lifetime kWh)}``."""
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
    """Store 5-minute meter readings from ``first_day`` on.

    ``days`` has each day's (solar kWh, exported kWh), made from noon to 1 PM; from 6 to 7 PM
    2 kWh are bought.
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
    """A new database for each test."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = store.connect(Path(tmp.name) / "t.db")
        self.addCleanup(self.conn.close)

    def poll(self, ts, **kwargs):
        store.record_poll(self.conn, ts, "h", readings(ts, **kwargs))


def run_page_checks(test: unittest.TestCase, script: str) -> None:
    """Run ``tests/js/<script>`` with macOS's JavaScriptCore, in Los Angeles time.

    It prints ``ok`` when every check passes. Decorate the test case with ``needs_jsc``.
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
