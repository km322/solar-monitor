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
import subprocess
import sys
from pathlib import Path

from .config import PROJECT_ROOT

LABEL = "com.solar-monitor"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
PROTECTED_FOLDERS = ("Downloads", "Desktop", "Documents")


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
        "ProcessType": "Background",
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
    }


def protected_folder(root: Path = PROJECT_ROOT) -> str | None:
    """Return the macOS privacy-protected folder the project is in, if any.

    Background services are blocked from reading Downloads, Desktop and
    Documents unless Python is granted Full Disk Access, so the project should
    live elsewhere (for example ``~/solar-monitor``).
    """
    home = Path.home()
    for name in PROTECTED_FOLDERS:
        if (home / name) in root.resolve().parents or root.resolve() == home / name:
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
            f"The project is inside ~/{folder}, which macOS blocks for background services.\n"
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


def status() -> int:
    if not PLIST_PATH.exists():
        print("The service is not installed.")
        return 1
    result = _launchctl("print", f"{_domain()}/{LABEL}")
    if result.returncode != 0:
        print("Installed but not running.")
        return 1
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith(("state =", "pid =", "last exit code")):
            print(line)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage the solar monitor background service (macOS).")
    parser.add_argument("action", choices=["install", "uninstall", "status"])
    args = parser.parse_args(argv)
    return {"install": install, "uninstall": uninstall, "status": status}[args.action]()


if __name__ == "__main__":
    raise SystemExit(main())
