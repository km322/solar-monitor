"""What each operating system says about itself, from sample tables and, where it is harmless, for real.

Addresses are documentation values (RFC 7042, RFC 5737) or common home networks.
"""

import ctypes
import io
import ipaddress
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from solar_monitor import system
from tests.helpers import clean_environment

SYSTEMS = ("MACOS", "LINUX", "WINDOWS")


class SystemTestCase(unittest.TestCase):
    """Pretends to run on one system, with a temporary folder for its files and no settings."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.enterContext(clean_environment())

    def pretend(self, name: str) -> None:
        for other in SYSTEMS:
            self.enterContext(mock.patch.object(system, other, other == name))

    def write(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class RealSystemTests(unittest.TestCase):
    """The real tables of the computer the tests run on: only their form is checked, never shown."""

    def test_the_arp_cache_can_be_read(self):
        for address, _ in system.arp_entries():
            ipaddress.IPv4Address(address)

    def test_the_loopback_netmask_is_known_except_on_linux(self):
        """Linux keeps loopback out of the routes that are read."""
        self.assertEqual(system.netmask("127.0.0.1"), None if system.LINUX else "255.0.0.0")
        self.assertIsNone(system.netmask("192.0.2.77"))

    def test_the_computer_has_a_one_word_name(self):
        self.assertRegex(system.host_name(), r"^[^.\s]+$")

    def test_the_clock_of_time_awake_moves_with_the_time(self):
        started = system.awake_time()
        time.sleep(0.05)
        self.assertTrue(0.01 < system.awake_time() - started < 5)

    @unittest.skipUnless(system.WINDOWS, "asks Windows itself")
    def test_windows_knows_its_time_zone_by_its_iana_name(self):
        ZoneInfo(system._windows_time_zone())


class MacTests(SystemTestCase):
    ARP = (
        "? (192.0.2.1) at 00:00:5e:00:53:02 on en1 ifscope [ethernet]\n"
        "? (192.0.2.10) at 0:0:5e:0:53:1 on en1 ifscope [ethernet]\n"
        "? (192.0.2.20) at (incomplete) on en1 ifscope [ethernet]\n"
    )
    IFCONFIG = (
        "lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384\n"
        "\tinet 127.0.0.1 netmask 0xff000000\n"
        "en1: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
        "\tinet 192.168.4.20 netmask 0xfffffc00 broadcast 192.168.7.255\n"
    )

    def setUp(self):
        super().setUp()
        self.pretend("MACOS")

    def output(self, text: str, returncode: int = 0):
        done = SimpleNamespace(stdout=text, returncode=returncode)
        return mock.patch.object(system.subprocess, "run", return_value=done)

    def test_arp_cache(self):
        with self.output(self.ARP) as run:
            self.assertEqual(
                system.arp_entries(),
                [("192.0.2.1", "00:00:5e:00:53:02"), ("192.0.2.10", "0:0:5e:0:53:1")],
            )
        self.assertEqual(run.call_args.args[0], ["arp", "-an"])

    def test_netmask(self):
        with self.output(self.IFCONFIG):
            self.assertEqual(system.netmask("192.168.4.20"), "255.255.252.0")
            self.assertIsNone(system.netmask("192.168.4.2"))

    def test_the_bonjour_name_wins_over_a_name_from_the_router(self):
        with mock.patch.object(system.platform, "node", return_value="Mac-mini.lan"):
            with self.output("Family-Mac\n") as run:
                self.assertEqual(system.host_name(), "Family-Mac")
            self.assertEqual(run.call_args.args[0], ["scutil", "--get", "LocalHostName"])
            with self.output("LocalHostName: not set", returncode=1):
                self.assertEqual(system.host_name(), "Mac-mini")
            with mock.patch.object(system.subprocess, "run", side_effect=FileNotFoundError("scutil")):
                self.assertEqual(system.host_name(), "Mac-mini")


class LinuxTests(SystemTestCase):
    ARP = (
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.0.2.1        0x1         0x2         00:00:5e:00:53:02     *        eth0\n"
        "192.0.2.10       0x1         0x6         00:00:5e:00:53:01     *        eth0\n"
        "192.0.2.20       0x1         0x0         00:00:00:00:00:00     *        eth0\n"
    )
    ROUTES = (
        "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
        "wlan0\t00000000\t0104A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
        "tun0\t0000A8C0\t00000000\t0001\t0\t0\t50\t0000FFFF\t0\t0\t0\n"
        "wlan0\t0004A8C0\t00000000\t0001\t0\t0\t600\t00FCFFFF\t0\t0\t0\n"
        "eth0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
        "wlan0\t0108A8C0\t00000000\t0005\t0\t0\t600\tFFFFFFFF\t0\t0\t0\n"
        "wlan0\t000A0A0A\t0104A8C0\t0003\t0\t0\t600\t00FFFFFF\t0\t0\t0\n"
    )

    def setUp(self):
        super().setUp()
        self.pretend("LINUX")
        self.enterContext(mock.patch.object(system, "PROC_NET", self.dir / "proc"))
        self.enterContext(mock.patch.object(system, "SYS_NET", self.dir / "sys"))
        self.write("proc/arp", self.ARP)
        self.write("proc/route", self.ROUTES)

    def interface(self, name: str, iflink: int, ifindex: int, devtype: str = "") -> None:
        self.write(f"sys/{name}/iflink", f"{iflink}\n")
        self.write(f"sys/{name}/ifindex", f"{ifindex}\n")
        kind = f"DEVTYPE={devtype}\n" if devtype else ""
        self.write(f"sys/{name}/uevent", f"{kind}INTERFACE={name}\nIFINDEX={ifindex}\n")

    def test_the_arp_cache_leaves_out_addresses_nobody_answered_for(self):
        self.assertEqual(
            system.arp_entries(),
            [("192.0.2.1", "00:00:5e:00:53:02"), ("192.0.2.10", "00:00:5e:00:53:01")],
        )

    def test_the_netmask_is_the_one_of_the_smallest_network_with_the_address(self):
        self.assertEqual(system.netmask("192.168.4.20"), "255.255.252.0")
        self.assertEqual(system.netmask("172.17.0.2"), "255.255.0.0")

    def test_an_address_behind_the_router_has_no_netmask(self):
        self.assertIsNone(system.netmask("10.10.10.5"))
        self.assertIsNone(system.netmask("198.51.100.7"))

    def test_no_tables_at_all(self):
        with mock.patch.object(system, "PROC_NET", self.dir / "missing"):
            self.assertEqual(system.arp_entries(), [])
            self.assertIsNone(system.netmask("192.168.4.20"))

    def test_the_host_name_has_no_domain(self):
        with mock.patch.object(system.platform, "node", return_value="solarpi.lan"):
            self.assertEqual(system.host_name(), "solarpi")

    def test_a_container_with_dockers_own_cable_is_on_a_container_network(self):
        os.environ["SOLAR_IN_DOCKER"] = "1"
        self.interface("eth0", iflink=74, ifindex=2)
        self.assertTrue(system.on_container_network("172.17.0.2"))

    def test_a_container_with_host_or_macvlan_networking_is_on_the_home_network(self):
        os.environ["SOLAR_IN_DOCKER"] = "1"
        self.interface("wlan0", iflink=3, ifindex=3, devtype="wlan")
        self.assertFalse(system.on_container_network("192.168.4.20"))
        self.interface("wlan0", iflink=2, ifindex=9, devtype="macvlan")
        self.assertFalse(system.on_container_network("192.168.4.20"))

    def test_host_networking_is_recognized_by_dockers_bridge_even_inside_another_container(self):
        os.environ["SOLAR_IN_DOCKER"] = "1"
        self.interface("eth0", iflink=74, ifindex=2)
        (self.dir / "sys" / "docker0" / "bridge").mkdir(parents=True)
        self.assertFalse(system.on_container_network("172.17.0.2"))

    def test_docker_desktops_host_networking_is_a_container_network(self):
        os.environ["SOLAR_IN_DOCKER"] = "1"
        (self.dir / "sys" / "docker0" / "bridge").mkdir(parents=True)
        self.assertTrue(system.on_container_network("192.168.65.3"))

    def test_a_computer_that_is_not_the_container_is_never_on_a_container_network(self):
        self.interface("eth0", iflink=74, ifindex=2)
        self.assertFalse(system.on_container_network("172.17.0.2"))


class WindowsTests(SystemTestCase):
    """The rows are laid out as in Microsoft's MIB_IPNETROW and MIB_IPADDRROW."""

    def setUp(self):
        super().setUp()
        self.pretend("WINDOWS")

    def library(self, **functions) -> None:
        self.enterContext(mock.patch.object(ctypes, "windll", SimpleNamespace(**functions), create=True))

    def table(self, *rows: bytes):
        """A Windows function that fills in a table of ``rows`` once the buffer it gets is big enough."""
        data = struct.pack("<I", len(rows)) + b"".join(rows)

        def fill(buffer, size, order):
            if size._obj.value < len(data):
                size._obj.value = len(data)
                return 122
            ctypes.memmove(buffer, data, len(data))
            return 0

        return fill

    def arp_row(self, address: str, mac: str, kind: int) -> bytes:
        mac_bytes = bytes.fromhex(mac.replace(":", ""))
        packed = ipaddress.IPv4Address(address).packed
        return struct.pack("<II8s4sI", 11, len(mac_bytes), mac_bytes, packed, kind)

    def address_row(self, address: str, mask: str) -> bytes:
        packed = (ipaddress.IPv4Address(address).packed, ipaddress.IPv4Address(mask).packed)
        return struct.pack("<4sI4sIIHH", packed[0], 11, packed[1], 1, 65535, 0, 1)

    def test_the_arp_cache_leaves_out_addresses_nobody_answered_for(self):
        table = self.table(
            self.arp_row("192.0.2.1", "00:00:5e:00:53:02", 3),
            self.arp_row("192.0.2.10", "00:00:5e:00:53:01", 4),
            self.arp_row("192.0.2.20", "00:00:00:00:00:00", 2),
            self.arp_row("192.0.2.30", "", 3),
        )
        self.library(iphlpapi=SimpleNamespace(GetIpNetTable=table))
        self.assertEqual(
            system.arp_entries(),
            [("192.0.2.1", "00:00:5e:00:53:02"), ("192.0.2.10", "00:00:5e:00:53:01")],
        )

    def test_a_long_arp_cache_is_read_to_the_end(self):
        rows = [self.arp_row(f"192.0.2.{n}", "00:00:5e:00:53:01", 3) for n in range(1, 255)]
        self.library(iphlpapi=SimpleNamespace(GetIpNetTable=self.table(*rows)))
        self.assertEqual(len(system.arp_entries()), 254)

    def test_an_empty_arp_cache(self):
        self.library(iphlpapi=SimpleNamespace(GetIpNetTable=lambda buffer, size, order: 232))
        self.assertEqual(system.arp_entries(), [])

    def test_netmask(self):
        table = self.table(
            self.address_row("127.0.0.1", "255.0.0.0"), self.address_row("192.168.4.20", "255.255.252.0")
        )
        self.library(iphlpapi=SimpleNamespace(GetIpAddrTable=table))
        self.assertEqual(system.netmask("192.168.4.20"), "255.255.252.0")
        self.assertIsNone(system.netmask("192.168.4.21"))

    def icu(self, name: str, error: int = 0) -> None:
        def default_time_zone(buffer, size, status):
            buffer.value = name
            status._obj.value = error
            return len(name)

        library = SimpleNamespace(icu=SimpleNamespace(ucal_getDefaultTimeZone=default_time_zone))
        self.enterContext(mock.patch.object(ctypes, "cdll", library))

    def test_time_zone(self):
        self.icu("America/Los_Angeles")
        self.assertEqual(list(system.time_zone_names()), ["America/Los_Angeles"])

    def test_no_time_zone_from_windows(self):
        for name, error in (("America/Los_Angeles", 1), ("Etc/UTC", 0)):
            with self.subTest(name=name, error=error):
                self.icu(name, error)
                self.assertEqual(list(system.time_zone_names()), [])
        self.enterContext(mock.patch.object(ctypes, "cdll", SimpleNamespace()))
        self.assertEqual(list(system.time_zone_names()), [])

    def test_the_clock_does_not_count_the_time_asleep(self):
        def query(ticks):
            ticks._obj.value = 125_000_000
            return 1

        self.library(kernel32=SimpleNamespace(QueryUnbiasedInterruptTime=query))
        self.assertEqual(system.awake_time(), 12.5)

    def test_a_port_is_taken_for_this_program_alone(self):
        sock = mock.Mock()
        self.assertTrue(system.exclusive_port(sock))
        sock.setsockopt.assert_called_once_with(0xFFFF, -5, 1)


