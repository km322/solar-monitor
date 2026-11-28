# PVS Local Monitoring: Design Brief

**Scope.** This brief covers three things: (1) a Python connection test, (2) a 24/7 logger, and (3) a web UI for parents that uses SunStrong Connect's names and definitions but does not copy the app's look.

**Inputs.** It is based on four research topics, each checked by an adversarial verifier. Where a verifier corrected a claim, the corrected version is used. There were no outright refuted claims to drop.

**Confidence labels used throughout:**
- **[high] / [medium] / [low]**: confidence in the source.
- **[inferred]**: our own reasoning from facts we cite.
- **[upstream-only]**: comes from the tjmonk `fcgi_*` source code that the PVS web stack appears to be built on. Not confirmed on PVS firmware.
- **[unverified]**: could not be confirmed.

## 0. Current blocker (read first)

At the start of the project, the PVS was on the router's **guest** Wi-Fi and the Mac was on the main network. (It has since been moved to the main network.)

Most home routers isolate guest devices from the main network and from each other, and give them a different subnet. That means:

- The Mac cannot reach the PVS.
- A logger placed on the guest network could not reach it either.
- mDNS discovery does not cross this boundary.

**Until the PVS is moved to the main network (Section 4.3), the connection test is expected to fail.** The test must recognize this case and print a specific explanation, not a generic timeout.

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
- **Never call any write or commissioning endpoint.** The only write this project might ever make is `set=/sys/telemetryws/enable=1`, for the optional WebSocket in 1.7.

### 1.2 Detection and the connection-test sequence

1. **Can we reach it?** Open a TCP connection to `<host>:443` with a 5 s timeout.
   - On failure, print something like: "Cannot reach the PVS at `<host>`. If the router app shows the PVS on the guest network, move it to the main network (Section 4.3). Guest networks usually isolate devices."
   - Also print the Mac's IPv4 address. If it is in a different range from the PVS address shown in the router app, the two are on different subnets.

