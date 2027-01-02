"""The service commands every system shares, and the launchd backend for macOS."""

import plistlib
import shutil
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path, PurePosixPath
from subprocess import CompletedProcess
from unittest import mock

from solar_monitor import service, service_macos, service_windows, store, system
from solar_monitor.config import Settings
from solar_monitor.service_state import State

NOW = 1_800_000_000
LAUNCHCTL_PRINT = (
    "gui/501/com.solar-monitor = {\n\tstate = running\n\tprogram = x\n\tpid = 4242\n"
    "\tlast exit code = (never exited)\n\tresource coalition = {\n\t\tstate = active\n\t}\n}\n"
)
LAUNCHCTL_PRINT_CRASHED = (
    "gui/501/com.solar-monitor = {\n\tstate = not running\n\tprogram = x\n"
    "\tlast exit code = 1\n\tresource coalition = {\n\t\tstate = active\n\t}\n}\n"
)


class LaunchdTests(unittest.TestCase):
    def test_plist_runs_the_app_and_restarts_it(self):
        plist = service_macos.plist_contents("/usr/bin/python3", Path("/Users/x/solar-monitor"))
        self.assertEqual(plist["ProgramArguments"][:3], ["/usr/bin/python3", "-m", "solar_monitor.run"])
        self.assertIn("--log-file", plist["ProgramArguments"])
        self.assertTrue(plist["KeepAlive"])
        self.assertTrue(plist["RunAtLoad"])
        self.assertEqual(plist["WorkingDirectory"], str(Path("/Users/x/solar-monitor")))

    def test_plist_is_not_throttled_keeps_files_private_and_allows_many_connections(self):
        plist = service_macos.plist_contents("/usr/bin/python3", Path("/Users/x/solar-monitor"))
        self.assertEqual(plist["ProcessType"], "Interactive")
        self.assertEqual(plist["Umask"], 0o077)
        self.assertGreaterEqual(plist["SoftResourceLimits"]["NumberOfFiles"], 4096)

    @unittest.skipIf(system.WINDOWS, "these are macOS paths")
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
                    self.assertEqual(service_macos.protected_folder(Path(path)), folder)

    def test_install_refuses_inside_downloads(self):
        output = StringIO()
        with (
            mock.patch.object(service_macos, "protected_folder", return_value="~/Downloads"),
            mock.patch.object(service_macos, "_launchctl") as launchctl,
            redirect_stdout(output),
        ):
            self.assertEqual(service_macos.install(), 1)
            launchctl.assert_not_called()
        self.assertIn("inside ~/Downloads", output.getvalue())

    def test_the_suggested_move_works_for_a_folder_with_an_apostrophe(self):
        output = StringIO()
        with (
            mock.patch.object(service_macos, "protected_folder", return_value="~/Downloads"),
            mock.patch.object(service_macos, "PROJECT_ROOT", PurePosixPath("/Users/x/Downloads/Ket's code")),
            redirect_stdout(output),
        ):
            service_macos.install()
        self.assertIn("mv '/Users/x/Downloads/Ket'\"'\"'s code' ~/solar-monitor\n", output.getvalue())