class PortTests(SystemTestCase):
    def test_a_restarted_server_gets_its_port_back_on_macos_and_linux(self):
        for name in ("MACOS", "LINUX"):
            with self.subTest(system=name):
                self.pretend(name)
                sock = mock.Mock()
                self.assertFalse(system.exclusive_port(sock))
                sock.setsockopt.assert_not_called()


@unittest.skipIf(system.WINDOWS, "Windows has neither file, and making links there needs special rights")
class TimeZoneFileTests(SystemTestCase):
    def setUp(self):
        super().setUp()
        self.pretend("LINUX")
        self.enterContext(mock.patch.object(system, "LOCALTIME", self.dir / "localtime"))
        self.enterContext(mock.patch.object(system, "TIMEZONE_FILE", self.dir / "timezone"))

    def set_up_system(self, link: str | None = None, name: str | None = None) -> None:
        if link:
            system.LOCALTIME.symlink_to(self.write(f"zoneinfo/{link}", ""))
        if name:
            system.TIMEZONE_FILE.write_text(f"{name}\n")

    def test_the_environment_comes_first_then_the_link_then_the_file(self):
        self.set_up_system(link="Europe/Paris", name="Europe/Rome")
        self.assertEqual(list(system.time_zone_names()), ["Europe/Paris", "Europe/Rome"])
        os.environ["TZ"] = ":America/Denver"
        self.assertEqual(next(system.time_zone_names()), "America/Denver")

    def test_a_localtime_file_that_is_not_a_link_says_nothing(self):
        system.LOCALTIME.write_bytes(b"TZif")
        self.set_up_system(name="Europe/Rome")
        self.assertEqual(list(system.time_zone_names()), ["Europe/Rome"])

    def test_utc_counts_as_not_set_unless_the_environment_asks_for_it(self):
        self.set_up_system(link="Etc/UTC", name="Etc/UTC")
        self.assertEqual(list(system.time_zone_names()), [])
        os.environ["TZ"] = "UTC"
        self.assertEqual(list(system.time_zone_names()), ["UTC"])


