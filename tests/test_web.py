"""Dashboard server routes, served from a small simulated database at a fixed time."""

import ast
import json
import re
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import urljoin

from solar_monitor import billing, web
from solar_monitor.dev import simulate
from tests.helpers import LA, local_ts

NOW = local_ts(2026, 11, 20, 12, 7)
HISTORY_RANGES = ("day", "week", "month", "year", "lifetime")
PACKAGE = "solar_monitor"
PACKAGE_DIR = Path(web.__file__).resolve().parent
NETWORK_MODULES = {"http.client", "ssl", "socket"}
PVS_CLIENT_NAMES = {"PVSClient", "HTTPSConnection", "check_allowed_request"}
PVS_ALLOWED_IMPORTS = {"to_float", "meter_role", "parse_msmt", "livedata_time"}
JS_IMPORT = re.compile(r"""\b(?:from|import)\s*\(?\s*["'](\.\.?/[^"']+)["']""")


def start_server(db: Path, add_cleanup, **kwargs) -> str:
    """Serve ``db`` on a free local port until cleanup; returns the base URL."""
    server = web.make_server(db, LA, "127.0.0.1", 0, "Test Home", **kwargs)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    add_cleanup(server.server_close)
    add_cleanup(server.shutdown)
    return f"http://127.0.0.1:{server.server_address[1]}"


