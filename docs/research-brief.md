# PVS Local Monitoring: Design Brief

**Scope.** This brief covers three things: (1) a Python connection test, (2) a 24/7 logger, and (3) a web UI that uses SunStrong Connect's names and definitions but does not copy the app's look.

**Inputs.** It is based on four research topics, each checked by an adversarial verifier. Where a verifier corrected a claim, the corrected version is used. There were no outright refuted claims to drop.

**Confidence labels used throughout:**
- **[high] / [medium] / [low]**: confidence in the source.
- **[inferred]**: our own reasoning from facts we cite.
- **[upstream-only]**: comes from the tjmonk `fcgi_*` source code that the PVS web stack appears to be built on. Not confirmed on PVS firmware.
- **[unverified]**: could not be confirmed.

## What the app actually does

This brief is research plus the original design. Where the two differ, the code wins, and passages the code does not follow are marked **Not used**. In short:

- **GET only, over HTTPS.** Every request passes `check_allowed_request` in `solar_monitor/pvs.py`, which allows only `/auth?login` and `/vars?` with the `name=`, `match=` and `fmt=` parameters. There are no `set=` writes, no `cache=`/`clearcache=`, no dl_cgi calls, no WebSocket and no `POST`.
- **Each poll** reads `match=/sys/livedata/&fmt=obj`, `match=/sys/devices/meter/&fmt=obj`, `match=/sys/devices/inverter/&fmt=obj` and the gateway variables by `name=`. Polls run every `poll_seconds` (300 s by default) at 45 s past the mark (`solar_monitor/logger.py`).
- **Finding the PVS:** by its MAC address, then a subnet scan, not mDNS. With `PVS_MAC` set, `solar_monitor/discover.py` sends one empty UDP packet to every subnet address so the ARP cache lists every device present, then checks the addresses that have that MAC. Otherwise, or if none answers, it probes the local subnet (up to 4096 addresses) on port 443. Either way it keeps only hosts whose no-login identity reports a `PVS` model and the configured serial. In a container on Docker's own network it does neither, so `PVS_HOST` must be set there.
- **Failures:** retries after 1, 2 and then 5 minutes. After 3 minutes of failures, the logger looks for the PVS again (by `PVS_MAC`, then a subnet scan).

## Source key

| Key | URL |
|---|---|
| LAPI | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/doc/LocalAPI.md |
| CSV6 | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/doc/varserver-variables-public-pvs6.csv |
| CSV5 | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/doc/varserver-variables-public-pvs5.csv |
| DLCGI | https://github.com/SunStrong-Management/pypvs/blob/main/doc/dl_cgi.md |
| PREADME | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/README.md |
| FCGI | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/src/pypvs/pvs_fcgi.py |
| PVSPY | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/src/pypvs/pvs.py |
| CONST | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/src/pypvs/const.py |
| LIVE | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/src/pypvs/models/livedata.py |
| INV | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/src/pypvs/models/inverter.py |
| ESSM | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/src/pypvs/models/ess.py |
| WS | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/src/pypvs/pvs_websocket.py |
| EX | https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/examples/simple_pvs_async.py |
| P#n | https://github.com/SunStrong-Management/pypvs/issues/n (pypvs issues) |
| AUTHC | https://github.com/tjmonk/fcgi_auth/blob/6b9005516e383c212b7693e7d8c9852d9fcb11a0/src/fcgi_auth.c |
| VARSC | https://github.com/tjmonk/fcgi_vars/blob/94e6e1ed13c13e93628d2ef6172dc1be9fe4b7f6/src/fcgi_vars.c |
| VARSR | https://github.com/tjmonk/fcgi_vars/blob/94e6e1ed13c13e93628d2ef6172dc1be9fe4b7f6/README.md |
| PH-CF | https://github.com/SunStrong-Management/pvs-hass/blob/2456945d3030acfea0646a853140bf56e315a444/custom_components/sunstrong_pvs/config_flow.py |
| PH-S | https://github.com/SunStrong-Management/pvs-hass/blob/2456945d3030acfea0646a853140bf56e315a444/custom_components/sunstrong_pvs/sensor.py |
| PH-R | https://github.com/SunStrong-Management/pvs-hass/blob/2456945d3030acfea0646a853140bf56e315a444/README.md |
| PH#n | https://github.com/SunStrong-Management/pvs-hass/issues/n |
| ESP-CF | https://github.com/smcneece/ha-esunpower/blob/97221fe93a360cf145522c5d5ff97e606659e4ec/custom_components/sunpower/config_flow.py |
| ESP-VC | https://github.com/smcneece/ha-esunpower/blob/main/custom_components/sunpower/varserver_client.py |
| ESP-TS | https://github.com/smcneece/ha-esunpower/blob/main/docs/TROUBLESHOOTING.md |
| ESP-CL | https://github.com/smcneece/ha-esunpower/blob/main/docs/CHANGELOG.md |
| ESP-SEN | https://github.com/smcneece/ha-esunpower/blob/main/custom_components/sunpower/sensor.py |
| ESP-OLD | https://github.com/smcneece/ha-esunpower/blob/main/docs/old_firmware_install.md |
| ESP#n | https://github.com/smcneece/ha-esunpower/issues/n |
| KRB | https://github.com/krbaker/hass-sunpower (README) |
| KRB-PY | https://github.com/krbaker/hass-sunpower/blob/main/custom_components/sunpower/sunpower.py |
| KRB#n | https://github.com/krbaker/hass-sunpower/issues/n |
| KOL | https://gist.github.com/koleson/5c719620039e0282976a8263c068e85c |
| GINO | https://github.com/ginoledesma/sunpower-pvs-exporter/blob/master/sunpower_pvs_notes.md |
| SUNGZ | https://github.com/cmalek/sungazer |
| SP-WIFI | https://us.sunpower.com/support/wifi-setup-solar-monitoring |
| CERTA-WIFI | https://certasun.com/reconnecting-sunpower-pvs6-monitoring-to-wi-fi/ |
| PW | https://www.pandwsolar.com/how-to-connect-your-sunpower-monitoring-device-to-wi-fi/ |
| SSM-HC | https://sunstrongmanagement.com/help-center/ |
| SSM-CELL | https://sunstrongmanagement.com/help-center/cellular-to-wifi-migration/ |
| APP | https://apps.apple.com/us/app/sunstrong-connect/id1504718150 |
| SR-SCR | https://www.solarreviews.com/content/images/blog/936f76-sunpower-monitoring-screens.png |
| SR-AN | https://www.solarreviews.com/content/images/blog/c0e8fb-mysunpower-app-analyze.png |
| SR-PAN | https://www.solarreviews.com/content/images/blog/8f7b56-mysunpower-app-panels-tab.png |
| SPFAQ | https://web.archive.org/web/20230605024912/https://us.sunpower.com/products/software/mysunpower/panel-level-data |
| PAT | https://patents.google.com/patent/US20210088565A1/en |
| CERTA-BILL | https://certasun.com/reconciling-mysunpower-with-your-utility-bill/ |
| SG1888 | https://github.com/sg1888/SunPower-Sunstrong-Data-Downloader |
| BOD | https://github.com/BoxenOfDonuts/SolarMonitoring |
| OUI | https://standards-oui.ieee.org/oui/oui.txt |

---

## 1. API client spec

### 1.1 Transport and general rules

**Base URL and TLS**
- Use `https://<host>` on port 443.
- The PVS certificate cannot be validated, so every client turns verification off (pypvs `ssl=False`, curl `-k`) [LAPI, FCGI] [high].
- The certificate's subject, issuer and expiry are not documented anywhere [medium].
- Recommendation: because TLS is not verified, read the serial number without logging in (1.2 step 2) and check it matches the configured serial before sending any credentials. pvs-hass checks the serial in the same way [PH-CF].

