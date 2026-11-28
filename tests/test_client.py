"""Client behavior against the practice PVS: login, session expiry, errors, night, unreachable."""

import socket
import threading
import unittest
from pathlib import Path
from unittest import mock

from solar_monitor import pvs
from solar_monitor.dev.mockpvs import MockPVS
from solar_monitor.pvs import (
    SESSION_REFRESH_SECONDS,
    SESSION_TRUST_SECONDS,
    PVSAuthError,
    PVSClient,
    PVSHTTPError,
    PVSUnreachable,
    check_allowed_request,
)
from tests.helpers import Clock, closed_port

ALLOWED_PATHS = (
    "/auth?login",
    "/vars?name=/sys/info/model&fmt=obj",
    "/vars?match=/sys/livedata/&fmt=obj",
)
REFUSED_PATHS = (
    "/vars?set=/sys/telemetryws/enable=1",
    "/vars?name=/sys/info/model&set=/ess/config/x=1",
    "/cgi-bin/dl_cgi/devices/list",
    "/cgi-bin/dl_cgi/firmware/upgrade",
    "/cgi-bin/dl_cgi?Command=Start",
    "/auth?logout",
    "/",
    "/vars?",
    "/auth?login&x=1",
    "/vars?NAME=x",
)


class GateTests(unittest.TestCase):
    def test_only_login_and_plain_reads_pass_the_gate(self):
        for path in ALLOWED_PATHS:
            with self.subTest(path=path):
                check_allowed_request(path)
        for path in REFUSED_PATHS:
            with self.subTest(path=path), self.assertRaises(ValueError):
                check_allowed_request(path)


