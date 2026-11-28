"""Logger behavior: storing polls, protecting credentials, outages, rediscovery, events."""

import sqlite3
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from solar_monitor import store
from solar_monitor.config import Settings
from solar_monitor.dev.mockpvs import MockPVS
from solar_monitor.logger import Logger, in_reboot_window, next_poll_time
from solar_monitor.pvs import PVSError, PVSUnreachable
from tests.helpers import Clock, closed_port

NOON_UTC = int(datetime(2026, 6, 10, 19, 0, tzinfo=UTC).timestamp())


class SchedulingTests(unittest.TestCase):
    def test_polls_align_45_seconds_after_each_five_minutes(self):
        self.assertEqual(next_poll_time(1000 * 300 + 10, 300), 1000 * 300 + 45)
        self.assertEqual(next_poll_time(1000 * 300 + 45, 300), 1001 * 300 + 45)

    def test_no_second_poll_right_after_starting(self):
        logger = Logger(Settings(host="h", serial="Z9999"), Path("/nonexistent.db"))
        logger.last_poll = 1000 * 300 + 40
        self.assertEqual(logger.next_delay(1000 * 300 + 41), 300 + 4)
        logger.last_poll = 1000 * 300 - 100
        self.assertEqual(logger.next_delay(1000 * 300 + 41), 4)

    def test_retries_back_off_to_five_minutes_and_stay_there(self):
        logger = Logger(Settings(host="h", serial="Z9999", poll_seconds=900), Path("/nonexistent.db"))
        delays = []
        for failures in range(1, 7):
            logger.failures = failures
            delays.append(logger.next_delay(1000 * 900 + 50))
        self.assertEqual(delays, [60, 120, 300, 300, 300, 300])

    def test_retries_never_wait_past_the_next_aligned_poll(self):
        logger = Logger(Settings(host="h", serial="Z9999"), Path("/nonexistent.db"))
        logger.failures = 3
        self.assertEqual(logger.next_delay(1000 * 300 + 50), 295)

    def test_reboot_window(self):
        self.assertTrue(in_reboot_window(datetime(2026, 6, 10, 7, 5, tzinfo=UTC).timestamp()))
        self.assertFalse(in_reboot_window(datetime(2026, 6, 10, 8, 0, tzinfo=UTC).timestamp()))


class LoggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock = MockPVS().start()

    @classmethod
    def tearDownClass(cls):
        cls.mock.stop()

    def setUp(self):
        self.mock.state.reset()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "solar.db"
        self.clock = Clock(NOON_UTC)
        self.found = []
        self.loggers = []

    def tearDown(self):
        for logger in self.loggers:
            logger.close()

    def make_logger(self, host=None, serial=None, client_factory=None):
        settings = Settings(host=host or self.mock.address, serial=serial or self.mock.state.serial)
        kwargs = {"clock": self.clock, "find_pvs": lambda serial: self.found}
        if client_factory:
            kwargs["client_factory"] = client_factory
        logger = Logger(settings, self.db, **kwargs)
        self.loggers.append(logger)
        return logger

    def rows(self, sql):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def events(self):
        return [kind for (kind,) in self.rows("SELECT kind FROM events ORDER BY id")]

    def test_successful_poll_stores_site_meters_and_panels(self):
        self.assertTrue(self.make_logger().poll_once())
        self.assertEqual(self.rows("SELECT ok FROM polls"), [(1,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM site")[0][0], 1)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM panel_readings")[0][0], 2)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM meter_readings")[0][0], 2)

    def test_repeat_poll_does_not_duplicate_device_readings(self):
        logger = self.make_logger()
        logger.poll_once()
        self.clock.now += 60
        logger.poll_once()
        self.assertEqual(self.rows("SELECT COUNT(*) FROM panel_readings")[0][0], 2)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM site")[0][0], 2)

    def test_wrong_device_never_receives_the_password(self):
        logger = self.make_logger(serial="Z9999")
        self.assertFalse(logger.poll_once())
        self.assertEqual(self.mock.state.login_attempts, 0)
        self.assertEqual(self.events(), ["wrong_device"])

    def test_outage_records_events_and_retries_sooner(self):
        self.clock.now = NOON_UTC + 50
        logger = self.make_logger(host=f"127.0.0.1:{closed_port()}")
        self.assertFalse(logger.poll_once())
        self.assertEqual(self.events(), ["unreachable"])
        self.assertEqual(logger.next_delay(self.clock.now), 60)
        self.clock.now += 60
        logger.poll_once()
        self.assertEqual(logger.next_delay(self.clock.now), 120)
        self.assertEqual(self.events(), ["unreachable"])

    def test_reconnect_event_after_outage(self):
        logger = self.make_logger()
        self.mock.state.vars_status = 500
        logger.poll_once()
        self.mock.state.vars_status = None
        self.clock.now += 600
        self.assertTrue(logger.poll_once())
        self.assertEqual(self.events(), ["unreachable", "reconnected"])

    def test_rediscovers_new_address_after_30_minutes(self):
        logger = self.make_logger(host="127.0.0.1:1")
        logger.poll_once()
        self.found = [(self.mock.address, {}, True)]
        self.clock.now += 31 * 60
        logger.poll_once()
        self.assertEqual(logger.host, self.mock.address)
        self.clock.now += 300
        self.assertTrue(logger.poll_once())
        self.assertIn("address_changed", self.events())
        self.assertEqual(self.rows("SELECT value FROM meta WHERE key='host'"), [(self.mock.address,)])

    def test_no_rediscovery_during_nightly_reboot_window(self):
        self.clock.now = int(datetime(2026, 6, 10, 6, 40, tzinfo=UTC).timestamp())
        logger = self.make_logger(host="127.0.0.1:1")
        logger.poll_once()
        self.found = [(self.mock.address, {}, True)]
        self.clock.now += 31 * 60
        logger.poll_once()
        self.assertEqual(logger.host, "127.0.0.1:1")

    def test_mismatched_rediscovery_results_are_ignored(self):
        logger = self.make_logger(host="127.0.0.1:1")
        logger.poll_once()
        self.found = [(self.mock.address, {}, False)]
        self.clock.now += 31 * 60
        logger.poll_once()
        self.assertEqual(logger.host, "127.0.0.1:1")

    def test_reboot_and_firmware_change_events(self):
        logger = self.make_logger()
        logger.poll_once()
        self.mock.state.variables["/sys/info/uptime"] = "120.0"
        self.mock.state.variables["/sys/info/sw_rev"] = "2026.01.01.61900"
        self.clock.now += 300
        logger.poll_once()
        self.assertEqual(self.events(), ["firmware_changed", "pvs_rebooted"])

    def test_editing_configured_host_overrides_a_remembered_address(self):
        conn = store.connect(self.db)
        store.set_meta(conn, "configured_host", "192.168.1.10")
        store.set_meta(conn, "host", "192.168.1.99")
        conn.commit()
        conn.close()
        logger = self.make_logger(host=self.mock.address)
        logger.open()
        self.assertEqual(logger.host, self.mock.address)

    def test_remembered_address_used_while_config_unchanged(self):
        conn = store.connect(self.db)
        store.set_meta(conn, "configured_host", self.mock.address)
        store.set_meta(conn, "host", "192.168.1.99")
        conn.commit()
        conn.close()
        logger = self.make_logger(host=self.mock.address)
        logger.open()
        self.assertEqual(logger.host, "192.168.1.99")

    def test_unreadable_uptime_is_not_stored(self):
        logger = self.make_logger()
        self.mock.state.variables["/sys/info/uptime"] = "nan"
        self.assertTrue(logger.poll_once())
        self.assertEqual(self.rows("SELECT value FROM meta WHERE key='uptime'"), [])

    def test_too_short_serial_is_refused_before_contacting_anything(self):
        with self.assertRaisesRegex(ValueError, "at least its last 5 characters") as caught:
            self.make_logger(serial="0001")
        self.assertNotIn("0001", str(caught.exception))
        self.assertEqual(list(self.mock.state.requests), [])
        self.assertEqual(self.mock.state.connections, 0)

    def test_unreachable_is_a_pvs_error(self):
        self.assertTrue(issubclass(PVSUnreachable, PVSError))

    def test_identity_is_checked_before_every_poll(self):
        logger = self.make_logger()
        self.assertTrue(logger.poll_once())
        self.mock.state.variables["/sys/info/serialnum"] = "ZT000000000000Z9999"
        attempts = self.mock.state.login_attempts
        self.clock.now += 400
        self.assertFalse(logger.poll_once())
        self.assertEqual(self.mock.state.login_attempts, attempts)

    def test_rediscovery_waits_30_minutes_and_is_rate_limited(self):
        calls = []
        logger = self.make_logger(host="127.0.0.1:1")
        logger.find_pvs = lambda serial: calls.append(self.clock.now) or []
        logger.poll_once()
        self.clock.now += 29 * 60
        logger.poll_once()
        self.assertEqual(calls, [])
        self.clock.now += 2 * 60
        logger.poll_once()
        self.assertEqual(len(calls), 1)
        self.clock.now += 10 * 60
        logger.poll_once()
        self.assertEqual(len(calls), 1)

    def test_wrong_device_triggers_rediscovery_right_away(self):
        calls = []
        logger = self.make_logger(serial="Z9999")
        logger.find_pvs = lambda serial: calls.append(serial) or []
        logger.poll_once()
        self.assertEqual(len(calls), 1)

    def test_no_scan_on_every_retry_when_no_host(self):
        calls = []
        logger = Logger(
            Settings(host=None, serial="Z9999"),
            self.db,
            clock=self.clock,
            find_pvs=lambda s: calls.append(s) or [],
        )
        self.loggers.append(logger)
        for step in (0, 60, 120):
            self.clock.now += step
            logger.poll_once()
        self.assertEqual(len(calls), 1)

    def test_unexpected_error_is_recorded_as_a_failed_poll(self):
        def broken_factory(*args, **kwargs):
            raise RuntimeError("boom")

        logger = self.make_logger(client_factory=broken_factory)
        with self.assertLogs("solar_monitor.logger", level="ERROR"):
            logger._safe_poll()
        self.assertEqual(self.rows("SELECT ok FROM polls"), [(0,)])
        self.assertEqual(self.events(), ["unreachable"])

    def test_run_survives_a_failing_prune_and_stops_on_request(self):
        logger = self.make_logger()
        logger.next_delay = lambda now: 0.01
        polls = []
        original_poll = logger.poll_once

        def poll():
            polls.append(1)
            self.clock.now += 2 * 86400
            if len(polls) >= 3:
                logger.stop()
            return original_poll()

        logger.poll_once = poll
        with (
            mock.patch.object(store, "prune_raw", side_effect=sqlite3.OperationalError("disk full")),
            self.assertLogs("solar_monitor.logger", level="ERROR"),
        ):
            thread = threading.Thread(target=logger.run)
            thread.start()
            thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertGreaterEqual(len(polls), 3)


if __name__ == "__main__":
    unittest.main()