2. **Who is it? (no login)**
   - Request: `GET https://<host>/vars?name=/sys/info/serialnum,/sys/info/model,/sys/info/sw_rev,/sys/info/hwrev,/sys/info/lmac`.
   - All five variables were returned without login on a real PVS6 [P#40].
   - Upstream, `name=` is all-or-nothing: one unknown name fails the whole request [upstream-only]. If you get a 400, fetch the names one at a time.
   - Strip whitespace from `model`. `"PVS6 "` has been seen [PVSPY tests].

3. **Build-number cross-check (no login, optional)**
   - Request: `GET http://<host>/cgi-bin/dl_cgi/supervisor/info`. Read `supervisor.BUILD` (an integer on PVS6), `SWVER`, `MODEL` and `SERIAL` [KRB#125, ESP-CF].
   - PVS5 has no `BUILD`. Parse it from `SWVER` instead (`"2025.11, Build 5412"`).
   - One PVS5 on build 5408 returned `{}` here [KRB#125, verifier correction].
   - dl_cgi.md lists this endpoint under both "Open" and "Requiring authentication" [DLCGI].

4. **Get the build number.** Use `BUILD` if present. Otherwise take the last dotted segment of `sw_rev`: `2025.09.04.61845` gives 61845, and `0.0.25.5412` gives 5412 [inferred; ha-esunpower `parse_build_number` handles the integer, `Build NNNN` and dotted forms].

5. **Decide which API to use:**
   - **PVS6 build >= 61840, or PVS5 build >= 5408:** use varserver (the main path in this brief).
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
- `GET /vars?<query>`, or `POST /vars` with the same query string as the body [VARSR]. pypvs always uses POST [FCGI].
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
| `tags=` | One tag spec (for example `livedata`) | SunStrong gives no example. Not needed |
| `set=` | `name=value[,...]` | Writes a value. Only ever `/sys/telemetryws/enable=1` |
| `fmt=` | `obj` or `list` (first letter, any case) | Default is list. An unknown letter returns 400 |
| `cache=` / `clearcache=` | A cache id | See caching below |
| `instance=` | n/a | Upstream only, undocumented by SunStrong |

**pypvs bug**
- At HEAD `bee41e6`, pypvs joins POST parameters with `""` instead of `&`, which would produce bodies like `match=inverterfmt=obj`. Issue #54 was closed but the code did not change [P#54].
- It causes no harm today because pypvs only sends one parameter at a time.
- If we use pypvs at all, do not rely on it for multi-parameter calls such as `cache=`. Recommendation: write a small client with the standard library.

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
- Rules for us:
  - Use distinctive ids (for example `pvslog_ld`), in case the SunStrong app also uses caches.
  - Recreate the cache whenever a cached read returns 400.
  - Recreate the inverter cache whenever the inverter count changes, and at least once a day.

### 1.5 Variable paths (current firmware, flat layout)

**Use the CSV field names, not LocalAPI.md.**
- LocalAPI.md's `/sys/devices/<n>/meter/data` JSON-blob layout is out of date: `match=meter/data` returns 400 on current firmware [P#22].
- Its inverter blob also lacks `p3phsumKw` and `i3phsumA`, and shows `vldFldMsk` fields that are not in the CSV [verifier correction].
- Current paths are `/sys/devices/{inverter|meter|ess|transfer_switch}/{index}/{field}`. Split on `/`: the index is part 4 and the field is part 5 [CONST].
- **The index is not a stable ID. Key every device by its `sn`** [verifier correction].

**Gateway variables** [CSV6, fixtures F8, F9]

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
- The consumption **subtype** (NET_CONSUMPTION_LOADSIDE vs GROSS_CONSUMPTION_LINESIDE) is **not exposed by varserver**. See 1.8 and Section 7.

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

### 1.7 Live WebSocket (optional, PVS6 only; not needed for v1)

- **Enable:** make an authenticated `set=/sys/telemetryws/enable=1`. It has been off by default since build 61845 [KOL, PVSPY].
- **Connect:** `ws://<host>:9002` as plain WebSocket with no cookie [WS].
- **Messages:** `{"notification":"power","params":{...}}`, containing only the fields that changed. Ignore any other `notification`.
- **Quiet periods:** gaps of 60-70 s are normal at steady output. Consider the stream stale after 90 s of silence [ESP-CL].
- The socket accepts connections even when telemetry is disabled, but then sends nothing.
- It reportedly stops when the auth session expires, with a reconnect gap of about 90 s (an earlier note said "closes every 10 min") [ESP-CL] [medium].
- On PVS5, the enable `set` returns 400 and port 9002 never opens.
- A `.local` hostname may not resolve for the WebSocket [ESP].

### 1.8 Legacy dl_cgi fallback

**When to use it**
- **Old firmware:** only below the build minimums, and then only over LAN1 or the hotspot, so effectively never for a PVS on Wi-Fi [ESP-OLD].
- **New firmware:** at most a rare, authenticated `devices/list` read. Its only unique data is per-inverter `STATE`/`STATEDESCR`, `PANEL` (panel SKU), `SWVER`, `hw_version`, `stat_ind`, and the consumption-meter `subtype`.
- SunStrong: these methods "are not recommended for any API like usage and could change without further notice" [DLCGI].
- pypvs does not use dl_cgi at all, and ha-esunpower dropped old-firmware support.

**Endpoints** (paths are under `/cgi-bin/dl_cgi`)

| Endpoint | Auth | Notes |
|---|---|---|
| `GET /supervisor/info` | Open on PVS6 | `{"result":"succeed","supervisor":{SWVER, SERIAL, MODEL, BUILD, FWVER, SCVER, EASICVER, SCBUILD, WNSERIAL, WNMODEL, WNVER}}` (F30, F31) |
| `GET /devices/list` | Login required on new firmware (cookie, HTTPS) | Returns `{"devices":[...],"result":"succeed"}`. Swagger shows a bare array, but real responses are wrapped. 503 means "dl_cgi is processing previously POSTed deviceList". In the default configuration this is the only device-list form that works on new firmware [KRB#125, corrected] |
| `GET /cgi-bin/dl_cgi?Command=DeviceList` | None on old firmware | On 61845 it returns 403 even with a valid cookie in the default configuration (F26). Never call `Start`/`Stop`; DeviceList does not need them |
| `GET ...?Command=Get_Comm` | Old firmware | Network interfaces (F34). Optional |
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

| App label (exact wording) | Plain-language definition for parents | Units | Source field(s) | Derivation | Granularity |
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
- **No consumption meter:** the app shows solar only [PAT, SSM-HC]. Hide Home, Grid and Energy Mix. What livedata `net_*`/`site_load_*` contain without CTs is unknown (Section 7).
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
- UI plan: use a table or bar list sorted by today's kWh, with a simple relative bar rather than the app's LOW/HIGH colored map. An optional hand-entered layout file could be added later.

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
- The logger handles address changes by checking the serial and using mDNS (Section 5.7).

### 4.3 Guest-network isolation, and how to fix it

**The facts**
- Most home routers isolate guest devices from the main network and from each other, on a separate subnet.
- Many consumer routers have no switch to turn off guest isolation and no VLANs.
- So the Mac on the main network cannot reach the PVS. **Moving the logger onto the guest network does not help either**, because guest devices are isolated from each other.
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
- **Verify afterwards:** from the Mac, connection-test step 2 should return the serial.
  - Do not use `/sys/info/ssid` to confirm the move. It reports the PVS's own hotspot, not the network it joined (bzyx, P#19).

**Fix B: Ethernet from the PVS to the router or a switch**
- Officially supported [SSM-CELL].
- Owners report the local API being unreliable over Ethernet, especially with the USB-Ethernet adapters on newer PVS6 units: "The PVS may stop responding to API requests despite being pingable" [ESP-TS, ESP#50] [medium].
- **Never run Wi-Fi and Ethernet uplinks at the same time.**

**Not recommended: the LAN1 installer port (172.27.153.1)**
- It runs its own DHCP server. "DO NOT PLUG THIS INTO YOUR LAN!!!" [KRB].
- Using it needs an isolated network segment and a machine connected to both networks. Most consumer routers have no VLANs to make that easy.

**Ports needed from the logger to the PVS:** TCP 443; TCP 80 for the no-login probes; TCP 9002 only if the WebSocket is used.

### 4.4 DHCP reservation on the router

- **Steps:** in the router's app or admin page, find the DHCP or IP reservations setting, pick the PVS from the connected devices (or enter its MAC and an IP), and save.
- Do this **after** the PVS has joined the main network. Some routers do not allow reservations for guest devices, and it does not matter once the PVS is moved.
- **Which device to reserve:** the PVS's Wi-Fi client, as the router lists it. ha-esunpower says it appears in the DHCP list "with a name like PVS6 or similar".
  - `/sys/info/lmac` is the LAN0 port's MAC and may differ from the Wi-Fi MAC [CSV6].
  - The SunPower OUI is 00:22:F2 [OUI]. Whether the Wi-Fi MAC also uses it is unverified.
- Community reports (not confirmed) say that changing a router's DHCP range clears existing reservations.
- **In our config, use the reserved IP, not `pvs.local`.** Every PVS uses the same `pvs.local` hostname [PH#19], and `.local` may not resolve for the WebSocket [ESP].

---

## 5. Logger recommendations

### 5.1 Polling plan

**Main cycle: every 300 s.** Start it about 30-60 s after each :00/:05 mark, since inverter and meter values refresh only every 300 s whatever the poll rate [P#53, PH-R] [high]. Each cycle:
1. Make sure we have a session (5.6).
2. Livedata: `GET /vars?fmt=obj&cache=pvslog_ld`. If that returns 400, recreate the cache with `match=/sys/livedata/&fmt=obj&cache=pvslog_ld`.
3. Meters: the same pattern with cache `pvslog_mt` and `match=/sys/devices/meter/`.
4. Inverters: `match=/sys/devices/inverter/&fmt=obj`, cached as `pvslog_inv`. Rebuild the cache when the count changes, and daily. A 400 with `0x0040` means none are reporting, which is normal at night.
5. Gateway: `name=/sys/info/uptime,/sys/info/sw_rev,/sys/info/cpu_usage,/sys/info/ram_usage,/sys/info/flash_usage`. All five appear in both the PVS5 and PVS6 fixtures. If the request returns 400, fall back to one name per request.
6. ESS and transfer switch: only if they were found when we first probed. Re-probe now and then; pypvs backs off from 60 s up to 1800 s [PVSPY].

**Other reads**
- `flashwear_type_b`: PVS6 only, once a day, on its own request with the 15 s timeout.
- **Optional faster livedata** (cached, every 60 s): only after confirming that livedata actually refreshes under HTTP polling (Section 7).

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
- **Gaps:** if two samples are more than 2 poll intervals apart (more than about 12 min), mark the interval as a gap.
  - Its energy is one lump (the counter difference across the gap), labeled "estimated".
  - It cannot be split into a time profile [medium]. Never zero-fill.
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
- **Detecting a reboot:** `uptime` goes down. Do not start IP rediscovery during the expected reboot window.
- **Counters across reboots:** livedata `*_en` values held across two reboots in ha-esunpower's testing, a small sample [ESP-TS]. Verify this on our unit.

### 5.6 Re-authentication

- **React to failures:** on 401, 403 or 500 (or an empty or unparseable 200), log in once and retry once [FCGI, ESP-VC].
- **Log in ahead of time:** because sessions are about 300 s and polls are 300 s apart, start each cycle with a login if the last successful auth was more than about 240 s ago. If upstream session reuse applies, this is cheap [upstream-only].
- **Never assume a fixed session length** [P#14].
- **Cap and back off** when the varserver is stuck (1.3).

### 5.7 IP rediscovery

1. **Primary:** the router's DHCP reservation. Store the serial and the last known IP.
2. **On failure:** retry the same IP with backoff (1, 2, 5, 10 min). Expect outages of 8-10 min during reboots.
3. **After about 30 min of failure outside the reboot window:** browse mDNS for `_pvs6._tcp.local.` and `_pvs5._tcp.local.` (instance "pvs vars", port 443) [PH#19]. This only works on the same subnet.
   - **Do not trust the TXT `serialnum`.** It can carry another PVS's serial [PH#19, PH-CF].
4. **Before reusing a candidate address:** read `/sys/info/serialnum` without logging in and confirm it matches. Only then send credentials. This mirrors pvs-hass, which updates the host on a zeroconf match and refuses to start on a serial mismatch [PH-CF].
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
  - Keep fixture-based tests (Section 6) so parsers can be fixed quickly.
- **No supported opt-out.** The only reported method is firewalling the PVS, which also kills cloud monitoring [P#35] [low]. Not recommended.

### 5.9 PVS health

- Store `cpu_usage`, `ram_usage`, `flash_usage`, `flashwear_type_b` and `uptime`.
- A worn-out eMMC leads to the "rainbow" LED state, in which the PVS will not boot [ESP-TS].
- Current firmware (61846 and later) moves logging to a RAM disk [ESP-TS] [medium].
- Keep polling slow.

---

## 6. Fixtures

All fixtures below are verbatim from their sources. Save each block as mock data.

**Before using them, note:**
- **Not valid JSON as-is:**
  - F21 and F22 contain `[... omitted ...]` placeholder lines. Remove them, or fetch the full files from the source.
  - F9, F25, F27 and F29 are fragments. F15 contains `...` lines.
  - F28 is a full JSON response after a shell prompt; its body ends in `[etc]`.
  - F12 and F20 are Python. F12 refers to the undefined constants `INVERTER_SAMPLE_SN`, `ESS_ANON_SN` and `SAMPLE_UNIX`.
  - F51 is cut off.
  - F47 to F49 are screenshot transcriptions.
- **Tabs:** F25, F30 and F32 were tab-indented at the source.
- **Duplicates** are listed at the end and reference their originals instead of repeating the content.

### Varserver (current API)

**F1. LocalAPI login response and resulting cookie jar (PVS6).** Source: https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/doc/LocalAPI.md
```text
$ auth=`echo -n "ssm_owner:$pwd" | base64`
$ curl -k \
       -b cookies.txt \
       -c cookies.txt \
       -H "Authorization: basic $auth" \
       https://$ip/auth?login 
{"session": "3z02Z55QKi4VZevR6EW4psExaTNZaiaGGeUBqKlXnHIJBPoPV6uzztgcAXGd3rFf" }
$ cat cookies.txt
# Netscape HTTP Cookie File
# https://curl.se/docs/http-cookies.html
# This file was generated by libcurl! Edit at your own risk.
#HttpOnly_localhost     FALSE   /       TRUE    0       session NCA7CIW7zoXxsFfWAH64OrrNS6OrN2zU0hTAcgtUvCMqOsug98TldqceGBxI2ZxK
```

**F2. Upstream fcgi_auth login success response format (headers and body), from source.** Source: https://github.com/tjmonk/fcgi_auth/blob/6b9005516e383c212b7693e7d8c9852d9fcb11a0/src/fcgi_auth.c
```c
printf("Status: 200 OK\r\n");
printf("Content-Type: application/json\r\n");
printf("Set-Cookie: session=%s; Secure; HttpOnly\r\n", session);
printf("\r\n");
printf("{\"session\": \"%s\" }\r\n", session );

/* failure */
printf("Status: %d %s\r\n", status, description);   /* 401 Unauthorized */
printf("{\"status\": %d, \"description\" : \"%s\"}", status, description );

/* logout success */
printf("Status: 204 OK\r\n\r\n");
```

**F3. vars name query (list format).** Source: LocalAPI.md (URL as F1)
```text
$ curl -s -k -b cookies.txt -c cookies.txt https://$ip/vars?name=/sys/info/sw_rev,/sys/info/lmac | jq
{
  "values": [
    {
      "name": "/sys/info/sw_rev",
      "value": "2025.06.24.61840"
    },
    {
      "name": "/sys/info/lmac",
      "value": "00:22:F2:13:85:54"
    }
  ],
  "count": 2
}
```

**F4. vars set request.** Source: LocalAPI.md
```text
$ curl -s -k -b cookies.txt -c cookies.txt https://$ip/vars?set=/sys/telemetryws/enable=1 | jq
{
  "values": [
    {
      "name": "/sys/telemetryws/enable",
      "value": "1"
    }
  ],
  "count": 1
}
```

**F5. vars match query, list and fmt=obj.** Source: LocalAPI.md
```text
$ curl ... https://$ip/vars?match=rev | jq
{
  "values": [
    {
      "name": "/sys/info/hwrev",
      "value": "6.03"
    },
    {
      "name": "/sys/info/fwrev",
      "value": " Major 2, Revision 0x00000001, Build 3"
    },
    {
      "name": "/sys/info/sw_rev",
      "value": "2025.06.24.61840"
    }
  ],
  "count": 3
}

$ curl ... "https://$ip/vars?match=rev&fmt=obj" | jq
{
  "/sys/info/hwrev": "6.03",
  "/sys/info/fwrev": " Major 2, Revision 0x00000001, Build 3",
  "/sys/info/sw_rev": "2025.06.24.61840"
}
```

**F6. livedata match with cache creation, then cached re-query (PVS6 with SunVault).** Source: LocalAPI.md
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

**F7. LEGACY/OUTDATED meter and inverter JSON-blob variables from LocalAPI.md.** Current firmware uses the flat `/sys/devices/meter/{i}/{field}` layout; keep this only for field meanings. Source: LocalAPI.md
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
    "sn": "PVS6M23084354p",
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
    "sn": "PVS6M23084354c",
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
    "sn": "E00122307107854",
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
    "sn": "E00122308008125",
    "tHtsnkDegc": 24,
    "vMppt1V": 13.09,
    "vldFld2Msk": "1",
    "vldFldMsk": "8125",
    "vln3phavgV": 249.84
  }
}
```

**F8. pypvs/pvs-hass test fixture pvs6.json: full anonymized varserver variable set captured from a real PVS6 (2026-11), name to value.** Source: https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/tests/fixtures/pvs6.json
```json
{
  "/sys/devices/inverter/0/freqHz": "59.980000",
  "/sys/devices/inverter/0/i3phsumA": "1.610000",
  "/sys/devices/inverter/0/iMppt1A": "6.890000",
  "/sys/devices/inverter/0/ltea3phsumKwh": "5279.367676",
  "/sys/devices/inverter/0/msmtEps": "2026-11-12T09:45:00Z",
  "/sys/devices/inverter/0/p3phsumKw": "0.381520",
  "/sys/devices/inverter/0/pMppt1Kw": "0.399290",
  "/sys/devices/inverter/0/prodMdlNm": "AC_Module_Type_H",
  "/sys/devices/inverter/0/sn": "E00000000000001",
  "/sys/devices/inverter/0/tHtsnkDegc": "56",
  "/sys/devices/inverter/0/vMppt1V": "57.880001",
  "/sys/devices/inverter/0/vln3phavgV": "236.949997",
  "/sys/devices/inverter/1/freqHz": "59.990002",
  "/sys/devices/inverter/1/i3phsumA": "1.620000",
  "/sys/devices/inverter/1/iMppt1A": "6.940000",
  "/sys/devices/inverter/1/ltea3phsumKwh": "5461.535645",
  "/sys/devices/inverter/1/msmtEps": "2026-11-12T09:45:00Z",
  "/sys/devices/inverter/1/p3phsumKw": "0.383140",
  "/sys/devices/inverter/1/pMppt1Kw": "0.403470",
  "/sys/devices/inverter/1/prodMdlNm": "AC_Module_Type_H",
  "/sys/devices/inverter/1/sn": "E00000000000002",
  "/sys/devices/inverter/1/tHtsnkDegc": "59",
  "/sys/devices/inverter/1/vMppt1V": "58.099998",
  "/sys/devices/inverter/1/vln3phavgV": "236.000000",
  "/sys/devices/meter/0/ctSclFctr": "50",
  "/sys/devices/meter/0/freqHz": "59.993637",
  "/sys/devices/meter/0/i1A": "0.000000",
  "/sys/devices/meter/0/i2A": "0.000000",
  "/sys/devices/meter/0/msmtEps": "2026-11-12T09:45:00Z",
  "/sys/devices/meter/0/negLtea3phsumKwh": "0.000000",
  "/sys/devices/meter/0/netLtea3phsumKwh": "17898.560547",
  "/sys/devices/meter/0/p1Kw": "0.000000",
  "/sys/devices/meter/0/p2Kw": "0.000000",
  "/sys/devices/meter/0/p3phsumKw": "1.563689",
  "/sys/devices/meter/0/posLtea3phsumKwh": "0.000000",
  "/sys/devices/meter/0/prodMdlNm": "PVS6M0400p",
  "/sys/devices/meter/0/q3phsumKvar": "0.017282",
  "/sys/devices/meter/0/s3phsumKva": "1.566573",
  "/sys/devices/meter/0/sn": "PVS6M00000001p",
  "/sys/devices/meter/0/totPfRto": "0.998289",
  "/sys/devices/meter/0/v12V": "236.311707",
  "/sys/devices/meter/0/v1nV": "0.000000",
  "/sys/devices/meter/0/v2nV": "0.000000",
  "/sys/devices/meter/1/ctSclFctr": "100",
  "/sys/devices/meter/1/freqHz": "59.993637",
  "/sys/devices/meter/1/i1A": "2.306875",
  "/sys/devices/meter/1/i2A": "2.288092",
  "/sys/devices/meter/1/msmtEps": "2026-11-12T09:45:00Z",
  "/sys/devices/meter/1/negLtea3phsumKwh": "0.050000",
  "/sys/devices/meter/1/netLtea3phsumKwh": "2775.040039",
  "/sys/devices/meter/1/p1Kw": "0.124133",
  "/sys/devices/meter/1/p2Kw": "0.115057",
  "/sys/devices/meter/1/p3phsumKw": "0.239190",
  "/sys/devices/meter/1/posLtea3phsumKwh": "2775.070068",
  "/sys/devices/meter/1/prodMdlNm": "PVS6M0400c",
  "/sys/devices/meter/1/q3phsumKvar": "-0.435929",
  "/sys/devices/meter/1/s3phsumKva": "0.542991",
  "/sys/devices/meter/1/sn": "PVS6M00000001c",
  "/sys/devices/meter/1/totPfRto": "0.441405",
  "/sys/devices/meter/1/v12V": "236.311707",
  "/sys/devices/meter/1/v1nV": "120.123352",
  "/sys/devices/meter/1/v2nV": "116.202278",
  "/sys/info/active_interface": "wan0",
  "/sys/info/active_interface_mac": "",
  "/sys/info/boardtype": "B0K LIB 1.0 PSoC5",
  "/sys/info/cpu_usage": "11",
  "/sys/info/finance_type": "UNKNOWN",
  "/sys/info/flash_usage": "73",
  "/sys/info/fwrev": " Major 2, Revision 0x6131c9f8, Build 1188",
  "/sys/info/hwrev": "6.02",
  "/sys/info/lmac": "00:22:F2:00:00:01",
  "/sys/info/model": "PVS6",
  "/sys/info/ram_usage": "5",
  "/sys/info/serialnum": "ZT000000000000T0001",
  "/sys/info/ssid": "SunPower00001",
  "/sys/info/sw_rev": "2025.09.04.61845",
  "/sys/info/sys_type": "PV-only",
  "/sys/info/uptime": "16102.15",
  "/sys/pvs/flashwear_type_b": "0x03",
  "/sys/pvs/usb_erase_count": "0"
}
```

**F9. pypvs/pvs-hass test fixture pvs5.json, /sys/info section only.** The device section is identical to pvs6.json except for serials E00000000000003/4, models PVS5M0400p/c, serials PVS5M00000002p/c, and no /sys/pvs/flashwear_type_b. Source: https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/tests/fixtures/pvs5.json
```text
  "/sys/info/active_interface": "wan0",
  "/sys/info/active_interface_mac": "",
  "/sys/info/boardtype": "TBD",
  "/sys/info/cpu_usage": "11",
  "/sys/info/finance_type": "UNKNOWN",
  "/sys/info/flash_usage": "73",
  "/sys/info/fwrev": "TBD",
  "/sys/info/hwrev": "3.3",
  "/sys/info/lmac": "00:22:F2:00:00:02",
  "/sys/info/model": "PVS5",
  "/sys/info/ram_usage": "5",
  "/sys/info/serialnum": "ZA000000000000T0002",
  "/sys/info/ssid": "SunPower00002",
  "/sys/info/sw_rev": "0.0.25.5412",
  "/sys/info/sys_type": "Unknown",
  "/sys/info/uptime": "16102.15",
  "/sys/pvs/usb_erase_count": "0"
```

**F10. Official public variable list for PVS6 (varserver-variables-public-pvs6.csv), verbatim.** Source: https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/doc/varserver-variables-public-pvs6.csv
```csv
name,type,value,tags,description,read,write
/ess/config/dcm/control_param/min_customer_soc,float,0.30,"ess,config","Minimal customer SoC is used to calculate corresponding system soc threshold min_soc, should be between 0.0 and 1.0 including borders",ssm_owner,ssm_owner
/ess/config/dcm/mode_param/control_mode,str,STANDBY,"ess,config",ESS control mode,ssm_owner,ssm_owner
/metrics/network/interface_report_request,uint32,N/A,"metrics,network",Count of Network Interface Report requests,ssm_owner,ssm_owner
/net/sta0/state,str,N/A,"netstats,network,toggle_cell",sta0 interface state,ssm_owner,
/net/wan0/state,str,N/A,"netstats,network,toggle_cell",wan0 interface state,ssm_owner,
/net/wan1/state,str,N/A,"netstats,network,toggle_cell",wan1 (USB dongle ethernet adapter) interface state,ssm_owner,
/net/wwan0/state,str,N/A,"netstats,network,toggle_cell",wwan0 interface state,ssm_owner,
/network/report/send,uint16,N/A,N/A,Trigger communicator to send a network interface report,ssm_owner,ssm_owner
/sys/devices/ess/{index}/chrgLimitPmaxKw,float,0,"telemetry,ess",Maximum allowed charge power (kW),ssm_owner,
/sys/devices/ess/{index}/customerSocVal,float,0,"telemetry,ess",Customer-reported state of charge (SOC) value,ssm_owner,
/sys/devices/ess/{index}/dischrgLimPmaxKw,float,0,"telemetry,ess",Maximum allowed discharge power (kW),ssm_owner,
/sys/devices/ess/{index}/maxTBattCellDegc,float,0,"telemetry,ess",Maximum battery cell temperature (°C),ssm_owner,
/sys/devices/ess/{index}/maxVBattCellV,float,0,"telemetry,ess",Maximum battery cell voltage (V),ssm_owner,
/sys/devices/ess/{index}/minTBattCellDegc,float,0,"telemetry,ess",Minimum battery cell temperature (°C),ssm_owner,
/sys/devices/ess/{index}/minVBattCellV,float,0,"telemetry,ess",Minimum battery cell voltage (V),ssm_owner,
/sys/devices/ess/{index}/msmtEps,str,n/a,"telemetry,ess",Timestamp of the last measurement,ssm_owner,
/sys/devices/ess/{index}/negLtea3phsumKwh,float,0,"telemetry,ess",Total negative energy (kWh) over 3 phases,ssm_owner,
/sys/devices/ess/{index}/opMode,str,n/a,"telemetry,ess",Operating mode of the ESS,ssm_owner,
/sys/devices/ess/{index}/p3phsumKw,float,0,"telemetry,ess",Total real power (kW) over 3 phases,ssm_owner,
/sys/devices/ess/{index}/posLtea3phsumKwh,float,0,"telemetry,ess",Total positive energy (kWh) over 3 phases,ssm_owner,
/sys/devices/ess/{index}/prodMdlNm,str,n/a,"telemetry,ess",Product model name,ssm_owner,
/sys/devices/ess/{index}/sn,str,n/a,"telemetry,ess",Device serial number,ssm_owner,
/sys/devices/ess/{index}/socVal,float,0,"telemetry,ess",State of charge (SOC) value,ssm_owner,
/sys/devices/ess/{index}/sohVal,int16,0,"telemetry,ess",State of health (SOH) value,ssm_owner,
/sys/devices/ess/{index}/tInvtrDegc,float,0,"telemetry,ess",Inverter temperature (°C),ssm_owner,
/sys/devices/ess/{index}/v1nV,float,0,"telemetry,ess",Voltage between phase 1 and neutral (V),ssm_owner,
/sys/devices/ess/{index}/v2nV,float,0,"telemetry,ess",Voltage between phase 2 and neutral (V),ssm_owner,
/sys/devices/ess/{index}/vBattV,float,0,"telemetry,ess",Battery voltage (V),ssm_owner,
/sys/devices/inverter/{index}/freqHz,float,0,"telemetry,inverter",Frequency in Hz dectected by the inverter,ssm_owner,
/sys/devices/inverter/{index}/i3phsumA,float,0,"telemetry,inverter",Sum of phase currents in A,ssm_owner,
/sys/devices/inverter/{index}/iMppt1A,float,0,"telemetry,inverter",Current of MPPT1 in A,ssm_owner,
/sys/devices/inverter/{index}/ltea3phsumKwh,float,0,"telemetry,inverter",Lifetime sum of 3-phase energy in kWh,ssm_owner,
/sys/devices/inverter/{index}/msmtEps,str,n/a,"telemetry,inverter",Timestamp of the last measurement,ssm_owner,
/sys/devices/inverter/{index}/p3phsumKw,float,0,"telemetry,inverter",Sum of 3-phase power in kW,ssm_owner,
/sys/devices/inverter/{index}/pMppt1Kw,float,0,"telemetry,inverter",Power of MPPT1 in kW,ssm_owner,
/sys/devices/inverter/{index}/prodMdlNm,str,n/a,"telemetry,inverter",Product model name,ssm_owner,
/sys/devices/inverter/{index}/sn,str,n/a,"telemetry,inverter",Serial number of the inverter,ssm_owner,
/sys/devices/inverter/{index}/tHtsnkDegc,int32,0,"telemetry,inverter",Temperature of the heat sink in °C,ssm_owner,
/sys/devices/inverter/{index}/vMppt1V,float,0,"telemetry,inverter",Voltage of MPPT1 in V,ssm_owner,
/sys/devices/inverter/{index}/vln3phavgV,float,0,"telemetry,inverter",Average line-to-neutral voltage of 3-phase system in V,ssm_owner,
/sys/devices/meter/{index}/ctSclFctr,int32,0,"telemetry,meter",CT scaling factor,ssm_owner,
/sys/devices/meter/{index}/freqHz,float,0,"telemetry,meter",Frequency in Hz,ssm_owner,
/sys/devices/meter/{index}/i1A,float,0,"telemetry,meter",Current in A for phase 1,ssm_owner,
/sys/devices/meter/{index}/i2A,float,0,"telemetry,meter",Current in A for phase 2,ssm_owner,
/sys/devices/meter/{index}/msmtEps,str,n/a,"telemetry,meter",Timestamp of the last measurement,ssm_owner,
/sys/devices/meter/{index}/negLtea3phsumKwh,float,0,"telemetry,meter",Negative lifetime sum of 3-phase energy in kWh,ssm_owner,
/sys/devices/meter/{index}/netLtea3phsumKwh,float,0,"telemetry,meter",Net lifetime sum of 3-phase energy in kWh,ssm_owner,
/sys/devices/meter/{index}/p1Kw,float,0,"telemetry,meter",Power in kW for phase 1,ssm_owner,
/sys/devices/meter/{index}/p2Kw,float,0,"telemetry,meter",Power in kW for phase 2,ssm_owner,
/sys/devices/meter/{index}/p3phsumKw,float,0,"telemetry,meter",Sum of 3-phase power in kW,ssm_owner,
/sys/devices/meter/{index}/posLtea3phsumKwh,float,0,"telemetry,meter",Positive lifetime sum of 3-phase energy in kWh,ssm_owner,
/sys/devices/meter/{index}/prodMdlNm,str,n/a,"telemetry,meter",Product model name,ssm_owner,
/sys/devices/meter/{index}/q3phsumKvar,float,0,"telemetry,meter",Sum of 3-phase reactive power in kVar,ssm_owner,
/sys/devices/meter/{index}/s3phsumKva,float,0,"telemetry,meter",Sum of 3-phase apparent power in kVA,ssm_owner,
/sys/devices/meter/{index}/sn,str,n/a,"telemetry,meter",Serial number of the meter,ssm_owner,
/sys/devices/meter/{index}/totPfRto,float,0,"telemetry,meter",Total power factor ratio,ssm_owner,
/sys/devices/meter/{index}/v12V,float,0,"telemetry,meter",Voltage between phase 1 and 2 in V,ssm_owner,
/sys/devices/meter/{index}/v1nV,float,0,"telemetry,meter",Voltage between phase 1 and neutral in V,ssm_owner,
/sys/devices/meter/{index}/v2nV,float,0,"telemetry,meter",Voltage between phase 2 and neutral in V,ssm_owner,
/sys/devices/transfer_switch/{index}/midStEnum,str,n/a,"telemetry,transfer_switch",MID state,ssm_owner,
/sys/devices/transfer_switch/{index}/msmtEps,str,n/a,"telemetry,transfer_switch",Timestamp of the last measurement,ssm_owner,
/sys/devices/transfer_switch/{index}/prodMdlNm,str,n/a,"telemetry,transfer_switch",Product model name,ssm_owner,
/sys/devices/transfer_switch/{index}/pvd1StEnum,str,n/a,"telemetry,transfer_switch",PV Disconnect (PVD) state,ssm_owner,
/sys/devices/transfer_switch/{index}/sn,str,n/a,"telemetry,transfer_switch",Serial number of the transfer switch,ssm_owner,
/sys/devices/transfer_switch/{index}/tDegc,float,0,"telemetry,transfer_switch",Temperature in degrees Celsius,ssm_owner,
/sys/devices/transfer_switch/{index}/v1nGridV,float,0,"telemetry,transfer_switch",Grid voltage for phase 1,ssm_owner,
/sys/devices/transfer_switch/{index}/v1nV,float,0,"telemetry,transfer_switch",Voltage between phase 1 and neutral,ssm_owner,
/sys/devices/transfer_switch/{index}/v2nGridV,float,0,"telemetry,transfer_switch",Grid voltage between phase 2 and neutral,ssm_owner,
/sys/devices/transfer_switch/{index}/v2nV,float,0,"telemetry,transfer_switch",Voltage between phase 2 and neutral,ssm_owner,
/sys/devices/transfer_switch/{index}/vSpplyV,float,0,"telemetry,transfer_switch",Supply voltage,ssm_owner,
/sys/info/active_interface,str,TBD,diag,Current active network interface,ssm_owner,
/sys/info/active_interface_mac,str,TBD,diag,Current active network interface mac address,ssm_owner,
/sys/info/boardtype,str,TBD,diag,PVS Board Type,ssm_owner,
/sys/info/cpu_usage,uint16,0,diag,Current CPU usage in percentage,ssm_owner,
/sys/info/finance_type,str,UNKNOWN,diag,"Finance type for the site that this PVS is running at. Viable values are UNKNOWN, CASH, LEASE, and LOAN",ssm_owner,
/sys/info/flash_usage,uint16,0,diag,Current Flash usage in percentage,ssm_owner,
/sys/info/fwrev,str,TBD,diag,PVS Firmware Revision,ssm_owner,
/sys/info/hwrev,str,TBD,diag,PVS Hardware Revision,ssm_owner,
/sys/info/lmac,str,TBD,diag,LAN0 MAC address,ssm_owner,
/sys/info/model,str,TBD,diag,PVS model number,ssm_owner,
/sys/info/ram_usage,uint16,0,diag,Current RAM usage in percentage,ssm_owner,
/sys/info/serialnum,str,TBD,diag,PVS Serial Number,ssm_owner,
/sys/info/ssid,str,TBD,diag,PVS ssid,ssm_owner,
/sys/info/sw_rev,str,TBD,diag,SPWR Software Revision,ssm_owner,
/sys/info/sys_type,str,Unknown,diag,"system type (PV-only, storage)",ssm_owner,
/sys/info/uptime,str,TBD,diag,PVS uptime,ssm_owner,
/sys/info/wpa_key,str,TBD,diag,PVS wpa key,ssm_owner,
/sys/livedata/backupTimeRemaining,uint32,N/A,livedata,Battery Backup Time Remaining (minutes),ssm_owner,
/sys/livedata/ess_en,float,N/A,livedata,Battery Energy (kWh),ssm_owner,
/sys/livedata/ess_p,float,N/A,livedata,Battery Power (kW),ssm_owner,
/sys/livedata/midstate,int32,N/A,livedata,MID State,ssm_owner,
/sys/livedata/net_en,float,N/A,livedata,Net Consumption Energy (kWh),ssm_owner,
/sys/livedata/net_p,float,N/A,livedata,Net Consumption Power (kW),ssm_owner,
/sys/livedata/pv_en,float,N/A,livedata,Production Energy (kWh),ssm_owner,
/sys/livedata/pv_p,float,N/A,livedata,Production Power (kW),ssm_owner,
/sys/livedata/site_load_en,float,N/A,livedata,Site Load Energy (kWh),ssm_owner,
/sys/livedata/site_load_p,float,N/A,livedata,Site Load Power (kW),ssm_owner,
/sys/livedata/soc,float,N/A,livedata,Battery State of Charge (%),ssm_owner,
/sys/livedata/time,int64,N/A,livedata,Telemetry Websockets timestamp,ssm_owner,
/sys/pvs/flashwear_type_b,uint16,0x05,sysstats,"Percentage lifetime estimation as HEX value (0x01 = 10%, 0x9 = 90%). E.g. 0x1 means that 10% of the EMMC lifetime passed. This value holds current value for TYPE B cell.",ssm_owner,
/sys/pvs/usb_erase_count,uint16,0,sysstats,SMART Attribute 229 Erase Count Usage which is a measurement to tell the health state of USB drive.,ssm_owner,
/sys/telemetryws/enable,uint16,1,N/A,Variable to enable telemetry websockets,ssm_owner,ssm_owner
/sys/toggle_cell/broadband_connected,uint16,0,"netstats,toggle_cell","Broadband connection status, 0=disconnected, 1=connected",ssm_owner,
/sys/toggle_cell/cell_connected,uint16,0,"netstats,toggle_cell","Cell connection status, 0=disconnected, 1=connected",ssm_owner,
/sys/toggle_cell/low_data_mode,uint32,0,"netstats,toggle_cell",toggle_cell low data mode status,ssm_owner,
```

**F11. PVS5 variable list differences.** These are the livedata rows, verbatim. PVS5 also lacks ess/*, transfer_switch/*, /sys/pvs/*, /sys/telemetryws/enable and /ess/config/*, and has /net/cell/state, /net/plc/state and /net/wan/state. Source: https://github.com/SunStrong-Management/pypvs/blob/bee41e6c65ed076f3691546634235207d45df832/doc/varserver-variables-public-pvs5.csv
```csv
/sys/livedata/backupTimeRemaining,uint32,N/A,livedata,Battery Backup Time Remaining (minutes) (NOT USED),ssm_owner,
/sys/livedata/ess_en,float,N/A,livedata,Battery Energy (kWh) (NOT USED),ssm_owner,
/sys/livedata/ess_p,float,N/A,livedata,Battery Power (kW) (NOT USED),ssm_owner,
/sys/livedata/midstate,int32,N/A,livedata,MID State (NOT USED),ssm_owner,
/sys/livedata/net_en,float,N/A,livedata,Net Consumption Energy (kWh),ssm_owner,
/sys/livedata/net_p,float,N/A,livedata,Net Consumption Power (kW),ssm_owner,
/sys/livedata/pv_en,float,N/A,livedata,Production Energy (kWh),ssm_owner,
/sys/livedata/pv_p,float,N/A,livedata,Production Power (kW),ssm_owner,
/sys/livedata/site_load_en,float,N/A,livedata,Site Load Energy (kWh),ssm_owner,
/sys/livedata/site_load_p,float,N/A,livedata,Site Load Power (kW),ssm_owner,
/sys/livedata/soc,float,N/A,livedata,Battery State of Charge (%) (NOT USED),ssm_owner,
/sys/livedata/time,int64,N/A,livedata,Livedata timestamp,ssm_owner,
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

**F13. Unauthenticated /vars?match=/&fmt=obj response on a real PVS6 (2025.10.20.61846), showing what is readable without login.** The user's redactions are kept as posted. Source: https://github.com/SunStrong-Management/pypvs/issues/40
```text
$ curl -s -k -b cookies.txt -c cookies.txt 'http://172.27.153.1/vars?match=/&fmt=obj' | jq
{
  "/network/report/send": "0",
  "/sys/info/serialnum": "ZT*****************",
  "/sys/info/model": "PVS6",
  "/sys/info/hwrev": "6.02",
  "/sys/info/fwrev": " Major 2, Revision 0x6131c9f8, Build 1188",
  "/sys/info/boardtype": "B0K LIB 1.0 PSoC5",
  "/sys/info/sw_rev": "2025.10.20.61846",
  "/sys/info/ssid": "SunPower35051",
  "/sys/info/wpa_key": "*********",
  "/sys/info/lmac": "00:22:F2:11:B2:D0",
  "/sys/info/active_interface": "wan0"
}
```

**F14. Error bodies observed on real PVS5 units (400 for an empty or unknown match, 401 for an unauthorized write).** Source: https://github.com/SunStrong-Management/pypvs/issues/22
```text
$ curl -s -k -b cookies.txt -c cookies.txt "https://$ip/vars?match=meter/data" | jq -M
{
  "status": 400,
  "description": "Bad request",
  "errorcode": "0x0040"
}

(pypvs issue #19, attempting to set /sys/info/ssid):
{"status": 401, "description" : "Unauthorized", "errorcode" : "0x0012"}
```

**F15. PVS5 flat meter match response (list format, abbreviated by the reporter with ...).** Source: https://github.com/SunStrong-Management/pypvs/issues/22
```text
$ curl -s -k -b cookies.txt -c cookies.txt "https://$ip/vars?match=/sys/devices/meter/" | jq -M
{
  "values": [
    {
      "name": "/sys/devices/meter/0/ctSclFctr",
      "value": "50"
    },
    {
      "name": "/sys/devices/meter/0/freqHz",
      "value": "59.955002"
    },
...
    {
      "name": "/sys/devices/meter/0/msmtEps",
      "value": "2025-10-21T22:40:00Z"
    },
...
    {
      "name": "/sys/devices/meter/1/msmtEps",
      "value": "2025-10-21T22:40:00Z"
    },
...
    {
      "name": "/sys/devices/meter/1/v2nV",
      "value": "124.831886"
    }
  ],
  "count": 38
}
```

**F16. Production meter: new /vars values (grouped by the user) vs legacy dl_cgi devices/list for the same meter, PVS6 2025.10.20.61846.** Source: https://github.com/SunStrong-Management/pypvs/issues/36
```text
from the new API: (/vars)
{
    "ctSclFctr": 50,
    "freqHz": 60.008713,
    "i1A": 0,
    "i2A": 0,
    "msmtEps": "2025-11-26T00:40:00Z",
    "negLtea3phsumKwh": 0,
    "netLtea3phsumKwh": 16281.929688,
    "p1Kw": 0,
    "p2Kw": 0,
    "p3phsumKw": 0.004816,
    "posLtea3phsumKwh": 0,
    "prodMdlNm": "PVS6M0400p",
    "q3phsumKvar": -0.507814,
    "s3phsumKva": 0.513889,
    "sn": "PVS6Mxxxxxxp",
    "totPfRto": 0.014288,
    "v12V": 237.559601,
    "v1nV": 0,
    "v2nV": 0
}

from the old one: (/cgi-bin/dl_cgi/devices/list)
{
    "CAL0": "50",
    "ct_scl_fctr": "50",
    "CURTIME": "2025,11,26,00,46,53",
    "DATATIME": "2025,11,26,00,46,52",
    "DESCR": "Power Meter PVS6Mxxxxxxxp",
    "DEVICE_TYPE": "Power Meter",
    "freqHz": "60",
    "i_a": "2.1665",
    "interface": "mime",
    "ISDETAIL": true,
    "net_ltea3phsumKwh": "16281.94",
    "OPERATION": "noop",
    "origin": "data_logger",
    "p3phsumKw": "0.006",
    "PORT": "",
    "prodMdlNm": "PVS6M0400p",
    "production_subtype_enum": "GROSS_PRODUCTION_SITE",
    "q_3phsum_kvar": "-0.5111",
    "s_3phsum_kva": "0.515",
    "slave": 0,
    "sn": "PVS6Mxxxxxxxp",
    "STATE": "working",
    "STATEDESCR": "Working",
    "subtype": "GROSS_PRODUCTION_SITE",
    "SWVER": "3000",
    "tot_pf_rto": "0.0142",
    "TYPE": "PVS5-METER-P",
    "v12_v": "237.73"
}
```

**F17. Legacy authenticated dl_cgi devices/list inverter entry (the only source of per-inverter STATE).** From ha-esunpower sample data, serials faked. Source: https://github.com/smcneece/ha-esunpower/blob/97221fe93a360cf145522c5d5ff97e606659e4ec/json-data/dl_cgi.json
```text
{
 "ISDETAIL": true,
 "SERIAL": "EFAKE001",
 "TYPE": "SOLARBRIDGE",
 "STATE": "working",
 "STATEDESCR": "Working",
 "MODEL": "AC_Module_Type_E",
 "DESCR": "Inverter EFAKE001",
 "DEVICE_TYPE": "Inverter",
 "hw_version": "4405",
 "interface": "mime",
 "PANEL": "SPR-X22-360-E-AC",
 "slave": 0,
 "SWVER": "4.21.3",
 "PORT": "",
 "MOD_SN": "",
 "NMPLT_SKU": "",
 "DATATIME": "2025,07,20,18,02,24",
 "ltea_3phsum_kwh": "1513.9541",
 "p_3phsum_kw": "0.28",
 "vln_3phavg_v": "243.1",
 "i_3phsum_a": "1.15",
 "p_mppt1_kw": "0.2887",
 "v_mppt1_v": "55.42",
 "i_mppt1_a": "5.2",
 "t_htsnk_degc": "64",
 "freq_hz": "60",
 "stat_ind": "0",
 "origin": "data_logger",
 "OPERATION": "noop",
 "CURTIME": "2025,07,20,18,03,34"
}
(top-level: {"devices": [...33 entries...], "result": "succeed"}; PVS entry has "SWVER": "2025.06, Build 61839", "MODEL": "PV Supervisor PVS6")
```

**F18. Upstream fcgi_vars cache/clearcache and POST examples.** Source: https://github.com/tjmonk/fcgi_vars/blob/94e6e1ed13c13e93628d2ef6172dc1be9fe4b7f6/README.md
```text
curl localhost/vars?name=/sys/test/a,/sys/test/b\&cache=ints
{"values" : [ { "name": "/sys/test/a", "value" : "12" },{ "name": "/sys/test/b", "value" : "15" }],"count": 2 }

curl localhost/vars?cache=ints
{"values" : [ { "name": "/sys/test/a", "value" : "12" },{ "name": "/sys/test/b", "value" : "15" }],"count": 2 }

curl localhost/vars?clearcache=ints
{"values" : [],"count": 0 }

curl -X POST localhost/vars -d "name=/sys/test/a,/sys/test/b"
{"values" : [ { "name": "/sys/test/a", "value" : "1" },{ "name": "/sys/test/b", "value" : "2" }],"count": 2 }
```

**F19. Real mDNS advertisement of two PVS6 units (avahi-browse; serials partly redacted by the reporter).** Source: https://github.com/SunStrong-Management/pvs-hass/issues/19
```text
avahi-browse _pvs6._tcp --resolve
+   eno1 IPv4 pvs vars                                      _pvs6._tcp           local
=   eno1 IPv4 pvs vars                                      _pvs6._tcp           local
   hostname = [pvs.local]
   address = [192.168.1.92]
   port = [443]
   txt = ["serialnum=ZT221785000549A----"]
-   eno1 IPv4 pvs vars                                      _pvs6._tcp           local
+   eno1 IPv4 pvs vars                                      _pvs6._tcp           local
=   eno1 IPv4 pvs vars                                      _pvs6._tcp           local
   hostname = [pvs.local]
   address = [192.168.1.46]
   port = [443]
   txt = ["serialnum=ZT230885000549F----"]
```

**F20. pvs-hass MockPVS: an HTTP-level mock of login and /vars used by the official tests. A template for a local mock server.** Source: https://github.com/SunStrong-Management/pvs-hass/blob/2456945d3030acfea0646a853140bf56e315a444/tests/conftest.py
```python
async def handle_login(self, method: str, url: URL, data: None) -> AiohttpClientMockResponse:
    """Answer a login request."""
    if not self.reachable:
        return AiohttpClientMockResponse(method, url, exc=ClientError())
    return AiohttpClientMockResponse(method, url, status=self.login_status, cookies={"session": "1"})


async def handle_vars(self, method: str, url: URL, data: str) -> AiohttpClientMockResponse:
    """Answer a varserver request for one variable or a prefix."""
    if not self.reachable:
        return AiohttpClientMockResponse(method, url, exc=ClientError())
    key, _, value = data.partition("=")
    if key == "name":
        if value not in self.variables:
            return AiohttpClientMockResponse(method, url, status=HTTPStatus.BAD_REQUEST)
        names = [value]
    else:
        names = [name for name in self.variables if name.startswith(value)]
    values = [{"name": name, "value": self.variables[name]} for name in names]
    return AiohttpClientMockResponse(method, url, json={"count": len(values), "values": values})


aioclient_mock.get(re.compile(r"/auth\?login$"), side_effect=pvs.handle_login)
aioclient_mock.post(re.compile(r"/vars$"), side_effect=pvs.handle_vars)
```

### Legacy dl_cgi

**F21. DeviceList: PVS6 2024.2 Build 61640, at night, GROSS_CONSUMPTION_LINESIDE, inverters in 'error'.** Verbatim excerpt; 20 more inverters omitted. Source: https://github.com/krbaker/hass-sunpower/blob/main/samples/device_list.json
```text
{
 "devices": [{
   "DETAIL": "detail",
   "STATE": "working",
   "STATEDESCR": "Working",
   "SERIAL": "ZT204485000549A0321",
   "MODEL": "PV Supervisor PVS6",
   "HWVER": "6.02",
   "SWVER": "2024.2, Build 61640",
   "DEVICE_TYPE": "PVS",
   "DATATIME": "2024,04,16,23,45,00",
   "dl_err_count": "0",
   "dl_comm_err": "400",
   "dl_skipped_scans": "0",
   "dl_scan_time": "1",
   "dl_untransmitted": "2487",
   "dl_uptime": "99696",
   "dl_cpu_load": "0.33",
   "dl_mem_used": "86920",
   "dl_flash_avail": "104808",
   "panid": 3276331684,
   "CURTIME": "2024,04,16,23,46,10"
  }, {
   "ISDETAIL": true,
   "SERIAL": "PVS6M20440321p",
   "TYPE": "PVS5-METER-P",
   "STATE": "working",
   "STATEDESCR": "Working",
   "MODEL": "PVS6M0400p",
   "DESCR": "Power Meter PVS6M20440321p",
   "DEVICE_TYPE": "Power Meter",
   "interface": "mime",
   "production_subtype_enum": "GROSS_PRODUCTION_SITE",
   "subtype": "GROSS_PRODUCTION_SITE",
   "SWVER": "3000",
   "PORT": "",
   "DATATIME": "2024,04,16,23,46,10",
   "ct_scl_fctr": "50",
   "net_ltea_3phsum_kwh": "19327.99",
   "p_3phsum_kw": "0",
   "q_3phsum_kvar": "0.4392",
   "s_3phsum_kva": "0.4492",
   "tot_pf_rto": "0",
   "freq_hz": "60",
   "i_a": "1.8457",
   "v12_v": "243.3916",
   "CAL0": "50",
   "origin": "data_logger",
   "OPERATION": "noop",
   "CURTIME": "2024,04,16,23,46,11"
  }, {
   "ISDETAIL": true,
   "SERIAL": "PVS6M20440321c",
   "TYPE": "PVS5-METER-C",
   "STATE": "working",
   "STATEDESCR": "Working",
   "MODEL": "PVS6M0400c",
   "DESCR": "Power Meter PVS6M20440321c",
   "DEVICE_TYPE": "Power Meter",
   "interface": "mime",
   "consumption_subtype_enum": "GROSS_CONSUMPTION_LINESIDE",
   "subtype": "GROSS_CONSUMPTION_LINESIDE",
   "SWVER": "3000",
   "PORT": "",
   "DATATIME": "2024,04,16,23,46,10",
   "ct_scl_fctr": "100",
   "net_ltea_3phsum_kwh": "27897.1999",
   "p_3phsum_kw": "1.3493",
   "q_3phsum_kvar": "0.0311",
   "s_3phsum_kva": "1.5168",
   "tot_pf_rto": "0.8839",
   "freq_hz": "60",
   "i1_a": "2.2421",
   "i2_a": "10.2358",
   "v1n_v": "121.9041",
   "v2n_v": "121.4879",
   "v12_v": "243.3916",
   "p1_kw": "0.1869",
   "p2_kw": "1.1624",
   "neg_ltea_3phsum_kwh": "2.91",
   "pos_ltea_3phsum_kwh": "27900.1399",
   "CAL0": "100",
   "origin": "data_logger",
   "OPERATION": "noop",
   "CURTIME": "2024,04,16,23,46,11"
  }, {
   "ISDETAIL": true,
   "SERIAL": "E00202040011392",
   "TYPE": "SOLARBRIDGE",
   "STATE": "error",
   "STATEDESCR": "Error",
   "MODEL": "AC_Module_Type_E",
   "DESCR": "Inverter E00202040011392",
   "DEVICE_TYPE": "Inverter",
   "hw_version": "4405",
   "interface": "mime",
   "module_serial": "",
   "PANEL": "SPR-X22-360-E-AC",
   "slave": 0,
   "SWVER": "4.40.1",
   "PORT": "",
   "MOD_SN": "",
   "NMPLT_SKU": "",
   "DATATIME": "2024,04,16,23,27,28",
   "ltea_3phsum_kwh": "1328.2679",
   "p_3phsum_kw": "0",
   "vln_3phavg_v": "243.38",
   "i_3phsum_a": "0",
   "p_mppt1_kw": "0.0006",
   "v_mppt1_v": "21.97",
   "i_mppt1_a": "0.02",
   "t_htsnk_degc": "18",
   "freq_hz": "60",
   "stat_ind": "0",
   "origin": "data_logger",
   "OPERATION": "noop",
   "CURTIME": "2024,04,16,23,46,11"
   [... 20 more SOLARBRIDGE inverter objects with the same shape omitted; full file at the source URL ...]
  }],
 "result": "succeed"
}
```

**F22. DeviceList: PVS6 2025.06 Build 61839, daytime, NET_CONSUMPTION_LOADSIDE, exporting (negative p_3phsum_kw).** Verbatim excerpt; 29 more inverters omitted. Source: https://github.com/smcneece/ha-esunpower/blob/main/json-data/dl_cgi.json
```text
{
  "devices": [{
      "DETAIL": "detail",
      "STATE": "working",
      "STATEDESCR": "Working",
      "SERIAL": "ZTFAKE0000000000001",
      "MODEL": "PV Supervisor PVS6",
      "HWVER": "6.02",
      "SWVER": "2025.06, Build 61839",
      "DEVICE_TYPE": "PVS",
      "DATATIME": "2025,07,20,17,25,39",
      "dl_err_count": "0",
      "dl_comm_err": "6449",
      "dl_skipped_scans": "0",
      "dl_scan_time": "24",
      "dl_untransmitted": "0",
      "dl_uptime": "10599",
      "dl_cpu_load": "0.79",
      "dl_mem_used": "81080",
      "dl_flash_avail": "58953",
      "panid": 260754360,
      "CURTIME": "2025,07,20,18,03,33"
    }, {
      "ISDETAIL": true,
      "SERIAL": "PVS6MFAKE00001p",
      "TYPE": "PVS5-METER-P",
      "STATE": "working",
      "STATEDESCR": "Working",
      "MODEL": "PVS6M0400p",
      "DESCR": "Power Meter PVS6MFAKE00001p",
      "DEVICE_TYPE": "Power Meter",
      "interface": "mime",
      "production_subtype_enum": "GROSS_PRODUCTION_SITE",
      "subtype": "GROSS_PRODUCTION_SITE",
      "SWVER": "3000",
      "PORT": "",
      "DATATIME": "2025,07,20,18,03,33",
      "ct_scl_fctr": "50",
      "net_ltea_3phsum_kwh": "43417.8",
      "p_3phsum_kw": "8.0855",
      "q_3phsum_kvar": "4.0077",
      "s_3phsum_kva": "9.0634",
      "tot_pf_rto": "0.8947",
      "freq_hz": "60.1003",
      "i_a": "37.5948",
      "v12_v": "241.0823",
      "CAL0": "50",
      "origin": "data_logger",
      "OPERATION": "noop",
      "CURTIME": "2025,07,20,18,03,34"
    }, {
      "ISDETAIL": true,
      "SERIAL": "PVS6MFAKE00001c",
      "TYPE": "PVS5-METER-C",
      "STATE": "working",
      "STATEDESCR": "Working",
      "MODEL": "PVS6M0400c",
      "DESCR": "Power Meter PVS6MFAKE00001c",
      "DEVICE_TYPE": "Power Meter",
      "interface": "mime",
      "consumption_subtype_enum": "NET_CONSUMPTION_LOADSIDE",
      "subtype": "NET_CONSUMPTION_LOADSIDE",
      "SWVER": "3000",
      "PORT": "",
      "DATATIME": "2025,07,20,18,03,33",
      "ct_scl_fctr": "100",
      "net_ltea_3phsum_kwh": "-1205.65",
      "p_3phsum_kw": "-3.0282",
      "q_3phsum_kvar": "5.4882",
      "s_3phsum_kva": "6.4941",
      "tot_pf_rto": "-0.4696",
      "freq_hz": "60.1003",
      "i1_a": "22.3487",
      "i2_a": "31.5151",
      "v1n_v": "120.3994",
      "v2n_v": "120.6842",
      "v12_v": "241.0823",
      "p1_kw": "-1.8363",
      "p2_kw": "-1.1918",
      "neg_ltea_3phsum_kwh": "27202.2599",
      "pos_ltea_3phsum_kwh": "25996.5599",
      "CAL0": "100",
      "origin": "data_logger",
      "OPERATION": "noop",
      "CURTIME": "2025,07,20,18,03,34"
    }, {
      "ISDETAIL": true,
      "SERIAL": "EFAKE001",
      "TYPE": "SOLARBRIDGE",
      "STATE": "working",
      "STATEDESCR": "Working",
      "MODEL": "AC_Module_Type_E",
      "DESCR": "Inverter EFAKE001",
      "DEVICE_TYPE": "Inverter",
      "hw_version": "4405",
      "interface": "mime",
      "PANEL": "SPR-X22-360-E-AC",
      "slave": 0,
      "SWVER": "4.21.3",
      "PORT": "",
      "MOD_SN": "",
      "NMPLT_SKU": "",
      "DATATIME": "2025,07,20,18,02,24",
      "ltea_3phsum_kwh": "1513.9541",
      "p_3phsum_kw": "0.28",
      "vln_3phavg_v": "243.1",
      "i_3phsum_a": "1.15",
      "p_mppt1_kw": "0.2887",
      "v_mppt1_v": "55.42",
      "i_mppt1_a": "5.2",
      "t_htsnk_degc": "64",
      "freq_hz": "60",
      "stat_ind": "0",
      "origin": "data_logger",
      "OPERATION": "noop",
      "CURTIME": "2025,07,20,18,03,34"
    [... 29 more SOLARBRIDGE inverter objects (EFAKE002..EFAKE030) with the same shape omitted; full file at the source URL ...]
    }],
  "result": "succeed"
}
```

**F23. DeviceList: PVS6 2019.5 Build 4150.** Old firmware: uses p_mpptsum_kw, and the consumption meter has no per-leg or neg/pos fields. Keys are alphabetized in this copy. Source: https://github.com/ginoledesma/sunpower-pvs-exporter/blob/master/sunpower_pvs_notes.md
```json
    {
      "devices": [
        {
          "CURTIME": "2019,05,11,16,53,53",
          "DATATIME": "2019,05,11,16,50,00",
          "DETAIL": "detail",
          "DEVICE_TYPE": "PVS",
          "HWVER": "6.0",
          "MODEL": "PV Supervisor PVS6",
          "SERIAL": "ZT01234567890ABCDEF",
          "STATE": "working",
          "STATEDESCR": "Working",
          "SWVER": "2019.5, Build 4150",
          "dl_comm_err": "270",
          "dl_cpu_load": "0.57",
          "dl_err_count": "0",
          "dl_flash_avail": "86825",
          "dl_mem_used": "41320",
          "dl_scan_time": "0",
          "dl_skipped_scans": "0",
          "dl_untransmitted": "57",
          "dl_uptime": "2181",
          "panid": 1234567890
        },
        {
          "CAL0": "50",
          "CURTIME": "2019,05,11,16,53,53",
          "DATATIME": "2019,05,11,16,53,45",
          "DESCR": "Power Meter PVS6M01234567p",
          "DEVICE_TYPE": "Power Meter",
          "ISDETAIL": true,
          "MODEL": "PVS6M0400p",
          "OPERATION": "noop",
          "PORT": "",
          "SERIAL": "PVS6M01234567p",
          "STATE": "working",
          "STATEDESCR": "Working",
          "SWVER": "3000",
          "TYPE": "PVS5-METER-P",
          "ct_scl_fctr": "50",
          "freq_hz": "60.0859",
          "net_ltea_3phsum_kwh": "198.92",
          "origin": "data_logger",
          "p_3phsum_kw": "1.9867",
          "q_3phsum_kvar": "0.3025",
          "s_3phsum_kva": "2.013",
          "tot_pf_rto": "0.9882"
        },
        {
          "CAL0": "100",
          "CURTIME": "2019,05,11,16,53,53",
          "DATATIME": "2019,05,11,16,53,45",
          "DESCR": "Power Meter PVS6M01234567c",
          "DEVICE_TYPE": "Power Meter",
          "ISDETAIL": true,
          "MODEL": "PVS6M0400c",
          "OPERATION": "noop",
          "PORT": "",
          "SERIAL": "PVS6M01234567c",
          "STATE": "working",
          "STATEDESCR": "Working",
          "SWVER": "3000",
          "TYPE": "PVS5-METER-C",
          "ct_scl_fctr": "100",
          "freq_hz": "60.0859",
          "net_ltea_3phsum_kwh": "-65.65",
          "origin": "data_logger",
          "p_3phsum_kw": "-1.55",
          "q_3phsum_kvar": "-0.8042",
          "s_3phsum_kva": "1.784",
          "tot_pf_rto": "-0.8717"
        },
        {
          "CURTIME": "2019,05,11,16,53,53",
          "DATATIME": "2019,05,11,16,52,00",
          "DESCR": "Inverter E00000000000001",
          "DEVICE_TYPE": "Inverter",
          "ISDETAIL": true,
          "MODEL": "AC_Module_Type_E",
          "MOD_SN": "P07M01234567",
          "NMPLT_SKU": "",
          "OPERATION": "noop",
          "PORT": "",
          "SERIAL": "E00000000000001",
          "STATE": "working",
          "STATEDESCR": "Working",
          "SWVER": "118079776",
          "TYPE": "SOLARBRIDGE",
          "freq_hz": "59.99",
          "i_3phsum_a": "0.51",
          "i_mppt1_a": "2.47",
          "ltea_3phsum_kwh": "13.0464",
          "origin": "data_logger",
          "p_3phsum_kw": "0.125",
          "p_mpptsum_kw": "0.1282",
          "stat_ind": "0",
          "t_htsnk_degc": "29",
          "v_mppt1_v": "51.82",
          "vln_3phavg_v": "245.07"
        },
        {
          "CURTIME": "2019,05,11,16,53,53",
          "DATATIME": "2019,05,11,16,52,00",
          "DESCR": "Inverter E00000000000002",
          "DEVICE_TYPE": "Inverter",
          "ISDETAIL": true,
          "MODEL": "AC_Module_Type_E",
          "MOD_SN": "P07M01234568",
          "NMPLT_SKU": "",
          "OPERATION": "noop",
          "PORT": "",
          "SERIAL": "E00000000000002",
          "STATE": "working",
          "STATEDESCR": "Working",
          "SWVER": "118079776",
          "TYPE": "SOLARBRIDGE",
          "freq_hz": "59.99",
          "i_3phsum_a": "0.51",
          "i_mppt1_a": "2.49",
          "ltea_3phsum_kwh": "13.0527",
          "origin": "data_logger",
          "p_3phsum_kw": "0.1271",
          "p_mpptsum_kw": "0.1304",
          "stat_ind": "0",
          "t_htsnk_degc": "29",
          "v_mppt1_v": "51.94",
          "vln_3phavg_v": "244.82"
        },
        {
          "CURTIME": "2019,05,11,16,53,53",
          "DATATIME": "2019,05,11,16,52,00",
          "DESCR": "Inverter E00000000000003",
          "DEVICE_TYPE": "Inverter",
          "ISDETAIL": true,
          "MODEL": "AC_Module_Type_E",
          "MOD_SN": "P07M01234569",
          "NMPLT_SKU": "",
          "OPERATION": "noop",
          "PORT": "",
          "SERIAL": "E00121852034919",
          "STATE": "working",
          "STATEDESCR": "Working",
          "SWVER": "118079776",
          "TYPE": "SOLARBRIDGE",
          "freq_hz": "59.99",
          "i_3phsum_a": "0.5",
          "i_mppt1_a": "2.46",
          "ltea_3phsum_kwh": "12.7868",
          "origin": "data_logger",
          "p_3phsum_kw": "0.125",
          "p_mpptsum_kw": "0.1282",
          "stat_ind": "0",
          "t_htsnk_degc": "29",
          "v_mppt1_v": "52.11",
          "vln_3phavg_v": "244.64"
        }
      ],
      "result": "succeed"
    }
```

**F24. DeviceList at night: an inverter in STATE 'error' with NO metric fields and no DATATIME.** Prometheus exporter test fixture device_list.error.json. Source: https://github.com/ginoledesma/sunpower-pvs-exporter/blob/master/tests/resources/device_list.error.json
```json
{
  "devices": [
    {
      "CURTIME": "2019,05,14,04,06,56",
      "DATATIME": "2019,05,14,04,05,00",
      "DETAIL": "detail",
      "DEVICE_TYPE": "PVS",
      "HWVER": "6.0",
      "MODEL": "PV Supervisor PVS6",
      "SERIAL": "ZT00000000000000001",
      "STATE": "working",
      "STATEDESCR": "Working",
      "SWVER": "2019.5, Build 4150",
      "dl_comm_err": "300",
      "dl_cpu_load": "0.27",
      "dl_err_count": "0",
      "dl_flash_avail": "75649",
      "dl_mem_used": "40044",
      "dl_scan_time": "0",
      "dl_skipped_scans": "0",
      "dl_untransmitted": "9642",
      "dl_uptime": "13794",
      "panid": 1234567890
    },
    {
      "CAL0": "50",
      "CURTIME": "2019,05,14,04,06,57",
      "DATATIME": "2019,05,14,04,06,43",
      "DESCR": "Power Meter PVS6M00000001p",
      "DEVICE_TYPE": "Power Meter",
      "ISDETAIL": true,
      "MODEL": "PVS6M0400p",
      "OPERATION": "noop",
      "PORT": "",
      "SERIAL": "PVS6M00000001p",
      "STATE": "working",
      "STATEDESCR": "Working",
      "SWVER": "3000",
      "TYPE": "PVS5-METER-P",
      "ct_scl_fctr": "50",
      "freq_hz": "60",
      "net_ltea_3phsum_kwh": "294.37",
      "origin": "data_logger",
      "p_3phsum_kw": "0.0081",
      "q_3phsum_kvar": "0.3226",
      "s_3phsum_kva": "0.326",
      "tot_pf_rto": "0.0331"
    },
    {
      "CAL0": "100",
      "CURTIME": "2019,05,14,04,06,57",
      "DATATIME": "2019,05,14,04,06,43",
      "DESCR": "Power Meter PVS6M00000001c",
      "DEVICE_TYPE": "Power Meter",
      "ISDETAIL": true,
      "MODEL": "PVS6M0400c",
      "OPERATION": "noop",
      "PORT": "",
      "SERIAL": "PVS6M00000001c",
      "STATE": "working",
      "STATEDESCR": "Working",
      "SWVER": "3000",
      "TYPE": "PVS5-METER-C",
      "ct_scl_fctr": "100",
      "freq_hz": "60",
      "net_ltea_3phsum_kwh": "-103.5",
      "origin": "data_logger",
      "p_3phsum_kw": "0.4654",
      "q_3phsum_kvar": "-0.8957",
      "s_3phsum_kva": "1.0481",
      "tot_pf_rto": "0.4286"
    },
    {
      "CURTIME": "2019,05,14,04,06,57",
      "DESCR": "Inverter E00000000000001",
      "DEVICE_TYPE": "Inverter",
      "ISDETAIL": true,
      "MODEL": "AC_Module_Type_E",
      "MOD_SN": "P07M00000001",
      "NMPLT_SKU": "",
      "OPERATION": "noop",
      "PORT": "",
      "SERIAL": "E00000000000001",
      "STATE": "error",
      "STATEDESCR": "Error",
      "SWVER": "118079776",
      "TYPE": "SOLARBRIDGE",
      "origin": "data_logger"
    }
  ],
  "result": "succeed"
}
```

**F25. DeviceList: PVS6 2025.06 Build 61839, tab-indented raw output.** Shows a consumption meter (NET_CONSUMPTION_LOADSIDE, slight export in the evening) and an AC_Module_Type_G inverter with TYPE SOLARBRIDGE. Verbatim excerpt from the middle of the devices array. Source: https://github.com/cmalek/sungazer/blob/master/tests/fixtures/DeviceList/DeviceList.json
```text
			"ISDETAIL":	true,
			"SERIAL":	"PVS6M21420621c",
			"TYPE":	"PVS5-METER-C",
			"STATE":	"working",
			"STATEDESCR":	"Working",
			"MODEL":	"PVS6M0400c",
			"DESCR":	"Power Meter PVS6M12341231c",
			"DEVICE_TYPE":	"Power Meter",
			"interface":	"mime",
			"consumption_subtype_enum":	"NET_CONSUMPTION_LOADSIDE",
			"subtype":	"NET_CONSUMPTION_LOADSIDE",
			"SWVER":	"3000",
			"PORT":	"",
			"DATATIME":	"2025,06,22,00,16,18",
			"ct_scl_fctr":	"100",
			"net_ltea_3phsum_kwh":	"-3947.55",
			"p_3phsum_kw":	"-0.1813",
			"q_3phsum_kvar":	"-0.1594",
			"s_3phsum_kva":	"0.2954",
			"tot_pf_rto":	"-0.675",
			"freq_hz":	"60",
			"i1_a":	"0.7962",
			"i2_a":	"1.6042",
			"v1n_v":	"123.0548",
			"v2n_v":	"123.1005",
			"v12_v":	"246.1551",
			"p1_kw":	"-0.0361",
			"p2_kw":	"-0.1451",
			"neg_ltea_3phsum_kwh":	"14490.59",
			"pos_ltea_3phsum_kwh":	"10543.0599",
			"CAL0":	"100",
			"origin":	"data_logger",
			"OPERATION":	"noop",
			"CURTIME":	"2025,06,22,00,16,19"
		}, {
			"ISDETAIL":	true,
			"SERIAL":	"E00123412341234",
			"TYPE":	"SOLARBRIDGE",
			"STATE":	"working",
			"STATEDESCR":	"Working",
			"MODEL":	"AC_Module_Type_G",
			"DESCR":	"Inverter E00123412341234",
			"DEVICE_TYPE":	"Inverter",
			"hw_version":	"4400",
			"interface":	"mime",
			"module_serial":	"",
			"PANEL":	"SPR-A410-G-AC",
			"slave":	0,
			"SWVER":	"4.21.3",
			"PORT":	"",
			"MOD_SN":	"",
			"NMPLT_SKU":	"",
			"DATATIME":	"2025,06,22,00,15,54",
			"ltea_3phsum_kwh":	"1705.9147",
			"p_3phsum_kw":	"0.0471",
			"vln_3phavg_v":	"246.5",
			"i_3phsum_a":	"0.19",
			"p_mppt1_kw":	"0.0502",
			"v_mppt1_v":	"35.63",
			"i_mppt1_a":	"1.4",
			"t_htsnk_degc":	"33",
			"freq_hz":	"60.01",
			"stat_ind":	"0",
			"origin":	"data_logger",
			"OPERATION":	"noop",
			"CURTIME":	"2025,06,22,00,16,19"
		}, {
```

**F26. New firmware (61845): Command=DeviceList with a valid session still returns 403. This is the exact unauthorized body.** Source: https://github.com/krbaker/hass-sunpower/issues/125
```text
rock@rockpis:~$ curl -k -b ~/pvscookies.txt -c ~/pvscookies.txt -H "Authorization: basic <redacted>" https://172.27.153.1/auth?login
{"session": "<redacted, irrelevant anyway>" }                                                                '
rock@rockpis:~$ curl -k -b ~/pvscookies.txt -c ~/pvscookies.txt 'https://172.27.153.1/cgi-bin/dl_cgi?Command=DeviceList' 
{ "status":403, "error" : "Unauthorized", "path":"" }
```

**F27. New firmware (61845): the authenticated path-style /cgi-bin/dl_cgi/devices/list returns the legacy shape.** Snipped by the poster. Source: https://github.com/krbaker/hass-sunpower/issues/125
```text
$ curl -s -k -b cookies.txt -c cookies.txt https://$lanip/cgi-bin/dl_cgi/devices/list
{
        "devices":      [{
                        "DETAIL":       "detail",
                        "STATE":        "working",
                        "STATEDESCR":   "Working",
                        "SERIAL":       "ZT224085000XXXXXXXX",
                        "MODEL":        "PV Supervisor PVS6",
                        "HWVER":        "6.02",
                        "SWVER":        "2025.09, Build 61845",
                        "DEVICE_TYPE":  "PVS",
                        "DATATIME":     "2025,10,01,19,22,33",
<...snip...>
```

**F28. PVS record from a 61845 unit (HWVER 6.03) via authenticated Command=DeviceList.** CAVEAT: the poster later said this only worked because of a custom PVS setting. After reverting it, Command=DeviceList returned 403. Source: https://github.com/krbaker/hass-sunpower/issues/125
```text
❯ curl -s \
       -k \
       -b cookies.txt \
       -c cookies.txt \
       https://pvs.tworock-sp.lan/cgi-bin/dl_cgi\?Command\=DeviceList | jq
{
  "devices": [
    {
      "DETAIL": "detail",
      "STATE": "working",
      "STATEDESCR": "Working",
      "SERIAL": "ZT225185000549#####",
      "MODEL": "PV Supervisor PVS6",
      "HWVER": "6.03",
      "SWVER": "2025.09, Build 61845",
      "DEVICE_TYPE": "PVS",
      "DATATIME": "2025,10,01,15,33,48",
      "dl_err_count": "0",
      "dl_comm_err": "2586",
      "dl_skipped_scans": "0",
      "dl_scan_time": "1568",
      "dl_untransmitted": "0",
      "dl_uptime": "675603",
      "dl_cpu_load": "1.04",
      "dl_mem_used": "102756",
      "dl_flash_avail": "56854",
      "panid": 2493629898,
      "CURTIME": "2025,10,01,16,16,19"
    },
[etc]
```

**F29. PVS5 2025.10 Build 5408 (new firmware): authenticated devices/list over HTTPS on the installer LAN.** Shows the PVS5 MODEL/HWVER and the PVS5M0400p meter model. 'redacted' is the poster's. Source: https://github.com/krbaker/hass-sunpower/issues/125
```text
{
        "devices":      [{
                        "DETAIL":       "detail",
                        "STATE":        "working",
                        "STATEDESCR":   "Working",
                        "SERIAL":       redacted,
                        "MODEL":        "PV Supervisor PVS5",
                        "HWVER":        "3.3",
                        "SWVER":        "2025.10, Build 5408",
                        "DEVICE_TYPE":  "PVS",
                        "DATATIME":     "2025,10,19,22,00,00",
                        "dl_err_count": "0",
                        "dl_comm_err":  "2637",
                        "dl_skipped_scans":     "0",
                        "dl_scan_time": "4",
                        "dl_untransmitted":     "792381",
                        "dl_uptime":    "166692",
                        "dl_cpu_load":  "0.60",
                        "dl_mem_used":  "40816",
                        "dl_flash_avail":       "12564",
                        "panid":        1486040185,
                        "CURTIME":      "2025,10,19,22,11,16"
                }, {
                        "ISDETAIL":     true,
                        "SERIAL":       redacted,
                        "TYPE": "PVS5-METER-P",
                        "STATE":        "working",
                        "STATEDESCR":   "Working",
                        "MODEL":        "PVS5M0400p",
...METER-C..panels..
}
```

**F30. GET /cgi-bin/dl_cgi/supervisor/info (unauthenticated, PVS6 2025.09 Build 61845), tab-indented raw.** Source: https://github.com/krbaker/hass-sunpower/issues/125
```json
{
	"result":	"succeed",
	"supervisor":	{
		"SWVER":	"2025.09, Build 61845",
		"SERIAL":	"<redacted>",
		"MODEL":	"PVS6",
		"BUILD":	61845,
		"FWVER":	"1.0.0",
		"SCVER":	1630652920,
		"EASICVER":	131329,
		"SCBUILD":	1188,
		"WNSERIAL":	16,
		"WNMODEL":	400,
		"WNVER":	3000
	}
}
```

**F31. Unauthenticated supervisor/info response (build 61845, serial redacted by the reporter), with the curl command.** Source: https://github.com/krbaker/hass-sunpower/issues/125
```text
curl http://172.27.153.1/cgi-bin/dl_cgi/supervisor/info
{
        "result":       "succeed",
        "supervisor":   {
                "SWVER":        "2025.09, Build 61845",
                "SERIAL":       "xxx",
                "MODEL":        "PVS6",
                "BUILD":        61845,
                "FWVER":        "1.0.0",
                "SCVER":        1630652920,
                "EASICVER":     131329,
                "SCBUILD":      1188,
                "WNSERIAL":     16,
                "WNMODEL":      400,
                "WNVER":        3000
        }
}
```

**F32. Command=Start response, PVS6 2025.06 Build 61839.** Source: https://github.com/cmalek/sungazer/blob/master/tests/fixtures/Start/Start.json
```json
{
	"result":	"succeed",
	"supervisor":	{
		"SWVER":	"2025.06, Build 61839",
		"SERIAL":	"ZT214285000549A0621",
		"MODEL":	"PVS6",
		"BUILD":	61839,
		"FWVER":	"1.0.0",
		"SCVER":	1630652920,
		"EASICVER":	131329,
		"SCBUILD":	1188,
		"WNSERIAL":	16,
		"WNMODEL":	400,
		"WNVER":	3000
	}
}
```

**F33. Command=Start response, PVS6 2019.5 Build 4150 (older firmware: no BUILD field).** Source: https://github.com/ginoledesma/sunpower-pvs-exporter/blob/master/sunpower_pvs_notes.md
```json
    {
      "result": "succeed",
      "supervisor": {
        "FWVER": "1.0.0",
        "MODEL": "PVS6",
        "SERIAL": "ZT01234567890ABCDE",
        "SWVER": "2019.5, Build 4150"
      }
    }
```

**F34. Command=Get_Comm response (network interfaces; PVS on Wi-Fi sta0).** Source: https://github.com/cmalek/sungazer/blob/master/tests/fixtures/Get_Comm/Get_Comm.json
```json
{
    "result":   "succeed",
    "networkstatus":    {
        "interfaces":   [{
                "interface":    "wan",
                "internet": "down",
                "ipaddr":   "",
                "link": "disconnected",
                "mode": "wan",
                "sms":  "unreachable",
                "state":    "down"
            }, {
                "interface":    "plc",
                "internet": "down",
                "ipaddr":   "",
                "link": "disconnected",
                "pairing":  "unpaired",
                "sms":  "unreachable",
                "speed":    0,
                "state":    "down"
            }, {
                "interface":    "sta0",
                "internet": "up",
                "ipaddr":   "192.168.10.239",
                "signal":   "-48",
                "sms":  "reachable",
                "ssid": "Starfield",
                "status":   "connected"
            }, {
                "interface":    "cell",
                "internet": "down",
                "ipaddr":   "",
                "is_alwayson":  false,
                "is_primary":   false,
                "link": "connected",
                "modem":    "MODEM_OK",
                "provider": "UNKNOWN",
                "signal":   0,
                "sim":  "SIM_READY",
                "sms":  "unreachable",
                "state":    "DOWN",
                "status":   "NOT_REGISTERED"
            }],
        "system":   {
            "interface":    "sta0",
            "internet": "up",
            "sms":  "reachable"
        },
        "ts":   "1635315583"
    }
}
```

**F35. Command=CheckFW response.** Source: https://github.com/cmalek/sungazer/blob/master/tests/fixtures/CheckFW/CheckFW.json
```json
{
  "url": "none"
}
```

**F36. Command=Stop response.** Gino's notes show `{"result": "succeed"}` instead. Source: https://github.com/cmalek/sungazer/blob/master/tests/fixtures/Stop/Stop.json
```json
{
  "result": "success"
}
```

**F37. Command=GridProfileGet response.** Source: https://github.com/cmalek/sungazer/blob/master/tests/fixtures/GridProfileGet/GridProfileGet.json
```json
{
    "result":   "succeed",
    "active_name":  "IEEE-1547a-2014 + 2020 CA Rule21",
    "active_id":    "816bf3302d337a42680b996227ddbc46abf9cd05",
    "pending_name": "IEEE-1547a-2014 + 2020 CA Rule21",
    "pending_id":   "816bf3302d337a42680b996227ddbc46abf9cd05",
    "percent":  100,
    "supported_by": "ALL",
    "status":   "success"
}
```

**F38. Legacy dl_cgi DeviceList consumption meter with GROSS_CONSUMPTION_LINESIDE subtype (export counter 0).** Source: https://github.com/krbaker/hass-sunpower/issues/83
```json
{
  "ISDETAIL": true,
  "SERIAL": "PVS6M22433031c",
  "TYPE": "PVS5-METER-C",
  "STATE": "working",
  "STATEDESCR": "Working",
  "MODEL": "PVS6M0400c",
  "DESCR": "Power Meter PVS6M22433031c",
  "DEVICE_TYPE": "Power Meter",
  "interface": "mime",
  "consumption_subtype_enum": "GROSS_CONSUMPTION_LINESIDE",
  "subtype": "GROSS_CONSUMPTION_LINESIDE",
  "SWVER": "3000",
  "PORT": "",
  "DATATIME": "2024,06,11,11,38,25",
  "ct_scl_fctr": "100",
  "net_ltea_3phsum_kwh": "10699.04",
  "p_3phsum_kw": "0.4933",
  "q_3phsum_kvar": "-0.0231",
  "s_3phsum_kva": "0.6048",
  "tot_pf_rto": "0.8172",
  "freq_hz": "60",
  "i1_a": "3.033",
  "i2_a": "1.8811",
  "v1n_v": "123.0921",
  "v2n_v": "123.0526",
  "v12_v": "246.1445",
  "p1_kw": "0.2917",
  "p2_kw": "0.2015",
  "neg_ltea_3phsum_kwh": "0",
  "pos_ltea_3phsum_kwh": "10699.2",
  "CAL0": "100",
  "origin": "data_logger",
  "OPERATION": "noop",
  "CURTIME": "2024,06,11,11,38,26"
}
```

**F39. Legacy dl_cgi PVS supervisor entry showing the untransmitted-to-cloud buffer field.** Source: https://github.com/krbaker/hass-sunpower/issues/83
```json
{
  "DETAIL": "detail",
  "STATE": "working",
  "STATEDESCR": "Working",
  "MODEL": "PV Supervisor PVS6",
  "HWVER": "6.02",
  "SWVER": "2023.3, Build 61410",
  "DEVICE_TYPE": "PVS",
  "DATATIME": "2024,06,11,11,35,00",
  "dl_err_count": "0",
  "dl_comm_err": "304",
  "dl_skipped_scans": "0",
  "dl_scan_time": "2",
  "dl_untransmitted": "752515",
  "dl_uptime": "273871",
  "dl_cpu_load": "0.57",
  "dl_mem_used": "87044",
  "dl_flash_avail": "53653",
  "CURTIME": "2024,06,11,11,38,25"
}
```

**F40. Legacy dl_cgi 403 error body (firmware 61839 and later, without auth).** Source: https://github.com/krbaker/hass-sunpower/issues/110
```json
{ "status":403, "error" : "Unauthorized", "path":"" }
```

**F41. telemetry-ws WebSocket message (port 9002).** Source: https://gist.github.com/koleson/5c719620039e0282976a8263c068e85c
```json
{"notification": "power", "params":{"time":1742867730,"soc":0.6,"ess_p":-0.007,"ess_en":-2596.0199999999988}}
```

### SunStrong cloud and app (for wording only; our client never calls the cloud)

**F42. FetchCurrentPower GraphQL request and response (SunStrong cloud, kW).** Source: https://github.com/niallo/sunpower-scraper/blob/main/README.md
```text
POST https://edp-api-graphql.mysunstrong.com/graphql
{"operationName":"FetchCurrentPower","variables":{"siteKey":"<site_key>"},"query":"query FetchCurrentPower($siteKey: String!) { currentPower(siteKey: $siteKey) { production consumption storage grid timestamp } }"}

Response (abridged):
{"data":{"currentPower":{"production":1.2,"consumption":0.8,"storage":-0.4,"grid":0.1,"timestamp":1704067200000}}}
(timestamp is epoch ms; grid sign 'varies by system' per README)
```

**F43. Panels GraphQL query (verbatim from the app bundle, per sg1888).** Source: https://github.com/sg1888/SunPower-Sunstrong-Data-Downloader/blob/main/sunstrong_downloader.py
```graphql
query Panels($date: String!, $siteKey: String!) {
  panels(date: $date, siteKey: $siteKey) {
    hasPanelLayout
    siteDailyEnergyProduction { timestamp value }
    siteHourlyPowerProduction { timestamp value }
    panels {
      serialNumber
      dailyEnergyProduction
      sevenDayAverage
      lastCommunicationTimestamp
      energyColorCode
      peakPowerProduction { timestamp value }
      hourlyData { timestamp power energy powerColorCode }
      layout { xCoordinate yCoordinate rotation azimuth orientation }
    }
  }
}
```

**F44. Panels response TypeScript shape, including alerts and weather.** Source: https://github.com/BoxenOfDonuts/SolarMonitoring/blob/main/src/models/psv-types.d.ts
```text
panels: { hasPanelLayout: boolean; siteDailyEnergyProduction: { timestamp: string; value: number }; siteHourlyPowerProduction: { timestamp: string; value: number | null }[]; panels: { serialNumber: string; dailyEnergyProduction: number; sevenDayAverage: number; lastCommunicationTimestamp: string; peakPowerProduction: { timestamp: string; value: number }; energyColorCode: number; alerts: { alertStatus: string; deviceSerialNumber: string; deviceType: string; deviceKey: string; alertId: string; alertType: string; eventTimestamp: string }[] | null; hourlyData: { timestamp: string; power: number; energy: number; powerColorCode: number }[]; layout: { xCoordinate: number; yCoordinate: number; rotation: number; azimuth: number; orientation: null } }[]; weather: any }
Example alertType: "mySunPowerPanelTempNoCommunication"; alertStatus: "Open" (panels.ts)
```

**F45. Analyze and aggregate energy GraphQL queries (verbatim from the app bundle, per sg1888).** Source: https://github.com/sg1888/SunPower-Sunstrong-Data-Downloader/blob/main/sunstrong_downloader.py
```text
query FetchAggregationEnergy($interval: String!, $start: String!, $end: String!, $siteKey: String!) {
  energy(interval: $interval, start: $start, end: $end, siteKey: $siteKey) {
    totalProduction
    totalConsumption
    netGridImportExport
    netStorageChargedDischarged
  }
}

query FetchAnalyzeData($interval: String!, $end: String!, $start: String!, $siteKey: String!) {
  energy(interval: $interval, start: $start, end: $end, siteKey: $siteKey) {
    tooltipProductionTotals { total dateString }
    tooltipConsumptionTotals { total dateString }
    tooltipStorageTotals { total dateString }
    tooltipGridTotals { total dateString }
  }
}

query FetchPowerData($interval: String!, $end: String!, $start: String!, $siteKey: String!) {
  power(interval: $interval, end: $end, start: $start, siteKey: $siteKey) {
    powerDataSeries { powerProduction: production powerConsumption: consumption powerStorage: storage powerGrid: grid }
  }
}
(powerDataSeries fields are lists of [timestamp, value, quality]; interval sent lowercase: five_minute, quarter_hour, hour, day; energy: day, month, year)
```

**F46. PVS LiveData fields mapped to app labels.** Source: https://gist.github.com/koleson/5c719620039e0282976a8263c068e85c
```text
LiveData (published every 2 s on MQTT 'live' topic):
- float production_pwr_kw - shown as power from panels on home illustration / tab
- float net_consumption_pwr_kw - shown as power to/from grid on home illustration / tab
- float battery_pwr_kw - shown as power to/from battery where applicable on home illustration / tab
- float battery_soc_val - shown as remaining battery % on SunVault tab
- MIDState mid_state_enum - used to pick descriptive text (?) on home illustration / tab
- float site_load_pwr_kw - shown as "Home Usage" power on home illustration / tab
- uint32 backup_time_remaining_min - shown as hours/minutes remaining on SunVault tab during grid-down
```
(Verifier correction: the 2 s publishing happens only after the server sends a LiveData request, which lasts 300 s. By default the PVS uploads every 5 min. This requires a rooted PVS, so it is not a data source for us.)

**F47. Analyze Day view text transcription (iPad App Store screenshot; the energy balance is consistent).** Source: https://is1-ssl.mzstatic.com/image/thumb/PurpleSource211/v4/8a/e5/6d/8ae56d95-827f-8345-63fe-f23ccf9dbd62/7c3ebfb1-c5f6-4201-8a8a-1eaf591d442c_16.png/1290x2796bb.jpg
```text
Tabs: Day | Month | Year | Lifetime | [calendar]
Date: Thursday, 5/26/22
Hour tooltip: "Thursday, 05/26/22 11 am - 12 pm"
  Solar Produced 2.7 kWh
  Home Usage 0.5 kWh
  Exported to Grid 2.1 kWh
  Battery Discharged 0 kWh
Summary:
  Home Consumption ...... 9.4 kWh
  Solar Production ...... 15.0 kWh
  Net Storage Usage (Charge) ...... -1.8 kWh
  Net Grid Usage (Export) ...... -3.9 kWh
Toggle: ENERGY | POWER
Chart: hourly bars 12am..12am, y-axis -3.0 to 3.0 kWh
Energy Mix for Thu, 5/26/22: [semicircle gauge] 160
```

**F48. Home tab text transcription (phone App Store screenshot).** Source: https://is1-ssl.mzstatic.com/image/thumb/PurpleSource211/v4/21/90/3b/21903bd4-155c-928b-962a-08a25f0b24fb/home-info-ios-6-1.png/600x1300bb-60.jpg
```text
Right now [v]
Solar is powering your home and exporting to the grid.
8.5 kW SOLAR
0 kW BATTERY
8.1 kW GRID
0.4 kW HOME USAGE
Tabs: HOME | SUNVAULT | ANALYZE | PROFILE
Other status sentences seen in other screenshots: "Your home is being powered by the battery." / "Storage is powering your home."
```

**F49. SunVault tab text transcription (phone and iPad App Store screenshots).** Source: https://is1-ssl.mzstatic.com/image/thumb/PurpleSource221/v4/8c/cb/2a/8ccb2a47-e037-9be9-e04f-87c94582675a/sv-info-ios-6-1.png/600x1300bb-60.jpg
```text
BATTERY STATUS: READY            (iPad: BATTERY STATUS: POWERING HOME)
BATTERY MODE: SELF-SUPPLY        (iPad: BATTERY MODE: COST SAVINGS; 2020 Android: BATTERY SETTING: COST SAVINGS)
EDIT
CHARGE RESERVED: 20 %            (iPad: 40 %)
*SunVault will not discharge below this level
Battery graphic: 99%
```

**F50. sg1888 CSV output columns (cloud export).** Source: https://github.com/sg1888/SunPower-Sunstrong-Data-Downloader/blob/main/README.md
```text
power  - timestamp, production_kw, consumption_kw, storage_kw, grid_kw
energy - bucket_start, production_kwh, consumption_kwh, net_grid_import_export_kwh, net_storage_kwh
panels (hourly) - timestamp, serialNumber, power_w, energy_kwh
panels (daily) - date, serialNumber, dailyEnergyProduction_kwh, sevenDayAverage, peakTimestamp, peakValue, energyColorCode, lastCommunicationTimestamp
panels (layout) - serialNumber, xCoordinate, yCoordinate, rotation, azimuth, orientation
```

**F51. Legacy SunPower portal GetCurrentPower response (2016; truncated at the source).** Source: https://github.com/CordThomas/sunpower/blob/master/README.org
```text
{
    "StatusCode": "200",
    "ResponseMessage": "Success",
    "Payload": {
        "AddressId": 91299,
        "CurrentProduction": 2.914,
        "SystemList": [
            {
                "DateTimeReceived": "2016-07-10T14:35:00",
                "Production": 2.914
            }
        ]
```

### Duplicate fixtures (content already above)

- **"varserver livedata (app-level Production / Net / Home Usage)"**, source https://github.com/SunStrong-Management/pypvs/blob/main/doc/LocalAPI.md: same JSON as the first block of F6. The command line there is a multi-line curl to `"https://$ip/vars?match=livedata&fmt=obj&cache=ldata"`.
- **"varserver livedata query (cached, fmt=obj)"**, same source: same JSON as the first block of F6. The command line is `GET https://$ip/vars?match=livedata&fmt=obj&cache=ldata`.
- **"varserver equivalent of the legacy meter records"** and **"varserver meter data (production 'p' and consumption 'c')"**, same source: same JSON as the meter block of F7. Command lines: a multi-line curl, and `GET https://$ip/vars?match=meter/data&fmt=obj&cache=mdata` respectively.
- **"varserver inverter data at dusk"**, same source: same as the inverter block of F7, without the `...` line. The command line is `GET https://$ip/vars?match=inverter/data&fmt=obj&cache=mdata`. Note the inverter `msmtEps` 03:35Z lags the meter's 04:10Z.
- **"Auth login exchange"**, same source: a subset of F1 (single-line curl plus the `{"session": ...}` response).
- **"PVS6 public varserver network/status variable definitions (CSV rows)"**, source CSV6: rows taken from F10.

---

## 7. Unknowns to observe on the real device

Do these after the PVS has moved to the main network. Save every raw response as a new fixture.

1. **Model and firmware:** `/sys/info/model`, `sw_rev`, `hwrev`, and `supervisor/info` `BUILD`. This settles PVS5 vs PVS6, the build compared with 61840/5408/5412, WebSocket availability, and whether `flashwear_type_b` exists.
2. **System type:** `/sys/info/sys_type` (PV-only or Storage). This decides whether the SunVault and battery rows apply at all.
3. **Consumption metering:**
   - Is there a `c` meter?
   - Is it NET_CONSUMPTION_LOADSIDE or GROSS_CONSUMPTION_LINESIDE? Varserver does not expose this. Infer it from whether `c`-meter `p3phsumKw` goes negative while exporting and `negLtea3phsumKwh` grows, or read `subtype` once from authenticated `devices/list`.
   - Are the CTs placed correctly? Compare our numbers with the app.
   - With no CTs, what do `net_*` and `site_load_*` contain?
4. **Livedata refresh under HTTP polling with the WebSocket telemetry off:** sample `/sys/livedata/*` every 10 s for a few minutes and check whether `time` and the values change. This determines whether 60 s livedata polling is worth doing.
5. **Session behavior:**
   - The actual timeout.
   - Whether logging in again returns the same session id.
   - Which status an expired session returns (401, 403, 500, or an empty 200).
   - Whether a plain-HTTP `Cookie:` header is accepted (diagnostic only; do not depend on it).
6. **Password case sensitivity** (only matters if the last 5 serial characters include letters).
7. **TLS certificate** subject, issuer and expiry, and whether it changes across reboots or firmware updates.
8. **Cache behavior:**
   - Does a named cache survive a reboot?
   - Does an empty cache return 400?
   - Does a cached inverter set pick up inverters that appear later?
   - The PVS's POST size limit.
9. **Inverters at night:** are they absent every night, or only after a nighttime reboot? Are stale entries returned with an old `msmtEps`? How long does it take for all of them to report after sunrise?
10. **Inverter inventory:** the number of inverters and their `prodMdlNm`, which sets the expected count used for flagging.
11. **Nightly reboot:** does it happen at 07:00 UTC on this unit's firmware, and how long is the outage (watch `uptime`)? Do livedata `*_en` counters hold across reboots?
12. **Counter cross-checks:**
    - Does `pv_en` equal `p`-meter `netLtea3phsumKwh`?
    - Does `net_en` equal `c`-meter `netLtea3phsumKwh`?
    - Do our daily Δ`site_load_en`, Δ`pv_en` and Δ`net_en` match the app's Home Consumption, Solar Production and Net Grid Usage? (Analyze needs Premium. If it is not available, compare the free "Right now" kW values.)
13. **`midstate` integer meanings** (2 seen) and, for storage sites, ESS pos/neg direction, `opMode` values, and `customerSocVal` vs `soc`.
14. **Network identity:**
    - The PVS's Wi-Fi MAC as the router lists it, whether it uses OUI 00:22:F2, and the DHCP hostname.
    - What `/sys/info/active_interface` reports on Wi-Fi (`wan0` appears in the fixtures).
    - How `/net/*/state` maps to the app's "System is communicating via:" values.
15. **mDNS:** does the PVS advertise `_pvs6._tcp` (or `_pvs5._tcp`) on the main network?
16. **Wi-Fi join:** does the PVS join the main SSID on 2.4 GHz with the router's default security? (WPA3 trouble is suspected but unconfirmed.)
17. **IP stability** without a reservation (moot once a reservation is set).
18. **Firmware hangs:** does the `flashwear_type_b` request hang on this unit? (Keep the 15 s timeout anyway.)
19. **Legacy `devices/list` on this unit:** does it work with auth, and how slow is it? Read it once, not on a schedule.
20. **Polling load:** watch `uptime`, `cpu_usage` and reboot frequency over the first weeks at the 300 s poll rate.
21. **App wording in the user's current app version:**
    - Does "(Discharge)" appear?
    - Bucket sizes for Month, Year and Lifetime.
    - Confirm the Energy Mix formula.
    - Does the Savings card exist, and with what labels?
    - Labels on the Panels detail screen.
    - Is "Exported to Grid" per hour net or gross?
    - Which views are paywalled?
22. **PVS cloud buffering after an outage:** does the app backfill a gap later, and how long a gap does it cover? (2017 anecdote only.)