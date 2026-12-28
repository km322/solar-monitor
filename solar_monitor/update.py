"""Update to the newest release, when someone presses the button on the dashboard.

Nothing asks GitHub by itself, and a request can only say yes to the release that was found. An update
downloads it, tests it with this computer's settings on a copy of the data (``run --trial``), keeps a copy
of the database, stops the app, switches the code and starts the app again.

The new version then has to prove itself: until it serves the dashboard ``PROOF_SECONDS`` after a start, a
third start or more than ``PROOF_LIMIT`` seconds without a dashboard bring the old one back. ``update.json``
next to the database keeps track of that.

Where the code lives makes a difference, so there are two kinds of copies. ``GitCopy`` is a folder made
with ``git clone``. ``DockerCopy`` runs a release from the data volume instead of the image's own code, so
the container needs no access to Docker.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.request
import zipfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from . import __version__, system
from .auth import write_private
from .config import PROJECT_ROOT
from .service_windows import PID_FILE

log = logging.getLogger("solar_monitor.update")

HOME = "https://github.com/km322/solar-monitor"
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
STATE_FILE = "update.json"
SAVED_DATABASE = "solar.before-update.db"
WORK_FOLDER = ".update-"
PACKED = ("solar_monitor", "pyproject.toml", "config.toml")
IMAGE = Path("/app")
IMAGE_FILES = ("Dockerfile", "docker/entrypoint.py")
GIT_PLACES = ("/opt/homebrew/bin", "/usr/local/bin")
"""Looked at first: without Apple's developer tools, the Mac's own ``git`` only asks to install them."""
DOWNLOAD_SECONDS = 120
MAX_DOWNLOAD_BYTES = 100_000_000
TRIAL_SECONDS = 300
SPARE_BYTES = 200_000_000
PROOF_SECONDS = 60
PROOF_LIMIT = 150
PROOF_STARTS = 2

OFFLINE = "Could not reach GitHub. Check the internet connection, then try again."
FAILED = f"The update did not work, so nothing changed. {system.log_name()} has the details."
TRIAL_FAILED = f"The new version failed its test, so nothing changed. {system.log_name()} has the details."


class Problem(Exception):
    """Why an update stopped, in words for the person."""


class ByHand(Problem):
    """This release needs more than the button can do."""


def parse(version: str) -> tuple[int, ...]:
    """The numbers of a version, to compare; empty for anything but a release's ``1.2.3``."""
    match = VERSION.fullmatch(version)
    return tuple(map(int, match.groups())) if match else ()


class GitCopy:
    """The code in a folder that ``git clone`` made, updated the way ``git pull`` does it."""

    def __init__(self, git: str, root: Path = PROJECT_ROOT):
        self.git = git
        self.root = root

    def _git(self, *args: str) -> str:
        """What a git command prints. The service may be another user than the folder's owner."""
        options = ("-c", f"safe.directory={self.root.as_posix()}", "-c", "core.quotePath=off")
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        command = [self.git, *options, *args]
        done = system.run_hidden(command, timeout=DOWNLOAD_SECONDS, cwd=self.root, env=env)
        if done.returncode:
            raise OSError(f"git {args[0]}: {done.stderr.strip()}")
        return done.stdout

    def newest(self) -> str:
        listed = self._git("ls-remote", "--tags", "--refs", f"{HOME}.git", "v*")
        return max((line.rpartition("/v")[2] for line in listed.splitlines()), key=parse)

    def download(self, version: str, folder: Path) -> Path:
        tag = f"refs/tags/v{version}"
        self._git("fetch", "--no-tags", f"{HOME}.git", f"+{tag}:{tag}")
        packed = folder / "release.zip"
        self._git("archive", "--format=zip", f"--output={packed}", tag, *PACKED)
        return _unpack(packed, folder / "release")

    def check(self, version: str, release: Path) -> None:
        """Stop unless the switch will work: git refuses to replace a changed file, but not an ignored one."""
        if _packages(self.root) != _packages(release):
            raise ByHand("This version needs other Python packages.")
        tag = f"refs/tags/v{version}"
        try:
            self._git("merge-base", "--is-ancestor", "HEAD", tag)
        except OSError as error:
            raise ByHand("The code on this computer has changes of its own.") from error
        changed_here = set(self._git("diff", "--name-only", "HEAD").splitlines())
        changed_there = set(self._git("diff", "--name-only", "HEAD", tag).splitlines())
        added = self._git("diff", "--name-only", "--diff-filter=A", "HEAD", tag).splitlines()
        changed_here |= {name for name in added if (self.root / name).exists()}
        if both := sorted(changed_here & changed_there):
            raise ByHand(f"You changed {', '.join(both)}, and this version changes it too.")

    def brings(self, version: str, config: Path) -> bool:
        """Whether switching changes the settings file ``config``."""
        if config != self.root.resolve() / config.name:
            return False
        return bool(self._git("diff", "--name-only", "HEAD", f"refs/tags/v{version}", "--", config.name))

    def keep(self, version: str, release: Path) -> None:
        """Nothing to do: git has the release."""

    def current(self) -> str:
        return self._git("rev-parse", "HEAD").strip()

    def switch(self, version: str) -> None:
        self._change("merge", "--ff-only", f"refs/tags/v{version}")

    def go_back(self, old: str) -> None:
        self._change("reset", "--keep", old)

    def _change(self, *command: str) -> None:
        """Change the files, and remove Python's compiled ones: it can take an old one for the new file's."""
        self._git(*command)
        for compiled in (self.root / "solar_monitor").rglob("__pycache__"):
            shutil.rmtree(compiled, ignore_errors=True)

    def folder(self) -> Path:
        return self.root


