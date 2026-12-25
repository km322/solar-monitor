"""Connection test: find the PVS, log in, and print live, meter and per-panel readings.

Usage::

    python3 -m solar_monitor.check                 # uses .env, scans if no PVS_HOST
    python3 -m solar_monitor.check --host 192.168.1.50
    python3 -m solar_monitor.check --mock          # practice run against a fake PVS

The dashboard's Troubleshoot window runs the same test through ``diagnose``, which prints
nothing and returns the results, plus what the logger last recorded (including home usage
stored below zero this past week), for the page to show.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from . import discover, store, system
from .api.common import PRODUCING_KW, SHOWN_DECIMALS, SHOWN_WATT_DECIMALS, fmt_precise, precise, precise_watts
from .api.home_view import HOME_ALERT_DAYS
from .config import DEFAULT_CONFIG, PROJECT_ROOT, SETTINGS_ERRORS, Settings, load_settings
from .pvs import (
    MIN_BUILD,
    PASSWORD_LENGTH,
    PVSAuthError,
    PVSClient,
    PVSError,
    PVSHTTPError,
    _split_host,
    build_supported,
    livedata_time,
    mask_serial,
    meter_role,
    parse_build,
    parse_msmt,
    serial_matches,
    to_float,
)

CAPTURES_DIR = PROJECT_ROOT / "captures"
SETTINGS_STEP = "Checking the settings"
SERVICE_TIPS = (
    system.background_tip(),
    "If the PVS has been unreachable for a day or more, switch its breaker off for 30 seconds and "
    "back on, then wait 15 minutes and run this again.",
    f"{system.log_name()} on the computer that runs the dashboard has the details of every failed reading.",
)
BALANCE_TOLERANCE_KW = 0.05
STALE_SECONDS = 15 * 60
PRACTICE_NIGHT_SECONDS = 4 * 3600
METER_SUFFIX = {"production": "p", "consumption": "c"}
HOME_BELOW_ZERO_EXPLANATION = (
    "A home can't use less than nothing, so a sensor is reading wrong. This usually means a "
    "current sensor on the PVS is reading backwards, often while something big like the car "
    "charger runs. The Home and Grid numbers are off while it happens; PG&E's own meter and "
    "your bill are not affected."
)

GUEST_NETWORK_HELP = """\
    This computer cannot reach the PVS. The most common cause is that the PVS
    is on the router's GUEST network: most routers keep guest devices walled
    off from the main network (and from each other). To fix it, move the PVS to
    the main Wi-Fi in the SunStrong Connect app: Profile > Wi-Fi Settings (stand
    near the PVS; it only joins 2.4 GHz, so turn on your router's 2.4 GHz or
    "legacy devices" option if it cannot find the network). Then run this test
    again."""

log = logging.getLogger("solar_monitor.check")
FIRMWARE_NEEDED = " / ".join(f"{model} build {build}" for model, build in MIN_BUILD.items())
IDENTITY_HTTP_HELP = {
    403: (
        "The PVS refused the request (HTTP 403). This usually means old firmware: the local "
        f"API needs {FIRMWARE_NEEDED}. Update it from the SunStrong Connect app."
    ),
    500: (
        "The PVS answered with an internal error (HTTP 500). Its data service may be stuck; "
        "try again in 10 minutes, and if it persists, power-cycle the PVS breaker."
    ),
}


class Report:
    """Collects step results, printing them in a readable form as they come when ``echo`` is on.

    ``steps`` keeps them for the dashboard: each step is ``{"title", "items"}``, and an item is
    ``{"kind": "ok" | "warn" | "fail" | "note" | "help", "text"}``, a reading
    ``{"kind": "reading", "label", "value"}`` or the panel list ``{"kind": "panels", "rows", "total_w"}``.
    """

    def __init__(self, echo: bool = True):
        self.echo = echo
        self.failures = 0
        self.warnings = 0
        self.steps: list[dict] = []
        self._numbered = 0

    def _print(self, text: str) -> None:
        if self.echo:
            print(text)

    def _add(self, item: dict) -> None:
        """Record an item under the current step; one that comes before any step (a setting the test
        refuses before it starts) goes under a step of its own that the command line does not print."""
        if not self.steps:
            self.steps.append({"title": SETTINGS_STEP, "items": []})
        self.steps[-1]["items"].append(item)

    def step(self, title: str) -> None:
        """Start the next numbered step."""
        self._numbered += 1
        self.steps.append({"title": title, "items": []})
        self._print(f"\n[{self._numbered}] {title}")

    def ok(self, text: str) -> None:
        self._add({"kind": "ok", "text": text})
        self._print(f"    OK    {text}")

    def warn(self, text: str) -> None:
        self.warnings += 1
        self._add({"kind": "warn", "text": text})
        self._print(f"    WARN  {text}")

    def fail(self, text: str) -> None:
        self.failures += 1
        self._add({"kind": "fail", "text": text})
        self._print(f"    FAIL  {text}")

    def info(self, text: str = "") -> None:
        if text:
            self._add({"kind": "note", "text": text})
        self._print(f"          {text}" if text else "")

    def reading(self, label: str, value: str, width: int = 13, indent: str = "") -> None:
        """A labelled value printed in a column. The dashboard shows an all-caps label as ``Solar``."""
        shown = label.capitalize() if label.isupper() else label
        self._add({"kind": "reading", "label": shown, "value": value})
        self._print(f"          {indent}{label:<{width}}{value}")

    def help(self, text: str) -> None:
        """Advice on fixing the problem just reported, printed as the indented block it is written as."""
        self._add({"kind": "help", "text": " ".join(text.split())})
        self._print(text)

    def panels(self, rows: list[dict], total_w: float, lines: list[str]) -> None:
        """The panel list: ``lines`` is its printed table, ``rows`` the same panels for the dashboard."""
        self._add({"kind": "panels", "rows": rows, "total_w": total_w})
        for line in lines:
            self._print(f"          {line}" if line else "")

    def block(self, text: str) -> None:
        """A line of the command's own output (heading, practice note, result), printed only."""
        self._print(text)


