"""The logger: when it polls, what it stores, who gets the password, outages, and finding the PVS again.

``MAC``, ``OTHER_MAC`` and ``NEW_ADDRESS`` are documentation values (RFC 7042 and RFC 5737).
"""

import sqlite3
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from solar_monitor import discover, store
from solar_monitor.config import Settings
from solar_monitor.dev.mockpvs import MockPVS, MockPVSState
from solar_monitor.energy import Bucket, distribute
from solar_monitor.logger import Logger, next_poll_time
from tests.helpers import Clock, closed_port, readings

NOON_UTC = int(datetime(2026, 6, 10, 19, 0, tzinfo=UTC).timestamp())
MAC = "00:00:5e:00:53:01"
OTHER_MAC = "00:00:5e:00:53:02"
OTHER_SERIAL = "ZT000000000000Z9999"
NEW_ADDRESS = "192.0.2.10"


class SchedulingTests(unittest.TestCase):
    def logger(self, poll_seconds=300, **kwargs):
        settings = Settings(host="h", serial="Z9999", poll_seconds=poll_seconds)
        return Logger(settings, Path("/nonexistent.db"), **kwargs)

    def test_polls_align_45_seconds_after_each_five_minutes(self):
        self.assertEqual(next_poll_time(1000 * 300 + 10, 300), 1000 * 300 + 45)
        self.assertEqual(next_poll_time(1000 * 300 + 45, 300), 1001 * 300 + 45)

    def test_a_poll_just_before_a_slot_does_not_skip_the_slot(self):
        self.assertEqual(self.logger().next_delay(1000 * 300 + 41), 4)

    def first_poll_times(self, start):
        """The times of the first two polls of a logger started at ``start``."""
        clock = Clock(start)
        logger = self.logger(clock=clock)
        polls = []

        def delay(now):
            clock.now = next_poll_time(now, logger.settings.poll_seconds)
            return 0

        def poll():
            polls.append(clock.now)
            if len(polls) == 2:
                logger.stop()

        logger.next_delay = delay
        logger._safe_poll = poll
        logger.run()
        return polls

    def test_restart_polls_right_away_when_the_next_slot_is_far(self):
        self.assertEqual(self.first_poll_times(1000 * 300 - 200), [1000 * 300 - 200, 1000 * 300 + 45])

    def test_restart_just_before_a_slot_waits_for_it_instead_of_skipping_it(self):
        self.assertEqual(self.first_poll_times(1000 * 300 - 10), [1000 * 300 + 45, 1001 * 300 + 45])

    def test_retries_back_off_to_five_minutes_and_stay_there(self):
        logger = self.logger(poll_seconds=900)
        delays = []
        for failures in range(1, 7):
            logger.failures = failures
            delays.append(logger.next_delay(1000 * 900 + 50))
        self.assertEqual(delays, [60, 120, 300, 300, 300, 300])

    def test_retries_never_wait_past_the_next_aligned_poll(self):
        logger = self.logger()
        logger.failures = 3
        self.assertEqual(logger.next_delay(1000 * 300 + 50), 295)

    def test_the_nightly_reboot_leaves_no_estimated_hour(self):
        """The PVS is away from 07:00 to 07:10 UTC; the polls around it still split energy by time."""
        start = int(datetime(2026, 6, 10, 7, 0, tzinfo=UTC).timestamp())
        down = (start, start + 600)
        for poll_seconds in (300, 600):
            with self.subTest(poll_seconds=poll_seconds):
                logger = self.logger(poll_seconds)
                now, polled = down[0] - 3600, []
                while now < down[1] + 3600:
                    now += logger.next_delay(now)
                    reachable = not down[0] <= now < down[1]
                    logger.failures = 0 if reachable else logger.failures + 1
                    if reachable:
                        polled.append(int(now))
                hours = [Bucket(t, t + 3600, "") for t in range(down[0] - 3600, down[1] + 3600, 3600)]
                deltas = [(t0, t1, (t1 - t0) / 3600) for t0, t1 in zip(polled, polled[1:], strict=False)]
                distribute(deltas, hours, "e")
                self.assertFalse(any(bucket.estimated for bucket in hours))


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
        self.mock.state.clock = self.clock
        self.found = []
        self.arp = {}
        self.arp_refreshes = 0
        self.probed = []
        self.loggers = []

    def tearDown(self):
        for logger in self.loggers:
            logger.close()

    def make_logger(self, host=None, serial=None, client_factory=None, mac=None):
        settings = Settings(host=host or self.mock.address, serial=serial or self.mock.state.serial, mac=mac)
        kwargs = {
            "clock": self.clock,
            "find_pvs": lambda serial: self.found,
            "arp_table": self.fake_arp_table,
            "probe": self.fake_probe,
        }
        if client_factory:
            kwargs["client_factory"] = client_factory
        logger = Logger(settings, self.db, **kwargs)
        self.loggers.append(logger)
        return logger

    def fake_arp_table(self, refresh=False):
        self.arp_refreshes += refresh
        return dict(self.arp)

    def fake_probe(self, address, serial):
        """Find the practice PVS at ``NEW_ADDRESS``, since the ARP cache has no ports."""
        self.probed.append(address)
        return discover.probe(self.mock.address, serial) if address == NEW_ADDRESS else None

    def rows(self, sql):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def events(self):
        return [kind for (kind,) in self.rows("SELECT kind FROM events ORDER BY id")]

    def test_successful_poll_stores_site_meters_and_panels(self):
        logger = self.make_logger()
        with self.assertLogs("solar_monitor.logger", level="INFO") as logs:
            self.assertTrue(logger.poll_once())
        self.assertEqual(self.rows("SELECT ok FROM polls"), [(1,)])
        self.assertEqual(self.rows("SELECT source FROM site"), [("livedata",)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM panel_readings")[0][0], 2)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM meter_readings")[0][0], 2)
        self.assertIn("poll ok: 2 new panel readings, 2 new meter readings", logs.output[0])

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

    def test_a_device_that_takes_over_the_address_during_a_poll_never_receives_the_password(self):
        log_in = MockPVSState.new_session

        def taken_over_after_the_login(state):
            session = log_in(state)
            state.expire_sessions()
            state.variables["/sys/info/serialnum"] = OTHER_SERIAL
            return session

        logger = self.make_logger()
        with mock.patch.object(MockPVSState, "new_session", taken_over_after_the_login):
            self.assertFalse(logger.poll_once())
        self.assertEqual(self.mock.state.login_attempts, 1)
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

    def test_reconnect_event_after_the_pvs_answered_with_errors(self):
        logger = self.make_logger()
        self.mock.state.vars_status = 500
        logger.poll_once()
        self.mock.state.vars_status = None
        self.clock.now += 600
        self.assertTrue(logger.poll_once())
        self.assertEqual(self.events(), ["pvs_error", "reconnected"])

    def test_rejected_login_is_recorded_and_never_starts_a_scan(self):
        logger = self.make_logger()
        logger.find_pvs = mock.Mock(return_value=[])
        with mock.patch.object(
            MockPVSState, "password", new_callable=mock.PropertyMock, return_value="WRONG"
        ):
            self.assertFalse(logger.poll_once())
            self.clock.now += 31 * 60
            self.assertFalse(logger.poll_once())
        self.assertEqual(self.events(), ["login_failed"])
        logger.find_pvs.assert_not_called()

    def test_reply_without_live_data_or_meters_is_a_failure_that_keeps_what_was_sent(self):
        logger = self.make_logger()
        self.assertTrue(logger.poll_once())
        variables = self.mock.state.variables
        for name in [n for n in variables if n.startswith(("/sys/livedata/", "/sys/devices/meter/"))]:
            del variables[name]
        variables["/sys/info/sw_rev"] = "2026.01.01.61900"
        self.clock.now += 300
        self.assertFalse(logger.poll_once())
        self.assertEqual(
            self.rows("SELECT ok, raw IS NOT NULL, sw_rev FROM polls ORDER BY id"),
            [(1, 1, "2025.09.04.61845"), (0, 1, "2026.01.01.61900")],
        )
        self.assertEqual(self.events(), ["firmware_changed", "unrecognized_data"])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM panel_readings")[0][0], 2)

    def test_failed_write_leaves_no_half_stored_poll(self):
        logger = self.make_logger()
        with (
            mock.patch.object(
                store, "_insert_panels", side_effect=sqlite3.OperationalError("disk I/O error")
            ),
            self.assertLogs("solar_monitor.logger", level="ERROR"),
        ):
            logger._safe_poll()
        self.assertEqual(self.rows("SELECT ok FROM polls"), [(0,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM site")[0][0], 0)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM meter_readings")[0][0], 0)
        self.assertEqual(self.events(), ["local_error"])

    def test_a_failed_poll_that_cannot_be_recorded_counts_once(self):
        logger = self.make_logger()
        full = sqlite3.OperationalError("database or disk is full")
        for failures, reachable in ((1, True), (2, False)):
            self.mock.state.vars_status = None if reachable else 500
            with (
                self.subTest(reachable=reachable),
                mock.patch.object(store, "record_poll", side_effect=full),
                self.assertLogs("solar_monitor.logger", level="ERROR"),
            ):
                logger._safe_poll()
                self.assertEqual(logger.failures, failures)

    def test_unreadable_device_times_are_reported_once(self):
        def bad_times(ts):
            data = readings(
                ts, pv_kw=1.0, load_kw=1.0, pv_en=10, load_en=10, net_en=0, panels={"E1": (0.3, 5)}
            )
            for device in data["meters"] + data["inverters"]:
                device["msmtEps"] = "28/11/2026 00:40"
            return data

        client = mock.Mock()
        client.read_all.side_effect = lambda: bad_times(int(self.clock.now))
        logger = self.make_logger(client_factory=lambda host, serial: client)
        with self.assertLogs("solar_monitor.logger", level="WARNING") as logs:
            self.assertTrue(logger.poll_once())
            self.clock.now += 300
            self.assertTrue(logger.poll_once())
        self.assertEqual(len([line for line in logs.output if "readable time" in line]), 2)
        self.assertEqual(self.events(), ["unreadable_device_times"])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM site")[0][0], 2)

    def test_stale_inverters_at_night_add_no_panel_readings(self):
        self.mock.state.night = True
        self.mock.state.inverters_frozen_at = NOON_UTC - 5 * 3600
        logger = self.make_logger()
        self.assertTrue(logger.poll_once())
        self.clock.now += 300
        self.assertTrue(logger.poll_once())
        self.assertEqual(self.rows("SELECT DISTINCT msmt FROM panel_readings"), [(NOON_UTC - 5 * 3600,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM meter_readings")[0][0], 4)

    def test_rediscovers_new_address_after_3_minutes(self):
        logger = self.make_logger(host="127.0.0.1:1")
        logger.poll_once()
        self.found = [(self.mock.address, {}, True)]
        self.clock.now += 3 * 60
        logger.poll_once()
        self.assertEqual(logger.host, self.mock.address)
        self.clock.now += 300
        self.assertTrue(logger.poll_once())
        self.assertIn("address_changed", self.events())
        self.assertEqual(self.rows("SELECT value FROM meta WHERE key='host'"), [(self.mock.address,)])

    def test_mac_address_finds_moved_pvs_without_a_scan(self):
        logger = self.make_logger(host="127.0.0.1:1", mac="00-00-5E-00-53-01")
        logger.find_pvs = lambda serial: self.fail("scanned although PVS_MAC found the PVS")
        logger.poll_once()
        self.arp = {"192.0.2.9": OTHER_MAC, NEW_ADDRESS: MAC}
        self.clock.now += 31 * 60
        logger.poll_once()
        self.assertEqual(logger.host, NEW_ADDRESS)
        self.assertEqual((self.arp_refreshes, self.probed), (1, [NEW_ADDRESS]))
        self.assertEqual(self.mock.state.login_attempts, 0)
        self.assertIn("address_changed", self.events())

    def mac_lookup_log(self, arp):
        """The log of a search with ``PVS_MAC`` set, this ARP cache, and nothing found by a scan."""
        logger = self.make_logger(host="127.0.0.1:1", mac=MAC)
        logger.poll_once()
        self.arp = arp
        self.clock.now += 31 * 60
        with self.assertLogs("solar_monitor.logger", level="WARNING") as logs:
            logger.poll_once()
        self.assertEqual(logger.host, "127.0.0.1:1")
        return "\n".join(logs.output)

    def test_mac_missing_from_the_network_is_reported(self):
        self.assertIn("is not on the network", self.mac_lookup_log({"192.0.2.9": OTHER_MAC}))

    def test_mac_only_at_the_failing_address_is_reported(self):
        log = self.mac_lookup_log({"127.0.0.1": MAC})
        self.assertIn("on the network at 127.0.0.1 but not answering", log)
        self.assertEqual(self.probed, [], "the failing address is not probed again")

    def test_device_copying_the_mac_address_is_not_trusted(self):
        logger = self.make_logger(host="127.0.0.1:1", mac=MAC, serial="Z9999")
        logger.poll_once()
        self.arp = {NEW_ADDRESS: MAC}
        self.clock.now += 31 * 60
        logger.poll_once()
        self.assertEqual(self.probed, [NEW_ADDRESS])
        self.assertEqual(logger.host, "127.0.0.1:1")
        self.assertEqual(self.mock.state.login_attempts, 0)

    def scan_log(self, mac):
        """The log of a scan that finds the PVS, which has ``OTHER_MAC``."""
        logger = self.make_logger(host="127.0.0.1:1", mac=mac)
        logger.poll_once()
        self.found = [(self.mock.address, {}, True)]
        self.arp = {"127.0.0.1": OTHER_MAC}
        self.clock.now += 31 * 60
        with self.assertLogs("solar_monitor.logger", level="INFO") as logs:
            logger.poll_once()
        self.assertEqual(logger.host, self.mock.address)
        return "\n".join(logs.output)

    def test_scan_warns_when_pvs_mac_is_out_of_date(self):
        self.assertIn(f"has MAC address {OTHER_MAC}, not PVS_MAC {MAC}", self.scan_log(MAC))

    def test_scan_suggests_setting_pvs_mac(self):
        self.assertIn(f"MAC address is {OTHER_MAC}; set PVS_MAC", self.scan_log(None))

    def test_empty_scan_is_logged(self):
        logger = self.make_logger(host="127.0.0.1:1")
        logger.poll_once()
        self.clock.now += 31 * 60
        with self.assertLogs("solar_monitor.logger", level="WARNING") as logs:
            logger.poll_once()
        self.assertIn("network scan found no PVS", "\n".join(logs.output))

    def test_invalid_mac_address_is_refused_at_start(self):
        with self.assertRaisesRegex(ValueError, "PVS_MAC"):
            self.make_logger(mac="not-a-mac")

    def test_mismatched_rediscovery_results_are_ignored(self):
        logger = self.make_logger(host="127.0.0.1:1")
        logger.poll_once()
        self.found = [(self.mock.address, {}, False)]
        self.clock.now += 31 * 60
        with self.assertLogs("solar_monitor.logger", level="WARNING") as logs:
            logger.poll_once()
        self.assertEqual(logger.host, "127.0.0.1:1")
        self.assertIn("serial does not match PVS_SERIAL", "\n".join(logs.output))

    def test_reboot_and_firmware_change_events(self):
        logger = self.make_logger()
        logger.poll_once()
        self.mock.state.variables["/sys/info/uptime"] = "120.0"
        self.mock.state.variables["/sys/info/sw_rev"] = "2026.01.01.61900"
        self.clock.now += 300
        logger.poll_once()
        self.assertEqual(self.events(), ["firmware_changed", "pvs_rebooted"])

    def test_home_usage_below_zero_is_reported_once_per_episode_even_across_a_restart(self):
        live = self.mock.state.variables
        logger = self.make_logger()
        logger.poll_once()
        with self.assertLogs("solar_monitor.logger", "WARNING") as logs:
            for load in ("-6.86", "-7.10"):
                live["/sys/livedata/site_load_p"] = load
                self.clock.now += 300
                logger.poll_once()
        self.assertEqual(
            logs.output,
            [
                "WARNING:solar_monitor.logger:home usage read below zero (-6.86 kW); "
                "a current sensor is probably reading backwards"
            ],
        )
        logger.close()
        restarted = self.make_logger()
        self.clock.now += 300
        restarted.poll_once()
        for load in ("1.20", "-0.10", "-6.90", "-6.95"):
            live["/sys/livedata/site_load_p"] = load
            self.clock.now += 300
            restarted.poll_once()
        self.assertEqual(
            self.rows("SELECT kind, detail FROM events WHERE kind = 'home_below_zero' ORDER BY id"),
            [("home_below_zero", "-6.86 kW"), ("home_below_zero", "-6.90 kW")],
        )
        stored = [load for (load,) in self.rows("SELECT site_load_p FROM site ORDER BY ts")]
        self.assertEqual(stored[1:3], [-6.86, -7.1], "the readings are stored as they came")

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

    def test_invalid_configured_address_is_refused_at_start(self):
        with self.assertRaisesRegex(ValueError, "invalid address"):
            self.make_logger(host="192.168.1.50\t# the PVS")
        self.assertEqual(self.mock.state.connections, 0)

    def test_identity_is_checked_before_every_poll(self):
        logger = self.make_logger()
        self.assertTrue(logger.poll_once())
        self.mock.state.variables["/sys/info/serialnum"] = OTHER_SERIAL
        attempts = self.mock.state.login_attempts
        self.clock.now += 400
        self.assertFalse(logger.poll_once())
        self.assertEqual(self.mock.state.login_attempts, attempts)

    def test_rediscovery_waits_3_minutes_and_is_rate_limited(self):
        logger = self.make_logger(host="127.0.0.1:1")
        logger.find_pvs = mock.Mock(return_value=[])
        for minutes, scans in ((0, 0), (2, 0), (1, 1), (2, 1), (1, 2)):
            self.clock.now += minutes * 60
            logger.poll_once()
            self.assertEqual(logger.find_pvs.call_count, scans)

    def test_a_pvs_that_answers_without_data_never_starts_a_scan(self):
        logger = self.make_logger()
        logger.find_pvs = mock.Mock(return_value=[])
        variables = self.mock.state.variables
        for name in [n for n in variables if n.startswith(("/sys/livedata/", "/sys/devices/meter/"))]:
            del variables[name]
        for _ in range(3):
            self.assertFalse(logger.poll_once())
            self.clock.now += 300
        self.assertEqual(self.events(), ["unrecognized_data"])
        logger.find_pvs.assert_not_called()

    def test_a_problem_of_this_computer_never_starts_a_scan(self):
        logger = self.make_logger()
        logger.find_pvs = mock.Mock(return_value=[])
        failed_write = mock.patch.object(
            store, "_insert_panels", side_effect=sqlite3.OperationalError("disk I/O error")
        )
        with failed_write, self.assertLogs("solar_monitor.logger", level="ERROR"):
            for _ in range(3):
                logger._safe_poll()
                self.clock.now += 300
        self.assertEqual(self.events(), ["local_error"])
        logger.find_pvs.assert_not_called()

    def test_wrong_device_triggers_rediscovery_right_away(self):
        logger = self.make_logger(serial="Z9999")
        logger.find_pvs = mock.Mock(return_value=[])
        logger.poll_once()
        logger.find_pvs.assert_called_once_with("Z9999")

    def test_no_scan_on_every_retry_when_no_host(self):
        find_pvs = mock.Mock(return_value=[])
        logger = Logger(Settings(serial="Z9999"), self.db, clock=self.clock, find_pvs=find_pvs)
        self.loggers.append(logger)
        for step in (0, 60, 60):
            self.clock.now += step
            logger.poll_once()
        find_pvs.assert_called_once_with("Z9999")

    def test_a_scan_finds_the_pvs_when_no_address_is_known(self):
        found = [(self.mock.address, {}, True)]
        serial = self.mock.state.serial
        logger = Logger(Settings(serial=serial), self.db, clock=self.clock, find_pvs=lambda serial: found)
        logger.arp_table = self.fake_arp_table
        self.loggers.append(logger)
        self.assertTrue(logger.poll_once())
        self.assertEqual(logger.host, self.mock.address)

    def test_a_container_on_dockers_network_says_what_to_do_instead_of_searching(self):
        self.enterContext(mock.patch.object(discover, "on_container_network", return_value=True))

        def searched(serial):
            self.fail("searched Docker's network")

        logger = Logger(Settings(serial="Z9999"), self.db, clock=self.clock, find_pvs=searched)
        self.loggers.append(logger)
        self.assertFalse(logger.poll_once())
        self.assertIn(discover.CONTAINER_HELP, self.rows("SELECT error FROM polls")[0][0])
        moved = self.make_logger(host="127.0.0.1:1", mac=MAC)
        moved.find_pvs = searched
        moved.poll_once()
        self.clock.now += 31 * 60
        with self.assertLogs("solar_monitor.logger", level="WARNING") as logs:
            moved.poll_once()
        self.assertIn(discover.CONTAINER_HELP, "\n".join(logs.output))
        self.assertEqual(self.arp_refreshes, 0)

    def test_unexpected_error_is_recorded_as_a_failed_poll(self):
        def broken_factory(*args, **kwargs):
            raise RuntimeError("boom")

        logger = self.make_logger(client_factory=broken_factory)
        with self.assertLogs("solar_monitor.logger", level="ERROR"):
            logger._safe_poll()
        self.assertEqual(self.rows("SELECT ok FROM polls"), [(0,)])
        self.assertEqual(self.events(), ["local_error"])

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
