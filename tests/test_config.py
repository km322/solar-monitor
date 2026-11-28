"""Settings: private values come only from the environment or .env, never from config.toml."""

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from solar_monitor.api.panels_view import ASSUMED_POLL_SECONDS
from solar_monitor.config import (
    MAX_POLL_SECONDS,
    MIN_POLL_SECONDS,
    Settings,
    load_settings,
    parse_env_file,
)
from solar_monitor.energy import GAP_SECONDS
from tests.helpers import clean_environment


class ConfigTestCase(unittest.TestCase):
    """A temporary project folder and an environment without any private variables."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.enterContext(clean_environment())

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text)
        return path


class ConfigTests(ConfigTestCase):
    def test_private_values_come_from_dotenv(self):
        self.write(".env", "PVS_SERIAL=ZT01234Z9999\nPVS_HOST=192.168.1.50\nSOLAR_SITE_NAME=Smith Home\n")
        settings = load_settings(self.dir / "config.toml")
        self.assertEqual(
            (settings.serial, settings.host, settings.site_name),
            ("ZT01234Z9999", "192.168.1.50", "Smith Home"),
        )

    def test_environment_overrides_dotenv(self):
        self.write(".env", "PVS_SERIAL=FROMFILE\n")
        os.environ["PVS_SERIAL"] = "FROMENV"
        self.assertEqual(load_settings(self.dir / "config.toml").serial, "FROMENV")

    def test_private_values_in_config_toml_are_ignored_with_a_warning(self):
        config = self.write(
            "config.toml", '[pvs]\nserial = "Z9999"\nhost = "192.168.1.50"\n[site]\nname = "Smith"\n'
        )
        with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
            settings = load_settings(config)
        self.assertIsNone(settings.serial)
        self.assertIsNone(settings.host)
        self.assertEqual(settings.site_name, "Our Solar")
        self.assertEqual(len(logs.records), 3)
        self.assertNotIn("Z9999", " ".join(logs.output))

    def test_non_sensitive_settings_come_from_config_toml(self):
        config = self.write(
            "config.toml",
            '[pvs]\npoll_seconds = 30\n[site]\ntimezone = "America/Denver"\n[dashboard]\nport = 9000\n',
        )
        with self.assertLogs("solar_monitor.config", level="WARNING"):
            settings = load_settings(config)
        self.assertEqual(settings.poll_seconds, 300)
        self.assertEqual(settings.timezone, "America/Denver")
        self.assertEqual(settings.web_port, 9000)

    def test_poll_seconds_stays_within_the_pace_the_alarms_assume(self):
        for configured, expected in ((30, 300), (299, 300), (300, 300), (450, 450), (600, 600), (900, 600)):
            config = self.write("config.toml", f"[pvs]\npoll_seconds = {configured}\n")
            with self.subTest(configured=configured):
                if configured == expected:
                    self.assertEqual(load_settings(config).poll_seconds, expected)
                    continue
                with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
                    self.assertEqual(load_settings(config).poll_seconds, expected)
                self.assertIn(f"using {expected}", logs.output[0])

    def test_poll_bounds_match_the_dashboard_thresholds(self):
        self.assertEqual(MIN_POLL_SECONDS, ASSUMED_POLL_SECONDS)
        self.assertLess(MAX_POLL_SECONDS, GAP_SECONDS)

    def test_defaults_without_any_files(self):
        settings = load_settings(self.dir / "missing.toml")
        self.assertIsNone(settings.serial)
        self.assertIsNone(settings.host)
        self.assertEqual(settings.web_port, 8080)
        self.assertEqual(settings, Settings())

    def test_empty_config_values_fall_back_to_the_defaults(self):
        config = self.write("config.toml", '[pvs]\npoll_seconds = 0\n[dashboard]\nhost = ""\nport = 0\n')
        self.assertEqual(load_settings(config), Settings())

    def test_empty_values_mean_unset(self):
        self.write(".env", "PVS_SERIAL=\nPVS_HOST=\n")
        settings = load_settings(self.dir / "config.toml")
        self.assertIsNone(settings.serial)
        self.assertIsNone(settings.host)


class BillingSettingsTests(ConfigTestCase):
    """Every bill detail is private: it comes from .env, never from a TOML file."""

    def test_bill_details_come_from_dotenv_with_their_types(self):
        self.write(
            ".env",
            "BILLING_SCHEDULE=e-tou-c\nBILLING_TRUE_UP_MONTH=2027-01\nBILLING_BASELINE_TERRITORY=T\n"
            "BILLING_INCOME_TIER=1\nBILLING_MEDICAL_BASELINE=yes\nBILLING_UTILITY_USERS_TAX_PCT=5.5\n"
            "BILLING_SEED_PERIOD_END=2026-09-15\nBILLING_SEED_YTD_NEM_BEFORE_TAXES=-12.5\n",
        )
        billing = load_settings(self.dir / "config.toml").billing
        self.assertEqual(
            billing,
            {
                "schedule": "e-tou-c",
                "true_up_month": "2027-01",
                "baseline_territory": "T",
                "income_tier": 1,
                "medical_baseline": True,
                "utility_users_tax_pct": 5.5,
                "seed": {"period_end": date(2026, 9, 15), "ytd_nem_before_taxes": -12.5},
            },
        )

    def test_money_is_off_without_bill_details(self):
        self.write(".env", "PVS_SERIAL=Z9999\nBILLING_SCHEDULE=\n")
        self.assertIsNone(load_settings(self.dir / "config.toml").billing)

    def test_billing_in_config_toml_is_ignored_with_a_warning(self):
        config = self.write("config.toml", '[billing]\nbaseline_territory = "Q"\ntrue_up_month = "2027-03"\n')
        with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
            settings = load_settings(config)
        self.assertIsNone(settings.billing)
        self.assertIn("[billing]", " ".join(logs.output))
        self.assertNotIn("2027-03", " ".join(logs.output))

    def test_config_local_toml_is_no_longer_read(self):
        self.write("config.local.toml", "[billing.seed]\nytd_nbc = 59.0\n")
        with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
            settings = load_settings(self.dir / "config.toml")
        self.assertIsNone(settings.billing)
        self.assertIn("config.local.toml", " ".join(logs.output))

    def test_an_unreadable_value_is_skipped_and_the_rest_kept(self):
        self.write(
            ".env", "BILLING_INCOME_TIER=three\nBILLING_SEED_PERIOD_END=10/27/2026\nBILLING_HEAT_SOURCE=B\n"
        )
        with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
            billing = load_settings(self.dir / "config.toml").billing
        self.assertEqual(billing, {"heat_source": "B", "seed": {}})
        self.assertEqual(len(logs.records), 2)


class EnvFileParsingTests(unittest.TestCase):
    def parse(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(text)
            return parse_env_file(path)

    def test_comments_blank_lines_quotes_and_export(self):
        values = self.parse(
            "# comment\n\nexport PVS_HOST=192.168.1.50\nSOLAR_SITE_NAME=\"Our # Home\"\nPVS_SERIAL='Z9999'\n"
            "SOLAR_DATA_DIR=/data  # trailing comment\nnot a pair\n"
        )
        self.assertEqual(
            values,
            {
                "PVS_HOST": "192.168.1.50",
                "SOLAR_SITE_NAME": "Our # Home",
                "PVS_SERIAL": "Z9999",
                "SOLAR_DATA_DIR": "/data",
            },
        )

    def test_missing_file(self):
        self.assertEqual(parse_env_file(Path("/nonexistent/.env")), {})


if __name__ == "__main__":
    unittest.main()
