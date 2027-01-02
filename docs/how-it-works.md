# How it works

A background service reads the PVS every 5 minutes, keeps the readings in a SQLite database, and serves the dashboard on your home network. It uses only Python's standard library, except for time zone data on Windows and the `opower` package for the optional [PG&E check](pge-check.md).

## It can only read from the PVS

The app never changes anything on the solar equipment. The code enforces this, and tests cover it:

- Every request to the PVS passes one check first: `check_allowed_request` in `solar_monitor/pvs.py`. Only HTTP `GET` is ever sent.
- Only two requests are allowed. `/auth?login` starts a read session with the PVS's own owner login. `/vars?` reads values, with the `name=`, `match=` and `fmt=` parameters only.
- Everything else is refused before a connection is opened. That includes the PVS's `set=` writes and its setup, grid-profile and firmware endpoints.
- Before the password is sent, the device must report your PVS's serial number.
- SunStrong asks for no more than one request every few seconds. The service reads every 5 minutes, and the live numbers every few seconds only while someone has the Home screen open.

## What the dashboard may do

- Its code never opens a connection to the PVS; a test checks every module it loads. The service hands it the live numbers and the connection test, and a web request can change where they connect only by saving another PVS address in **Settings**. The PVS's password still goes only to a device that reports your PVS's serial number.
- It reads the database over a read-only connection. The optional PG&E check also signs in to pge.com and saves PG&E's hourly data.
- It can change three things: the drawing of your roof, in a file of its own; the settings in `.env` that are no secrets; and which version of Solar Monitor runs.
- The **Settings** screen has a fixed list of variables that it may show and change, in `settings_page.py`. Passwords, sign-ins and the PVS's serial number are not on it: a request can neither read nor change them.
- A [bill](money.md#turn-it-on) is read on this computer, in memory. The app keeps and logs nothing of it, and only its plan details and year-to-date numbers go back to the page.
- **Check for updates** looks up this project's newest release on GitHub, and **Update** installs it. Nothing else contacts GitHub. A request can only say yes to the release that was found; nothing in it can choose what is installed.
- [Email alerts](settings.md#email-alerts) are off until you set them up. They go only to Gmail's server, over an encrypted connection.
- It accepts `POST` only for signing in and out, the connection test, the PG&E pull and its code, the roof drawing, the settings, a bill and a test email, and finding and installing an update, and never from another website. Other writes get `501 Not Implemented`.
- It answers only to an IP address, `localhost` or a `.local` name. Other names get `421 Misdirected Request` and a page with the right address, so a web page elsewhere can't read the dashboard through a look-alike domain.
- It uses plain HTTP. Keep it on your home network, and don't open it to the internet.

## Where your data is

Everything stays on your computer. Git ignores all of these:

| Place | What it has |
|---|---|
| `.env` | Your private settings. The passwords in it can be [protected](passwords.md). |
| `data/solar.db` | The history. The PVS's raw answers are kept for 30 days, so that readings can be worked out again if a firmware update changes their meaning. |
| `data/solar.before-update.db` | A copy of the history from just before the last update |
| `data/update.json` | Which update ran last, and how it ended |
| `data/roof.json` | The roof drawing and the panels' numbers |
| `data/solar.pge-login.json` | PG&E's sign-in token |
| `data/dashboard.key` | The key that signs the dashboard's sign-in cookies |
| `logs/` | The log, in files of up to 5 MB, with 3 old ones kept |
| `captures/` | What each connection test in a terminal read, with the serial numbers masked |

In Docker, `data` is a volume and the log is in `docker compose logs`. A version that came with the **Update** button is in the volume too, in `data/app/`.

## For developers

```sh
python3 -W error::ResourceWarning -m unittest discover -s tests -t .
uvx ruff check . && uvx ruff format --check .
node --test 'tests/js/*.test.mjs'
```

The last command needs Node.js 22 or newer. The Python tests that run the page's JavaScript need macOS and are skipped elsewhere.

| Command | What it does |
|---|---|
| `python3 -m solar_monitor.run --demo` | The dashboard with made-up data |
| `python3 -m solar_monitor.run --mock` | The logger and dashboard with a practice PVS |
| `python3 -m solar_monitor.check --mock` | The connection test with a practice PVS |
| `python3 -m solar_monitor.dev.mockpvs` | The practice PVS by itself |

### Project layout

| In `solar_monitor/` | What it does |
|---|---|
| `pvs.py`, `discover.py` | The read-only PVS client and its request check; finding the PVS on the network |
| `config.py`, `system.py` | Settings and time zone; everything that differs between macOS, Linux and Windows |
| `vault.py`, `passwords.py` | Protecting a secret with the Keychain, `systemd-creds` or DPAPI; the command that does it for `.env` |
| `run.py`, `check.py` | The service; the connection test, also behind **Troubleshoot** |
| `logger.py`, `store.py` | The loop that reads the PVS; the database |
| `live.py` | The live numbers on Home |
| `alerts.py`, `settings_page.py` | The emails about outages and stopped panels; the Settings screen's side of `.env` |
| `energy.py`, `billing.py`, `tariffs/pge/` | Energy from the counters; money estimates; PG&E's rates |
| `bill.py`, `pdf.py` | The plan details on a PG&E bill; the text of its PDF |
| `pge.py`, `pge_sync.py`, `outage_fill.py` | The PG&E sign-in and download; the pulls; sharing an outage over its hours |
| `api/` | The dashboard's answers, one module per screen; `past.py` keeps what the older readings add up to, so that no answer adds them up again |
| `web.py`, `auth.py`, `roof.py` | The web server; the sign-in; the roof drawing |
| `update.py` | The update button: finding a release, testing it, switching to it, and going back if it doesn't start |
| `static/` | The page. `app.js` loads one module per screen from `js/`; `scene.js` and `scene/` draw Home's picture; the `roof-*.js` modules draw and edit the roof |
| `service.py`, `service_*.py` | `install`, `status` and `uninstall`, with launchd, systemd or Task Scheduler |
| `dev/` | The practice PVS and the demo data. The private key in `practice-certificate.pem` is public on purpose: it protects nothing |

| Elsewhere | What it has |
|---|---|
| `Dockerfile`, `docker/` | The Docker image, its Compose files, start-up script and health check |
| `esp/esp32/` | The firmware for an ESP32 board, with its own [README](../esp/esp32/README.md) and [design notes](../esp/esp32/DESIGN.md) |
| `esp/esp8266/` | A much smaller dashboard for an ESP8266 board, in MicroPython, with its own [README](../esp/esp8266/README.md) |
| `tests/` | The unit tests |
| [research-brief.md](research-brief.md) | The PVS's local API and its quirks, with sources |
| [pge-billing-spec.md](pge-billing-spec.md) | PG&E's billing rules, with sources |

### Releases

The version is in `solar_monitor/__init__.py` and `pyproject.toml`; a test keeps them equal. It follows [semantic versioning](https://semver.org). To release:

1. Change both, commit and push. Wait until the tests on GitHub have passed, because the next step already offers the version to everyone who presses **Check for updates** on a Mac, Linux or Windows.
2. Tag the commit with `git tag -a vX.Y.Z -m "vX.Y.Z"`, and push the tag with `git push origin vX.Y.Z`.
3. GitHub then drafts a release with the ESP32 files that the tests built and their licenses. Write the notes and publish it. From then on, Docker and the ESP32 boards offer it too. **Immutable releases** must be on in the repository's settings, so that nobody can swap a file later.

The button replaces only the code, so the release notes must say what else there is to do:

| The release changes | Then |
|---|---|
| The definition of the service, in `service_*.py` | The notes ask for `service install`. |
| The Python version or the packages in `pyproject.toml` | The page tells people to update by hand. The notes name the packages. |
| `Dockerfile` or `docker/entrypoint.py` | In Docker, the page tells people to update by hand. |
| Anything else in `docker/` | The notes ask Docker users to update by hand. |
| `esp/esp32/partitions.csv` | On an ESP32 board, the page asks for the USB cable. |
| The settings of the ESP32's bootloader, in `sdkconfig.defaults` | The notes say that they need the USB cable. |

## Ideas for later

- An iPhone app
- Easy setup for any PVS owner, and a safe way to open the dashboard away from home
- SMS notifications
- An MCP server, so that AI agents can answer questions about the solar data
- On the ESP32's small display: a picture of your own choice, and numbers every few seconds if you want them
