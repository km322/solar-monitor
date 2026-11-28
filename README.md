# Solar Monitor

> **Disclaimer:** This project was generated with AI assistance. Review the code before relying on it, and treat the money figures as estimates, not a bill.

Reads the SunPower PVS (the solar monitoring box) directly over the home network, logs every panel 24/7, and serves a simple dashboard for the family. It needs no SunStrong cloud and no Premium subscription.

- **Home:** what the system is doing right now (SOLAR, HOME USAGE, GRID), plus today's totals.
- **History:** Day, Week, Month, Year and Lifetime charts of Solar Production, Home Consumption and Net Grid Usage.
- **Panels:** each panel's energy today and power now, with status colors. Tap a panel to see its last 7 days.

It uses only the Python standard library, so there is nothing to install beyond Python 3.11 or newer.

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
PVS_SERIAL=        # full PVS serial, or just its last 5 characters (the login password)
PVS_HOST=          # the reserved address, e.g. 192.168.1.50 (empty = scan for it)
SOLAR_SITE_NAME=Our Solar
```

`config.toml` holds only settings that say nothing about your household: the time zone, the dashboard port and how often to poll. Everything private (the PVS serial and address, the site name and all bill details) lives only in `.env`. Real environment variables override `.env`.

## 3. Test the connection

```sh
python3 -m solar_monitor.check            # real PVS
python3 -m solar_monitor.check --mock     # practice run against a fake PVS
```

Before it sends the password, the test checks that the device it found is a PVS with your serial. It then logs in and prints the live numbers and every panel. Run it in daylight to see panel data, because panels don't report at night. Readings are saved to `captures/` with the serial masked.

## 4. Run it on the always-on Mac

1. **Copy the project, including your `.env`, and keep it out of Downloads.** macOS blocks background services from reading Downloads, Desktop and Documents. For example:
   ```sh
   mv ~/Downloads/solar-monitor ~/solar-monitor && cd ~/solar-monitor
   ```
2. **Keep the Mac awake and logged in.** In System Settings:
   - Turn on **Users & Groups > Automatically log in as** (your user), so the service starts after a power outage.
   - Turn on **Energy > Prevent automatic sleeping when the display is off**.
   - Turn on **Energy > Start up automatically after a power failure**.
3. **Install the service.** It starts now and at every login, and restarts itself if it ever crashes:
   ```sh
   python3 -m solar_monitor.service install
   python3 -m solar_monitor.service status
   ```
   Logs are kept in `logs/` and rotated automatically. To remove the service, run `python3 -m solar_monitor.service uninstall`.
4. **Open the dashboard** on any phone, tablet or computer on the home Wi-Fi: `http://<mac-name>.local:8080`. The exact addresses are printed in `logs/solar.log` at startup. On an iPhone or iPad, tap **Share > Add to Home Screen** to make it an app icon for your parents.

To try the dashboard without a PVS, run `python3 -m solar_monitor.run --demo` and open http://localhost:8080. It shows two months of simulated data, including an outage and two failing panels.

## Money (PG&E NEM 2.0 estimates)

The dashboard estimates money using PG&E's real billing rules for NEM 2.0 on E-TOU-C, researched and verified in `docs/pge-billing-spec.md`. It shows:

- **Saved today:** what solar took off your bill compared with the same plan and no solar. Each hour's solar is valued at that hour's price; peak is 4-9 PM.
- **Solar credit:** extra solar sent to PG&E, credited at the hour's price minus a small state charge.
- **Bought:** energy taken from PG&E when solar wasn't enough.
- **Price now:** Peak or Off-peak, and when it changes.
- **Solar year so far:** your running balance toward the annual true-up, as if it were settled today. That includes credit that would expire and the surplus payment.

Your plan details are private, so they go in `.env` as `BILLING_*` values copied from your PG&E bill (`.env.example` says where each one is printed). To include the months before logging started, also copy the year-to-date NEM numbers from your latest statement into the `BILLING_SEED_*` values. Leave them all empty to turn money off.

These are estimates from your own meters; PG&E's meter and bill decide what you pay. Rates live in `solar_monitor/tariffs/pge/`. They usually change every January 1, and the dashboard says when the rate table may be out of date.

## Safety: it can only read from the PVS

The app never changes anything on the solar equipment. This is enforced in code and covered by tests:

- Every request to the PVS passes one check first (`check_allowed_request` in `solar_monitor/pvs.py`), and the client only ever sends HTTP `GET`.
- Only two requests are allowed. `/auth?login` starts a read session (the PVS's own owner login). `/vars?` reads values, and only with the `name=`, `match=` and `fmt=` parameters.
- Anything else is refused before a connection is even opened. That includes the PVS's `set=` setting writes, the dl_cgi commissioning, grid-profile and firmware endpoints, and any other path.
- The dashboard has no code that talks to the PVS at all. It answers `GET` requests over a read-only connection to the local database (it creates the database file once at startup). `POST`, `PUT`, `DELETE` and `PATCH` all get `501 Not Implemented`.
- The logger reads the PVS once every 5 minutes, well within SunStrong's guidance of no more than once every few seconds. `poll_seconds` in `config.toml` can be set from 300 to 600; the panel alarms and outage detection assume that pace, so other values are clamped with a warning.

## How it handles real-world problems

| Situation | What happens |
|---|---|
| Wi-Fi or internet outage | The panels keep producing. The logger retries after 1, 2 and then 5 minutes. When the connection returns, the energy produced during the gap is recovered from the panels' lifetime counters and shown as **estimated**. |
| The PVS gets a new address | After 30 minutes without contact, the logger scans the network for a PVS with your serial and switches to it. A DHCP reservation in the router avoids this entirely. |
| The PVS's nightly reboot (around 07:00 UTC) | Treated as a short, expected outage. The logger doesn't rescan the network during that window. |
| A login expires (about every 5 minutes) | The logger logs in again automatically. |
| A SunStrong firmware update | The logger records the change in its event log. Raw responses are kept for 30 days, so the data can be re-processed if field meanings change. |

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
- `solar_monitor/tariffs/pge/`: the PG&E rate tables the money estimates read.
- `solar_monitor/api/`: the dashboard's answers, one module per screen (`home_view`, `history_view`, `panels_view`).
- `solar_monitor/web.py`: the dashboard's HTTP server (read-only).
- `solar_monitor/static/`: the dashboard page; `app.js` loads one module per screen from `static/js/`.
- `solar_monitor/run.py`, `check.py`, `service.py`: the service, the connection test and the launchd installer.
- `solar_monitor/dev/`: the practice PVS and the demo-data generator, used by tests, `--mock` and `--demo`.
- `tests/`: the unit tests; `tests/fixtures/` holds real PVS responses the practice PVS serves.

`docs/research-brief.md` documents the PVS local API, the app's terminology, and their quirks, with sources.
