"""The update button: finding a release, testing it, switching to it and going back, with real git folders."""

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from solar_monitor import __version__, run, store, system, update
from solar_monitor.config import PROJECT_ROOT
from tests.helpers import clean_environment, private_to_this_user

NEWER = "98.0.0"
NEWEST = "99.0.0"
AUTHOR = ("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false")


def git(folder: Path, *args: str) -> str:
    command = ["git", *AUTHOR, "-c", "tag.gpgsign=false", *args]
    return subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def set_version(root: Path, version: str) -> None:
    (root / "solar_monitor" / "__init__.py").write_text(f'__version__ = "{version}"\n')


def make_code(root: Path, version: str = __version__) -> None:
    """The least that counts as the app."""
    (root / "solar_monitor").mkdir(parents=True)
    (root / "docker").mkdir()
    set_version(root, version)
    (root / "solar_monitor" / "run.py").write_text("raise SystemExit(0)\n")
    (root / "pyproject.toml").write_text('[project]\nname = "x"\nrequires-python = ">=3.11"\n')
    (root / "config.toml").write_text("# settings\n")
    for name in update.IMAGE_FILES:
        (root / name).write_text("same\n")


class UpdateTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(clean_environment())
        self.enterContext(mock.patch.object(update.shutil, "disk_usage", return_value=mock.Mock(free=10**12)))
        self.data = self.dir / "data"
        self.db = self.data / "solar.db"
        with closing(store.connect(self.db)) as conn, conn:
            store.set_meta(conn, "test", "kept")
        self.config = self.dir / "config.toml"
        self.config.touch()

    def updater(self, copy) -> update.Updater:
        updater = update.Updater(copy, self.db, self.config)
        self.stopped = threading.Event()
        updater.stop_app = self.stopped.set
        return updater

    def install(self, updater: update.Updater, version: str = NEWEST) -> dict:
        """Say yes to ``version`` and wait until the app is asked to stop or the update gave up."""
        updater.install(version)
        for thread in threading.enumerate():
            if thread.name == "update":
                thread.join(60)
        return updater.status()

    def finish(self, updater: update.Updater) -> Path:
        """Run the last step of the stopped app; the folder it would start again in."""
        with mock.patch.object(update, "restart", return_value=7) as restart:
            self.assertEqual(updater.finish(3), 7)
        return restart.call_args.args[0]

    def state(self) -> dict:
        return json.loads((self.data / update.STATE_FILE).read_text())

    def running(self, version: str):
        """Pretend that the running code is ``version``."""
        return mock.patch.object(update, "__version__", version)


