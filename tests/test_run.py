"""The service entry point: time zone, settings errors, and a real start and stop."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from solar_monitor import config, run
from tests.helpers import clean_environment, closed_port

START_TIMEOUT = 20
SMOKE_CONFIG = '[site]\ntimezone = "America/Los_Angeles"\n[dashboard]\nhost = "127.0.0.1"\n'


class TimezoneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def localtime_link(self, target: Path) -> Path:
        link = self.dir / "localtime"
        link.symlink_to(target)
        return link

    def test_configured_name_wins(self):
        self.assertEqual(config.resolve_timezone("America/Denver"), ZoneInfo("America/Denver"))

    def test_unknown_configured_name_is_an_error(self):
        with self.assertRaises(ZoneInfoNotFoundError):
            config.resolve_timezone("Mars/Olympus_Mons")

    def test_falls_back_to_this_computers_zone(self):
        zone_file = self.dir / "zoneinfo" / "Europe" / "Paris"
        zone_file.parent.mkdir(parents=True)
        zone_file.touch()
        with mock.patch.object(config, "LOCALTIME", self.localtime_link(zone_file)):
            self.assertEqual(config.resolve_timezone(None), ZoneInfo("Europe/Paris"))

    def test_undetectable_zone_is_utc_with_a_warning(self):
        with (
            mock.patch.object(config, "LOCALTIME", self.localtime_link(self.dir / "elsewhere")),
            self.assertLogs("solar_monitor.config", level="WARNING"),
        ):
            self.assertEqual(config.resolve_timezone(None), ZoneInfo("UTC"))


class StartupErrorTests(unittest.TestCase):
    """A settings mistake is logged (so it reaches logs/solar.log) and exits 1 instead of crashing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.enterContext(clean_environment())
        os.environ["SOLAR_DATA_DIR"] = str(self.dir / "data")
        self.enterContext(mock.patch.object(run, "_configure_logging"))
        self.enterContext(mock.patch.object(run, "_Supervisor"))

    def start(self, config_text: str) -> tuple[int, str]:
        path = self.dir / "config.toml"
        path.write_text(config_text)
        with self.assertLogs("solar_monitor", level="ERROR") as logs:
            code = run.main(["--config", str(path)])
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

    def test_too_short_serial(self):
        os.environ["PVS_SERIAL"] = "0001"
        code, output = self.start('[site]\ntimezone = "America/Los_Angeles"\n')
        self.assertEqual(code, 1)
        self.assertIn("at least its last 5 characters", output)
        self.assertNotIn("0001", output)


class ServiceSmokeTests(unittest.TestCase):
    def test_starts_serves_and_exits_cleanly_on_sigterm(self):
        with tempfile.TemporaryDirectory() as tmp, clean_environment():
            port = closed_port()
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(SMOKE_CONFIG)
            env = {**os.environ, "SOLAR_DATA_DIR": tmp, "PYTHONUNBUFFERED": "1"}
            command = [sys.executable, "-m", "solar_monitor.run", "--no-logger", "--port", str(port)]
            process = subprocess.Popen(
                [*command, "--config", str(config_path)],
                cwd=config.PROJECT_ROOT,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                reply = self.wait_for_dashboard(port, process)
                process.send_signal(signal.SIGTERM)
                _, stderr = process.communicate(timeout=START_TIMEOUT)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        self.assertEqual(reply["state"], "waiting")
        self.assertEqual(process.returncode, 0, stderr)
        self.assertNotIn("Traceback", stderr)

    def wait_for_dashboard(self, port: int, process: subprocess.Popen) -> dict:
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail(f"the service exited early with code {process.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/now", timeout=2) as response:
                    if response.status == 200:
                        return json.loads(response.read())
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.1)
        self.fail("the dashboard did not answer in time")


if __name__ == "__main__":
    unittest.main()
