"""The emails: when one is sent, what it says, and what happens when it can't be sent."""

import smtplib
import sqlite3
import ssl
import tempfile
import unittest
from contextlib import closing
from email import message_from_bytes
from pathlib import Path
from unittest import mock

from solar_monitor import alerts, roof, store
from solar_monitor.alerts import CHECK_SECONDS, OUTAGE_SECONDS, Alerts, send_email
from solar_monitor.api.panels_view import IDLE_KW
from tests.helpers import LA, Clock, local_ts

NOON = local_ts(2026, 6, 10, 12)
LOGIN = ("me@example.com", "abcdefghijklmnop")
MINUTE = 60
HOUR = 3600
UNREACHABLE = "PVSError: could not connect to 192.0.2.10"


class AlertsTestCase(unittest.TestCase):
    """Alerts with a database, a clock at ``START`` and a pretend Gmail, which fails with ``failure``."""

    START = NOON

    def setUp(self):
        self.db = Path(self.enterContext(tempfile.TemporaryDirectory())) / "solar.db"
        self.clock = Clock(self.START)
        self.sent = []
        self.failure = None
        self.alerts = self.make()

    def make(self) -> Alerts:
        """The alerts as they are after a start of the app."""
        return Alerts(
            self.db, LOGIN, LA, "Our Solar", "http://solarpi.local:8080", send=self.send, clock=self.clock
        )

    def send(self, login, subject, text):
        self.assertEqual(login, LOGIN)
        if self.failure:
            raise self.failure
        self.sent.append((subject, text))


