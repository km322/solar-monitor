"""Run the logger and the dashboard together, as the background service does.

    python3 -m solar_monitor.run            # real PVS from .env
    python3 -m solar_monitor.run --demo     # dashboard on simulated data, no PVS needed
    python3 -m solar_monitor.run --mock     # logger + dashboard against the practice PVS
    python3 -m solar_monitor.run --trial    # test this version with the settings and the data, and exit
    python3 -m solar_monitor.run --version  # print the version and exit

Live numbers need the logger, so the demo and ``--no-logger`` have none.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import http.client
import logging
import logging.handlers
import signal
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack, closing
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import __version__, auth, billing, check, discover, pge, store, system, update, web
from .alerts import CHECK_SECONDS, OutageAlerts
from .config import DEFAULT_CONFIG, SETTINGS_ERRORS, Settings, load_settings, resolve_timezone
from .energy import add_months
from .live import LiveFeed
from .logger import Logger
from .pge_sync import PgeSync
from .settings_page import SettingsPage

log = logging.getLogger("solar_monitor")

STOP_SIGNALS = ("SIGTERM", "SIGINT", "SIGBREAK")
PORT_RETRY_SECONDS = 10
WATCHDOG_SECONDS = 60
WATCHDOG_GRACE_SECONDS = 120
DEMO_DAYS = 60
TRIAL_PAGES = ("/", "/api/session", "/api/now", "/api/panels", "/api/history?range=month", "/api/timelapse")
PGE_FIRST_CHECK_SECONDS = 60
PGE_CHECK_SECONDS = 15 * 60


def dashboard_url(port: int, hostname: str | None) -> str:
    """The dashboard's address by name: ``hostname`` (``SOLAR_HOSTNAME``) or this computer's own.

    It is "" for a container on Docker's own network without ``hostname``: its own name is a random ID.
    """
    if not hostname and discover.on_container_network():
        return ""
    name = (hostname or system.host_name()).split(".")[0]
    return f"http://{name}.local:{port}"


def dashboard_urls(port: int, home_url: str) -> list[str]:
    """The dashboard's addresses on the home network: ``home_url`` if there is one, then by IP address."""
    ip = None if discover.on_container_network() else discover.local_ipv4()
    return [url for url in (home_url, f"http://{ip}:{port}" if ip else "") if url]


def _configure_logging(log_file: str | None) -> None:
    """Log to stderr, or to a rotating file (5 MB, 3 kept) when ``log_file`` is given."""
    handler: logging.Handler = logging.StreamHandler()
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=[handler]
    )


def _dashboard_port(requested: int | None, configured: int) -> int:
    """The ``--port`` value, else the configured one; ValueError if it cannot be a port."""
    port = requested or configured
    if not 0 < port < 65536:
        raise ValueError(f"dashboard port {port} is not between 1 and 65535")
    return port


def _select_mode(
    args: argparse.Namespace, settings: Settings, tz: ZoneInfo, stack: ExitStack
) -> tuple[Settings, Path, bool]:
    """Prepare the demo data or the practice PVS, which stops with ``stack``.

    Returns the settings to use, the database path and whether to run the logger.
    """
    if args.demo:
        from .dev import simulate

        db_path = settings.data_dir / "demo.db"
        log.info("creating demo data in %s", db_path)
        simulate.generate(db_path, days=DEMO_DAYS, tz_name=str(tz))
        simulate.draw_roof(db_path)
        return settings, db_path, False
    db_path = settings.data_dir / ("mock.db" if args.mock else "solar.db")
    if args.mock:
        from .dev.mockpvs import MockPVS

        pvs = stack.enter_context(MockPVS())
        settings = dataclasses.replace(settings, host=pvs.address, serial=pvs.state.serial, mac=None)
    return settings, db_path, not args.no_logger


