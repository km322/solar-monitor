"""The Task Scheduler backend, against a pretend Task Scheduler that reads the real task definition."""

import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from solar_monitor import run, service_windows, system

SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
SCHEMA = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class PretendWindows:
    """Answers the commands the backend runs, as Task Scheduler and Windows Firewall would.

    ``refuses`` holds the ``schtasks`` options and ``netsh`` actions that fail, as without
    administrator rights.
    """

    def __init__(self, pid_file: Path):
        self.pid_file = pid_file
        self.task: ET.Element | None = None
        self.state = "Ready"
        self.result = 0
        self.app_starts = True
        self.refuses: set[str] = set()
        self.rules: list[tuple[str, ...]] = []
        self.actions: list[str] = []

    def __call__(self, *command, **options) -> CompletedProcess:
        program, *args = command
        output, ok = getattr(self, program)(*args), True
        if output is None:
            output, ok = "", False
        return CompletedProcess(command, 0 if ok else 1, output, "" if ok else "Zugriff verweigert")

    def whoami(self, *args) -> str:
        return f'"pc\\josé","{SID}"\n'

    def powershell(self, *args) -> str:
        if self.task is None:
            return ""
        python = self.find("Actions/t:Exec/t:Command")
        return json.dumps({"state": self.state, "result": self.result, "python": python})

    def schtasks(self, action, _, name, *options) -> str | None:
        assert name == "Solar Monitor"
        if action in self.refuses:
            return None
        self.actions.append(action)
        if action == "/Create":
            self.task = ET.fromstring(Path(options[1]).read_text(encoding="utf-16"))
            self.state = "Ready"
        elif action == "/Change":
            self.state = "Running" if self.state == "Running" else "Disabled"
        elif action == "/End":
            self.state = "Disabled"
        elif action == "/Run" and self.app_starts:
            self.state = "Running"
            self.pid_file.write_text("4242")
        elif action == "/Delete":
            self.task = None
        return ""

    def netsh(self, _, __, action, ___, *options) -> str | None:
        if action in self.refuses or (action != "add" and not self.rules):
            return None
        if action == "add":
            self.rules.append(options)
        elif action == "delete":
            self.rules.clear()
        return ""

    def find(self, path: str) -> str:
        return self.task.find(f"t:{path}", SCHEMA).text


class ServiceWindowsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.pid_file = self.dir / "service.pid"
        self.windows = PretendWindows(self.pid_file)
        for name, value in (
            ("LOGS", self.dir),
            ("PID_FILE", self.pid_file),
            ("WAIT_SECONDS", 0),
            ("_run", self.windows),
        ):
            self.enterContext(mock.patch.object(service_windows, name, value))
        self.admin = self.enterContext(
            mock.patch.object(service_windows, "_is_administrator", return_value=True)
        )

    def output_of(self, action, *args) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output):
            code = action(*args)
        return code, output.getvalue()

    def install(self) -> tuple[int, str]:
        return self.output_of(service_windows.install, 18080)

    def test_an_administrators_install_runs_without_anyone_logged_on(self):
        code, output = self.install()
        self.assertEqual(code, 0)
        self.assertIn("Installed and started", output)
        self.assertEqual(self.windows.find("Principals/t:Principal/t:LogonType"), "S4U")
        self.assertEqual(self.windows.find("Principals/t:Principal/t:UserId"), SID)
        self.assertIsNotNone(self.windows.task.find("t:Triggers/t:BootTrigger", SCHEMA))

    def test_an_administrators_install_opens_the_port_on_private_networks_only(self):
        self.install()
        code, output = self.install()
        self.assertEqual(code, 0)
        self.assertIn("firewall", output.lower())
        self.assertEqual(len(self.windows.rules), 1)
        self.assertLessEqual({"dir=in", "localport=18080", "profile=private"}, set(self.windows.rules[0]))

    def test_a_normal_users_install_runs_while_that_user_is_logged_on(self):
        self.admin.return_value = False
        code, output = self.install()
        self.assertEqual(code, 0)
        self.assertIn("only while you are logged on", output)
        self.assertIn("Run as administrator", output)
        self.assertEqual(self.windows.find("Principals/t:Principal/t:LogonType"), "InteractiveToken")
        self.assertEqual(self.windows.find("Triggers/t:LogonTrigger/t:UserId"), SID)
        self.assertEqual(self.windows.rules, [])

    def test_the_task_restarts_the_app_every_minute_and_never_stops_it(self):
        self.install()
        triggers = self.windows.task.find("t:Triggers", SCHEMA)
        self.assertEqual(len(triggers), 2)
        for trigger in triggers:
            with self.subTest(trigger=trigger.tag):
                self.assertEqual(trigger.find("t:Repetition/t:Interval", SCHEMA).text, "PT1M")
                self.assertIsNone(trigger.find("t:Repetition/t:Duration", SCHEMA))
        for setting, value in (
            ("MultipleInstancesPolicy", "IgnoreNew"),
            ("ExecutionTimeLimit", "PT0S"),
            ("DisallowStartIfOnBatteries", "false"),
            ("StopIfGoingOnBatteries", "false"),
        ):
            self.assertEqual(self.windows.find(f"Settings/t:{setting}"), value)

    def test_odd_paths_survive_the_definition(self):
        python, root = r"C:\Program Files\<R&D> 'x'\pythonw.exe", r"C:\Users\José 太\solar monitor"
        task = ET.fromstring(service_windows.task_xml(python, root, SID, False))
        self.assertEqual(task.find("t:Actions/t:Exec/t:Command", SCHEMA).text, python)
        self.assertEqual(task.find("t:Actions/t:Exec/t:WorkingDirectory", SCHEMA).text, root)

    def test_installing_again_stops_the_old_app_before_starting_the_new_one(self):
        self.install()
        self.windows.actions.clear()
        code, _ = self.install()
        self.assertEqual(code, 0)
        self.assertEqual(self.windows.actions, ["/Change", "/End", "/Create", "/Run"])

    def test_a_normal_user_cannot_replace_an_administrators_task(self):
        self.install()
        self.admin.return_value = False
        self.windows.refuses.add("/Change")
        for action in (self.install, lambda: self.output_of(service_windows.uninstall)):
            code, output = action()
            self.assertEqual(code, 1)
            self.assertIn("Zugriff verweigert", output)
            self.assertIn("Run as administrator", output)
        self.assertEqual(self.windows.state, "Running")

    def test_an_app_that_does_not_start_is_reported(self):
        self.windows.app_starts = False
        self.pid_file.write_text("1")
        code, output = self.install()
        self.assertEqual(code, 1)
        self.assertIn("did not start", output)
        self.assertIn(str(self.dir), output)

    def test_an_app_that_does_not_stop_is_reported(self):
        self.install()
        self.windows.refuses.add("/End")
        code, output = self.output_of(service_windows.uninstall)
        self.assertEqual(code, 1)
        self.assertIn("did not stop", output)
        self.assertIsNotNone(self.windows.task)

    def test_uninstall_stops_the_app_and_removes_the_task_and_the_firewall_rule(self):
        self.install()
        code, output = self.output_of(service_windows.uninstall)
        self.assertEqual(code, 0)
        self.assertIn("Stopped and removed", output)
        self.assertEqual(self.windows.actions[-3:], ["/Change", "/End", "/Delete"])
        self.assertIsNone(self.windows.task)
        self.assertEqual(self.windows.rules, [])
        self.assertFalse(self.pid_file.exists())

    def test_not_installed(self):
        self.assertIsNone(service_windows.state())
        code, output = self.output_of(service_windows.uninstall)
        self.assertEqual(code, 0)
        self.assertIn("not installed", output)

    def test_state(self):
        self.install()
        state = service_windows.state()
        self.assertTrue(state.running)
        self.assertEqual(state.facts, ["state = Running", "pid = 4242"])
        self.assertEqual(state.python, str(Path(sys.executable).with_name("pythonw.exe")))
        self.windows.state, self.windows.result = "Ready", 0x80070002
        state = service_windows.state()
        self.assertFalse(state.running)
        self.assertEqual(state.facts, ["state = Ready", "Task Scheduler's last result = 0x80070002"])

    def test_the_microsoft_store_python_is_refused(self):
        store = r"C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.13_3.13.1.0_x64__abc"
        with mock.patch.object(service_windows.sys, "base_prefix", store):
            code, output = self.install()
        self.assertEqual(code, 1)
        self.assertIn("Microsoft Store", output)
        self.assertIsNone(self.windows.task)


