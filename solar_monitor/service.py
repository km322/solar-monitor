"""Install the logger + dashboard as a macOS background service (launchd agent).

    python3 -m solar_monitor.service install     # start now and at every login
    python3 -m solar_monitor.service status
    python3 -m solar_monitor.service uninstall

The agent runs as the logged-in user, restarts if it crashes, and writes logs
to ``logs/`` (rotated). For an always-on Mac, turn on automatic login and stop
the Mac from sleeping (see README).
"""

from __future__ import annotations

import argparse
import os
import plistlib
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .config import PROJECT_ROOT, load_settings
from .run import SETTINGS_ERRORS

LABEL = "com.solar-monitor"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
PROTECTED_FOLDERS = ("Downloads", "Desktop", "Documents", "Library/Mobile Documents")


def plist_contents(python: str = sys.executable, root: Path = PROJECT_ROOT) -> dict:
    """The launchd job definition."""
    logs = root / "logs"
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "solar_monitor.run", "--log-file", str(logs / "solar.log")],
        "WorkingDirectory": str(root),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "ProcessType": "Interactive",
        "Umask": 0o077,
        "SoftResourceLimits": {"NumberOfFiles": 4096},
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
    }


def protected_folder(root: Path = PROJECT_ROOT) -> str | None:
    """Return the macOS privacy-protected folder the project is in, if any.

    Background services are blocked from reading Downloads, Desktop, Documents,
    iCloud Drive (``~/Library/Mobile Documents``) and other disks (``/Volumes``)
    unless Python is granted Full Disk Access, so the project should live
    elsewhere (for example ``~/solar-monitor``).
    """
    folders = {f"~/{name}": Path.home() / name for name in PROTECTED_FOLDERS}
    folders["/Volumes"] = Path("/Volumes")
    resolved = root.resolve()
    for name, folder in folders.items():
        if folder in resolved.parents or resolved == folder:
            return name
    return None


def _domain() -> str:
    """The launchd domain of the logged-in user's GUI session."""
    return f"gui/{os.getuid()}"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install() -> int:
    folder = protected_folder()
    if folder:
        print(
            f"The project is inside {folder}, which macOS blocks for background services.\n"
            f"Move it first, for example:  mv '{PROJECT_ROOT}' ~/solar-monitor\n"
            "then run this command again from the new folder."
        )
        return 1
    (PROJECT_ROOT / "logs").mkdir(exist_ok=True)
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    if PLIST_PATH.exists():
        _launchctl("bootout", _domain(), str(PLIST_PATH))
    with PLIST_PATH.open("wb") as handle:
        plistlib.dump(plist_contents(), handle)
    result = _launchctl("bootstrap", _domain(), str(PLIST_PATH))
    if result.returncode != 0:
        print(f"launchctl could not start the service: {result.stderr.strip()}")
        return 1
    print(f"Installed and started {LABEL}. Logs: {PROJECT_ROOT / 'logs'}")
    return 0


def uninstall() -> int:
    if PLIST_PATH.exists():
        _launchctl("bootout", _domain(), str(PLIST_PATH))
        PLIST_PATH.unlink()
        print(f"Stopped and removed {LABEL}.")
    else:
        print("The service is not installed.")
    return 0


def last_poll(db_path: Path) -> str:
    """Describe the newest poll in the database (read-only), showing whether the service reached the PVS."""
    if not db_path.exists():
        return "No polls recorded yet."
    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            newest = conn.execute("SELECT ts, ok, error FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
            good = conn.execute("SELECT MAX(ts) FROM polls WHERE ok").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return f"Could not read the database {db_path}: {exc}"
    if newest is None:
        return "No polls recorded yet."
    now = time.time()

    def when(ts: int) -> str:
        minutes = max(0, round((now - ts) / 60))
        return f"{datetime.fromtimestamp(ts):%Y-%m-%d %H:%M:%S} ({minutes} min ago)"

    ts, ok, error = newest
    if ok:
        return f"Last poll: OK at {when(ts)}."
    lines = [f"Last poll: FAILED at {when(ts)}: {error}"]
    lines.append(f"Last successful poll: {when(good)}." if good else "No successful poll yet.")
    lines.append(
        "If the connection test works in Terminal but the service fails, allow Python under\n"
        "System Settings > Privacy & Security > Local Network."
    )
    return "\n".join(lines)


def _plist_python() -> str | None:
    """The Python the installed service runs, from its plist."""
    try:
        with PLIST_PATH.open("rb") as handle:
            return plistlib.load(handle)["ProgramArguments"][0]
    except (OSError, plistlib.InvalidFileException, KeyError, IndexError):
        return None


def status() -> int:
    if not PLIST_PATH.exists():
        print("The service is not installed.")
        return 1
    python = _plist_python()
    if python and not Path(python).exists():
        print(
            f"The service's Python ({python}) no longer exists.\n"
            "Run  python3 -m solar_monitor.service install  again with the Python you use now."
        )
    result = _launchctl("print", f"{_domain()}/{LABEL}")
    running = result.returncode == 0
    if running:
        for line in result.stdout.splitlines():
            line = line.strip()
            if line.startswith(("state =", "pid =", "last exit code")):
                print(line)
    else:
        print("Installed but not running.")
    try:
        settings = load_settings()
    except SETTINGS_ERRORS as exc:
        print(f"The settings are not valid ({exc}); fix config.toml or .env.")
        return 1
    print(last_poll(settings.data_dir / "solar.db"))
    return 0 if running else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage the solar monitor background service (macOS).")
    parser.add_argument("action", choices=["install", "uninstall", "status"])
    args = parser.parse_args(argv)
    return {"install": install, "uninstall": uninstall, "status": status}[args.action]()


if __name__ == "__main__":
    raise SystemExit(main())
