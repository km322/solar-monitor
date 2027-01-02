"""The Linux and Raspberry Pi OS side of ``service``: a systemd user unit.

A user unit needs no root, but by itself runs only while its user is logged in. So ``install`` also turns
on lingering, which starts the user's units at boot and keeps them running after a logout.

A user unit can't wait for the network, and doesn't have to: the logger soon tries a failed poll again.
"""

from __future__ import annotations

import os
import platform
import shlex
import subprocess
import sys
import time
from pathlib import Path

from .config import PROJECT_ROOT
from .service_state import LOGS, State

UNIT = "solar-monitor.service"
UNIT_PATH = Path.home() / ".config" / "systemd" / "user" / UNIT
SYSTEMD_RUNNING = Path("/run/systemd/system")
UFW_CONF = Path("/etc/ufw/ufw.conf")
MANAGER_WAIT_SECONDS = 10
JOURNAL = f"journalctl --user-unit {UNIT} -e"
UNIT_TEXT = """\
[Unit]
Description=Solar Monitor (PVS logger and dashboard)

[Service]
Type=exec
WorkingDirectory={root}
ExecStart=/bin/sh -c 'exec "$$0" "$$@"' {python} -m solar_monitor.run --log-file {log}
ExecStopPost=-/bin/sh -c 'echo "$$EXIT_CODE $$EXIT_STATUS" > logs/last-exit'
Restart=always
RestartSec=30
UMask=0077
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
"""


def _quoted(text: str) -> str:
    """``text`` as one argument on an ``ExecStart=`` line, where ``%`` and ``$`` have a meaning."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def unit_text(python: str = sys.executable, root: Path = PROJECT_ROOT) -> str:
    """The systemd unit.

    ``sh`` only hands over to Python, because systemd refuses a program whose own path has a quote or a
    backslash, but takes one as an argument. ``WorkingDirectory=`` takes its path without quotes.
    """
    return UNIT_TEXT.format(
        root=str(root).replace("%", "%%"),
        python=_quoted(python),
        log=_quoted(str(root / "logs" / "solar.log")),
    )


def _check_system() -> None:
    """Stop with an explanation where a user unit cannot work: under sudo, or without systemd."""
    if os.getuid() == 0 and os.environ.get("SUDO_USER", "root") != "root":
        raise SystemExit(
            f"Run this without sudo: the service belongs to your own user ({os.environ['SUDO_USER']}) "
            "and needs no root."
        )
    if SYSTEMD_RUNNING.is_dir():
        return
    if "microsoft" in platform.release().lower():
        hint = (
            "Solar Monitor also runs on Windows itself, which suits a PC that is always on better than WSL.\n"
            "To use WSL anyway, turn systemd on: put these two lines in /etc/wsl.conf, run\n"
            "wsl --shutdown  in Windows, then run this again.\n"
            "  [boot]\n"
            "  systemd=true"
        )
    else:
        hint = (
            "Use Docker (see docs/install-docker.md), or have your system start this command\n"
            f"from {PROJECT_ROOT}:\n"
            "  python3 -m solar_monitor.run --log-file logs/solar.log"
        )
    raise SystemExit(f"The background service needs systemd, which is not running here.\n{hint}")


def _run(*command: str) -> subprocess.CompletedProcess:
    """Run a command that talks to this user's systemd.

    The two variables say where that is: ``su`` and cron leave them out or keep another user's.
    """
    runtime = f"/run/user/{os.getuid()}"
    env = {**os.environ, "XDG_RUNTIME_DIR": runtime, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus"}
    return subprocess.run(command, capture_output=True, text=True, env=env)


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return _run("systemctl", "--user", *args)


def _user_name() -> str:
    """This user's name. Windows, where the tests also load this module, has no ``pwd`` to import."""
    import pwd

    return pwd.getpwuid(os.getuid()).pw_name


