"""Find the PVS on the local network, by its MAC address or by scanning.

Either way, a device only counts as the PVS if its no-login identity reports a
``PVS...`` model (and, for callers that ask, the configured serial).

A container on Docker's own network can do neither: it only sees Docker's addresses, so callers
ask ``on_container_network`` first and show ``CONTAINER_HELP`` instead of searching there.
"""

from __future__ import annotations

import ipaddress
import itertools
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor

from . import system
from .pvs import PVSClient, PVSError, serial_matches, tcp_open

MAX_SCAN_HOSTS = 4096
ARP_SWEEP_GAP_SECONDS = 0.001
ARP_REPLY_WAIT_SECONDS = 2.0
MAC_PATTERN = re.compile(r"[0-9a-f]{1,2}(?:[:-][0-9a-f]{1,2}){5}", re.IGNORECASE)
CONTAINER_HELP = (
    "This container can't look for the PVS, because it is on Docker's own network, not the home network. "
    "Set PVS_HOST in .env to the PVS's address, or, on Linux, give the container host networking."
)


def normalize_mac(text: str) -> str:
    """A MAC address as lowercase, colon-separated, two digits a part (``00:00:5e:00:53:01``).

    Accepts ``-`` separators and the single-digit parts that macOS's ``arp`` prints.
    Raises ``ValueError`` for anything else.
    """
    text = text.strip()
    if not MAC_PATTERN.fullmatch(text):
        raise ValueError(f"expected a MAC address like 00:00:5e:00:53:01, got {text!r}")
    return ":".join(part.zfill(2) for part in re.split(r"[:-]", text.lower()))


def sweep_arp(network: ipaddress.IPv4Network | None = None) -> None:
    """Get every device on the subnet into this computer's ARP cache (about 3 seconds for a /22).

    The cache only lists devices this computer exchanged packets with in the last
    20 minutes, so a PVS that moved to a new address is not in it. Sending one empty
    UDP packet to each address makes the system ask "who has this address?", and
    every device on the network answers with its MAC, whatever it does with the packet.
    The packets go out ``ARP_SWEEP_GAP_SECONDS`` apart: sent all at once, some ARP
    requests go unanswered. Some systems can't sleep that briefly, so after a sleep that took
    too long the next packets catch up. Each has a socket of its own: on Linux a packet waiting for
    an answer takes up room in its socket, and one socket is full after about 500 of them.
    """
    network = network or local_network()
    if network is None:
        return
    due = time.perf_counter()
    for host in itertools.islice(network.hosts(), MAX_SCAN_HOSTS):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            try:
                sock.sendto(b"", (str(host), 9))
            except OSError:
                pass
        due += ARP_SWEEP_GAP_SECONDS
        time.sleep(max(0.0, due - time.perf_counter()))
    time.sleep(ARP_REPLY_WAIT_SECONDS)


def arp_table(refresh: bool = False) -> dict[str, str]:
    """This computer's ARP cache as ``{IPv4 address: MAC}``; ``refresh`` runs ``sweep_arp`` first."""
    if refresh:
        sweep_arp()
    table = {}
    for address, mac in system.arp_entries():
        try:
            table[address] = normalize_mac(mac)
        except ValueError:
            continue
    return table


def probe(address: str, expected_serial: str | None) -> tuple[dict[str, str], bool] | None:
    """``(public_info, serial_matches)`` if ``address`` identifies as a PVS, else None.

    Reads only the no-login identity; no credentials are sent.
    """
    try:
        info = PVSClient(address, timeout=5.0).public_info()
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


def local_network() -> ipaddress.IPv4Network | None:
    """Return the LAN subnet this computer is on (a /24 when the system does not say how big it is)."""
    ip = local_ipv4()
    if not ip:
        return None
    return ipaddress.IPv4Network(f"{ip}/{system.netmask(ip) or 24}", strict=False)


def on_container_network() -> bool:
    """Whether this runs in a container that only sees Docker's own network, so searching is pointless."""
    ip = local_ipv4()
    return ip is not None and system.on_container_network(ip)


def find_pvs(
    expected_serial: str | None = None,
    network: ipaddress.IPv4Network | None = None,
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
        reachable = list(pool.map(lambda h: tcp_open(h, port, 1.0), hosts))
    open_hosts = [h for h, ok in zip(hosts, reachable, strict=True) if ok]

    found = []
    for host in open_hosts:
        address = host if port == 443 else f"{host}:{port}"
        if result := probe(address, expected_serial):
            found.append((address, *result))
    return found
