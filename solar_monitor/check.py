"""The connection test: find the PVS, log in, and show its live, meter and panel readings.

``python3 -m solar_monitor.check`` prints it (``--mock`` for a practice run). The dashboard's
Troubleshoot window gets the same test from ``diagnose``, with what the logger recorded.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import ExitStack, closing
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
    build_supported,
    livedata_time,
    mask_serial,
    meter_role,
    parse_build,
    parse_msmt,
    serial_matches,
    split_host,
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
    """Collects the results of the test, and prints them as they come when ``echo`` is on.

    ``steps`` has them for the dashboard: each is ``{"title", "items"}``, with items like
    ``{"kind": "ok" | "warn" | "fail" | "note" | "help", "text"}``.
    """

    def __init__(self, echo: bool = True):
        self.echo = echo
        self.failures = 0
        self.warnings = 0
        self.steps: list[dict] = []
        self._numbered = 0

    def say(self, text: str) -> None:
        """Print a line that the dashboard does not get."""
        if self.echo:
            print(text)

    def _add(self, item: dict) -> None:
        """Keep an item. One from before the first step, about a bad setting, gets a step of its own."""
        if not self.steps:
            self.steps.append({"title": SETTINGS_STEP, "items": []})
        self.steps[-1]["items"].append(item)

    def step(self, title: str) -> None:
        """Start the next numbered step."""
        self._numbered += 1
        self.steps.append({"title": title, "items": []})
        self.say(f"\n[{self._numbered}] {title}")

    def ok(self, text: str) -> None:
        self._add({"kind": "ok", "text": text})
        self.say(f"    OK    {text}")

    def warn(self, text: str) -> None:
        self.warnings += 1
        self._add({"kind": "warn", "text": text})
        self.say(f"    WARN  {text}")

    def fail(self, text: str) -> None:
        self.failures += 1
        self._add({"kind": "fail", "text": text})
        self.say(f"    FAIL  {text}")

    def info(self, text: str = "") -> None:
        if text:
            self._add({"kind": "note", "text": text})
        self.say(f"          {text}" if text else "")

    def reading(self, label: str, value: str, width: int = 13, indent: str = "") -> None:
        """A value with its label, in a column. The dashboard gets ``SOLAR`` as ``Solar``."""
        shown = label.capitalize() if label.isupper() else label
        self._add({"kind": "reading", "label": shown, "value": value})
        self.say(f"          {indent}{label:<{width}}{value}")

    def help(self, text: str) -> None:
        """How to fix the problem just reported. ``text`` is laid out for the terminal."""
        self._add({"kind": "help", "text": " ".join(text.split())})
        self.say(text)

    def panels(self, rows: list[dict], total_w: float, lines: list[str]) -> None:
        """The panels: ``rows`` for the dashboard, and ``lines`` as the table to print."""
        self._add({"kind": "panels", "rows": rows, "total_w": total_w})
        for line in lines:
            self.say(f"          {line}" if line else "")


def fmt_kw(value: float | None) -> str:
    """``6.86 kW``."""
    return "n/a" if value is None else f"{fmt_precise(value)} kW"


def fmt_kwh(value: float | None) -> str:
    """``12,345.68 kWh``."""
    return "n/a" if value is None else f"{fmt_precise(value)} kWh"


def fmt_watts(watts: float | None) -> str:
    """``312 W``."""
    return "n/a" if watts is None else f"{fmt_precise(watts, SHOWN_WATT_DECIMALS)} W"


def fmt_age(seconds: float) -> str:
    """How long ago something happened: ``3 min ago``."""
    if seconds < 0:
        return "in the future (PVS clock is ahead)"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} hours ago"
    return f"{seconds / 86400:.0f} days ago"


def local_time(iso_utc: str | None) -> str:
    """An ``msmtEps`` time in this computer's time zone, or as it is if it can't be read."""
    if not iso_utc:
        return "n/a"
    ts = parse_msmt(iso_utc)
    if ts is None:
        return iso_utc
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def grid_phrase(net_kw: float | None) -> str:
    """Grid power in words: a positive number and its direction."""
    if net_kw is None:
        return "n/a"
    if round(net_kw, SHOWN_DECIMALS) == 0:
        return f"{fmt_kw(0.0)} (not buying or sending)"
    direction = "buying from the grid" if net_kw > 0 else "sending to the grid"
    return f"{fmt_kw(abs(net_kw))} {direction}"


def run_checks(host: str | None, serial: str | None, report: Report, mac: str | None) -> dict:
    """Run every step until one fails. Returns the readings so far. Without ``host`` it scans the network."""
    host, serial = (host or "").strip(), (serial or "").strip().upper()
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


def _locate(host: str, serial: str, report: Report) -> str | None:
    """The PVS's address: ``host``, or that of a PVS on the network with this serial."""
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


