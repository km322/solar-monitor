"""Finding the PVS on the network, by scanning and by its MAC address."""

import ipaddress
import unittest
from unittest import mock

from solar_monitor import discover, system
from solar_monitor.dev.mockpvs import MockPVS
from tests.helpers import Clock, closed_port

OTHER_SERIAL = "Z9999"
LOOPBACK = ipaddress.IPv4Network("127.0.0.1/32")


class DiscoveryTests(unittest.TestCase):
    def test_finds_pvs_and_flags_serial_match_without_logging_in(self):
        with MockPVS() as pvs:
            port = int(pvs.address.rsplit(":", 1)[1])
            match = discover.find_pvs("T0001", LOOPBACK, port=port)
            mismatch = discover.find_pvs(OTHER_SERIAL, LOOPBACK, port=port)
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual([(a, ok) for a, _, ok in match], [(pvs.address, True)])
        self.assertEqual([(a, ok) for a, _, ok in mismatch], [(pvs.address, False)])

    def test_a_device_that_is_not_a_pvs_is_left_out(self):
        with MockPVS() as device:
            device.state.variables["/sys/info/model"] = "Router"
            self.assertIsNone(discover.probe(device.address, None))
            del device.state.variables["/sys/info/model"]
            self.assertIsNone(discover.probe(device.address, None))

    def test_nothing_listening_finds_nothing(self):
        self.assertEqual(discover.find_pvs(None, LOOPBACK, port=closed_port()), [])

    def test_no_network_finds_nothing(self):
        with mock.patch.object(discover, "local_network", return_value=None):
            self.assertEqual(discover.find_pvs(None), [])

    def test_a_huge_network_scans_only_the_first_hosts(self):
        scanned = []

        def port_open(host, port, timeout):
            scanned.append(host)
            return False

        with mock.patch.object(discover, "tcp_open", port_open):
            discover.find_pvs(None, ipaddress.IPv4Network("10.0.0.0/8"))
        self.assertEqual(len(scanned), discover.MAX_SCAN_HOSTS)
        self.assertEqual(scanned[0], "10.0.0.1")


class LocalNetworkTests(unittest.TestCase):
    def network(self, ip, netmask):
        with (
            mock.patch.object(discover, "local_ipv4", return_value=ip),
            mock.patch.object(system, "netmask", return_value=netmask),
        ):
            return discover.local_network()

    def test_it_is_as_big_as_the_system_says_or_else_the_usual_size(self):
        network = self.network("192.168.4.20", "255.255.252.0")
        self.assertEqual(network, ipaddress.IPv4Network("192.168.4.0/22"))
        self.assertEqual(self.network("192.168.4.20", None), ipaddress.IPv4Network("192.168.4.0/24"))

    def test_without_an_address_there_is_none(self):
        self.assertIsNone(self.network(None, None))


class MacAddressTests(unittest.TestCase):
    """The addresses are documentation values (RFC 7042 and RFC 5737)."""

    def test_normalizes_mac_addresses(self):
        for text in ("00:00:5e:00:53:01", "00-00-5E-00-53-01", " 00:00:5e:00:53:01 ", "0:0:5e:0:53:1"):
            self.assertEqual(discover.normalize_mac(text), "00:00:5e:00:53:01")

    def test_rejects_anything_else(self):
        for text in ("", "00:00:5e:00:53", "00:00:5e:00:53:01:02", "zz:00:5e:00:53:01", "00005e005301"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                discover.normalize_mac(text)

    def test_the_arp_table_has_normal_mac_addresses_and_skips_anything_else(self):
        entries = [
            ("192.0.2.1", "00:00:5e:00:53:02"),
            ("192.0.2.10", "0:0:5e:0:53:1"),
            ("192.0.2.30", "00:00:5e:00:53:03:04"),
        ]
        with mock.patch.object(system, "arp_entries", return_value=entries):
            self.assertEqual(
                discover.arp_table(), {"192.0.2.1": "00:00:5e:00:53:02", "192.0.2.10": "00:00:5e:00:53:01"}
            )

    def test_sweep_sends_one_packet_to_every_address(self):
        sent = []
        sock = mock.MagicMock()
        sock.__enter__.return_value.sendto.side_effect = lambda data, target: sent.append(target)
        with (
            mock.patch.object(discover.socket, "socket", return_value=sock),
            mock.patch.object(discover.time, "sleep"),
        ):
            discover.sweep_arp(ipaddress.IPv4Network("192.0.2.0/30"))
        self.assertEqual(sent, [("192.0.2.1", 9), ("192.0.2.2", 9)])

    def test_a_sweep_catches_up_after_sleeps_that_took_too_long(self):
        """Where no sleep is shorter than 15 ms, 1022 addresses still take about a second."""
        clock = Clock(0.0)
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            clock.now += max(seconds, 0.015) if seconds else 0.0

        with (
            mock.patch.object(discover.socket, "socket"),
            mock.patch.object(discover.time, "sleep", sleep),
            mock.patch.object(discover.time, "perf_counter", clock),
        ):
            discover.sweep_arp(ipaddress.IPv4Network("10.0.0.0/22"))
        self.assertEqual(sleeps.pop(), discover.ARP_REPLY_WAIT_SECONDS)
        self.assertEqual(len(sleeps), 1022)
        self.assertAlmostEqual(clock.now - discover.ARP_REPLY_WAIT_SECONDS, 1.022, delta=0.02)

    def test_arp_table_sweeps_only_when_asked(self):
        with (
            mock.patch.object(discover, "sweep_arp") as sweep,
            mock.patch.object(system, "arp_entries", return_value=[("192.0.2.10", "00:00:5e:00:53:01")]),
        ):
            self.assertEqual(discover.arp_table(), {"192.0.2.10": "00:00:5e:00:53:01"})
            sweep.assert_not_called()
            discover.arp_table(refresh=True)
            sweep.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