def fmt_kw(value: float | None) -> str:
    """``6.86 kW``: two decimal places (see ``api.common.SHOWN_DECIMALS``)."""
    return "n/a" if value is None else f"{fmt_precise(value)} kW"


def fmt_kwh(value: float | None) -> str:
    """``12,345.68 kWh``: two decimal places."""
    return "n/a" if value is None else f"{fmt_precise(value)} kWh"


def fmt_watts(watts: float | None) -> str:
    """``312 W``: whole watts."""
    return "n/a" if watts is None else f"{fmt_precise(watts, SHOWN_WATT_DECIMALS)} W"


def fmt_age(seconds: float) -> str:
    """Describe how long ago something happened, e.g. ``3 min ago`` or ``3 days ago``."""
    if seconds < 0:
        return "in the future (PVS clock is ahead)"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} hours ago"
    return f"{seconds / 86400:.0f} days ago"


def local_time(iso_utc: str | None) -> str:
    """Convert a PVS ``msmtEps`` UTC timestamp to this computer's local time."""
    if not iso_utc:
        return "n/a"
    ts = parse_msmt(iso_utc)
    if ts is None:
        return iso_utc
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def grid_phrase(net_kw: float | None) -> str:
    """Describe grid flow the way the app does: a positive number plus a direction."""
    if net_kw is None:
        return "n/a"
    if round(net_kw, SHOWN_DECIMALS) == 0:
        return f"{fmt_kw(0.0)} (not buying or sending)"
    direction = "buying from the grid" if net_kw > 0 else "sending to the grid"
    return f"{fmt_kw(abs(net_kw))} {direction}"


def run_checks(host: str, serial: str | None, report: Report, mac: str | None) -> dict:
    """Run every check, printing results. Returns the raw readings collected.

    ``host`` may be empty (scan the network). ``serial`` is already stripped and
    upper-cased, or None. ``mac`` is ``PVS_MAC``, or None.
    """
    readings: dict = {}
    if serial and len(serial) < PASSWORD_LENGTH:
        report.fail("The serial must be the full PVS serial or at least its last 5 characters.")
        return readings
    if mac:
        try:
            mac = discover.normalize_mac(mac)
        except ValueError as exc:
            report.fail(f"PVS_MAC in .env: {exc}")
            return readings
    host = _locate(host, serial, report)
    if not host:
        return readings
    client = _open_client(host, serial, report)
    if client is None:
        return readings
    info = _read_identity(client, report)
    if info is None:
        return readings
    readings["identity"] = info
    if not _accept_identity(info, host, serial, report):
        return readings
    _show_mac(host, mac, report)
    if not _log_in(client, report):
        return readings
    try:
        readings.update(client.read_all())
    except PVSError as exc:
        report.fail(f"Reading data failed: {exc}")
        return readings

    show_live(readings["livedata"], report)
    show_meters(readings["meters"], report)
    show_panels(readings["inverters"], readings["livedata"], report)
    return readings


