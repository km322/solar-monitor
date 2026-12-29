"""The service entry point: time zone, settings errors, and a real start and stop."""

import argparse
import contextlib
import http.client
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from solar_monitor import __version__, auth, billing, config, pge, run, store, system
from solar_monitor.dev import simulate
from solar_monitor.dev.mockpvs import MockPVS
from solar_monitor.settings_page import Refused
from tests.helpers import LA, Clock, clean_environment, closed_port, private_to_this_user

START_TIMEOUT = 60
SMOKE_CONFIG = '[site]\ntimezone = "America/Los_Angeles"\n[dashboard]\nhost = "127.0.0.1"\n'


class TimezoneTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def this_computer_says(self, *names: str):
        return mock.patch.object(system, "time_zone_names", return_value=iter(names))

    def test_configured_name_wins(self):
        with self.this_computer_says("Europe/Paris"):
            self.assertEqual(config.resolve_timezone("America/Denver"), ZoneInfo("America/Denver"))

    def test_unknown_configured_name_is_an_error(self):
        with self.assertRaises(ZoneInfoNotFoundError):
            config.resolve_timezone("Mars/Olympus_Mons")

    def test_falls_back_to_this_computers_zone(self):
        """Names that are not IANA names are passed over."""
        with self.this_computer_says("Eastern Standard Time", "/etc/localtime", "Europe/Paris", "UTC"):
            self.assertEqual(config.resolve_timezone(None), ZoneInfo("Europe/Paris"))

    def test_undetectable_zone_is_utc_with_a_warning(self):
        with self.this_computer_says(), self.assertLogs("solar_monitor.config", level="WARNING"):
            self.assertEqual(config.resolve_timezone(None), ZoneInfo("UTC"))

    def test_without_a_time_zone_database_the_service_says_how_to_install_one(self):
        """As on Windows without the tzdata package."""
        hidden = self.dir / "tzdata.py"
        hidden.write_text("raise ImportError\n")
        path = os.pathsep.join([str(self.dir), str(config.PROJECT_ROOT)])
        missing = str(self.dir / "config.toml")
        result = subprocess.run(
            [sys.executable, "-m", "solar_monitor.run", "--no-logger", "--config", missing],
            cwd=self.dir,
            env={**os.environ, "PYTHONPATH": path, "PYTHONTZPATH": "", "SOLAR_DATA_DIR": str(self.dir)},
            capture_output=True,
            text=True,
            timeout=START_TIMEOUT,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Python has no time zone database. Install it, for example with:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("config.toml", result.stderr)


class StartupErrorTests(unittest.TestCase):
    """A settings mistake is logged (so it reaches logs/solar.log) and exits 1 instead of crashing."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(clean_environment())
        os.environ["SOLAR_DATA_DIR"] = str(self.dir / "data")
        self.enterContext(mock.patch.object(run, "_configure_logging"))
        self.enterContext(mock.patch.object(run, "_Supervisor"))

    def start(self, config_text: str, *options: str) -> tuple[int, str]:
        path = self.dir / "config.toml"
        path.write_text(config_text)
        with self.assertLogs("solar_monitor", level="ERROR") as logs:
            code = run.main(["--config", str(path), *options])
        run._Supervisor.assert_not_called()
        return code, "\n".join(logs.output)

    def test_unknown_time_zone(self):
        code, output = self.start('[site]\ntimezone = "Mars/Olympus_Mons"\n')
        self.assertEqual(code, 1)
        self.assertIn("Mars/Olympus_Mons", output)

    def test_port_that_is_not_a_number(self):
        code, output = self.start('[dashboard]\nport = "eighty"\n')
        self.assertEqual(code, 1)
        self.assertIn("eighty", output)

    def test_port_out_of_range(self):
        code, output = self.start("[dashboard]\nport = 70000\n")
        self.assertEqual(code, 1)
        self.assertIn("70000", output)

    def test_toml_syntax_error(self):
        code, output = self.start("[site\n")
        self.assertEqual(code, 1)
        self.assertIn("settings are not valid", output)

    def test_a_section_written_as_a_plain_value(self):
        code, output = self.start('site = "America/Los_Angeles"\n')
        self.assertEqual(code, 1)
        self.assertIn("settings are not valid", output)

    def test_a_database_that_cannot_be_opened(self):
        db = self.dir / "data" / "solar.db"
        db.parent.mkdir()
        db.write_bytes(b"not a database " * 100)
        code, output = self.start('[site]\ntimezone = "America/Los_Angeles"\n')
        self.assertEqual(code, 1)
        self.assertIn("cannot open the database", output)
        self.assertIn("file is not a database", output)

    def test_demo_data_that_another_demo_is_using(self):
        """Windows does not let a file be deleted while another program has it open."""
        busy = PermissionError("the file is being used by another process")
        with mock.patch.object(simulate, "generate", side_effect=busy):
            code, output = self.start('[site]\ntimezone = "America/Los_Angeles"\n', "--demo")
        self.assertEqual(code, 1)
        self.assertIn("cannot open the database", output)
        self.assertIn("used by another process", output)

    def test_too_short_serial(self):
        os.environ["PVS_SERIAL"] = "0001"
        code, output = self.start('[site]\ntimezone = "America/Los_Angeles"\n')
        self.assertEqual(code, 1)
        self.assertIn("at least its last 5 characters", output)
        self.assertNotIn("0001", output)


class VersionOptionTests(unittest.TestCase):
    def test_version_prints_the_version_and_exits_0(self):
        result = subprocess.run(
            [sys.executable, "-m", "solar_monitor.run", "--version"],
            cwd=config.PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=START_TIMEOUT,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"Solar Monitor {__version__}")


class LogFileTests(unittest.TestCase):
    def test_the_log_goes_to_the_file_in_a_folder_made_for_it(self):
        with tempfile.TemporaryDirectory() as tmp, clean_environment():
            config_path, log_file = Path(tmp) / "config.toml", Path(tmp) / "logs" / "solar.log"
            config_path.write_text("[dashboard]\nport = 70000\n")
            command = [sys.executable, "-m", "solar_monitor.run", "--config", str(config_path)]
            result = subprocess.run(
                [*command, "--log-file", str(log_file)],
                cwd=config.PROJECT_ROOT,
                capture_output=True,
                text=True,
                timeout=START_TIMEOUT,
            )
            text = log_file.read_text(encoding="utf-8")
        self.assertEqual((result.returncode, result.stderr), (1, ""))
        self.assertIn("cannot start: the settings are not valid", text)


class DemoHouseholdTests(unittest.TestCase):
    def test_the_demo_shows_a_true_up_balance_without_bill_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "demo.db"
            simulate.generate(db, days=2, tz_name="America/Los_Angeles")
            household = run._household(config.Settings(), demo=True)
            conn = store.connect(db)
            try:
                money = billing.money(conn, household, ZoneInfo("America/Los_Angeles"), int(time.time()))
            finally:
                conn.close()
        self.assertIsNotNone(money["true_up"])
        self.assertLess(money["true_up"]["balance"], 0)

    def test_real_bill_details_are_never_replaced_by_the_demo_plan(self):
        settings = config.Settings(billing={"true_up_month": "2027-03"})
        household = run._household(settings, demo=True)
        self.assertEqual(household.true_up_month, "2027-03")
        self.assertEqual(household.seed, {})


class DashboardAddressTests(unittest.TestCase):
    """The addresses other devices on the Wi-Fi can open."""

    def addresses(self, hostname: str | None = None, container_network: bool = False) -> list[str]:
        with (
            mock.patch.object(system, "host_name", return_value="solarpi"),
            mock.patch.object(run.discover, "local_ipv4", return_value="192.168.4.20"),
            mock.patch.object(run.discover, "on_container_network", return_value=container_network),
        ):
            return run.dashboard_urls(8080, run.dashboard_url(8080, hostname))

    def test_the_computers_name_then_its_ip_address(self):
        self.assertEqual(self.addresses(), ["http://solarpi.local:8080", "http://192.168.4.20:8080"])

    def test_a_configured_name_wins_with_or_without_its_domain(self):
        for name in ("sunny", "sunny.local"):
            self.assertEqual(self.addresses(name)[0], "http://sunny.local:8080", name)

    def test_a_container_never_shows_its_own_random_name_or_address(self):
        self.assertEqual(self.addresses(container_network=True), [])
        self.assertEqual(self.addresses("sunny", container_network=True), ["http://sunny.local:8080"])


class StubServer:
    """Stands in for the dashboard server: serves until shut down, giving up after a few seconds.

    Like the real one it looks up often, which is when a signal is noticed on Windows.
    """

    def __init__(self):
        self.serving = threading.Event()
        self.stopped = threading.Event()
        self.closed = False

    def serve_forever(self):
        self.serving.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not self.stopped.wait(0.02):
            pass

    def shutdown(self):
        self.stopped.set()

    def server_close(self):
        self.closed = True


class StubLogger:
    """Stands in for the logger: polls never advance, and ``run`` waits until told to finish."""

    def __init__(self, clock=None, last_poll=None, finish=None):
        self.settings = config.Settings()
        self.clock = clock or Clock()
        self.last_poll = last_poll
        self.finish = finish
        self.stop_event = threading.Event()

    def run(self):
        while not self.stop_event.is_set():
            if self.finish and self.finish():
                return
            self.stop_event.wait(0.01)

    def stop(self):
        self.stop_event.set()


class SupervisorTests(unittest.TestCase):
    """The safety nets that let the system restart the service when it stops working."""

    def setUp(self):
        for name in run.STOP_SIGNALS:
            if hasattr(signal, name):
                signum = getattr(signal, name)
                self.addCleanup(signal.signal, signum, signal.getsignal(signum))
        self.enterContext(mock.patch.object(run, "PORT_RETRY_SECONDS", 0))
        self.enterContext(mock.patch.object(run, "WATCHDOG_SECONDS", 0.01))
        self.enterContext(mock.patch.object(run, "dashboard_urls", return_value=[]))
        self.server = StubServer()

    def supervise(self, logger, open_server=None, clock=None) -> int:
        supervisor = run._Supervisor(logger, clock=clock) if clock else run._Supervisor(logger)
        with self.assertLogs("solar_monitor", level="INFO") as self.logs:
            return supervisor.run(open_server or (lambda: self.server), 8080)

    def later(self, seconds: float, function, *args) -> None:
        """Call ``function(*args)`` after ``seconds``, unless the test has already ended."""
        timer = threading.Timer(seconds, function, args)
        self.addCleanup(timer.cancel)
        timer.start()

    def sigterm_later(self, seconds: float) -> None:
        self.later(seconds, signal.raise_signal, signal.SIGTERM)

    def test_a_logger_that_stops_stops_the_dashboard_with_exit_code_1(self):
        code = self.supervise(StubLogger(finish=self.server.serving.is_set))
        self.assertEqual(code, 1)
        self.assertTrue(self.server.stopped.is_set())
        self.assertTrue(self.server.closed)

    def test_a_logger_that_crashes_stops_the_dashboard_with_exit_code_1(self):
        def crash():
            if self.server.serving.is_set():
                raise RuntimeError("boom")

        code = self.supervise(StubLogger(finish=crash))
        self.assertEqual(code, 1)
        self.assertTrue(self.server.stopped.is_set())
        self.assertIn("the logger crashed", "\n".join(self.logs.output))

    def test_a_hung_poll_stops_everything_with_exit_code_1(self):
        clock = Clock(10_000)
        logger = StubLogger(last_poll=1_700_000_000)
        self.later(0.2, setattr, clock, "now", 10_000 + 3 * 300 + 121)
        code = self.supervise(logger, clock=clock)
        self.assertEqual(code, 1)
        self.assertTrue(self.server.stopped.is_set())
        self.assertTrue(logger.stop_event.is_set())
        self.assertIn("no poll for more than 1020 s", "\n".join(self.logs.output))

    def test_polls_within_the_limit_keep_running(self):
        clock = Clock(10_000)
        logger = StubLogger(last_poll=1_700_000_000)
        self.later(0.2, setattr, clock, "now", 10_000 + 3 * 300 + 120)
        self.sigterm_later(0.5)
        self.assertEqual(self.supervise(logger, clock=clock), 0)
        self.assertNotIn("no poll", "\n".join(self.logs.output))

    def test_each_new_poll_restarts_the_limit(self):
        clock = Clock(10_000)
        logger = StubLogger(last_poll=1_700_000_000)

        def poll_then_wait(now):
            logger.last_poll += 300
            self.later(0.1, setattr, clock, "now", now)

        self.later(0.1, setattr, clock, "now", 11_000)
        self.later(0.2, poll_then_wait, 12_000)
        self.sigterm_later(0.5)
        self.assertEqual(self.supervise(logger, clock=clock), 0)
        self.assertNotIn("no poll", "\n".join(self.logs.output))

    def test_a_wall_clock_jump_is_not_a_hung_poll(self):
        """After the computer wakes up or its clock is corrected, the logger's own clock jumps ahead."""
        wall = Clock(1_700_000_000)
        logger = StubLogger(clock=wall, last_poll=1_700_000_000)
        self.later(0.1, setattr, wall, "now", 1_700_000_000 + 3600)
        self.sigterm_later(0.4)
        self.assertEqual(self.supervise(logger), 0)
        self.assertNotIn("no poll", "\n".join(self.logs.output))

    def test_a_busy_port_or_an_unreadable_database_is_retried(self):
        for error in (OSError("address already in use"), sqlite3.OperationalError("database is locked")):
            with self.subTest(error=error):
                self.server = StubServer()
                attempts = []

                def open_server(error=error, attempts=attempts):
                    attempts.append(1)
                    if len(attempts) == 1:
                        raise error
                    self.sigterm_later(0.1)
                    return self.server

                self.assertEqual(self.supervise(None, open_server), 0)
                self.assertEqual(len(attempts), 2)
                self.assertTrue(self.server.serving.is_set())
                self.assertIn("retrying in 0 s", self.logs.output[0])

    def test_a_stop_signal_ends_the_wait_for_a_busy_port(self):
        self.enterContext(mock.patch.object(run, "PORT_RETRY_SECONDS", 30))

        def busy():
            raise OSError("address already in use")

        self.sigterm_later(0.1)
        started = time.monotonic()
        self.assertEqual(self.supervise(None, busy), 0)
        self.assertLess(time.monotonic() - started, 10)

    def test_an_unreadable_sign_in_key_is_named_and_retried(self):
        attempts = []

        def open_server():
            attempts.append(1)
            if len(attempts) == 1:
                raise auth.SecretError(
                    "cannot use the dashboard sign-in key /x/dashboard.key (Permission denied)"
                )
            self.sigterm_later(0.1)
            return self.server

        self.assertEqual(self.supervise(None, open_server), 0)
        self.assertEqual(len(attempts), 2)
        self.assertIn("dashboard.key", self.logs.output[0])
        self.assertNotIn("port", self.logs.output[0])

    def test_sigterm_while_the_dashboard_is_starting_is_honoured(self):
        supervisor = run._Supervisor(None)

        def open_server():
            signal.raise_signal(signal.SIGTERM)
            return self.server

        self.assertEqual(supervisor.run(open_server, 8080), 0)
        self.assertFalse(self.server.serving.is_set())
        self.assertTrue(self.server.closed)

    def test_outages_are_looked_for_again_after_an_error(self):
        """The clock stands still, so that a slow computer does not look like one that slept."""
        self.enterContext(mock.patch.object(run, "CHECK_SECONDS", 0.05))
        self.enterContext(mock.patch.object(run, "time", mock.Mock(time=lambda: 0)))
        outages = mock.Mock()
        supervisor = run._Supervisor(None, alerts=outages)

        def check():
            if outages.check.call_count == 1:
                raise RuntimeError("boom")
            supervisor.shutdown()

        outages.check.side_effect = check
        with self.assertLogs("solar_monitor", level="ERROR") as logs:
            self.assertEqual(supervisor.run(lambda: self.server, 8080), 0)
        self.assertIn("could not check for something to email about", logs.output[0])
        self.assertGreaterEqual(outages.check.call_count, 2)

    def test_after_a_sleep_the_readings_get_time_to_come_back_before_a_check(self):
        """The wall clock at the start and the end of three waits; the computer slept during the second."""
        times = [0, 600, 600, 9000, 9000, 9600, 9600]
        supervisor = run._Supervisor(None, alerts=mock.Mock())
        supervisor.stop = mock.Mock(wait=mock.Mock(side_effect=[False, False, False, True]))
        with mock.patch.object(run, "time", mock.Mock(time=mock.Mock(side_effect=times))):
            supervisor._check_alerts()
        self.assertEqual(supervisor.alerts.check.call_count, 2)


class ServiceOnlyTests(unittest.TestCase):
    """Only the service itself sends emails and changes ``.env``."""

    def test_alerts_and_settings_are_off_in_the_demo_and_the_practice_modes(self):
        settings = config.Settings(gmail_login=("me@example.com", "secret pw"))
        off = {"demo": False, "mock": False, "trial": False, "no_logger": False, "config": "config.toml"}
        for mode in ("demo", "mock", "trial", "no_logger"):
            args = argparse.Namespace(**{**off, mode: True})
            self.assertIsNone(run._alerts(settings, args, Path("x.db"), LA, ""), mode)
            self.assertIsNone(run._settings_page(args, Path("x.db"), None, None), mode)
        args = argparse.Namespace(**off)
        with self.assertLogs("solar_monitor", level="INFO") as logs:
            self.assertIsNotNone(run._alerts(settings, args, Path("x.db"), LA, ""))
        self.assertNotIn("secret pw", "".join(logs.output))
        self.assertIsNone(run._alerts(config.Settings(), args, Path("x.db"), LA, ""))
        with mock.patch.object(system, "in_container", return_value=True):
            self.assertFalse(run._settings_page(args, Path("x.db"), None, None).editable)

    def test_a_save_is_refused_where_the_next_start_would_fail(self):
        """Also for a mistake that somebody made in ``.env`` or ``config.toml`` by hand."""
        with tempfile.TemporaryDirectory() as tmp, clean_environment():
            env_file, config_file = Path(tmp) / ".env", Path(tmp) / "config.toml"
            args = argparse.Namespace(
                demo=False, mock=False, trial=False, no_logger=False, config=str(config_file), port=None
            )
            page = run._settings_page(args, Path(tmp) / "x.db", None, None)
            page.editable = True
            for env, toml in (
                ("PVS_SERIAL=12\n", ""),
                ("PVS_MAC=nonsense\n", ""),
                ("", "[site]\ntimezone = 'Nowhere'\n"),
                ("", "nonsense"),
            ):
                with self.subTest(env=env, toml=toml):
                    env_file.write_text(env)
                    config_file.write_text(toml)
                    for body in (b"{}", b'{"SOLAR_SITE_NAME": "Home"}'):
                        with self.assertRaisesRegex(Refused, "Nothing was saved"):
                            page.save(body)
                        self.assertEqual(env_file.read_text(), env)


class FakePge:
    """Stands in for ``PgeSync`` in the daily thread: the first check fails, then a pull is due."""

    def __init__(self):
        self.checks = 0
        self.pulled = threading.Event()

    def due(self):
        self.checks += 1
        if self.checks == 1:
            raise RuntimeError("boom")
        return True

    def sync(self, auto=False):
        self.auto_pull = auto
        self.pulled.set()


class PgeWiringTests(unittest.TestCase):
    """The PG&E check is on only with both PGE_ values set (or in the demo); only the real one pulls daily."""

    def setUp(self):
        self.db = Path(self.enterContext(tempfile.TemporaryDirectory())) / "solar.db"
        self.tz = ZoneInfo("America/Los_Angeles")

    def build(self, settings, demo=False, mock_pvs=False):
        sync = run._pge(settings, argparse.Namespace(demo=demo, mock=mock_pvs), self.db, self.tz)
        if sync is not None:
            self.addCleanup(sync.close)
        return sync

    def test_off_without_a_pge_sign_in(self):
        with self.assertNoLogs("solar_monitor", "INFO"):
            self.assertIsNone(self.build(config.Settings()))
            self.assertIsNone(self.build(config.Settings(), mock_pvs=True))

    def test_the_demo_has_a_pretend_pg_e_and_no_daily_pull(self):
        settings = config.Settings(pge_login=("me@example.com", "pw"))
        sync = self.build(settings, demo=True)
        self.assertFalse(sync.auto)
        self.assertIsInstance(sync.make_client(), pge.DemoClient)

    def test_the_real_service_pulls_daily_and_mock_only_when_asked(self):
        settings = config.Settings(pge_login=("me@example.com", "secret pw"), pge_account="1234")
        with (
            mock.patch.object(pge, "opower_problem", return_value=None),
            self.assertLogs("solar_monitor", "INFO") as logs,
        ):
            sync = self.build(settings)
            practice = self.build(settings, mock_pvs=True)
        self.assertTrue(sync.auto)
        self.assertFalse(practice.auto)
        self.assertIsNone(sync.problem)
        client = sync.make_client()
        self.assertIsInstance(client, pge.OpowerClient)
        self.assertEqual(client._wanted, "1234")
        self.assertIn("PG&E check is on", logs.output[0])
        self.assertNotIn("secret pw", "\n".join(logs.output))

    def test_a_missing_opower_is_logged_and_shown_instead_of_crashing(self):
        settings = config.Settings(pge_login=("me@example.com", "pw"))
        with (
            mock.patch.object(pge, "opower_problem", return_value=pge.INSTALL_HINT),
            self.assertLogs("solar_monitor", "WARNING") as logs,
        ):
            sync = self.build(settings)
        self.assertEqual(sync.problem, pge.INSTALL_HINT)
        self.assertIn("-m pip install opower", logs.output[0])

    def test_the_daily_thread_pulls_when_due_and_survives_a_failure(self):
        self.enterContext(mock.patch.object(run, "PGE_FIRST_CHECK_SECONDS", 0.01))
        self.enterContext(mock.patch.object(run, "PGE_CHECK_SECONDS", 0.01))
        fake = FakePge()
        supervisor = run._Supervisor(None, pge=fake)
        thread = threading.Thread(target=supervisor._pull_pge_daily)
        with self.assertLogs("solar_monitor", "ERROR") as logs:
            thread.start()
            self.assertTrue(fake.pulled.wait(5))
            supervisor.stop.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(fake.auto_pull)
        self.assertIn("the daily PG&E pull failed", logs.output[0])


class ServiceSmokeTests(unittest.TestCase):
    """Windows can't ask a process to stop with SIGTERM, so there Ctrl+Break is sent instead."""

    STOP = signal.CTRL_BREAK_EVENT if system.WINDOWS else signal.SIGTERM
    OWN_GROUP = subprocess.CREATE_NEW_PROCESS_GROUP if system.WINDOWS else 0

    def test_starts_serves_and_exits_cleanly_when_asked_to_stop(self):
        with tempfile.TemporaryDirectory() as tmp, clean_environment():
            reply, returncode, stderr = self.start_and_stop(Path(tmp), "--no-logger")
        self.assertEqual(reply["state"], "waiting")
        self.assertEqual(returncode, 0, stderr)
        self.assertNotIn("Traceback", stderr)
        self.assertEqual(stderr.count(f"starting Solar Monitor {__version__}"), 1, stderr)

    def test_first_start_on_a_fresh_data_folder_creates_the_database(self):
        """When the first poll happens is covered with a fake clock in test_logger."""
        with tempfile.TemporaryDirectory() as tmp, clean_environment():
            data = Path(tmp) / "new"
            _, returncode, stderr = self.start_and_stop(data, "--mock")
            expected = store.connect(Path(tmp) / "expected.db")
            try:
                expected_schema = self.schema(expected)
            finally:
                expected.close()
            created = sqlite3.connect(f"{(data / 'mock.db').as_uri()}?mode=ro", uri=True)
            try:
                schema = self.schema(created)
                polls = created.execute("SELECT ok, error FROM polls").fetchall()
            finally:
                created.close()
        self.assertEqual(returncode, 0, stderr)
        self.assertNotIn("Traceback", stderr)
        self.assertEqual(schema, expected_schema)
        self.assertTrue(all(poll == (1, None) for poll in polls), polls)

    def test_the_service_signs_in_and_runs_the_practice_check_from_the_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp, clean_environment():
            env = {"DASHBOARD_USERNAME": "family", "DASHBOARD_PASSWORD": "sun shine 42"}
            replies, returncode, stderr = self.start_and_stop(
                Path(tmp) / "data", "--demo", env, self.sign_in_and_check
            )
            private_key = private_to_this_user(Path(tmp) / "data" / "dashboard.key")
        self.assertEqual(returncode, 0, stderr)
        self.assertNotIn("Traceback", stderr)
        self.assertTrue(private_key)
        signed_out, session, result, live = replies
        self.assertEqual(signed_out, 401)
        self.assertEqual(live, 404)
        features = {"check": True, "pge": True, "live": False, "update": False, "settings": False}
        self.assertEqual(session, {**features, "version": __version__})
        self.assertTrue(result["practice"])
        self.assertEqual((result["failures"], result["finished"]), (0, True))
        self.assertFalse(result["logger"]["running"])

    def test_the_service_hands_the_dashboard_the_real_check_and_its_running_logger(self):
        with tempfile.TemporaryDirectory() as tmp, clean_environment():
            env = {"DASHBOARD_USERNAME": "family", "DASHBOARD_PASSWORD": "sun shine 42"}
            data = Path(tmp) / "data"
            replies, returncode, stderr = self.start_and_stop(data, "--mock", env, self.sign_in_and_check)
        self.assertEqual(returncode, 0, stderr)
        _, session, result, live = replies
        features = {"check": True, "pge": False, "live": True, "update": False, "settings": False}
        self.assertEqual(session, {**features, "version": __version__})
        self.assertTrue(live["ok"], live)
        self.assertEqual(
            set(live),
            {"ok", "ts", "solar_kw", "home_kw", "grid_kw", "grid_direction", "state", "message"}
            | {"home_below_zero"},
        )
        self.assertFalse(result["practice"])
        self.assertEqual((result["failures"], result["finished"]), (0, True))
        self.assertTrue(result["logger"]["running"])
        self.assertTrue(result["logger"]["address"].startswith("127.0.0.1:"), result["logger"])

    @unittest.skipIf(system.WINDOWS, "on Windows only the installed service can start itself again")
    def test_saved_settings_are_in_use_after_the_restart(self):
        with tempfile.TemporaryDirectory() as tmp, clean_environment(), MockPVS() as pvs:
            env_file = Path(tmp) / ".env"
            env_file.write_text(f"PVS_HOST={pvs.address}\nPVS_SERIAL={pvs.state.serial}\n")
            names, returncode, stderr = self.start_and_stop(Path(tmp) / "data", visit=self.rename)
            self.assertIn("SOLAR_SITE_NAME=New Name\n", env_file.read_text())
        self.assertEqual(names, ["Our Solar", "New Name"])
        self.assertEqual(returncode, 0, stderr)
        self.assertNotIn("Traceback", stderr)
        self.assertEqual(stderr.count(f"starting Solar Monitor {__version__}"), 2, stderr)

    def rename(self, base: str) -> list[str]:
        """The dashboard's name before and after changing it on the Settings screen."""

        def get(path: str) -> dict:
            with urllib.request.urlopen(base + path, timeout=5) as answer:
                return json.loads(answer.read())

        names = [get("/api/now")["site_name"]]
        started = get("/api/settings")["started"]
        change = urllib.request.Request(
            f"{base}/api/settings", b'{"SOLAR_SITE_NAME": "New Name"}', {"Content-Type": "application/json"}
        )
        urllib.request.urlopen(change, timeout=5).close()
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            with contextlib.suppress(OSError, http.client.HTTPException):
                if get("/api/settings")["started"] != started:
                    break
            time.sleep(0.1)
        return [*names, get("/api/now")["site_name"]]

    def sign_in_and_check(self, base: str) -> tuple:
        """The API's status when signed out; when signed in, its session, check and live answers.

        Without a live feed the last one is the status of ``/api/live``.
        """
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        try:
            opener.open(f"{base}/api/now", timeout=10)
            signed_out = 200
        except urllib.error.HTTPError as error:
            error.close()
            signed_out = error.code
        form = b"username=family&password=sun+shine+42"
        opener.open(
            urllib.request.Request(f"{base}/login", data=form, headers={"Origin": base}), timeout=10
        ).close()
        with opener.open(f"{base}/api/session", timeout=10) as response:
            session = json.loads(response.read())
        check_request = urllib.request.Request(f"{base}/api/check", data=b"", headers={"Origin": base})
        with opener.open(check_request, timeout=START_TIMEOUT) as response:
            result = json.loads(response.read())
        try:
            with opener.open(f"{base}/api/live", timeout=10) as response:
                live = json.loads(response.read())
        except urllib.error.HTTPError as error:
            error.close()
            live = error.code
        return signed_out, session, result, live

    def schema(self, conn: sqlite3.Connection) -> list:
        return [
            tuple(row)
            for row in conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
        ]

    def start_and_stop(self, data: Path, mode: str | None = None, extra_env=None, visit=None) -> tuple:
        """Start the service, in ``mode`` if given, wait for the dashboard, then ask it to stop.

        The first value returned is ``/api/now``, or what ``visit(base_url)`` returns when given.
        """
        port = closed_port()
        config_path = data.parent / "config.toml"
        config_path.write_text(SMOKE_CONFIG)
        env = {**os.environ, **(extra_env or {}), "SOLAR_DATA_DIR": str(data), "PYTHONUNBUFFERED": "1"}
        command = [sys.executable, "-m", "solar_monitor.run", *([mode] if mode else []), "--port", str(port)]
        process = subprocess.Popen(
            [*command, "--config", str(config_path)],
            cwd=config.PROJECT_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=self.OWN_GROUP,
        )
        try:
            reply = self.wait_for_dashboard(port, process)
            if visit:
                reply = visit(f"http://127.0.0.1:{port}")
            process.send_signal(self.STOP)
            _, stderr = process.communicate(timeout=START_TIMEOUT)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        return reply, process.returncode, stderr

    def wait_for_dashboard(self, port: int, process: subprocess.Popen) -> dict:
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail(f"the service exited early with code {process.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/now", timeout=2) as response:
                    if response.status == 200:
                        return json.loads(response.read())
            except urllib.error.HTTPError as error:
                error.close()
                if error.code == 401:
                    return {}
                time.sleep(0.1)
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.1)
        self.fail("the dashboard did not answer in time")


if __name__ == "__main__":
    unittest.main()
