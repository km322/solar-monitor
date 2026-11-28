"""The launchd service definition, its install guard and its status report."""

import plistlib
import shutil
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from solar_monitor import service, store
from solar_monitor.config import Settings

NOW = 1_800_000_000
LAUNCHCTL_PRINT = "\tstate = running\n\tpid = 4242\n\tlast exit code = (never exited)\n\tprogram = x\n"


class ServiceTests(unittest.TestCase):
    def test_plist_runs_the_app_and_restarts_it(self):
        plist = service.plist_contents("/usr/bin/python3", Path("/Users/x/solar-monitor"))
        self.assertEqual(plist["ProgramArguments"][:3], ["/usr/bin/python3", "-m", "solar_monitor.run"])
        self.assertIn("--log-file", plist["ProgramArguments"])
        self.assertTrue(plist["KeepAlive"])
        self.assertTrue(plist["RunAtLoad"])
        self.assertEqual(plist["WorkingDirectory"], "/Users/x/solar-monitor")

    def test_plist_is_not_throttled_keeps_files_private_and_allows_many_connections(self):
        plist = service.plist_contents("/usr/bin/python3", Path("/Users/x/solar-monitor"))
        self.assertEqual(plist["ProcessType"], "Interactive")
        self.assertEqual(plist["Umask"], 0o077)
        self.assertGreaterEqual(plist["SoftResourceLimits"]["NumberOfFiles"], 4096)

    def test_plist_survives_serialization(self):
        plist = service.plist_contents("/usr/bin/python3", Path("/Users/x/solar-monitor"))
        self.assertEqual(plistlib.loads(plistlib.dumps(plist)), plist)

    def test_protected_folders_are_detected(self):
        with mock.patch.object(Path, "home", return_value=Path("/Users/x")):
            for path, folder in (
                ("/Users/x/Downloads/solar-monitor", "~/Downloads"),
                ("/Users/x/Documents/code/solar-monitor", "~/Documents"),
                ("/Users/x/Library/Mobile Documents/iCloud/solar-monitor", "~/Library/Mobile Documents"),
                ("/Volumes/USB/solar-monitor", "/Volumes"),
                ("/Users/x/solar-monitor", None),
                ("/Users/x/Library/solar-monitor", None),
            ):
                with self.subTest(path=path):
                    self.assertEqual(service.protected_folder(Path(path)), folder)

    def test_install_refuses_inside_downloads(self):
        output = StringIO()
        with (
            mock.patch.object(service, "protected_folder", return_value="~/Downloads"),
            mock.patch.object(service, "_launchctl") as launchctl,
            redirect_stdout(output),
        ):
            self.assertEqual(service.install(), 1)
            launchctl.assert_not_called()
        self.assertIn("inside ~/Downloads", output.getvalue())


class StatusTests(unittest.TestCase):
    """``status`` shows whether launchd runs the service and whether the service itself reached the PVS."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "solar.db"
        self.plist = self.dir / "com.solar-monitor.plist"
        self.enterContext(mock.patch.object(service, "PLIST_PATH", self.plist))
        settings = Settings(data_dir=self.dir)
        self.enterContext(mock.patch.object(service, "load_settings", return_value=settings))
        self.enterContext(mock.patch.object(service.time, "time", return_value=NOW))

    def record(self, *polls):
        conn = store.connect(self.db)
        for ts, error in polls:
            store.record_poll(conn, ts, "192.168.1.50", None if error else {"gateway": {}}, error)
        conn.close()

    def install_plist(self, python):
        with self.plist.open("wb") as handle:
            plistlib.dump(service.plist_contents(python, self.dir), handle)

    def status(self, launchctl_code=0) -> tuple[int, str]:
        output = StringIO()
        result = CompletedProcess([], launchctl_code, LAUNCHCTL_PRINT, "")
        with mock.patch.object(service, "_launchctl", return_value=result), redirect_stdout(output):
            code = service.status()
        return code, output.getvalue()

    def test_running_service_with_a_good_last_poll(self):
        self.install_plist(service.sys.executable)
        self.record((NOW - 900, None), (NOW - 180, None))
        code, output = self.status()
        self.assertEqual(code, 0)
        self.assertIn("state = running", output)
        self.assertIn("pid = 4242", output)
        self.assertIn("Last poll: OK", output)
        self.assertIn("(3 min ago)", output)
        self.assertNotIn("no longer exists", output)

    def test_a_failing_service_points_at_the_local_network_permission(self):
        self.install_plist(service.sys.executable)
        self.record((NOW - 3600, None), (NOW - 60, "PVSUnreachable: [Errno 65] No route to host"))
        code, output = self.status()
        self.assertEqual(code, 0)
        self.assertIn("Last poll: FAILED", output)
        self.assertIn("No route to host", output)
        self.assertIn("Last successful poll:", output)
        self.assertIn("(60 min ago)", output)
        self.assertIn("Local Network", output)

    def test_no_successful_poll_yet(self):
        self.install_plist(service.sys.executable)
        self.record((NOW - 60, "PVSUnreachable: timed out"))
        _, output = self.status()
        self.assertIn("No successful poll yet.", output)

    def test_before_the_first_poll(self):
        self.install_plist(service.sys.executable)
        _, output = self.status()
        self.assertIn("No polls recorded yet.", output)
        self.assertFalse(self.db.exists())

    def test_the_database_is_only_read(self):
        """While the service runs, its newest polls are still in the WAL file; status must not move them."""
        self.install_plist(service.sys.executable)
        running = self.dir / "running"
        running.mkdir()
        conn = store.connect(running / "solar.db")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        store.record_poll(conn, NOW - 60, "192.168.1.50", {"gateway": {}}, None)
        conn.commit()
        for name in ("solar.db", "solar.db-wal"):
            shutil.copy(running / name, self.dir / name)
        conn.close()
        before = self.db.read_bytes()
        _, output = self.status()
        self.assertIn("Last poll: OK", output)
        self.assertEqual(self.db.read_bytes(), before)

    def test_invalid_settings_are_explained_without_a_traceback(self):
        self.install_plist(service.sys.executable)
        try:
            tomllib.loads("[pvs\n")
        except tomllib.TOMLDecodeError as exc:
            syntax_error = exc
        for error in (syntax_error, TypeError("port must be a number")):
            with self.subTest(error=error), mock.patch.object(service, "load_settings", side_effect=error):
                code, output = self.status()
                self.assertEqual(code, 1)
                self.assertIn("state = running", output)
                self.assertIn(f"The settings are not valid ({error})", output)
                self.assertIn("config.toml", output)

    def test_warns_when_the_services_python_is_gone(self):
        missing = str(self.dir / "python3.12")
        self.install_plist(missing)
        code, output = self.status()
        self.assertEqual(code, 0)
        self.assertIn(f"The service's Python ({missing}) no longer exists", output)
        self.assertIn("service install", output)

    def test_installed_but_not_running_still_shows_the_last_poll(self):
        self.install_plist(service.sys.executable)
        self.record((NOW - 60, None))
        code, output = self.status(launchctl_code=113)
        self.assertEqual(code, 1)
        self.assertIn("Installed but not running.", output)
        self.assertIn("Last poll: OK", output)

    def test_not_installed(self):
        code, output = self.status()
        self.assertEqual(code, 1)
        self.assertIn("not installed", output)


if __name__ == "__main__":
    unittest.main()