def _household(settings: Settings, demo: bool) -> billing.Household | None:
    """The bill details for money estimates; the demo makes them up if there are none."""
    if settings.billing:
        return billing.Household.from_config(settings.billing)
    if demo:
        today = date.today()
        seed = {
            "period_end": today - timedelta(days=DEMO_DAYS + 1),
            "ytd_nem_before_taxes": -150.0,
            "ytd_nbc": 20.0,
            "ytd_net_kwh": -800.0,
        }
        return billing.Household(true_up_month=f"{add_months(today, 6):%Y-%m}", seed=seed)
    return None


def _pge(settings: Settings, args: argparse.Namespace, db_path: Path, tz: ZoneInfo) -> PgeSync | None:
    """The PG&E check, or None without a pge.com sign-in. Only the real service also pulls every day.

    The demo always has one, with a pretend PG&E.
    """
    if args.demo:
        log.info("PG&E check is on (demo: a pretend PG&E, sign-in code %s)", pge.DEMO_CODE)
        return PgeSync(db_path, tz, lambda: pge.DemoClient(db_path, tz))
    if not settings.pge_login:
        return None
    problem = pge.opower_problem()
    log.info("PG&E check is on")
    if problem:
        log.warning("PG&E check: %s", problem)
    return PgeSync(
        db_path,
        tz,
        lambda: pge.OpowerClient(*settings.pge_login, settings.pge_account),
        auto=not args.mock,
        problem=problem,
    )


def _is_service(args: argparse.Namespace) -> bool:
    """Whether this is the service itself: only that one updates, emails and changes settings."""
    return not (args.demo or args.mock or args.trial or args.no_logger)


def _updater(args: argparse.Namespace, db_path: Path) -> update.Updater | None:
    """The update button, or None where it can't work."""
    if not _is_service(args):
        return None
    copy = update.this_copy(db_path.parent)
    return update.Updater(copy, db_path, Path(args.config)) if copy else None


def _alerts(
    settings: Settings, args: argparse.Namespace, db_path: Path, tz: ZoneInfo, home_url: str
) -> OutageAlerts | None:
    """The emails about outages, or None without a Gmail address and app password."""
    if not settings.gmail_login or not _is_service(args):
        return None
    log.info("email alerts are on")
    return OutageAlerts(db_path, settings.gmail_login, tz, settings.site_name, home_url)


def _settings_page(
    args: argparse.Namespace, db_path: Path, alerts: OutageAlerts | None, updater: update.Updater | None
) -> SettingsPage | None:
    """The Settings screen. It only shows them in a container, whose ``.env`` is a copy."""
    if not _is_service(args):
        return None
    config = Path(args.config).absolute()

    def check_start() -> None:
        """Raise what would stop the app from starting with the settings as they are now."""
        settings = load_settings(config)
        resolve_timezone(settings.timezone)
        _dashboard_port(args.port, settings.web_port)
        Logger(settings, db_path)

    return SettingsPage(
        config.with_name(".env"),
        update.can_restart() and not system.in_container(),
        alerts,
        busy=updater.busy if updater is not None else lambda: False,
        check_start=check_start,
    )


def _trial(open_server: Callable[[], web.DashboardServer]) -> int:
    """Whether this version can show the data: the exit code for the version that wants to update to it."""
    server = open_server()
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    try:
        with closing(http.client.HTTPConnection(*server.server_address)) as client:
            for page in TRIAL_PAGES:
                client.request("GET", page)
                answer = client.getresponse()
                answer.read()
                if answer.status != 200:
                    log.error("%s answers %s", page, answer.status)
                    return 1
    finally:
        server.shutdown()
        server.server_close()
    return 0