def _locate(host: str, serial: str | None, report: Report) -> str | None:
    """Step 1: use the configured address, or scan the network for a PVS with this serial."""
    report.step("Finding the PVS")
    if host:
        report.ok(f"Using address {host}")
        return host
    if discover.on_container_network():
        report.fail(discover.CONTAINER_HELP)
        return None
    network = discover.local_network()
    if network is None:
        report.fail("This computer is not on a network.")
        return None
    report.info(f"No address configured; scanning {network} (takes about 15 seconds)...")
    found = discover.find_pvs(serial, network)
    matching = [address for address, _, ok in found if ok]
    if not matching:
        if found:
            serials = ", ".join(
                f"{address} (serial {mask_serial(info.get('/sys/info/serialnum', ''))})"
                for address, info, _ in found
            )
            report.fail(f"Found a PVS, but its serial does not match the configured serial: {serials}.")
            report.info("Check PVS_SERIAL in .env against the label on the PVS.")
        else:
            report.fail("No PVS found on this network.")
            report.help(GUEST_NETWORK_HELP)
        return None
    report.ok(f"Found a PVS at {matching[0]}")
    if len(matching) > 1:
        report.warn("More than one matching PVS found: " + ", ".join(matching))
    return matching[0]


def _open_client(host: str, serial: str | None, report: Report) -> PVSClient | None:
    """Step 2: check that the address answers on the HTTPS port."""
    try:
        client = PVSClient(host, serial)
    except ValueError as exc:
        report.fail(f"{exc}. Use an address like 192.168.1.50.")
        return None

    report.step("Reaching it")
    if not client.tcp_reachable():
        report.fail(f"No answer from {host}.")
        if not discover.on_container_network():
            report.info(f"This computer's address is {discover.local_ipv4() or 'unknown'}.")
        report.help(GUEST_NETWORK_HELP)
        return None
    report.ok(f"{host} answers on the secure (HTTPS) port")
    return client


def _read_identity(client: PVSClient, report: Report) -> dict[str, str] | None:
    """Step 3, first half: read the identity the PVS serves without a password."""
    report.step("Identifying it (no password sent)")
    try:
        return client.public_info()
    except PVSHTTPError as exc:
        report.fail(IDENTITY_HTTP_HELP.get(exc.status) or f"It answered, but not like a PVS: {exc}")
    except PVSError as exc:
        report.fail(f"It answered, but not like a PVS: {exc}")
    return None


def _accept_identity(info: dict[str, str], host: str, serial: str | None, report: Report) -> bool:
    """Step 3, second half: True if it is a supported PVS with the configured serial."""
    model = info.get("/sys/info/model", "")
    reported_serial = info.get("/sys/info/serialnum", "")
    sw_rev = info.get("/sys/info/sw_rev", "")
    build = parse_build(sw_rev)
    if not model.upper().startswith("PVS"):
        report.fail(f"The device at {host} is not a PVS (model {model!r}).")
        return False
    shown_serial = mask_serial(reported_serial) if reported_serial else "?"
    report.ok(f"{model}, serial {shown_serial}, software {sw_rev or '?'}")
    supported = build_supported(model, build)
    if supported is False:
        report.fail(
            f"Firmware build {build} is older than the local API needs "
            f"({FIRMWARE_NEEDED}). Update the PVS from the SunStrong Connect app."
        )
        return False
    if supported is None:
        report.warn(f"Could not confirm the firmware build from {sw_rev!r}; continuing.")
    else:
        report.ok(f"Firmware build {build} supports the local API")
    if not serial:
        report.fail("No serial configured, so the login was not tested. Set PVS_SERIAL in .env.")
        return False
    if not serial_matches(reported_serial, serial):
        report.fail(
            f"This PVS's serial ({mask_serial(reported_serial)}) does not match the configured serial. "
            "Not sending the password to it."
        )
        return False
    return True


