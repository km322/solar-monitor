"""A pretend pge.com and Opower, to try the check against PG&E without an account.

They want the same steps, and answer in the same shapes, as the Python package opower 0.25.1 expects of PG&E.
Nobody compared them with the real PG&E. The tests call ``PracticePge.answer``; over the network, with a
certificate that the client trusts:

    python3 esp/esp32/tools/practice_pge.py --certificate cert.pem --key key.pem

Username ``family``, password ``sun shine 42``, one-time code ``123456``.
"""

import argparse
import json
import random
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from relay import Reply, Request

ZONE = ZoneInfo("America/Los_Angeles")
HOUR = 3600
DAY = 86400
PGE = "myaccount.pge.com"
OPOWER = "pge.opower.com"
AURA = "/myaccount/s/sfsites/aura"
FRONTDOOR = "/myaccount/secur/frontdoor.jsp"
HOME = "/myaccount/s/"
TOKEN_PAGE = "/myaccount/apex/MyAcct_VF_BillInsights_OpowerDataBrowser"
CUSTOMERS = "/ei/edge/apis/multi-account-v1/cws/pge/customers"
COST = "/ei/edge/apis/DataBrowser-v1/cws/cost/utilityAccount/"
USAGE = "/ei/edge/apis/DataBrowser-v1/cws/utilities/pge/utilityAccounts/"
GRAPHQL = "/ei/edge/apis/dsm-graphql-v1/cws/graphql"
MAX_REGISTER_SECONDS = 720 * HOUR


def made_up_energy(start: int, seconds: int) -> tuple[float, float]:
    """Bought and sold (kWh) in a span, always the same for it, with more sold around noon."""
    chance = random.Random(start)
    hour = datetime.fromtimestamp(start, ZONE).hour
    share = seconds / HOUR
    sold = round(chance.uniform(0, 4) * share, 4) if 9 <= hour < 16 else 0.0
    return round(chance.uniform(0, 1.5) * share, 4), sold


@dataclass
class Meter:
    """One meter, which Opower calls a utility account. Times are Unix seconds."""

    number: str
    energy: Callable[[int, int], tuple[float, float] | None] = made_up_energy
    kind: str = "ELEC"
    resolution: str | None = "QUARTER_HOUR"
    seconds: int = HOUR
    first: int = 0
    priced_until: int = 0
    measured_until: int = 0
    """Later readings of the same day are there, but with zeros."""
    registers: tuple[str, ...] = ("DELIVERED", "RECEIVED", "NET_USAGE")

    @property
    def uuid(self) -> str:
        return f"{random.Random(self.number).getrandbits(32):08x}-4444-11e5-bf2b-{self.number:0>12}"

    def reads(self, start: int, end: int, until: int) -> list[tuple[int, tuple[float, float] | None]]:
        """The start of each reading and its energy, with zeros from ``until`` to the end of that day."""
        midnight = datetime.fromtimestamp(until - 1, ZONE).replace(hour=0, minute=0) + timedelta(days=1)
        last = min(end, int(midnight.timestamp()))
        first = max(start, self.first)
        return [
            (at, self.energy(at, self.seconds) if at < until else (0.0, 0.0))
            for at in range(first, last, self.seconds)
        ]


@dataclass
class Visit:
    """A browser's session on pge.com."""

    signed_in: bool = False
    cached: bool = False
    account: str = ""


