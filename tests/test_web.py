"""Dashboard server routes, served from a small simulated database at a fixed time."""

import ast
import io
import json
import re
import socket
import sqlite3
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import urljoin, urlsplit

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


def get(base: str, path: str, method: str = "GET", headers: dict[str, str] | None = None):
    """Request ``path`` and return ``(status, headers, body)``, also for error statuses."""
    request = urllib.request.Request(base + path, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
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
    seed = {
        "period_end": date(2026, 10, 31),
        "ytd_nem_before_taxes": -150.0,
        "ytd_nbc": 20.0,
        "ytd_net_kwh": -800.0,
    }
    household = billing.Household(true_up_month="2027-01", seed=seed)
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
        for path in (
            "/static/../web.py",
            "/static/%2e%2e/web.py",
            "/static/../../config.toml",
            "/static/app.js%00.png",
        ):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_now(self):
        status, data = self.get_json("/api/now")
        self.assertEqual(status, 200)
        self.assertEqual(data["site_name"], "Test Home")
        self.assertTrue(data["has_consumption"])
        self.assertIsNotNone(data["today"])

    def test_history_shows_the_simulated_outage_as_estimated(self):
        status, data = self.get_json("/api/history?range=month")
        self.assertEqual(status, 200)
        self.assertTrue(any(bucket["estimated"] for bucket in data["buckets"]))

    def test_invalid_history_queries_are_a_json_400(self):
        for query in ("range=decade", "range=day&date=not-a-date", "range=month&date=0001-01-15"):
            status, data = self.get_json(f"/api/history?{query}")
            self.assertEqual(status, 400, query)
            self.assertIn("error", data, query)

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

    def test_head_answers_like_get_without_a_body(self):
        for path in ("/", "/static/app.js", "/api/now", "/api/nothing"):
            get_status, get_headers, get_body = self.get(path)
            status, headers, body = get(DEMO, path, method="HEAD")
            self.assertEqual(status, get_status, path)
            self.assertEqual(body, b"", path)
            self.assertEqual(headers["Content-Type"], get_headers["Content-Type"], path)
            self.assertEqual(headers["Content-Length"], str(len(get_body)), path)

    def test_only_local_host_names_are_served(self):
        port = DEMO.rsplit(":", 1)[1]
        allowed = (
            "127.0.0.1",
            f"127.0.0.1:{port}",
            f"192.168.4.20:{port}",
            "[::1]",
            f"[fe80::1]:{port}",
            "localhost",
            f"LOCALHOST:{port}",
            "Family-Mac.local",
            f"family-mac.local:{port}",
            "family-mac.local.",
        )
        for host in allowed:
            for path in ("/", "/api/now"):
                self.assertEqual(get(DEMO, path, headers={"Host": host})[0], 200, (host, path))
        refused = (
            "attacker.example",
            f"attacker.example:{port}",
            "rebind.attacker.example.com",
            "local",
            "localhost.attacker.example",
            "127.0.0.1.attacker.example",
            "family-mac.local.attacker.example",
            "[not-an-ip]",
            "",
        )
        for host in refused:
            for path in ("/api/now", "/api/panels"):
                status, headers, body = get(DEMO, path, headers={"Host": host})
                self.assertEqual(status, 421, (host, path))
                self.assertEqual(headers["Content-Type"], "application/json", (host, path))
                self.assertEqual(json.loads(body), {"error": "misdirected request"}, (host, path))
            for path in ("/", "/static/app.js", "/nothing"):
                status, headers, body = get(DEMO, path, headers={"Host": host})
                self.assertEqual(status, 421, (host, path))
                self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8", (host, path))
                self.assertIn(b"logs/solar.log", body, (host, path))

    def test_a_refused_page_says_which_address_to_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = start_server(
                Path(tmp) / "solar.db", self.addCleanup, home_url="http://Family-Mac.local:8080"
            )
            status, _, body = get(base, "/", headers={"Host": "family-mac.lan"})
            head_status, head_headers, head_body = get(
                base, "/", method="HEAD", headers={"Host": "family-mac.lan"}
            )
        page = body.decode()
        self.assertEqual(status, 421)
        self.assertIn('<a href="http://Family-Mac.local:8080/">http://Family-Mac.local:8080</a>', page)
        self.assertIn("IP address", page)
        self.assertIn("logs/solar.log", page)
        self.assertEqual((head_status, head_body), (421, b""))
        self.assertEqual(head_headers["Content-Length"], str(len(body)))

    def test_a_request_without_a_host_header_is_served(self):
        with socket.create_connection((urlsplit(DEMO).hostname, urlsplit(DEMO).port), timeout=10) as client:
            client.sendall(b"GET /api/now HTTP/1.0\r\n\r\n")
            self.assertTrue(client.makefile("rb").readline().startswith(b"HTTP/1.0 200 "))

    def test_responses_carry_security_headers_and_hide_the_python_version(self):
        paths = ("/", "/static/app.js", "/api/now", "/api/nothing")
        responses = [self.get(path) for path in paths]
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(urllib.request.Request(DEMO + "/", data=b"x", method="POST"), timeout=10)
        caught.exception.close()
        responses.append((caught.exception.code, caught.exception.headers, b""))
        for path, (_, headers, _) in zip((*paths, "POST /"), responses, strict=True):
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff", path)
            self.assertEqual(headers["Referrer-Policy"], "no-referrer", path)
            self.assertEqual(headers["X-Frame-Options"], "DENY", path)
            policy = headers["Content-Security-Policy"]
            self.assertIn("default-src 'self'", policy, path)
            self.assertIn("frame-ancestors 'none'", policy, path)
            self.assertNotIn("script-src", policy, path)
            self.assertEqual(headers["Server"], "SolarMonitor", path)

    def test_every_response_names_the_dashboard_version(self):
        versions = {self.get(path)[1]["X-Dashboard-Version"] for path in ("/", "/static/app.js", "/api/now")}
        self.assertEqual(versions, {web.static_version()})

    def test_api_requests_are_answered_one_at_a_time_while_static_files_are_not_held_up(self):
        lock, running, peak = threading.Lock(), [0], [0]
        first_started, release = threading.Event(), threading.Event()
        real_now = web.api.now

        def slow_now(*args):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            first_started.set()
            release.wait(10)
            try:
                return real_now(*args)
            finally:
                with lock:
                    running[0] -= 1

        statuses = []
        with mock.patch("solar_monitor.api.now", side_effect=slow_now):
            threads = [
                threading.Thread(target=lambda: statuses.append(self.get("/api/now")[0])) for _ in range(4)
            ]
            for thread in threads:
                thread.start()
            self.assertTrue(first_started.wait(10))
            self.assertEqual(self.get("/static/app.js")[0], 200)
            release.set()
            for thread in threads:
                thread.join(10)
        self.assertEqual(statuses, [200] * 4)
        self.assertEqual(peak[0], 1)


class ConnectionTests(unittest.TestCase):
    """Clients that go quiet or vanish must not pin the server or fill its logs."""

    def connect(self) -> socket.socket:
        host, port = urlsplit(DEMO).hostname, urlsplit(DEMO).port
        client = socket.create_connection((host, port), timeout=10)
        self.addCleanup(client.close)
        return client

    def test_an_idle_connection_is_closed(self):
        self.assertIsNotNone(web.DashboardHandler.timeout)
        with mock.patch.object(web.DashboardHandler, "timeout", 0.3):
            client = self.connect()
            client.sendall(b"GET / HTTP/1.1\r\n")
            self.assertEqual(client.recv(1024), b"")

    def test_a_client_that_disconnects_mid_request_is_not_logged_as_an_error(self):
        finished = threading.Event()
        shutdown_request = web.DashboardServer.shutdown_request

        def track_shutdown(server, request):
            shutdown_request(server, request)
            finished.set()

        started, closed = threading.Event(), threading.Event()
        real_now = web.api.now

        def now_after_client_left(*args):
            started.set()
            closed.wait(10)
            return real_now(*args)

        reset = struct.pack("ii", 1, 0)
        cases = (
            (b"GET /api/now HTTP/1.1\r\nHost: localhost\r\n\r\n", started),
            (b"GET /api/now HTTP/1.1\r\nHost: local", None),
        )
        for request, wait_for in cases:
            finished.clear()
            started.clear()
            closed.clear()
            with (
                self.subTest(request=request),
                mock.patch.object(web.DashboardServer, "shutdown_request", track_shutdown),
                mock.patch("solar_monitor.api.now", side_effect=now_after_client_left),
                mock.patch("sys.stderr", new_callable=io.StringIO) as stderr,
                self.assertNoLogs("solar_monitor.web", "WARNING"),
            ):
                client = self.connect()
                client.sendall(request)
                if wait_for:
                    self.assertTrue(wait_for.wait(10))
                else:
                    time.sleep(0.2)
                client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, reset)
                client.close()
                closed.set()
                self.assertTrue(finished.wait(10))
                self.assertEqual(stderr.getvalue(), "")