class DockerCopy:
    """The code in a container: the image's own, or a release in the data volume."""

    def __init__(self, data_dir: Path, image: Path = IMAGE):
        self.data_dir = data_dir
        self.image = image
        self.releases = data_dir / "app"

    def newest(self) -> str:
        with urllib.request.urlopen(f"{HOME}/releases/latest", timeout=DOWNLOAD_SECONDS) as answer:
            return answer.url.rpartition("/v")[2]

    def download(self, version: str, folder: Path) -> Path:
        packed = folder / "release.zip"
        address = f"{HOME}/archive/refs/tags/v{version}.zip"
        with urllib.request.urlopen(address, timeout=DOWNLOAD_SECONDS) as answer:
            data = answer.read(MAX_DOWNLOAD_BYTES + 1)
        if len(data) > MAX_DOWNLOAD_BYTES:
            raise OSError(f"{address} is too large")
        packed.write_bytes(data)
        (release,) = _unpack(packed, folder / "release").iterdir()
        return release

    def check(self, version: str, release: Path) -> None:
        """Stop when the release comes with another image, for example for a new package.

        The files are compared as text, because those of an image built on Windows can have other line ends.
        """
        for name in IMAGE_FILES:
            if (self.image / name).read_text("utf-8") != (release / name).read_text("utf-8"):
                raise ByHand("This version needs a new container.")

    def brings(self, version: str, config: Path) -> bool:
        """Never: the settings file is the image's, or the owner's."""
        return False

    def keep(self, version: str, release: Path) -> None:
        """Move the code to the volume, and remove the releases that no longer run."""
        self.releases.mkdir(exist_ok=True)
        running = self.folder()
        for folder in self.releases.iterdir():
            if folder.is_dir() and folder != running:
                shutil.rmtree(folder)
        (self.releases / version).mkdir()
        shutil.move(release / "solar_monitor", self.releases / version)

    def current(self) -> str:
        return __version__

    def switch(self, version: str) -> None:
        write_private(self.releases / "version", version.encode())

    def go_back(self, old: str) -> None:
        self.switch(old)

    def folder(self) -> Path:
        return docker_folder(self.data_dir, self.image)


def docker_folder(data_dir: Path, image: Path) -> Path:
    """Where a container's code is: the release switched to, unless the image is as new or newer."""
    releases = data_dir / "app"
    try:
        version = (releases / "version").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return image
    if parse(version) <= parse(_version_in(image)):
        return image
    release = releases / version
    return release if (release / "solar_monitor" / "run.py").is_file() else image


