"""Find the PVS on the local network by scanning for HTTPS hosts that identify as a PVS."""

from __future__ import annotations

import ipaddress
import itertools
import re
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor

from .pvs import PVSClient, PVSError, serial_matches, tcp_open

MAX_SCAN_HOSTS = 4096


def local_ipv4() -> str | None:
    """Return this computer's LAN IPv4 address (no packets are sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("192.0.2.1", 9))
            return sock.getsockname()[0]
        except OSError:
            return None


def local_network(ip: str | None = None) -> ipaddress.IPv4Network | None:
    """Return the LAN subnet this computer is on, read from ``ifconfig`` (macOS/Linux)."""
    ip = ip or local_ipv4()
    if not ip:
        return None
    try:
        output = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        output = ""
    pattern = rf"inet {re.escape(ip)} netmask (0x[0-9a-fA-F]+|[\d.]+)"
    match = re.search(pattern, output)
    if match:
        mask = match.group(1)
        if mask.startswith("0x"):
            mask = str(ipaddress.IPv4Address(int(mask, 16)))
        return ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
    return ipaddress.IPv4Network(f"{ip}/24", strict=False)


def find_pvs(
    expected_serial: str | None = None,
    network: ipaddress.IPv4Network | None = None,
    timeout: float = 1.0,
    port: int = 443,
) -> list[tuple[str, dict[str, str], bool]]:
    """Scan the subnet and return ``(address, public_info, serial_matches)`` for every PVS found.

    A host counts as a PVS if its no-login identity reports a ``PVS...`` model.
    Hosts with a different serial are still returned (flagged False) so callers can
    explain a mismatch. No credentials are ever sent.
    """
    network = network or local_network()
    if network is None:
        return []
    hosts = [str(h) for h in itertools.islice(network.hosts(), MAX_SCAN_HOSTS)]
    with ThreadPoolExecutor(max_workers=128) as pool:
        reachable = list(pool.map(lambda h: tcp_open(h, port, timeout), hosts))
    open_hosts = [h for h, ok in zip(hosts, reachable, strict=True) if ok]

    found = []
    for host in open_hosts:
        address = host if port == 443 else f"{host}:{port}"
        try:
            info = PVSClient(address, timeout=5).public_info()
        except (PVSError, OSError, ValueError):
            continue
        if info.get("/sys/info/model", "").upper().startswith("PVS"):
            found.append((address, info, serial_matches(info.get("/sys/info/serialnum"), expected_serial)))
    return found