class MacInstallTests(unittest.TestCase):
    """Installing and uninstalling against a pretend ``launchctl``."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plist = self.dir / "LaunchAgents" / "com.solar-monitor.plist"
        self.commands = []
        self.bootstrap_error = ""
        for name, value in (
            ("PLIST_PATH", self.plist),
            ("LOGS", self.dir / "logs"),
            ("protected_folder", lambda: None),
            ("_domain", lambda: "gui/501"),
            ("_launchctl", self.launchctl),
        ):
            self.enterContext(mock.patch.object(service_macos, name, value))

    def launchctl(self, *args) -> CompletedProcess:
        self.commands.append(args)
        error = self.bootstrap_error if args[0] == "bootstrap" else ""
        return CompletedProcess(args, 1 if error else 0, "", error)

    def output_of(self, action) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output):
            code = action()
        return code, output.getvalue()

    def test_install_starts_the_agent_and_installing_again_replaces_it(self):
        bootout, bootstrap = [(verb, "gui/501", str(self.plist)) for verb in ("bootout", "bootstrap")]
        for expected in ([bootstrap], [bootout, bootstrap]):
            with self.subTest(expected=expected):
                self.commands.clear()
                code, output = self.output_of(service_macos.install)
                self.assertEqual(code, 0)
                self.assertIn("Installed and started", output)
                self.assertEqual(self.commands, expected)
        with self.plist.open("rb") as handle:
            self.assertEqual(plistlib.load(handle), service_macos.plist_contents())
        self.assertTrue((self.dir / "logs").is_dir())

    def test_an_agent_that_cannot_start_is_reported(self):
        self.bootstrap_error = "Bootstrap failed: 5: Input/output error"
        code, output = self.output_of(service_macos.install)
        self.assertEqual(code, 1)
        self.assertIn(self.bootstrap_error, output)
        self.assertNotIn("Installed", output)

    def test_sudo_is_refused_but_a_real_root_login_is_not(self):
        with (
            mock.patch.object(service_macos.os, "getuid", create=True, return_value=0),
            mock.patch.dict(service_macos.os.environ, SUDO_USER="sol"),
        ):
            for action in (service_macos.install, service_macos.uninstall):
                with self.subTest(action=action.__name__), self.assertRaises(SystemExit) as stop:
                    action()
                self.assertIn("without sudo", str(stop.exception))
        self.assertEqual(self.commands, [])
        self.assertFalse(self.plist.exists())
        with (
            mock.patch.object(service_macos.os, "getuid", create=True, return_value=0),
            mock.patch.dict(service_macos.os.environ),
        ):
            service_macos.os.environ.pop("SUDO_USER", None)
            self.assertEqual(self.output_of(service_macos.install)[0], 0)

        self.output_of(service_macos.install)
        self.commands.clear()
        code, output = self.output_of(service_macos.uninstall)
        self.assertEqual(code, 0)
        self.assertIn("Stopped and removed", output)
        self.assertEqual(self.commands, [("bootout", "gui/501", str(self.plist))])
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.output_of(service_macos.uninstall), (0, "The service is not installed.\n"))
        self.assertEqual(len(self.commands), 1)


class StatusTests(unittest.TestCase):
    """``status`` shows whether launchd runs the service and whether the service itself reached the PVS."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.dir / "solar.db"
        self.plist = self.dir / "com.solar-monitor.plist"
        self.enterContext(mock.patch.object(service, "_backend", return_value=service_macos))
        self.enterContext(mock.patch.object(service, "LAST_EXIT", self.dir / "last-exit"))
        self.enterContext(mock.patch.object(service_macos, "PLIST_PATH", self.plist))
        self.enterContext(mock.patch.object(service_macos, "_domain", return_value="gui/501"))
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
            plistlib.dump(service_macos.plist_contents(python, self.dir), handle)

    def status(self, launchctl_code=0, launchctl_print=LAUNCHCTL_PRINT) -> tuple[int, str]:
        output = StringIO()
        result = CompletedProcess([], launchctl_code, launchctl_print, "")
        with mock.patch.object(service_macos, "_launchctl", return_value=result), redirect_stdout(output):
            code = service.status()
        return code, output.getvalue()

    def test_running_service_with_a_good_last_poll(self):
        self.install_plist(sys.executable)
        self.record((NOW - 900, None), (NOW - 180, None))
        code, output = self.status()
        self.assertEqual(code, 0)
        self.assertIn("state = running", output)
        self.assertIn("pid = 4242", output)
        self.assertNotIn("active", output)
        self.assertIn("Last poll: OK", output)
        self.assertIn("(3 min ago)", output)
        self.assertNotIn("no longer exists", output)

    def test_a_failing_service_shows_the_reason_and_what_to_try(self):
        self.install_plist(sys.executable)
        self.record((NOW - 3600, None), (NOW - 60, "PVSUnreachable: [Errno 65] No route to host"))
        with mock.patch.object(service.system, "background_tip", return_value="Try this."):
            code, output = self.status()
        self.assertEqual(code, 0)
        self.assertIn("Last poll: FAILED", output)
        self.assertIn("No route to host", output)
        self.assertIn("Last successful poll:", output)
        self.assertIn("(60 min ago)", output)
        self.assertIn("Try this.", output)

    def test_no_successful_poll_yet(self):
        self.install_plist(sys.executable)
        self.record((NOW - 60, "PVSUnreachable: timed out"))
        _, output = self.status()
        self.assertIn("No successful poll yet.", output)

    def test_before_the_first_poll(self):
        self.install_plist(sys.executable)
        _, output = self.status()
        self.assertIn("No polls recorded yet.", output)
        self.assertFalse(self.db.exists())

    def test_the_database_is_only_read(self):
        """While the service runs, its newest polls are still in the WAL file; status must not move them."""
        self.install_plist(sys.executable)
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
        self.install_plist(sys.executable)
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
        self.install_plist(sys.executable)
        self.record((NOW - 60, None))
        code, output = self.status(launchctl_code=113, launchctl_print="")
        self.assertEqual(code, 1)
        self.assertIn("Installed but not running.", output)
        self.assertIn("Last poll: OK", output)

    def test_a_crashed_app_that_waits_for_its_restart_is_not_running(self):
        self.install_plist(sys.executable)
        code, output = self.status(launchctl_print=LAUNCHCTL_PRINT_CRASHED)
        self.assertEqual(code, 1)
        lines = output.splitlines()
        self.assertEqual(lines[:2], ["state = not running", "last exit code = 1"])
        self.assertEqual(lines[2], "Installed but not running.")

    def test_not_installed(self):
        code, output = self.status()
        self.assertEqual(code, 1)
        self.assertIn("not installed", output)


