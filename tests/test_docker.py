"""The Docker image: its settings, its time zone, its health check, and what its build may read."""

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path

from solar_monitor.config import PROJECT_ROOT, load_settings, parse_env_file
from solar_monitor.web import make_server
from tests.helpers import LA, clean_environment, closed_port

DOCKER = PROJECT_ROOT / "docker"
TRICKY_ENV = "\r\n".join(
    (
        "\ufeff# a comment with $VAR and 'quotes'",
        "  export PVS_SERIAL = ZT000000000000T0001   # spaces around the equals sign",
        "PVS_HOST=192.0.2.10",
        'SOLAR_SITE_NAME="It\'s $HOME & `date` 100% ünïcode ☀"',
        "DASHBOARD_USERNAME=Mom $1 ${HOME} $(id) $$",
        "DASHBOARD_PASSWORD='p\"a$$w0rd #1 \\n %s ${X:-y} `x`! '",
        "PGE_USERNAME=o'brien@example.com",
        'PGE_PASSWORD="abc\\"$\\\\d#e',
        "BILLING_SCHEDULE=E-TOU-C",
        "BILLING_SEED_PERIOD_END=09/15/2026",
        "BILLING_SEED_YTD_NEM_BEFORE_TAXES=$-1,234.50",
        "a line without an equals sign",
    )
)


@unittest.skipIf(os.name == "nt", "the container runs Linux")
class EntrypointTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(clean_environment())
        spec = importlib.util.spec_from_file_location("entrypoint", DOCKER / "entrypoint.py")
        self.entrypoint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.entrypoint)
        self.source, self.target = self.folder(), self.folder()

    def folder(self) -> Path:
        return Path(self.enterContext(tempfile.TemporaryDirectory()))

    def copy_settings(self):
        self.entrypoint.copy_settings(self.source, self.target, os.getuid(), os.getgid())

    def set_time_zone(self, name: str) -> str:
        for zone in ("America/Los_Angeles", "Etc/UTC"):
            (self.source / zone).parent.mkdir()
            (self.source / zone).touch()
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.entrypoint.set_time_zone(name, self.source, self.target / "localtime")
        return errors.getvalue()

    def test_every_setting_means_the_same_as_without_docker(self):
        (self.source / ".env").write_text(TRICKY_ENV, encoding="utf-8")
        (self.source / "config.toml").write_text('[site]\ntimezone = "America/Denver"\n')
        self.copy_settings()
        self.assertEqual(parse_env_file(self.target / ".env"), parse_env_file(self.source / ".env"))
        inside = load_settings(self.target / "config.toml")
        self.assertEqual(inside, load_settings(self.source / "config.toml"))
        self.assertEqual(
            inside.dashboard_login, ("Mom $1 ${HOME} $(id) $$", 'p"a$$w0rd #1 \\n %s ${X:-y} `x`! ')
        )
        self.assertEqual(inside.timezone, "America/Denver")

    def test_edited_settings_replace_the_copy_and_only_the_app_can_read_it(self):
        for serial in ("00001", "00002"):
            (self.source / ".env").write_text(f"PVS_SERIAL={serial}\n")
            (self.target / ".env").unlink(missing_ok=True)
            self.copy_settings()
            self.assertEqual(parse_env_file(self.target / ".env"), {"PVS_SERIAL": serial})
            self.assertEqual((self.target / ".env").stat().st_mode & 0o777, 0o400)

    def test_the_image_runs_without_any_settings(self):
        self.copy_settings()
        self.assertEqual(list(self.target.iterdir()), [])

    def test_tz_becomes_the_time_zone_of_the_container(self):
        (self.target / "localtime").symlink_to(self.source / "Etc/UTC")
        self.assertEqual(self.set_time_zone("America/Los_Angeles"), "")
        self.assertEqual((self.target / "localtime").readlink(), self.source / "America/Los_Angeles")

    def test_an_unknown_time_zone_is_reported_and_leaves_utc_not_the_one_from_before(self):
        (self.target / "localtime").symlink_to(self.source / "America/Los_Angeles")
        self.assertIn("TZ=Pacific is not a known time zone", self.set_time_zone("Pacific"))
        self.assertEqual((self.target / "localtime").readlink(), self.source / "Etc/UTC")


class HealthCheckTests(unittest.TestCase):
    def health(self, port: int) -> int:
        env = {**os.environ, "SOLAR_PORT": str(port)}
        return subprocess.run(
            [sys.executable, str(DOCKER / "healthcheck.py")], env=env, capture_output=True, timeout=30
        ).returncode

    def test_healthy_while_the_dashboard_answers_with_sign_in_on_or_off(self):
        for login in (None, ("family", "sun shine 42")):
            with self.subTest(login=login), tempfile.TemporaryDirectory() as tmp:
                server = make_server(Path(tmp) / "t.db", LA, "127.0.0.1", 0, login=login)
                threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
                try:
                    self.assertEqual(self.health(server.server_address[1]), 0)
                finally:
                    server.shutdown()
                    server.server_close()

    def test_unhealthy_when_nothing_answers(self):
        self.assertNotEqual(self.health(closed_port()), 0)


class ImageTests(unittest.TestCase):
    def test_the_build_can_only_read_the_files_it_names(self):
        rules = (PROJECT_ROOT / ".dockerignore").read_text().split()
        self.assertEqual(rules[0], "*")
        allowed = {rule[1:] for rule in rules if rule.startswith("!")}
        code = {"solar_monitor", "docker/entrypoint.py", "docker/healthcheck.py"}
        self.assertEqual(allowed, {"LICENSE", "Dockerfile", "config.toml", *code})
        self.assertEqual(rules[-2:], ["**/.*", "**/__pycache__"])

    def test_the_image_has_the_opower_version_the_project_asks_for(self):
        with (PROJECT_ROOT / "pyproject.toml").open("rb") as file:
            (opower,) = tomllib.load(file)["project"]["optional-dependencies"]["pge"]
        self.assertIn(f'"{opower}"', (PROJECT_ROOT / "Dockerfile").read_text())


if __name__ == "__main__":
    unittest.main()