class TimeZoneDatabaseTests(SystemTestCase):
    def test_nothing_to_say_when_python_has_one(self):
        self.assertIsNone(system.time_zone_problem())

    def test_a_missing_one_names_the_command_that_installs_it(self):
        with mock.patch.object(system, "ZoneInfo", side_effect=ZoneInfoNotFoundError("none")):
            for name, command in (("WINDOWS", "-m pip install tzdata"), ("LINUX", "sudo apt install tzdata")):
                with self.subTest(system=name):
                    self.pretend(name)
                    self.assertTrue(system.time_zone_problem().endswith(command))


class PrintingTests(unittest.TestCase):
    def test_a_character_the_console_cannot_show_becomes_a_question_mark(self):
        out = io.TextIOWrapper(io.BytesIO(), encoding="cp437", errors="strict", newline="\n")
        with mock.patch.object(system.sys, "stdout", out):
            system.never_fail_to_print()
            print("Our ☀ Solar")
        out.flush()
        self.assertEqual(out.buffer.getvalue(), b"Our ? Solar\n")

    def test_without_a_console_there_is_nothing_to_do(self):
        with mock.patch.object(system.sys, "stdout", None):
            system.never_fail_to_print()


class AdviceTests(SystemTestCase):
    """Each system gets advice that works there, and never another system's."""

    MAC_WORDS = ("Mac", "Finder", "System Settings", "Terminal,", "in Terminal")

    def advice(self) -> str:
        return "\n".join(
            (
                system.background_tip(),
                system.install_hint("opower"),
                system.certificate_hint("www.pge.com"),
                system.log_name(),
            )
        )

    def test_macos(self):
        self.pretend("MACOS")
        advice = self.advice()
        for words in ("Local Network", "python3 -m pip install opower", "Install Certificates.command"):
            self.assertIn(words, advice)

    def test_linux_installs_packages_in_a_virtual_environment(self):
        """Debian and Raspberry Pi OS refuse a plain pip install, and have venv in a package of its own."""
        self.pretend("LINUX")
        advice = self.advice()
        for words in (
            "sudo apt install python3-venv",
            "python3 -m venv .venv",
            ".venv/bin/python -m pip install opower",
            "ca-certificates",
        ):
            self.assertIn(words, advice)
        for word in self.MAC_WORDS:
            self.assertNotIn(word, advice)

    def test_windows(self):
        self.pretend("WINDOWS")
        advice = self.advice()
        for words in ("Windows Security", "pythonw.exe", "-m pip install opower", "https://www.pge.com"):
            self.assertIn(words, advice)
        for word in self.MAC_WORDS:
            self.assertNotIn(word, advice)

    def test_a_container_points_at_its_settings_and_at_dockers_log(self):
        self.pretend("LINUX")
        os.environ["SOLAR_IN_DOCKER"] = "1"
        self.assertIn("PVS_HOST", system.background_tip())
        self.assertEqual(system.log_name(), "docker compose logs")


if __name__ == "__main__":
    unittest.main()
