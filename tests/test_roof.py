"""The roof drawing: which layouts are valid, how they are kept, and its two routes."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from solar_monitor import api, roof, store
from solar_monitor.config import PROJECT_ROOT
from solar_monitor.dev import simulate
from tests.helpers import LA, local_ts, private_to_this_user
from tests.test_web import LOGIN, get, request, sign_in, start_server

NOTHING = {"layout": None}
JSON = {"Content-Type": "application/json"}


def section(cells=(), **changes) -> dict:
    made = {"name": "Garage", "faces": 180, "tilt": 20, "panels": "portrait", "x": 0.0, "y": 0.0}
    return {**made, "cells": cells, **changes}


def cells(count: int, first: int = 0) -> list[dict]:
    return [{"sn": f"E{first + i:05d}", "row": i // 8, "col": i % 8 + 0.5} for i in range(count)]


def body(*sections, **more) -> bytes:
    return json.dumps({"layout": {"sections": list(sections), **more}}).encode()


class CheckTests(unittest.TestCase):
    def assertValid(self, text: bytes):
        self.assertIs(roof.check(text), json.loads(text)["layout"] is not None, text)

    def assertInvalid(self, text: bytes):
        with self.assertRaisesRegex(ValueError, "not a valid roof layout", msg=text):
            roof.check(text)

    def test_every_value_at_its_limits(self):
        self.assertValid(b'{"layout": null}')
        self.assertValid(body())
        self.assertValid(body(section()))
        for change in (
            *({"faces": faces} for faces in (0, 359, 22.5)),
            *({"tilt": tilt} for tilt in (0, 60, 18.4)),
            *({"x": place, "y": -place} for place in (-100, 100, 0.125, 1e-7)),
            *({"name": name} for name in ("x", "x" * 40, "\u2600" * 40, "\U0001f3e0" * 40)),
            {"panels": "landscape"},
            {"cells": [{"sn": "a-Z0" * 8, "row": 63, "col": 62.5}, {"sn": "A", "row": 0, "col": 0}]},
        ):
            self.assertValid(body(section(**change)))
        self.assertValid(body(*(section(cells(8, 8 * i)) for i in range(8)), *(section() for _ in range(4))))

    def test_values_beyond_their_limits(self):
        for change in (
            *({"faces": faces} for faces in (-1, 359.5, 360, "180", None, True)),
            *({"tilt": tilt} for tilt in (-0.1, 61, None)),
            *({"panels": panels} for panels in ("Portrait", "", None, ["portrait"])),
            *({place: value} for place in "xy" for value in (100.1, -101, float("inf"), float("nan"), "0")),
            *({"name": name} for name in ("", "x" * 41, 7, None)),
            *({"cells": value} for value in ({}, None, [[]], [None])),
        ):
            self.assertInvalid(body(section(**change)))
        good = {"sn": "A", "row": 0, "col": 0}
        for change in (
            *({"sn": sn} for sn in ("", "x" * 33, "a b", "a_b", "\u00e9", "\u0661", "A\n", 1234)),
            *(
                {place: value}
                for place in ("row", "col")
                for value in (-0.5, 0.25, 63.5, 64, "1", True, None)
            ),
        ):
            self.assertInvalid(body(section([{**good, **change}])))

    def test_too_many_sections_or_panels_or_a_panel_twice(self):
        self.assertInvalid(body(*(section() for _ in range(13))))
        self.assertInvalid(body(section(cells(65))))
        self.assertInvalid(body(section(cells(33)), section(cells(32, 33))))
        self.assertInvalid(body(section(cells(2)), section(cells(1, 1))))

    def test_the_order_of_the_panel_numbers_is_a_list_of_different_serials(self):
        for numbers in ([], ["A"], [f"E{i}" for i in range(64)]):
            self.assertValid(body(section(cells(2)), numbers=numbers))
        for numbers in (None, {}, "A", [1], [None], [""], ["a b"], ["A", "A"], [f"E{i}" for i in range(65)]):
            self.assertInvalid(body(numbers=numbers))

    def test_missing_unknown_and_repeated_members(self):
        whole = section(cells(1))
        for name in whole:
            self.assertInvalid(body({key: value for key, value in whole.items() if key != name}))
        self.assertInvalid(body(section(color="red")))
        self.assertInvalid(body(section([{"sn": "A", "row": 0, "col": 0, "z": 0}])))
        self.assertInvalid(b'{"layout": {"sections": []}, "more": 1}')
        self.assertInvalid(b'{"layout": {"sections": [], "more": 1}}')
        self.assertInvalid(b'{"layout": null, "layout": null}')

    def test_text_that_is_not_such_an_object(self):
        for text in (
            b"",
            b"null",
            b"[]",
            b"{}",
            b"x=1",
            b'{"layout": 1}',
            b'{"layout": []}',
            b'{"layout": {}}',
        ):
            self.assertInvalid(text)
        self.assertInvalid(body(section()) + b"x")
        self.assertInvalid(body(section(name="\u00e9")).replace(b"\\u00e9", b"\xe9"))
        self.assertInvalid(b"\xef\xbb\xbf" + body())
        self.assertInvalid(b"[" * roof.MAX_BYTES)
        self.assertInvalid(b'{"layout": ' + b"9" * 5000 + b"}")

    def test_fractions_count_as_they_are_written(self):
        text = body(section(cells(1), x=77))
        for number in (
            b"100",
            b"100.000",
            b"1e2",
            b"1000E-1",
            b"0.1e+3",
            b"-1.0e2",
            b"-0",
            b"0.00000000000000000001",
            b"1e-999999999",
            b"0E+999999999",
        ):
            self.assertValid(text.replace(b"77", number))
        for number in (
            b"100.00000000000000000001",
            b"1e999999999",
            b"-1e3",
            b"1e99999999999999999999",
            b"1e-1000000000",
            b"0E+0000000001",
            b"01",
            b".5",
        ):
            self.assertInvalid(text.replace(b"77", number))
        self.assertInvalid(text.replace(b'"col": 0.5', b'"col": 0.5000000000000000000000000000000001'))


class FileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.folder / "roof.json"

    def test_a_layout_is_kept_word_for_word_and_private(self):
        self.assertEqual(roof.load(self.file), roof.NO_LAYOUT)
        text = body(section(cells(3)))
        self.assertEqual(roof.save(self.file, text), text)
        self.assertEqual((self.file.read_bytes(), roof.load(self.file)), (text, text))
        self.assertTrue(private_to_this_user(self.file))
        self.assertEqual([path.name for path in self.folder.iterdir()], ["roof.json"])

    def test_the_panel_numbers_that_somebody_chose(self):
        self.assertEqual(roof.numbers(self.file), [])
        for layout, numbers in (
            (body(), []),
            (body(numbers=["B", "A"]), ["B", "A"]),
            (b'{"layout": null}', []),
        ):
            roof.save(self.file, layout)
            self.assertEqual(roof.numbers(self.file), numbers)

    def test_null_removes_it(self):
        roof.save(self.file, body())
        for _ in range(2):
            self.assertEqual(roof.save(self.file, b'{"layout":null}'), roof.NO_LAYOUT)
            self.assertFalse(self.file.exists())

    def test_an_invalid_layout_or_a_full_disk_leaves_the_saved_one(self):
        text = body(section())
        roof.save(self.file, text)
        with self.assertRaises(ValueError):
            roof.save(self.file, b"{}")
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            roof.save(self.file, body())
        self.assertEqual(roof.load(self.file), text)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["roof.json"])

    def test_a_damaged_file_is_no_layout_and_is_logged(self):
        for damaged in (b"", body(section())[:-9], b"\xff\x00"):
            self.file.write_bytes(damaged)
            with self.assertLogs("solar_monitor.roof", "WARNING") as logs:
                self.assertEqual(roof.load(self.file), roof.NO_LAYOUT)
            self.assertIn("roof.json", logs.output[0])

    def test_the_demo_and_the_practice_pvs_never_touch_the_real_drawing(self):
        names = {name: roof.file_for(self.folder / name).name for name in ("solar.db", "demo.db", "mock.db")}
        self.assertEqual(
            names, {"solar.db": "roof.json", "demo.db": "demo.roof.json", "mock.db": "mock.roof.json"}
        )

    def test_the_demo_draws_every_one_of_its_panels(self):
        db = self.folder / "demo.db"
        now = local_ts(2026, 11, 20, 12, 7)
        simulate.generate(db, days=5, tz_name=str(LA), end_ts=now)
        simulate.draw_roof(db)
        sections = json.loads(roof.load(roof.file_for(db)))["layout"]["sections"]
        conn = store.connect(db)
        self.addCleanup(conn.close)
        panels = {panel["sn"] for panel in api.panels(conn, LA, now)["panels"]}
        self.assertEqual({cell["sn"] for part in sections for cell in part["cells"]}, panels)
        for part in sections:
            places = {(cell["row"], cell["col"]) for cell in part["cells"]}
            self.assertEqual(len(places), len(part["cells"]), part["name"])

    def test_git_ignores_the_folder_it_is_in(self):
        self.assertIn("data/", (PROJECT_ROOT / ".gitignore").read_text().split())


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = self.serve()

    def serve(self, **kwargs) -> str:
        return start_server(self.folder / "solar.db", self.addCleanup, **kwargs)

    def post(self, text: bytes, headers=JSON, base=None) -> tuple[int, dict]:
        status, received, answer = request(base or self.base, "POST", "/api/roof", text, headers)
        self.assertEqual(received["Content-Type"], "application/json")
        self.assertEqual(received["Cache-Control"], "no-store")
        return status, json.loads(answer)

    def saved(self, base=None) -> dict:
        status, _, answer = get(base or self.base, "/api/roof")
        self.assertEqual(status, 200)
        return json.loads(answer)

    def test_a_layout_is_saved_replaced_and_removed(self):
        self.assertEqual(self.saved(), NOTHING)
        for text in (body(section(cells(48))), body(section(name="Haus \u2600"))):
            self.assertEqual(self.post(text), (200, json.loads(text)))
            self.assertEqual(self.saved(), json.loads(text))
            self.assertEqual(self.saved(self.serve()), json.loads(text), "after a restart")
        self.assertEqual(self.post(b'{"layout": null}'), (200, NOTHING))
        self.assertEqual(self.saved(), NOTHING)
        self.assertFalse((self.folder / "roof.json").exists())

    def test_refused_bodies_change_nothing(self):
        text = body(section(cells(4)))
        self.post(text)
        too_long = body() + b" " * roof.MAX_BYTES
        self.assertEqual(self.post(b"{}"), (400, {"error": "that is not a valid roof layout"}))
        self.assertEqual(self.post(too_long)[0], 413)
        for kind in ("application/x-www-form-urlencoded", "text/plain", "application/jsonx", ""):
            self.assertEqual(self.post(body(), {"Content-Type": kind})[0], 415, kind)
        self.assertEqual(self.post(body(), {})[0], 415)
        self.assertEqual(self.post(body(), {**JSON, "Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post(body(), {**JSON, "Host": "attacker.example"})[0], 421)
        self.assertEqual(self.saved(), json.loads(text))

    def test_the_longest_body_and_a_content_type_with_a_character_set(self):
        text = body().ljust(roof.MAX_BYTES)
        self.assertEqual(self.post(text, {"Content-Type": "Application/JSON; charset=utf-8"})[0], 200)

    def test_with_sign_in_on_only_a_signed_in_browser_can_see_or_change_it(self):
        base = self.serve(login=LOGIN)
        self.assertEqual(get(base, "/api/roof")[0], 401)
        self.assertEqual(self.post(body(), base=base)[0], 401)
        self.assertEqual(self.saved(), NOTHING)
        cookie = sign_in(base)
        self.assertEqual(self.post(body(), {**JSON, "Cookie": cookie}, base)[0], 200)
        self.assertEqual(get(base, "/api/roof", headers={"Cookie": cookie})[0], 200)

    def test_nothing_else_in_the_folder_changes(self):
        before = {path.name: path.read_bytes() for path in self.folder.iterdir()}
        self.post(body(section(cells(4))))
        self.saved()
        after = {path.name: path.read_bytes() for path in self.folder.iterdir()}
        self.assertEqual(set(after) - set(before), {"roof.json"})
        self.assertEqual({name: after[name] for name in before}, before)


if __name__ == "__main__":
    unittest.main()
