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


if __name__ == "__main__":
    unittest.main()