class _Supervisor:
    """Runs the dashboard on the main thread, and the logger, the alerts and the daily PG&E pull on others.

    A stop signal ends everything with exit code 0. When the logger stops by itself or a poll hangs, the
    exit code is 1, so that the system's service manager starts everything again. ``clock`` tells how long
    ago a poll started, so it must stand still while the computer sleeps.
    """

    def __init__(
        self,
        logger: Logger | None,
        clock: Callable[[], float] = system.awake_time,
        pge: PgeSync | None = None,
        home_url: str = "",
        updater: update.Updater | None = None,
        alerts: OutageAlerts | None = None,
        settings_page: SettingsPage | None = None,
    ):
        self.logger = logger
        self.clock = clock
        self.pge = pge
        self.home_url = home_url
        self.updater = updater
        self.alerts = alerts
        self.settings_page = settings_page
        self.stop = threading.Event()
        self.server: web.DashboardServer | None = None
        self.exit_code = 0

    def shutdown(self, *_) -> None:
        """Stop everything, from a signal handler or any thread.

        ``server.shutdown`` waits until ``serve_forever`` ends, so on the thread that serves it would hang.
        """
        self.stop.set()
        if self.logger:
            self.logger.stop()
        if self.server is not None:
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def run(self, open_server: Callable[[], web.DashboardServer], port: int) -> int:
        """Serve until stopped, retrying while the port or database can't be used. Returns the exit code."""
        for name in STOP_SIGNALS:
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), self.shutdown)
        if self.logger:
            threading.Thread(target=self._run_logger, name="logger", daemon=True).start()
            threading.Thread(target=self._watch_logger, name="watchdog", daemon=True).start()
        if self.pge is not None and self.pge.auto:
            threading.Thread(target=self._pull_pge_daily, name="pge-daily", daemon=True).start()
        if self.alerts is not None:
            threading.Thread(target=self._watch_outages, name="alerts", daemon=True).start()
        if self.settings_page is not None:
            self.settings_page.stop_app = self.shutdown
        if self.updater is not None:
            self.updater.stop_app = self.shutdown
            proof = (self.stop, lambda: self.server is not None)
            threading.Thread(target=self.updater.prove, args=proof, name="update-proof", daemon=True).start()
        while not self.stop.is_set():
            try:
                self.server = open_server()
            except auth.SecretError as exc:
                problem = str(exc)
            except sqlite3.Error as exc:
                problem = f"cannot open the database ({exc})"
            except OSError as exc:
                problem = f"cannot use port {port} ({exc})"
            else:
                self._serve(port)
                break
            log.error("dashboard %s; retrying in %s s", problem, PORT_RETRY_SECONDS)
            self._wait_to_retry()
        return self.exit_code

    def _serve(self, port: int) -> None:
        """Run the server that was just opened, unless a signal came meanwhile."""
        if not self.stop.is_set():
            urls = dashboard_urls(port, self.home_url)
            log.info("dashboard: %s", "  or  ".join(urls) or f"port {port} of the computer that runs Docker")
            self.server.serve_forever()
        self.server.server_close()

    def _wait_to_retry(self) -> None:
        """Wait ``PORT_RETRY_SECONDS`` or until stopped; Windows notices a signal only between the waits."""
        deadline = time.monotonic() + PORT_RETRY_SECONDS
        while time.monotonic() < deadline and not self.stop.wait(1):
            pass

    def _watch_logger(self) -> None:
        """Stop everything when no poll has started for three intervals and ``WATCHDOG_GRACE_SECONDS``."""
        limit = 3 * self.logger.settings.poll_seconds + WATCHDOG_GRACE_SECONDS
        seen = self.logger.last_poll
        progress = self.clock()
        while not self.stop.wait(WATCHDOG_SECONDS):
            if self.logger.last_poll != seen:
                seen = self.logger.last_poll
                progress = self.clock()
            elif self.clock() - progress > limit:
                log.error("no poll for more than %s s; exiting so the service restarts the logger", limit)
                self.exit_code = 1
                self.shutdown()
                return

    def _pull_pge_daily(self) -> None:
        """Pull PG&E's data whenever that is due; a failure is logged and never stops the service."""
        wait = PGE_FIRST_CHECK_SECONDS
        while not self.stop.wait(wait):
            wait = PGE_CHECK_SECONDS
            try:
                if self.pge.due():
                    log.info("PG&E: starting the daily pull")
                    self.pge.sync(auto=True)
            except Exception:
                log.exception("the daily PG&E pull failed")

    def _watch_outages(self) -> None:
        """Look for an outage every ``CHECK_SECONDS``.

        After a start, a sleep or a change of the clock, the readings first get that long to come back.
        """
        while True:
            before = time.time()
            if self.stop.wait(CHECK_SECONDS):
                return
            if time.time() - before < 2 * CHECK_SECONDS:
                try:
                    self.alerts.check()
                except Exception:
                    log.exception("could not check for an outage")

    def _run_logger(self) -> None:
        try:
            self.logger.run()
        except Exception:
            log.exception("the logger crashed")
        if not self.stop.is_set():
            log.error("the logger stopped unexpectedly; exiting so the service restarts it")
            self.exit_code = 1
            self.shutdown()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the solar logger and dashboard.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--demo", action="store_true", help="serve simulated data only (no PVS)")
    parser.add_argument("--mock", action="store_true", help="log from the practice PVS, not the real one")
    parser.add_argument("--port", type=int, help="dashboard port (default from config, else 8080)")
    parser.add_argument("--no-logger", action="store_true", help="serve the dashboard only")
    parser.add_argument("--log-file", help="write logs to this file (rotated at 5 MB, 3 kept)")
    parser.add_argument("--trial", action="store_true", help="test this version with the data, and exit")
    parser.add_argument("--version", action="version", version=f"Solar Monitor {__version__}")
    args = parser.parse_args(argv)

    _configure_logging(args.log_file)
    log.info("starting Solar Monitor %s", __version__)
    if problem := system.time_zone_problem():
        log.error("cannot start: %s", problem)
        return 1
    try:
        settings = load_settings(Path(args.config))
        tz = resolve_timezone(settings.timezone)
        port = _dashboard_port(args.port, settings.web_port)
    except SETTINGS_ERRORS as exc:
        log.error("cannot start: the settings are not valid (%s); fix config.toml or .env", exc)
        return 1
    if args.trial:
        settings = dataclasses.replace(settings, web_host="127.0.0.1", dashboard_login=None, pge_login=None)
        port = 0

    with ExitStack() as stack:
        try:
            settings, db_path, run_logger = _select_mode(args, settings, tz, stack)
            updater = _updater(args, db_path)
            if updater is not None and not updater.starting():
                return updater.finish(1)
            store.connect(db_path).close()
        except (OSError, sqlite3.Error) as exc:
            log.error("cannot open the database in %s (%s)", settings.data_dir, exc)
            return 1
        try:
            logger = Logger(settings, db_path) if run_logger else None
        except ValueError as exc:
            log.error("cannot start the logger: %s; fix .env", exc)
            return 1
        household = _household(settings, args.demo)
        home_url = dashboard_url(port, settings.hostname)
        connection_test = functools.partial(check.diagnose, settings, db_path, logger, practice=args.demo)
        if settings.dashboard_login:
            log.info("dashboard sign-in is on")
        live_feed = LiveFeed(lambda: logger.host, settings.serial) if logger is not None else None
        alerts = _alerts(settings, args, db_path, tz, home_url)
        settings_page = _settings_page(args, db_path, alerts, updater)
        pge_sync = _pge(settings, args, db_path, tz)
        if pge_sync is not None:
            stack.callback(pge_sync.close)

        open_server = functools.partial(
            web.make_server,
            db_path,
            tz,
            settings.web_host,
            port,
            settings.site_name,
            household=household,
            home_url=home_url,
            login=settings.dashboard_login,
            check=connection_test,
            pge=pge_sync,
            live=live_feed,
            update=updater,
            settings=settings_page,
        )
        if args.trial:
            return _trial(open_server)
        supervisor = _Supervisor(
            logger,
            pge=pge_sync,
            home_url=home_url,
            updater=updater,
            alerts=alerts,
            settings_page=settings_page,
        )
        code = supervisor.run(open_server, port)
    if updater is not None:
        code = updater.finish(code)
    if settings_page is not None and settings_page.restarting:
        return update.restart(Path.cwd())
    return code


if __name__ == "__main__":
    raise SystemExit(main())