class SharedTests(unittest.TestCase):
    """What ``service`` itself does around the backend of the system it runs on."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.backend = mock.Mock()
        self.enterContext(mock.patch.object(service, "_backend", return_value=self.backend))
        self.enterContext(mock.patch.object(service, "LAST_EXIT", self.dir / "last-exit"))
        settings = Settings(data_dir=self.dir, web_port=18080)
        self.load = self.enterContext(mock.patch.object(service, "load_settings", return_value=settings))

    def output_of(self, action) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output):
            code = service.main([action])
        return code, output.getvalue()

    def test_status_shows_the_facts_then_the_last_exit_then_the_hints(self):
        (self.dir / "last-exit").write_text("killed KILL\n")
        self.backend.state.return_value = State(True, ["state = active", "pid = 7"], None, ["Fix this."])
        code, output = self.output_of("status")
        self.assertEqual(code, 0)
        lines = output.splitlines()
        self.assertEqual(lines[:2], ["state = active", "pid = 7"])
        self.assertRegex(lines[2], r"^last exit = killed KILL \(20\d\d-")
        self.assertEqual(lines[3:], ["Fix this.", "No polls recorded yet."])

    def test_linux_and_windows_open_the_configured_port(self):
        self.backend.install.return_value = 0
        with mock.patch.object(service.sys, "platform", "linux"):
            self.assertEqual(self.output_of("install"), (0, ""))
        self.backend.install.assert_called_once_with(18080)

    def test_install_stops_at_invalid_settings_instead_of_starting_a_crash_loop(self):
        self.load.side_effect = ValueError("bad port")
        with mock.patch.object(service.sys, "platform", "win32"):
            code, output = self.output_of("install")
        self.assertEqual(code, 1)
        self.assertIn("bad port", output)
        self.backend.install.assert_not_called()

    def test_install_stops_at_a_time_zone_or_port_the_app_refuses(self):
        for settings in (Settings(timezone="PST"), Settings(web_port=80800)):
            self.load.return_value = settings
            for platform in ("linux", "win32"):
                with self.subTest(settings=settings, platform=platform):
                    with mock.patch.object(service.sys, "platform", platform):
                        code, output = self.output_of("install")
                    self.assertEqual(code, 1)
                    self.assertIn("The settings are not valid", output)
        self.backend.install.assert_not_called()

    def test_install_stops_without_a_time_zone_database_and_says_how_to_get_one(self):
        with (
            mock.patch.object(service.system, "time_zone_problem", return_value="Install tzdata."),
            mock.patch.object(service.sys, "platform", "win32"),
        ):
            self.assertEqual(self.output_of("install"), (1, "Install tzdata.\n"))
        self.backend.install.assert_not_called()

    def test_macos_installs_without_reading_the_settings(self):
        self.backend.install.return_value = 0
        with mock.patch.object(service.sys, "platform", "darwin"):
            self.assertEqual(self.output_of("install"), (0, ""))
        self.backend.install.assert_called_once_with()
        self.load.assert_not_called()


class BackendTests(unittest.TestCase):
    def test_each_system_gets_its_own_service_manager(self):
        for platform, module in (("darwin", service_macos), ("win32", service_windows)):
            with self.subTest(platform=platform), mock.patch.object(service.sys, "platform", platform):
                self.assertIs(service._backend(), module)

    def test_an_unknown_system_is_pointed_to_docker_and_the_plain_command(self):
        with mock.patch.object(service.sys, "platform", "freebsd14"), self.assertRaises(SystemExit) as stop:
            service.main(["install"])
        self.assertIn("freebsd14", str(stop.exception))
        self.assertIn("Docker", str(stop.exception))
        self.assertIn("-m solar_monitor.run", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
