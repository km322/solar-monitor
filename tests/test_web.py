"""Dashboard server routes, served from a small simulated database at a fixed time."""

import ast
import http.client
import io
import json
import os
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
from urllib.parse import urlencode, urljoin, urlsplit

from solar_monitor import __version__, auth, billing, web
from solar_monitor.dev import simulate
from solar_monitor.pge import DemoClient
from solar_monitor.pge_sync import PgeSync
from tests.helpers import LA, Clock, local_ts, private_to_this_user

NOW = local_ts(2026, 11, 20, 12, 7)
HISTORY_RANGES = ("day", "week", "month", "year", "lifetime")
PACKAGE = "solar_monitor"
PACKAGE_DIR = Path(web.__file__).resolve().parent
NETWORK_MODULES = {"http.client", "ssl", "socket"}
PVS_REACHING_MODULES = {"check", "discover", "logger", "pvs", "run", "service", "dev"}
LOGIN = ("family", "sun shine 42")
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


def send_raw(base: str, data: bytes) -> bytes:
    """Send ``data`` as it is and return everything the server answers."""
    parts = urlsplit(base)
    with socket.create_connection((parts.hostname, parts.port), timeout=10) as client:
        client.sendall(data)
        return client.makefile("rb").read()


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
        for path in ("/api/now", "/api/history", "/api/panels", "/api/timelapse", "/api/nothing"):
            self.assertEqual(self.get(path)[1]["Cache-Control"], "no-store", path)

    def test_static_path_traversal_is_blocked(self):
        for path in (
            "/static/../web.py",
            "/static/%2e%2e/web.py",
            "/static/../../config.toml",
            "/static/app.js%00.png",
            "/static/%5c..%5cweb.py",
            "/static//example.com/share/x",
            "/static/%5c%5cexample.com%5cshare%5cx",
            f"/static/{web.STATIC_DIR.as_posix()}/app.js",
        ):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_every_kind_of_file_has_its_own_type_whatever_the_computer_is_set_up_for(self):
        """Windows can be set to call a .js file text/plain, which browsers refuse to run."""
        kinds = {
            "index.html": "text/html; charset=utf-8",
            "app.js": "text/javascript; charset=utf-8",
            "style.css": "text/css; charset=utf-8",
            "icon.svg": "image/svg+xml",
        }
        for name, content_type in kinds.items():
            self.assertEqual(self.get(f"/static/{name}")[1]["Content-Type"], content_type, name)
        suffixes = {path.suffix for path in web.static_files().values()}
        self.assertLessEqual(suffixes, set(web.STATIC_TYPES))

    def test_a_port_another_dashboard_uses_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(OSError):
            web.make_server(Path(tmp) / "solar.db", LA, "127.0.0.1", urlsplit(DEMO).port, "Second")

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

    def test_the_timelapse_of_a_day(self):
        for query, day, following in (
            ("", "2026-11-20", None),
            ("?date=2999-01-01", "2026-11-20", None),
            ("?date=2026-11-19", "2026-11-19", "2026-11-20"),
        ):
            with self.subTest(query=query):
                status, data = self.get_json(f"/api/timelapse{query}")
                self.assertEqual((status, data["date"], data["next"]), (200, day, following))
                self.assertGreater(len(data["frames"]), 50)

    def test_the_timelapse_refuses_the_dates_history_refuses(self):
        for day in ("not-a-date", "2026-02-30", "1999-12-31", "0001-01-15"):
            answer = self.get_json(f"/api/timelapse?date={day}")
            self.assertEqual(answer, self.get_json(f"/api/history?date={day}"), day)
            self.assertEqual(answer[0], 400, day)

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
                self.assertIn(b"Use the IP address of the computer", body, (host, path))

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
        self.assertIn("or use the IP address of the computer", page)
        self.assertEqual((head_status, head_body), (421, b""))
        self.assertEqual(head_headers["Content-Length"], str(len(body)))

    def test_a_request_without_a_host_header_is_served(self):
        self.assertTrue(send_raw(DEMO, b"GET /api/now HTTP/1.0\r\n\r\n").startswith(b"HTTP/1.0 200 "))

    def test_an_address_that_makes_no_sense_is_a_400(self):
        for method in (b"GET", b"HEAD", b"POST"):
            reply = send_raw(DEMO, method + b" http://[ HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertTrue(reply.startswith(b"HTTP/1.0 400 "), (method, reply))

    def test_responses_carry_security_headers_and_hide_the_python_version(self):
        paths = ("/", "/static/app.js", "/api/now", "/api/nothing")
        responses = [self.get(path) for path in paths]
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(urllib.request.Request(DEMO + "/", data=b"x", method="POST"), timeout=10)
        caught.exception.close()
        responses.append((caught.exception.code, caught.exception.headers, b""))
        for path, (_, headers, _) in zip((*paths, "POST /"), responses, strict=True):
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff", path)
            self.assertEqual(headers["Referrer-Policy"], "same-origin", path)
            self.assertEqual(headers["X-Frame-Options"], "DENY", path)
            policy = headers["Content-Security-Policy"]
            self.assertIn("default-src 'self'", policy, path)
            self.assertIn("frame-ancestors 'none'", policy, path)
            self.assertNotIn("script-src", policy, path)
            self.assertEqual(headers["Server"], "SolarMonitor", path)

    def test_every_response_names_the_dashboard_version(self):
        versions = {self.get(path)[1]["X-Dashboard-Version"] for path in ("/", "/static/app.js", "/api/now")}
        self.assertEqual(versions, {web.static_version()})

    def test_the_dashboard_version_changes_when_only_the_app_version_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "app.js").write_text("export {};\n")
            before = web.static_version(Path(tmp), "0.5.0")
            self.assertEqual(web.static_version(Path(tmp), "0.5.0"), before)
            self.assertNotEqual(web.static_version(Path(tmp), "0.5.1"), before)
        self.assertEqual(web.static_version(), web.static_version(web.STATIC_DIR, __version__))

    def test_the_footer_shows_the_version_from_the_session(self):
        self.assertEqual(self.get_json("/api/session")[1]["version"], __version__)
        self.assertIn(b'<p class="footer-version" id="app-version" hidden></p>', self.get("/")[2])
        app = self.get("/static/app.js")[2].decode()
        self.assertIn('$("app-version")', app)
        self.assertIn("`Version ${session.version}`", app)
        self.assertIn("version.hidden = !session.version;", app)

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

        reset = struct.pack("hh" if os.name == "nt" else "ii", 1, 0)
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
                "reading_ts",
                "home_alert",
                "pge_check",
            },
        )
        self.assertIsNone(data["pge_check"], "the check against PG&E is off")
        self.assertKeys(data["home_alert"], {"now", "count", "lowest_kw", "last_ts", "days"})
        self.assertKeys(data["today"], {"production", "consumption", "net", "energy_mix"})
        money = data["money"]
        self.assertKeys(
            money,
            {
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
                            "filled",
                            "money_filled",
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

    def test_timelapse(self):
        for base in (DEMO, EMPTY):
            data = self.get_json("/api/timelapse", base)
            self.assertKeys(data, {"date", "title", "first", "prev", "next", "panels", "frames", "scale"})
            self.assertKeys(data["scale"], {"power_w_max", "today_kwh_max"})
            self.assertEqual(bool(data["frames"]), base == DEMO)
            for panel in data["panels"]:
                self.assertKeys(panel, {"sn", "number"})
            for frame in data["frames"]:
                self.assertKeys(frame, {"t", "power_w", "energy_kwh"})
                self.assertEqual(len(frame["power_w"]), simulate.PANEL_COUNT)
                self.assertEqual(len(frame["energy_kwh"]), simulate.PANEL_COUNT)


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
            modules[name] = ast.parse(module_file(name).read_text(encoding="utf-8"), filename=name)
            for target, names in package_imports(name, modules[name]):
                if target == f"{PACKAGE}.pvs":
                    self.assertIsNotNone(names, f"{name} imports the whole pvs module")
                    self.assertLessEqual(names, PVS_ALLOWED_IMPORTS, f"{name} imports from pvs")
                else:
                    pending.append(target)
        return modules

    def test_the_closure_covers_every_dashboard_module(self):
        modules = self.dashboard_modules()
        for name in ("web", "auth", "api", "billing", "energy", "store"):
            self.assertIn(f"{PACKAGE}.{name}", modules)
        self.assertNotIn(f"{PACKAGE}.pvs", modules)

    def test_the_dashboard_cannot_load_the_connection_test_or_anything_that_finds_the_pvs(self):
        """It only gets the one function ``run.py`` hands it, so the check is all it can run."""
        for name in self.dashboard_modules():
            top = name.split(".")[1] if "." in name else name
            self.assertNotIn(top, PVS_REACHING_MODULES, name)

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


def request(base: str, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    """Send one request without following redirects; returns ``(status, headers, body)``."""
    parts = urlsplit(base)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


def signin_form(username: str = "family", password: str = "sun shine 42", remember: bool = False) -> bytes:
    fields = {"username": username, "password": password}
    if remember:
        fields["remember"] = "1"
    return urlencode(fields).encode()


class SignInTests(unittest.TestCase):
    """With a username and password set, nothing but the sign-in page shows until the right ones are given."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "solar.db"
        simulate.generate(self.db, days=2, tz_name="America/Los_Angeles", end_ts=NOW)
        self.clock = Clock(NOW + 60)
        self.base = self.serve()

    def serve(self, login=LOGIN, **kwargs) -> str:
        return start_server(self.db, self.addCleanup, clock=self.clock, login=login, **kwargs)

    def origin(self, base=None) -> dict[str, str]:
        return {"Origin": base or self.base}

    def post(self, path, body=b"", headers=None, base=None):
        sent = {"Content-Type": "application/x-www-form-urlencoded", **self.origin(base), **(headers or {})}
        return request(base or self.base, "POST", path, body, sent)

    def sign_in(self, base=None, **form) -> str:
        """Sign in and return the ``Cookie`` header the browser would send next."""
        status, headers, _ = self.post("/login", signin_form(**form), base=base)
        self.assertEqual(status, 303)
        return headers["Set-Cookie"].split(";", 1)[0]

    def get(self, path, cookie=None, method="GET", base=None):
        return request(base or self.base, method, path, headers={"Cookie": cookie} if cookie else {})

    def test_signed_out_pages_go_to_the_sign_in_page_and_the_api_refuses(self):
        for method in ("GET", "HEAD"):
            for path in ("/", "/index.html", "/static/app.js", "/static/js/state.js", "/nothing"):
                status, headers, body = self.get(path, method=method)
                self.assertEqual((status, headers["Location"]), (303, "/login"), (method, path))
                self.assertEqual(body, b"", path)
            for path in (
                "/api/now",
                "/api/history",
                "/api/panels",
                "/api/panels/x",
                "/api/timelapse",
                "/api/session",
            ):
                status, headers, body = self.get(path, method=method)
                self.assertEqual(status, 401, (method, path))
                self.assertEqual(headers["Cache-Control"], "no-store", path)
                if method == "GET":
                    self.assertEqual(json.loads(body), {"error": "sign in required"}, path)

    def test_the_sign_in_page_names_no_household_details_and_its_files_are_public(self):
        status, headers, body = self.get("/login")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("form-action 'self'", headers["Content-Security-Policy"])
        page = body.decode()
        self.assertIn('action="/login"', page)
        self.assertNotIn("Test Home", page)
        assets = re.findall(r"""(?:src|href)=["'](/static/[^"']+)["']""", page)
        self.assertEqual({path.rpartition("/")[2] for path in assets}, set(web.PUBLIC_STATIC))
        for path in assets:
            self.assertEqual(self.get(path)[0], 200, path)

    def test_the_right_username_and_password_open_everything(self):
        status, headers, _ = self.post("/login", signin_form())
        self.assertEqual((status, headers["Location"]), (303, "/"))
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertNotIn("Max-Age", cookie)
        session = cookie.split(";", 1)[0]
        for path in (
            "/",
            "/static/app.js",
            "/api/now",
            "/api/history?range=week",
            "/api/panels",
            "/api/timelapse",
        ):
            self.assertEqual(self.get(path, session)[0], 200, path)
        self.assertEqual(
            json.loads(self.get("/api/session", session)[2]),
            {"check": False, "pge": False, "live": False, "version": __version__},
        )

    def test_a_signed_in_browser_opening_the_sign_in_page_goes_to_the_dashboard(self):
        status, headers, _ = self.get("/login", self.sign_in())
        self.assertEqual((status, headers["Location"]), (303, "/"))

    def test_without_stay_signed_in_the_session_ends_after_12_hours(self):
        session = self.sign_in()
        self.clock.now += 12 * 3600 - 1
        self.assertEqual(self.get("/api/now", session)[0], 200)
        self.clock.now += 1
        self.assertEqual(self.get("/api/now", session)[0], 401)
        self.assertEqual(self.get("/", session)[1]["Location"], "/login")

    def test_stay_signed_in_keeps_the_browser_signed_in_for_a_week(self):
        status, headers, _ = self.post("/login", signin_form(remember=True))
        self.assertIn("Max-Age=604800", headers["Set-Cookie"])
        session = headers["Set-Cookie"].split(";", 1)[0]
        self.clock.now += 7 * 86400 - 1
        self.assertEqual(self.get("/api/now", session)[0], 200)
        self.clock.now += 1
        self.assertEqual(self.get("/api/now", session)[0], 401)

    def test_a_wrong_username_or_password_shows_the_form_again_without_a_session(self):
        for username, password in (("family", "wrong"), ("someone", "sun shine 42"), ("", "")):
            with self.subTest(username=username, password=password):
                status, headers, body = self.post("/login", signin_form(username, password, remember=True))
                self.assertEqual(status, 200)
                self.assertNotIn("Set-Cookie", headers)
                page = body.decode()
                self.assertIn("Wrong username or password.", page)
                self.assertIn(f'value="{username}"', page)
                self.assertIn('value="1" checked', page)
                self.assertNotIn(password or "sun shine 42", page)

    def test_the_username_ignores_case_and_spaces_but_the_password_does_not(self):
        self.assertEqual(self.post("/login", signin_form(" FAMILY "))[0], 303)
        self.assertEqual(self.post("/login", signin_form(password="Sun shine 42"))[0], 200)

    def test_five_wrong_tries_lock_that_address_out_for_15_minutes(self):
        for _ in range(4):
            self.assertEqual(self.post("/login", signin_form(password="nope"))[0], 200)
        status, _, body = self.post("/login", signin_form(password="nope"))
        self.assertEqual(status, 429)
        self.assertIn("Try again in 15 minutes.", body.decode())
        status, headers, _ = self.post("/login", signin_form())
        self.assertEqual(status, 429)
        self.assertNotIn("Set-Cookie", headers)
        self.clock.now += 15 * 60
        self.assertEqual(self.post("/login", signin_form())[0], 303)

    def test_a_changed_or_made_up_cookie_is_refused(self):
        session = self.sign_in()
        name, _, value = session.partition("=")
        expires, signature = value.split(".")
        for cookie in (
            f"{name}={int(expires) + 86400}.{signature}",
            f"{name}={expires}.{signature[::-1]}",
            f"{name}=1",
            f"{name}=",
        ):
            with self.subTest(cookie=cookie):
                self.assertEqual(self.get("/api/now", cookie)[0], 401)

    def test_restarting_keeps_everyone_signed_in_but_a_new_password_signs_them_out(self):
        session = self.sign_in()
        key = self.dir / auth.SECRET_FILE
        self.assertTrue(private_to_this_user(key))
        restarted = self.serve()
        self.assertEqual(self.get("/api/now", session, base=restarted)[0], 200)
        changed = self.serve(login=("family", "a new password"))
        self.assertEqual(self.get("/api/now", session, base=changed)[0], 401)

    def test_signing_out_clears_the_cookie_and_returns_to_the_sign_in_page(self):
        session = self.sign_in(remember=True)
        status, headers, _ = self.post("/logout", headers={"Cookie": session})
        self.assertEqual((status, headers["Location"]), (303, "/login"))
        self.assertEqual(headers["Set-Cookie"], auth.CLEAR_COOKIE)

    def test_posts_from_other_websites_are_refused(self):
        session = self.sign_in()
        for headers in (
            {"Origin": "http://evil.example"},
            {"Origin": "http://127.0.0.1:1"},
            {"Origin": "null"},
            {"Origin": self.base, "Sec-Fetch-Site": "cross-site"},
            {"Origin": self.base, "Sec-Fetch-Site": "same-site"},
            {"Origin": "not a url"},
        ):
            for path in sorted(web.POST_PATHS):
                with self.subTest(headers=headers, path=path):
                    status, sent, _ = self.post(path, signin_form(), {**headers, "Cookie": session})
                    self.assertEqual(status, 403)
                    self.assertNotIn("Set-Cookie", sent)

    def test_the_dashboards_own_posts_are_accepted_whatever_the_referrer_policy(self):
        """Browsers send ``Origin: null`` under some referrer policies; ``Sec-Fetch-Site`` then vouches."""
        for headers in (
            {"Origin": self.base},
            {"Origin": self.base, "Sec-Fetch-Site": "same-origin"},
            {"Origin": "null", "Sec-Fetch-Site": "same-origin"},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.post("/login", signin_form(), headers)[0], 303)
        status, _, _ = request(self.base, "POST", "/login", signin_form(), {})
        self.assertEqual(status, 303, "a request without Origin is not from a browser")

    def test_only_the_post_paths_exist_and_other_write_methods_stay_unsupported(self):
        session = self.sign_in()
        for path in ("/", "/api/now", "/api/session", "/login/", "/static/app.js"):
            with self.subTest(path=path):
                self.assertEqual(self.post(path, b"x=1", {"Cookie": session})[0], 501)
        for method in ("PUT", "DELETE", "PATCH"):
            for path in sorted(web.POST_PATHS):
                with self.subTest(method=method, path=path):
                    self.assertEqual(request(self.base, method, path, b"x=1", {"Cookie": session})[0], 501)

    def test_a_session_is_never_renewed_by_using_the_dashboard(self):
        """Stay signed in lasts a fixed week from signing in, however often the dashboard is used."""
        for remember in (False, True):
            session = self.sign_in(remember=remember)
            for path in ("/", "/static/app.js", "/api/now", "/api/session"):
                with self.subTest(remember=remember, path=path):
                    status, headers, _ = self.get(path, session)
                    self.assertEqual(status, 200)
                    self.assertNotIn("Set-Cookie", headers)

    def test_the_page_is_marked_for_sign_out_only_when_sign_in_is_on(self):
        self.assertIn(b'<body class="signin-on">', self.get("/", self.sign_in())[2])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        open_base = start_server(Path(tmp.name) / "solar.db", self.addCleanup, clock=self.clock)
        self.assertIn(b"<body>", self.get("/", base=open_base)[2])

    def test_posts_addressed_to_a_look_alike_name_are_refused(self):
        """A website that points its own name at this computer cannot sign in or run anything."""
        calls = []
        base = self.serve(check=lambda: calls.append(1) or {})
        port = urlsplit(base).port
        for path in sorted(web.POST_PATHS):
            with self.subTest(path=path):
                headers = {
                    "Host": f"attacker.example:{port}",
                    "Origin": f"http://attacker.example:{port}",
                    "Sec-Fetch-Site": "same-origin",
                }
                status, sent, _ = request(base, "POST", path, signin_form(), headers)
                self.assertEqual(status, 421)
                self.assertNotIn("Set-Cookie", sent)
        self.assertEqual(calls, [])

    def test_an_http_0_9_request_is_refused_without_an_error(self):
        for path in (b"/api/now", b"/"):
            with self.subTest(path=path), self.assertNoLogs("solar_monitor.web", "ERROR"):
                reply = send_raw(self.base, b"GET " + path + b"\r\n\r\n")
                self.assertNotIn(b"Test Home", reply)
                self.assertNotIn(b"internal error", reply)

    def test_refused_cross_site_posts_do_not_fill_the_log(self):
        with self.assertNoLogs("solar_monitor.web", "INFO"):
            for _ in range(3):
                self.post("/logout", headers={"Origin": "http://evil.example/" + "x" * 5000})

    def test_a_sign_in_body_that_is_too_large_is_refused(self):
        status, _, _ = self.post("/login", b"username=" + b"a" * (web.MAX_FORM_BYTES + 1))
        self.assertEqual(status, 413)

    def test_sign_in_attempts_are_logged_without_the_password(self):
        with self.assertLogs("solar_monitor.web", "INFO") as logs:
            self.post("/login", signin_form(password="wrong guess"))
            self.sign_in()
        text = "\n".join(logs.output)
        self.assertIn("wrong dashboard username or password from 127.0.0.1", text)
        self.assertIn("dashboard sign-in from 127.0.0.1", text)
        self.assertNotIn("wrong guess", text)
        self.assertNotIn("sun shine 42", text)


class SignInOffTests(unittest.TestCase):
    def test_without_a_username_and_password_the_dashboard_is_open_and_sign_in_is_skipped(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = start_server(Path(tmp.name) / "solar.db", self.addCleanup, clock=lambda: NOW + 60)
        self.assertEqual(get(base, "/api/now")[0], 200)
        status, headers, _ = request(base, "GET", "/login")
        self.assertEqual((status, headers["Location"]), (303, "/"))
        status, headers, _ = request(base, "POST", "/login", signin_form(), {"Origin": base})
        self.assertEqual((status, headers["Location"]), (303, "/"))
        self.assertNotIn("Set-Cookie", headers)
        status, headers, _ = request(base, "POST", "/logout", b"", {"Origin": base})
        self.assertEqual((status, headers["Location"]), (303, "/"))
        session = json.loads(get(base, "/api/session")[2])
        self.assertEqual(session, {"check": False, "pge": False, "live": False, "version": __version__})
        self.assertFalse((Path(tmp.name) / auth.SECRET_FILE).exists())


class CheckTests(unittest.TestCase):
    """``POST /api/check`` runs the one function the server was given, and nothing else."""

    RESULT = {"failures": 0, "steps": [{"title": "Finding the PVS", "items": []}]}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "solar.db"
        simulate.generate(self.db, days=1, tz_name="America/Los_Angeles", end_ts=NOW)
        self.calls = []

    def serve(self, check=None, **kwargs) -> str:
        return start_server(self.db, self.addCleanup, clock=lambda: NOW + 60, check=check, **kwargs)

    def check(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.RESULT

    def post(self, base, path="/api/check", body=b"", headers=None):
        return request(base, "POST", path, body, {"Origin": base, **(headers or {})})

    def test_each_press_runs_the_check_and_returns_its_result(self):
        base = self.serve(self.check)
        for expected_calls in (1, 2):
            status, headers, body = self.post(base)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(json.loads(body), self.RESULT)
            self.assertEqual(len(self.calls), expected_calls)
        session = json.loads(get(base, "/api/session")[2])
        self.assertEqual(session, {"check": True, "pge": False, "live": False, "version": __version__})

    def test_nothing_in_the_request_reaches_the_check(self):
        base = self.serve(self.check)
        self.post(base, "/api/check?host=10.0.0.1&serial=X", b"host=10.0.0.1&cmd=reboot")
        self.assertEqual(self.calls, [((), {})])

    def test_the_check_only_runs_on_post(self):
        base = self.serve(self.check)
        for method in ("GET", "HEAD"):
            self.assertEqual(request(base, method, "/api/check")[0], 404, method)
        self.assertEqual(self.calls, [])

    def test_without_a_check_the_route_is_not_found(self):
        base = self.serve()
        self.assertEqual(self.post(base)[0], 404)
        self.assertEqual(json.loads(get(base, "/api/session")[2])["check"], False)

    def test_with_sign_in_on_only_a_signed_in_browser_can_run_it(self):
        base = self.serve(self.check, login=LOGIN)
        self.assertEqual(self.post(base)[0], 401)
        self.assertEqual(self.calls, [])
        status, headers, _ = self.post(base, "/login", signin_form())
        session = headers["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(self.post(base, headers={"Cookie": session})[0], 200)
        self.assertEqual(len(self.calls), 1)

    def test_presses_during_a_run_share_it_and_other_answers_are_not_held_up(self):
        started, release = threading.Event(), threading.Event()

        def slow_check():
            self.calls.append(None)
            started.set()
            release.wait(10)
            return self.RESULT

        base = self.serve(slow_check)
        replies = []
        threads = [threading.Thread(target=lambda: replies.append(self.post(base))) for _ in range(3)]
        threads[0].start()
        self.assertTrue(started.wait(10))
        for thread in threads[1:]:
            thread.start()
        self.assertEqual(get(base, "/api/now")[0], 200)
        self.assertEqual(get(base, "/static/app.js")[0], 200)
        time.sleep(0.2)
        release.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual([status for status, _, _ in replies], [200, 200, 200])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.post(base)[0], 200)
        self.assertEqual(len(self.calls), 2)

    def test_a_check_that_crashes_is_a_json_500(self):
        def broken():
            raise RuntimeError("boom")

        base = self.serve(broken)
        with self.assertLogs("solar_monitor.web", "ERROR"):
            status, _, body = self.post(base)
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body), {"error": "internal error"})


class FakeLive:
    """Stands in for ``live.LiveFeed``: counts reads and can be made to wait."""

    READING = {"ok": True, "ts": NOW, "solar_kw": 1.5, "home_kw": -6.86, "grid_kw": 6.86}

    def __init__(self, gate=None):
        self.reads = 0
        self.gate = gate

    def read(self):
        self.reads += 1
        if self.gate is not None:
            self.gate.wait(10)
        return self.READING


class LiveTests(unittest.TestCase):
    """``GET /api/live`` passes on the live feed's reading, when the server was given one."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "solar.db"
        simulate.generate(self.db, days=1, tz_name="America/Los_Angeles", end_ts=NOW)

    def serve(self, **kwargs) -> str:
        return start_server(self.db, self.addCleanup, clock=lambda: NOW + 60, **kwargs)

    def test_the_reading_is_passed_on_and_the_session_says_so(self):
        feed = FakeLive()
        base = self.serve(live=feed)
        status, headers, body = get(base, "/api/live")
        self.assertEqual((status, json.loads(body)), (200, FakeLive.READING))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(feed.reads, 1)
        self.assertTrue(json.loads(get(base, "/api/session")[2])["live"])

    def test_without_a_feed_the_route_is_not_found(self):
        base = self.serve()
        self.assertEqual(get(base, "/api/live")[0], 404)
        self.assertFalse(json.loads(get(base, "/api/session")[2])["live"])

    def test_with_sign_in_on_only_a_signed_in_browser_gets_it(self):
        feed = FakeLive()
        base = self.serve(live=feed, login=LOGIN)
        self.assertEqual(get(base, "/api/live")[0], 401)
        self.assertEqual(feed.reads, 0)
        _, headers, _ = request(base, "POST", "/login", signin_form(), {"Origin": base})
        session = headers["Set-Cookie"].split(";", 1)[0]
        status, _, body = request(base, "GET", "/api/live", headers={"Cookie": session})
        self.assertEqual((status, json.loads(body)), (200, FakeLive.READING))

    def test_a_slow_live_reading_does_not_hold_up_the_other_answers(self):
        gate = threading.Event()
        feed = FakeLive(gate)
        base = self.serve(live=feed)
        statuses = []
        thread = threading.Thread(target=lambda: statuses.append(get(base, "/api/live")[0]))
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not feed.reads and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(feed.reads, 1)
            self.assertEqual(get(base, "/api/now")[0], 200)
            self.assertEqual(statuses, [])
        finally:
            gate.set()
            thread.join(10)
        self.assertEqual(statuses, [200])


class PgeTests(unittest.TestCase):
    """The "Check against PG&E" routes, with the demo's pretend PG&E (nothing goes over the network)."""

    STATUS_KEYS = (
        "state",
        "options",
        "problem",
        "last_sync",
        "last_attempt",
        "last_error",
        "account",
        "needs_code",
        "auth_failed",
    )
    HOME_STATUS_KEYS = ("last_attempt", "last_error", "needs_code", "auth_failed")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "demo.db"
        simulate.generate(self.db, days=4, tz_name="America/Los_Angeles", end_ts=NOW)
        self.clock = Clock(NOW + 60)
        self.pge = PgeSync(self.db, LA, lambda: DemoClient(self.db, LA, self.clock), clock=self.clock)
        self.addCleanup(self.pge.close)

    def serve(self, pge="on", **kwargs) -> str:
        pge = self.pge if pge == "on" else pge
        return start_server(self.db, self.addCleanup, clock=self.clock, pge=pge, **kwargs)

    def home_check(self, base):
        """``/api/now``'s ``pge_check``: the check's warnings for Home's warnings card."""
        status, _, body = get(base, "/api/now")
        self.assertEqual(status, 200)
        return json.loads(body)["pge_check"]

    def post(self, base, path, fields=(), headers=None):
        """POST form ``fields`` (pairs) as the dashboard's page does; returns ``(status, JSON)``."""
        sent = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": base,
            "Sec-Fetch-Site": "same-origin",
            **(headers or {}),
        }
        status, _, body = request(base, "POST", path, urlencode(list(fields)).encode(), sent)
        return status, json.loads(body) if body else None

    def test_without_a_pge_sign_in_there_is_no_button_and_no_route(self):
        base = self.serve(pge=None)
        self.assertEqual(json.loads(get(base, "/api/session")[2])["pge"], False)
        self.assertIsNone(self.home_check(base), "Home has no PG&E warnings")
        self.assertEqual(get(base, "/api/pge")[0], 404)
        for path, fields in (("/api/pge/sync", ()), ("/api/pge/mfa", (("code", "123456"),))):
            with self.subTest(path=path):
                self.assertEqual(self.post(base, path, fields), (404, {"error": "not found"}))
        self.assertFalse(self.pge.login_file.exists())

    def test_sign_in_with_a_code_then_pull_and_compare(self):
        base = self.serve()
        self.assertEqual(json.loads(get(base, "/api/session")[2])["pge"], True)
        status, _, body = get(base, "/api/pge")
        report = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual((report["status"]["state"], report["summary"]), ("idle", None))
        with self.assertLogs("solar_monitor", "INFO") as logs:
            status, report = self.post(base, "/api/pge/sync")
            self.assertEqual((status, report["status"]["state"]), (200, "choose"))
            self.assertEqual([option["id"] for option in report["status"]["options"]], ["Email", "Phone"])
            status, report = self.post(base, "/api/pge/mfa", [("option", "Email")])
            self.assertEqual((status, report["status"]["state"]), (200, "code"))
            status, report = self.post(base, "/api/pge/mfa", [("code", "000000")])
            self.assertEqual((status, report["status"]["state"]), (200, "code"))
            self.assertIn("didn't work", report["status"]["last_error"])
            status, report = self.post(base, "/api/pge/mfa", [("code", "123 456")])
        self.assertEqual(status, 200)
        self.assertEqual(report["status"]["state"], "idle")
        self.assertEqual(report["status"]["last_sync"], NOW + 60)
        self.assertIsNone(report["status"]["last_error"])
        self.assertGreater(report["summary"]["hours"], 24)
        self.assertGreaterEqual(report["flagged_total"], 1)
        self.assertEqual(json.loads(get(base, "/api/pge")[2]), report)
        text = "\n".join(logs.output)
        self.assertIn("PG&E pull requested from the dashboard by 127.0.0.1", text)
        self.assertNotIn("123 456", text)
        self.assertNotIn("000000", text)

    def test_home_lists_the_hours_that_dont_match_after_a_pull(self):
        base = self.serve()
        check = self.home_check(base)
        self.assertEqual(sorted(check), ["days", "flagged", "last_ts", "status"])
        self.assertEqual((check["days"], check["flagged"], check["last_ts"]), (7, 0, None))
        self.assertEqual(sorted(check["status"]), sorted(self.HOME_STATUS_KEYS))
        self.post(base, "/api/pge/sync")
        self.post(base, "/api/pge/mfa", [("option", "Email")])
        self.post(base, "/api/pge/mfa", [("code", "000000")])
        self.assertIn("didn't work", self.home_check(base)["status"]["last_error"])
        _, report = self.post(base, "/api/pge/mfa", [("code", "123456")])
        check = self.home_check(base)
        self.assertGreaterEqual(check["flagged"], 1)
        newest = report["flagged"][0]["start"]
        self.assertEqual((check["flagged"], check["last_ts"]), (report["flagged_total"], newest))
        self.assertIsNone(check["status"]["last_error"])
        self.assertNotIn(report["status"]["account"], json.dumps(check))

    def test_home_leaves_out_a_check_that_cant_run(self):
        problem = "Install opower, then restart the service."
        pge = PgeSync(
            self.db, LA, lambda: DemoClient(self.db, LA, self.clock), clock=self.clock, problem=problem
        )
        self.addCleanup(pge.close)
        base = self.serve(pge=pge)
        self.assertEqual(json.loads(get(base, "/api/session")[2])["pge"], True)
        self.assertIsNone(self.home_check(base))

    def test_home_still_loads_when_the_pge_status_cant_be_read(self):
        base = self.serve()
        broken = sqlite3.OperationalError("disk I/O error")
        with (
            mock.patch.object(self.pge, "_saved", side_effect=broken),
            self.assertLogs("solar_monitor.api", "ERROR"),
        ):
            status, _, body = get(base, "/api/now")
        self.assertEqual(status, 200)
        now = json.loads(body)
        self.assertIsNone(now["pge_check"])
        self.assertIsNotNone(now["last_update"])
        self.assertIsInstance(self.home_check(base), dict)

    def test_the_report_and_status_keep_their_shape(self):
        base = self.serve()
        self.post(base, "/api/pge/sync")
        self.post(base, "/api/pge/mfa", [("option", "Phone")])
        _, report = self.post(base, "/api/pge/mfa", [("code", "123456")])
        self.assertEqual(
            sorted(report),
            sorted(
                (
                    "status",
                    "has_grid_meter",
                    "tolerance_kwh",
                    "tolerance_pct",
                    "summary",
                    "days",
                    "flagged",
                    "flagged_total",
                )
            ),
        )
        self.assertEqual(sorted(report["status"]), sorted(self.STATUS_KEYS))
        self.assertEqual(
            sorted(report["summary"]),
            sorted(
                (
                    "first",
                    "last",
                    "hours",
                    "matched",
                    "flagged",
                    "no_pvs",
                    "estimated",
                    "pge_net",
                    "pvs_net",
                    "pge_cost",
                    "app_cost",
                )
            ),
        )
        day_keys = (
            "date",
            "hours",
            "matched",
            "flagged",
            "no_pvs",
            "estimated",
            "pge_net",
            "pvs_net",
            "diff",
            "pge_cost",
            "app_cost",
        )
        self.assertEqual(sorted(report["days"][0]), sorted(day_keys))
        flagged_keys = (
            "start",
            "pge_net",
            "pvs_net",
            "diff",
            "kind",
        )
        self.assertEqual(sorted(report["flagged"][0]), sorted(flagged_keys))
        self.assertEqual((report["tolerance_kwh"], report["tolerance_pct"]), (0.5, 10))

    def test_a_step_with_bad_input_is_a_400(self):
        base = self.serve()
        self.post(base, "/api/pge/sync")
        for fields in (
            (),
            (("option", "Email"), ("code", "123456")),
            (("option", "Email"), ("option", "Phone")),
            (("option", "Fax"),),
            (("code", "12ab56"),),
            (("thing", "1"),),
        ):
            with self.subTest(fields=fields):
                status, reply = self.post(base, "/api/pge/mfa", fields)
                self.assertEqual(status, 400)
                self.assertEqual(sorted(reply), ["error"])
        self.assertEqual(self.pge.status()["state"], "choose")

    def test_a_step_pg_e_is_not_waiting_for_is_a_409(self):
        base = self.serve()
        for fields in ((("code", "123456"),), (("option", "Email"),)):
            with self.subTest(fields=fields):
                status, reply = self.post(base, "/api/pge/mfa", fields)
                self.assertEqual(status, 409)
                self.assertIn("Pull from PG&E now", reply["error"])

    def test_posts_from_other_websites_or_too_large_are_refused_before_pg_e_is_contacted(self):
        base = self.serve()
        for headers in ({"Origin": "http://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.post(base, "/api/pge/sync", headers=headers)[0], 403)
        status, _, _ = request(
            base,
            "POST",
            "/api/pge/mfa",
            b"code=" + b"1" * web.MAX_FORM_BYTES,
            {"Origin": base, "Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 413)
        self.assertIsNone(self.pge.status()["last_attempt"])

    def test_with_sign_in_on_only_a_signed_in_browser_can_pull(self):
        base = self.serve(login=LOGIN)
        self.assertEqual(get(base, "/api/pge")[0], 401)
        self.assertEqual(self.post(base, "/api/pge/sync")[0], 401)
        self.assertIsNone(self.pge.status()["last_attempt"])
        _, headers, _ = request(base, "POST", "/login", signin_form(), {"Origin": base})
        session = headers["Set-Cookie"].split(";", 1)[0]
        status, report = self.post(base, "/api/pge/sync", headers={"Cookie": session})
        self.assertEqual((status, report["status"]["state"]), (200, "choose"))

    def test_the_pg_e_actions_only_run_on_post(self):
        base = self.serve()
        for path in ("/api/pge/sync", "/api/pge/mfa"):
            self.assertEqual(get(base, path)[0], 404, path)
        self.assertIsNone(self.pge.status()["last_attempt"])


if __name__ == "__main__":
    unittest.main()