def _show_mac(host: str, mac: str | None, report: Report) -> None:
    """Step 3, last part: show the PVS's MAC address (for ``PVS_MAC``), if this computer knows it."""
    found = discover.arp_table().get(_split_host(host)[0])
    if not found:
        return
    if mac and found != mac:
        report.warn(f"This PVS's MAC address is {found}, not PVS_MAC {mac}. Update PVS_MAC in .env.")
    else:
        report.ok(f"MAC address {found}" + ("" if mac else " (put it in PVS_MAC in .env)"))


def _log_in(client: PVSClient, report: Report) -> bool:
    """Step 4: log in and prove the session works."""
    report.step("Logging in")
    try:
        client.login()
        uptime = to_float(client.check_session())
    except PVSAuthError as exc:
        report.fail(f"{exc}. The password is the last 5 characters of the PVS serial.")
        return False
    except PVSError as exc:
        report.fail(f"Login problem: {exc}")
        return False
    hours = f"{uptime / 3600:.1f} hours" if uptime is not None else "unknown"
    report.ok(f"Logged in; PVS has been running for {hours}")
    return True


def show_live(live: dict[str, str], report: Report) -> None:
    report.step("Right now (whole system)")
    if not live:
        report.fail("No live data returned.")
        return
    pv, net, load = (to_float(live.get(f"/sys/livedata/{k}")) for k in ("pv_p", "net_p", "site_load_p"))
    ess = to_float(live.get("/sys/livedata/ess_p"))
    report.reading("SOLAR", fmt_kw(pv))
    report.reading("HOME USAGE", fmt_kw(load))
    report.reading("GRID", grid_phrase(net))
    if ess is not None:
        report.reading("BATTERY", fmt_kw(ess))
    if load is not None and load < store.NEGATIVE_HOME_KW:
        report.warn(f"Home usage reads below zero ({fmt_kw(load)}).")
        report.info(HOME_BELOW_ZERO_EXPLANATION)
    stamp = livedata_time(live.get("/sys/livedata/time"))
    if stamp:
        age = datetime.now(UTC).timestamp() - stamp
        when = datetime.fromtimestamp(stamp, UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        report.reading("Reading time", f"{when} ({fmt_age(age)})")
        if age > STALE_SECONDS:
            report.warn(f"The live reading is {fmt_age(age)}; the PVS may not be updating it.")
    report.info()
    report.info("Lifetime totals:")
    lifetime = {"width": 19, "indent": "  "}
    report.reading("Solar Production", fmt_kwh(to_float(live.get("/sys/livedata/pv_en"))), **lifetime)
    report.reading("Home Consumption", fmt_kwh(to_float(live.get("/sys/livedata/site_load_en"))), **lifetime)
    net_en = to_float(live.get("/sys/livedata/net_en"))
    if net_en is not None:
        label = "Import" if net_en >= 0 else "Export"
        report.reading("Net Grid Usage", f"{fmt_kwh(abs(net_en))} ({label})", **lifetime)
    if None in (pv, net, load):
        report.warn("Some live values are missing, so the energy balance could not be checked.")
        return
    gap = pv + net + (ess or 0.0) - load
    if abs(gap) <= BALANCE_TOLERANCE_KW:
        report.ok("Numbers add up (solar + grid = home usage)")
    else:
        report.warn(f"Solar + grid differs from home usage by {fmt_kw(gap)} (meter setup may be unusual)")


def show_meters(meters: list[dict[str, str]], report: Report) -> None:
    report.step("Meters")
    roles = {meter_role(m): m for m in meters}
    if "production" in roles:
        report.ok(f"Production meter {roles['production'].get('sn', '?')}")
    else:
        report.warn("No production meter found.")
    if "consumption" in roles:
        report.ok(
            f"Consumption meter {roles['consumption'].get('sn', '?')} (home usage and grid can be shown)"
        )
    else:
        report.warn("No consumption meter: the dashboard can show solar only, not home usage or grid.")


def show_panels(inverters: list[dict[str, str]], live: dict[str, str], report: Report) -> None:
    report.step("Panels")
    if not inverters:
        pv = to_float(live.get("/sys/livedata/pv_p"))
        if pv is not None and pv > PRODUCING_KW:
            report.fail("The system is producing but no panels reported. Try again in 5 minutes.")
        else:
            report.warn("No panels reporting. This is normal at night; run again in daylight.")
        return
    newest = max((i.get("msmtEps", "") for i in inverters), default="")
    report.ok(f"{len(inverters)} panels reporting (latest reading {local_time(newest)})")
    newest_ts = parse_msmt(newest)
    if newest_ts is not None:
        age = datetime.now(UTC).timestamp() - newest_ts
        if age > STALE_SECONDS:
            report.warn(
                f"The panel data is from {fmt_age(age)}, so it is not current. This is normal "
                "after sunset; run again in daylight."
            )
    lines = ["", f"{'#':>3}  {'Panel serial':<18}{'Power now':>12}{'Lifetime':>18}{'Temp':>7}  Last report"]
    rows = []
    total_w = 0.0
    for number, inverter in enumerate(inverters, 1):
        watts = to_float(inverter.get("p3phsumKw"))
        watts = None if watts is None else precise_watts(watts * 1000)
        total_w += watts or 0.0
        temp = to_float(inverter.get("tHtsnkDegc"))
        lifetime = to_float(inverter.get("ltea3phsumKwh"))
        lines.append(
            f"{number:>3}  {inverter.get('sn', '?'):<18}"
            f"{fmt_watts(watts):>12}"
            f"{fmt_kwh(lifetime):>18}"
            f"{'n/a' if temp is None else f'{temp:.0f} C':>7}"
            f"  {local_time(inverter.get('msmtEps'))}"
        )
        rows.append(
            {
                "number": number,
                "serial": inverter.get("sn", "?"),
                "watts": watts,
                "lifetime_kwh": lifetime,
                "temp_c": temp,
                "last_report": parse_msmt(inverter.get("msmtEps")),
                "older": inverter.get("msmtEps", "") != newest,
            }
        )
    total_w = precise_watts(total_w)
    lines.append(f"{'':>3}  {'TOTAL POWER':<18}{fmt_watts(total_w):>12}")
    report.panels(rows, total_w, lines)
    stale = [i.get("sn", "?") for i in inverters if i.get("msmtEps", "") != newest]
    if stale:
        report.warn(f"{len(stale)} panel(s) have an older reading than the rest: {', '.join(stale)}")


def diagnose(
    settings: Settings,
    db_path: Path,
    logger=None,
    practice: bool = False,
    clock: Callable[[], float] = time.time,
) -> dict:
    """Run the connection test without printing, for the dashboard's Troubleshoot window.

    It uses the PVS address, serial and MAC address from ``settings`` (with ``practice``, the
    practice PVS instead) and never saves readings. The result has every step (see ``Report``),
    the counts of failures and warnings, whether every step ran (``finished``), ``tips`` when
    something failed, and ``logger``: what the running ``logger`` (None when it is not running)
    and the database ``db_path`` say about polls.
    """
    started = time.monotonic()
    report = Report(echo=False)
    with ExitStack() as stack:
        host, serial, mac = settings.host or "", settings.serial or "", settings.mac
        if practice:
            from .dev.mockpvs import MockPVS

            mock = stack.enter_context(MockPVS())
            host, serial, mac = mock.address, mock.state.serial, None
        try:
            readings = run_checks(host.strip(), serial.strip().upper() or None, report, mac)
        except Exception as exc:
            log.exception("the connection test stopped with an unexpected error")
            report.fail(f"The test stopped with an unexpected error: {exc}")
            readings = {}
    return {
        "ran_at": int(clock()),
        "seconds": round(time.monotonic() - started, 1),
        "practice": practice,
        "failures": report.failures,
        "warnings": report.warnings,
        "finished": "livedata" in readings,
        "steps": report.steps,
        "tips": list(SERVICE_TIPS) if report.failures else [],
        "logger": logger_status(db_path, logger, int(clock())),
    }


def logger_status(db_path: Path, logger, now: int) -> dict:
    """What the logger is doing and has recorded, for the Troubleshoot window.

    Whether it runs, the PVS address it uses, and from the database its newest and newest good
    poll and ``home_below_zero``: None, or the stored home usage readings below zero in the
    ``days`` before ``now`` (``count``, ``lowest_kw``, ``last_ts``) with ``explanation``, the
    plain-English reason, since such readings mean a current sensor reads backwards.
    """
    status = {
        "running": logger is not None,
        "address": None,
        "failures_in_a_row": 0,
        "polls": None,
        "home_below_zero": None,
    }
    if logger is not None:
        status["address"] = logger.host
        status["failures_in_a_row"] = logger.failures
    if db_path.exists():
        try:
            conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
            try:
                status["polls"] = store.poll_status(conn)
                status["home_below_zero"] = _home_below_zero(conn, now)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            status["error"] = f"Could not read the database: {exc}"
    return status


def _home_below_zero(conn: sqlite3.Connection, now: int) -> dict | None:
    """Home usage stored below zero in the past ``HOME_ALERT_DAYS`` days, worded for the dialog."""
    found = store.home_below_zero(conn, now - HOME_ALERT_DAYS * 86400)
    if found is None:
        return None
    return {
        "count": found["count"],
        "lowest_kw": precise(found["lowest"]),
        "last_ts": found["last_ts"],
        "days": HOME_ALERT_DAYS,
        "explanation": HOME_BELOW_ZERO_EXPLANATION,
    }


def save_readings(readings: dict) -> Path:
    """Write readings to ``captures/<timestamp>/``.

    The PVS serial is masked (its last five characters are the password), panel
    and meter serials are replaced with numbered placeholders such as
    ``inverter-1`` and ``meter-2c``, and session ids are never part of the readings.
    """
    readings = copy.deepcopy(readings)
    for section in ("identity", "gateway"):
        values = readings.get(section) or {}
        if values.get("/sys/info/serialnum"):
            values["/sys/info/serialnum"] = mask_serial(values["/sys/info/serialnum"])
    for number, inverter in enumerate(readings.get("inverters") or [], 1):
        if inverter.get("sn"):
            inverter["sn"] = f"inverter-{number}"
    for number, meter in enumerate(readings.get("meters") or [], 1):
        if meter.get("sn"):
            meter["sn"] = f"meter-{number}{METER_SUFFIX.get(meter_role(meter), '')}"
    folder = CAPTURES_DIR / datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "readings.json"
    path.write_text(json.dumps(readings, indent=2, sort_keys=True), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test the connection to the SunPower PVS.")
    parser.add_argument(
        "--host", help="PVS address, e.g. 192.168.1.50 (default: PVS_HOST in .env, else scan)"
    )
    parser.add_argument("--serial", help="PVS serial or its last 5 characters (default: PVS_SERIAL in .env)")
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help="path to config.toml (.env is read from the same folder)",
    )
    parser.add_argument("--mock", action="store_true", help="practice run against a built-in fake PVS")
    parser.add_argument("--mock-night", action="store_true", help="practice run, simulating night")
    parser.add_argument("--no-save", action="store_true", help="do not save readings to captures/")
    args = parser.parse_args(argv)
    system.never_fail_to_print()

    practice = args.mock or args.mock_night
    try:
        settings = load_settings(Path(args.config))
    except SETTINGS_ERRORS as exc:
        print(f"The settings are not valid ({exc}); fix config.toml or .env.")
        return 1
    report = Report()
    report.block("Solar connection test")
    with ExitStack() as stack:
        host, serial = args.host, args.serial
        if practice:
            from .dev.mockpvs import MockPVS

            mock = stack.enter_context(MockPVS())
            if args.mock_night:
                mock.state.night = True
                mock.state.inverters_frozen_at = int(datetime.now(UTC).timestamp()) - PRACTICE_NIGHT_SECONDS
            host, serial = mock.address, mock.state.serial
            report.block("(practice mode: talking to a fake PVS built from real sample data)")
        host = (host or settings.host or "").strip()
        serial = (serial or settings.serial or "").strip().upper() or None
        mac = None if practice else settings.mac
        try:
            readings = run_checks(host, serial, report, mac)
        except KeyboardInterrupt:
            report.block("\nStopped.")
            return 130

    if readings and not args.no_save and not practice:
        try:
            path = save_readings(readings)
            report.block(f"\nSaved the raw readings to {path.relative_to(PROJECT_ROOT)}")
        except OSError as exc:
            report.block(f"\nThe raw readings could not be saved: {exc}")
    if report.failures:
        report.block(f"\nRESULT: {report.failures} problem(s) found. See FAIL lines above.")
        return 1
    suffix = f" with {report.warnings} warning(s)" if report.warnings else ""
    report.block(f"\nRESULT: connection test passed{suffix}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
