"""Start the app in the container: get the settings ready as root, then give up root.

* Only the owner of ``.env`` can usually read it, and that can be any user id, so the app gets a copy.
* ``TZ`` from ``.env`` becomes the container's time zone, also for commands run with ``docker exec``.
* Files that someone copied into the data volume are handed over to the app's user.
* A release that the update button put in the data volume runs in place of the image's code, never as root.
"""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import sys
from pathlib import Path

from solar_monitor.config import DEFAULT_CONFIG, PROJECT_ROOT, parse_env_file
from solar_monitor.update import docker_folder

USER = "solar"
UTC = "Etc/UTC"


def copy_settings(source: Path, target: Path, uid: int, gid: int) -> None:
    """Copy ``.env`` and ``config.toml``, if they exist, for only ``uid`` to read."""
    for name in (".env", "config.toml"):
        if (source / name).exists():
            shutil.copyfile(source / name, target / name)
            os.chown(target / name, uid, gid)
            os.chmod(target / name, 0o400)


def set_time_zone(name: str, zones: Path, link: Path) -> None:
    """Point ``link`` at the file of the zone ``name`` in ``zones``, or at UTC's if it is unknown."""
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
    data = os.environ["SOLAR_DATA_DIR"]
    subprocess.run(["chown", "-R", f"{USER}:", data])
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.chdir(docker_folder(Path(data), PROJECT_ROOT))
    options = ["--config", str(DEFAULT_CONFIG), "--port", os.environ["SOLAR_PORT"], *sys.argv[1:]]
    os.execv(sys.executable, [sys.executable, "-m", "solar_monitor.run", *options])


if __name__ == "__main__":
    main()
