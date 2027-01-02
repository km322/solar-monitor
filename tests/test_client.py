"""The PVS client: what it may send, reply limits, logins, sessions that end, errors and night."""

import itertools
import socket
import ssl
import threading
import time
import unittest
from collections.abc import Iterable
from contextlib import contextmanager, suppress
from pathlib import Path
from unittest import mock

from solar_monitor import pvs
from solar_monitor.dev import mockpvs
from solar_monitor.dev.mockpvs import MockPVS, MockPVSState
from solar_monitor.pvs import (
    SESSION_REFRESH_SECONDS,
    SESSION_TRUST_SECONDS,
    PVSAuthError,
    PVSClient,
    PVSHTTPError,
    PVSIdentityError,
    PVSUnreachable,
    Response,
    check_allowed_request,
)
from tests.helpers import Clock, closed_port

OTHER_SERIAL = "ZT000000000000Z9999"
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


@contextmanager
def replying(pieces: Iterable[bytes], pause: float = 0.0):
    """The address of a device that answers one request with ``pieces``, each after ``pause`` seconds."""
    stop = threading.Event()

    def answer():
        connection, _ = server.accept()
        with mockpvs.tls_context().wrap_socket(connection, server_side=True) as tls:
            tls.recv(4096)
            try:
                for piece in pieces:
                    if stop.wait(pause):
                        return
                    tls.sendall(piece)
            except OSError:
                return

    with socket.create_server(("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        try:
            yield f"127.0.0.1:{server.getsockname()[1]}"
        finally:
            stop.set()
            thread.join(timeout=5)


class ReplyLimitTests(unittest.TestCase):
    STATUS_LINE = b"HTTP/1.1 200 OK\r\n"

    def test_a_huge_reply_is_cut_off(self):
        flood = itertools.repeat(b"x" * 65536, pvs.MAX_REPLY_BYTES // 65536 + 2)
        with (
            replying(itertools.chain([self.STATUS_LINE + b"\r\n"], flood)) as address,
            self.assertRaisesRegex(PVSUnreachable, "larger than"),
        ):
            PVSClient(address).public_info()

    def test_a_reply_that_trickles_in_is_cut_off_at_the_deadline(self):
        for part, start, trickle in (
            ("headers", self.STATUS_LINE, b"X-Slow: 1\r\n"),
            ("body", self.STATUS_LINE + b"\r\n", b"x"),
        ):
            pieces = itertools.chain([start], itertools.repeat(trickle, 60))
            with self.subTest(part=part), replying(pieces, pause=0.05) as address:
                started = time.monotonic()
                with self.assertRaisesRegex(PVSUnreachable, "too long|timed out"):
                    PVSClient(address, timeout=0.3).public_info()
                waited = time.monotonic() - started
                self.assertGreater(waited, 0.3, "each step was in time, so only the deadline ends it")
                self.assertLess(waited, pvs.REPLY_DEADLINE_FACTOR * 0.3 + 1.0)


class LoginReplyTests(unittest.TestCase):
    def test_the_session_comes_from_the_cookie_or_else_from_the_body(self):
        for cookies, body, session in (
            (["session=abc; Secure; HttpOnly"], b"{}", "abc"),
            (["other=1", "session=abc"], b'{"session": "xyz"}', "abc"),
            ([], b'{"session": "xyz"}', "xyz"),
            (["session="], b'{"session": ""}', None),
            ([], b'{"session": "a\\nb"}', None),
            ([], b"[]", None),
            ([], b"<html>", None),
        ):
            with self.subTest(cookies=cookies, body=body):
                self.assertEqual(pvs._session_from(Response(200, body, cookies)), session)

    def test_a_reply_nested_too_deep_is_not_json(self):
        with self.assertRaisesRegex(ValueError, "nested too deep"):
            Response(200, b"[" * 200_000, []).json()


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

    def test_an_unreadable_identity_is_reported_without_the_serial_in_it(self):
        body = b'[{"name": "/sys/info/serialnum", "value": "ZT000000000000T0001"}]'
        with (
            mock.patch.object(PVSClient, "_send", return_value=Response(200, body, [])),
            self.assertRaisesRegex(PVSHTTPError, "unreadable reply") as caught,
        ):
            self.client.public_info()
        self.assertNotIn("T0001", str(caught.exception))

    def test_a_rejected_password_is_an_auth_error(self):
        wrong = mock.PropertyMock(return_value="WRONG")
        with mock.patch.object(MockPVSState, "password", wrong), self.assertRaises(PVSAuthError):
            self.client.login()
        self.assertEqual(self.mock.state.login_attempts, 1)

    def test_a_missing_or_too_short_serial_is_an_auth_error_not_a_crash(self):
        for serial in (None, "T001"):
            with self.subTest(serial=serial), self.assertRaises(PVSAuthError):
                PVSClient(self.mock.address, serial).livedata()
        self.assertEqual(self.mock.state.login_attempts, 0)

    def test_last_five_characters_are_enough_to_log_in(self):
        client = PVSClient(self.mock.address, "T0001")
        self.assertTrue(client.check_session())

    def test_authenticated_reads_log_in_automatically(self):
        live = self.client.livedata()
        self.assertEqual(live["/sys/livedata/pv_p"], "2.971486")
        self.assertEqual(self.mock.state.login_attempts, 1)

    def test_expired_session_answered_with_401_triggers_one_relogin(self):
        self.client.livedata()
        self.mock.state.expire_sessions()
        self.assertIn("/sys/livedata/pv_en", self.client.livedata())
        self.assertEqual(self.mock.state.login_attempts, 2)

    def test_expired_session_answered_by_hiding_data_triggers_one_relogin(self):
        self.mock.state.unauth_mode = "filter"
        self.client.livedata()
        self.mock.state.expire_sessions()
        self.clock.now += SESSION_TRUST_SECONDS + 1
        self.assertEqual(len(self.client.inverters()), 2)
        self.assertEqual(self.mock.state.login_attempts, 2)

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
        self.assertEqual(self.mock.state.login_attempts, 1)
        self.clock.now += 2
        self.client.livedata()
        self.assertEqual(self.mock.state.login_attempts, 2)

    def test_single_500_or_403_recovers_after_relogin(self):
        for status in (500, 403):
            with self.subTest(status=status):
                self.client.livedata()
                before = self.mock.state.login_attempts
                self.mock.state.vars_queue = [status]
                self.assertIn("/sys/livedata/pv_p", self.client.livedata())
                self.assertEqual(self.mock.state.login_attempts, before + 1)

    def test_persistent_500_gives_up_after_one_relogin(self):
        """The read, the serial check before the new login (which succeeds), and the read again."""
        self.client.livedata()
        self.mock.state.vars_queue = [500, None, 500]
        with self.assertRaises(PVSHTTPError):
            self.client.livedata()
        self.assertEqual(self.mock.state.login_attempts, 2)

    def test_a_device_that_does_not_tell_its_serial_never_gets_the_password(self):
        self.mock.state.vars_status = 500
        with self.assertRaises(PVSHTTPError):
            self.client.livedata()
        self.assertEqual(self.mock.state.login_attempts, 0)

    def test_empty_200_triggers_one_relogin(self):
        self.client.livedata()
        self.clock.now += SESSION_TRUST_SECONDS + 1
        self.mock.state.vars_queue = ["empty"]
        self.assertIn("/sys/livedata/pv_p", self.client.livedata())
        self.assertEqual(self.mock.state.login_attempts, 2)

    def test_the_serial_is_checked_before_every_login_including_the_automatic_ones(self):
        self.client.livedata()
        self.mock.state.expire_sessions()
        self.client.livedata()
        self.mock.state.vars_queue = [500]
        self.client.livedata()
        self.clock.now += SESSION_REFRESH_SECONDS + 1
        self.client.livedata()
        paths = [path for _, path in self.mock.state.requests]
        logins = [at for at, path in enumerate(paths) if path == "/auth?login"]
        self.assertEqual(len(logins), 4)
        for at in logins:
            self.assertIn("/sys/info/serialnum", paths[at - 1])

    def test_a_device_that_takes_over_the_address_never_gets_the_password(self):
        self.client.livedata()
        self.mock.state.expire_sessions()
        self.mock.state.variables["/sys/info/serialnum"] = OTHER_SERIAL
        with self.assertRaisesRegex(PVSIdentityError, "not sending the password"):
            self.client.livedata()
        self.assertEqual(self.mock.state.login_attempts, 1)

    def test_devices(self):
        self.assertEqual(len(self.client.inverters()), 2)
        self.assertEqual(len(self.client.meters()), 2)

    def test_no_inverters_at_night_without_extra_logins(self):
        self.mock.state.night = True
        self.client.gateway()
        self.assertEqual(self.client.inverters(), [])
        self.assertEqual(self.mock.state.login_attempts, 1)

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

    def test_the_gate_runs_before_a_connection_is_created(self):
        with mock.patch("http.client.HTTPSConnection") as connection:
            for path in REFUSED_PATHS:
                with self.subTest(path=path), self.assertRaises(ValueError):
                    self.client._send(path, {})
        connection.assert_not_called()

    def test_traffic_log_sees_allowed_requests_so_refusal_tests_are_meaningful(self):
        self.client.livedata()
        self.assertIn(("GET", "/auth?login"), self.mock.state.requests)
        self.assertGreaterEqual(self.mock.state.connections, 2)

    def test_the_client_only_ever_sends_get(self):
        source = Path(pvs.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count(".request("), 1)
        self.assertIn('connection.request("GET", path', source)
        self.assertEqual(source.count("check_allowed_request(path)"), 1)

    def test_list_format_responses_are_understood(self):
        self.assertEqual(self.client.vars("name=/sys/info/model"), {"/sys/info/model": "PVS6"})

    def test_a_variable_the_pvs_does_not_have_does_not_hide_the_others(self):
        for name in ("/sys/info/flash_usage", "/sys/info/sw_rev"):
            del self.mock.state.variables[name]
        self.assertEqual(self.client.gateway()["/sys/info/sys_type"], "PV-only")
        self.assertEqual(set(self.client.public_info()), {"/sys/info/serialnum", "/sys/info/model"})

    def test_tls_failure_is_retried_once_with_lenient_settings(self):
        reply = Response(200, b'{"/sys/info/model": "PVS6"}', [])
        offered = []

        def send(client, path, headers):
            offered.append({cipher["name"] for cipher in client._tls_context().get_ciphers()})
            if len(offered) == 1:
                raise ssl.SSLError("handshake failed")
            return reply

        with mock.patch.object(PVSClient, "_send", autospec=True, side_effect=send):
            self.assertEqual(self.client.public_info(), {"/sys/info/model": "PVS6"})
        strict, lenient = offered
        self.assertLess(strict, lenient)

    def test_tls_failure_with_lenient_settings_is_unreachable(self):
        self.client._lenient_tls = True
        with (
            mock.patch.object(PVSClient, "_send", side_effect=ssl.SSLError("handshake failed")) as send,
            self.assertRaises(PVSUnreachable),
        ):
            self.client.public_info()
        send.assert_called_once()

    def test_unreachable_host(self):
        client = PVSClient(f"127.0.0.1:{closed_port()}", "T0001", timeout=2)
        self.assertFalse(client.tcp_reachable(timeout=1))
        with self.assertRaises(PVSUnreachable):
            client.public_info()

    def test_non_tls_service_is_unreachable_not_a_crash(self):
        """It is asked twice: the second time with the TLS settings for an old server.

        The server reads all it is sent, because closing before that can cut off its answer.
        """

        def serve():
            for _ in range(2):
                connection, _ = server.accept()
                with connection, suppress(OSError):
                    connection.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                    connection.shutdown(socket.SHUT_WR)
                    while connection.recv(4096):
                        pass

        with socket.create_server(("127.0.0.1", 0)) as server:
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            with self.assertRaises(PVSUnreachable):
                PVSClient(f"127.0.0.1:{server.getsockname()[1]}", timeout=3).public_info()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
