"""Everything that differs between macOS, Linux and Windows, including the advice shown to people.

Answers come from the system's own tables and libraries, never from text in the display language. The
dashboard loads this module, so it may not open a network connection (``tests/test_web.py`` checks).
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import platform
import re
import struct
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MACOS = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")
WINDOWS = sys.platform == "win32"
PYTHON = "python" if WINDOWS else "python3"

MACOS_ARP_LINE = re.compile(r"\((\d{1,3}(?:\.\d{1,3}){3})\) at ([0-9a-f:-]+)", re.IGNORECASE)
PROC_NET = Path("/proc/net")
SYS_NET = Path("/sys/class/net")
LINUX_ARP_COMPLETE = 0x2
DOCKER_DESKTOP_NETWORK = ipaddress.IPv4Network("192.168.65.0/24")

WINDOWS_ROW_BYTES = 24
WINDOWS_BUFFER_TOO_SMALL = 122
WINDOWS_ARP_INVALID = 2
WINDOWS_SOL_SOCKET = 0xFFFF
WINDOWS_SO_EXCLUSIVEADDRUSE = -5

LOCALTIME = Path("/etc/localtime")
TIMEZONE_FILE = Path("/etc/timezone")
UNSET_TIME_ZONES = ("", "UTC", "Etc/UTC")


def run_hidden(
    command: Sequence[str], encoding: str = "utf-8", input: str = "", **options
) -> subprocess.CompletedProcess:
    """Run a command that gets no more than ``input``; on Windows it gets a hidden console of its own."""
    return subprocess.run(
        command,
        input=input,
        capture_output=True,
        encoding=encoding,
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        **options,
    )


def _command_output(args: list[str]) -> str:
    """The standard output of a short system command, or "" if it cannot run or fails."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _read(path: Path) -> str:
    """The text of a small system file, or "" if it cannot be read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _windows_table(function: str) -> list[bytes]:
    """The 24-byte rows of a table from Windows's IP Helper library, or none if it cannot be read.

    ``function`` puts the size it needs in ``size`` when the table doesn't fit. The table can grow before
    the next call, so each try leaves some room.
    """
    size = ctypes.c_ulong(0)
    for _ in range(5):
        buffer = ctypes.create_string_buffer(size.value)
        code = getattr(ctypes.windll.iphlpapi, function)(buffer, ctypes.byref(size), False)
        if code == 0 and size.value:
            count = struct.unpack_from("<I", buffer.raw)[0]
            rows = buffer.raw[4 : 4 + count * WINDOWS_ROW_BYTES]
            return [rows[at : at + WINDOWS_ROW_BYTES] for at in range(0, len(rows), WINDOWS_ROW_BYTES)]
        if code != WINDOWS_BUFFER_TOO_SMALL:
            break
        size.value += 100 * WINDOWS_ROW_BYTES
    return []


def arp_entries() -> list[tuple[str, str]]:
    """``(IPv4 address, MAC address)`` of every device in the ARP cache that has answered."""
    if LINUX:
        rows = [line.split() for line in _read(PROC_NET / "arp").splitlines()[1:]]
        return [(row[0], row[3]) for row in rows if int(row[2], 16) & LINUX_ARP_COMPLETE]
    if WINDOWS:
        entries = []
        for row in _windows_table("GetIpNetTable"):
            length, mac, address, kind = struct.unpack("<4xI8s4sI", row)
            if length == 6 and kind != WINDOWS_ARP_INVALID:
                entries.append((str(ipaddress.IPv4Address(address)), mac[:6].hex(":")))
        return entries
    return MACOS_ARP_LINE.findall(_command_output(["arp", "-an"]))


def _linux_route(ip: str) -> tuple[str, str] | None:
    """The interface and netmask of the smallest local network that has ``ip``, from Linux's routes.

    The file has addresses as hexadecimal numbers in this computer's own byte order.
    """

    def address(text: str) -> ipaddress.IPv4Address:
        return ipaddress.IPv4Address(int(text, 16).to_bytes(4, sys.byteorder))

    found = []
    for line in _read(PROC_NET / "route").splitlines()[1:]:
        interface, destination, gateway, _, _, _, _, mask, *_ = line.split()
        network = ipaddress.IPv4Network(f"{address(destination)}/{address(mask)}")
        if int(gateway, 16) == 0 and 0 < network.prefixlen < 32 and ipaddress.IPv4Address(ip) in network:
            found.append((network.prefixlen, interface, str(network.netmask)))
    return max(found)[1:] if found else None


def netmask(ip: str) -> str | None:
    """The netmask of the network where this computer has the address ``ip``, or None if unknown."""
    if LINUX:
        route = _linux_route(ip)
        return route[1] if route else None
    if WINDOWS:
        for row in _windows_table("GetIpAddrTable"):
            address, mask = struct.unpack("<4s4x4s12x", row)
            if address == ipaddress.IPv4Address(ip).packed:
                return str(ipaddress.IPv4Address(mask))
        return None
    match = re.search(rf"inet {re.escape(ip)} netmask (0x[0-9a-fA-F]+)", _command_output(["ifconfig"]))
    return str(ipaddress.IPv4Address(int(match.group(1), 16))) if match else None


def in_container() -> bool:
    """Whether this runs in the project's Docker image."""
    return os.environ.get("SOLAR_IN_DOCKER") == "1"


