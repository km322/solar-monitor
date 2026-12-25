"""Starts the app in the container: gets the settings ready, then gives up root.

Docker starts this as root, for three things the app's own user could not do:

* The project's ``.env`` is usually readable only by its owner, whose user id can be any number, so
  the app gets a copy. Its own parser reads that, so every value means the same as without Docker.
* ``TZ`` from ``.env`` becomes the container's time zone, also for commands run with ``docker exec``.
* Files copied into the data volume by hand belong to whoever copied them, so they are handed over.
"""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import sys
from pathlib import Path

from solar_monitor.config import PROJECT_ROOT, parse_env_file

USER = "solar"
UTC = "Etc/UTC"


def copy_settings(source: Path, target: Path, uid: int, gid: int) -> None:
    """Copy ``.env`` and ``config.toml``, if they are there, for only ``uid`` to read."""
    for name in (".env", "config.toml"):
        if (source / name).exists():
            shutil.copyfile(source / name, target / name)
            os.chown(target / name, uid, gid)
            os.chmod(target / name, 0o400)


def set_time_zone(name: str, zones: Path, link: Path) -> None:
    """Point ``link`` at the zone ``name`` (such as ``America/Los_Angeles``), or at UTC if it is unknown."""
    if not (zones / name).is_file():
        print(f"TZ={name} is not a known time zone; use a name like America/Los_Angeles", file=sys.stderr)
        name = UTC
    link.unlink(missing_ok=True)
    link.symlink_to(zones / name)


def main() -> None:
    user = pwd.getpwnam(USER)
    copy_settings(Path("/settings"), PROJECT_ROOT, user.pw_uid, user.pw_gid)
    zone = {**parse_env_file(PROJECT_ROOT / ".env"), **os.environ}.get("TZ") or UTC
    set_time_zone(zone, Path("/usr/share/zoneinfo"), Path("/etc/localtime"))
    subprocess.run(["chown", "-R", f"{USER}:", os.environ["SOLAR_DATA_DIR"]])
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    app = [sys.executable, "-m", "solar_monitor.run", "--port", os.environ["SOLAR_PORT"], *sys.argv[1:]]
    os.execv(app[0], app)


if __name__ == "__main__":
    main()