class OutageTests(AlertsTestCase):
    """A database with a good poll every 5 minutes until ``NOON``, and a check every ``CHECK_SECONDS``."""

    def setUp(self):
        super().setUp()
        self.poll(NOON - 3 * HOUR, NOON)
        self.alerts.check()

    def poll(self, start: int, end: int, error: str | None = None):
        with closing(store.connect(self.db)) as conn, conn:
            conn.executemany(
                "INSERT INTO polls (ts, ok, error) VALUES (?, ?, ?)",
                [(ts, error is None, error) for ts in range(start, end + 1, 5 * MINUTE)],
            )

    def check_until(self, end: int):
        while self.clock.now + CHECK_SECONDS <= end:
            self.clock.now += CHECK_SECONDS
            self.alerts.check()

    def test_the_nightly_restart_and_anything_else_under_an_hour_stays_quiet(self):
        self.poll(NOON + 5 * MINUTE, NOON + 50 * MINUTE, UNREACHABLE)
        self.poll(NOON + 55 * MINUTE, NOON + 5 * HOUR)
        self.check_until(NOON + 5 * HOUR)
        self.assertEqual(self.sent, [])

    def test_an_hour_without_a_reading_is_one_email_with_the_reason_and_none_when_it_is_over(self):
        self.poll(NOON + 5 * MINUTE, NOON + 6 * HOUR, UNREACHABLE)
        self.check_until(NOON + OUTAGE_SECONDS - 1)
        self.assertEqual(self.sent, [])
        self.check_until(NOON + 6 * HOUR)
        self.poll(NOON + 6 * HOUR + 5 * MINUTE, NOON + 9 * HOUR)
        self.check_until(NOON + 9 * HOUR)
        self.assertEqual(
            self.sent,
            [
                (
                    "Our Solar: no readings since Wednesday, June 10 at 12:00 PM",
                    "Solar Monitor has had no reading from your solar system since Wednesday, June 10 at "
                    f"12:00 PM.\n\nThe last try failed: {UNREACHABLE}\n\nTo test the connection, open "
                    "http://solarpi.local:8080 and press Troubleshoot.\n",
                )
            ],
        )

    def test_a_restart_right_after_the_email_sends_no_second_one(self):
        self.poll(NOON + 5 * MINUTE, NOON + 6 * HOUR, UNREACHABLE)
        self.check_until(NOON + HOUR)
        self.assertEqual(len(self.sent), 1)
        self.alerts = self.make()
        self.check_until(NOON + 6 * HOUR)
        self.assertEqual(len(self.sent), 1)

    def test_every_outage_gets_its_own_email(self):
        for start in (NOON, NOON + 4 * HOUR):
            self.poll(start + 5 * MINUTE, start + 2 * HOUR, UNREACHABLE)
            self.poll(start + 2 * HOUR + 5 * MINUTE, start + 4 * HOUR)
            self.check_until(start + 4 * HOUR)
        self.assertEqual(len(self.sent), 2)

    def test_outages_without_internet_get_their_emails_together(self):
        self.failure = OSError("no internet")
        for start in (NOON, NOON + 4 * HOUR):
            self.poll(start + 5 * MINUTE, start + 2 * HOUR, UNREACHABLE)
            self.poll(start + 2 * HOUR + 5 * MINUTE, start + 4 * HOUR)
        with self.assertLogs("solar_monitor.alerts", level="WARNING"):
            self.check_until(NOON + 8 * HOUR)
        self.failure = None
        self.alerts = self.make()
        self.alerts.check()
        self.alerts.check()
        self.assertEqual(len(self.sent), 2)

    def test_a_computer_that_was_off_says_so_afterwards(self):
        """The first poll fails, because the Wi-Fi is not there yet. That is not what went wrong."""
        back = NOON + 5 * HOUR
        self.poll(back, back, UNREACHABLE)
        self.poll(back + 5 * MINUTE, back + 2 * HOUR)
        self.clock.now = back
        self.alerts = self.make()
        self.check_until(back + 2 * HOUR)
        [(subject, text)] = self.sent
        self.assertEqual(subject, "Our Solar: no readings for 5 h")
        self.assertIn("from Wednesday, June 10 at 12:00 PM to Wednesday, June 10 at 5:05 PM", text)
        self.assertIn("computer was off or asleep", text)
        self.assertNotIn(UNREACHABLE, text)

    def test_an_email_that_cannot_be_sent_is_tried_again_also_after_the_outage(self):
        self.failure = OSError("no internet")
        self.poll(NOON + 5 * MINUTE, NOON + 3 * HOUR, UNREACHABLE)
        with self.assertLogs("solar_monitor.alerts", level="WARNING"):
            self.check_until(NOON + 3 * HOUR)
        self.failure = None
        self.poll(NOON + 3 * HOUR + 5 * MINUTE, NOON + 5 * HOUR)
        self.check_until(NOON + 5 * HOUR)
        [(subject, text)] = self.sent
        self.assertEqual(subject, "Our Solar: no readings for 3 h")
        self.assertIn(UNREACHABLE, text)

    def test_polls_that_are_not_recorded_are_an_outage_too(self):
        self.check_until(NOON + 2 * HOUR)
        [(_, text)] = self.sent
        self.assertIn("It could not record anything since then.", text)

    def test_a_database_that_breaks_is_one_email(self):
        broken = sqlite3.DatabaseError("file is not a database")
        with (
            mock.patch.object(store, "connect", side_effect=broken),
            self.assertLogs("solar_monitor.alerts", level="WARNING"),
        ):
            self.check_until(NOON + 5 * HOUR)
        [(_, text)] = self.sent
        self.assertIn("the database can't be used (file is not a database)", text)
        self.poll(NOON + 5 * HOUR, NOON + 7 * HOUR)
        self.check_until(NOON + 7 * HOUR)
        self.alerts = self.make()
        self.alerts.check()
        self.assertEqual(len(self.sent), 1)

    def test_an_email_is_sent_once_even_if_the_database_is_read_only(self):
        self.poll(NOON + 5 * MINUTE, NOON + 5 * HOUR, UNREACHABLE)
        with (
            mock.patch.object(store, "set_meta", side_effect=sqlite3.OperationalError("disk is full")),
            self.assertLogs("solar_monitor.alerts", level="WARNING"),
        ):
            self.check_until(NOON + 5 * HOUR)
        self.check_until(NOON + 5 * HOUR + CHECK_SECONDS)
        self.alerts = self.make()
        self.check_until(NOON + 6 * HOUR)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("disk is full", self.sent[0][1])

    def test_a_clock_that_was_ahead_hides_no_outage(self):
        with closing(store.connect(self.db)) as conn, conn:
            store.set_meta(conn, alerts.TOLD_OUTAGES, str(NOON + 30 * 86400))
        self.alerts = self.make()
        self.poll(NOON + 5 * MINUTE, NOON + 2 * HOUR, UNREACHABLE)
        self.check_until(NOON + 2 * HOUR)
        self.assertEqual(len(self.sent), 1)

    def test_an_outage_from_before_the_alerts_were_turned_on_is_no_news(self):
        for told in (None, NOON - 100 * 86400):
            with self.subTest(told=told), closing(store.connect(self.db)) as conn:
                with conn:
                    conn.execute("DELETE FROM meta")
                    if told:
                        store.set_meta(conn, alerts.TOLD_OUTAGES, str(told))
                later = NOON + 10 * 86400
                self.poll(later, later + HOUR)
                self.clock.now = later + HOUR if told is None else later + 3 * 86400
                self.poll(int(self.clock.now), int(self.clock.now))
                self.alerts = self.make()
                self.alerts.check()
                self.alerts.check()
                self.assertEqual([subject for subject, _ in self.sent if "240 h" in subject], [])

    def test_without_any_reading_yet_there_is_nothing_to_miss(self):
        with closing(store.connect(self.db)) as conn, conn:
            conn.execute("DELETE FROM polls")
        self.alerts = self.make()
        self.check_until(NOON + 5 * HOUR)
        self.assertEqual(self.sent, [])