def on_container_network(ip: str) -> bool:
    """Whether ``ip`` is on a network Docker made up, where the home network's devices can't be found.

    A container is wired to such a network with one end of a virtual cable, whose other end has another
    number. With host networking it sees the computer's own interfaces, Docker's bridge among them. Docker
    Desktop runs in a virtual machine, so there even host networking is that machine's network.
    """
    if not in_container():
        return False
    if ipaddress.IPv4Address(ip) in DOCKER_DESKTOP_NETWORK:
        return True
    route = _linux_route(ip)
    if route is None or any(SYS_NET.glob("*/bridge")):
        return False
    interface = SYS_NET / route[0]
    paired = _read(interface / "iflink") != _read(interface / "ifindex")
    return paired and "DEVTYPE" not in _read(interface / "uevent")


def host_name() -> str:
    """This computer's name on the home network, without a domain.

    A Mac uses its Bonjour name there; its plain host name may come from the router.
    """
    name = _command_output(["scutil", "--get", "LocalHostName"]).strip() if MACOS else ""
    return name or platform.node().split(".")[0]


def _windows_time_zone() -> str:
    """The IANA name of Windows's time zone from its ICU library, or "" before Windows 10 version 1903."""
    name = ctypes.create_unicode_buffer(128)
    error = ctypes.c_int(0)
    try:
        ctypes.cdll.icu.ucal_getDefaultTimeZone(name, len(name), ctypes.byref(error))
    except (AttributeError, OSError):
        return ""
    return name.value if error.value <= 0 else ""


def time_zone_names() -> Iterator[str]:
    """The names this computer has for its time zone, best first; they may not be valid IANA names.

    UTC counts only when ``TZ`` asks for it: servers and containers start out with it, and it would silently
    put every day and price at the wrong hours.
    """
    if name := os.environ.get("TZ", "").removeprefix(":"):
        yield name
    if WINDOWS:
        names = [_windows_time_zone()]
    else:
        names = [os.path.realpath(LOCALTIME).partition("zoneinfo/")[2], _read(TIMEZONE_FILE).strip()]
    yield from (name for name in names if name not in UNSET_TIME_ZONES)


def time_zone_problem() -> str | None:
    """What to do when Python has no time zone database (Windows never brings one), or None when it has."""
    try:
        ZoneInfo("America/Los_Angeles")
    except ZoneInfoNotFoundError:
        command = "sudo apt install tzdata" if LINUX else f"{PYTHON} -m pip install tzdata"
        return f"Python has no time zone database. Install it, for example with: {command}"
    return None


