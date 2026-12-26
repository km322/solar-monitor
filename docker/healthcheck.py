"""Docker's health check: whether the dashboard answers with its icon, which needs no sign-in."""

import http.client
import os

connection = http.client.HTTPConnection("127.0.0.1", int(os.environ["SOLAR_PORT"]), timeout=5)
connection.request("GET", "/static/icon.svg")
raise SystemExit(connection.getresponse().status != 200)