def _linger_command() -> str:
    return f"sudo loginctl enable-linger {_user_name()}"


def _reload() -> subprocess.CompletedProcess:
    """Make systemd read the unit, waiting for it if lingering has only just started it."""
    deadline = time.monotonic() + MANAGER_WAIT_SECONDS
    while True:
        result = _systemctl("daemon-reload")
        if result.returncode == 0 or time.monotonic() > deadline:
            return result
        time.sleep(0.5)


def _firewall_command(port: int) -> str | None:
    """The command that opens ``port`` in ufw or firewalld, if one of them is on."""
    try:
        if "ENABLED=yes" in UFW_CONF.read_text():
            return f"sudo ufw allow {port}/tcp"
    except OSError:
        pass
    if _run("systemctl", "is-active", "--quiet", "firewalld").returncode == 0:
        return f"sudo firewall-cmd --permanent --add-port={port}/tcp && sudo firewall-cmd --reload"
    return None


def _lingers() -> bool:
    """Whether the user's services start at boot and go on after a logout."""
    return "Linger=yes" in _run("loginctl", "show-user", _user_name(), "--property=Linger").stdout


def install(port: int) -> int:
    _check_system()
    LOGS.mkdir(exist_ok=True)
    UNIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    UNIT_PATH.write_text(unit_text(), encoding="utf-8")
    enabled = _run("loginctl", "--no-ask-password", "enable-linger", _user_name())
    lingers = enabled.returncode == 0 or _lingers()
    result = _reload()
    if result.returncode != 0:
        print(
            f"Could not reach systemd for your user: {result.stderr.strip()}\n"
            f"Run  {_linger_command()}  once, then run this command again."
        )
        return 1
    for action in ("enable", "restart"):
        result = _systemctl(action, UNIT)
        if result.returncode != 0:
            print(f"systemctl could not {action} the service: {result.stderr.strip()}\nDetails:  {JOURNAL}")
            return 1
    print(f"Installed and started {UNIT}. Logs: {LOGS}")
    if not lingers:
        print(
            "One step is left: until you run this command once, the service stops when you log out\n"
            f"and does not start at boot:\n  {_linger_command()}"
        )
    firewall = _firewall_command(port)
    if firewall:
        print(f"This computer's firewall is on. To open the dashboard on other devices, run:\n  {firewall}")
    return 0


def uninstall() -> int:
    _check_system()
    if not UNIT_PATH.exists():
        print("The service is not installed.")
        return 0
    result = _systemctl("disable", "--now", UNIT)
    if result.returncode != 0:
        print(f"systemctl could not stop the service: {result.stderr.strip()}")
        return 1
    UNIT_PATH.unlink()
    _systemctl("daemon-reload")
    print(
        f"Stopped and removed {UNIT}.\n"
        "Lingering was left as it is, because other services may use it.\n"
        "To turn it off:  loginctl disable-linger"
    )
    return 0


def _unit_python() -> str | None:
    """The Python the installed service runs, from the ``ExecStart=`` line that ``unit_text`` made."""
    for line in UNIT_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("ExecStart="):
            python = shlex.split(line.removeprefix("ExecStart="))[3]
            return python.replace("%%", "%").replace("$$", "$")
    return None


def state() -> State | None:
    """What systemd says about the service, or None when it is not installed."""
    _check_system()
    if not UNIT_PATH.exists():
        return None
    shown = _systemctl("show", UNIT, "--property=ActiveState,SubState,MainPID").stdout
    values = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    running = values.get("ActiveState") == "active"
    facts = [f"state = {values['ActiveState']} ({values['SubState']})"] if values else []
    hints = []
    if running:
        facts.append(f"pid = {values['MainPID']}")
    else:
        hints.append(f"Details:  {JOURNAL}")
    if not _lingers():
        hints.append(f"It does not start at boot yet. Run this command once:  {_linger_command()}")
    return State(running, facts, _unit_python(), hints)
