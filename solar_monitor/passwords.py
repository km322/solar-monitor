"""Protect the sign-ins in ``.env``, so that they are no longer there in plain text.

    python3 -m solar_monitor.passwords

``vault`` says how. Run it again after typing a new password into ``.env``.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from . import system, vault
from .config import DEFAULT_CONFIG, SIGN_INS, parse_env_file, update_env_file


def protect_file(path: Path) -> int:
    """Protect every sign-in in the ``.env`` file at ``path``, or change nothing. Returns the exit code."""
    if system.in_container():
        print("In Docker, passwords stay in .env as they are.")
        return 1
    values = parse_env_file(path)
    filled = [name for name in SIGN_INS if values.get(name)]
    if not filled:
        print("There is no username or password in .env yet.")
        return 1
    if not system.WINDOWS and path.parent.stat().st_uid != os.getuid():
        print("Run this as the user that the project folder belongs to, without sudo.")
        return 1
    changes = {}
    for name in filled:
        old = vault.is_protected(values[name])
        try:
            secret = vault.reveal(name, values[name])
            if not old:
                changes[name] = vault.protect(name, secret)
        except vault.VaultError as error:
            print(f"Nothing was changed: could not {'read' if old else 'protect'} {name} ({error}).")
            print(system.vault_hint())
            if old:
                print("If it was protected on another computer, type it into .env again.")
            return 1
    update_env_file(path, changes)
    print(
        f"Protected in .env: {', '.join(filled)}.\n"
        "If Solar Monitor is running, restart it: press Save and restart on its Settings screen."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    system.never_fail_to_print()
    argparse.ArgumentParser(description="Protect the usernames and passwords in .env.").parse_args(argv)
    try:
        return protect_file(DEFAULT_CONFIG.with_name(".env"))
    except (OSError, ValueError) as error:
        print(f"Nothing was changed in .env: {error}.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