class PanelTests(AlertsTestCase):
    """Four panels that report every 30 minutes of ten hours of sun a day, and a check after each day."""

    DAY = 86400
    START = local_ts(2026, 6, 10, 7)

    def setUp(self):
        super().setUp()
        self.days = 0
        self.sun()

    def sun(self, hours: float = 10, off: str = "", silent: str = "", kw: float = 0.2):
        """The next day: panels in ``off`` report next to no power, and those in ``silent`` nothing at all."""
        morning = self.START + self.days * self.DAY
        self.days += 1
        times = range(morning, morning + int(hours * HOUR), 30 * MINUTE)
        with closing(store.connect(self.db)) as conn, conn:
            for sn in set("ABCD") - set(silent):
                power = IDLE_KW if sn in off else kw
                conn.executemany(
                    "INSERT INTO panel_readings (sn, msmt, p_kw) VALUES (?, ?, ?)",
                    [(sn, ts, power) for ts in times],
                )
                conn.execute(
                    "INSERT INTO panels (sn, first_seen, last_seen) VALUES (?, ?, ?)"
                    " ON CONFLICT (sn) DO UPDATE SET last_seen = excluded.last_seen",
                    (sn, times[0], times[-1]),
                )
            conn.executemany(
                "INSERT INTO polls (ts, ok) VALUES (?, 1)",
                [(ts,) for ts in range(morning, morning + self.DAY, 30 * MINUTE)],
            )
        self.clock.now = morning + self.DAY - 1
        self.alerts.check()

    def subjects(self) -> list[str]:
        return [subject for subject, _ in self.sent]

    def test_a_stopped_panel_is_one_email_whether_it_is_silent_or_makes_nothing(self):
        for fault in ("silent", "off"):
            with self.subTest(fault=fault):
                self.setUp()
                for _ in range(6):
                    self.sun(**{fault: "C"})
                self.assertEqual(
                    self.sent,
                    [
                        (
                            "Our Solar: panel 3 stopped working",
                            "Panel 3 (serial number C) has reported no power since Wednesday, June 10 at "
                            "4:30 PM, while most other panels did.\n\nTo see more, open "
                            "http://solarpi.local:8080 and press Panels.\n",
                        )
                    ],
                )

    def test_it_takes_eight_hours_of_sun_also_over_two_days(self):
        self.sun(hours=7, silent="C")
        self.assertEqual(self.sent, [])
        self.sun(hours=1, silent="C")
        self.assertEqual(len(self.sent), 1)

    def test_dark_days_and_a_computer_that_was_off_are_no_fault_of_a_panel(self):
        for _ in range(4):
            self.sun(kw=0.0)
        self.days += 10
        self.sun(hours=1, silent="C")
        self.sun(hours=3, silent="ABD")
        self.assertEqual(self.subjects(), ["Our Solar: no readings for 240 h"])

    def test_when_most_panels_stop_it_is_not_a_panel(self):
        for _ in range(3):
            self.sun(silent="ABC")
        self.assertEqual(self.sent, [])

    def test_panels_that_stop_together_share_an_email(self):
        self.sun(silent="B", off="D")
        [(subject, text)] = self.sent
        self.assertEqual(subject, "Our Solar: panel 2, panel 4 stopped working")
        self.assertIn("serial number B", text)
        self.assertIn("serial number D", text)

    def test_the_email_has_the_number_that_somebody_chose(self):
        roof.save(roof.file_for(self.db), b'{"layout": {"sections": [], "numbers": ["C"]}}')
        self.sun(silent="C")
        self.assertEqual(self.subjects(), ["Our Solar: panel 1 stopped working"])

    def test_a_panel_that_never_made_power_says_so(self):
        with closing(store.connect(self.db)) as conn, conn:
            conn.execute("DELETE FROM panel_readings WHERE sn = 'C'")
        self.alerts.check()
        self.assertIn("has reported no power so far, while", self.sent[0][1])

    def test_a_panel_that_worked_again_can_stop_again_but_one_that_comes_and_goes_is_no_daily_email(self):
        for _ in range(4):
            self.sun(silent="C")
        for _ in range(4):
            self.sun(hours=1)
            self.sun(hours=9, silent="C")
        self.assertEqual(len(self.sent), 1)
        self.sun()
        self.sun(silent="C")
        self.assertEqual(self.subjects(), ["Our Solar: panel 3 stopped working"] * 2)

    def test_an_hour_of_power_after_the_email_does_not_repeat_it(self):
        self.sun(silent="C")
        self.sun(hours=1)
        self.sun(silent="C")
        self.assertEqual(len(self.sent), 1)

    def test_a_new_panel_is_not_judged_by_the_sun_before_it_was_there(self):
        with closing(store.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO panels VALUES ('E', NULL, ?, ?)", [int(self.clock.now)] * 2)
        self.sun(hours=7)
        self.assertEqual(self.sent, [])
        self.sun(hours=2)
        self.assertEqual(self.subjects(), ["Our Solar: panel 5 stopped working"])

    def test_a_restart_or_days_without_data_do_not_repeat_the_email(self):
        self.sun(silent="C")
        self.alerts = self.make()
        self.alerts.check()
        self.days += 10
        self.sun(hours=1, silent="C")
        self.sun(silent="C")
        self.assertEqual(self.subjects().count("Our Solar: panel 3 stopped working"), 1)

    def test_an_email_that_cannot_be_sent_is_tried_again(self):
        self.failure = OSError("no internet")
        with self.assertLogs("solar_monitor.alerts", level="WARNING"):
            self.sun(silent="C")
        self.failure = None
        self.alerts.check()
        self.alerts.check()
        self.assertEqual(self.subjects(), ["Our Solar: panel 3 stopped working"])

    def test_without_a_place_to_note_it_there_is_no_email_each_time(self):
        error = sqlite3.OperationalError("disk is full")
        with (
            mock.patch.object(store, "set_meta", side_effect=error),
            self.assertLogs("solar_monitor.alerts", level="WARNING"),
        ):
            self.sun(silent="C")
            self.alerts.check()
        self.assertNotIn("Our Solar: panel 3 stopped working", self.subjects())


class SendTests(unittest.TestCase):
    def setUp(self):
        self.smtp = self.enterContext(mock.patch.object(smtplib, "SMTP_SSL"))
        self.server = self.smtp.return_value.__enter__.return_value

    def test_the_email_goes_from_the_address_to_itself_over_a_verified_connection(self):
        send_email(LOGIN, "Familie Süß: no readings", "Hello.\n")
        self.assertEqual(self.smtp.call_args.args, ("smtp.gmail.com",))
        context = self.smtp.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.server.login.assert_called_once_with(*LOGIN)
        message = message_from_bytes(self.server.send_message.call_args.args[0].as_bytes())
        self.assertEqual((message["From"], message["To"]), (LOGIN[0], LOGIN[0]))
        self.assertNotIn(LOGIN[1], message.as_string())

    def test_a_test_email_says_what_went_wrong_without_the_password(self):
        sender = Alerts(Path("/nonexistent.db"), LOGIN, LA, "Our Solar")
        self.assertIsNone(sender.test())
        refused = smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
        for error, words in (
            (refused, "not your normal one"),
            (UnicodeEncodeError("ascii", "ö", 0, 1, "ordinal not in range(128)"), "not your normal one"),
            (ssl.SSLCertVerificationError("certificate verify failed"), "Install Certificates"),
            (TimeoutError("timed out"), "Check the internet connection"),
        ):
            with self.subTest(error=error), self.assertLogs("solar_monitor.alerts", "WARNING") as logs:
                self.server.login.side_effect = error
                self.assertIn(words, sender.test())
                self.assertNotIn(LOGIN[1], "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