class RunAppTests(unittest.TestCase):
    """What the task runs keeps the errors, process id and exit code that Task Scheduler would lose."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "logs"
        self.pid_file = self.dir / "service.pid"
        self.last_exit = self.dir / "last-exit"
        self.errors = self.dir / "service.err.log"
        for name, value in (
            ("LOGS", self.dir),
            ("PID_FILE", self.pid_file),
            ("LAST_EXIT", self.last_exit),
            ("ERROR_LOG", self.errors),
        ):
            self.enterContext(mock.patch.object(service_windows, name, value))
        self.enterContext(mock.patch.object(sys, "stderr", None))
        self.addCleanup(lambda: sys.stderr.close())

    def test_a_normal_exit_is_recorded(self):
        def app(argv):
            self.assertEqual(argv, ["--log-file", str(self.dir / "solar.log")])
            self.assertEqual(self.pid_file.read_text(), str(service_windows.os.getpid()))
            print("shown nowhere else", file=sys.stderr)
            return 1

        with mock.patch.object(run, "main", app):
            self.assertEqual(service_windows.run_app(), 1)
        self.assertEqual(self.last_exit.read_text(), "exited 1")
        self.assertEqual(self.errors.read_text(), "shown nowhere else\n")
        self.assertFalse(self.pid_file.exists())

    def test_a_crash_leaves_its_reason(self):
        crash = RuntimeError("no window to show this in")
        with mock.patch.object(run, "main", side_effect=crash), self.assertRaises(RuntimeError):
            service_windows.run_app()
        sys.excepthook(RuntimeError, crash, crash.__traceback__)
        self.assertIn(str(crash), self.errors.read_text())
        self.assertEqual(self.last_exit.read_text(), "exited 1")
        self.assertFalse(self.pid_file.exists())

    def test_a_run_that_was_cut_off_is_noticed_by_the_next_one(self):
        self.dir.mkdir()
        self.pid_file.write_text("77")
        seen = []
        with mock.patch.object(run, "main", lambda argv: seen.append(self.last_exit.read_text()) or 0):
            service_windows.run_app()
        self.assertIn("cut off", seen[0])


class CommandTests(unittest.TestCase):
    def test_windows_own_powershell_does_not_get_powershell_7s_modules(self):
        done = CompletedProcess([], 0, "", "")
        with (
            mock.patch.dict(service_windows.os.environ, PSModulePath="C:\\pwsh\\7\\Modules"),
            mock.patch.object(service_windows.subprocess, "run", return_value=done) as command,
        ):
            self.assertIsNone(service_windows._task())
        names = {name.upper() for name in command.call_args.kwargs["env"]}
        self.assertNotIn("PSMODULEPATH", names)
        self.assertIn("PATH", names)

    def test_an_unanswered_question_is_not_taken_for_not_installed(self):
        done = CompletedProcess([], 1, "", "the service is not available")
        with (
            mock.patch.object(service_windows, "_run", return_value=done),
            self.assertRaises(SystemExit) as stop,
        ):
            service_windows.state()
        self.assertIn("the service is not available", str(stop.exception))

    @unittest.skipUnless(system.WINDOWS, "asks the real Windows")
    def test_real_windows_answers(self):
        self.assertRegex(service_windows._user_sid(), r"^S-1-\d+(-\d+)+$")
        self.assertIsInstance(service_windows._is_administrator(), bool)
        task = service_windows._task()
        self.assertTrue(task is None or set(task) == {"state", "result", "python"})


if __name__ == "__main__":
    unittest.main()