class PracticePge:
    """``accounts`` are PG&E's billing accounts, by number, each with its meters.

    ``faults`` changes the reply of a step: a login, a page or a request to Opower, by the names that are in
    ``steps`` after each request.
    """

    def __init__(
        self, accounts: dict[str, list[Meter]], username: str = "family", password: str = "sun shine 42"
    ):
        self.accounts = accounts
        self.username = username
        self.password = password
        self.code = "123456"
        self.places = {"EmailVal": "f***@example.com", "PhoneVal": " (***) ***-0123"}
        self.wants_code = True
        self.saved_login = ("encrypted-username", "encrypted-key")
        """What the code gives, and a later login without one has."""
        self.faults: dict[str, Callable[[Reply], Reply]] = {}
        self.steps: list[str] = []
        self.visits: dict[str, Visit] = {}
        self.tokens: dict[str, str] = {}
        """The billing account that each Opower token belongs to."""
        self._count = 0

    def answer(self, request: Request) -> Reply:
        url = urlsplit(request.url)
        query = {name: values[0] for name, values in parse_qs(url.query, keep_blank_values=True).items()}
        host = url.hostname
        if host == PGE:
            name, reply = self._pge(request, url.path, query)
        elif host == OPOWER:
            name, reply = self._opower(request, url.path, query)
        else:
            name, reply = "another host", Reply(404)
        self.steps.append(name)
        return self.faults.get(name, lambda usual: usual)(reply)

    def _new_name(self, kind: str) -> str:
        self._count += 1
        return f"{kind}-{self._count}-{random.Random(self._count).getrandbits(64):016x}"

    def _pge(self, request: Request, path: str, query: dict[str, str]) -> tuple[str, Reply]:
        cookies = dict(part.split("=", 1) for part in request.headers.get("Cookie", "").split("; ") if part)
        if path == AURA and request.method == "POST":
            return self._apex(request, cookies)
        if path == FRONTDOOR:
            sid = query.get("sid", "")
            if sid not in self.visits:
                return "frontdoor", Reply(403)
            leads = [
                ("Location", f"https://{PGE}{HOME}"),
                ("Set-Cookie", f"sid={sid}; path=/; secure; HttpOnly; SameSite=None"),
                ("Set-Cookie", "oid=00D000000000000; path=/; expires=Sun, 31-Dec-2034 08:00:00 GMT"),
            ]
            return "frontdoor", Reply(302, b"", leads)
        visit = self.visits.get(cookies.get("sid", ""))
        if visit is None:
            return "signed out", Reply(302, b"", [("Location", "/myaccount/s/login/")])
        if path == HOME:
            token = f"__Host-ERIC_PROD_0000000000=aura.{cookies['sid']}=="
            return "home page", Reply(
                200, b"<html></html>", [("Set-Cookie", f"{token}; path=/; secure; HttpOnly")]
            )
        if path == TOKEN_PAGE and visit.cached:
            token = self._new_name("token")
            self.tokens[token] = visit.account
            script = (
                f"let userId = '005';\n let tokenFromApex = '{token}';\n let opowerUrl = 'https://{OPOWER}/';"
            )
            return "token page", Reply(200, f"<html><script>\n {script}\n</script></html>".encode())
        return "another page", Reply(404)

    def _apex(self, request: Request, cookies: dict[str, str]) -> tuple[str, Reply]:
        form = {name: values[0] for name, values in parse_qs(request.body.decode()).items()}
        call = json.loads(form["message"])["actions"][0]["params"]
        method, params = call["method"], call.get("params", {})
        sid = cookies.get("sid", "")
        visit = self.visits.get(sid)
        headers = [
            ("Content-Type", "application/json;charset=UTF-8"),
            (
                "Set-Cookie",
                "BrowserId=a1; domain=.pge.com; path=/; expires=Fri, 01-Jan-2038 00:00:00 GMT",
            ),
        ]
        if form["aura.token"] != "null" and (visit is None or form["aura.token"] != f"aura.{sid}=="):
            return method, Reply(401, b'*/{"event": {}}/*ERROR*/', headers)
        step = {
            "login": self._login,
            "handleChoiceofMFA": self._choose,
            "verifySignInCode": self._submit,
            "generateToken": lambda _, __: {"retMessage": "success"},
            "copyToSessionCacheForUser": self._cache,
            "getSessionCacheVarLWC": self._list_accounts,
            "setBillingAccountSelection": self._select_account,
        }[method]
        returned = step(params, visit)
        action = {
            "id": "1;a",
            "state": "ERROR" if returned is None else "SUCCESS",
            "returnValue": returned and {"returnValue": returned, "cacheable": False},
            "error": [] if returned else [{"message": "An internal server error has occurred"}],
        }
        warning = {"id": "COOSE", "state": "warning", "coos": "This page has changes since the last refresh."}
        content = {"actions": [action, warning], "context": {"mode": "PROD", "app": "siteforce:communityApp"}}
        return method, Reply(200, json.dumps(content).encode(), headers)

    def _login(self, params: dict, _) -> dict:
        if (params["username"], params["password"]) != (self.username, self.password):
            return {"retMessage": "Your login attempt has failed."}
        saved = (params["browsercookie"], params["validationCookie"])
        if self.wants_code and saved != self.saved_login:
            places = {name: value for name, value in self.places.items() if value}
            secrets = {"retencrUsrname": "encrypted-username", "encryptedTFT": "encrypted-tft"}
            return {"retMessage": "verifymfa :", **secrets, **places}
        sid = self._new_name("00Dsession!")
        self.visits[sid] = Visit(signed_in=True, account=next(iter(self.accounts)))
        address = f"https://{PGE}{FRONTDOOR}?sid={sid.replace('!', '%21')}&retURL=%2Fmyaccount"
        return {"retencrUsrname": "encrypted-username", "cookieExpiryDays": "180.0", "retMessage": address}

    def _choose(self, params: dict, _) -> dict:
        offered = (
            f"{params['selectedChoice']}Val" in self.places and params["username"] == "encrypted-username"
        )
        return {"retMessage": "Success" if offered else "Error"}

    def _submit(self, params: dict, _) -> dict:
        given = params["input"]
        wanted = {
            "authCode": self.code,
            "password": self.password,
            "encToken": "encrypted-tft",
            "usernameVal": "encrypted-username",
            "isForgotPasswordFlow": False,
        }
        if any(given[name] != value for name, value in wanted.items()):
            return {"returnResponse": "Invalid Code"}
        saved = {"retencrUsrname": "encrypted-username", "encryptedKey": "encrypted-key"}
        return {"returnResponse": "Success", "wrapperObj": {**saved, "expiryDateTime": "2027-03-01 12:00:00"}}

    def _cache(self, _, visit: Visit) -> dict:
        visit.cached = True
        return {"retMessage": "success"}

    def _list_accounts(self, _, __) -> dict:
        accounts = [{"label": f"Home - {number}", "value": number} for number in self.accounts]
        return {"userAccounts": json.dumps(accounts), "selectedAccount": next(iter(self.accounts))}

    def _select_account(self, params: dict, visit: Visit) -> dict | None:
        if params["ccspAccountId"] not in self.accounts:
            return None
        visit.account = params["ccspAccountId"]
        return {"retMessage": "success"}

    def _opower(self, request: Request, path: str, query: dict[str, str]) -> tuple[str, Reply]:
        sent = json.loads(request.body) if path == GRAPHQL else {}
        name = {
            path == CUSTOMERS: "customers",
            path.startswith(COST): "cost",
            path.startswith(USAGE): "usage",
            path == GRAPHQL: "register reads" if "spUuid" in sent.get("variables", {}) else "registers",
        }.get(True, "another page")
        headers = {name.lower(): value for name, value in request.headers.items()}
        account = self.tokens.get(headers.get("authorization", "").removeprefix("Bearer "))
        if account is None:
            return name, Reply(401, b'{"error": "unauthorized"}')
        meters = self.accounts[account]
        selected = headers.get("opower-selected-entities")
        if name == "customers":
            answer = {"customers": [self._customer(account)] if meters else [], "offset": 0, "batchSize": 100}
        elif selected != json.dumps([f"urn:opower:customer:uuid:{self.customer(account)}"]):
            return name, Reply(403)
        elif path == GRAPHQL:
            answer = self._graphql(meters, sent["variables"])
        else:
            uuid = path.removeprefix(COST).removeprefix(USAGE).removesuffix("/reads")
            meter = next((meter for meter in meters if meter.uuid == uuid), None)
            if meter is None or query.get("aggregateType") != "hour":
                return name, Reply(404)
            answer = self._reads(meter, name, query)
        cookie = "AWSALB=b2; Expires=Fri, 01 Jan 2038 00:00:00 GMT; Path=/"
        sent_back = [("Content-Type", "application/json"), ("Set-Cookie", cookie)]
        return name, Reply(200, json.dumps(answer).encode(), sent_back)

    @staticmethod
    def customer(account: str) -> str:
        return f"11111111-4444-11e5-bf2b-{account:0>12}"

    def _customer(self, account: str) -> dict:
        meters = [
            {
                "id": 20000001,
                "uuid": meter.uuid,
                "utilityAccountId": "1000000002",
                "utilityAccountId2": meter.number,
                "servicePointId": 3000001,
                "meterType": meter.kind,
                "preferredUtilityAccountId": meter.number,
                "readResolution": meter.resolution,
            }
            for meter in self.accounts[account]
        ]
        return {
            "id": 10000001,
            "uuid": self.customer(account),
            "accountNumber": account,
            "accountName": "FAMILY",
            "address": {"uuid": "44444444-4444-11e3-9228-000000000004", "city": "TESTVILLE", "state": "CA"},
            "type": "RESIDENTIAL",
            "utilityAccounts": meters,
        }

    @staticmethod
    def _reads(meter: Meter, kind: str, query: dict[str, str]) -> dict:
        """The end counts as a whole day of 24 hours, also where a time change makes it shorter or longer."""
        start, end = (
            int(datetime.fromisoformat(query[name]).replace(tzinfo=ZONE).timestamp())
            for name in ("startDate", "endDate")
        )
        until = meter.priced_until if kind == "cost" else meter.measured_until
        reads = []
        for at, energy in meter.reads(start, end + DAY, until):
            net = None if energy is None else round(energy[0] - energy[1], 4)
            read = {"startTime": iso(at), "endTime": iso(at + meter.seconds)}
            if kind == "cost":
                cost = None if net is None else round(net * 0.31, 9)
                parts = [
                    {"tierType": None, "season": "WINTER", "dayPart": "OFF_PEAK", "cost": cost, "value": net}
                ]
                read |= {"value": net, "readType": "ACTUAL", "providedCost": cost, "readComponents": parts}
            else:
                nothing = dict.fromkeys(("providedCost", "demand", "exported", "imported", "reactivePower"))
                read |= {**nothing, "consumption": {"value": net, "type": "ACTUAL"}, "milesDriven": 3}
            reads.append(read)
        return {"unit": "KWH", "siteTimeZoneId": "America/Los_Angeles", "reads": reads, "ratePlans": []}

    def _graphql(self, meters: list[Meter], variables: dict[str, str]) -> dict:
        interval = variables.get("timeInterval")
        agreements = []
        for meter in meters:
            point = {"uuid": meter.uuid[::-1]}
            if interval is None:
                point["registers"] = [
                    {
                        "serviceQuantityIdentifier": register,
                        "unitOfMeasure": "KWH" if meter.kind == "ELEC" else "THERM",
                        "availableReadsTimeInterval": "2024-04-15T00:00:00-07:00/2037-01-01T00:00:00-08:00",
                    }
                    for register in (meter.registers if meter.kind == "ELEC" else ("NET_USAGE",))
                ]
            elif variables["spUuid"] == point["uuid"]:
                start, end = (int(datetime.fromisoformat(part).timestamp()) for part in interval.split("/"))
                if end - start > MAX_REGISTER_SECONDS:
                    return {
                        "errors": [{"message": "Provided range must be no more than 720 hours"}],
                        "data": None,
                    }
                point = {"readStreams": self._streams(meter, start, end)}
            else:
                continue
            service = "ELECTRICITY" if meter.kind == "ELEC" else "NATURAL_GAS"
            points = {"edges": [{"node": point}]}
            node = {"utilityId": meter.number, "serviceType": service, "servicePointsConnection": points}
            agreements.append({"node": node})
        return {
            "data": {"billingAccountByAuthContext": {"serviceAgreementsConnection": {"edges": agreements}}}
        }

    @staticmethod
    def _streams(meter: Meter, start: int, end: int) -> dict:
        hours = range(start, min(end, meter.measured_until), HOUR)

        def stream(direction: int) -> list[dict]:
            reads = []
            for at in hours:
                energy = meter.energy(at, HOUR)
                amount = None if energy is None or energy[direction] is None else {"value": energy[direction]}
                reads.append({"timeInterval": f"{iso(at)}/{iso(at + HOUR)}", "measuredAmount": amount})
            return [{"reads": reads}]

        return {"energyDelivered": stream(0), "energyReceived": stream(1)}


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, ZONE).isoformat(timespec="milliseconds")


