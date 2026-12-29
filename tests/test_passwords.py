"""The command that protects the sign-ins in .env, with a made-up vault."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from solar_monitor import passwords, system, vault
from solar_monitor.config import load_settings
from tests.helpers import clean_environment, private_to_this_user

ENV = """# Ours
PVS_SERIAL=ZT01234Z9999
DASHBOARD_USERNAME=
PGE_USERNAME=me@example.com
PGE_PASSWORD='pg #e pass'  # since May
GMAIL_ADDRESS=me@gmail.com
export GMAIL_APP_PASSWORD=abcd efgh
"""


class FakeVault:
    """Protects by turning the text around. ``broken`` has the names it can't read."""

    def __init__(self):
        self.broken = set()

    def protect(self, name: str, secret: str) -> str:
        return vault.MARK + secret[::-1]

    def reveal(self, name: str, text: str) -> str:
        if not vault.is_protected(text):
            return text
        if name in self.broken:
            raise vault.VaultError("another computer")
        return text.removeprefix(vault.MARK)[::-1]


class PasswordsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(clean_environment())
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".env"
        self.path.write_text(ENV, encoding="utf-8")
        self.vault = FakeVault()
        for name in ("protect", "reveal"):
            self.enterContext(mock.patch.object(vault, name, getattr(self.vault, name)))

    def run_it(self) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            return passwords.protect_file(self.path), output.getvalue()

    def refused(self) -> str:
        """What it says when it refuses, which must have changed nothing."""
        before = self.path.read_bytes()
        code, output = self.run_it()
        self.assertEqual((code, self.path.read_bytes()), (1, before))
        return output

    def settings(self):
        return load_settings(self.path.with_name("config.toml"))

    def test_only_the_filled_in_sign_ins_change_and_the_app_still_reads_them(self):
        before = self.settings()
        code, output = self.run_it()
        self.assertEqual(code, 0)
        self.assertIn("PGE_USERNAME, PGE_PASSWORD", output)
        self.assertEqual(
            self.path.read_text(encoding="utf-8"),
            """# Ours
PVS_SERIAL=ZT01234Z9999
DASHBOARD_USERNAME=
PGE_USERNAME=protected:moc.elpmaxe@em
PGE_PASSWORD=protected:ssap e# gp # since May
GMAIL_ADDRESS=me@gmail.com
export GMAIL_APP_PASSWORD=protected:hgfe dcba
""",
        )
        self.assertTrue(private_to_this_user(self.path))
        after = self.settings()
        self.assertEqual((after.pge_login, after.gmail_login), (before.pge_login, before.gmail_login))
        self.assertEqual((before.pge_protected, after.pge_protected), (False, True))

    def test_running_it_again_protects_only_what_is_new(self):
        self.run_it()
        text = self.path.read_text(encoding="utf-8")
        self.path.write_text(text + "DASHBOARD_PASSWORD=new\n", encoding="utf-8")
        with mock.patch.object(vault, "protect", return_value="protected:wen") as protect:
            self.assertEqual(self.run_it()[0], 0)
        protect.assert_called_once_with("DASHBOARD_PASSWORD", "new")
        self.assertEqual(self.path.read_text(encoding="utf-8"), text + "DASHBOARD_PASSWORD=protected:wen\n")

    def test_nothing_changes_when_one_can_not_be_protected(self):
        with mock.patch.object(vault, "protect", side_effect=["protected:x", vault.VaultError("locked")]):
            output = self.refused()
        self.assertIn("(locked)", output)
        self.assertIn(system.vault_hint(), output)
        self.assertNotIn("pg #e pass", output)

    def test_one_from_another_computer_has_to_be_typed_in_again(self):
        self.run_it()
        self.vault.broken = {"PGE_PASSWORD"}
        self.assertIn("type it into .env again", self.refused())

    def test_it_does_nothing_in_docker(self):
        with mock.patch.object(system, "in_container", return_value=True):
            self.assertIn("In Docker", self.refused())

    def test_it_refuses_a_file_without_sign_ins(self):
        self.path.write_text("PVS_SERIAL=Z9999\nPGE_PASSWORD=\n")
        self.assertIn("no username or password", self.refused())

    @unittest.skipIf(system.WINDOWS, "Windows has no sudo of this kind")
    def test_it_refuses_to_run_with_sudo(self):
        with mock.patch.object(os, "getuid", return_value=self.path.stat().st_uid + 1):
            self.assertIn("without sudo", self.refused())


if __name__ == "__main__":
    unittest.main()