def _open_client(host: str, serial: str, report: Report) -> PVSClient | None:
    """A client for ``host``, if its HTTPS port answers."""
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
    """What the device says it is, without a password."""
    report.step("Identifying it (no password sent)")
    try:
        return client.public_info()
    except PVSHTTPError as exc:
        report.fail(IDENTITY_HTTP_HELP.get(exc.status) or f"It answered, but not like a PVS: {exc}")
    except PVSError as exc:
        report.fail(f"It answered, but not like a PVS: {exc}")
    return None


def _accept_identity(info: dict[str, str], host: str, serial: str, report: Report) -> bool:
    """Whether it is a PVS with the local API and the configured serial."""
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
    """Show the PVS's MAC address, for ``PVS_MAC``, if this computer knows it."""
    found = discover.arp_table().get(split_host(host)[0])
    if not found:
        return
    if mac and found != mac:
        report.warn(f"This PVS's MAC address is {found}, not PVS_MAC {mac}. Update PVS_MAC in .env.")
    else:
        report.ok(f"MAC address {found}" + ("" if mac else " (put it in PVS_MAC in .env)"))


def _log_in(client: PVSClient, report: Report) -> bool:
    """Log in, and prove that the session works."""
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
    newest = max(i.get("msmtEps", "") for i in inverters)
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
    """Run the connection test for the dashboard: nothing is printed or saved.

    With ``practice`` it tests the practice PVS. ``finished`` is whether every step ran. ``logger``
    is the running logger, or None.
    """
    started = time.monotonic()
    report = Report(echo=False)
    with ExitStack() as stack:
        host, serial, mac = settings.host, settings.serial, settings.mac
        if practice:
            from .dev.mockpvs import MockPVS

            mock = stack.enter_context(MockPVS())
            host, serial, mac = mock.address, mock.state.serial, None
        try:
            readings = run_checks(host, serial, report, mac)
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
    """What the logger is doing (None: it is not running), and what its database says about polls."""
    status = {
        "running": logger is not None,
        "address": logger.host if logger else None,
        "failures_in_a_row": logger.failures if logger else 0,
        "polls": None,
        "home_below_zero": None,
    }
    if db_path.exists():
        try:
            read_only = f"{db_path.resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(read_only, uri=True, timeout=10)) as conn:
                status["polls"] = store.poll_status(conn)
                status["home_below_zero"] = _home_below_zero(conn, now)
        except sqlite3.Error as exc:
            status["error"] = f"Could not read the database: {exc}"
    return status


def _home_below_zero(conn: sqlite3.Connection, now: int) -> dict | None:
    """The readings of home usage below zero in the past ``HOME_ALERT_DAYS`` days, if any."""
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
    """Write readings to a new folder in ``captures/``, fit to share.

    The PVS's serial is masked, and the others become ``inverter-1`` or ``meter-2c``.
    """
    readings = copy.deepcopy(readings)
    for section in ("identity", "gateway"):
        values = readings.get(section, {})
        if values.get("/sys/info/serialnum"):
            values["/sys/info/serialnum"] = mask_serial(values["/sys/info/serialnum"])
    for number, inverter in enumerate(readings.get("inverters", []), 1):
        if inverter.get("sn"):
            inverter["sn"] = f"inverter-{number}"
    for number, meter in enumerate(readings.get("meters", []), 1):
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
    report.say("Solar connection test")
    with ExitStack() as stack:
        host = args.host or settings.host
        serial = args.serial or settings.serial
        mac = settings.mac
        if practice:
            from .dev.mockpvs import MockPVS

            mock = stack.enter_context(MockPVS())
            if args.mock_night:
                mock.state.night = True
                mock.state.inverters_frozen_at = int(datetime.now(UTC).timestamp()) - PRACTICE_NIGHT_SECONDS
            host, serial, mac = mock.address, mock.state.serial, None
            report.say("(practice mode: talking to a fake PVS built from real sample data)")
        try:
            readings = run_checks(host, serial, report, mac)
        except KeyboardInterrupt:
            report.say("\nStopped.")
            return 130

    if readings and not args.no_save and not practice:
        try:
            path = save_readings(readings)
            report.say(f"\nSaved the raw readings to {path.relative_to(PROJECT_ROOT)}")
        except OSError as exc:
            report.say(f"\nThe raw readings could not be saved: {exc}")
    if report.failures:
        report.say(f"\nRESULT: {report.failures} problem(s) found. See FAIL lines above.")
        return 1
    suffix = f" with {report.warnings} warning(s)" if report.warnings else ""
    report.say(f"\nRESULT: connection test passed{suffix}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