def get(base: str, path: str):
    """GET ``path`` and return ``(status, headers, body)``, also for error statuses."""
    try:
        with urllib.request.urlopen(base + path, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, error.read()


def setUpModule():
    """Start a demo server (with a household) and an empty one, shared by every test here."""
    global DEMO, EMPTY
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    demo, empty = Path(tmp.name) / "demo.db", Path(tmp.name) / "empty.db"
    simulate.generate(demo, days=12, tz_name="America/Los_Angeles", end_ts=NOW)
    household = billing.Household(true_up_month="2027-01")
    DEMO = start_server(demo, unittest.addModuleCleanup, clock=lambda: NOW + 60, household=household)
    EMPTY = start_server(empty, unittest.addModuleCleanup, clock=lambda: NOW + 60)


class WebTests(unittest.TestCase):
    def get(self, path):
        return get(DEMO, path)

    def get_json(self, path):
        status, _, body = self.get(path)
        return status, json.loads(body)

    def first_panel(self):
        return self.get_json("/api/panels")[1]["panels"][0]["sn"]

    def test_index_and_static_files(self):
        for path in ("/", "/index.html"):
            status, headers, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("text/html", headers["Content-Type"], path)
            self.assertIn(b"/static/app.js", body, path)
        self.assertEqual(self.get("/static/icon.svg")[0], 200)

    def test_every_asset_the_page_loads_is_served(self):
        html = self.get("/")[2].decode()
        pending = re.findall(r"""(?:src|href)=["'](/static/[^"']+)["']""", html)
        self.assertIn("/static/app.js", pending)
        self.assertIn("/static/style.css", pending)
        seen = set()
        while pending:
            url = pending.pop()
            if url in seen:
                continue
            seen.add(url)
            status, headers, body = self.get(url)
            self.assertEqual(status, 200, url)
            if url.endswith(".js"):
                self.assertIn("javascript", headers["Content-Type"], url)
                pending += [urljoin(url, target) for target in JS_IMPORT.findall(body.decode())]
            elif url.endswith(".css"):
                self.assertIn("text/css", headers["Content-Type"], url)

    def test_static_files_are_revalidated_and_api_answers_are_never_cached(self):
        for path in ("/", "/static/app.js", "/static/style.css"):
            self.assertEqual(self.get(path)[1]["Cache-Control"], "no-cache", path)
        for path in ("/api/now", "/api/history", "/api/panels", "/api/nothing"):
            self.assertEqual(self.get(path)[1]["Cache-Control"], "no-store", path)

    def test_static_path_traversal_is_blocked(self):
        for path in ("/static/../web.py", "/static/%2e%2e/web.py", "/static/../../config.toml"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_now(self):
        status, data = self.get_json("/api/now")
        self.assertEqual(status, 200)
        self.assertEqual(data["site_name"], "Test Home")
        self.assertTrue(data["has_consumption"])
        self.assertIsNotNone(data["today"])

    def test_history_ranges(self):
        for range_kind in HISTORY_RANGES:
            status, data = self.get_json(f"/api/history?range={range_kind}")
            self.assertEqual(status, 200, range_kind)
            self.assertEqual(data["range"], range_kind)
            self.assertTrue(data["buckets"])

    def test_history_shows_the_simulated_outage_as_estimated(self):
        status, data = self.get_json("/api/history?range=month")
        self.assertEqual(status, 200)
        self.assertTrue(data["totals"]["estimated"])

    def test_history_validation(self):
        self.assertEqual(self.get("/api/history?range=decade")[0], 400)
        self.assertEqual(self.get("/api/history?range=day&date=not-a-date")[0], 400)

    def test_future_dates_are_clamped_to_today(self):
        status, data = self.get_json("/api/history?range=day&date=2999-01-01")
        self.assertEqual(status, 200)
        self.assertEqual(data["anchor"], "2026-11-20")
        self.assertIsNone(data["next"])

    def test_panels_and_detail(self):
        status, data = self.get_json("/api/panels")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["panels"]), simulate.PANEL_COUNT)
        sn = data["panels"][0]["sn"]
        status, detail = self.get_json(f"/api/panels/{sn}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["sn"], sn)
        self.assertEqual(self.get("/api/panels/nope")[0], 404)

    def test_write_methods_are_not_supported(self):
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            for path in ("/", "/api/now", "/api/panels", "/api/history"):
                request = urllib.request.Request(DEMO + path, data=b"x=1", method=method)
                with (
                    self.subTest(method=method, path=path),
                    self.assertRaises(urllib.error.HTTPError) as caught,
                ):
                    urllib.request.urlopen(request, timeout=10)
                caught.exception.close()
                self.assertEqual(caught.exception.code, 501)

    def test_dashboard_opens_the_database_read_only(self):
        paths = ("/api/now", "/api/history?range=week", "/api/panels", f"/api/panels/{self.first_panel()}")
        with mock.patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
            for path in paths:
                self.assertEqual(self.get(path)[0], 200, path)
        self.assertGreaterEqual(connect.call_count, len(paths))
        for call in connect.call_args_list:
            self.assertIs(call.kwargs.get("uri"), True, call)
            self.assertTrue(call.args[0].endswith("?mode=ro"), call)
        conn = sqlite3.connect(connect.call_args.args[0], uri=True)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM polls")
        finally:
            conn.close()

    def test_api_error_is_a_json_500(self):
        with (
            mock.patch("solar_monitor.api.now", side_effect=RuntimeError("boom")),
            self.assertLogs("solar_monitor.web", "ERROR"),
        ):
            status, headers, body = self.get("/api/now")
        self.assertEqual(status, 500)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(body), {"error": "internal error"})

    def test_unknown_routes(self):
        self.assertEqual(self.get("/api/nothing")[0], 404)
        self.assertEqual(self.get("/nothing")[0], 404)

    def test_out_of_range_dates_are_rejected(self):
        self.assertEqual(self.get("/api/history?range=day&date=0001-01-01")[0], 400)
        self.assertEqual(self.get("/api/history?range=month&date=0001-01-15")[0], 400)

    def test_null_byte_in_static_path(self):
        self.assertEqual(self.get("/static/app.js%00.png")[0], 404)