class MockPVSTests(unittest.TestCase):
    def test_stop_without_start_returns(self):
        thread = threading.Thread(target=MockPVS().stop, daemon=True)
        thread.start()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock = MockPVS().start()

    @classmethod
    def tearDownClass(cls):
        cls.mock.stop()

    def setUp(self):
        self.mock.state.reset()
        self.clock = Clock()
        self.client = PVSClient(self.mock.address, self.mock.state.serial, clock=self.clock)

    def pvs_traffic(self):
        """What the practice PVS has seen so far: requests, connections and login attempts."""
        state = self.mock.state
        return list(state.requests), state.connections, state.login_attempts

    def test_identity_is_readable_without_logging_in(self):
        info = PVSClient(self.mock.address).public_info()
        self.assertEqual(info["/sys/info/model"], "PVS6")
        self.assertEqual(info["/sys/info/serialnum"], "ZT000000000000T0001")
        self.assertEqual(self.mock.state.login_attempts, 0)

    def test_wrong_password_is_rejected(self):
        with self.assertRaises(PVSAuthError):
            PVSClient(self.mock.address, "WRONG").login()

    def test_too_short_serial_is_an_auth_error_not_a_crash(self):
        with self.assertRaises(PVSAuthError):
            PVSClient(self.mock.address, "T001").login()
        self.assertEqual(self.mock.state.login_attempts, 0)

    def test_last_five_characters_are_enough_to_log_in(self):
        client = PVSClient(self.mock.address, "T0001")
        self.assertTrue(client.check_session())

    def test_authenticated_reads_log_in_automatically(self):
        live = self.client.livedata()
        self.assertEqual(live["/sys/livedata/pv_p"], "2.971486")
        self.assertEqual(self.client.login_count, 1)

    def test_expired_session_answered_with_401_triggers_one_relogin(self):
        self.client.livedata()
        self.mock.state.expire_sessions()
        self.assertIn("/sys/livedata/pv_en", self.client.livedata())
        self.assertEqual(self.client.login_count, 2)

    def test_expired_session_answered_by_hiding_data_triggers_one_relogin(self):
        self.mock.state.unauth_mode = "filter"
        self.client.livedata()
        self.mock.state.expire_sessions()
        self.clock.now += SESSION_TRUST_SECONDS + 1
        self.assertEqual(len(self.client.inverters()), 2)
        self.assertEqual(self.client.login_count, 2)

    def test_session_not_accepted_is_reported_by_check_session(self):
        self.mock.state.unauth_mode = "filter"
        self.mock.state.session_ttl = -1
        with self.assertRaises(PVSAuthError):
            self.client.check_session()

    def test_session_is_refreshed_just_before_the_five_minute_expiry(self):
        self.assertLess(SESSION_REFRESH_SECONDS, 300)
        self.client.livedata()
        self.clock.now += SESSION_REFRESH_SECONDS - 1
        self.client.livedata()
        self.assertEqual(self.client.login_count, 1)
        self.clock.now += 2
        self.client.livedata()
        self.assertEqual(self.client.login_count, 2)

    def test_single_500_or_403_recovers_after_relogin(self):
        for status in (500, 403):
            with self.subTest(status=status):
                self.client.livedata()
                before = self.client.login_count
                self.mock.state.vars_queue = [status]
                self.assertIn("/sys/livedata/pv_p", self.client.livedata())
                self.assertEqual(self.client.login_count, before + 1)

    def test_persistent_500_gives_up_after_one_relogin(self):
        self.client.livedata()
        self.mock.state.login_attempts = 0
        self.mock.state.vars_status = 500
        with self.assertRaises(PVSHTTPError):
            self.client.livedata()
        self.assertEqual(self.mock.state.login_attempts, 1)

    def test_empty_200_triggers_one_relogin(self):
        self.client.livedata()
        self.clock.now += SESSION_TRUST_SECONDS + 1
        self.mock.state.vars_queue = ["empty"]
        self.assertIn("/sys/livedata/pv_p", self.client.livedata())
        self.assertEqual(self.client.login_count, 2)

    def test_devices(self):
        self.assertEqual(len(self.client.inverters()), 2)
        self.assertEqual(len(self.client.meters()), 2)

    def test_no_inverters_at_night_without_extra_logins(self):
        self.mock.state.night = True
        self.client.gateway()
        self.assertEqual(self.client.inverters(), [])
        self.assertEqual(self.client.login_count, 1)

    def test_missing_livedata_returns_empty(self):
        variables = self.mock.state.variables
        for name in [n for n in variables if n.startswith("/sys/livedata/")]:
            del variables[name]
        self.client.gateway()
        self.assertEqual(self.client.livedata(), {})

    def test_write_queries_are_refused_before_anything_is_sent(self):
        before = self.pvs_traffic()
        for query in (
            "set=/sys/telemetryws/enable=1",
            "name=/sys/info/model&set=/x=1",
            "clearcache=a",
            "cache=a",
        ):
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.client.vars(query)
        self.assertEqual(self.pvs_traffic(), before)

    def test_only_read_requests_can_reach_the_pvs(self):
        before = self.pvs_traffic()
        for path in REFUSED_PATHS:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.client._send(path, {})
        self.assertEqual(self.pvs_traffic(), before)

    def test_the_gate_runs_before_a_connection_is_created(self):
        with mock.patch("http.client.HTTPSConnection") as connection:
            for path in REFUSED_PATHS:
                with self.subTest(path=path), self.assertRaises(ValueError):
                    self.client._send(path, {})
        connection.assert_not_called()

    def test_allowed_requests_are_logged_by_the_practice_pvs(self):
        self.client.livedata()
        self.assertIn(("GET", "/auth?login"), self.mock.state.requests)
        self.assertGreaterEqual(self.mock.state.connections, 2)

    def test_the_client_only_ever_sends_get(self):
        source = Path(pvs.__file__).read_text()
        self.assertEqual(source.count(".request("), 1)
        self.assertIn('connection.request("GET", path', source)
        self.assertEqual(source.count("check_allowed_request(path)"), 1)

    def test_list_format_responses_are_understood(self):
        self.assertEqual(self.client.vars("name=/sys/info/model"), {"/sys/info/model": "PVS6"})

    def test_gateway_values(self):
        self.assertEqual(self.client.gateway()["/sys/info/sys_type"], "PV-only")

    def test_unreachable_host(self):
        client = PVSClient(f"127.0.0.1:{closed_port()}", "T0001", timeout=2)
        self.assertFalse(client.tcp_reachable(timeout=1))
        with self.assertRaises(PVSUnreachable):
            client.public_info()

    def test_non_tls_service_is_unreachable_not_a_crash(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]

        def serve():
            for _ in range(2):
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                with conn:
                    conn.recv(1024)
                    conn.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            with self.assertRaises(PVSUnreachable):
                PVSClient(f"127.0.0.1:{port}", timeout=3).public_info()
        finally:
            server.close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
