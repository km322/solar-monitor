"""The Settings screen's server side: what it shows, what it may change, and what .env has after that."""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from solar_monitor import config
from solar_monitor.config import load_settings, parse_env_file
from solar_monitor.settings_page import EDITABLE, SECRET, Refused, SettingsPage
from tests.helpers import BILL_PAGES, clean_environment, make_pdf, private_to_this_user

ENV = """# The PVS's serial number.
PVS_SERIAL=ZT01234Z9999
PVS_HOST=192.168.1.50   # reserved in the router
SOLAR_SITE_NAME='Unit #4'

DASHBOARD_USERNAME=family
DASHBOARD_PASSWORD='sun shine # 42'
PGE_USERNAME=me@example.com
PGE_PASSWORD=pgepass
PGE_ACCOUNT=1234567890
GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
BILLING_SEED_PERIOD_END=
"""
SECRET_VALUES = ("Z9999", "family", "sun shine", "me@example.com", "pgepass", "1234567890", "abcd")


class SettingsPageTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(clean_environment())
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".env"
        self.path.write_text(ENV, encoding="utf-8")
        self.busy = False
        self.page = self.make()

    def make(self, editable=True, alerts=None) -> SettingsPage:
        return SettingsPage(self.path, editable, alerts, busy=lambda: self.busy, check_start=lambda: None)

    def save(self, **changes):
        self.page.save(json.dumps(changes).encode())

    def refused(self, body: bytes | None = None, **changes) -> Refused:
        """The refusal of a save, which must have changed nothing."""
        before = self.path.read_bytes()
        with self.assertRaises(Refused) as caught:
            self.page.save(json.dumps(changes).encode() if body is None else body)
        self.assertEqual(self.path.read_bytes(), before)
        return caught.exception

    def test_a_bill_fills_in_the_page_and_changes_nothing(self):
        spelled = "BILLING_PROVIDER=bundled\nBILLING_TRUE_UP_MONTH=2027-04\nBILLING_PROGRAM=NEM9\n"
        self.path.write_text(ENV + spelled, encoding="utf-8")
        before = self.path.read_bytes()
        found = self.page.from_bill(make_pdf(*BILL_PAGES))
        self.assertEqual((found["BILLING_PROVIDER"], found["BILLING_TRUE_UP_MONTH"]), ("bundled", "2027-04"))
        self.assertEqual((found["BILLING_PROGRAM"], found["BILLING_SCHEDULE"]), ("NEM2", "E-TOU-C"))
        self.assertNotIn("BILLING_MEDICAL_BASELINE", found)
        self.assertEqual(self.path.read_bytes(), before)
        self.save(**found)
        self.assertEqual(load_settings(self.path.parent / "config.toml").billing["program"], "nem2")

    def test_a_bill_is_refused_if_it_can_not_be_read_or_nothing_can_be_changed(self):
        for page, body, reason in (
            (self.page, b"GIF89a", "not a PG&E bill"),
            (self.make(editable=False), make_pdf(*BILL_PAGES), "can't be changed here"),
        ):
            with self.subTest(reason), self.assertRaisesRegex(Refused, reason):
                page.from_bill(body)

    def test_the_page_never_gets_a_secret_only_whether_it_is_set(self):
        answer = self.page.read()
        self.assertEqual(answer["values"]["PVS_HOST"], "192.168.1.50")
        self.assertEqual(answer["values"]["GMAIL_ADDRESS"], "")
        self.assertEqual(answer["values"].keys(), EDITABLE.keys())
        self.assertEqual(answer["secrets"], dict.fromkeys(SECRET, True))
        for value in SECRET_VALUES:
            self.assertNotIn(value, json.dumps(answer))

    def test_every_variable_of_the_example_is_shown_or_only_for_the_computer(self):
        """A new variable has to be put on one of the lists on purpose."""
        example = (config.PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
        documented = set(re.findall(r"^(?:# )?([A-Z][A-Z_]+)=", example, re.MULTILINE))
        only_in_the_file = {"SOLAR_HOSTNAME", "SOLAR_DATA_DIR", "TZ"}
        self.assertEqual(documented, EDITABLE.keys() | set(SECRET) | only_in_the_file)
        self.assertFalse(EDITABLE.keys() & set(SECRET))

    def test_the_page_has_a_field_for_every_setting_and_none_for_a_secret(self):
        script = (config.PROJECT_ROOT / "solar_monitor/static/js/settings.js").read_text(encoding="utf-8")
        cards = script.split("const CARDS = ", 1)[1].split("\n];", 1)[0]
        secrets = "".join(re.findall(r"secrets: \[.*?\]\s*,?\n\s*(?:\]|\}|hasTest)", cards, re.DOTALL))
        self.assertEqual(set(re.findall(r'\["([A-Z_]{3,})"', secrets)), set(SECRET))
        fields = re.sub(r"secrets: \[.*?\]\s*,?\n\s*(?:\]|\}|hasTest)", "", cards, flags=re.DOTALL)
        self.assertEqual(set(re.findall(r'\["([A-Z_]{3,})"', fields)), EDITABLE.keys())

    def test_a_secret_or_an_unknown_variable_can_never_be_changed(self):
        for variable in (*SECRET, "SOLAR_DATA_DIR", "PATH", "pvs_host", "PVS_HOST "):
            with self.subTest(variable=variable):
                self.refused(**{variable: "x", "SOLAR_SITE_NAME": "Home"})

    def test_only_the_changed_lines_change(self):
        self.save(PVS_HOST="192.168.1.60", GMAIL_ADDRESS="me@gmail.com", SOLAR_SITE_NAME="Our Home")
        expected = (
            ENV.replace("192.168.1.50   #", "192.168.1.60 #").replace("'Unit #4'", "Our Home")
            + "GMAIL_ADDRESS=me@gmail.com\n"
        )
        self.assertEqual(self.path.read_text(encoding="utf-8"), expected)
        self.assertTrue(private_to_this_user(self.path))
        settings = load_settings(self.path.with_name("config.toml"))
        self.assertEqual(settings.gmail_login, ("me@gmail.com", "abcdefghijklmnop"))
        self.assertEqual(settings.dashboard_login, ("family", "sun shine # 42"))

    def test_no_value_can_add_a_line_or_change_another_variable(self):
        before = parse_env_file(self.path)
        breaks = ["\n", "\r", "\r\n", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
        for text in (*breaks, "\0", "' ", '" #', "'", "=", "\\n", "# "):
            value = f"Home{text}DASHBOARD_PASSWORD=hacked"
            with self.subTest(value=value):
                self.save(SOLAR_SITE_NAME=value)
                after = parse_env_file(self.path)
                self.assertEqual(after.pop("SOLAR_SITE_NAME"), " ".join(value.split()))
                self.assertEqual(after, {k: v for k, v in before.items() if k != "SOLAR_SITE_NAME"})

    def test_a_strange_line_end_does_not_hide_a_setting(self):
        """The file is read with ``splitlines``, so a line can end with more than a line feed."""
        for end in ("\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"):
            with self.subTest(end=end):
                self.path.write_bytes(f"SOLAR_SITE_NAME=Old{end}PVS_HOST=a.local\n".encode())
                self.save(SOLAR_SITE_NAME="New")
                self.assertEqual(
                    self.path.read_bytes().decode(), f"SOLAR_SITE_NAME=New{end}PVS_HOST=a.local\n"
                )

    def test_a_value_that_the_file_cannot_hold_is_refused(self):
        self.assertIn("mix of quotes", str(self.refused(SOLAR_SITE_NAME="""Bobs' "Solar" #1""")))

    def test_each_wrong_value_is_named_and_nothing_is_saved(self):
        error = self.refused(
            PVS_HOST="192.168.1..50",
            PVS_MAC="not a mac",
            GMAIL_ADDRESS="me at gmail",
            BILLING_SCHEDULE="E-1",
            BILLING_SEED_PERIOD_END="yesterday",
            BILLING_INCOME_TIER="4",
            SOLAR_SITE_NAME="x" * 101,
            BILLING_UTILITY="pge",
        )
        self.assertEqual(
            error.problems.keys(),
            {"PVS_HOST", "PVS_MAC", "GMAIL_ADDRESS", "BILLING_SCHEDULE", "BILLING_SEED_PERIOD_END"}
            | {"BILLING_INCOME_TIER", "SOLAR_SITE_NAME", "BILLING_SEED_YTD_NEM_BEFORE_TAXES"},
        )

    def test_values_as_printed_on_the_bill_are_kept_as_typed(self):
        self.save(BILLING_SEED_PERIOD_END="11/30/2026", BILLING_SEED_YTD_NEM_BEFORE_TAXES="-$1,234.50")
        seed = load_settings(self.path.with_name("config.toml")).billing["seed"]
        self.assertEqual((f"{seed['period_end']}", seed["ytd_nem_before_taxes"]), ("2026-11-30", -1234.5))
        self.save(BILLING_SEED_PERIOD_END="", BILLING_SEED_YTD_NEM_BEFORE_TAXES="")
        self.assertIsNone(load_settings(self.path.with_name("config.toml")).billing)

    def test_a_variable_that_the_environment_sets_cannot_be_changed_here(self):
        with mock.patch.dict(os.environ, {"PVS_HOST": "10.0.0.1"}):
            self.assertEqual(self.page.read()["values"]["PVS_HOST"], "10.0.0.1")
            self.assertEqual(self.refused(PVS_HOST="10.0.0.2").problems.keys(), {"PVS_HOST"})

    def test_a_body_that_makes_no_sense_is_refused(self):
        for body in (b"", b"[]", b"null", b"{", b'{"PVS_HOST": 5}', b"[" * 5000, b"\xff"):
            with self.subTest(body=body[:20]):
                self.refused(body)

    def test_a_file_that_can_not_be_written_is_the_reason(self):
        full = OSError(28, "No space left on device")
        with mock.patch("solar_monitor.auth.os.fsync", side_effect=full):
            self.assertIn("No space left", str(self.refused(SOLAR_SITE_NAME="New")))

    def test_no_changes_leave_the_file_alone(self):
        before = self.path.stat().st_mtime_ns
        self.save()
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_nothing_is_saved_during_an_update_or_where_the_app_cannot_restart(self):
        self.busy = True
        self.assertIn("update is not quite done", str(self.refused(SOLAR_SITE_NAME="Home")))
        self.busy = False
        self.page = self.make(editable=False)
        self.refused(SOLAR_SITE_NAME="Home")
        self.assertFalse(self.page.read()["editable"])

    def test_the_test_email_needs_alerts_that_are_on(self):
        self.assertEqual(self.page.test_email(), {"problem": "Email alerts are off."})
        alerts = mock.Mock()
        alerts.test.return_value = None
        page = self.make(alerts=alerts)
        self.assertEqual(page.test_email(), {"problem": None})
        self.assertIn("Wait a minute", page.test_email()["problem"])
        alerts.test.assert_called_once()


if __name__ == "__main__":
    unittest.main()
