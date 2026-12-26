"""The macOS side of ``service``: a launchd agent.

The agent runs as the logged-in user, restarts if it crashes, and writes logs
to ``logs/`` (rotated). For an always-on Mac, turn on automatic login and stop
the Mac from sleeping (see docs/install-mac.md).
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from .config import PROJECT_ROOT
from .service_state import State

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


def _plist_python() -> str | None:
    """The Python the installed service runs, from its plist."""
    try:
        with PLIST_PATH.open("rb") as handle:
            return plistlib.load(handle)["ProgramArguments"][0]
    except (OSError, plistlib.InvalidFileException, KeyError, IndexError):
        return None


def state() -> State | None:
    """What launchd says about the service, or None when it is not installed.

    One tab starts a line about the service itself; the groups below it have ``state`` lines too.
    """
    if not PLIST_PATH.exists():
        return None
    lines = _launchctl("print", f"{_domain()}/{LABEL}").stdout.splitlines()
    facts = [line.strip() for line in lines if line.startswith(("\tstate =", "\tpid =", "\tlast exit code"))]
    return State("state = running" in facts, facts, _plist_python())