class JsonContractTests(unittest.TestCase):
    """The exact keys the API sends. static/js reads every one, so a change here must be followed there."""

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
        self.assertKeys(data["today"], {"production", "consumption", "net", "energy_mix"})
        money = data["money"]
        self.assertKeys(
            money,
            {
                "currency",
                "saved_today",
                "earned_today",
                "bought_today",
                "net_cost_today",
                "fixed_today",
                "price_now",
                "periods_today",
                "true_up",
                "note",
                "caveats",
            },
        )
        self.assertKeys(money["price_now"], {"period", "rate", "until"})
        self.assertTrue(all(isinstance(text, str) for text in money["caveats"]))
        self.assertTrue(money["periods_today"])
        for period in money["periods_today"]:
            self.assertKeys(period, {"period", "label", "start", "end"})
        self.assertKeys(
            money["true_up"],
            {
                "month",
                "since",
                "balance",
                "estimated_due",
                "credit_may_expire",
                "surplus_payment",
                "nsc_paid_out",
                "surplus_rate_estimated",
                "partial",
                "logger_from",
            },
        )

    def test_history(self):
        for range_kind in HISTORY_RANGES:
            with self.subTest(range=range_kind):
                data = self.get_json(f"/api/history?range={range_kind}")
                self.assertEqual(data["range"], range_kind)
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
                            "complete",
                            "bought",
                            "solar_credit",
                            "net_cost",
                            "without_solar",
                            "savings",
                            "money_estimated",
                        },
                    )
                self.assertKeys(
                    data["totals"],
                    {
                        "production",
                        "consumption",
                        "net",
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
                "panels",
                "scale",
            },
        )
        self.assertKeys(data["scale"], {"power_w_max", "today_kwh_max"})
        self.assertTrue(data["panels"])
        for panel in data["panels"]:
            self.assertKeys(
                panel,
                {"number", "sn", "status", "power_w", "today_kwh"},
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
                "panels",
                "scale",
            },
        )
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
        self.assertKeys(data["details"], {"dc_volts", "lifetime_kwh", "temp_c"})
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