**Plain HTTP (port 80)**
- Port 80 answers reads that need no login (`/vars` for the no-login subset, and `/cgi-bin/dl_cgi/supervisor/info`) [P#40, ESP-CF].
- **Never make authenticated calls over HTTP.** The session cookie is marked `Secure`. In one report a user logged in over HTTPS, then queried over HTTP, and the queries "behaved as unauthenticated" [P#40] [high].
- Whether a hand-written `Cookie:` header would work over HTTP is untested [unverified].

**Timeouts on every request**
- 15 s total for `/auth` and `/vars`. Some firmware hangs forever on a variable it does not have (for example `flashwear_type_b`), so ha-esunpower uses `ClientTimeout(total=15)` [ESP-CL] [high].
- 120 s for legacy DeviceList [KRB-PY].

**Other rules**
- Keep one request in flight at a time [recommendation; legacy guidance in KRB].
- Do not send `br` in `Accept-Encoding`. It froze dl_cgi on build 61707 and could not be reproduced on 61846 [ESP#94] [low].
- **Never call any write or commissioning endpoint.** The app sends no writes at all: `check_allowed_request` refuses `set=`, so the WebSocket enable in 1.7 is not used.

### 1.2 Detection and the connection-test sequence

1. **Can we reach it?** Open a TCP connection to `<host>:443` with a 5 s timeout.
   - On failure, print something like: "Cannot reach the PVS at `<host>`. If the router app shows the PVS on the guest network, move it to the main network (Section 4.3). Guest networks usually isolate devices."
   - Also print this computer's IPv4 address. If it is in a different range from the PVS address shown in the router app, the two are on different subnets.

2. **Who is it? (no login)**
   - Request: `GET https://<host>/vars?name=/sys/info/serialnum,/sys/info/model,/sys/info/sw_rev,/sys/info/hwrev,/sys/info/lmac`.
   - All five variables were returned without login on a real PVS6 [P#40].
   - Upstream, `name=` is all-or-nothing: one unknown name fails the whole request [upstream-only]. If you get a 400, fetch the names one at a time.
   - Strip whitespace from `model`. `"PVS6 "` has been seen [PVSPY tests].

3. **Build-number cross-check (no login, optional).** Not used: `check_allowed_request` refuses every dl_cgi path, so the app reads the build from `sw_rev` only.
   - Request: `GET http://<host>/cgi-bin/dl_cgi/supervisor/info`. Read `supervisor.BUILD` (an integer on PVS6), `SWVER`, `MODEL` and `SERIAL` [KRB#125, ESP-CF].
   - PVS5 has no `BUILD`. Parse it from `SWVER` instead (`"2025.11, Build 5412"`).
   - One PVS5 on build 5408 returned `{}` here [KRB#125, verifier correction].
   - dl_cgi.md lists this endpoint under both "Open" and "Requiring authentication" [DLCGI].

4. **Get the build number.** Use `BUILD` if present. Otherwise take the last dotted segment of `sw_rev`: `2025.09.04.61845` gives 61845, and `0.0.25.5412` gives 5412 [inferred; ha-esunpower `parse_build_number` handles the integer, `Build NNNN` and dotted forms].

5. **Decide which API to use:**
   - **PVS6 build >= 61840:** use varserver (the main path in this brief). PVS5 (build >= 5408) is **Not used**: the app checks only the PVS6 minimum (`MIN_BUILD` in `solar_monitor/pvs.py`).
     - Published minimums disagree. LocalAPI says PVS6 61840. The pypvs README says PVS6 61839 and PVS5 5412. ha-esunpower says 61840 and 5408 [LAPI, PREADME, ESP-CF].
     - PVS5 build 5408 had bugs that 5412 fixed: `fmt=obj` was ignored and `supervisor/info` came back empty [P#21].
   - **Older firmware:** only the legacy API exists, and old firmware serves dl_cgi only on the LAN1 installer port (172.27.153.1) or the PVS hotspot, not on the Wi-Fi address [ESP-OLD] [high].
     - So if steps 1 and 2 succeed over Wi-Fi, the unit is effectively on new firmware [inferred].
     - If `/vars` returns 403 and the build is below the minimum, report "old firmware; local polling over Wi-Fi is not supported".
   - **Second signal:** if `/vars?name=/sys/info/sw_rev` returns JSON containing `values`, the firmware is new. An HTTP 403 "commonly indicates the OLD firmware" (thomastech, cited in KRB#125 research) [medium].

6. **Log in** (see 1.3).

7. **Confirm the login worked.** Make an authenticated request for `name=/sys/info/uptime`. pvs-hass uses this as "a variable that requires a login" [PH-CF].

8. **Read the data:** livedata, meters and inverters (1.5). A 400 for inverters at night is normal.

9. **Sanity checks:**
   - `|pv_p + net_p (+ ess_p) - site_load_p|` should be close to 0. This holds exactly in fixtures F6 and F12.
   - Print the meters found (by `p`/`c` suffix), the number of inverters, the newest `msmtEps`, and how far `livedata/time` is from the current time.

10. **Save the raw responses locally** as new fixtures. Never print the password or the session id.

### 1.3 Authentication (varserver and authenticated dl_cgi)

**Login request** [LAPI, FCGI] [high]
- `GET https://<host>/auth?login`
- Header: `Authorization: basic <base64("ssm_owner:" + password)>`
- **Username:** always `ssm_owner`.
- **Password:** the last 5 characters of the PVS serial. `ZT000000000000T0001` gives `T0001` [LAPI, EX].
- Upstream compares the scheme ("basic"/"Basic") without regard to case, and real firmware accepted curl `-u`, which sends `Basic` [AUTHC, P#40].
- Upstream requires exactly one space after the scheme [upstream-only].
- Whether the password is case-sensitive is unconfirmed. ha-esunpower uppercases it [ESP-CF] [unverified].
- **Where to find the serial:** the no-login `/sys/info/serialnum`, `supervisor/info` `SERIAL`, or System Info in the SunStrong app [PH-R].
- The mDNS TXT record also carries a serial, but it can belong to a different PVS, so do not use it [PH#19].

**Responses**
- **Success:** HTTP 200 with body `{"session": "<id>" }` and header `Set-Cookie: session=<id>; Secure; HttpOnly`. The id is 64 characters (upstream `SESSION_ID_LEN 64`; the LocalAPI samples are 64). The cookie has no Expires [AUTHC, LAPI].
- **Failure:** HTTP 401 with `{"status": 401, "description" : "Unauthorized"}`. A wrong password produces this on real firmware [AUTHC, P#40].

**Using the session**
- Send `Cookie: session=<id>` on every authenticated request. pypvs passes the cookies explicitly, and a community curl script sets the header by hand [FCGI, P#13].

**How long a session lasts**
- SunStrong (pypvs #14): "The current session timeout is set to 300 seconds, but it might be changed without further notice, so the best way is to check if the response code is 40x and try to reauthenticate." [high]
- Community reports: about 5 min [ESP-VC] and about 8 min [ESP-CL].
- SunStrong has no plans for per-request Basic auth or for turning auth off [P#14].
- Upstream, logging in again from the same client IP with the same user returns the existing session and resets its timer [upstream-only]. If the PVS behaves the same way, logging in once per poll is cheap.

**When to log in again**
- On HTTP **401, 403 or 500** from `/vars`: log in once, then retry the request once.
  - pypvs re-logs in on 401 and 500 [FCGI]. ha-esunpower does so on 401, 403 and 500 [ESP-VC].
- Also re-login on a 200 whose body is empty or not valid JSON. Older pypvs had a FIXME saying the server returns 500 or an empty 200 for invalid sessions [low].
- HTTP **400 is not an auth problem** (see 1.4).

**When the varserver gets stuck**
- Sometimes `/vars` returns 500 on every query and never recovers, while `supervisor/info` keeps answering. Only a hard power cycle fixes it [ESP#78] [medium].
- Because a 500 also triggers re-login, cap the retries: if the login succeeds and the retry still returns 500, stop logging in and back off (1 min growing to 30 min).
- After sustained failure, show "PVS may need a power cycle".

**Logout**
- `GET /auth?logout` with the cookie returns 204 upstream. No client uses it [AUTHC] [medium]. We do not need it.

### 1.4 The `/vars` query API

**Methods**
- `GET /vars?<query>`, or `POST /vars` with the same query string as the body [VARSR]. pypvs always uses POST [FCGI]. This app sends `GET` only.
- Other methods return 405 [upstream-only].

**Encoding (important)**
- Send `/` and `,` as raw characters. Upstream does no URL decoding at all, and `%2F` is rejected on real PVS units [P#39, VARSC] [high].
- In Python, build the query string yourself. Do not pass a dict to `params=` or `data=`, because those encode `/` [inferred from P#39 and VARSC].

**Body size**
- Upstream's default POST limit is 1024 bytes (413 if exceeded). The PVS's actual limit is unknown [upstream-only].

**Parameters.** Join them with `&`. Upstream silently ignores tokens it does not recognize [VARSC, corrected by verifier].

| Param | Value | Notes |
|---|---|---|
| `name=` | Comma-separated exact names | One unknown name makes the whole request fail with 400 [upstream-only] |
| `match=` | One substring, matched across the whole namespace | Not a list. Slower than a cached query [LAPI] |
| `tags=` | One tag spec (for example `livedata`) | SunStrong gives no example. Not used: refused by `check_allowed_request` |
| `set=` | `name=value[,...]` | Writes a value. Not used: refused by `check_allowed_request` |
| `fmt=` | `obj` or `list` (first letter, any case) | Default is list. An unknown letter returns 400 |
| `cache=` / `clearcache=` | A cache id | See caching below. Not used: refused by `check_allowed_request` |
| `instance=` | n/a | Upstream only, undocumented by SunStrong. Not used: refused by `check_allowed_request` |

**pypvs bug**
- At HEAD `bee41e6`, pypvs joins POST parameters with `""` instead of `&`, which would produce bodies like `match=inverterfmt=obj`. Issue #54 was closed but the code did not change [P#54].
- It causes no harm today because pypvs only sends one parameter at a time.
- Do not rely on pypvs for multi-parameter calls such as `match=...&fmt=obj`. This app uses its own standard-library client (`solar_monitor/pvs.py`).

**Response shapes**
- List form: `{"values":[{"name":"...","value":"..."}],"count":N}`. Object form (`fmt=obj`): `{"<name>":"<value>",...}` [LAPI, VARSC].
- Values are strings (for example `"59.980000"`), so parse them.
- A value that looks like JSON is sent unquoted [VARSC].
- Upstream may add an `instanceID` field or `name_<id>` keys [upstream-only].
- Upstream does not escape JSON, so parse defensively and never let one bad body crash the logger [upstream-only].
- `"nan"` appears for missing ESS livedata on PV-only sites [medium; from a pypvs test dict]. pypvs maps `nan`, `null` and `""` to None [LIVE].
- Accept either shape no matter which `fmt` you asked for: PVS5 5408 ignored `fmt=obj` [P#21].

**Errors** [P#22, PH#48, VARSC]

| Response | Meaning |
|---|---|
| 400, `errorcode "0x0040"` (`{"status": 400, "description": "Bad request", "errorcode": "0x0040"}`) | The query ran but matched nothing. Normal when there is no ESS, or inverters are dark. Treat as "absent" |
| 400, `errorcode "0x0100"` | Variable not found (for example flashwear on PVS5) |
| 401, `errorcode "0x0012"` | Session failed validation. This reading of the bits comes from upstream's error flags [inferred] |

**Caching**
- `match=<x>&fmt=obj&cache=<id>` saves a named set of variables. It stores which variables, not their values. Afterwards, `fmt=obj&cache=<id>` returns the current values cheaply.
- SunStrong: "strongly recommended, particularly when making frequent match or tag queries" [LAPI, VARSR].
- Inferred from upstream code, not confirmed on a PVS:
  - Caches are shared across the whole process and lost on reboot.
  - Querying an empty or missing cache returns 400.
  - A cache does not pick up devices that appear after it was created.
- Not used: `check_allowed_request` refuses `cache=` and `clearcache=`. Every poll sends a plain `match=` query instead, which also picks up devices that appear later.

### 1.5 Variable paths (current firmware, flat layout)

**Use the CSV field names, not LocalAPI.md.**
- LocalAPI.md's `/sys/devices/<n>/meter/data` JSON-blob layout is out of date: `match=meter/data` returns 400 on current firmware [P#22].
- Its inverter blob also lacks `p3phsumKw` and `i3phsumA`, and shows `vldFldMsk` fields that are not in the CSV [verifier correction].
- Current paths are `/sys/devices/{inverter|meter|ess|transfer_switch}/{index}/{field}`. Split on `/`: the index is part 4 and the field is part 5 [CONST].
- **The index is not a stable ID. Key every device by its `sn`** [verifier correction].

**Gateway variables** [CSV6; pypvs `tests/fixtures/pvs6.json` and `pvs5.json` at the PVSPY commit]

| Path | Type / units | Notes |
|---|---|---|
| `/sys/info/serialnum` | str | Readable without login |
| `/sys/info/model` | str (`PVS6`/`PVS5`) | Strip whitespace |
| `/sys/info/hwrev` | str (`6.02`, `6.03`, PVS5 `3.3`) | |
| `/sys/info/sw_rev` | str (`2025.09.04.61845`, PVS5 `0.0.25.5412`) | "SPWR Software Revision". The build is the last segment [inferred] |
| `/sys/info/fwrev` | str | Described only as "PVS Firmware Revision". This is not the build number. PVS5 shows `TBD` |
| `/sys/info/boardtype` | str | |
| `/sys/info/sys_type` | str (`PV-only`, `Storage`, PVS5 `Unknown`) | Tells you whether there is a battery |
| `/sys/info/uptime` | str, decimal seconds | Drops back toward 0 after a reboot |
| `/sys/info/cpu_usage`, `ram_usage`, `flash_usage` | uint16, % | |
| `/sys/info/finance_type` | str (UNKNOWN, CASH, LEASE, LOAN) | |
| `/sys/info/lmac` | str | MAC of the LAN0 port (OUI 00:22:F2, SunPower Corp [OUI]). May not be the Wi-Fi MAC |
| `/sys/info/active_interface`, `active_interface_mac` | str | `wan0` and empty in the fixtures |
| `/sys/info/ssid`, `wpa_key` | str | **The PVS's own setup hotspot**, not the home Wi-Fi. `TBD` when the hotspot is off (bzyx, P#19) |
| `/sys/pvs/flashwear_type_b` | hex str (`0x03` = 30%) | PVS6 only. Percent used = `min(int(v,16)*10,100)`. `0x0B` (lifetime exceeded) has been seen [P#35]. Fetch on its own with a timeout. Returns 400 on PVS5 |
| `/sys/pvs/usb_erase_count` | uint16 | In the PVS6 CSV and also in the PVS5 fixture |

pypvs fetches 9 gateway variables one by one by name, because "the match takes a long time".

**Livedata** (site level) [CSV6, CSV5, LIVE] [high]

| Path | Units | Meaning / sign |
|---|---|---|
| `/sys/livedata/time` | int64, unix seconds | PVS6 CSV: "Telemetry Websockets timestamp". PVS5 CSV: "Livedata timestamp". Guard against milliseconds (pypvs accepts both) |
| `pv_p` | kW | Production power |
| `pv_en` | kWh, lifetime | Production energy |
| `net_p` | kW | Net grid power. **+ = importing, - = exporting** |
| `net_en` | kWh, lifetime | Grid import minus export, lifetime (bzyx, P#23) |
| `site_load_p` | kW | Home load = pv_p + net_p (+ ess_p). Exact in F6 and F12 |
| `site_load_en` | kWh, lifetime | Home consumption. The PVS computes it as net + production (+ battery) (P#23) |
| `ess_p` | kW | Battery power. **+ = discharging, - = charging** |
| `ess_en` | kWh, lifetime | Battery energy counter |
| `soc` | fraction 0-1 | Despite the "(%)" label, multiply by 100. pvs-hass shows the raw value as a percent, which looks like a bug |
| `backupTimeRemaining` | uint32, minutes | |
| `midstate` | int32 | Meaning undocumented. Value 2 seen |

- On PVS5, `ess_en`, `ess_p`, `soc`, `backupTimeRemaining` and `midstate` are marked "(NOT USED)" [CSV5].
- Whether livedata keeps updating under HTTP polling when the WebSocket telemetry is turned off is **[unverified]**. PVS5 has no WebSocket yet still lists livedata, which suggests it does.

**Meters**: `/sys/devices/meter/{i}/` [CSV6] [high]

Fields:
- `sn`, `prodMdlNm`
- `msmtEps`: ISO-8601 UTC timestamp, on 5-minute boundaries
- `p3phsumKw` (kW), `q3phsumKvar` (kVAr), `s3phsumKva` (kVA)
- `totPfRto` (power factor), `freqHz` (Hz)
- `v12V` (L1-L2 volts), `v1nV`, `v2nV` (line-to-neutral volts)
- `i1A`, `i2A` (amps), `p1Kw`, `p2Kw` (kW per phase)
- `posLtea3phsumKwh`, `negLtea3phsumKwh`, `netLtea3phsumKwh` (lifetime kWh)
- `ctSclFctr` (CT rating; 50, 100 and 300 seen)

How to read them:
- **Which meter is which:** go by the `prodMdlNm`/`sn` suffix. `p` is production (for example `PVS6M0400p`); `c` is consumption/net (`PVS6M0400c`).
- **On the `c` meter:**
  - pos = lifetime grid import, neg = lifetime export, and net = pos - neg. This was checked numerically on four samples.
  - `p3phsumKw` is negative when exporting (on NET_CONSUMPTION_LOADSIDE sites).
- **On the `p` meter:** `netLtea3phsumKwh` is lifetime production, and pos/neg read 0.
- **Firmware bug** (P#36, acknowledged by SunStrong, no fix date): on the production meter, `i1A`, `i2A`, `p1Kw`, `p2Kw`, `v1nV` and `v2nV` read 0.
- Meters never report `vln3phavgV`, `i3phsumA` or `ltea3phsumKwh`.
- Sites without consumption CTs have no `c` meter [ESP-TS].
- The consumption **subtype** (NET_CONSUMPTION_LOADSIDE vs GROSS_CONSUMPTION_LINESIDE) is **not exposed by varserver**, and the dl_cgi source in 1.8 is not used. See Section 7.

**Inverters (one per panel)**: `/sys/devices/inverter/{i}/` [CSV6, INV] [high]

Fields:
- `sn`; `prodMdlNm` (`AC_Module_Type_E`, `_G`, `_H`)
- `msmtEps`: UTC, every 5 min
- `p3phsumKw`: AC power in kW
- `vln3phavgV`: AC volts. Reads about 240 because the inverters are wired line-to-line
- `i3phsumA`: AC amps
- `freqHz`
- `tHtsnkDegc`: heatsink temperature, int32, °C
- `ltea3phsumKwh`: lifetime AC energy, kWh
- `vMppt1V`, `iMppt1A`, `pMppt1Kw`: the DC (panel) side

Notes:
- **There is no status field** [P#30].
- Inverters drop out while dark. After a PVS reboot at night, the inverter match returns 400 until they come back online [P#42, PH-S].
- pypvs's coercion turns missing values into `0.0`, so a 0.0 from pypvs can mean "missing" [PVSPY]. Do not use coerced values to detect missing data.

**ESS and transfer switch (PVS6 only; only if `sys_type` is Storage)** [CSV6, ESSM]
- ESS fields: `sn`, `prodMdlNm`, `msmtEps`, `p3phsumKw`, `posLtea3phsumKwh`, `negLtea3phsumKwh`, `v1nV`, `v2nV`, `vBattV`, `tInvtrDegc`, `socVal`, `customerSocVal`, `sohVal` (all 0-1 fractions), `opMode` (for example `ENERGY_ARBITRAGE`), `chrgLimitPmaxKw`, `dischrgLimPmaxKw`, min/max cell temperature and voltage.
- Which direction ESS pos/neg means is undocumented.
- Transfer switch fields: `midStEnum`, `pvd1StEnum`, `tDegc`, `v1nGridV`, `v2nGridV`, `v1nV`, `v2nV`, `vSpplyV`.
- **Never write** `/ess/config/*`.

**Network state (PVS6)** [CSV6]
- `/net/sta0/state`, `/net/wan0/state`, `/net/wan1/state` (USB Ethernet adapter), `/net/wwan0/state`
- `/sys/toggle_cell/broadband_connected`, `/sys/toggle_cell/cell_connected` (0/1)
- PVS5 has `/net/cell/state`, `/net/plc/state` and `/net/wan/state` instead [CSV5].

### 1.6 What can be read without logging in

- **Observed on a PVS6 (61846) via `match=/` [P#40]:** `/network/report/send`, `/sys/info/serialnum`, `model`, `hwrev`, `fwrev`, `boardtype`, `sw_rev`, `ssid`, `wpa_key`, `lmac`, `active_interface`.
- The CSV's "read" column says `ssm_owner` for all of these, so the CSV does not show which ones are open.
- **Open dl_cgi endpoints:** `GET /cgi-bin/dl_cgi/communication/interfaces` and `GET /cgi-bin/dl_cgi/supervisor/info` [DLCGI].

### 1.7 Live WebSocket (PVS6 only; not used)

- **Not used.** Turning it on needs a `set=` write, which `check_allowed_request` refuses, and the client only speaks HTTPS.
- **Enable:** an authenticated `set=/sys/telemetryws/enable=1`. It has been off by default since build 61845 [KOL, PVSPY].
- **Connect:** `ws://<host>:9002` as plain WebSocket with no cookie [WS].
- **Messages:** `{"notification":"power","params":{...}}`, containing only the fields that changed. Ignore any other `notification`.
- **Quiet periods:** gaps of 60-70 s are normal at steady output. Consider the stream stale after 90 s of silence [ESP-CL].
- The socket accepts connections even when telemetry is disabled, but then sends nothing.
- It reportedly stops when the auth session expires, with a reconnect gap of about 90 s (an earlier note said "closes every 10 min") [ESP-CL] [medium].
- On PVS5, the enable `set` returns 400 and port 9002 never opens.
- A `.local` hostname may not resolve for the WebSocket [ESP].

### 1.8 Legacy dl_cgi fallback

**Not used:** `check_allowed_request` refuses every dl_cgi path. The notes below are reference only.

**When to use it**
- **Old firmware:** only below the build minimums, and then only over LAN1 or the hotspot, so effectively never for a PVS on Wi-Fi [ESP-OLD].
- **New firmware:** at most a rare, authenticated `devices/list` read. Its only unique data is per-inverter `STATE`/`STATEDESCR`, `PANEL` (panel SKU), `SWVER`, `hw_version`, `stat_ind`, and the consumption-meter `subtype`.
- SunStrong: these methods "are not recommended for any API like usage and could change without further notice" [DLCGI].
- pypvs does not use dl_cgi at all, and ha-esunpower dropped old-firmware support.

**Endpoints** (paths are under `/cgi-bin/dl_cgi`)

| Endpoint | Auth | Notes |
|---|---|---|
| `GET /supervisor/info` | Open on PVS6 | `{"result":"succeed","supervisor":{SWVER, SERIAL, MODEL, BUILD, FWVER, SCVER, EASICVER, SCBUILD, WNSERIAL, WNMODEL, WNVER}}` [KRB#125] |
| `GET /devices/list` | Login required on new firmware (cookie, HTTPS) | Returns `{"devices":[...],"result":"succeed"}`. Swagger shows a bare array, but real responses are wrapped. 503 means "dl_cgi is processing previously POSTed deviceList". In the default configuration this is the only device-list form that works on new firmware [KRB#125, corrected] |
| `GET /cgi-bin/dl_cgi?Command=DeviceList` | None on old firmware | On 61845 it returns 403 even with a valid cookie in the default configuration [KRB#125]. Never call `Start`/`Stop`; DeviceList does not need them |
| `GET ...?Command=Get_Comm` | Old firmware | Network interfaces [SUNGZ]. Optional |
| `GET /communication/interfaces` (open), `/network/interfaces`, `/network/powerProduction` | Partly auth | Read-only. Not needed |
| Every POST/DELETE (`firmware/upgrade`, `commission/*`, `grid/*`, `devices/replace`, ...) | n/a | **Never call** [SUNGZ swagger] |

**Error and performance behavior**
- **403 body:** `{ "status":403, "error" : "Unauthorized", "path":"" }`. On old firmware a 403 can also be a transient fault that a reboot clears [KOL].
- **500:** dl_cgi crashes after long uptime and needs a reboot.
- **Slow:** from a few seconds to over 60 s, with occasional timeouts. Use a 120 s timeout, one request at a time, and a poll interval of at least 120 s (300 s preferred) [KRB].
- One client found HTTP header lines inside the response body. Parse from the first `{` to the last `}` [SUNGZ] [low].

**Record types**
- Select by `DEVICE_TYPE`: `"PVS"`, `"Power Meter"` or `"Inverter"`. Ignore every other type.
- Do not rely on array order.

**Exact fields**
- **PVS record:** `DETAIL`, `STATE`, `STATEDESCR`, `SERIAL`, `MODEL` (`PV Supervisor PVS6`/`PVS5`), `HWVER`, `SWVER` (`"2025.09, Build 61845"`), `DEVICE_TYPE`, `DATATIME`, `dl_err_count`, `dl_comm_err`, `dl_skipped_scans`, `dl_scan_time` (unit unknown), `dl_untransmitted` (KRB says bytes, GINO says records: they conflict), `dl_uptime` (s), `dl_cpu_load` (load-average-like), `dl_mem_used` (KiB, guessed), `dl_flash_avail` (KiB), `panid` (number), `CURTIME`.
- **Production meter:** `ISDETAIL`, `SERIAL`, `TYPE` (`PVS5-METER-P`, even on PVS6), `STATE`, `STATEDESCR`, `MODEL`, `DESCR`, `DEVICE_TYPE`, `interface`, `production_subtype_enum`/`subtype` (`GROSS_PRODUCTION_SITE`), `SWVER`, `PORT`, `DATATIME`, `ct_scl_fctr`, `net_ltea_3phsum_kwh`, `p_3phsum_kw`, `q_3phsum_kvar`, `s_3phsum_kva`, `tot_pf_rto`, `freq_hz`, `i_a`, `v12_v`, `CAL0`, `origin`, `OPERATION`, `CURTIME`.
- **Consumption meter:** `TYPE` `PVS5-METER-C`; `consumption_subtype_enum`/`subtype` (`NET_CONSUMPTION_LOADSIDE` or `GROSS_CONSUMPTION_LINESIDE`). Newer firmware adds `i1_a`, `i2_a`, `v1n_v`, `v2n_v`, `p1_kw`, `p2_kw`, `neg_ltea_3phsum_kwh` and `pos_ltea_3phsum_kwh`.
- **Inverter:** `ISDETAIL`, `SERIAL`, `TYPE` (`SOLARBRIDGE`, even for Type G/H modules, which are Enphase-made), `STATE`, `STATEDESCR`, `MODEL`, `DESCR`, `DEVICE_TYPE`, `hw_version`, `interface`, `module_serial`, `PANEL`, `slave`, `SWVER`, `PORT`, `MOD_SN`, `NMPLT_SKU`, `DATATIME`, `ltea_3phsum_kwh`, `p_3phsum_kw`, `vln_3phavg_v`, `i_3phsum_a`, `p_mppt1_kw` (named `p_mpptsum_kw` on 2019 firmware), `v_mppt1_v`, `i_mppt1_a`, `t_htsnk_degc` (°C), `freq_hz`, `stat_ind` (always "0"), `origin`, `OPERATION`, `CURTIME`.

**Parsing rules**
- Every metric is a JSON string, so convert with `float()`. The exceptions are `panid`, `slave` and `parent` (integers) and `ISDETAIL` (boolean `true`).
- **Treat every field as optional.**
- `DATATIME` and `CURTIME` use `"YYYY,MM,DD,HH,MM,SS"` in **UTC**. The PVS clock can drift by about 10 minutes [KRB#125].
- Inverter `STATE "error"` is **normal at night and under heavy shade**. Error records may have no metrics and no `DATATIME` [GINO].
- **Pitfall:** hass-sunpower's "virtual production meter" adds up `p_mppt1_kw`, which is DC. For AC output use `p_3phsum_kw`.

**Legacy to varserver field mapping** [ESP-VC]

| Legacy | Varserver | Legacy | Varserver |
|---|---|---|---|
| `p_3phsum_kw` | `p3phsumKw` | `ltea_3phsum_kwh` | `ltea3phsumKwh` |
| `net_ltea_3phsum_kwh` | `netLtea3phsumKwh` | `vln_3phavg_v` | `vln3phavgV` |
| `neg_ltea_3phsum_kwh` | `negLtea3phsumKwh` | `i_3phsum_a` | `i3phsumA` |
| `pos_ltea_3phsum_kwh` | `posLtea3phsumKwh` | `p_mppt1_kw` | `pMppt1Kw` |
| `q_3phsum_kvar` | `q3phsumKvar` | `v_mppt1_v` | `vMppt1V` |
| `s_3phsum_kva` | `s3phsumKva` | `i_mppt1_a` | `iMppt1A` |
| `tot_pf_rto` | `totPfRto` | `t_htsnk_degc` | `tHtsnkDegc` |
| `freq_hz` | `freqHz` | `SERIAL` | `sn` |
| `ct_scl_fctr` | `ctSclFctr` | `MODEL` | `prodMdlNm` |
| `v12_v`, `v1n_v`, `v2n_v` | `v12V`, `v1nV`, `v2nV` | `DATATIME` | `msmtEps` (ISO UTC) |
| `i1_a`, `i2_a`, `p1_kw`, `p2_kw` | `i1A`, `i2A`, `p1Kw`, `p2Kw` | `i_a` (production meter) | from `i3phsumA` |

- **No varserver equivalent:** `STATE`/`STATEDESCR` and the `dl_*` KiB fields. ha-esunpower simply hardcodes `STATE "working"`.

---

## 2. Data dictionary

**Where the labels come from**
- Current SunStrong App Store screenshots [APP].
- 2022 mySunPower screenshots [SR-SCR, SR-AN, SR-PAN]. That is the same app before the rebrand; check that the current wording matches.
- **Only two app labels are tied to PVS variables by SunStrong itself:** "Net Grid Usage (Import/Export)" = Δ`net_en`, and "Home Consumption" = Δ`site_load_en` [P#23]. Every other source mapping below is our reasoning from field definitions.

| App label (exact wording) | Plain-language definition | Units | Source field(s) | Derivation | Granularity |
|---|---|---|---|---|---|
| `SOLAR` (Home) | Power the panels are making right now. | kW, 1 decimal (some screenshots show whole numbers) | `/sys/livedata/pv_p`; fallback: `p`-meter `p3phsumKw` | direct | PVS livedata about 1 s (WebSocket); refresh under HTTP polling unverified; meter fallback every 5 min |
| `GRID` (Home) | Power moving between the house and the utility right now. The words say which way: buying from or sending to the grid. | kW, shown as a positive number plus a direction | `/sys/livedata/net_p` (+ import, - export); fallback: `c`-meter `p3phsumKw` (net sites only) | number shown = abs(net_p); direction = buying if > 0, sending if < 0 [inferred from one screenshot: 8.5 kW SOLAR = 8.1 kW GRID + 0.4 kW HOME USAGE while exporting] | as above |
| `HOME USAGE` (Home) | Power the house is using right now, from all sources combined. | kW | `/sys/livedata/site_load_p` | = pv_p + net_p (+ ess_p on battery sites); exact in F6 and F12 | as above |
| `BATTERY` (Home, battery sites only) | Power going into or coming out of the home battery. | kW, positive plus a direction | `/sys/livedata/ess_p` (+ discharging) | abs(ess_p) plus direction | as above. `"nan"` on PV-only sites [medium] |
| `Right now` (Home header) | How recent the reading is. | time | `/sys/livedata/time`; device `msmtEps` | Always show "Last updated <local time>". The app's design shows an "as of" time when it has had no data for about 20 min [PAT] | n/a |
| Status sentence (Home). Known verbatim: "Solar is powering your home and exporting to the grid." / "Your home is being powered by the battery." / "Storage is powering your home." / "Solar and storage are powering your home and exporting to the grid." | A one-line summary of where power is flowing. | text | signs of pv_p, net_p, ess_p | Our own rules. The app has about 10 flow states [PAT] and the full set of sentences is unknown, so write our own wording for the rest | live |
| `Solar Production` (Analyze) | Energy the panels made over the chosen day, month, year or lifetime. | kWh, 1 decimal | `/sys/livedata/pv_en`; cross-check `p`-meter `netLtea3phsumKwh` | pv_en(end) - pv_en(start) [inferred; pv_en equals the meter's netLtea in F6/F7] | any period of one poll or longer. The app's Day view is hourly |
| `Home Consumption` (Analyze) | All the energy the house used, including solar it used directly. Not the same number as the utility bill [CERTA-BILL]. | kWh | `/sys/livedata/site_load_en` | Δsite_load_en [SunStrong-confirmed, P#23]. Must equal Solar Production + Net Grid Usage + Net Storage Usage | as above |
| `Net Grid Usage (Import)` / `Net Grid Usage (Export)` (Analyze) | Over the period: did the house buy more than it sent back (Import), or send back more than it bought (Export)? And by how much. | kWh, signed: + import, - export | `/sys/livedata/net_en`; cross-check `c`-meter `netLtea3phsumKwh` | Δnet_en [SunStrong-confirmed, P#23]. "(Import)" when > 0, "(Export)" when < 0. The label flip is confirmed [SR-SCR, APP] | as above |
| `Net Storage Usage (Charge)` (Analyze, battery only) | Net energy put into the battery (shown negative) or taken out of it. | kWh, signed | `/sys/livedata/ess_en` | Δess_en; negative = net charge [inferred from the site_load identity and the app's "-1.8 kWh (Charge)"]. A "(Discharge)" label has never been observed | as above |
| `Solar Produced` (Analyze hour detail) | Energy made in that hour. | kWh | `pv_en` | Δ over the hour | hourly |
| `Home Usage` (hour detail) | Energy the house used in that hour. | kWh | `site_load_en` | Δ over the hour | hourly |
| `Exported to Grid` / `Imported from Grid` (hour detail) | Energy sent to, or bought from, the utility in that hour. | kWh, shown positive | `net_en`. Gross alternative: `c`-meter `negLtea3phsumKwh` (export) / `posLtea3phsumKwh` (import) | abs(Δnet_en), labeled by sign [inferred: the app shows only one of the two rows per hour, which suggests net] | hourly |
| `Battery Charged` / `Battery Discharged` (hour detail) | Energy into or out of the battery in that hour. | kWh | `ess_en` | abs(Δess_en), labeled by sign | hourly |
| `Energy Mix` (card heading "Energy Mix for <period>:") | Solar made, as a share of what the house used. Over 100% means the panels made more than the house used. | % | derived | Solar Production / Home Consumption x 100. Two screenshot data points support this: 160 (15.0/9.4) and 73% (1453.3/1983.9) [APP, SR-AN] | per period |
| `Lifetime` (Analyze range tab) | Totals since the system started. | kWh | current values of `pv_en`, `site_load_en`, `net_en`, `ess_en` | the counter value itself [unverified that the app's Lifetime equals the device counters] | n/a |
| (no app label) Gross grid import / gross export | Total bought from, and total sent to, the utility. | kWh | `c`-meter `posLtea3phsumKwh` / `negLtea3phsumKwh` | Δ over the period. Only meaningful on NET_CONSUMPTION_LOADSIDE sites. "KWh To Home"/"KWh To Grid" are Home Assistant labels, not app labels | 5 min |
| `Total Energy (kWh)` (Panels table; each tile shows kWh) | Energy each panel made today. | kWh per panel | `/sys/devices/inverter/{i}/ltea3phsumKwh`, keyed by `sn` | Δ since local midnight | 5 min |
| Panel power tile (W) / `TOTAL POWER` (Panels, Power view) | How hard each panel is working at a given moment. | W per panel; kW for the total | inverter `p3phsumKw` (AC) | x1000 for watts; total = sum of p3phsumKw. The app's time-lapse uses each panel's average power per hour [SPFAQ] = Δltea over the hour | 5 min |
| `PANEL SERIAL #` | The panel's ID. | text | inverter `sn` | n/a | n/a |
| Panel status `Green` / `Grey` / `Orange` / `Red` | See Section 3. | n/a | derived | Section 3 | n/a |
| Battery % (SunVault battery graphic) | How full the battery is. | % | `/sys/livedata/soc` or ESS `customerSocVal` | x100 (both are 0-1 fractions) | live / 5 min |
| `CHARGE RESERVED:` ("*SunVault will not discharge below this level") | The battery won't go below this. | % | `/ess/config/dcm/control_param/min_customer_soc` | x100. Read only | n/a |
| `BATTERY MODE:` (`SELF-SUPPLY`, `COST SAVINGS`, Reserve) | How the battery is being used. | text | ESS `opMode`; `/ess/config/dcm/mode_param/control_mode` | SELF_CONSUMPTION -> Self-Supply, ENERGY_ARBITRAGE -> Cost Savings, BACKUP_ONLY -> Reserve [KOL] [medium] | 5 min |
| `BATTERY STATUS:` (`READY`, `POWERING HOME`) | Battery state. | text | **no documented source field** | [unverified] Do not implement until observed | n/a |
| Backup hours/minutes remaining (SunVault tab during grid outage; exact label not captured) | How long the battery could run the house. | minutes, shown as h:mm | `/sys/livedata/backupTimeRemaining` | direct | live |
| `System is communicating via:` (Profile). Values: WiFi, Ethernet, Power-Line Communication, Cellular, Communication Down, Unknown | How the PVS reaches the internet. | text | `/sys/info/active_interface`, `/net/*/state`, `/sys/toggle_cell/*` | Mapping unknown; observe on the device | n/a |
| Savings card rows: "estimated cost savings", "Tons CO2 emissions avoided", "Trees planted and fully grown", "Miles not driven", "Gallons not used" | Estimated money and environmental benefit. | $, tons, counts | none available locally | The sources give no formulas or factors. These labels come from a 2022 screenshot and may not exist in the current app. Skip unless we choose and document our own factors | n/a |

**Fields with no app label** (for an optional "Details" page, using our own labels):
- Per panel: heatsink temperature (°C), DC voltage/current/power, AC voltage, frequency.
- Gateway: uptime, CPU/RAM/flash %, flash wear.

**Rules and caveats**
- The identity Home Consumption = Solar Production + Net Grid Usage + Net Storage Usage holds in real app data: 34.3 - 8.8 + 3.7 = 29.2, and 1453.3 - 70.1 + 600.6 ≈ 1983.9 [SR-SCR, SR-AN].
- **Do not use the 5/19/25 marketing screenshot as a test oracle.** Its numbers (55.2 - 4.0 - 46.7 ≠ 10.4) look made up.
- **No consumption meter:** the app shows solar only [PAT, SSM-HC]. Hide Home, Grid and Energy Mix. What livedata `net_*`/`site_load_*` contain without CTs is unknown.
- **GROSS_CONSUMPTION_LINESIDE sites:** the `c` meter may measure the whole home load, so grid = consumption - production [low]. Prefer livedata, which the PVS computes itself. Confirm the subtype once (Section 7).
- **CT installation errors are real.** The pypvs #23 reporter found "the CTs were clamped in the wrong spots". Validate our numbers against the app's free "Right now" values.
- **App granularity, for comparison:**
  - "Right now" covers the past 5 min [PAT].
  - The SunStrong cloud history is hourly; the 5- and 15-minute intervals no longer return data [SG1888] [medium].
  - Our logger can be finer than the app.
- **Gaps in the UI:** draw gaps as gaps, never as zero. When a gap's energy was recovered from counters, show it as one lump labeled "estimated".

---

## 3. Per-panel data

**What we can show per panel** (keyed by `sn`; data updates every 5 min, only in daylight):
- Today's energy (Δ`ltea3phsumKwh` since local midnight).
- Current AC power (`p3phsumKw`, in W).
- Last-report time (`msmtEps`).
- Lifetime kWh.
- Model (`prodMdlNm`).
- Technical details: DC V/A/kW, AC V/A, Hz, heatsink °C.
- Values we compute: 7-day average daily kWh, peak power and its time, hourly average power. The cloud exposes `sevenDayAverage` and `peakPowerProduction` per panel, which suggests the app shows these [BOD] [inferred].

**What we cannot show from the local API:**
- The panel layout map: there are no x/y/azimuth values locally [P#31].
- A status field: none exists [P#30].
- Panel SKU and inverter firmware version: these are only in legacy `devices/list` (`PANEL`, `SWVER`).
- The dashboard therefore draws the panels as a grid of tiles in panel-number order, shaded on a color ramp (`solar_monitor/static/js/panels.js`). The grid is not the real roof layout.

**App status vocabulary**, from SunPower's own FAQ [SPFAQ] [high]:
- **Green:** "operating as normal".
- **Grey:** "temporarily not producing power or has temporarily stopped communicating". This "is normal. Please allow 48 hours".
- **Orange:** "stopped communicating" with the PVS.
- **Red:** "stopped producing power".
- Panels report only in daylight, so grey or blank panels at night are normal.

**Flagging logic.** This is our own design. The app's real logic lives in the cloud and is unknown. All thresholds below are adjustable starting points, not sourced values.

1. **Judge panels only while the system is producing:** `pv_p` (or `p`-meter `p3phsumKw`) is clearly above zero, and at least half of the known inverters have a recent `msmtEps` (within 15 min of the newest one).
   - At night, show every panel as "Resting (night)". Never alarm.
   - Legacy `STATE "error"` and missing inverters at night are normal [GINO, ESP#41].
2. **Sunrise grace period:** inverters come online one by one over several polls [ESP#57]. Do not flag anything until roughly 1 hour after production starts.
3. **A missing inverter** (absent from the response while its peers report): treat it as offline. Keep its last lifetime kWh and set its power to 0.
   - Do not drop it from per-panel totals, and never sum a partial set of inverters to get system production.
4. **Not communicating:** during producing hours, `msmtEps` is stale or the inverter is absent while peers are fresh. Show **Grey** at once. Escalate to **Orange** if it lasts 48 h, matching SunPower's "allow 48 hours". The patent's ICE error uses 24 h [PAT].
5. **Not producing:** data is fresh but `p3phsumKw` is about 0 (or today's Δltea is about 0) while peers produce. Escalate to **Red** after 24 h of producing hours. The patent's device-down error uses 0 kW for 24 consecutive hours [PAT].
6. **Underperforming** (no app color; show as a gentle note, not a color): daily kWh well below the panel's own 7-day average, or below the median of same-model peers, on several consecutive days.
   - Compare each panel mainly with its own history, because shading and orientation cause legitimate differences between panels.
7. **Do not flag:**
   - Noon power plateaus. Output is capped by the micro-inverter rating (for example 349 VA for the IQ7AS behind Type G).
   - Heatsink temperature. No threshold source exists.
8. **Bad-read guard:** if a lifetime counter drops below 10% of its previous value (and the previous value was > 1.0), discard the sample [ESP-SEN; the "briefly reports 0" observation comes from a single changelog line].
9. **Always use AC (`p3phsumKw`) for production.** `pMppt1Kw` is DC and runs about 3% higher.
10. **Legacy `STATE`**, if read at all, is only a supporting signal. It reports "error" in low light.

---

## 4. Network and outage behavior

### 4.1 If the Wi-Fi goes down, what happens?

- **Solar production:** it keeps going. SunPower: "Solar production is independent of the monitoring device" and "Even without online monitoring, your solar system continues to produce power as normal" [SP-WIFI] [high].
- **A utility power outage is different.** Grid-tied systems without a SunVault shut down for safety and restart on their own when power returns [medium; the SunPower FAQ pages now return 404]. The router, PVS and logger probably lose power too [inferred].
- **The PVS keeps measuring.** It buffers data it has not yet sent to the cloud (legacy `dl_untransmitted`; a local SQLite store per [KOL]).
  - Buffer capacity and retention are undocumented. The only evidence is a 2017 anecdote in which "27 days worth of data repopulated" [low].
  - **That buffer cannot be read locally.** No history endpoint is documented [CSV6, LAPI] [medium].
- **Cloud app:** it stops updating. Free cellular backup ended in 2025; the date conflicts between April 15, 2025 [SSM-CELL] and July 8, 2025 in a third-party post.
- **Our logger:**
  - If the LAN path is down, it cannot poll, and a gap is recorded.
  - If only the internet link drops while the LAN stays up, local polling should keep working [inferred: the API is served on the PVS's Ethernet and Wi-Fi interfaces [LAPI]; SunStrong never says explicitly that it works without internet].
  - After reconnecting, the lifetime counters give the **total** energy for the gap, but not how it was spread over time [medium]. Never zero-fill a gap.
- **Reconnecting:** the PVS rejoins Wi-Fi on its own after router or access-point reboots, without being set up again ("after a couple minutes later they come back online") [ESP#57, ESP#103] [medium].
  - Scheduled router reboots cause gaps, and in one Home Assistant install they corrupted daily statistics [ESP#103]. Turn off scheduled reboots if any are configured.

### 4.2 Does the IP address need resetting?

- **Not after an ordinary outage.** The PVS rejoins by itself.
- **The address can change, though.** It comes from the router's DHCP [ESP-TS], and leases may change without a reservation. Fix this with a DHCP reservation (4.4).
- **When to re-run the app's Wi-Fi setup:** only if the SSID, the password or the router changes [PW].
- The logger handles address changes by looking up `PVS_MAC` or scanning the local subnet for a PVS with the configured serial (Section 5.7).

### 4.3 Guest-network isolation, and how to fix it

**The facts**
- Most home routers isolate guest devices from the main network and from each other, on a separate subnet.
- Many consumer routers have no switch to turn off guest isolation and no VLANs.
- So a computer on the main network cannot reach the PVS. **Moving the logger onto the guest network does not help either**, because guest devices are isolated from each other.
- The SunStrong app works from either network, because the PVS only needs outbound connections on ports 80, 443 and 8883 [P#35].

**Fix A (recommended): move the PVS to the main network over Wi-Fi**
- Official steps:
  1. Open SunStrong Connect, go to Profile, then **Wi-Fi Settings** (or tap **Reconnect System** on Home).
  2. Allow location access and tap "Found It".
  3. Stand within 6 ft of the PVS, tap **Detect Device**, and allow Bluetooth.
  4. Tap **Connect**, then **Connect Wi-Fi**.
  5. Choose the main SSID and enter its password.
  6. "Wait up to 15 minutes for the connection to finalize." [SP-WIFI] [high]
- Wi-Fi management stays free without Premium [SSM-HC].
- **Installer-tested variant** [CERTA-WIFI]:
  - Turn the PVS breaker off for at least 10 s, then wait about 1 min for the green LED.
  - Put the phone in Airplane Mode with Wi-Fi on.
  - In the app, accept the Bluetooth pairing and "Join" the temporary `SunPower#####` network when prompted.
  - Check status after about 15 minutes. Normal reporting may take "a day or two".
- **2.4 GHz only:** "WiFi connections are only supported over 2.4GHz" [SSM-CELL]. If the router combines bands under one name, use its temporary 2.4 GHz-only ("legacy devices") option while the PVS joins.
- **WPA3:** suspected once as a cause of PVS connection drops, but unconfirmed [ESP#78] [low]. If joining fails, check the router's security mode.
- **Verify afterwards:** from the computer that runs the app, connection-test step 2 should return the serial.
  - Do not use `/sys/info/ssid` to confirm the move. It reports the PVS's own hotspot, not the network it joined (bzyx, P#19).

**Fix B: Ethernet from the PVS to the router or a switch**
- Officially supported [SSM-CELL].
- Owners report the local API being unreliable over Ethernet, especially with the USB-Ethernet adapters on newer PVS6 units: "The PVS may stop responding to API requests despite being pingable" [ESP-TS, ESP#50] [medium].
- **Never run Wi-Fi and Ethernet uplinks at the same time.**

**Not recommended: the LAN1 installer port (172.27.153.1)**
- It runs its own DHCP server. "DO NOT PLUG THIS INTO YOUR LAN!!!" [KRB].
- Using it needs an isolated network segment and a machine connected to both networks. Most consumer routers have no VLANs to make that easy.

**Ports needed from the logger to the PVS:** TCP 443 only. The app does not use port 80 or the WebSocket port 9002.

### 4.4 DHCP reservation on the router

- **Steps:** in the router's app or admin page, find the DHCP or IP reservations setting, pick the PVS from the connected devices (or enter its MAC and an IP), and save.
- Do this **after** the PVS has joined the main network. Some routers do not allow reservations for guest devices, and it does not matter once the PVS is moved.
- **Which device to reserve:** the PVS's Wi-Fi client, as the router lists it. ha-esunpower says it appears in the DHCP list "with a name like PVS6 or similar".
  - `/sys/info/lmac` is the LAN0 port's MAC and may differ from the Wi-Fi MAC [CSV6].
  - The SunPower OUI is 00:22:F2 [OUI]. Whether the Wi-Fi MAC also uses it is unverified.
- Community reports (not confirmed) say that changing a router's DHCP range clears existing reservations.
- **In our config, use the reserved IP, not `pvs.local`.** Every PVS uses the same `pvs.local` hostname [PH#19].

---

## 5. Logger recommendations

### 5.1 Polling plan

**Main cycle: every 300 s.** Start it about 30-60 s after each :00/:05 mark, since inverter and meter values refresh only every 300 s whatever the poll rate [P#53, PH-R] [high]. The logger uses 45 s. Each cycle:
1. Make sure we have a session (5.6).
2. Livedata: `GET /vars?match=/sys/livedata/&fmt=obj`. (The original plan used a named cache here. Not used: `check_allowed_request` refuses `cache=`.)
3. Meters: `match=/sys/devices/meter/&fmt=obj`.
4. Inverters: `match=/sys/devices/inverter/&fmt=obj`. A 400 with `0x0040` means none are reporting, which is normal at night.
5. Gateway: `name=/sys/info/uptime,/sys/info/sw_rev,/sys/info/sys_type,/sys/info/cpu_usage,/sys/info/ram_usage,/sys/info/flash_usage`. If the request returns 400, fall back to one name per request.
6. ESS and transfer switch: only if they were found when we first probed. Re-probe now and then; pypvs backs off from 60 s up to 1800 s [PVSPY]. Not used: the logger does not read them.

**Other reads**
- `flashwear_type_b`: PVS6 only, once a day, on its own request with the 15 s timeout. Not used: the logger does not read it.
- **Optional faster livedata** (every 60 s): not used. It would only be worth it after confirming that livedata actually refreshes under HTTP polling (Section 7).

**How hard to poll**
- SunStrong: no faster than "once every few seconds" [LAPI].
- Integration defaults are 60 s (pvs-hass) and 300 s (ha-esunpower).
- Community reports, unanswered by SunStrong, link frequent polling to nightly PVS reboots [P#49] [low].
- Heavy polling of the old API was linked to failed cloud uploads and flash wear [KRB].
- **Run one client only.** Do not also run a Home Assistant integration against the same PVS.

### 5.2 What to store

- **Every poll:** logger UTC time, host IP, PVS serial, `sw_rev`, `uptime`, outcome or error, and the **raw response bodies** (compressed). Keeping the raw bodies means parsers can be fixed and data re-derived after a firmware change.
- **Livedata rows:** `time` (PVS) and poll time, `pv_p`, `net_p`, `site_load_p`, `ess_p`, `soc`, `backupTimeRemaining`, `midstate`, and the **cumulative counters** `pv_en`, `net_en`, `site_load_en`, `ess_en`.
- **Meter rows,** per `sn`: all fields, including the **counters** `posLtea3phsumKwh`, `negLtea3phsumKwh` and `netLtea3phsumKwh`.
- **Inverter rows,** per `sn`: all fields, including the **counter** `ltea3phsumKwh`.
- **Deduplication:** device rows by (`sn`, `msmtEps`); livedata rows by `time`.
- **Events:** reboot detected, firmware changed, IP changed, gap start/end, bad read rejected, feature appeared/disappeared.
- **Storage:** SQLite from the Python standard library is enough [recommendation].
- **Time:** store all times in UTC. `msmtEps` is `%Y-%m-%dT%H:%M:%SZ` [INV]; livedata `time` is unix seconds (guard against ms).
- **Day boundaries:** compute them in the house's configured local time zone, DST-aware. The app's "TODAY" means since local midnight [PAT].
- **Secrets:** never log the password or the session id.

### 5.3 Deriving energy, and handling gaps

- **Interval energy** is the difference in a cumulative counter between consecutive samples.
- **Hourly and daily buckets** use the samples on either side of each boundary.
- **Gaps:** intervals up to 25 minutes (`energy.GAP_SECONDS`) are spread over time like normal ones, so the PVS's nightly reboot of about 10 minutes is not flagged. A longer interval is a gap.
  - Its energy is the counter difference across the gap. History shows it as one lump in the hour data resumes, labeled "estimated". The money estimates spread it evenly over the hours it covers, also labeled "estimated", so it is priced at roughly the right time of day.
  - It cannot be split into a true time profile [medium]. Never zero-fill.
- **System production:** take it from `pv_en` or the `p` meter, **not** from summing inverter counters. Summing inverters dips and jumps at sunrise [ESP#57] [high]. Inverter counters are for per-panel views only.

### 5.4 Sanity rules for counters

- **Bad reads:** if `new < 0.1 * old` and `old > 1.0`, discard the sample and keep the last value [ESP-SEN].
- **Float jitter:** tiny decreases (about 0.0001 kWh) happen [ESP-CL]. Round derived values to 2 decimals.
- **Signed counters:** `net_en`, the `c` meter's `netLtea3phsumKwh` and `ess_en` can legitimately go down.
- **Production counters:** the `p` meter's net counter can "spin backwards" slightly at night [KRB]. Keep the raw value; clamp small negative production deltas to 0 for display [our choice].
- **Large lasting drops** (counter reset or replaced hardware): start a new counter epoch, log an event, and do not compute deltas across it.

### 5.5 Night, sunrise and reboots

- **Night:** inverters are missing (400) or stale. Both are normal [ESP#41, P#42]. Store nothing new for them, keep their last lifetime value, and record power as 0.
- **Nightly reboot:** systemd reboots the PVS every day at 07:00 UTC [KOL]. This is corroborated on 61846 [ESP#103]. A reboot takes 8-10 min [ESP-CL] [medium]. pypvs #42 also reports nightly reboots around 23:00-00:10.
- **Detecting a reboot:** `uptime` goes down.
- **Counters across reboots:** livedata `*_en` values held across two reboots in ha-esunpower's testing, a small sample [ESP-TS]. Verify this on our unit.

### 5.6 Re-authentication

- **React to failures:** on 401, 403 or 500 (or an empty or unparseable 200), log in once and retry once [FCGI, ESP-VC].
- **Log in ahead of time:** because sessions are about 300 s and polls are 300 s apart, start each cycle with a login if the last successful auth was more than about 240 s ago. If upstream session reuse applies, this is cheap [upstream-only].
- **Never assume a fixed session length** [P#14].
- **Cap and back off** when the varserver is stuck (1.3).

### 5.7 IP rediscovery

1. **Primary:** the router's DHCP reservation. Store the serial and the last known IP.
2. **On failure:** retry the same IP after 1, 2 and then 5 min. Expect outages of 8-10 min during reboots.
3. **After 3 min of failure:** scan the local subnet for hosts answering on port 443 and read each one's no-login identity (`solar_monitor/discover.py`). Like mDNS, this only works on the same subnet.
   - If `PVS_MAC` is set, first refresh the ARP cache (one empty UDP packet to each subnet address) and try the addresses it lists for that MAC; each must still pass step 4. The Wi-Fi and LAN MACs differ (4.4), so `PVS_MAC` must be the one in use.
   - mDNS (`_pvs6._tcp.local.`, instance "pvs vars", port 443 [PH#19]) is not used. Its TXT `serialnum` can carry another PVS's serial [PH#19, PH-CF].
4. **Before reusing a candidate address:** read `/sys/info/serialnum` without logging in and confirm it matches. Only then send credentials. This mirrors pvs-hass, which refuses to start on a serial mismatch [PH-CF].
5. Log an IP-change event, and show "PVS not reachable since <time>" in the UI.

### 5.8 Firmware-update risk

- **Updates happen without us.**
  - SunStrong pushes updates over the air, gradually, and some units do not receive them [P#35].
  - App 1.1.9 lets homeowners trigger an update [APP].
  - At 80% or more flash wear, updates stop [KRB#98].
- **Updates have broken local access before** [KOL, KRB#125]:
  - 61839 started requiring authentication for dl_cgi, without announcement.
  - 61840 and later added the varserver API.
  - 61845 turned the WebSocket off by default.
- **SunStrong's position:** "Use of this interface is at your own risk", and the variable list "is subject to change" [LAPI].
- **What the logger should do:**
  - Record `sw_rev` on every poll and raise an event when it changes.
  - Run a startup contract check: the expected variables exist and the auth flow works. On a failure, re-run detection (1.2).
  - Keep raw responses.
  - Keep fixture-based tests (`solar_monitor/dev/fixtures/`) so parsers can be fixed quickly.
- **No supported opt-out.** The only reported method is firewalling the PVS, which also kills cloud monitoring [P#35] [low]. Not recommended.

### 5.9 PVS health

- Store `cpu_usage`, `ram_usage`, `flash_usage` and `uptime` (the logger does not read `flashwear_type_b`).
- A worn-out eMMC leads to the "rainbow" LED state, in which the PVS will not boot [ESP-TS].
- Current firmware (61846 and later) moves logging to a RAM disk [ESP-TS] [medium].
- Keep polling slow.

---

## 6. Fixtures

Only the samples cited above are kept here, verbatim from their sources and under their original numbers. Every other sample can be found through the Source key URLs. The fixtures the tests and the practice PVS use are in `solar_monitor/dev/fixtures/`, with their provenance in its `README.md`.

**Before using them, note:**
- F6 and F7 use `cache=`, which this app never sends (see the note at the top).
- F7 is the outdated JSON-blob layout and contains a `...` line, so it is not valid JSON as-is.
- F12 is Python. It refers to the undefined constants `INVERTER_SAMPLE_SN`, `ESS_ANON_SN` and `SAMPLE_UNIX`.

**F6. livedata match with cache creation, then cached re-query (PVS6 with SunVault).** Source: LocalAPI.md [LAPI]
```text
$ curl ... "https://$ip/vars?match=livedata&fmt=obj&cache=ldata" | jq
{
  "/sys/livedata/time": "1751083263",
  "/sys/livedata/pv_p": "0.015622",
  "/sys/livedata/pv_en": "40747.871094",
  "/sys/livedata/net_p": "0.674694",
  "/sys/livedata/net_en": "6121.310059",
  "/sys/livedata/site_load_p": "1.876316",
  "/sys/livedata/site_load_en": "46378.703125",
  "/sys/livedata/ess_en": "-490.477997",
  "/sys/livedata/ess_p": "1.186000",
  "/sys/livedata/soc": "0.860000",
  "/sys/livedata/backupTimeRemaining": "570",
  "/sys/livedata/midstate": "2"
}

$ curl ... "https://$ip/vars?fmt=obj&cache=ldata" | jq
{
  "/sys/livedata/time": "1751083345",
  "/sys/livedata/pv_p": "0.023758",
  "/sys/livedata/pv_en": "40747.871094",
  "/sys/livedata/net_p": "0.653675",
  "/sys/livedata/net_en": "6121.330078",
  "/sys/livedata/site_load_p": "2.539433",
  "/sys/livedata/site_load_en": "46378.734375",
  "/sys/livedata/ess_en": "-490.463989",
  "/sys/livedata/ess_p": "1.862000",
  "/sys/livedata/soc": "0.860000",
  "/sys/livedata/backupTimeRemaining": "555",
  "/sys/livedata/midstate": "2"
}
```

**F7. LEGACY/OUTDATED meter and inverter JSON-blob variables from LocalAPI.md.** Current firmware uses the flat `/sys/devices/meter/{i}/{field}` layout; keep this only for field meanings. Source: LocalAPI.md [LAPI], here with made-up serial numbers
```text
$ curl ... "https://$ip/vars?match=meter/data&fmt=obj&cache=mdata" | jq
{
  "/sys/devices/11/meter/data": {
    "ctSclFctr": 50,
    "freqHz": 60.0150032,
    "msmtEps": "2025-06-28T04:10:00Z",
    "netLtea3phsumKwh": 40747.87,
    "p3phsumKw": 0.0158712063,
    "prodMdlNm": "PVS6M0400p",
    "q3phsumKvar": 1.25327051,
    "s3phsumKva": 1.26208436,
    "sn": "PVS6M90000001p",
    "totPfRto": 0.00977255497,
    "v12V": 248.283142,
    "vldFldMsk": "67174655"
  },
  "/sys/devices/12/meter/data": {
    "ctSclFctr": 300,
    "freqHz": 60.0150032,
    "i1A": 13.9226713,
    "i2A": 12.32792,
    "msmtEps": "2025-06-28T04:10:00Z",
    "negLtea3phsumKwh": 13600.36,
    "netLtea3phsumKwh": 6121.360000000001,
    "p1Kw": 0.316900551,
    "p2Kw": 0.16260837,
    "p3phsumKw": 0.479508936,
    "posLtea3phsumKwh": 19721.78,
    "prodMdlNm": "PVS6M0400c",
    "q3phsumKvar": -3.15799665,
    "s3phsumKva": 3.25863361,
    "sn": "PVS6M90000002c",
    "totPfRto": 0.196262509,
    "v12V": 248.283142,
    "v1nV": 124.040031,
    "v2nV": 124.243462,
    "vldFldMsk": "70239999"
  }
}

$ curl ... "https://$ip/vars?match=inverter/data&fmt=obj&cache=mdata" | jq
{
  "/sys/devices/21/inverter/data": {
    "freqHz": 60.01,
    "iMppt1A": 0.03,
    "ltea3phsumKwh": 686.5164000000001,
    "msmtEps": "2025-06-28T03:35:00Z",
    "pMppt1Kw": 0.00068,
    "prodMdlNm": "AC_Module_Type_H",
    "sn": "E00000000000001",
    "tHtsnkDegc": 24,
    "vMppt1V": 17.93,
    "vldFld2Msk": "1",
    "vldFldMsk": "8125",
    "vln3phavgV": 249.54
  },
  ...
  "/sys/devices/61/inverter/data": {
    "freqHz": 60.01,
    "iMppt1A": 0.04,
    "ltea3phsumKwh": 731.5522,
    "msmtEps": "2025-06-28T03:35:00Z",
    "pMppt1Kw": 0.00058,
    "prodMdlNm": "AC_Module_Type_H",
    "sn": "E00000000000002",
    "tHtsnkDegc": 24,
    "vMppt1V": 13.09,
    "vldFld2Msk": "1",
    "vldFldMsk": "8125",
    "vln3phavgV": 249.84
  }
}
```

**F12. pypvs unit-test sample payloads (anonymized real shapes): livedata PV-only and with ESS, inverter, production and net meters, ESS, MIDC, gateway.** Source: https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/tests/test_varserver_models.py
```python
INVERTER_SAMPLE = {
    "freqHz": 59.98,
    "i3phsumA": 1.21,
    "iMppt1A": 5.4,
    "ltea3phsumKwh": 2843.847168,
    "msmtEps": "2026-04-10T11:30:00Z",
    "p3phsumKw": 0.29659,
    "pMppt1Kw": 0.25992,
    "prodMdlNm": "AC_Module_Type_E",
    "sn": INVERTER_SAMPLE_SN,
    "tHtsnkDegc": 29,
    "vMppt1V": 48.09,
    "vln3phavgV": 244.070007,
}
GATEWAY_SYS_INFO_ANON = {
    "/sys/info/model": "PVS6 ",
    "/sys/info/hwrev": "6.02 ",
    "/sys/info/sys_type": "Storage ",
    "/sys/info/sw_rev": "2025.01.01.90001",
    "/sys/info/uptime": 14042.9,
    "/sys/info/lmac": "02:aa:bb:cc:dd:01",
    "/sys/info/ram_usage": 7,
    "/sys/info/flash_usage": 73,
    "/sys/info/cpu_usage": 6,
}
METER_PRODUCTION_ANON = {
    "msmtEps": "2026-04-10T11:30:00Z",
    "sn": "PVS6M90000001p",
    "prodMdlNm": "PVS6M0400p",
    "ctSclFctr": 100,
    "freqHz": 59.988712,
    "i1A": 0.0,
    "i2A": 0.0,
    "negLtea3phsumKwh": 0.0,
    "netLtea3phsumKwh": 11991.549805,
    "p1Kw": 0.0,
    "p2Kw": 0.0,
    "p3phsumKw": 2.972999,
    "posLtea3phsumKwh": 0.0,
    "q3phsumKvar": 0.184966,
    "s3phsumKva": 2.982468,
    "totPfRto": 0.996842,
    "v12V": 243.58197,
    "v1nV": 0.0,
    "v2nV": 0.0,
}
METER_NET_ANON = {
    "msmtEps": "2026-04-10T11:30:00Z",
    "sn": "PVS6M90000002c",
    "prodMdlNm": "PVS6M0400c",
    "ctSclFctr": 100,
    "freqHz": 59.988712,
    "i1A": 5.867875,
    "i2A": 6.082969,
    "negLtea3phsumKwh": 5842.859863,
    "netLtea3phsumKwh": -5842.830078,
    "p1Kw": -0.711292,
    "p2Kw": -0.738008,
    "p3phsumKw": -1.449301,
    "posLtea3phsumKwh": 0.01,
    "q3phsumKvar": -0.101444,
    "s3phsumKva": 1.455515,
    "totPfRto": -0.995831,
    "v12V": 243.58197,
    "v1nV": 121.751556,
    "v2nV": 121.830658,
}
TRANSFER_SWITCH_ANON = {
    "msmtEps": "2026-04-10T11:30:00Z",
    "sn": "MIDC-TEST-UNIT-01",
    "prodMdlNm": "SunPower MIDC",
    "midStEnum": "MID_STATE_CLOSED",
    "pvd1StEnum": "PVD_STATE_CLOSED",
    "tDegc": 28.0,
    "v1nGridV": 122.41333,
    "v1nV": 122.519333,
    "v2nGridV": 122.514664,
    "v2nV": 122.414665,
    "vSpplyV": 11.237206,
}
ESS_ANON = {
    "msmtEps": "2026-04-10T11:30:00Z",
    "sn": ESS_ANON_SN,
    "prodMdlNm": "SPWR-Equinox-model",
    "chrgLimitPmaxKw": 10.762,
    "customerSocVal": 0.59,
    "dischrgLimPmaxKw": 10.004,
    "maxTBattCellDegc": 30.059999,
    "maxVBattCellV": 3.28275,
    "minTBattCellDegc": 2.33,
    "minVBattCellV": 3.27965,
    "negLtea3phsumKwh": 7492.96582,
    "opMode": "ENERGY_ARBITRAGE",
    "p3phsumKw": 0.326787,
    "posLtea3phsumKwh": 5672.499023,
    "socVal": 0.65,
    "sohVal": 1,
    "tInvtrDegc": 36.619999,
    "v1nV": 122.489265,
    "v2nV": 122.489265,
    "vBattV": 52.445,
}
LIVEDATA_ANON = {
    "/sys/livedata/time": SAMPLE_UNIX,
    "/sys/livedata/pv_p": 2.971486,
    "/sys/livedata/pv_en": 11992.030273,
    "/sys/livedata/net_p": -1.44736,
    "/sys/livedata/net_en": -5843.060059,
    "/sys/livedata/site_load_p": 1.524126,
    "/sys/livedata/site_load_en": 6148.970215,
    "/sys/livedata/ess_en": "nan",
    "/sys/livedata/ess_p": "nan",
    "/sys/livedata/soc": "nan",
    "/sys/livedata/backupTimeRemaining": 0,
    "/sys/livedata/midstate": 2,
}
LIVEDATA_WITH_ESS_ANON = {
    "/sys/livedata/time": SAMPLE_UNIX,
    "/sys/livedata/pv_p": 0.014,
    "/sys/livedata/pv_en": 24890.25,
    "/sys/livedata/net_p": 0.015,
    "/sys/livedata/net_en": -8750.0,
    "/sys/livedata/site_load_p": 0.382,
    "/sys/livedata/site_load_en": 14500.0,
    "/sys/livedata/ess_en": -1800.5,
    "/sys/livedata/ess_p": 0.35,
    "/sys/livedata/soc": 0.575,
    "/sys/livedata/backupTimeRemaining": 1100,
    "/sys/livedata/midstate": 2,
}
# SAMPLE_UNIX = epoch of 2026-04-10T11:30:00Z
```

---

## 7. Unknowns to observe on the real device

Questions still open. Answer them from the raw responses the logger keeps or the readings `python3 -m solar_monitor.check` saves, never by sending anything but the reads the app already makes.

1. **Consumption meter subtype:** NET_CONSUMPTION_LOADSIDE or GROSS_CONSUMPTION_LINESIDE? Varserver does not expose this. Infer it from whether `c`-meter `p3phsumKw` goes negative while exporting and `negLtea3phsumKwh` grows. Are the CTs placed correctly? Compare our numbers with the app.
2. **Livedata refresh under HTTP polling with the WebSocket telemetry off:** do `/sys/livedata/time` and the values change between polls?
3. **Session behavior:**
   - The actual timeout.
   - Whether logging in again returns the same session id.
   - Which status an expired session returns (401, 403, 500, or an empty 200).
4. **TLS certificate** subject, issuer and expiry, and whether it changes across reboots or firmware updates.
5. **Inverters at night:** are they absent every night, or only after a nighttime reboot? Are stale entries returned with an old `msmtEps`? How long does it take for all of them to report after sunrise?
6. **Nightly reboot:** does it happen at 07:00 UTC on this unit's firmware, and how long is the outage (watch `uptime`)? Do livedata `*_en` counters hold across reboots?
7. **Counter cross-checks:**
    - Does `pv_en` equal `p`-meter `netLtea3phsumKwh`?
    - Does `net_en` equal `c`-meter `netLtea3phsumKwh`?
    - Do our daily Δ`site_load_en`, Δ`pv_en` and Δ`net_en` match the app's Home Consumption, Solar Production and Net Grid Usage? (Analyze needs Premium. If it is not available, compare the free "Right now" kW values.)
8. **`midstate` integer meanings** (2 seen).
9. **Network identity:**
    - The PVS's Wi-Fi MAC as the router lists it, whether it uses OUI 00:22:F2, and the DHCP hostname.
    - What `/sys/info/active_interface` reports on Wi-Fi (`wan0` appears in the fixtures).
    - How `/net/*/state` maps to the app's "System is communicating via:" values.
10. **Polling load:** watch `uptime`, `cpu_usage` and reboot frequency over the first weeks at the 300 s poll rate.
11. **App wording in the user's current app version:**
    - Does "(Discharge)" appear?
    - Bucket sizes for Month, Year and Lifetime.
    - Confirm the Energy Mix formula.
    - Does the Savings card exist, and with what labels?
    - Labels on the Panels detail screen.
    - Is "Exported to Grid" per hour net or gross?
    - Which views are paywalled?
