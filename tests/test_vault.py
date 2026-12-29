"""Protecting a secret: for real with this system's own means, and what each system is asked to do."""

import base64
import hashlib
import os
import subprocess
import unittest
from unittest import mock

from solar_monitor import system, vault

NAME = "PGE_PASSWORD"
SECRET = "pä\"ss 'w#rd\\ $x"


def finished(output: str = "", code: int = 0, error: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, output, error)


class RealTests(unittest.TestCase):
    """With entries of their own in a Mac's Keychain, which are removed again."""

    def setUp(self):
        self.enterContext(mock.patch.object(vault, "KEYCHAIN_SERVICE", f"Solar Monitor test {os.getpid()}"))
        if system.MACOS:
            delete = [vault.KEYCHAIN_TOOL, "delete-generic-password", "-s", vault.KEYCHAIN_SERVICE]
            self.addCleanup(subprocess.run, delete, capture_output=True)

    def protect(self, secret: str) -> str:
        try:
            return vault.protect(NAME, secret)
        except vault.VaultError as error:
            if system.LINUX:
                self.skipTest(f"needs systemd 256 or newer ({error})")
            raise

    def test_a_secret_comes_back_and_its_text_does_not_show_it(self):
        for secret in (SECRET, "a new password", '{"token": "' + "x" * 2000 + '"}'):
            with self.subTest(secret[:20]):
                text = self.protect(secret)
                self.assertTrue(vault.is_protected(text))
                self.assertNotIn(secret, text)
                self.assertNotIn(base64.b64encode(secret.encode()).decode(), text)
                self.assertEqual(vault.reveal(NAME, text), secret)

    def test_a_secret_is_only_found_under_its_own_name(self):
        text = self.protect(SECRET)
        with self.assertRaises(vault.VaultError):
            vault.reveal("GMAIL_APP_PASSWORD", text)

    def test_damaged_text_is_an_error(self):
        self.protect(SECRET)
        for text in ("protected:", "protected:AAAA", "protected:not base64!", "protected:ä"):
            with self.subTest(text), self.assertRaises(vault.VaultError):
                vault.reveal(NAME, text)


class CommandTests(unittest.TestCase):
    """The commands of a Mac and of Linux, on any system."""

    def on(self, name: str) -> None:
        for flag in ("MACOS", "LINUX", "WINDOWS"):
            self.enterContext(mock.patch.object(system, flag, flag == name))
        self.run_hidden = self.enterContext(mock.patch.object(system, "run_hidden"))

    def test_text_that_is_not_protected_is_left_alone(self):
        self.on("LINUX")
        for text in ("", "plain", "my protected: password"):
            self.assertEqual(vault.reveal(NAME, text), text)
        self.run_hidden.assert_not_called()

    def test_a_secret_is_never_an_argument_of_a_command(self):
        encoded = base64.b64encode(SECRET.encode()).decode()
        for name, answers, text in (
            (
                "MACOS",
                [finished(), finished(encoded + "\n")],
                f"protected:{hashlib.sha256(vault.__file__.encode()).hexdigest()[:16]}",
            ),
            ("LINUX", [finished("AAAA\nBBBB\n"), finished(SECRET)], "protected:AAAABBBB"),
        ):
            with self.subTest(name):
                self.on(name)
                self.run_hidden.side_effect = answers
                self.assertEqual(vault.protect(NAME, SECRET), text)
                for call in self.run_hidden.call_args_list:
                    arguments = " ".join(call.args[0])
                    self.assertNotIn(SECRET, arguments)
                    self.assertNotIn(encoded, arguments)

    def test_a_mac_never_gets_a_line_that_its_tool_would_cut(self):
        self.on("MACOS")
        with self.assertRaisesRegex(vault.VaultError, "too long"):
            vault.protect(NAME, "x" * 3000)
        self.run_hidden.assert_not_called()

    def test_each_copy_of_the_project_has_its_own_entry_on_a_mac(self):
        self.on("MACOS")
        self.run_hidden.side_effect = lambda *_, **__: finished(base64.b64encode(SECRET.encode()).decode())
        texts = set()
        for file in ("/a/vault.py", "/b/vault.py"):
            with mock.patch.object(vault, "__file__", file):
                texts.add(vault.protect(NAME, SECRET))
        self.assertEqual(len(texts), 2)

    def test_a_secret_that_would_come_back_different_is_refused(self):
        self.on("LINUX")
        self.run_hidden.side_effect = [finished("AAAA\n"), finished("another")]
        with self.assertRaises(vault.VaultError):
            vault.protect(NAME, SECRET)

    def test_every_way_a_command_can_fail_is_a_vault_error(self):
        for name in ("MACOS", "LINUX"):
            for problem in (
                finished(code=1, error="the reason\n"),
                FileNotFoundError("the reason"),
                subprocess.TimeoutExpired("the reason", 30),
            ):
                with self.subTest(name, problem=problem):
                    self.on(name)
                    self.run_hidden.side_effect = [problem]
                    with self.assertRaisesRegex(vault.VaultError, "the reason"):
                        vault.reveal(NAME, "protected:AAAA")


if __name__ == "__main__":
    unittest.main()