class JsonContractTests(unittest.TestCase):
    """The exact keys the dashboard reads. A change here is a change the frontend must follow."""

    def get_json(self, path, base=None):
        status, _, body = get(base or DEMO, path)
        self.assertEqual(status, 200, path)
        return json.loads(body)

    def assertKeys(self, payload, expected):
        self.assertEqual(set(payload), expected)

    def test_now(self):
        data = self.get_json("/api/now")
        self.assertKeys(
            data,
            {
                "state",
                "message",
                "site_name",
                "now",
                "last_update",
                "solar_kw",
                "home_kw",
                "grid_kw",
                "grid_direction",
                "has_consumption",
                "today",
                "lifetime_production",
                "money",
            },
        )
        self.assertKeys(data["today"], {"production", "consumption", "net", "estimated", "energy_mix"})
        money = data["money"]
        self.assertKeys(
            money,
            {
                "currency",
                "estimated",
                "defaults_used",
                "note",
                "rates_as_of",
                "rates_stale",
                "bought_today",
                "earned_today",
                "baseline_credit_today",
                "fixed_today",
                "net_cost_today",
                "without_solar_today",
                "saved_today",
                "price_now",
                "periods_today",
                "true_up",
            },
        )
        self.assertKeys(money["price_now"], {"period", "label", "rate", "until"})
        self.assertTrue(money["periods_today"])
        for period in money["periods_today"]:
            self.assertKeys(period, {"period", "label", "start", "end"})
        self.assertKeys(
            money["true_up"],
            {
                "month",
                "since",
                "period_start",
                "balance",
                "partial",
                "missing_from",
                "estimated_due",
                "due_before_surplus",
                "net_after_surplus",
                "surplus_payment",
                "surplus_rate_estimated",
                "credit_may_expire",
            },
        )

    def test_history(self):
        for range_kind in HISTORY_RANGES:
            with self.subTest(range=range_kind):
                data = self.get_json(f"/api/history?range={range_kind}")
                self.assertKeys(
                    data,
                    {
                        "range",
                        "anchor",
                        "title",
                        "prev",
                        "next",
                        "has_consumption",
                        "buckets",
                        "totals",
                        "scale",
                    },
                )
                self.assertKeys(data["scale"], {"max_kwh", "max_usd", "min_usd"})
                self.assertTrue(data["buckets"])
                for bucket in data["buckets"]:
                    self.assertKeys(
                        bucket,
                        {
                            "label",
                            "start",
                            "end",
                            "has_data",
                            "production",
                            "consumption",
                            "net",
                            "estimated",
                            "bought",
                            "solar_credit",
                            "net_cost",
                            "without_solar",
                            "savings",
                        },
                    )
                self.assertKeys(
                    data["totals"],
                    {
                        "production",
                        "consumption",
                        "net",
                        "estimated",
                        "energy_mix",
                        "bought",
                        "solar_credit",
                        "baseline_credit",
                        "fixed",
                        "net_cost",
                        "total_cost",
                        "without_solar",
                        "savings",
                    },
                )

    def test_panels(self):
        data = self.get_json("/api/panels")
        self.assertKeys(
            data,
            {
                "state",
                "updated",
                "last_site_update",
                "total_power_w",
                "today_kwh",
                "today_estimated",
                "counts",
                "panels",
                "scale",
            },
        )
        self.assertKeys(data["counts"], {"green", "grey", "orange", "red", "resting", "unknown", "waking"})
        self.assertKeys(data["scale"], {"power_w_max", "today_kwh_max"})
        self.assertTrue(data["panels"])
        for panel in data["panels"]:
            self.assertKeys(
                panel,
                {
                    "number",
                    "sn",
                    "model",
                    "status",
                    "status_text",
                    "power_w",
                    "today_kwh",
                    "today_estimated",
                    "lifetime_kwh",
                    "temp_c",
                    "last_report",
                },
            )

    def test_panels_while_waiting_for_the_first_reading(self):
        data = self.get_json("/api/panels", EMPTY)
        self.assertKeys(
            data,
            {
                "state",
                "updated",
                "last_site_update",
                "total_power_w",
                "today_kwh",
                "counts",
                "panels",
                "scale",
            },
        )
        self.assertEqual(data["counts"], {})
        self.assertEqual(data["panels"], [])
        self.assertKeys(data["scale"], {"power_w_max", "today_kwh_max"})

    def test_panel_detail(self):
        sn = self.get_json("/api/panels")["panels"][0]["sn"]
        data = self.get_json(f"/api/panels/{sn}")
        self.assertKeys(
            data,
            {
                "sn",
                "model",
                "first_seen",
                "last_report",
                "peak_w_today",
                "seven_day_average_kwh",
                "daily",
                "today_curve",
                "details",
                "scale",
            },
        )
        self.assertKeys(data["scale"], {"daily_kwh_max", "power_w_max"})
        self.assertKeys(
            data["details"], {"ac_volts", "dc_amps", "dc_volts", "frequency_hz", "lifetime_kwh", "temp_c"}
        )
        self.assertTrue(data["daily"])
        for day in data["daily"]:
            self.assertKeys(day, {"date", "label", "kwh", "estimated"})
        self.assertTrue(data["today_curve"])
        for point in data["today_curve"]:
            self.assertKeys(point, {"t", "w"})


