"""The parsing helpers, with the formats a PVS is documented to use."""

import json
import unittest

from solar_monitor.dev.mockpvs import FIXTURES
from solar_monitor.pvs import (
    build_supported,
    group_devices,
    livedata_time,
    mask_serial,
    meter_role,
    normalize_vars,
    parse_build,
    parse_msmt,
    password_from_serial,
    serial_matches,
    split_host,
    to_float,
)


class PasswordTests(unittest.TestCase):
    def test_last_five_characters_of_full_serial(self):
        self.assertEqual(password_from_serial("ZT000000000000T0001"), "T0001")

    def test_accepts_just_the_last_five(self):
        self.assertEqual(password_from_serial("Z9999"), "Z9999")

    def test_uppercases_and_strips(self):
        self.assertEqual(password_from_serial("  zt01234z9999 "), "Z9999")

    def test_rejects_too_short(self):
        with self.assertRaises(ValueError):
            password_from_serial("Z999")


class BuildTests(unittest.TestCase):
    def test_pvs6_sw_rev(self):
        self.assertEqual(parse_build("2025.09.04.61845"), 61845)

    def test_unknown(self):
        self.assertIsNone(parse_build(""))
        self.assertIsNone(parse_build(None))
        self.assertIsNone(parse_build("TBD"))

    def test_minimum_builds(self):
        self.assertFalse(build_supported("PVS6", 61839))
        self.assertTrue(build_supported("PVS6", 61840))
        self.assertTrue(build_supported("PVS6 ", 61846))
        self.assertIsNot(build_supported("PVS5", 5412), True)
        self.assertIsNone(build_supported("PVS7", 1))
        self.assertIsNone(build_supported("PVS6", None))


class ValueTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(to_float("59.980000"), 59.98)
        self.assertEqual(to_float("-1.44736"), -1.44736)
        self.assertEqual(to_float(3), 3.0)

    def test_missing_values_are_none(self):
        for value in ("nan", "NaN", "", "null", None, "garbage", float("nan")):
            self.assertIsNone(to_float(value), value)


class TimeTests(unittest.TestCase):
    def test_msmt_timestamp(self):
        self.assertEqual(parse_msmt("2000-01-01T00:01:00Z"), 946684860)
        self.assertIsNone(parse_msmt("1999-12-31T23:59:59Z"))
        self.assertIsNone(parse_msmt("0001-01-01T00:00:00Z"))
        self.assertEqual(parse_msmt(" 2026-11-12T09:45:00Z "), 1794476700)
        self.assertIsNone(parse_msmt("garbage"))
        self.assertIsNone(parse_msmt(None))

    def test_msmt_timestamp_variants_a_firmware_update_might_send(self):
        for value in (
            "2026-11-12T09:45:00.000Z",
            "2026-11-12T09:45:00+00:00",
            "2026-11-12T01:45:00-08:00",
            "2026-11-12T09:45:00",
        ):
            with self.subTest(value=value):
                self.assertEqual(parse_msmt(value), 1794476700)

    def test_livedata_time_in_seconds_or_milliseconds(self):
        self.assertEqual(livedata_time("1794476700"), 1794476700)
        self.assertEqual(livedata_time("1794476700000"), 1794476700)
        self.assertIsNone(livedata_time("nan"))
        self.assertIsNone(livedata_time(None))


class NormalizeTests(unittest.TestCase):
    def test_list_format(self):
        payload = {"values": [{"name": "/sys/info/model", "value": "PVS6"}], "count": 1}
        self.assertEqual(normalize_vars(payload), {"/sys/info/model": "PVS6"})

    def test_object_format(self):
        payload = {"/sys/livedata/pv_p": "0.015622", "/sys/livedata/soc": "nan"}
        self.assertEqual(normalize_vars(payload), payload)

    def test_non_string_values_become_text(self):
        self.assertEqual(normalize_vars({"/a": 1.5, "/b": None}), {"/a": "1.5", "/b": ""})

    def test_error_body_is_not_values(self):
        self.assertEqual(normalize_vars({"status": 400, "description": "Bad request"}), {})

    def test_rejects_non_dict(self):
        with self.assertRaises(ValueError):
            normalize_vars(["not", "a", "dict"])