@unittest.skipUnless(shutil.which("git"), "needs git")
class GitTests(UpdateTestCase):
    def setUp(self):
        super().setUp()
        self.work = self.dir / "work"
        make_code(self.work)
        git(self.work, "init", "-q", "-b", "main")
        self.old = self.release(__version__)
        home = self.dir / "home"
        git(self.dir, "clone", "-q", "--bare", str(self.work), f"{home}.git")
        git(self.work, "remote", "add", "origin", f"{home}.git")
        self.enterContext(mock.patch.object(update, "HOME", home.as_posix()))
        self.root = self.dir / "app"
        git(self.dir, "clone", "-q", "--branch", "main", f"{home}.git", str(self.root))
        self.copy = update.GitCopy(shutil.which("git"), self.root)

    def release(self, version: str) -> str:
        set_version(self.work, version)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "--allow-empty", "-m", version)
        git(self.work, "tag", f"v{version}")
        return git(self.work, "rev-parse", "HEAD")

    def publish(self, version: str = NEWEST) -> str:
        commit = self.release(version)
        git(self.work, "push", "-q", "origin", "main", "--tags")
        return commit

    def version_here(self) -> str:
        return (self.root / "solar_monitor" / "__init__.py").read_text().split('"')[1]

    def found(self) -> update.Updater:
        updater = self.updater(self.copy)
        updater.check()
        return updater

    def test_a_check_finds_the_newest_release_by_number_and_nothing_else(self):
        self.assertEqual(
            self.found().status(),
            {
                "version": __version__,
                "latest": __version__,
                "available": False,
                "step": None,
                "problem": None,
                "by_hand": False,
                "notes": f"{update.HOME}/releases/tag/v{__version__}",
                "last": None,
            },
        )
        for name in ("v100.0.0-beta", "vnext", "v100"):
            git(self.work, "tag", name)
        self.publish("98.9.0")
        self.publish("98.10.0")
        status = self.found().status()
        self.assertEqual((status["latest"], status["available"]), ("98.10.0", True))

    def test_without_the_internet_it_says_so_and_a_later_check_works(self):
        self.publish()
        updater = self.updater(self.copy)
        with mock.patch.object(update, "HOME", str(self.dir / "nowhere")), self.assertLogs(update.log):
            self.assertEqual(updater.check()["problem"], update.OFFLINE)
        status = updater.check()
        self.assertEqual((status["problem"], status["latest"]), (None, NEWEST))

    def test_an_update_tests_the_version_keeps_the_database_and_switches_once_the_app_stopped(self):
        commit = self.publish()
        (self.root / "config.toml").write_text("# mine\n")
        compiled = self.root / "solar_monitor" / "__pycache__"
        compiled.mkdir()
        updater = self.found()
        self.assertEqual(self.install(updater)["step"], "restart")
        self.assertTrue(self.stopped.is_set())
        self.assertEqual(self.version_here(), __version__)
        saved = self.data / update.SAVED_DATABASE
        self.assertTrue(private_to_this_user(saved))
        with closing(sqlite3.connect(saved)) as conn:
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key = 'test'").fetchone(), ("kept",))
        self.assertEqual(self.finish(updater), self.root)
        self.assertEqual(self.version_here(), NEWEST)
        self.assertFalse(compiled.exists())
        self.assertEqual(git(self.root, "rev-parse", "main"), commit)
        self.assertEqual((self.root / "config.toml").read_text(), "# mine\n")
        self.assertEqual(
            self.state(), {"from": __version__, "to": NEWEST, "old": self.old, "starts": 0, "ok": None}
        )
        self.assertEqual(list(self.data.glob(".update-*")), [])

    def assert_stops(self, updater: update.Updater, text: str, by_hand: bool) -> None:
        before = git(self.root, "status", "--porcelain")
        with self.assertLogs(update.log, "WARNING"):
            status = self.install(updater)
        self.assertRegex(status["problem"], text)
        self.assertEqual((status["step"], status["by_hand"]), (None, by_hand))
        self.assertFalse(self.stopped.is_set())
        self.assertEqual(self.version_here(), __version__)
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), self.old)
        self.assertEqual(git(self.root, "status", "--porcelain"), before)
        self.assertFalse((self.data / update.STATE_FILE).exists())
        self.assertEqual(updater.finish(3), 3)

    def test_a_file_changed_here_and_there_is_never_mixed(self):
        (self.work / "config.toml").write_text("# new settings\n")
        self.publish()
        (self.root / "config.toml").write_text("# mine\n")
        self.assert_stops(self.found(), "You changed config.toml, and this version changes it too", True)

    def test_a_file_changed_here_that_the_version_renames_stops_it_too(self):
        git(self.work, "mv", "solar_monitor/run.py", "solar_monitor/start.py")
        self.publish()
        (self.root / "solar_monitor" / "run.py").write_text("raise SystemExit('mine')\n")
        self.assert_stops(self.found(), "You changed solar_monitor/run.py, and this version changes", True)

    def test_a_file_of_yours_where_the_version_adds_one_stays(self):
        (self.work / "notes.txt").write_text("new\n")
        self.publish()
        (self.root / "notes.txt").write_text("mine\n")
        self.assert_stops(self.found(), "You changed notes.txt, and this version changes it too", True)

    def test_it_is_tested_with_the_settings_it_will_have(self):
        """Its own ``config.toml`` if it brings a new one, with the private values from here."""
        self.config = self.root / "config.toml"
        (self.root / ".env").write_text("SECRET=1\n")
        check = "import pathlib, sys; f = pathlib.Path(sys.argv[-1]); print(f.with_name('.env').read_text())"
        (self.work / "solar_monitor" / "run.py").write_text(f"{check}; sys.exit('new' in f.read_text())\n")
        self.publish(NEWER)
        self.assertEqual(self.install(self.found(), NEWER)["step"], "restart")
        (self.data / update.STATE_FILE).unlink()
        (self.work / "config.toml").write_text("# new settings\n")
        self.publish()
        self.stopped.clear()
        self.assert_stops(self.found(), "failed its test", False)

    def test_a_version_that_fails_its_test_is_not_installed(self):
        (self.work / "solar_monitor" / "run.py").write_text("raise SystemExit('no such table')\n")
        self.publish()
        self.assert_stops(self.found(), "failed its test", False)

    def test_a_release_that_calls_itself_something_else_is_not_installed(self):
        """It could not prove itself, or be undone."""
        self.publish(NEWER)
        git(self.work, "tag", f"v{NEWEST}")
        git(self.work, "push", "-q", "--tags", "origin")
        self.assert_stops(self.found(), update.FAILED, False)

    def test_new_packages_are_for_by_hand(self):
        (self.work / "pyproject.toml").write_text('[project]\nname = "x"\nrequires-python = ">=3.15"\n')
        self.publish()
        self.assert_stops(self.found(), "needs other Python packages", True)

    def test_a_folder_with_commits_of_its_own_is_for_by_hand(self):
        self.publish()
        (self.root / "extra.txt").write_text("mine\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "mine")
        self.old = git(self.root, "rev-parse", "HEAD")
        self.assert_stops(self.found(), "has changes of its own", True)

    def test_too_little_disk_space_stops_it(self):
        self.publish()
        updater = self.found()
        with mock.patch.object(update.shutil, "disk_usage", return_value=mock.Mock(free=1000)):
            self.assert_stops(updater, "not enough free space", False)

    def test_only_the_version_that_was_found_can_be_installed(self):
        updater = self.updater(self.copy)
        for version in (NEWEST, "", "../../x"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                updater.install(version)
        updater.check()
        with self.assertRaises(ValueError):
            updater.install(__version__)

    def test_a_second_person_joins_the_update_that_runs(self):
        self.publish()
        updater = self.found()
        go_on = threading.Event()
        with mock.patch.object(updater, "_try_out", side_effect=lambda *_: go_on.wait(30)):
            updater.install(NEWEST)
            self.assertIsNotNone(updater.install(NEWEST)["step"])
            self.assertIsNotNone(updater.check()["step"])
            self.assertEqual([t.name for t in threading.enumerate()].count("update"), 1)
            go_on.set()
            self.assertTrue(self.stopped.wait(30))

    def updated(self) -> update.Updater:
        """An update whose new version starts now."""
        self.publish()
        updater = self.found()
        self.install(updater)
        self.finish(updater)
        return self.updater(self.copy)

    def test_a_version_that_serves_for_a_minute_is_good(self):
        updater = self.updated()
        with self.running(NEWEST), mock.patch.object(update, "PROOF_SECONDS", 0.01):
            self.assertTrue(updater.starting())
            self.assertTrue(updater.status()["last"]["ok"])
            self.assertTrue(updater.busy())
            updater.prove(threading.Event(), lambda: True)
        self.assertFalse(updater.busy())
        self.assertIs(self.state()["ok"], True)
        self.assertFalse(self.stopped.is_set())

    def test_a_version_that_keeps_ending_is_undone_on_its_third_start(self):
        self.updated()
        with self.running(NEWEST):
            for _ in range(update.PROOF_STARTS):
                self.assertTrue(self.updater(self.copy).starting())
            updater = self.updater(self.copy)
            self.assertFalse(updater.starting())
            with self.assertLogs(update.log, "ERROR"):
                self.assertEqual(self.finish(updater), self.root)
        self.assertEqual(self.version_here(), __version__)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        again = self.updater(self.copy)
        self.assertTrue(again.starting())
        self.assertEqual(again.status()["last"], {"from": __version__, "to": NEWEST, "ok": False})

    def test_a_version_that_cannot_be_undone_is_not_called_undone(self):
        (self.work / "config.toml").write_text("# new settings\n")
        updater = self.updated()
        (self.root / "config.toml").write_text("# mine\n")
        updater.undo = True
        with self.running(NEWEST), self.assertLogs(update.log, "ERROR"):
            self.finish(updater)
            self.assertTrue(self.updater(self.copy).status()["last"]["ok"])
        self.assertEqual((self.root / "config.toml").read_text(), "# mine\n")

    def test_the_next_update_is_not_proven_by_the_version_before(self):
        updater = self.updated()
        with self.running(NEWER), mock.patch.object(update, "PROOF_SECONDS", 0.01):
            updater.prove(threading.Event(), lambda: True)
        self.assertIsNone(self.state()["ok"])

    def test_a_version_without_a_dashboard_is_undone_after_a_while(self):
        updater = self.updated()
        with (
            self.running(NEWEST),
            mock.patch.object(update, "PROOF_SECONDS", 0.01),
            mock.patch.object(update, "PROOF_LIMIT", 0.03),
        ):
            self.assertTrue(updater.starting())
            updater.prove(threading.Event(), lambda: False)
        self.assertTrue(self.stopped.is_set())
        with self.assertLogs(update.log, "ERROR"):
            self.finish(updater)
        self.assertEqual(self.version_here(), __version__)

    def test_a_switch_that_fails_starts_the_old_version_and_says_so(self):
        self.publish()
        updater = self.found()
        self.install(updater)
        (self.root / "solar_monitor" / "__init__.py").write_text("changed meanwhile\n")
        with self.assertLogs(update.log, "ERROR"):
            self.finish(updater)
        self.assertFalse(self.updater(self.copy).status()["last"]["ok"])

    def test_a_cut_off_update_leaves_nothing_behind(self):
        (self.data / ".update-abc").mkdir()
        self.assertTrue(self.updater(self.copy).starting())
        self.assertFalse((self.data / ".update-abc").exists())


class Answer(io.BytesIO):
    """What ``urlopen`` gives back."""

    def __init__(self, url: str, data: bytes = b""):
        super().__init__(data)
        self.url = url


class DockerTests(UpdateTestCase):
    def setUp(self):
        super().setUp()
        self.image = self.dir / "image"
        make_code(self.image)
        self.copy = update.DockerCopy(self.data, self.image)
        self.versions = {}
        self.publish(NEWER)

    def publish(self, version: str, **files: str) -> None:
        source = self.dir / f"solar-monitor-{version}"
        make_code(source, version)
        for name, text in files.items():
            (source / name).write_text(text)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            for path in source.rglob("*"):
                archive.write(path, path.relative_to(self.dir))
        self.versions[version] = packed.getvalue()

    def open(self, address: str, timeout: float) -> Answer:
        if address == f"{update.HOME}/releases/latest":
            return Answer(f"{update.HOME}/releases/tag/v{max(self.versions, key=update.parse)}")
        name = re.fullmatch(re.escape(update.HOME) + r"/archive/refs/tags/v(.+)\.zip", address)[1]
        return Answer(address, self.versions[name])

    def update_to(self, version: str) -> update.Updater:
        updater = self.updater(self.copy)
        with mock.patch.object(update.urllib.request, "urlopen", self.open):
            self.assertEqual(updater.check()["latest"], version)
            self.install(updater, version)
        return updater

    def test_a_release_runs_from_the_data_volume_until_the_image_is_as_new(self):
        self.assertEqual(update.docker_folder(self.data, self.image), self.image)
        updater = self.update_to(NEWER)
        self.assertEqual(update.docker_folder(self.data, self.image), self.image)
        first = self.finish(updater)
        self.assertEqual(first, self.data / "app" / NEWER)
        set_version(self.image, NEWER)
        self.assertEqual(update.docker_folder(self.data, self.image), self.image)

    def test_the_next_release_keeps_the_running_one_to_go_back_to(self):
        first = self.finish(self.update_to(NEWER))
        with self.running(NEWER):
            self.assertTrue(self.updater(self.copy).starting())
            self.publish(NEWEST)
            second = self.finish(self.update_to(NEWEST))
        self.assertEqual({path.name for path in (self.data / "app").iterdir()}, {NEWER, NEWEST, "version"})
        self.assertEqual(second.name, NEWEST)
        with self.running(NEWEST):
            for _ in range(update.PROOF_STARTS):
                self.updater(self.copy).starting()
            updater = self.updater(self.copy)
            self.assertFalse(updater.starting())
            with self.assertLogs(update.log, "ERROR"):
                self.assertEqual(self.finish(updater), first)

    def test_a_release_with_another_image_is_for_by_hand(self):
        self.publish(NEWEST, Dockerfile="FROM python:4\n")
        with self.assertLogs(update.log, "WARNING"):
            status = self.update_to(NEWEST).status()
        self.assertEqual(status["problem"], "This version needs a new container.")
        self.assertTrue(status["by_hand"])
        self.assertFalse((self.data / "app").exists())

    def test_an_image_built_on_windows_is_not_another_image(self):
        """Git for Windows ends the lines of the files in its own way."""
        for name in update.IMAGE_FILES:
            (self.image / name).write_bytes(b"same\r\n")
        self.assertEqual(self.update_to(NEWER).status()["step"], "restart")

    def test_a_strange_answer_or_a_huge_file_changes_nothing(self):
        updater = self.updater(self.copy)
        login = Answer("https://github.com/login")
        for answer in (mock.Mock(return_value=login), mock.Mock(side_effect=urllib.error.URLError("no"))):
            with mock.patch.object(update.urllib.request, "urlopen", answer), self.assertLogs(update.log):
                self.assertEqual(updater.check()["problem"], update.OFFLINE)
        with mock.patch.object(update, "MAX_DOWNLOAD_BYTES", 10), self.assertLogs(update.log, "WARNING"):
            self.assertEqual(self.update_to(NEWER).status()["problem"], update.FAILED)

    def test_a_damaged_version_file_runs_the_image(self):
        (self.data / "app").mkdir()
        for text in ("", "../../etc", "99.0.0", "99.0.0\n", "\udcff"):
            with self.subTest(text=text):
                (self.data / "app" / "version").write_bytes(text.encode("utf-8", "surrogateescape"))
                self.assertEqual(update.docker_folder(self.data, self.image), self.image)


class ThisCopyTests(UpdateTestCase):
    def test_the_kind_of_copy_decides_whether_and_how_it_updates(self):
        with mock.patch.dict(os.environ, SOLAR_IN_DOCKER="1"):
            self.assertIsInstance(update.this_copy(self.data), update.DockerCopy)
        with mock.patch.object(update, "PROJECT_ROOT", self.dir), mock.patch.object(system, "WINDOWS", False):
            self.assertIsNone(update.this_copy(self.data))
            (self.dir / ".git").mkdir()
            with mock.patch.object(update.shutil, "which", return_value="git"):
                self.assertIsInstance(update.this_copy(self.data), update.GitCopy)
            with mock.patch.object(update.shutil, "which", return_value=None):
                self.assertIsNone(update.this_copy(self.data))

    def test_on_windows_only_the_task_can_update(self):
        (self.dir / ".git").mkdir()
        task = self.dir / "service.pid"
        with (
            mock.patch.object(update, "PROJECT_ROOT", self.dir),
            mock.patch.object(system, "WINDOWS", True),
            mock.patch.object(update, "PID_FILE", task),
            mock.patch.object(update.shutil, "which", return_value="git"),
        ):
            self.assertIsNone(update.this_copy(self.data))
            task.write_text(str(os.getpid() + 1))
            self.assertIsNone(update.this_copy(self.data))
            task.write_text(str(os.getpid()))
            self.assertIsInstance(update.this_copy(self.data), update.GitCopy)
            self.assertEqual(update.restart(self.dir), 0)

    def test_a_dashboard_beside_the_service_has_no_updater(self):
        """Its start would cut off an update, or count as one of the version that has to prove itself."""
        os.environ["SOLAR_DATA_DIR"] = str(self.data)
        self.config.write_text('[site]\ntimezone = "America/Los_Angeles"\n')
        with (
            mock.patch.object(run, "_configure_logging"),
            mock.patch.object(run, "_Supervisor") as supervisor,
            mock.patch.object(update, "this_copy", return_value=update.DockerCopy(self.data)),
        ):
            for options, updates in (([], True), (["--no-logger"], False)):
                with self.subTest(options=options):
                    run.main(["--config", str(self.config), *options])
                    self.assertEqual(supervisor.call_args.kwargs["updater"] is not None, updates)


class TrialTests(UpdateTestCase):
    """This version's own test, as the version before it runs it."""

    def trial(self) -> int:
        os.environ["SOLAR_DATA_DIR"] = str(self.data)
        self.config.write_text('[site]\ntimezone = "America/Los_Angeles"\n')
        with mock.patch.object(run, "_configure_logging"):
            return run.main(["--trial", "--config", str(self.config)])

    def test_it_passes_with_good_data_and_a_sign_in(self):
        os.environ.update(DASHBOARD_USERNAME="a", DASHBOARD_PASSWORD="b", PVS_SERIAL="ZT000000000000T0001")
        self.assertEqual(self.trial(), 0)

    def test_it_fails_when_a_screen_or_the_database_does(self):
        with mock.patch.object(run.web.api, "now", side_effect=RuntimeError), self.assertLogs(level="ERROR"):
            self.assertEqual(self.trial(), 1)
        self.db.write_bytes(b"not a database" * 100)
        with self.assertLogs(level="ERROR"):
            self.assertEqual(self.trial(), 1)

    def test_the_real_code_passes_when_an_update_runs_it(self):
        updater = self.updater(update.DockerCopy(self.data))
        self.config.write_text('[site]\ntimezone = "America/Los_Angeles"\n')
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            updater._try_out(NEWEST, PROJECT_ROOT, Path(folder))


if __name__ == "__main__":
    unittest.main()
