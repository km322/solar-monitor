"""Finding the PVS on the network by its no-login identity."""

import ipaddress
import unittest
from unittest import mock

from solar_monitor import discover
from solar_monitor.dev.mockpvs import MockPVS
from tests.helpers import closed_port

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


class MacAddressTests(unittest.TestCase):
    """MAC addresses and the ARP cache. Addresses are documentation values (RFC 7042, RFC 5737)."""

    def test_normalizes_mac_addresses(self):
        for text in ("00:00:5e:00:53:01", "00-00-5E-00-53-01", " 00:00:5e:00:53:01 ", "0:0:5e:0:53:1"):
            self.assertEqual(discover.normalize_mac(text), "00:00:5e:00:53:01")

    def test_rejects_anything_else(self):
        for text in ("", "00:00:5e:00:53", "00:00:5e:00:53:01:02", "zz:00:5e:00:53:01", "00005e005301"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                discover.normalize_mac(text)

    def test_parses_arp_output(self):
        output = (
            "? (192.0.2.1) at 00:00:5e:00:53:02 on en1 ifscope [ethernet]\n"
            "? (192.0.2.10) at 0:0:5e:0:53:1 on en1 ifscope [ethernet]\n"
            "? (192.0.2.20) at (incomplete) on en1 ifscope [ethernet]\n"
            "? (192.0.2.30) at 00:00:5e:00:53:03:04 on en1 ifscope [ethernet]\n"
        )
        self.assertEqual(
            discover.parse_arp(output),
            {"192.0.2.1": "00:00:5e:00:53:02", "192.0.2.10": "00:00:5e:00:53:01"},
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

    def test_arp_table_sweeps_only_when_asked(self):
        output = "? (192.0.2.10) at 00:00:5e:00:53:01 on en1 ifscope [ethernet]\n"
        with (
            mock.patch.object(discover, "sweep_arp") as sweep,
            mock.patch.object(discover, "_command_output", return_value=output),
        ):
            self.assertEqual(discover.arp_table(), {"192.0.2.10": "00:00:5e:00:53:01"})
            sweep.assert_not_called()
            discover.arp_table(refresh=True)
            sweep.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
