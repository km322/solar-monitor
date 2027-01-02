"""Settings: private values come only from the environment or .env, never from config.toml."""

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from solar_monitor import config, vault
from solar_monitor.config import (
    MAX_POLL_SECONDS,
    SIGN_INS,
    Settings,
    billing_from_env,
    load_settings,
    parse_env_file,
)
from solar_monitor.energy import GAP_SECONDS
from tests.helpers import clean_environment


class ConfigTestCase(unittest.TestCase):
    """A temporary project folder and an environment without any private variables."""

    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(clean_environment())

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path


class ConfigTests(ConfigTestCase):
    def test_private_values_come_from_dotenv(self):
        self.write(
            ".env",
            "PVS_SERIAL=ZT01234Z9999\nPVS_HOST=192.168.1.50\nPVS_MAC=00:00:5e:00:53:01\n"
            "SOLAR_SITE_NAME=Smith Home\nSOLAR_HOSTNAME=solarpi\n",
        )
        settings = load_settings(self.dir / "config.toml")
        self.assertEqual(
            (settings.serial, settings.host, settings.mac, settings.site_name, settings.hostname),
            ("ZT01234Z9999", "192.168.1.50", "00:00:5e:00:53:01", "Smith Home", "solarpi"),
        )

    def test_dashboard_sign_in_is_on_only_with_both_a_username_and_a_password(self):
        self.write(".env", "DASHBOARD_USERNAME=family\nDASHBOARD_PASSWORD='sun shine # 42'\n")
        self.assertEqual(
            load_settings(self.dir / "config.toml").dashboard_login, ("family", "sun shine # 42")
        )

    def test_dashboard_sign_in_is_off_by_default(self):
        self.write(".env", "DASHBOARD_USERNAME=\nDASHBOARD_PASSWORD=\n")
        with self.assertNoLogs("solar_monitor.config", level="WARNING"):
            self.assertIsNone(load_settings(self.dir / "config.toml").dashboard_login)

    def test_half_set_dashboard_sign_in_stays_off_and_names_the_missing_value(self):
        for text, missing in (
            ("DASHBOARD_USERNAME=family\n", "DASHBOARD_PASSWORD"),
            ("DASHBOARD_PASSWORD=secret\n", "DASHBOARD_USERNAME"),
        ):
            with self.subTest(missing=missing):
                self.write(".env", text)
                with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
                    self.assertIsNone(load_settings(self.dir / "config.toml").dashboard_login)
                self.assertIn(missing, logs.output[0])
                self.assertNotIn("secret", logs.output[0])

    def test_dashboard_sign_in_from_the_environment_overrides_dotenv(self):
        self.write(".env", "DASHBOARD_USERNAME=family\nDASHBOARD_PASSWORD=from-file\n")
        os.environ["DASHBOARD_PASSWORD"] = "from-env"
        settings = load_settings(self.dir / "config.toml")
        self.assertEqual(settings.dashboard_login, ("family", "from-env"))
        self.assertNotIn("from-env", repr(settings))

    def test_the_pge_check_is_on_only_with_both_a_username_and_a_password(self):
        self.write(".env", "PGE_USERNAME=me@example.com\nPGE_PASSWORD='pg #e pass'\nPGE_ACCOUNT= 1234-5 \n")
        with self.assertNoLogs("solar_monitor.config", level="WARNING"):
            settings = load_settings(self.dir / "config.toml")
        self.assertEqual(settings.pge_login, ("me@example.com", "pg #e pass"))
        self.assertEqual(settings.pge_account, "1234-5")
        self.assertNotIn("pg #e pass", repr(settings))

    def test_the_pge_check_is_off_by_default(self):
        self.write(".env", "PGE_USERNAME=\nPGE_PASSWORD=\nPGE_ACCOUNT=\n")
        with self.assertNoLogs("solar_monitor.config", level="WARNING"):
            settings = load_settings(self.dir / "config.toml")
        self.assertIsNone(settings.pge_login)
        self.assertIsNone(settings.pge_account)

    def test_a_half_set_pge_sign_in_stays_off_and_names_the_missing_value(self):
        for text, missing in (
            ("PGE_USERNAME=me@example.com\n", "PGE_PASSWORD"),
            ("PGE_PASSWORD=secret\n", "PGE_USERNAME"),
        ):
            with self.subTest(missing=missing):
                self.write(".env", text)
                with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
                    self.assertIsNone(load_settings(self.dir / "config.toml").pge_login)
                self.assertEqual(len(logs.output), 1)
                self.assertIn(missing, logs.output[0])
                self.assertNotIn("secret", logs.output[0])
                self.assertNotIn("me@example.com", logs.output[0])

    def test_the_pge_sign_in_from_the_environment_overrides_dotenv(self):
        self.write(".env", "PGE_USERNAME=me@example.com\nPGE_PASSWORD=from-file\n")
        os.environ["PGE_PASSWORD"] = "from-env"
        self.assertEqual(load_settings(self.dir / "config.toml").pge_login, ("me@example.com", "from-env"))

    def test_a_sign_in_with_one_half_missing_stays_off_with_a_warning(self):
        self.write(".env", "GMAIL_ADDRESS=me@gmail.com\nPGE_PASSWORD=secret\n")
        with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
            settings = load_settings(self.dir / "config.toml")
        self.assertEqual((settings.pge_login, settings.gmail_login), (None, None))
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                "the PG&E check is off: PGE_USERNAME in .env is empty; set both to turn it on",
                "email alerts are off: GMAIL_APP_PASSWORD in .env is empty; set both to turn it on",
            ],
        )

    def test_unreadable_sign_ins_turn_their_features_off_but_never_open_the_dashboard(
        self,
    ):
        self.write(
            ".env",
            "PVS_SERIAL=ZT01234Z9999\nGMAIL_ADDRESS=me@gmail.com\n"
            + "".join(f"{name}=protected:x\n" for name in SIGN_INS),
        )
        with (
            mock.patch.object(vault, "reveal", side_effect=vault.VaultError("another computer")),
            self.assertLogs("solar_monitor.config", level="WARNING") as logs,
        ):
            first, second = (load_settings(self.dir / "config.toml") for _ in range(2))
        self.assertEqual(first.serial, "ZT01234Z9999")
        self.assertEqual((first.pge_login, first.gmail_login), (None, None))
        self.assertTrue(all(first.dashboard_login))
        self.assertNotEqual(first.dashboard_login, second.dashboard_login)
        for name in SIGN_INS:
            self.assertIn(f"can't read {name} in .env (another computer)", "\n".join(logs.output))

    def test_environment_overrides_dotenv(self):
        self.write(".env", "PVS_SERIAL=FROMFILE\n")
        os.environ["PVS_SERIAL"] = "FROMENV"
        self.assertEqual(load_settings(self.dir / "config.toml").serial, "FROMENV")

    def test_private_values_in_config_toml_are_ignored_with_a_warning(self):
        config = self.write(
            "config.toml",
            '[pvs]\nserial = "Z9999"\nhost = "192.168.1.50"\nmac = "00:00:5e:00:53:01"\n'
            '[site]\nname = "Smith"\n',
        )
        with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
            settings = load_settings(config)
        self.assertIsNone(settings.serial)
        self.assertIsNone(settings.host)
        self.assertIsNone(settings.mac)
        self.assertEqual(settings.site_name, "Our Solar")
        self.assertEqual(len(logs.records), 4)
        self.assertNotIn("Z9999", " ".join(logs.output))

    def test_non_sensitive_settings_come_from_config_toml(self):
        config = self.write(
            "config.toml",
            '[pvs]\npoll_seconds = 450\n[site]\ntimezone = "America/Denver"\n[dashboard]\nport = 9000\n',
        )
        settings = load_settings(config)
        self.assertEqual(settings.poll_seconds, 450)
        self.assertEqual(settings.timezone, "America/Denver")
        self.assertEqual(settings.web_port, 9000)

    def test_a_byte_order_mark_in_config_toml_is_ignored(self):
        """Some Windows editors put one at the start of every file they save."""
        config = self.write("config.toml", "\ufeff[dashboard]\nport = 9000\n")
        self.assertEqual(load_settings(config).web_port, 9000)

    def test_poll_seconds_is_clamped_to_300_to_600(self):
        for configured, expected in ((30, 300), (299, 300), (300, 300), (450, 450), (600, 600), (900, 600)):
            config = self.write("config.toml", f"[pvs]\npoll_seconds = {configured}\n")
            with self.subTest(configured=configured):
                if configured == expected:
                    self.assertEqual(load_settings(config).poll_seconds, expected)
                    continue
                with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
                    self.assertEqual(load_settings(config).poll_seconds, expected)
                self.assertIn(f"using {expected}", logs.output[0])

    def test_slowest_poll_is_not_an_outage(self):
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

    def test_an_unreadable_value_is_skipped_and_the_rest_kept(self):
        self.write(
            ".env", "BILLING_INCOME_TIER=three\nBILLING_SEED_PERIOD_END=10/27/2026\nBILLING_HEAT_SOURCE=B\n"
        )
        with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
            billing = load_settings(self.dir / "config.toml").billing
        self.assertEqual(billing, {"heat_source": "B", "seed": {}})
        self.assertEqual(len(logs.records), 2)

    def billing(self, text):
        self.write(".env", text)
        return load_settings(self.dir / "config.toml").billing

    def test_values_copied_as_printed_on_the_bill_are_understood(self):
        billing = self.billing(
            "BILLING_UTILITY=PG&E\nBILLING_SCHEDULE=ETOUC\nBILLING_PROGRAM=NEM 2.0\n"
            "BILLING_TRUE_UP_MONTH=01/2027\nBILLING_BASELINE_TERRITORY=t\nBILLING_HEAT_SOURCE=h\n"
            "BILLING_UTILITY_USERS_TAX_PCT=5.000%\nBILLING_SEED_PERIOD_END=06/30/2026\n"
            "BILLING_SEED_YTD_NEM_BEFORE_TAXES=-$1,150.00\nBILLING_SEED_YTD_NBC=$ 59.10\n"
        )
        self.assertEqual(
            billing,
            {
                "utility": "pge",
                "schedule": "e-tou-c",
                "program": "nem2",
                "true_up_month": "2027-01",
                "baseline_territory": "T",
                "heat_source": "H",
                "utility_users_tax_pct": 5.0,
                "seed": {"period_end": date(2026, 6, 30), "ytd_nem_before_taxes": -1150.0, "ytd_nbc": 59.1},
            },
        )

    def test_the_nem2_sub_schedule_is_nem2(self):
        self.assertEqual(
            billing_from_env({"BILLING_PROGRAM": "NEM2S", "BILLING_SCHEDULE": "ETOUC"}),
            {"program": "nem2", "schedule": "e-tou-c", "seed": {}},
        )

    def test_pge_as_the_provider_means_bundled_and_a_cca_keeps_its_name(self):
        for value, expected in (
            ("PG&E", "bundled"),
            ("pge", "bundled"),
            ("Bundled", "bundled"),
            ("MCE", "MCE"),
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    billing_from_env({"BILLING_PROVIDER": value}), {"provider": expected, "seed": {}}
                )

    def test_each_invalid_value_is_skipped_with_a_warning_naming_it(self):
        cases = {
            "BILLING_TRUE_UP_MONTH": ("2027-13", "January 2027"),
            "BILLING_INCOME_TIER": ("0", "4"),
            "BILLING_HEAT_SOURCE": ("M", "BH"),
            "BILLING_BASELINE_TERRITORY": ("U", "XX", "A"),
            "BILLING_UTILITY_USERS_TAX_PCT": ("nan", "inf", "five", "1e308"),
        }
        for variable, values in cases.items():
            for value in values:
                with self.subTest(variable=variable, value=value):
                    with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
                        billing = self.billing(f"{variable}={value}\nBILLING_PROVIDER=bundled\n")
                    self.assertEqual(billing, {"provider": "bundled", "seed": {}})
                    self.assertIn(variable, logs.output[0])

    def test_non_finite_seed_amounts_are_rejected(self):
        for value in ("nan", "-inf", "Infinity"):
            with self.subTest(value=value), self.assertLogs("solar_monitor.config", level="WARNING"):
                billing = self.billing(
                    f"BILLING_SEED_PERIOD_END=2026-09-15\nBILLING_SEED_YTD_NEM_BEFORE_TAXES=-12.5\n"
                    f"BILLING_SEED_YTD_NBC={value}\n"
                )
                self.assertEqual(
                    billing["seed"], {"period_end": date(2026, 9, 15), "ytd_nem_before_taxes": -12.5}
                )

    def test_unknown_rates_turn_money_off_with_a_warning(self):
        for variable, value in (
            ("BILLING_UTILITY", "SCE"),
            ("BILLING_SCHEDULE", "E-1"),
            ("BILLING_PROGRAM", "NEM 3"),
        ):
            with self.subTest(variable=variable):
                with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
                    billing = self.billing(f"{variable}={value}\nBILLING_TRUE_UP_MONTH=2027-01\n")
                self.assertIsNone(billing)
                self.assertIn(variable, logs.output[0])
                self.assertIn("money estimates are off", logs.output[-1])

    def test_a_seed_without_its_period_end_or_balance_is_dropped(self):
        for text in (
            "BILLING_SEED_YTD_NEM_BEFORE_TAXES=-12.5\nBILLING_SEED_YTD_NBC=5\n",
            "BILLING_SEED_PERIOD_END=2026-09-15\nBILLING_SEED_YTD_NEM_BEFORE_TAXES=n/a\n",
        ):
            with self.subTest(text=text):
                with self.assertLogs("solar_monitor.config", level="WARNING") as logs:
                    billing = self.billing("BILLING_TRUE_UP_MONTH=2027-01\n" + text)
                self.assertEqual(billing, {"true_up_month": "2027-01", "seed": {}})
                self.assertIn("BILLING_SEED", logs.output[-1])