def awake_time() -> float:
    """A clock in seconds that ignores clock changes and stands still while the computer sleeps.

    ``time.monotonic`` is that clock, except on Windows, where it counts the time asleep.
    """
    if not WINDOWS:
        return time.monotonic()
    ticks = ctypes.c_ulonglong(0)
    ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(ticks))
    return ticks.value / 10_000_000


def exclusive_port(sock) -> bool:
    """Make sure the server socket ``sock`` can't share its port; True if it may not set ``SO_REUSEADDR``.

    That option gives a restarted server its port back on macOS and Linux, but on Windows it would let two
    programs have the same port. The numbers are written out because this module may not import ``socket``.
    """
    if WINDOWS:
        sock.setsockopt(WINDOWS_SOL_SOCKET, WINDOWS_SO_EXCLUSIVEADDRUSE, 1)
    return WINDOWS


def never_fail_to_print() -> None:
    """Print a ``?`` for characters the output can't have, instead of stopping.

    Output to a file or another program on Windows uses an old code page, and ``pythonw.exe`` has no
    ``stdout`` at all.
    """
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")


def log_name() -> str:
    """Where the service's log is, for messages that point to it."""
    return "docker compose logs" if in_container() else "logs/solar.log"


def background_tip() -> str:
    """What to try when the connection test works by hand but not inside the service."""
    if in_container():
        return (
            "The dashboard runs in a container, which can look for the PVS by itself only with host "
            "networking: check that PVS_HOST in .env is still the PVS's address."
        )
    if MACOS:
        return (
            "If the test passes in Terminal (python3 -m solar_monitor.check) but the service fails, it "
            "is blocked from the home network: turn on Python under System Settings > Privacy & Security "
            "> Local Network, then restart the Mac."
        )
    if WINDOWS:
        return (
            "If the test passes in PowerShell (python -m solar_monitor.check) but the service fails, a "
            "firewall or security program is blocking it: allow pythonw.exe under Windows Security > "
            "Firewall & network protection > Allow an app through firewall, then restart the computer."
        )
    return (
        "If the test passes in a terminal (python3 -m solar_monitor.check) but the service fails, restart "
        "the computer. If it still fails, check that no firewall there blocks it from the home network."
    )


def vault_hint() -> str:
    """What to try when ``vault`` can't protect or read a password."""
    if MACOS:
        return "Run this in Terminal on the Mac itself: its Keychain is locked for a connection over SSH."
    if WINDOWS:
        return "Restart the computer, then try again."
    return (
        "This needs systemd 256 or newer, which Debian 13, Raspberry Pi OS (Trixie), Ubuntu 26.04 and "
        "Fedora have. With an older one they stay in .env, which only you can read after  chmod 600 .env"
    )


def install_hint(package: str) -> str:
    """How to add a Python package to the service.

    Debian and Raspberry Pi OS refuse a plain ``pip install``, so on Linux it goes in a virtual environment.
    """
    if MACOS:
        return (
            f"On the Mac that runs the dashboard, run python3 -m pip install {package} in Terminal, "
            "then restart the service."
        )
    if WINDOWS:
        return (
            f"On the computer that runs the dashboard, run python -m pip install {package} in PowerShell, "
            "then restart the service."
        )
    return (
        "On the computer that runs the dashboard, in the project folder, run python3 -m venv .venv (on "
        "Debian, Ubuntu and Raspberry Pi OS, run sudo apt install python3-venv first), then "
        f".venv/bin/python -m pip install {package}, then .venv/bin/python -m solar_monitor.service install."
    )


def certificate_hint(website: str) -> str:
    """How to fix a Python that can't check ``website``'s security certificate."""
    if MACOS:
        return (
            "In Finder, open Applications, then the Python folder (for example Python 3.14), and "
            "double-click Install Certificates.command (once). Then restart the service."
        )
    if WINDOWS:
        return (
            f"Check that its date and time are right, open https://{website} in Microsoft Edge on it "
            "(Windows then fetches what is missing), and restart the service."
        )
    return (
        "Check that its date and time are right and that the ca-certificates package is installed (on "
        "Debian, Ubuntu and Raspberry Pi OS: sudo apt install ca-certificates), then restart the service."
    )