def _unpack(packed: Path, folder: Path) -> Path:
    with zipfile.ZipFile(packed) as archive:
        archive.extractall(folder)
    return folder


def _version_in(root: Path) -> str:
    """The version of the code in ``root``, without running it."""
    text = (root / "solar_monitor" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "(.*)"', text)[1]


def _packages(root: Path) -> list:
    """What a version needs installed: its Python and its packages."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return [project.get(key) for key in ("requires-python", "dependencies", "optional-dependencies")]


def can_restart() -> bool:
    """Whether ``restart`` works: on Windows only the task of ``service_windows`` starts the app again."""
    return not system.WINDOWS or (PID_FILE.exists() and PID_FILE.read_text() == str(os.getpid()))


def this_copy(data_dir: Path) -> GitCopy | DockerCopy | None:
    """The code this app runs, or None when the button can't update it."""
    if system.in_container():
        return DockerCopy(data_dir)
    if not can_restart():
        return None
    places = [] if system.WINDOWS else GIT_PLACES
    git = shutil.which("git", path=os.pathsep.join([*places, os.environ.get("PATH", os.defpath)]))
    return GitCopy(git) if git and (PROJECT_ROOT / ".git").exists() else None


def restart(folder: Path) -> int:
    """Start the app again with the code in ``folder``: as the same process, so it never seems to stop.

    Windows can't do that. There the exit code is returned, and the task starts the app within a minute.
    """
    if system.WINDOWS:
        return 0
    logging.shutdown()
    os.chdir(folder)
    os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])