def practice_accounts(now: int) -> dict[str, list[Meter]]:
    """One billing account with electricity, whose hours end yesterday evening, and gas."""
    until = now // DAY * DAY - 4 * HOUR
    return {
        "1111111111": [
            Meter("3333333333", kind="GAS", resolution="DAY"),
            Meter("2222222222", priced_until=until, measured_until=until),
        ]
    }


class Server(ThreadingHTTPServer):
    """Both websites at one address, told apart by the name that the client asks for."""

    def __init__(self, port: int, pge: PracticePge, context: ssl.SSLContext):
        super().__init__(("0.0.0.0", port), Handler)
        self.pge = pge
        self.context = context

    def finish_request(self, request, client_address) -> None:
        with self.context.wrap_socket(request, server_side=True) as secure:
            super().finish_request(secure, client_address)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server

    def _answer(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        host = self.headers["Host"].partition(":")[0]
        request = Request(self.command, f"https://{host}{self.path}", dict(self.headers.items()), body)
        reply = self.server.pge.answer(request)
        self.send_response(reply.status)
        for name, value in [
            *reply.headers,
            ("Content-Length", str(len(reply.body))),
            ("Connection", "close"),
        ]:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(reply.body)

    do_GET = do_POST = _answer

    def log_message(self, *_) -> None:
        print(f"{self.headers['Host']} {self.server.pge.steps[-1]}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--certificate", required=True, help=f"for {PGE} and {OPOWER}")
    parser.add_argument("--key", required=True)
    args = parser.parse_args()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(args.certificate, args.key)
    with Server(args.port, PracticePge(practice_accounts(int(time.time()))), context) as server:
        print(f"Practice PG&E on port {args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
