"""Find the PVS on the home network, by its MAC address or by scanning.

In a container on Docker's own network neither can work, because only Docker's addresses are
there: ask ``on_container_network`` first, and show ``CONTAINER_HELP`` instead of searching.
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
    """A MAC address as ``00:00:5e:00:53:01``; ValueError if it is not one.

    ``-`` separators are fine, and so are the single digits that macOS's ``arp`` prints.
    """
    text = text.strip()
    if not MAC_PATTERN.fullmatch(text):
        raise ValueError(f"expected a MAC address like 00:00:5e:00:53:01, got {text!r}")
    return ":".join(part.zfill(2) for part in re.split(r"[:-]", text.lower()))


def sweep_arp(network: ipaddress.IPv4Network | None = None) -> None:
    """Get every device on the network into this computer's ARP cache (about 3 seconds for a /22).

    The cache only has devices this computer has just talked to, so not a PVS that moved. Sending
    an empty UDP packet to an address makes the system ask who has it, and every device answers
    that with its MAC, whatever it does with the packet.

    The packets go out ``ARP_SWEEP_GAP_SECONDS`` apart, because some questions go unanswered when
    all are asked at once; where a sleep that short takes longer, the next ones catch up. Each has
    a socket of its own: on Linux one socket is full after about 500 packets that wait for an answer.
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
    """``(public_info, serial_matches)`` if a PVS is at ``address``, else None. Sends no password."""
    try:
        info = PVSClient(address, timeout=5.0).public_info()
    except (PVSError, OSError, ValueError):
        return None
    if not info.get("/sys/info/model", "").upper().startswith("PVS"):
        return None
    return info, serial_matches(info.get("/sys/info/serialnum"), expected_serial)


def local_ipv4() -> str | None:
    """This computer's address on the home network. Sends nothing: a UDP socket only picks its route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("192.0.2.1", 9))
            return sock.getsockname()[0]
        except OSError:
            return None


def local_network() -> ipaddress.IPv4Network | None:
    """The network this computer is on (a /24 when the system does not say how big it is)."""
    ip = local_ipv4()
    if not ip:
        return None
    return ipaddress.IPv4Network(f"{ip}/{system.netmask(ip) or 24}", strict=False)


def on_container_network() -> bool:
    """Whether this runs in a container on Docker's own network."""
    ip = local_ipv4()
    return ip is not None and system.on_container_network(ip)


def find_pvs(
    expected_serial: str | None = None,
    network: ipaddress.IPv4Network | None = None,
    port: int = 443,
) -> list[tuple[str, dict[str, str], bool]]:
    """Scan the network: ``(address, public_info, serial_matches)`` for every PVS on it.

    One with another serial is included, so that a mistake in ``PVS_SERIAL`` can be explained.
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
