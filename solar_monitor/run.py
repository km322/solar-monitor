"""Run the logger and the dashboard together (what the background service starts).

python3 -m solar_monitor.run            # real PVS from .env
python3 -m solar_monitor.run --demo     # dashboard on simulated data, no PVS needed
python3 -m solar_monitor.run --mock     # logger + dashboard against the practice PVS
python3 -m solar_monitor.run --version  # print the version and exit

With ``PGE_USERNAME`` and ``PGE_PASSWORD`` set, the dashboard also gets "Check against PG&E" and,
in real mode, the service pulls PG&E's hourly data once a day (``pge_sync``). The demo has a
pretend PG&E (``pge.DemoClient``) so the button can be tried without an account.

While the logger runs (real and ``--mock``), the dashboard also gets live Home numbers
(``live.LiveFeed``), read from the PVS at the address the logger currently uses. The demo
and ``--no-logger`` have none.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import logging
import logging.handlers
import signal
import socket
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import __version__, auth, billing, check, discover, pge, store, web
from .config import DEFAULT_CONFIG, Settings, load_settings, resolve_timezone
from .energy import add_months
from .live import LiveFeed
from .logger import Logger
from .pge_sync import PgeSync

log = logging.getLogger("solar_monitor")

SETTINGS_ERRORS = (AttributeError, OSError, TypeError, ValueError, ZoneInfoNotFoundError)
PORT_RETRY_SECONDS = 60
WATCHDOG_SECONDS = 60
WATCHDOG_GRACE_SECONDS = 120
DEMO_DAYS = 60
PGE_FIRST_CHECK_SECONDS = 60
PGE_CHECK_SECONDS = 15 * 60


def local_hostname() -> str:
    """This Mac's Bonjour name (``<LocalHostName>.local``), which other devices on the Wi-Fi can open.

    ``socket.gethostname()`` can be a name from the router (``Mac-mini.lan``), so it is only the
    fallback, with everything after its first dot replaced by ``.local``.
    """
    try:
        result = subprocess.run(
            ["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        result = None
    name = result.stdout.strip() if result and result.returncode == 0 else ""
    return f"{name or socket.gethostname().split('.')[0]}.local"


def dashboard_urls(port: int) -> list[str]:
    """Addresses where the dashboard can be opened on the home network."""
    urls = [f"http://{local_hostname()}:{port}"]
    ip = discover.local_ipv4()
    if ip:
        urls.append(f"http://{ip}:{port}")
    return urls


def _configure_logging(log_file: str | None) -> None:
    """Log to stderr, or to a rotating file (5 MB, 3 kept) when ``log_file`` is given."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers = [logging.handlers.RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=3)]
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers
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
    """Prepare the database (and the practice PVS) for the chosen mode.

    Returns the settings to use, the database path and whether to run the logger.
    """
    if args.demo:
        from .dev import simulate

        db_path = settings.data_dir / "demo.db"
        log.info("creating demo data in %s", db_path)
        simulate.generate(db_path, days=DEMO_DAYS, tz_name=str(tz))
        return settings, db_path, False
    db_path = settings.data_dir / ("mock.db" if args.mock else "solar.db")
    if args.mock:
        from .dev.mockpvs import MockPVS

        pvs = stack.enter_context(MockPVS())
        settings = dataclasses.replace(settings, host=pvs.address, serial=pvs.state.serial, mac=None)
    return settings, db_path, not args.no_logger


def _household(settings: Settings, demo: bool) -> billing.Household | None:
    """The bill details for money estimates; the demo gets a made-up plan and bill balance."""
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
    """The "Check against PG&E" pulls, or None when ``PGE_USERNAME`` and ``PGE_PASSWORD`` are not both set.

    The demo always gets one, with a pretend PG&E (sign-in code 123456) and no daily pull.
    The real one pulls once a day by itself; with ``--mock`` only when asked.
    """
    if args.demo:
        log.info("PG&E check is on (demo: a pretend PG&E, sign-in code %s)", pge.DEMO_CODE)
        return PgeSync(db_path, tz, lambda: pge.DemoClient(db_path, tz))
    if not settings.pge_login:
        return None
    username, password = settings.pge_login
    account = settings.pge_account
    problem = pge.opower_problem()
    log.info("PG&E check is on")
    if problem:
        log.warning("PG&E check: %s", problem)
    return PgeSync(
        db_path,
        tz,
        lambda: pge.OpowerClient(username, password, account),
        auto=not args.mock,
        problem=problem,
    )


