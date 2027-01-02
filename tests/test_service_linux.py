"""The systemd backend: its unit, and installing it where logins, lingering or systemd itself are missing."""

import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from solar_monitor import service_linux, system

ODD_ROOT = Path('/home/sol/it\'s 100% "my\\solar" $HOME app')
LINGER_COMMAND = "sudo loginctl enable-linger sol"


@unittest.skipIf(system.WINDOWS, "systemd paths")
class UnitTests(unittest.TestCase):
    def lines(self, root: Path) -> dict[str, str]:
        text = service_linux.unit_text(str(root / ".venv/bin/python"), root)
        return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def test_the_unit_runs_the_app_and_always_restarts_it(self):
        unit = self.lines(Path("/home/sol/solar-monitor"))
        self.assertTrue(
            unit["ExecStart"].endswith(
                '"/home/sol/solar-monitor/.venv/bin/python" -m solar_monitor.run '
                '--log-file "/home/sol/solar-monitor/logs/solar.log"'
            )
        )
        self.assertEqual(unit["WorkingDirectory"], "/home/sol/solar-monitor")
        self.assertEqual((unit["Restart"], unit["RestartSec"]), ("always", "30"))
        self.assertEqual(unit["UMask"], "0077")
        self.assertEqual(unit["WantedBy"], "default.target")

    def test_odd_characters_in_paths_are_escaped(self):
        """These are the forms systemd 252 and 257 were seen to turn back into the real path."""
        unit = self.lines(ODD_ROOT)
        self.assertEqual(unit["WorkingDirectory"], '/home/sol/it\'s 100%% "my\\solar" $HOME app')
        escaped = '/home/sol/it\'s 100%% \\"my\\\\solar\\" $$HOME app'
        self.assertIn(f'"{escaped}/.venv/bin/python" -m', unit["ExecStart"])
        self.assertIn(f'--log-file "{escaped}/logs/solar.log"', unit["ExecStart"])


