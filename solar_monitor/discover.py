"""Find the PVS on the local network, by its MAC address or by scanning.

Either way, a device only counts as the PVS if its no-login identity reports a
``PVS...`` model (and, for callers that ask, the configured serial).
"""

from __future__ import annotations

import ipaddress
import itertools
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from .pvs import PVSClient, PVSError, serial_matches, tcp_open

MAX_SCAN_HOSTS = 4096
ARP_SWEEP_GAP_SECONDS = 0.001
ARP_REPLY_WAIT_SECONDS = 2.0
MAC_PATTERN = re.compile(r"[0-9a-f]{1,2}(?:[:-][0-9a-f]{1,2}){5}", re.IGNORECASE)
ARP_LINE = re.compile(r"\((\d{1,3}(?:\.\d{1,3}){3})\) at ([0-9a-f:-]+)", re.IGNORECASE)


def _command_output(args: list[str]) -> str:
    """The standard output of a short system command, or "" if it cannot run."""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def normalize_mac(text: str) -> str:
    """A MAC address as lowercase, colon-separated, two digits a part (``00:00:5e:00:53:01``).

    Accepts ``-`` separators and the single-digit parts that macOS's ``arp`` prints.
    Raises ``ValueError`` for anything else.
    """
    text = text.strip()
    if not MAC_PATTERN.fullmatch(text):
        raise ValueError(f"expected a MAC address like 00:00:5e:00:53:01, got {text!r}")
    return ":".join(part.zfill(2) for part in re.split(r"[:-]", text.lower()))


def parse_arp(output: str) -> dict[str, str]:
    """``{IPv4 address: MAC}`` from ``arp -an`` output; incomplete entries are skipped."""
    table = {}
    for address, mac in ARP_LINE.findall(output):
        try:
            table[address] = normalize_mac(mac)
        except ValueError:
            continue
    return table


def sweep_arp(network: ipaddress.IPv4Network | None = None) -> None:
    """Get every device on the subnet into this computer's ARP cache (about 3 seconds for a /22).

    The cache only lists devices this computer exchanged packets with in the last
    20 minutes, so a PVS that moved to a new address is not in it. Sending one empty
    UDP packet to each address makes the system ask "who has this address?", and
    every device on the network answers with its MAC, whatever it does with the packet.
    The packets go out ``ARP_SWEEP_GAP_SECONDS`` apart: sent all at once, some ARP
    requests go unanswered.
    """
    network = network or local_network()
    if network is None:
        return
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        for host in itertools.islice(network.hosts(), MAX_SCAN_HOSTS):
            try:
                sock.sendto(b"", (str(host), 9))
            except OSError:
                pass
            time.sleep(ARP_SWEEP_GAP_SECONDS)
    time.sleep(ARP_REPLY_WAIT_SECONDS)


def arp_table(refresh: bool = False) -> dict[str, str]:
    """This computer's ARP cache as ``{IPv4 address: MAC}``; ``refresh`` runs ``sweep_arp`` first."""
    if refresh:
        sweep_arp()
    return parse_arp(_command_output(["arp", "-an"]))


def probe(
    address: str, expected_serial: str | None, timeout: float = 5.0
) -> tuple[dict[str, str], bool] | None:
    """``(public_info, serial_matches)`` if ``address`` identifies as a PVS, else None.

    Reads only the no-login identity; no credentials are sent.
    """
    try:
        info = PVSClient(address, timeout=timeout).public_info()
    except (PVSError, OSError, ValueError):
        return None
    if not info.get("/sys/info/model", "").upper().startswith("PVS"):
        return None
    return info, serial_matches(info.get("/sys/info/serialnum"), expected_serial)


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
    output = _command_output(["ifconfig"])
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
        if result := probe(address, expected_serial):
            found.append((address, *result))
    return found
