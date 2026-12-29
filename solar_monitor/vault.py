"""Protect a secret with what the system has for that, so that a copy of its file gives nothing away.

macOS keeps it in the user's Keychain. Linux (``systemd-creds``) and Windows (DPAPI) encrypt it with a key of
the computer. The file then has a text that starts with ``MARK`` instead. On a Mac that names the entry in
the Keychain, so that each copy of this project has its own.

The service starts by itself, so nobody is there to type a password. That is why other programs of the same
user can read the secret too.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import subprocess

from . import system

MARK = "protected:"
KEYCHAIN_TOOL = "/usr/bin/security"
KEYCHAIN_SERVICE = "Solar Monitor"
KEYCHAIN_LINE_LIMIT = 4000
TIMEOUT_SECONDS = 10
DPAPI_FLAGS = 0x1 | 0x4
"""Never open a window, and use the computer's key: a service that runs while its user is logged off can't
use the user's own."""


class VaultError(OSError):
    """Why this computer can't protect or read a secret."""


def is_protected(text: str) -> bool:
    return text.startswith(MARK)


def protect(name: str, secret: str) -> str:
    """The text to keep in place of ``secret``. ``VaultError`` unless ``reveal`` can undo it."""
    if system.MACOS:
        kept = hashlib.sha256(__file__.encode()).hexdigest()[:16]
        _add_to_keychain(f"{name}.{kept}", secret)
    elif system.WINDOWS:
        kept = base64.b64encode(_dpapi("CryptProtectData", name, secret.encode())).decode()
    else:
        kept = "".join(_systemd_creds("encrypt", name, secret).split())
    if reveal(name, MARK + kept) != secret:
        raise VaultError("it came back different")
    return MARK + kept


def reveal(name: str, text: str) -> str:
    """The secret that was protected under ``name``, or ``text`` itself if it is not protected."""
    if not is_protected(text):
        return text
    kept = text.removeprefix(MARK)
    try:
        if system.MACOS:
            entry = ["-s", KEYCHAIN_SERVICE, "-a", f"{name}.{kept}"]
            encoded = _run([KEYCHAIN_TOOL, "find-generic-password", *entry, "-w"])
            return base64.b64decode(encoded).decode()
        if system.WINDOWS:
            return _dpapi("CryptUnprotectData", name, base64.b64decode(kept)).decode()
    except ValueError:
        raise VaultError("it is damaged") from None
    return _systemd_creds("decrypt", name, kept)


def _add_to_keychain(account: str, secret: str) -> None:
    """Add or replace an entry. The tool would run the end of a line that is too long as another command."""
    encoded = base64.b64encode(secret.encode()).decode()
    line = f'add-generic-password -U -s "{KEYCHAIN_SERVICE}" -a {account} -w {encoded}\n'
    if len(line) > KEYCHAIN_LINE_LIMIT:
        raise VaultError("it is too long for the Keychain")
    _run([KEYCHAIN_TOOL, "-i"], line)


def _systemd_creds(action: str, name: str, text: str) -> str:
    """Encrypt or decrypt for this user, which needs the same ``name`` both times."""
    return _run(["systemd-creds", "--user", f"--name={name}", action, "-", "-"], text)


def _run(command: list[str], given: str = "") -> str:
    """What a command prints. It gets a secret as its input, because everyone can see its arguments."""
    try:
        done = system.run_hidden(command, input=given, timeout=TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VaultError(str(error)) from None
    if done.returncode:
        raise VaultError(done.stderr.strip())
    return done.stdout


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function: str, name: str, data: bytes) -> bytes:
    """Encrypt or decrypt with Windows's ``function``, which needs the same ``name`` both times."""
    given, entropy = (
        _Blob(len(part), ctypes.create_string_buffer(part, len(part))) for part in (data, name.encode())
    )
    result = _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    if not getattr(crypt32, function)(
        ctypes.byref(given), None, ctypes.byref(entropy), None, None, DPAPI_FLAGS, ctypes.byref(result)
    ):
        raise VaultError(ctypes.FormatError(ctypes.get_last_error()))
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(result.data)