class EnvFileParsingTests(unittest.TestCase):
    def parse(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(text, encoding="utf-8")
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

    def test_a_password_that_starts_with_a_hash_needs_quotes(self):
        values = self.parse("PGE_PASSWORD=#1sun\nDASHBOARD_PASSWORD='#1sun'\n")
        self.assertEqual(values, {"PGE_PASSWORD": "", "DASHBOARD_PASSWORD": "#1sun"})

    def test_a_comment_after_an_empty_value_leaves_it_empty(self):
        values = self.parse(
            "PVS_SERIAL=        # full PVS serial, or just its last 5 characters (the login password)\n"
            "PVS_HOST=          # the reserved address, e.g. 192.168.1.50 (empty = scan for it)\n"
            "SOLAR_SITE_NAME=Our Solar\n"
        )
        self.assertEqual(values, {"PVS_SERIAL": "", "PVS_HOST": "", "SOLAR_SITE_NAME": "Our Solar"})

    def test_a_value_that_is_only_a_comment_is_empty(self):
        self.assertEqual(self.parse("PVS_HOST=# scan for it\n"), {"PVS_HOST": ""})

    def test_a_quoted_value_keeps_its_hash_and_drops_a_trailing_comment(self):
        values = self.parse("PVS_SERIAL=\"ZT12345\"  # my serial\nSOLAR_SITE_NAME='Unit #4' # home\n")
        self.assertEqual(values, {"PVS_SERIAL": "ZT12345", "SOLAR_SITE_NAME": "Unit #4"})

    def test_a_tab_before_the_comment_ends_the_value(self):
        self.assertEqual(self.parse("PVS_HOST=192.168.1.50\t# reserved\n"), {"PVS_HOST": "192.168.1.50"})

    def test_a_hash_inside_an_unquoted_value_is_kept(self):
        self.assertEqual(self.parse("SOLAR_SITE_NAME=Unit#4\n"), {"SOLAR_SITE_NAME": "Unit#4"})

    def test_export_with_any_whitespace(self):
        self.assertEqual(self.parse("export\tPVS_SERIAL=Z9999\n"), {"PVS_SERIAL": "Z9999"})

    def test_byte_order_mark_and_windows_line_endings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_bytes(b"\xef\xbb\xbfPVS_SERIAL=Z9999\r\nPVS_HOST=192.168.1.50\r\n")
            self.assertEqual(parse_env_file(path), {"PVS_SERIAL": "Z9999", "PVS_HOST": "192.168.1.50"})

    def test_the_env_example_parses_to_empty_private_values(self):
        values = parse_env_file(config.PROJECT_ROOT / ".env.example")
        self.assertEqual(values["PVS_SERIAL"], "")
        self.assertEqual(values["PVS_HOST"], "")
        self.assertEqual(values["SOLAR_SITE_NAME"], "Our Solar")
        self.assertNotIn("SOLAR_DATA_DIR", values)
        self.assertNotIn("SOLAR_HOSTNAME", values)
        self.assertTrue(all(not value for key, value in values.items() if key.startswith("BILLING_")))
        self.assertIsNone(billing_from_env(values))
        pge_values = {key: value for key, value in values.items() if key.startswith("PGE_")}
        self.assertEqual(pge_values, {"PGE_USERNAME": "", "PGE_PASSWORD": "", "PGE_ACCOUNT": ""})

    def test_missing_file(self):
        self.assertEqual(parse_env_file(Path("/nonexistent/.env")), {})


if __name__ == "__main__":
    unittest.main()