def module_file(name: str) -> Path | None:
    """The source file of package module ``name``, or None if it is not a module of the package."""
    path = PACKAGE_DIR.joinpath(*name.split(".")[1:])
    for candidate in (path / "__init__.py", path.with_suffix(".py")):
        if candidate.is_file():
            return candidate
    return None


def package_imports(name: str, tree: ast.Module) -> list[tuple[str, set[str] | None]]:
    """Every package module that ``name`` imports, with the names taken from it (None: the module itself)."""
    package = name if module_file(name).name == "__init__.py" else name.rpartition(".")[0]
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, None) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module
            if node.level:
                base = package
                for _ in range(node.level - 1):
                    base = base.rpartition(".")[0]
                base = f"{base}.{node.module}" if node.module else base
            found.append((base, {alias.name for alias in node.names}))
            found += [(f"{base}.{alias.name}", None) for alias in node.names]
    return [(module, names) for module, names in found if module.startswith(PACKAGE) and module_file(module)]


class HistoryQueryTests(unittest.TestCase):
    TODAY = date(2026, 11, 20)

    def test_defaults_and_clamping(self):
        cases = (
            ({}, ("day", self.TODAY)),
            ({"range": ["year"]}, ("year", self.TODAY)),
            ({"range": ["week"], "date": ["2026-06-01"]}, ("week", date(2026, 6, 1))),
            ({"date": ["2030-01-01"]}, ("day", self.TODAY)),
            ({"date": ["2000-01-01"]}, ("day", date(2000, 1, 1))),
        )
        for query, expected in cases:
            with self.subTest(query=query):
                self.assertEqual(web.parse_history_query(query, self.TODAY), expected)

    def test_invalid_queries_explain_what_is_wrong(self):
        cases = (
            ({"date": ["x"]}, "date must be YYYY-MM-DD"),
            ({"range": ["decade"], "date": ["x"]}, "date must be YYYY-MM-DD"),
            ({"range": ["decade"]}, "range must be one of day, week, month, year, lifetime"),
            ({"date": ["1999-12-31"]}, "date must be on or after 2000-01-01"),
        )
        for query, message in cases:
            with self.subTest(query=query), self.assertRaises(ValueError) as caught:
                web.parse_history_query(query, self.TODAY)
            self.assertEqual(str(caught.exception), message)


class IsolationTests(unittest.TestCase):
    """The dashboard process must have no way to reach the PVS, whatever the logger next to it does."""

    def dashboard_modules(self) -> dict[str, ast.Module]:
        """The source of every package module the dashboard server loads, stopping at ``pvs``."""
        modules, pending = {}, [f"{PACKAGE}.web"]
        while pending:
            name = pending.pop()
            if name in modules:
                continue
            modules[name] = ast.parse(module_file(name).read_text(), filename=name)
            for target, names in package_imports(name, modules[name]):
                if target == f"{PACKAGE}.pvs":
                    self.assertIsNotNone(names, f"{name} imports the whole pvs module")
                    self.assertLessEqual(names, PVS_ALLOWED_IMPORTS, f"{name} imports from pvs")
                else:
                    pending.append(target)
        return modules

    def test_the_closure_covers_every_dashboard_module(self):
        modules = self.dashboard_modules()
        for name in ("web", "api", "billing", "energy", "store"):
            self.assertIn(f"{PACKAGE}.{name}", modules)
        self.assertNotIn(f"{PACKAGE}.pvs", modules)

    def test_dashboard_code_cannot_reach_the_pvs(self):
        for name, tree in self.dashboard_modules().items():
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported = {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    imported = {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
                else:
                    imported = set()
                self.assertFalse(imported & NETWORK_MODULES, f"{name} imports {imported & NETWORK_MODULES}")
                if isinstance(node, ast.alias):
                    used = {node.name.rpartition(".")[2], node.asname}
                elif isinstance(node, ast.Name):
                    used = {node.id}
                elif isinstance(node, ast.Attribute):
                    used = {node.attr}
                else:
                    used = set()
                self.assertFalse(used & PVS_CLIENT_NAMES, f"{name} uses {used & PVS_CLIENT_NAMES}")


if __name__ == "__main__":
    unittest.main()
