"""The live numbers: sharing an answer, leaving a failing PVS alone, old data, and who gets the password."""

import json
import threading
import time
import unittest

from solar_monitor.dev.mockpvs import MockPVS
from solar_monitor.live import LIVE_TIMEOUT, LiveFeed
from solar_monitor.pvs import (
    SESSION_REFRESH_SECONDS,
    PVSClient,
    PVSUnreachable,
    Response,
    check_allowed_request,
)
from tests.helpers import Clock

WALL = 1_800_000_000
SERIAL = "ZT01234567890ABCDE"
OTHER_SERIAL = "ZT0000000000099999"


def livedata(ts=WALL, pv="3.25", net="-1.10", load="2.15"):
    values = {"/sys/livedata/time": str(ts), "/sys/livedata/pv_p": pv, "/sys/livedata/net_p": net}
    if load is not None:
        values["/sys/livedata/site_load_p"] = load
    return values


def reply(status: int, body=b"", cookies=()) -> Response:
    return Response(status, body if isinstance(body, bytes) else json.dumps(body).encode(), list(cookies))


class FakeClient(PVSClient):
    """A real ``PVSClient`` (serial checks, logins, re-logins) that asks its factory, not the network."""

    def __init__(self, factory, host, serial, timeout):
        super().__init__(host, serial, timeout=timeout, clock=factory.clock)
        self.factory = factory

    def _send(self, path, headers):
        check_allowed_request(path)
        return self.factory.answer(path, headers)


class FakeFactory:
    """Builds the feed's clients and plays the device at the PVS's address.

    That is the PVS until ``put_device`` puts another there. ``logins`` has the serial that the
    device reported when each password arrived.
    """

    def __init__(self, clock):
        self.clock = clock
        self.built = []
        self.requests = 0
        self.identity_checks = 0
        self.logins = []
        self.in_flight = 0
        self.most_in_flight = 0
        self.gate = None
        self.reply = livedata()
        self.put_device()

    def put_device(self, reported_serial=SERIAL, identity_status=200, login_status=200, vars_status=200):
        """Put a device at the PVS's address, by default the PVS."""
        self.reported_serial = reported_serial
        self.identity_status, self.login_status, self.vars_status = identity_status, login_status, vars_status

    def __call__(self, host, serial, timeout):
        self.built.append(host)
        return FakeClient(self, host, serial, timeout)

    def answer(self, path, headers):
        if path == "/auth?login":
            self.logins.append(self.reported_serial)
            if self.login_status != 200:
                return reply(self.login_status)
            return reply(200, {}, ["session=s1; Secure; HttpOnly"])
        if "Cookie" not in headers:
            self.identity_checks += 1
            if self.identity_status != 200:
                return reply(self.identity_status)
            return reply(200, {"/sys/info/serialnum": self.reported_serial, "/sys/info/model": "PVS6"})
        return self.live_reply()

    def live_reply(self):
        self.requests += 1
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        try:
            if self.gate is not None:
                self.gate.wait(5)
            if isinstance(self.reply, Exception):
                raise self.reply
            if self.vars_status == "unreadable":
                return reply(200, b"<html>Sign in</html>")
            if self.vars_status != 200:
                return reply(self.vars_status)
            return reply(200, self.reply)
        finally:
            self.in_flight -= 1


class LiveFeedTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(100.0)
        self.wall = Clock(WALL + 2)
        self.factory = FakeFactory(self.clock)
        self.host = "192.168.4.75"

    def feed(self):
        return LiveFeed(
            lambda: self.host, SERIAL, clock=self.clock, client_factory=self.factory, wall_clock=self.wall
        )

    def test_a_reading_is_worded_like_the_home_screen(self):
        self.assertEqual(
            self.feed().read(),
            {
                "ok": True,
                "ts": WALL,
                "solar_kw": 3.25,
                "home_kw": 2.15,
                "grid_kw": 1.1,
                "grid_direction": "exporting",
                "state": "producing",
                "message": "Solar is powering your home and exporting to the grid.",
                "home_below_zero": False,
            },
        )
        self.assertEqual(self.factory.built, [self.host])
        self.assertEqual(self.factory.requests, 1)

    def test_the_client_uses_a_short_timeout(self):
        feed = self.feed()
        feed.read()
        self.assertEqual(feed._client.timeout, LIVE_TIMEOUT)

    def test_answers_are_reused_for_the_cache_window(self):
        feed = self.feed()
        feed.read()
        self.clock.now += 3.9
        self.factory.reply = livedata(pv="1.00")
        self.assertEqual(feed.read()["solar_kw"], 3.25)
        self.assertEqual(self.factory.requests, 1)
        self.clock.now += 0.2
        self.assertEqual(feed.read()["solar_kw"], 1.0)
        self.assertEqual(self.factory.requests, 2)

    def test_callers_at_the_same_time_share_one_request(self):
        feed = self.feed()
        self.factory.gate = threading.Event()
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(feed.read())) for _ in range(8)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 5
        while self.factory.requests == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        self.factory.gate.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(self.factory.requests, 1)
        self.assertEqual(self.factory.most_in_flight, 1)
        self.assertEqual(len(answers), 8)
        self.assertTrue(all(answer["ok"] for answer in answers))

    def test_after_a_failure_the_pvs_is_left_alone_for_a_while(self):
        feed = self.feed()
        self.factory.reply = PVSUnreachable("timed out")
        self.assertEqual(feed.read(), {"ok": False})
        self.factory.reply = livedata()
        for later in (5, 29.9):
            self.clock.now = 100.0 + later
            self.assertEqual(feed.read(), {"ok": False})
        self.assertEqual(self.factory.requests, 1)
        self.clock.now = 100.0 + 30.1
        self.assertTrue(feed.read()["ok"])
        self.assertEqual(self.factory.requests, 2)

    def test_a_pvs_without_live_data_is_left_alone_for_a_while(self):
        feed = self.feed()
        self.assertTrue(feed.read()["ok"])
        self.factory.reply = {}
        for _ in range(12):
            self.clock.now += 5
            self.assertEqual(feed.read(), {"ok": False})
        asked = self.factory.requests + len(self.factory.logins) + self.factory.identity_checks
        self.assertLessEqual(asked, 12)

    def test_a_failure_is_only_logged_at_debug_level_and_never_raised(self):
        feed = self.feed()
        self.factory.reply = RuntimeError("surprise")
        with self.assertLogs("solar_monitor.live", "DEBUG") as logs:
            self.assertEqual(feed.read(), {"ok": False})
        self.assertTrue(all(line.startswith("DEBUG:") for line in logs.output), logs.output)

    def test_a_failure_rebuilds_the_client(self):
        feed = self.feed()
        self.factory.reply = PVSUnreachable("timed out")
        feed.read()
        self.factory.reply = livedata()
        self.clock.now += 31
        feed.read()
        self.assertEqual(self.factory.built, [self.host, self.host])

    def test_a_new_address_gets_a_new_client(self):
        feed = self.feed()
        feed.read()
        self.clock.now += 5
        feed.read()
        self.assertEqual(self.factory.built, [self.host])
        self.host = "192.168.4.80"
        self.clock.now += 5
        self.assertTrue(feed.read()["ok"])
        self.assertEqual(self.factory.built, ["192.168.4.75", "192.168.4.80"])

    def test_no_address_yet_is_not_live_and_asks_nothing(self):
        self.host = None
        self.assertEqual(self.feed().read(), {"ok": False})
        self.assertEqual(self.factory.built, [])

    def test_another_device_at_the_address_never_gets_the_password(self):
        self.factory.put_device(reported_serial=OTHER_SERIAL)
        self.assertEqual(self.feed().read(), {"ok": False})
        self.assertEqual((self.factory.logins, self.factory.requests), ([], 0))

    def test_identity_is_checked_before_each_login_not_each_reading(self):
        feed = self.feed()
        feed.read()
        self.assertEqual((self.factory.identity_checks, self.factory.logins), (1, [SERIAL]))
        self.clock.now += SESSION_REFRESH_SECONDS / 2
        feed.read()
        self.assertEqual((self.factory.identity_checks, len(self.factory.logins)), (1, 1))
        self.clock.now += SESSION_REFRESH_SECONDS / 2 + 1
        feed.read()
        self.assertEqual((self.factory.identity_checks, self.factory.logins), (2, [SERIAL, SERIAL]))

    def test_a_device_that_takes_over_the_address_mid_session_never_gets_the_password(self):
        """Its refusal makes the client log in again by itself, long before the session would end."""
        takeovers = {
            "refuses everything": dict(identity_status=401, login_status=401, vars_status=401),
            "another serial, 403": dict(vars_status=403),
            "another serial, 500": dict(vars_status=500),
            "another serial, a web page": dict(vars_status="unreadable"),
        }
        for name, answers in takeovers.items():
            with self.subTest(name):
                self.factory = FakeFactory(self.clock)
                feed = self.feed()
                self.assertTrue(feed.read()["ok"])
                self.factory.put_device(reported_serial=OTHER_SERIAL, **answers)
                self.clock.now += 60
                self.assertEqual(feed.read(), {"ok": False})
                self.assertEqual(self.factory.logins, [SERIAL], "the password went only to the PVS")
                self.factory.put_device()
                self.clock.now += 31
                self.assertTrue(feed.read()["ok"], "the PVS is read again once it is back")
                self.assertEqual(self.factory.logins, [SERIAL, SERIAL])

    def test_old_live_data_is_not_live(self):
        feed = self.feed()
        self.factory.reply = livedata(ts=WALL - 120)
        self.assertEqual(feed.read(), {"ok": False})
        self.clock.now += 5
        self.factory.reply = livedata(ts=WALL - 50)
        self.assertTrue(feed.read()["ok"])

    def test_milliseconds_reading_times_are_understood(self):
        self.factory.reply = livedata(ts=WALL * 1000)
        self.assertEqual(self.feed().read()["ts"], WALL)

    def test_missing_values(self):
        cases = (
            ({}, {"ok": False}),
            ({"/sys/livedata/pv_p": "1.0"}, {"ok": False}),
        )
        for reply, expected in cases:
            with self.subTest(reply=reply):
                self.factory.reply = reply
                self.clock.now += 5
                self.assertEqual(self.feed().read(), expected)
        self.factory.reply = livedata(net="nan", load=None)
        answer = self.feed().read()
        self.assertTrue(answer["ok"])
        self.assertEqual((answer["solar_kw"], answer["home_kw"], answer["grid_kw"]), (3.25, None, None))
        self.assertIsNone(answer["grid_direction"])
        self.assertFalse(answer["home_below_zero"])

    def test_home_usage_below_zero_is_passed_on_and_flagged(self):
        self.factory.reply = livedata(pv="0.0", net="-6.86", load="-6.86")
        answer = self.feed().read()
        self.assertEqual((answer["home_kw"], answer["grid_kw"]), (-6.86, 6.86))
        self.assertTrue(answer["home_below_zero"])
        self.factory.reply = livedata(pv="0.0", net="-0.1", load="-0.1")
        self.clock.now += 5
        self.assertFalse(self.feed().read()["home_below_zero"])

    def test_against_the_practice_pvs(self):
        with MockPVS() as pvs:
            feed = LiveFeed(lambda: pvs.address, pvs.state.serial)
            answer = feed.read()
            self.assertEqual(feed.read(), answer)
            self.assertEqual(pvs.state.login_attempts, 1)
        self.assertTrue(answer["ok"], answer)
        self.assertIsInstance(answer["solar_kw"], float)


if __name__ == "__main__":
    unittest.main()
