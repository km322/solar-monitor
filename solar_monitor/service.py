"""Install the logger + dashboard as a background service that starts and restarts by itself.

    python3 -m solar_monitor.service install     # start now and whenever the computer is on
    python3 -m solar_monitor.service status
    python3 -m solar_monitor.service uninstall

The system's own service manager does the work, through a module for each: launchd (``service_macos``),
systemd (``service_linux``) or Task Scheduler (``service_windows``). Each has ``install`` and ``uninstall``,
which print what they did and return the exit code, and ``state``: a ``State``, or None if not installed.
"""

from __future__ import annotations

import argparse
import importlib
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import ModuleType

from . import store, system
from .config import SETTINGS_ERRORS, load_settings, resolve_timezone
from .run import dashboard_port
from .service_state import LAST_EXIT

BACKENDS = {"darwin": "service_macos", "linux": "service_linux", "win32": "service_windows"}


def _backend() -> ModuleType:
    """The module for this system's service manager; only that one is imported."""
    name = BACKENDS.get(sys.platform)
    if name is None:
        raise SystemExit(
            f"The background service supports macOS, Linux and Windows, not this system ({sys.platform}).\n"
            "Use Docker (see docs/install-docker.md), or have your system start this command:\n"
            f"  {system.PYTHON} -m solar_monitor.run --log-file logs/solar.log"
        )
    return importlib.import_module(f".{name}", __package__)


def install() -> int:
    """Install and start the service. Linux and Windows need the dashboard's port, for the firewall.

    They stop at settings that the app itself would not start with.
    """
    backend = _backend()
    if sys.platform == "darwin":
        return backend.install()
    if problem := system.time_zone_problem():
        print(problem)
        return 1
    try:
        settings = load_settings(reveal=False)
        resolve_timezone(settings.timezone)
        port = dashboard_port(None, settings.web_port)
    except SETTINGS_ERRORS as exc:
        print(f"The settings are not valid ({exc}); fix config.toml or .env, then run this again.")
        return 1
    return backend.install(port)


def uninstall() -> int:
    return _backend().uninstall()


def last_poll(db_path: Path) -> str:
    """Whether the service reached the PVS at its newest poll, from the database, which is only read."""
    if not db_path.exists():
        return "No polls recorded yet."
    try:
        with closing(store.connect_readonly(db_path)) as conn:
            polls = store.poll_status(conn)
    except sqlite3.Error as exc:
        return f"Could not read the database {db_path}: {exc}"
    if polls is None:
        return "No polls recorded yet."
    now = time.time()

    def when(ts: int) -> str:
        minutes = max(0, round((now - ts) / 60))
        return f"{datetime.fromtimestamp(ts):%Y-%m-%d %H:%M:%S} ({minutes} min ago)"

    if polls["ok"]:
        return f"Last poll: OK at {when(polls['ts'])}."
    lines = [f"Last poll: FAILED at {when(polls['ts'])}: {polls['error']}"]
    good = polls["last_good"]
    lines.append(f"Last successful poll: {when(good)}." if good else "No successful poll yet.")
    lines.append(system.background_tip())
    return "\n".join(lines)


def status() -> int:
    """Show the service manager's facts, how the service last ended and its last poll.

    systemd and Task Scheduler forget the last exit once the service runs again, so there it is also kept
    in ``LAST_EXIT``.
    """
    found = _backend().state()
    if found is None:
        print("The service is not installed.")
        return 1
    if found.python and not Path(found.python).exists():
        print(
            f"The service's Python ({found.python}) no longer exists.\n"
            f"Run  {system.PYTHON} -m solar_monitor.service install  again with the Python you use now."
        )
    for fact in found.facts:
        print(fact)
    if LAST_EXIT.exists():
        ended = datetime.fromtimestamp(LAST_EXIT.stat().st_mtime)
        print(f"last exit = {LAST_EXIT.read_text().strip()} ({ended:%Y-%m-%d %H:%M:%S})")
    if not found.running:
        print("Installed but not running.")
    for hint in found.hints:
        print(hint)
    try:
        settings = load_settings(reveal=False)
    except SETTINGS_ERRORS as exc:
        print(f"The settings are not valid ({exc}); fix config.toml or .env.")
        return 1
    print(last_poll(settings.data_dir / "solar.db"))
    return 0 if found.running else 1


def main(argv: list[str] | None = None) -> int:
    system.never_fail_to_print()
    parser = argparse.ArgumentParser(description="Manage the solar monitor background service.")
    parser.add_argument("action", choices=["install", "uninstall", "status"])
    args = parser.parse_args(argv)
    return {"install": install, "uninstall": uninstall, "status": status}[args.action]()


if __name__ == "__main__":
    raise SystemExit(main())
