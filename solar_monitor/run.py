"""Run the logger and the dashboard together (what the background service starts).

python3 -m solar_monitor.run            # real PVS from .env
python3 -m solar_monitor.run --demo     # dashboard on simulated data, no PVS needed
python3 -m solar_monitor.run --mock     # logger + dashboard against the practice PVS
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import logging.handlers
import signal
import socket
import threading
from collections.abc import Callable
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import billing, discover, web
from .config import DEFAULT_CONFIG, Settings, load_settings, resolve_timezone
from .logger import Logger

log = logging.getLogger("solar_monitor")

SETTINGS_ERRORS = (OSError, TypeError, ValueError, ZoneInfoNotFoundError)
PORT_RETRY_SECONDS = 60


def dashboard_urls(port: int) -> list[str]:
    """Addresses where the dashboard can be opened on the home network."""
    urls = [f"http://{socket.gethostname().removesuffix('.local')}.local:{port}"]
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
        simulate.generate(db_path, days=60, tz_name=str(tz))
        return settings, db_path, False
    db_path = settings.data_dir / ("mock.db" if args.mock else "solar.db")
    if args.mock:
        from .dev.mockpvs import MockPVS

        pvs = stack.enter_context(MockPVS())
        settings = dataclasses.replace(settings, host=pvs.address, serial=pvs.state.serial)
    return settings, db_path, not args.no_logger


def _household(settings: Settings, demo: bool) -> billing.Household | None:
    """The bill details for money estimates; the demo gets a made-up plan."""
    if settings.billing:
        return billing.Household.from_config(settings.billing)
    if demo:
        return billing.Household(true_up_month=f"{date.today().year + 1}-01")
    return None


class _Supervisor:
    """Runs the dashboard on the main thread and the logger on a background thread.

    SIGTERM or SIGINT stops both and the exit code is 0. If the logger stops on
    its own, the dashboard is stopped too and the exit code is 1, so the service
    manager restarts everything.
    """

    def __init__(self, logger: Logger | None):
        self.logger = logger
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
        """Serve until stopped, retrying while the port is busy. Returns the exit code."""
        signal.signal(signal.SIGTERM, self.shutdown)
        signal.signal(signal.SIGINT, self.shutdown)
        if self.logger:
            threading.Thread(target=self._run_logger, name="logger", daemon=True).start()
        while not self.stop.is_set():
            try:
                self.server = open_server()
            except OSError as exc:
                log.error("dashboard cannot use port %s (%s); retrying in 60 s", port, exc)
                self.stop.wait(PORT_RETRY_SECONDS)
                continue
            log.info("dashboard: %s", "  or  ".join(dashboard_urls(port)))
            self.server.serve_forever()
            self.server.server_close()
            break
        return self.exit_code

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
    args = parser.parse_args(argv)

    _configure_logging(args.log_file)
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
            logger = Logger(settings, db_path) if run_logger else None
        except ValueError as exc:
            log.error("cannot start the logger: %s; fix .env", exc)
            return 1
        household = _household(settings, args.demo)

        def open_server() -> web.DashboardServer:
            return web.make_server(
                db_path, tz, settings.web_host, port, settings.site_name, household=household
            )

        return _Supervisor(logger).run(open_server, port)


if __name__ == "__main__":
    raise SystemExit(main())