@unittest.skipIf(system.WINDOWS, "systemd paths")
class ServiceLinuxTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.unit = self.dir / "systemd" / "user" / "solar-monitor.service"
        self.ufw = self.dir / "ufw.conf"
        self.failing = {"is-active": "", "show-user": ""}
        self.shown = "ActiveState=active\nSubState=running\nMainPID=42\n"
        self.commands = []
        for name, value in (
            ("UNIT_PATH", self.unit),
            ("LOGS", self.dir / "logs"),
            ("SYSTEMD_RUNNING", self.dir),
            ("UFW_CONF", self.ufw),
            ("MANAGER_WAIT_SECONDS", 0),
            ("_run", self.run_command),
            ("_user_name", lambda: "sol"),
        ):
            self.enterContext(mock.patch.object(service_linux, name, value))
        self.enterContext(mock.patch.object(service_linux.os, "getuid", return_value=1000))
        self.enterContext(mock.patch.dict(service_linux.os.environ))
        service_linux.os.environ.pop("SUDO_USER", None)

    def run_command(self, *command) -> CompletedProcess:
        """Pretend to run a systemd command; ``failing`` maps a word in it to the error it gives."""
        self.commands.append(" ".join(command))
        for word, error in self.failing.items():
            if word in command:
                return CompletedProcess(command, 1, "", error)
        output = self.shown if "show" in command else "Linger=yes\n"
        return CompletedProcess(command, 0, output, "")

    def output_of(self, action, *args) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output):
            code = action(*args)
        return code, output.getvalue()

    def test_install_starts_the_service_at_boot_and_now(self):
        code, output = self.output_of(service_linux.install, 8080)
        self.assertEqual(code, 0)
        self.assertIn("Installed and started", output)
        self.assertNotIn("sudo", output)
        self.assertEqual(self.unit.read_text(), service_linux.unit_text())
        self.assertTrue((self.dir / "logs").is_dir())
        self.assertEqual(
            self.commands[:4],
            [
                "loginctl --no-ask-password enable-linger sol",
                "systemctl --user daemon-reload",
                "systemctl --user enable solar-monitor.service",
                "systemctl --user restart solar-monitor.service",
            ],
        )

    def test_when_lingering_is_refused_the_exact_command_is_shown(self):
        self.failing["enable-linger"] = "Access denied"
        code, output = self.output_of(service_linux.install, 8080)
        self.assertEqual(code, 0)
        self.assertIn("Installed and started", output)
        self.assertIn(LINGER_COMMAND, output)

    def test_lingering_that_is_already_on_leaves_no_step(self):
        self.failing["enable-linger"] = "Access denied"
        del self.failing["show-user"]
        code, output = self.output_of(service_linux.install, 8080)
        self.assertEqual(code, 0)
        self.assertNotIn("sudo", output)

    def test_without_a_systemd_for_the_user_the_exact_command_is_shown(self):
        self.failing["daemon-reload"] = "Failed to connect to bus"
        code, output = self.output_of(service_linux.install, 8080)
        self.assertEqual(code, 1)
        self.assertIn("Failed to connect to bus", output)
        self.assertIn(LINGER_COMMAND, output)
        self.assertNotIn("Installed", output)

    def test_a_service_that_cannot_start_is_reported(self):
        self.failing["restart"] = "Unit has a bad setting"
        code, output = self.output_of(service_linux.install, 8080)
        self.assertEqual(code, 1)
        self.assertIn("Unit has a bad setting", output)
        self.assertIn("journalctl", output)

    def test_a_firewall_that_is_on_gets_the_command_that_opens_the_port(self):
        self.ufw.write_text("ENABLED=no\n")
        self.assertNotIn("firewall", self.output_of(service_linux.install, 18080)[1])
        self.ufw.write_text("ENABLED=yes\n")
        self.assertIn("sudo ufw allow 18080/tcp", self.output_of(service_linux.install, 18080)[1])
        self.ufw.unlink()
        del self.failing["is-active"]
        self.assertIn("--add-port=18080/tcp", self.output_of(service_linux.install, 18080)[1])

    def test_sudo_is_refused_but_a_real_root_login_is_not(self):
        with (
            mock.patch.object(service_linux.os, "getuid", return_value=0),
            mock.patch.dict(service_linux.os.environ, SUDO_USER="sol"),
            self.assertRaises(SystemExit) as stop,
        ):
            service_linux.install(8080)
        self.assertIn("without sudo", str(stop.exception))
        self.assertEqual(self.commands, [])
        with mock.patch.object(service_linux.os, "getuid", return_value=0):
            self.assertEqual(self.output_of(service_linux.install, 8080)[0], 0)

    def test_without_systemd_it_says_what_to_do_instead(self):
        for release, advice in (("6.12.0-rpi", "Docker"), ("5.15-microsoft-standard-WSL2", "systemd=true")):
            with (
                self.subTest(release=release),
                mock.patch.object(service_linux, "SYSTEMD_RUNNING", self.dir / "none"),
                mock.patch.object(service_linux.platform, "release", return_value=release),
            ):
                for action in (lambda: service_linux.install(8080), service_linux.state):
                    with self.assertRaises(SystemExit) as stop:
                        action()
                    self.assertIn(advice, str(stop.exception))
        self.assertFalse(self.unit.exists())

    def test_state_of_a_running_service(self):
        del self.failing["show-user"]
        self.output_of(service_linux.install, 8080)
        state = service_linux.state()
        self.assertTrue(state.running)
        self.assertEqual(state.facts, ["state = active (running)", "pid = 42"])
        self.assertEqual(state.python, service_linux.sys.executable)
        self.assertEqual(state.hints, [])

    def test_state_finds_the_python_in_an_odd_path(self):
        self.unit.parent.mkdir(parents=True)
        python = str(ODD_ROOT / ".venv/bin/python")
        self.unit.write_text(service_linux.unit_text(python, ODD_ROOT))
        self.assertEqual(service_linux.state().python, python)

    def test_state_of_a_service_waiting_to_restart_and_not_starting_at_boot(self):
        self.output_of(service_linux.install, 8080)
        self.shown = "ActiveState=activating\nSubState=auto-restart\nMainPID=0\n"
        state = service_linux.state()
        self.assertFalse(state.running)
        self.assertEqual(state.facts, ["state = activating (auto-restart)"])
        hints = "\n".join(state.hints)
        self.assertIn("journalctl --user-unit", hints)
        self.assertIn(LINGER_COMMAND, hints)

    def test_not_installed(self):
        self.assertIsNone(service_linux.state())
        code, output = self.output_of(service_linux.uninstall)
        self.assertEqual(code, 0)
        self.assertIn("not installed", output)

    def test_uninstall_stops_the_service_and_removes_the_unit(self):
        self.output_of(service_linux.install, 8080)
        code, output = self.output_of(service_linux.uninstall)
        self.assertEqual(code, 0)
        self.assertIn("Stopped and removed", output)
        self.assertIn("systemctl --user disable --now solar-monitor.service", self.commands)
        self.assertFalse(self.unit.exists())

    def test_uninstall_keeps_the_unit_when_the_service_could_not_be_stopped(self):
        self.output_of(service_linux.install, 8080)
        self.failing["disable"] = "Failed to connect to bus"
        code, output = self.output_of(service_linux.uninstall)
        self.assertEqual(code, 1)
        self.assertIn("Failed to connect to bus", output)
        self.assertTrue(self.unit.exists())


@unittest.skipIf(system.WINDOWS, "systemd paths")
class CommandTests(unittest.TestCase):
    def test_commands_reach_the_users_own_systemd_whatever_the_login_set(self):
        with (
            mock.patch.object(service_linux.os, "getuid", return_value=1000),
            mock.patch.dict(service_linux.os.environ, XDG_RUNTIME_DIR="/run/user/0"),
            mock.patch.object(service_linux.subprocess, "run") as run,
        ):
            service_linux._systemctl("daemon-reload")
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["XDG_RUNTIME_DIR"], "/run/user/1000")
        self.assertEqual(env["DBUS_SESSION_BUS_ADDRESS"], "unix:path=/run/user/1000/bus")


if __name__ == "__main__":
    unittest.main()