class DeviceGroupingTests(unittest.TestCase):
    def setUp(self):
        self.values = json.loads((FIXTURES / "pvs6.json").read_text(encoding="utf-8"))

    def test_inverters_grouped_by_index(self):
        inverters = group_devices(self.values, "inverter")
        self.assertEqual([i["sn"] for i in inverters], ["E00000000000001", "E00000000000002"])
        self.assertEqual(inverters[0]["p3phsumKw"], "0.381520")
        self.assertEqual(inverters[1]["ltea3phsumKwh"], "5461.535645")

    def test_sorted_by_serial_not_by_index(self):
        values = {
            "/sys/devices/inverter/2/sn": "E3",
            "/sys/devices/inverter/10/sn": "E1",
            "/sys/devices/inverter/0/sn": "E2",
            "/sys/devices/inverter/0/p3phsumKw": "0.1",
        }
        inverters = group_devices(values, "inverter")
        self.assertEqual([i["sn"] for i in inverters], ["E1", "E2", "E3"])
        self.assertEqual(inverters[1]["p3phsumKw"], "0.1")

    def test_meter_roles(self):
        meters = group_devices(self.values, "meter")
        self.assertEqual(sorted(meter_role(m) for m in meters), ["consumption", "production"])

    def test_a_meter_that_is_neither_has_no_role(self):
        self.assertEqual(meter_role({"prodMdlNm": "PVS6M0400", "sn": "1"}), "unknown")
        self.assertEqual(meter_role({}), "unknown")

    def test_ignores_other_kinds_and_names(self):
        self.assertEqual(group_devices(self.values, "ess"), [])
        for name in ("sn", "/sys/devices/meter/sn", "/sys/devices/meter/0/a/sn", "/sys/devices/meters/0/sn"):
            with self.subTest(name=name):
                self.assertEqual(group_devices({name: "x"}, "meter"), [])


class SerialMatchTests(unittest.TestCase):
    def test_full_and_suffix_matches(self):
        self.assertTrue(serial_matches("ZT01234567890Z9999", "ZT01234567890Z9999"))
        self.assertTrue(serial_matches("ZT01234567890Z9999", "z9999"))

    def test_mismatch(self):
        self.assertFalse(serial_matches("ZT000000000000T0001", "Z9999"))
        self.assertFalse(serial_matches("", "Z9999"))

    def test_short_suffix_never_matches(self):
        self.assertFalse(serial_matches("ZT000000000000T0001", "0001"))
        self.assertFalse(serial_matches("ZT000000000000T0001", "1"))

    def test_no_expected_serial_accepts_any(self):
        self.assertTrue(serial_matches("ZT000000000000T0001", None))


class MaskSerialTests(unittest.TestCase):
    def test_hides_the_password_characters(self):
        self.assertEqual(mask_serial("ZT000000000000T0001"), "ZT000000000000*****")

    def test_a_serial_that_is_only_the_password_is_fully_hidden(self):
        self.assertEqual(mask_serial("T0001"), "*****")
        self.assertEqual(mask_serial("T01"), "*****")


class HostParsingTests(unittest.TestCase):
    def test_plain_and_with_port(self):
        self.assertEqual(split_host("192.168.1.50"), ("192.168.1.50", 443))
        self.assertEqual(split_host(" 192.168.1.50:8443 "), ("192.168.1.50", 8443))

    def test_url_forms(self):
        self.assertEqual(split_host("https://192.168.1.50/"), ("192.168.1.50", 443))
        self.assertEqual(split_host("https://192.168.1.50:8443/vars"), ("192.168.1.50", 8443))

    def test_ipv6(self):
        self.assertEqual(split_host("[fe80::1]:8443"), ("fe80::1", 8443))
        self.assertEqual(split_host("fe80::1"), ("fe80::1", 443))

    def test_invalid(self):
        for value in ("", "h:", "h:abc", "h:70000", "[fe80::1", "[fe80::1]8443", "192.168.1..50"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "invalid (address|port)"):
                split_host(value)

    def test_whitespace_or_control_characters_are_invalid(self):
        for value in (
            "192.168.1.50\t# the PVS",
            "192.168.1.50 # the PVS",
            "192.168.\x0b1.50",
            "pvs\x00.local",
        ):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "invalid address"):
                split_host(value)


if __name__ == "__main__":
    unittest.main()
