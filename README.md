# Solar Monitor

> **Disclaimer:** This project was generated with AI assistance. Review the code before relying on it, and treat the money figures as estimates, not a bill.

Reads the SunPower PVS (the solar monitoring box) directly over the home network, logs every panel 24/7, and serves a simple dashboard for the family. It needs no SunStrong cloud and no Premium subscription.

- **Home:** a picture of what the system is doing right now (Solar, Home and Grid power), a warnings card (panel health, plus the PG&E check's warnings when that check is on), today's totals (Solar, Home use, Grid and Energy Mix), the Money card and today's chart by hour.
- **History:** Day, Week, Month, Year and Lifetime charts of Solar Production and Home Consumption, with Net Grid Usage in the totals and the table. With money estimates on, a **$** button shows the same periods in dollars.
- **Panels:** each panel's energy today and power now, with status colors. Tap a panel to see its last 7 days.
- **Troubleshoot** (at the bottom of every screen): runs the connection test on the Mac and shows what the logger last recorded, with what to try for each problem.
- **Check against PG&E** (optional, at the bottom of every screen): compares the PVS's grid readings with PG&E's own meter, hour by hour, so a current sensor that reads wrong shows up within a day or two.

## What you need

- **A SunPower PVS6** (the monitoring box) on firmware build 61840 or newer. The connection test (step 3) checks the build and says so if it is too old; update it from the SunStrong Connect app.
- **A Mac that stays on**, such as a Mac mini, on the same home network as the PVS. The background service and these instructions are for macOS.
- **Python 3.11 or newer** (see below).
- **Optional, for money estimates:** PG&E electricity on NEM 2.0 with the E-TOU-C rate. With any other utility or plan, leave the `BILLING_*` settings empty; everything else still works.

It uses only the Python standard library, so the only thing to install is Python 3.11 or newer (the optional [check against PG&E](#check-against-pge-optional) also needs the `opower` package). macOS's built-in `python3` is too old (3.9), so install Python from [python.org](https://www.python.org/downloads/macos/) (its path stays the same across updates) and use the versioned command it adds, for example `python3.13`, everywhere this README says `python3`. With a Python that is too old, every command stops with a message like:

```text
Solar Monitor needs Python 3.11 or newer, but /usr/bin/python3 is Python 3.9.6. Install a newer Python (for example from python.org) and run the command again with it, for example python3.13 instead of python3.
```

## Get the code

Clone it into your home folder, not Downloads, Desktop or Documents (step 4 explains why):

```sh
git clone https://github.com/km322/solar-monitor.git ~/solar-monitor && cd ~/solar-monitor
```

The first time you run `git`, macOS offers to install its command line developer tools. Click **Install**, then run the command again. Run every command in this README from the `~/solar-monitor` folder.

## 1. Put the PVS on the main Wi-Fi

Most routers keep guest-network devices walled off from everything else, including other guest devices, so the PVS must be on the main network.

1. In the SunStrong Connect app, open **Profile > Wi-Fi Settings** and stand near the PVS.
2. The PVS only joins 2.4 GHz networks. If it can't find yours, turn on your router's 2.4 GHz (sometimes called "legacy devices") option while you set it up.
3. Wait up to 15 minutes, then run the connection test (step 3).
4. Reserve the PVS's address so it never changes: in your router's app, add a DHCP (IP) reservation for the PVS.

## 2. Configure

Private values live in `.env`, which git ignores. Create it from the template, then fill it in:

```sh
cp .env.example .env && chmod 600 .env
```

```sh
# Full PVS serial, or just its last 5 characters (the login password).
PVS_SERIAL=
# The reserved address, e.g. 192.168.1.50. Empty = scan for it.
PVS_HOST=
# Optional: the PVS's MAC address, to find it quickly if its address changes.
PVS_MAC=
SOLAR_SITE_NAME=Our Solar
# Optional: fill in both to ask for a username and password before showing the dashboard.
DASHBOARD_USERNAME=
DASHBOARD_PASSWORD=
# Optional: your pge.com sign-in, for "Check against PG&E" (see below). Leave both empty to turn it off.
PGE_USERNAME=
PGE_PASSWORD=
```

With `PVS_MAC` set, `PVS_HOST` can stay empty: the service finds the PVS's current address from its MAC address. The connection test (step 3) prints the MAC address to copy into `PVS_MAC`. If you later move the PVS from Wi-Fi to an Ethernet cable, its MAC address changes; the log says so, and you update `PVS_MAC`.

With `DASHBOARD_USERNAME` and `DASHBOARD_PASSWORD` both set, the dashboard shows a sign-in page first, and nothing else (pages or data) until the right username and password are given. The username ignores capital letters; the password does not. Tick **Stay signed in for a week** to stay signed in on that phone or computer for 7 days, even after closing the browser; without it, closing the browser signs you out (and a session lasts at most 12 hours). **Sign out** is at the top right. After 5 wrong tries in a row, that device must wait 15 minutes. Changing either value signs everyone out. Put the password in single quotes if it contains ` #` or starts or ends with a space, for example `DASHBOARD_PASSWORD='our #1 sun'`; otherwise it is cut short at the ` #`. With only one of them set, the dashboard stays open and `logs/solar.log` says which one is missing. The dashboard uses plain HTTP, so the password crosses your home Wi-Fi unencrypted, like everything else the dashboard shows; don't reuse an important password.

`config.toml` holds only settings that say nothing about your household: the time zone, the dashboard port and how often to poll. Everything private (the PVS serial, address and MAC address, the site name, all bill details and the pge.com sign-in) lives only in `.env`. Real environment variables override `.env`.

## 3. Test the connection

```sh
python3 -m solar_monitor.check            # real PVS
python3 -m solar_monitor.check --mock     # practice run against a fake PVS
```

Before it sends the password, the test checks that the device it found is a PVS with your serial. It then logs in and prints the live numbers and every panel. Without a serial it stops and asks you to set `PVS_SERIAL`. Run it in daylight: at night the panels stop reporting, and the test says their data is hours old. Readings are saved to `captures/` with serial numbers masked.

Once the service runs (step 4), the dashboard's **Troubleshoot** link runs the same test without a terminal. It runs inside the service, so it also shows whether the service itself can reach the PVS, and it adds the logger's last reading. Each press runs a new test (presses while one is running share it); it saves nothing to `captures/`.

## 4. Run it on the always-on Mac

1. **Keep the project out of Downloads.** macOS blocks background services from reading Downloads, Desktop, Documents, iCloud Drive and external drives. If you cloned it into `~/solar-monitor`, you're set. Otherwise move the whole folder, including your `.env` (hidden in Finder; press **Cmd+Shift+.** to show it). For example:
   ```sh
   mv ~/Downloads/solar-monitor ~/solar-monitor && cd ~/solar-monitor
   ```
2. **Keep the Mac awake and logged in.** A desktop Mac (for example a Mac mini) is assumed. In System Settings:
   - Turn on **Energy > Prevent automatic sleeping when the display is off**.
   - Turn on **Energy > Start up automatically after a power failure**.
   - Optional, for restarting on its own after a power outage: turn off **Privacy & Security > FileVault**, then turn on **Users & Groups > Automatically log in as** (your user). Automatic login only works with FileVault off.

   **About FileVault:** FileVault encrypts the Mac's disk, so a stolen Mac's files (including `.env` and the solar history) can't be read. Turning it off trades that protection for hands-off restarts. If you'd rather keep it on, everything still works; the only difference is that after a power outage someone has to type the Mac's password at the login screen before the service starts again, and readings are missed until then (the energy itself is recovered afterwards, marked as estimated).

   On a laptop, use **Battery > Options > Prevent automatic sleeping on power adapter when the display is off**, keep it plugged in with the lid open, and start it by hand after a power outage (laptops have no automatic start-up).
3. **Install the service.** It starts now and at every login, and restarts itself if it ever crashes or hangs:
   ```sh
   python3 -m solar_monitor.service install
   ```
   Stay at the Mac for a few minutes. When macOS asks to let Python find devices on your local network, click **Allow**, and check that Python is turned on under **System Settings > Privacy & Security > Local Network**. The connection test in step 3 runs from Terminal, which macOS always allows, so only `status` (or the dashboard's **Troubleshoot** link, once the dashboard opens) shows whether the service itself can reach the PVS. After about 5 minutes run:
   ```sh
   python3 -m solar_monitor.service status
   ```
   It shows whether the service is running and the last poll, for example `Last poll: OK at 2026-11-28 10:05:45 (2 min ago).` If it says `FAILED`, the Local Network permission is the usual cause. If the macOS firewall is on, also allow incoming connections for Python under **System Settings > Network > Firewall > Options**, and check this again after upgrading Python.

   To remove the service, run `python3 -m solar_monitor.service uninstall`.
4. **Open the dashboard** on any phone, tablet or computer on the home Wi-Fi: `http://<mac-name>.local:8080`, where `<mac-name>` is the **Local hostname** under **System Settings > General > Sharing**. The exact addresses are printed in `logs/solar.log` at startup. Use one of those (the Mac's `.local` name or its IP address); other names, such as one the router gives the Mac, are refused with a short page that says which address to open. On an iPhone or iPad, tap **Share > Add to Home Screen** to make it an app icon for your family.

To try the dashboard without a PVS, run `python3 -m solar_monitor.run --demo --port 8081` and open http://localhost:8081 (a different port, so it doesn't clash with the running service). It shows two months of simulated data, including an outage, two failing panels and a made-up bill balance.

## Maintenance

- **Update:** `git pull`, then `python3 -m solar_monitor.service install`. Installing again restarts the service, and dashboards that are already open reload themselves. After changing or upgrading Python, run `service install` again with the new Python; `status` warns when the Python the service uses no longer exists.
- **Back up** the database while the service runs (the logged history can't be fetched again from the PVS):
  ```sh
  sqlite3 data/solar.db ".backup $HOME/solar-backup.db"
  ```
- **Move to a new Mac:** make a backup as above, then copy the project folder and `.env` to the new Mac and put the backup at `data/solar.db`. Run `python3 -m solar_monitor.service uninstall` on the old Mac, and do step 4 on the new one.
- **Version:** the dashboard shows it at the bottom of the page, and `python3 -m solar_monitor.run --version` prints it.
- **If the dashboard is down or stale:** if it opens, press **Troubleshoot** at the bottom. Otherwise run `python3 -m solar_monitor.service status`, then read `logs/solar.log`. It is rotated at 5 MB, with 3 old files kept. Crashes before logging starts go to `logs/launchd.err.log`. The usual causes are the Local Network permission, FileVault (the Mac waiting for its password after a power outage) or the PVS being off the Wi-Fi.

## Money (PG&E NEM 2.0 estimates)

The dashboard estimates money using PG&E's billing rules for NEM 2.0 on E-TOU-C, documented in `docs/pge-billing-spec.md`. The Home **Money** card shows:

- **Saved today:** what solar took off today's bill. Each hour's solar is valued at that hour's price (peak is 4-9 PM), minus a small state charge on power sent to the grid. It also says how much of that was credit for power sent out. It shows `--` until today's first reading.
- **Cost today:** grid power bought, minus the credit for power sent out, plus the daily fixed charge.
- **Price now:** Peak or Off-peak, the price per kWh and when it changes, with a strip of today's hours.
- **True-up balance:** your running balance for the year (credit or owed), as if it were settled today, and the month it settles. Under it: fees that credit can't pay ("Still to pay"), when unused credit expires, and about what PG&E pays for extra power once those fees are taken out. If days since the last bill are missing from the log, it names them, for example "Missing days: Nov 10 to Nov 26".
- **Notes under the card** when they apply: rates may be out of date (PG&E usually changes them in January), some settings use defaults, PG&E may not supply your power, or the estimates leave out a CARE, FERA or Medical Baseline discount.

History's **$** view shows each period's cost without solar, your cost (bought minus solar credit), the cost with the fixed charge, and what solar saved. Daily figures use the same hourly prices, so the rows of Day, Week and Month add up to their totals (give or take a few cents of rounding). PG&E's baseline adjustment is worked out per month, so it appears only in totals that cover whole calendar months (Month, Year and Lifetime, where Saved and Without solar include it) and in the true-up balance. Periods that include energy shared out after a logger outage are marked estimated; once PG&E's hourly data covers the outage, its hours are priced from that data instead and drawn striped in PG&E's gold and blue (see [Filling in outages](#filling-in-outages-from-pges-data)).

Your plan details are private, so they go in `.env` as `BILLING_*` values copied from your PG&E bill (`.env.example` says where each one is printed). Values can be pasted as printed: the true-up month as `2027-01` or `01/2027`, amounts with `$` and commas, and codes like `ETOUC`, `NEM 2.0`, `NEM2S` or `PG&E` (as the provider, `PG&E` means PG&E supplies your power). A value that can't be understood is skipped with a warning in `logs/solar.log` that names the setting. An unknown rate schedule, program or utility turns money off. Leave them all empty to turn money off.

The True-up balance appears only after you copy the year-to-date NEM numbers from your latest statement into the `BILLING_SEED_*` values; they cover the months before logging started.

These are estimates from your own meters; PG&E's meter and bill decide what you pay. Rates live in `solar_monitor/tariffs/pge/`. They usually change every January 1. To add new rates, follow section 7.3 of `docs/pge-billing-spec.md`.

## Check against PG&E (optional)

The PVS measures what goes to and from the grid with its own current sensors (CTs). If one is installed backwards or on the wrong wire, for example after an EV charger is added, the PVS can count power coming in as power going out, and everything built on it (Grid, Home use, money) is wrong. PG&E's meter is the one on the bill, so this check downloads PG&E's own hourly meter data and compares it with the PVS, hour by hour.

To turn it on, add your pge.com sign-in to `.env`:

```sh
PGE_USERNAME=
PGE_PASSWORD=
# Only if your pge.com login has more than one electric account: its account number (or its last digits).
PGE_ACCOUNT=
```

It needs the `opower` package (the library Home Assistant uses to read PG&E's data). Install it with the same `python3` the service uses, then restart the service:

```sh
python3 -m pip install opower
python3 -m solar_monitor.service install
```

Python from python.org also needs its **Install Certificates.command** run once. Until then it can't check pge.com's security certificate, so it can't connect, and the PG&E window says "Python on this Mac can't check PG&E's security certificate". In Finder, open Applications, then the Python folder (for example Python 3.14), and double-click **Install Certificates.command**; then restart the service as above.

Then press **Check against PG&E** at the bottom of the dashboard and **Pull from PG&E now**. The first time, PG&E asks to confirm it's you: choose email or text, and type in the code PG&E sends. After that, PG&E asks again only about every 6 months. The service also pulls once a day by itself (after 6 AM); it never asks PG&E for a code by itself, so when a new code is needed the window says so and waits for you to press the button. If PG&E rejects the username or password twice in a row, the daily pull stops, so it can't get your pge.com account locked; it starts again once you fix `.env` and restart the service, or when a pull from the button works.

When the check is on, Home's warnings card lists its warnings too: hours this past week that don't match PG&E's meter, and a sign-in or pull that needs attention. Tap one to open the **Check against PG&E** window. Without a PG&E sign-in in `.env` (or until `opower` is installed), Home shows no PG&E warnings at all.

PG&E publishes its hourly data 1-2 days late, so the newest hours are always missing. An hour is flagged when the two differ by more than 0.5 kWh or 10% of the larger one, whichever is more. Hours the PVS has no reading of its own for (before its first reading, while the logger is down, or shared out after an outage, whether marked estimated or filled in from PG&E's data) are counted but not compared, and the kWh totals leave them out. **Reversed** means PG&E saw power coming in while the PVS counted it as going out (or the other way round): a current sensor that reads backwards does this. When the two disagree, PG&E's meter is right and the PVS reading is the one that's off; the window says which hours and by how much. When PG&E publishes its own hourly cost, the window shows it next to the app's estimate, for information only.

Your PG&E password is stored only in `.env`. After the code, PG&E hands back a sign-in token that lets the next sign-in skip the code; it is saved in `data/` (for example `data/solar.pge-login.json`), readable only by your user. Both are private: never share or commit them. Delete that file to make PG&E ask for a code again.

### Filling in outages from PG&E's data

When the logger misses readings (the Mac was off, or the PVS lost Wi-Fi), the PVS keeps counting, so the totals come back right, but the hours in between are lost: the charts put everything in the hour the readings come back, and money spreads it evenly. Once PG&E has published those hours (1-2 days later), the dashboard uses them to share each outage over its hours, and draws those bars, or the part of a bar they make up, striped in **PG&E's colors** (gold for solar, blue for home use; in **$**, gold for without solar and blue for your cost), so they still read as estimates but show where they came from:

- The totals don't change: the outage's solar, home use and grid energy stay what the PVS's counters say. PG&E's hours only decide which hour gets how much.
- Grid energy follows PG&E's meter, hour by hour. Hours without sun have no solar, so home use in them is exactly what came from the grid.
- PG&E's meter can't see solar the house uses as it's made. Each hour gets at least the solar it sent out, and at most what the panels made at that time of day in the week before and after; within that, home use is taken as even. That split is the estimate.
- Only whole clock hours the logger missed are filled. An hour it missed only part of (like the PVS's short nightly drop-outs) stays striped as before. Only hours the PVS has no reading for are filled. Nothing is written to the database, and the check against PG&E never compares PG&E with these filled hours.
- If PG&E is missing any hour of an outage, or its numbers don't fit the PVS's (less solar than what went out, as when a current sensor reads backwards), the outage stays striped as before.

To try it without a PG&E account, run the demo (`python3 -m solar_monitor.run --demo --port 8081`): it has a pretend PG&E whose code is always `123456`, with one afternoon of EV charging that the PVS counted backwards.

## Safety: it can only read from the PVS

The app never changes anything on the solar equipment. This is enforced in code and covered by tests:

- Every request to the PVS passes one check first (`check_allowed_request` in `solar_monitor/pvs.py`), and the client only ever sends HTTP `GET`.
- Only two requests are allowed. `/auth?login` starts a read session (the PVS's own owner login). `/vars?` reads values, and only with the `name=`, `match=` and `fmt=` parameters.
- Anything else is refused before a connection is even opened. That includes the PVS's `set=` setting writes, the dl_cgi commissioning, grid-profile and firmware endpoints, and any other path.
- The dashboard's own code never talks to the PVS (a test checks every module it loads). With the optional check against PG&E on, it also signs in to pge.com (never to the solar equipment) and saves PG&E's hourly data in the database. It reads the local database over a read-only connection (it creates the database file once at startup). The one thing it can start is the connection test behind **Troubleshoot**: the service hands the dashboard that single function at startup, nothing in the request can change what it does or where it connects, and it goes through the same read-only request check as everything else.
- It answers `GET` and `HEAD`. `POST` is accepted only for signing in, signing out, running the connection test and the PG&E pull and its sign-in code, and one a browser sends from another website is refused; any other `POST`, and every `PUT`, `DELETE` and `PATCH`, gets `501 Not Implemented`. Requests addressed to any name other than an IP address, `localhost` or a `.local` name get `421 Misdirected Request` (a short page naming the right address, or JSON under `/api/`), so a web page elsewhere can't read the dashboard through a look-alike domain.
- The logger reads the PVS once every 5 minutes, well within SunStrong's guidance of no more than once every few seconds. `poll_seconds` in `config.toml` can be set from 300 to 600; outage detection assumes that pace, so other values are clamped with a warning.

## How it handles real-world problems

| Situation | What happens |
|---|---|
| Wi-Fi or internet outage | The panels keep producing. The logger retries after 1, 2 and then 5 minutes. When the connection returns, the energy produced during the gap is recovered from the lifetime counters and shown as **estimated**. With the check against PG&E on, the gap's hours are filled in from PG&E's hourly data 1-2 days later and drawn striped in PG&E's gold and blue ([Filling in outages](#filling-in-outages-from-pges-data)). After a day without a connection, Home suggests switching the PVS's breaker off and on. |
| The PVS gets a new address | After 30 minutes without contact, the logger looks for a PVS with your serial and switches to it: first at the new address of its MAC address (if `PVS_MAC` is set), then by scanning the network. A DHCP reservation in the router avoids this entirely. |
| The PVS's nightly reboot (around 07:00 UTC) | Treated as a short, expected outage. The logger doesn't rescan the network during that window, and gaps up to 25 minutes are not marked estimated. |
| A login expires (about every 5 minutes) | The logger logs in again automatically. |
| A microinverter is replaced | The new one takes over the old panel's number once the old one has been silent for a day. |
| A SunStrong firmware update | The logger records the change in its event log. Raw responses are kept for 30 days, so the data can be re-processed if field meanings change. |

## Future features

Ideas being considered, in no particular order:

- **An iPhone app.**
- **Open to everyone, reachable from anywhere:** easy setup for any PVS owner, and a safe way to see the dashboard away from home.
- **Notifications for problems**, such as the PVS going offline, a panel that stops reporting or missing data.
- **An MCP server**, so AI agents can read the solar data and answer questions about it.
- **Better hosting and data collection**, so it doesn't depend on one always-on Mac.
- **Runs on Windows, Linux and Raspberry Pi**, not just macOS: the background service, finding the PVS on the network and the setup steps are Mac-only today.
- **Bill import:** upload a PG&E bill and fill in the plan details (rate schedule, NEM version, true-up month, and so on) automatically.
- And more.

## Development

```sh
python3 -W error::ResourceWarning -m unittest discover -s tests -t .
uvx ruff check . && uvx ruff format --check .
python3 -m solar_monitor.dev.mockpvs      # a standalone practice PVS
python3 -m solar_monitor.run --mock       # logger + dashboard against the practice PVS
```

### Code layout

- `solar_monitor/pvs.py`: the read-only PVS client, its request check, and the PVS's data formats.
- `solar_monitor/discover.py`: finds the PVS on the home network.
- `solar_monitor/config.py`: settings from `.env` (private) and `config.toml`, and the time zone.
- `solar_monitor/logger.py` and `store.py`: the 24/7 poll loop and the SQLite database it writes.
- `solar_monitor/energy.py` and `billing.py`: energy from the lifetime counters, and the PG&E money estimates.
- `solar_monitor/pge.py` and `pge_sync.py`: the optional check against PG&E (signing in through `opower`, the demo's pretend PG&E, and the on-demand and daily pulls).
- `solar_monitor/outage_fill.py`: shares a logger outage over its hours with PG&E's hourly data (the striped gold and blue bars).
- `solar_monitor/tariffs/pge/`: the PG&E rate tables the money estimates read.
- `solar_monitor/api/`: the dashboard's answers, one module per screen (`home_view`, `history_view`, `panels_view`, `pge_view`), plus the shared chart scales (`scales`) and helpers (`common`).
- `solar_monitor/web.py`: the dashboard's HTTP server (read-only), and `auth.py`: its sign-in (session cookies and the brake on guessing).
- `solar_monitor/static/`: the dashboard page; `app.js` loads one module per screen from `static/js/`.
- `solar_monitor/run.py`, `check.py`, `service.py`: the service, the connection test (also run by **Troubleshoot**, through `check.diagnose`) and the launchd installer (with `status`).
- `solar_monitor/dev/`: the practice PVS and the demo-data generator, used by tests, `--mock` and `--demo`.
- `tests/`: the unit tests; `tests/fixtures/` holds scrubbed real PVS responses the practice PVS serves.

`docs/research-brief.md` documents the PVS local API, the app's terminology, and their quirks, with sources. It opens with a summary of what the app actually does and marks designs it doesn't use as "Not used".

### Releases

The version number lives in `solar_monitor/__init__.py` (`__version__`) and `pyproject.toml`; a test keeps them equal. It follows [semantic versioning](https://semver.org). To release, bump both, commit, tag that commit with an annotated tag (`git tag -a vX.Y.Z -m "vX.Y.Z"`), push the tag (`git push origin vX.Y.Z`) and publish a GitHub release from it.

## License

MIT. See `LICENSE`. The test fixtures from pypvs keep their own MIT notice in `tests/fixtures/README.md`.