class Updater:
    """Finds and installs updates. ``stop_app`` stops the app, whose last step is then ``finish``."""

    def __init__(self, copy: GitCopy | DockerCopy, db_path: Path, config: Path):
        self.copy = copy
        self.db_path = db_path
        self.data_dir = db_path.resolve().parent
        self.config = config.resolve()
        self.stop_app: Callable[[], None] = lambda: None
        self.latest: str | None = None
        self.step: str | None = None
        self.problem: str | None = None
        self.by_hand = False
        self.undo = False
        self._lock = threading.Lock()
        try:
            self.last = json.loads((self.data_dir / STATE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.last = None

    def status(self) -> dict:
        """What the dashboard shows."""
        last = self.last
        return {
            "version": __version__,
            "latest": self.latest,
            "available": self.latest is not None and parse(self.latest) > parse(__version__),
            "step": self.step,
            "problem": self.problem,
            "by_hand": self.by_hand,
            "notes": f"{HOME}/releases/tag/v{self.latest}" if self.latest else None,
            "last": last and {"from": last["from"], "to": last["to"], "ok": self._runs(last)},
        }

    def _runs(self, last: dict) -> bool:
        """Whether an update is in place: one that failed still is when going back failed too."""
        return last["ok"] is not False or last["to"] == __version__

    def check(self) -> dict:
        """Ask GitHub for the newest release, unless an update is running."""
        if self.step is None:
            self.problem, self.by_hand = None, False
            try:
                newest = self.copy.newest()
                if not parse(newest):
                    raise ValueError(f"unexpected version {newest!r}")
                self.latest = newest
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                log.warning("could not look for an update: %s", error)
                self.problem = OFFLINE
        return self.status()

    def install(self, version: str) -> dict:
        """Start updating to ``version``, or join the update that is running."""
        with self._lock:
            if self.step is None:
                if version != self.latest or not self.status()["available"]:
                    raise ValueError("That is no longer the newest version. Check again.")
                self.step, self.problem, self.by_hand = "download", None, False
                threading.Thread(target=self._prepare, args=(version,), name="update", daemon=True).start()
        return self.status()

    def _prepare(self, version: str) -> None:
        """Everything that can happen while the app runs. A failure leaves the app as it is."""
        log.info("updating from %s to %s", __version__, version)
        try:
            size = self.db_path.stat().st_size
            if shutil.disk_usage(self.data_dir).free < 3 * size + SPARE_BYTES:
                raise Problem("There is not enough free space on this computer's disk.")
            with tempfile.TemporaryDirectory(
                prefix=WORK_FOLDER, dir=self.data_dir, ignore_cleanup_errors=True
            ) as name:
                folder = Path(name)
                release = self.copy.download(version, folder)
                if _version_in(release) != version:
                    raise ValueError(f"the release calls itself {_version_in(release)}")
                self.copy.check(version, release)
                self.step = "test"
                self._try_out(version, release, folder)
                self.step = "save"
                self._copy_database(folder / "saved.db")
                os.replace(folder / "saved.db", self.data_dir / SAVED_DATABASE)
                self.copy.keep(version, release)
            old = self.copy.current()
            self._note({"from": __version__, "to": version, "old": old, "starts": 0, "ok": None})
        except Exception as error:
            self.by_hand = isinstance(error, ByHand)
            expected = isinstance(error, Problem)
            self.problem = str(error) if expected else FAILED
            log.warning("the update to %s stopped: %s", version, error, exc_info=not expected)
            self.step = None
            return
        self.step = "restart"
        self.stop_app()

    def _try_out(self, version: str, release: Path, folder: Path) -> None:
        """Let the new version test itself, on a copy of the data, with the settings it will have."""
        config = self.config
        if self.copy.brings(version, config):
            config = release / config.name
            if (private := self.config.with_name(".env")).exists():
                shutil.copy(private, release)
        data = folder / "data"
        data.mkdir()
        self._copy_database(data / self.db_path.name)
        command = [sys.executable, "-m", "solar_monitor.run", "--trial", "--config", str(config)]
        env = {**os.environ, "SOLAR_DATA_DIR": str(data)}
        done = system.run_hidden(command, timeout=TRIAL_SECONDS, cwd=release, env=env)
        if done.returncode:
            log.warning("the new version said:\n%s", done.stderr.strip())
            raise Problem(TRIAL_FAILED)

    def _copy_database(self, target: Path) -> None:
        with (
            closing(sqlite3.connect(f"{self.db_path.resolve().as_uri()}?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(target)) as copy,
        ):
            source.backup(copy)
        target.chmod(0o600)

    def _note(self, last: dict) -> None:
        self.last = last
        write_private(self.data_dir / STATE_FILE, json.dumps(last).encode())

    def busy(self) -> bool:
        """Whether an update is running or has yet to prove itself, which a restart would disturb."""
        return self.step is not None or self._unproven()

    def _unproven(self) -> bool:
        return self.last is not None and self.last["ok"] is None

    def starting(self) -> bool:
        """Count this start of a version that has yet to prove itself. False: ``finish`` has to undo it."""
        for left in self.data_dir.glob(f"{WORK_FOLDER}*"):
            shutil.rmtree(left, ignore_errors=True)
        if self._unproven():
            if self.last["to"] != __version__:
                self._note({**self.last, "ok": False})
                return True
            self._note({**self.last, "starts": self.last["starts"] + 1})
            self.undo = self.last["starts"] > PROOF_STARTS
        return not self.undo

    def prove(self, stop: threading.Event, serving: Callable[[], bool]) -> None:
        """Call the new version good once it serves the dashboard, or undo it when it never does.

        That ends when the next update is ready to start.
        """
        deadline = time.monotonic() + PROOF_LIMIT
        while self._unproven() and not stop.wait(PROOF_SECONDS):
            if self.last["to"] != __version__:
                return
            if serving():
                log.info("updated from %s to %s", self.last["from"], self.last["to"])
                self._note({**self.last, "ok": True})
            elif time.monotonic() > deadline:
                self.undo = True
                self.stop_app()
                return

    def finish(self, code: int) -> int:
        """Once the app has stopped: switch or go back and start it again, or return the exit ``code``."""
        if not self.undo and self.step != "restart":
            return code
        try:
            if self.undo:
                log.error("%s does not start here; going back to %s", self.last["to"], self.last["from"])
                self._note({**self.last, "ok": False})
                self.copy.go_back(self.last["old"])
            else:
                self.copy.switch(self.last["to"])
        except (OSError, subprocess.SubprocessError):
            log.exception("could not change the version")
            self._note({**self.last, "ok": False})
        return restart(self.copy.folder())