class _Supervisor:
    """Runs the dashboard on the main thread and the logger on a background thread.

    SIGTERM or SIGINT stops both and the exit code is 0. If the logger stops on
    its own, or has not started a poll for three poll intervals plus
    ``WATCHDOG_GRACE_SECONDS`` (a hung poll), the dashboard is stopped too and the
    exit code is 1, so the service manager restarts everything. The watchdog
    measures on ``clock``, a monotonic clock that stands still while the Mac
    sleeps and ignores changes to the wall clock.

    With ``pge`` set to a daily-pulling ``PgeSync``, a ``pge-daily`` thread checks every
    ``PGE_CHECK_SECONDS`` whether the daily PG&E pull is due and runs it; it stops with the rest.
    """

    def __init__(
        self,
        logger: Logger | None,
        clock: Callable[[], float] = time.monotonic,
        pge: PgeSync | None = None,
    ):
        self.logger = logger
        self.clock = clock
        self.pge = pge
        self.stop = threading.Event()
        self.server: web.DashboardServer | None = None
        self.exit_code = 0

    def shutdown(self, *_) -> None:
        """Stop everything. Safe to call from a signal handler or another thread."""
        self.stop.set()
        if self.logger:
            self.logger.stop()
        if self.server is not None:
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def run(self, open_server: Callable[[], web.DashboardServer], port: int) -> int:
        """Serve until stopped, retrying while the port or the database is unusable. Returns the exit code."""
        signal.signal(signal.SIGTERM, self.shutdown)
        signal.signal(signal.SIGINT, self.shutdown)
        if self.logger:
            threading.Thread(target=self._run_logger, name="logger", daemon=True).start()
            threading.Thread(target=self._watch_logger, name="watchdog", daemon=True).start()
        if self.pge is not None and self.pge.auto:
            threading.Thread(target=self._pull_pge_daily, name="pge-daily", daemon=True).start()
        while not self.stop.is_set():
            try:
                self.server = open_server()
            except OSError as exc:
                log.error(
                    "dashboard cannot use port %s (%s); retrying in %s s", port, exc, PORT_RETRY_SECONDS
                )
                self.stop.wait(PORT_RETRY_SECONDS)
                continue
            except sqlite3.Error as exc:
                log.error(
                    "dashboard cannot open the database (%s); retrying in %s s", exc, PORT_RETRY_SECONDS
                )
                self.stop.wait(PORT_RETRY_SECONDS)
                continue
            except auth.SecretError as exc:
                log.error("dashboard %s; retrying in %s s", exc, PORT_RETRY_SECONDS)
                self.stop.wait(PORT_RETRY_SECONDS)
                continue
            if self.stop.is_set():
                self.server.server_close()
                break
            log.info("dashboard: %s", "  or  ".join(dashboard_urls(port)))
            self.server.serve_forever()
            self.server.server_close()
            break
        return self.exit_code

    def _watch_logger(self) -> None:
        """Stop everything when the logger's ``last_poll`` has not changed for too long."""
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
        """Run the daily PG&E pull when it is due; a failure is logged and never stops the service."""
        wait = PGE_FIRST_CHECK_SECONDS
        while not self.stop.wait(wait):
            wait = PGE_CHECK_SECONDS
            try:
                if self.pge.due():
                    log.info("PG&E: starting the daily pull")
                    self.pge.sync(auto=True)
            except Exception:
                log.exception("the daily PG&E pull failed")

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
    parser.add_argument("--version", action="version", version=f"Solar Monitor {__version__}")
    args = parser.parse_args(argv)

    _configure_logging(args.log_file)
    log.info("starting Solar Monitor %s", __version__)
    try:
        settings = load_settings(Path(args.config))
        tz = resolve_timezone(settings.timezone)
        port = _dashboard_port(args.port, settings.web_port)
    except SETTINGS_ERRORS as exc:
        log.error("cannot start: the settings are not valid (%s); fix config.toml or .env", exc)
        return 1

    with ExitStack() as stack:
        settings, db_path, run_logger = _select_mode(args, settings, tz, stack)
        try:
            store.connect(db_path).close()
        except (OSError, sqlite3.Error) as exc:
            log.error("cannot open the database %s (%s)", db_path, exc)
            return 1
        try:
            logger = Logger(settings, db_path) if run_logger else None
        except ValueError as exc:
            log.error("cannot start the logger: %s; fix .env", exc)
            return 1
        household = _household(settings, args.demo)
        home_url = f"http://{local_hostname()}:{port}"
        connection_test = functools.partial(check.diagnose, settings, db_path, logger, practice=args.demo)
        if settings.dashboard_login:
            log.info("dashboard sign-in is on")
        live_feed = LiveFeed(lambda: logger.host, settings.serial) if logger is not None else None
        pge_sync = _pge(settings, args, db_path, tz)
        if pge_sync is not None:
            stack.callback(pge_sync.close)

        def open_server() -> web.DashboardServer:
            return web.make_server(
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
            )

        return _Supervisor(logger, pge=pge_sync).run(open_server, port)


if __name__ == "__main__":
    raise SystemExit(main())
