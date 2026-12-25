# Solar Monitor

> **Disclaimer:** This project was generated with AI assistance. Review the code before relying on it, and treat the money figures as estimates, not a bill.

Reads the SunPower PVS (the solar monitoring box) directly over the home network, logs every panel 24/7, and serves a simple dashboard for the family. It needs no SunStrong cloud and no Premium subscription. It runs on a Mac, a Windows PC, a Linux computer or Raspberry Pi, or in Docker. A version for a $10 [ESP32 board](#on-an-esp32-board-new), which needs no computer, is new and not yet tested on a real board.

- **Home:** a picture of what the system is doing right now (Solar, Home and Grid power), a warnings card (panel health, plus the PG&E check's warnings when that check is on), today's totals (Solar, Home use, Grid and Energy Mix), the Money card and today's chart by hour.
- **History:** Day, Week, Month, Year and Lifetime charts of Solar Production and Home Consumption, with Net Grid Usage in the totals and the table. With money estimates on, a **$** button shows the same periods in dollars.
- **Panels:** each panel's energy today and power now, with status colors. Tap a panel to see its last 7 days. It can show every panel at its [real place on your roof](#show-the-panels-on-your-roof) and [play back a whole day](#replay-a-day).
- **Troubleshoot** (at the bottom of every screen): runs the connection test on the computer that runs Solar Monitor and shows what the logger last recorded, with what to try for each problem.
- **Check against PG&E** (optional, at the bottom of every screen): compares the PVS's grid readings with PG&E's own meter, hour by hour, so a current sensor that reads wrong shows up within a day or two.

## What you need

- **A SunPower PVS6** (the monitoring box) on firmware build 61840 or newer. The connection test (step 3) checks the build and says so if it is too old; update it from the SunStrong Connect app.
- **A computer that stays on**, on the same home network as the PVS: a Mac (such as a Mac mini), a Windows 10 or 11 PC, or a Linux computer such as a Raspberry Pi.
- **Python 3.11 or newer** (the next section says how to get it; Docker brings its own).
- **Optional, for money estimates:** PG&E electricity on NEM 2.0 with the E-TOU-C rate. With any other utility or plan, leave the `BILLING_*` settings empty; everything else still works.

The Mac version has been in use the longest. Windows, Linux, Raspberry Pi and Docker are new in version 0.7.0: if a step doesn't work for you, please [open an issue](https://github.com/km322/solar-monitor/issues).

## Get Python and the code

Follow the part for your computer: [Mac](#on-a-mac), [Windows](#on-windows), [Linux or Raspberry Pi](#on-linux-or-a-raspberry-pi) or [Docker](#with-docker). Then go on with step 1.

Run every command in this README from the `solar-monitor` folder. **On Windows, use PowerShell and type `python` where a command says `python3`.**

The app uses only the Python standard library, so there is little else to install: time zone data on Windows, and the `opower` package for the optional [check against PG&E](#check-against-pge-optional). With a Python that is too old, every command stops with a message like:

```text
Solar Monitor needs Python 3.11 or newer, but /usr/bin/python3 is Python 3.9.6. Install a newer Python (for example from python.org) and run the command again with it, for example python3.13 instead of python3.
```

### On a Mac

1. macOS's built-in `python3` is too old (3.9), so install Python from [python.org](https://www.python.org/downloads/macos/) (its path stays the same across updates). Use the versioned command it adds, for example `python3.13`, everywhere this README says `python3`.
2. Get the code. Keep it in your home folder, not Downloads, Desktop or Documents: macOS blocks background services from reading those.
   ```sh
   cd ~
   git clone https://github.com/km322/solar-monitor.git
   cd solar-monitor
   ```
   The first time you run `git`, macOS offers to install its command line developer tools. Click **Install**, then run the command again.

### On Windows

1. Install Python from [python.org](https://www.python.org/downloads/windows/) (the **Python install manager**). The background service can't use the Python 3 apps from the Microsoft Store.
2. Install [Git for Windows](https://git-scm.com/downloads/win); its default choices are fine.
3. Open a new PowerShell window and run:
   ```powershell
   python --version
   python -m pip install tzdata
   cd ~
   git clone https://github.com/km322/solar-monitor.git
   cd solar-monitor
   ```
   The first command should print Python 3.11 or newer (the first time, it may download Python). If it opens the Microsoft Store instead, open **Manage app execution aliases** from the Start menu and turn on **Python (default)**. `tzdata` is the time zone data, which Python doesn't find in Windows itself.

### On Linux or a Raspberry Pi

1. Raspberry Pi OS and Debian 12 (Bookworm), Ubuntu 24.04 and anything newer have a Python that is new enough:
   ```sh
   sudo apt install git python3
   cd ~
   git clone https://github.com/km322/solar-monitor.git
   cd solar-monitor
   ```
   On a Linux without `apt`, install the same two with its own package manager.
2. Check the time zone with `timedatectl`, because the dashboard's days and prices follow it. If it is wrong or UTC, set yours, for example:
   ```sh
   sudo timedatectl set-timezone America/Los_Angeles
   ```

### With Docker

Choose this only if you already use Docker on a Linux computer that stays on, such as a home server. On a Mac or Windows PC use the steps above instead: a container there can't look for the PVS by itself. The same goes for a 32-bit Raspberry Pi OS, which new Docker versions no longer support.

You need `git` and [Docker Engine with the Compose plugin](https://docs.docker.com/engine/install/), but not Python:

```sh
git clone https://github.com/km322/solar-monitor.git
cd solar-monitor
```

Do steps 1 and 2, then go straight to [Docker](#docker) in step 4, which includes the connection test.

### On an ESP32 board (new)

An ESP32 is a tiny computer that costs about $10 and runs on a phone charger. With its own firmware it reads the PVS, keeps the history and serves the same dashboard, so no computer has to stay on. It leaves out the money estimates, the check against PG&E and battery values.

**No real board has run it yet:** it was tested only in an emulator with a practice PVS. The steps below don't apply to it; [esp32/README.md](esp32/README.md) says what to buy and how to set it up.

## 1. Put the PVS on the main Wi-Fi

Most routers keep guest-network devices walled off from everything else, including other guest devices, so the PVS must be on the main network.

1. In the SunStrong Connect app, open **Profile > Wi-Fi Settings** and stand near the PVS.
2. The PVS only joins 2.4 GHz networks. If it can't find yours, turn on your router's 2.4 GHz (sometimes called "legacy devices") option while you set it up.
3. Wait up to 15 minutes, then run the connection test (step 3).
4. Reserve the PVS's address so it never changes: in your router's app, add a DHCP (IP) reservation for the PVS.

## 2. Configure

Private values live in `.env`, which git ignores. Create it from the template:

```sh
cp .env.example .env
chmod 600 .env
```

`chmod` lets only your user read the file. Skip it on Windows, where other people's accounts can't open your user folder anyway.

Then open `.env` in a text editor (for example with `nano .env`, or `notepad .env` on Windows). Every setting is explained above its line. To start with, fill in:

- `PVS_SERIAL`: the PVS's full serial number, or just its last 5 characters.
- `PVS_HOST`: the address you reserved in step 1, for example `192.168.1.50`. Left empty, the app scans your network for the PVS.
- `SOLAR_SITE_NAME`: the name to show on the dashboard.

The rest is optional.

With `PVS_MAC` set, `PVS_HOST` can stay empty: the service finds the PVS's current address from its MAC address. The connection test (step 3) prints the MAC address to copy into `PVS_MAC`. If you later move the PVS from Wi-Fi to an Ethernet cable, its MAC address changes; the log says so, and you update `PVS_MAC`.

With `DASHBOARD_USERNAME` and `DASHBOARD_PASSWORD` both set, the dashboard shows a sign-in page first, and nothing else (pages or data) until the right username and password are given. The username ignores capital letters; the password does not. Tick **Stay signed in for a week** to stay signed in on that phone or computer for 7 days, even after closing the browser; without it, closing the browser signs you out (and a session lasts at most 12 hours). **Sign out** is at the top right. After 5 wrong tries in a row, that device must wait 15 minutes. Changing either value signs everyone out. Put the password in single quotes if it contains ` #` or starts or ends with a space, for example `DASHBOARD_PASSWORD='our #1 sun'`; otherwise it is cut short at the ` #`. With only one of them set, the dashboard stays open and `logs/solar.log` says which one is missing. The dashboard uses plain HTTP, so the password crosses your home Wi-Fi unencrypted, like everything else the dashboard shows; don't reuse an important password.

`config.toml` holds only settings that say nothing about your household: the time zone, the dashboard port and how often to poll. Everything private (the PVS serial, address and MAC address, the site name, all bill details and the pge.com sign-in) lives only in `.env`. Real environment variables override `.env`.

After changing `.env` or `config.toml` later, restart the service: run its `install` command again (step 4), or `docker compose restart` in Docker.

## 3. Test the connection

```sh
python3 -m solar_monitor.check
```

Add `--mock` for a practice run against a fake PVS.

Before it sends the password, the test checks that the device it found is a PVS with your serial. It then logs in and prints the live numbers and every panel. Without a serial it stops and asks you to set `PVS_SERIAL`. Run it in daylight: at night the panels stop reporting, and the test says their data is hours old. Readings are saved to `captures/` with serial numbers masked.

Once the service runs (step 4), the dashboard's **Troubleshoot** link runs the same test without a terminal. It runs inside the service, so it also shows whether the service itself can reach the PVS, and it adds the logger's last reading. Each press runs a new test (presses while one is running share it); it saves nothing to `captures/`.

## 4. Run it all the time

A background service logs the PVS and serves the dashboard. It starts now and with the computer, and restarts itself if it ever crashes or hangs. Follow the part for your computer: [Mac](#mac), [Windows](#windows), [Linux and Raspberry Pi](#linux-and-raspberry-pi) or [Docker](#docker). Then [open the dashboard](#5-open-the-dashboard).

On all of them but Docker, this shows whether the service is running and the last poll, for example `Last poll: OK at 2026-11-28 10:05:45 (2 min ago).`, or `FAILED` with the reason and what to try:

```sh
python3 -m solar_monitor.service status
```

To remove the service, run `python3 -m solar_monitor.service uninstall`. Your data stays.

### Mac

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
3. **Install the service.** On a Mac it starts at every login:
   ```sh
   python3 -m solar_monitor.service install
   ```
   Stay at the Mac for a few minutes. When macOS asks to let Python find devices on your local network, click **Allow**, and check that Python is turned on under **System Settings > Privacy & Security > Local Network**. The connection test in step 3 runs from Terminal, which macOS always allows, so only `status` (or the dashboard's **Troubleshoot** link, once the dashboard opens) shows whether the service itself can reach the PVS. After about 5 minutes run:
   ```sh
   python3 -m solar_monitor.service status
   ```
   If it says `FAILED`, the Local Network permission is the usual cause. If the macOS firewall is on, also allow incoming connections for Python under **System Settings > Network > Firewall > Options**, and check this again after upgrading Python.

### Windows

1. **Keep the PC awake.** Under **Settings > System > Power & battery > Screen, sleep & hibernate timeouts**, set the sleep time when plugged in to **Never**. Many PCs also stay off after a power outage unless a setting in their BIOS (often called "Restore on AC power loss") turns them back on.
2. **Tell Windows that your home network is private.** Under **Settings > Network & internet**, open your Wi-Fi or Ethernet connection and choose **Private network**. On a public one, Windows keeps other devices away from the dashboard.
3. **Install the service from an administrator prompt.** Right-click the Start button, choose **Terminal (Admin)** (or **Windows PowerShell (Admin)**), and run:
   ```powershell
   cd ~/solar-monitor
   python -m solar_monitor.service install
   ```
   Installed this way, it starts with the PC even when nobody is logged on, and it adds a Windows Firewall rule named "Solar Monitor" that lets other devices on private networks open the dashboard. From a normal prompt you get neither: it runs only while you are logged on. Use an administrator prompt for `status` and `uninstall` too, and run `install` again if you change the dashboard's port.
4. After about 5 minutes, check it with `python -m solar_monitor.service status`. If the connection test in step 3 works but the last poll says `FAILED`, a firewall or antivirus program may be blocking `pythonw.exe`, the Python the service uses.

### Linux and Raspberry Pi

1. **Keep it awake.** A Raspberry Pi doesn't go to sleep. On a desktop or laptop, turn off automatic suspend in its power settings. Many PCs also stay off after a power outage unless a setting in their BIOS (often called "Restore on AC power loss") turns them back on.
2. **Install the service**, without `sudo`:
   ```sh
   python3 -m solar_monitor.service install
   ```
   It starts at every boot, before anyone logs in. If it prints a command for you to run once (to let it start at boot, or to open the dashboard's port in a firewall), run that too. It needs systemd, which Raspberry Pi OS, Debian, Ubuntu and Fedora have.
3. After about 5 minutes, check it with `python3 -m solar_monitor.service status`.

### Docker

1. In `.env`, remove the `#` before `TZ=` and fill in your time zone, for example `TZ=America/Los_Angeles`.
2. Go to the `docker` folder, where every `docker compose` command in this README runs. (In the project folder, Compose would read the app's `.env` as its own settings and could trip over a password with a `$` or a quote in it.) Then let the container use this computer's network, so it can look for the PVS when its address changes:
   ```sh
   cd docker
   cp compose.host.yaml compose.override.yaml
   ```
   Without `compose.override.yaml` the container has a network of its own and can't look for the PVS, so `PVS_HOST` must be set and the PVS's address reserved (step 1). Set `SOLAR_HOSTNAME` too, to this computer's name, which the container can't see.
3. Start it. It starts again by itself after a crash, and with the computer as long as Docker does:
   ```sh
   docker compose up -d --build
   ```
4. Run the connection test inside the container:
   ```sh
   docker compose exec solar python -m solar_monitor.check
   ```

The optional PG&E check needs nothing more: `opower` is already in the image. The commands for daily use:

| To | Run |
|---|---|
| Read the log (there is no `logs/solar.log`) | `docker compose logs -f` |
| See whether it is running | `docker compose ps` |
| Use a changed `.env` or `config.toml` | `docker compose restart` |
| Stop and remove it, keeping the data | `docker compose down` (with `-v` it **deletes the database** too) |

To use another port than 8080, put a line like `SOLAR_PORT=8081` in a new file `docker/.env`, then run `docker compose up -d`. The `[dashboard] port` in `config.toml` does nothing in Docker. If this computer has a firewall, open the port in it, for example with `sudo ufw allow 8080/tcp`.

## 5. Open the dashboard

Open `http://<name>.local:8080` on any phone, tablet or computer on the home Wi-Fi, where `<name>` is the name of the computer that runs Solar Monitor:

- **Mac:** the **Local hostname** under **System Settings > General > Sharing**.
- **Windows:** the device name under **Settings > System > About**.
- **Linux and Raspberry Pi:** what the `hostname` command prints (`raspberrypi` on a new Raspberry Pi). If the name doesn't work, install Avahi, which announces it: `sudo apt install avahi-daemon`. Raspberry Pi OS already has it.

The exact addresses, by name and by IP address, are printed in `logs/solar.log` at startup. Use one of those; other names, such as one the router gives the computer, are refused with a short page that says what to open instead. On an iPhone or iPad, tap **Share > Add to Home Screen** to make it an app icon for your family.

## Show the panels on your roof

The **Panels** screen draws your roof from above. At first the panels are in the order of their numbers, on one side of the roof. Press **Edit** to put every panel at its real place, by hand or with a file; then north is up. Nothing changes until you press **Save**.

- **By hand:** have a section for each side of the roof that has panels, and say which direction it slopes down to. Then drag each panel to its place, or tap the panel and then the place. You can save an unfinished roof and go on later, but its empty places are not kept.
- **With a file:** press **Download a file to start with**, open it in any spreadsheet program, move the serial numbers until they look like your roof, and save it as CSV. Then choose it in the editor. The app shows the roof it understood, and what to fix in which row, before anything is used. [docs/roof-example.csv](docs/roof-example.csv) is a finished example:

  | In the file | Meaning |
  |---|---|
  | `Section`, `Garage` | Starts a side of the roof, with a name you choose. Begin with the main roof: the others are drawn around it, and you can move them later. |
  | `Faces`, `South` | The direction the slope goes down towards: a word, letters such as `SW`, or degrees. |
  | `Tilt`, `20` | How steep it is, in degrees. You can leave this row out. |
  | `Panels`, `Portrait` | Upright panels; `Landscape` for panels on their side. |
  | `Layout` | The rows below are the panels, as you see them from the ground in front of that side: the top row is the highest one. Write the last characters of each serial number, enough to be unique. An empty cell is a gap, and `half` moves the rest of the row by half a panel. |

**Which panel is where?** Every panel has a small box under it, the microinverter. Installers stick a label with each one's serial number on a paper map of the roof, and these are the serial numbers the app shows: press **Troubleshoot**, then **Show all panels**. If you don't have the map, ask your installer or SunStrong support for it. You can also place the panels by hand as well as you can, and swap them later.

The drawing is kept in `data/roof.json`, readable only by your user. Anyone who can open the dashboard can also change the drawing; turn on the sign-in (step 2) if you don't want that.

## Replay a day

Press **Replay a day** on the **Panels** screen to watch every panel at work through a day. It opens on today, or before sunrise on the last day with readings. Choose another day with the arrows or the date, then press play: a whole day takes about 20 seconds. Drag the knob or tap the curve to go straight to a time, for example noon.

The two buttons above the panels choose what the colors show. With **Energy so far** the panels fill up through the day; with **Power then** they brighten and dim with the sun. The colors mean the same on every day, so a cloudy day looks dimmer than a sunny one. A striped panel with `--` sent no reading at that time, as in an outage or before it woke up. **Back to now** returns to the live numbers.

You can go back to the first day the logger recorded. An ESP32 board goes back 8 days with 48 panels, or about three weeks with 20.

## Try it without a PVS

Run `python3 -m solar_monitor.run --demo --port 8081` and open http://localhost:8081 (a different port, so it doesn't clash with the running service). It shows two months of simulated data, including an outage, two failing panels and a made-up bill balance. With Docker, from the project folder:

```sh
docker build -t solar-monitor .
docker run --rm --init -p 8081:8080 solar-monitor --demo
```

## Maintenance

- **Update:** `git pull`, then `python3 -m solar_monitor.service install`. Installing again restarts the service, and dashboards that are already open reload themselves. After changing or upgrading Python, run `service install` again with the new Python; `status` warns when the Python the service uses no longer exists. (On Windows, first run `python -m pip install tzdata` with the new Python.) In Docker: `git pull`, then `docker compose up -d --build` from the `docker` folder.
- **Back up** the database while the service runs (the logged history can't be fetched again from the PVS). This puts a copy in your home folder:
  ```sh
  python3 -c "import sqlite3; sqlite3.connect('data/solar.db').backup(sqlite3.connect(r'$HOME/solar-backup.db'))"
  ```
  In Docker, from the `docker` folder:
  ```sh
  docker compose exec solar python -c "import sqlite3; sqlite3.connect('/data/solar.db').backup(sqlite3.connect('/tmp/solar-backup.db'))"
  docker compose cp solar:/tmp/solar-backup.db "$HOME/solar-backup.db"
  ```
  If you drew your roof, copy `data/roof.json` too (in Docker: `docker compose cp solar:/data/roof.json "$HOME/roof.json"`), or press **Download this roof** in its editor. That file leaves out where the sections are on the drawing.
- **Version:** the dashboard shows it at the bottom of the page, and `python3 -m solar_monitor.run --version` prints it.
- **If the dashboard is down or stale:** if it opens, press **Troubleshoot** at the bottom. Otherwise run `python3 -m solar_monitor.service status`, then read `logs/solar.log`. It is rotated at 5 MB, with 3 old files kept. Crashes before logging starts are recorded elsewhere:
  - Mac: `logs/launchd.err.log`. The usual causes are the Local Network permission, FileVault (the Mac waiting for its password after a power outage) or the PVS being off the Wi-Fi.
  - Windows: `logs/service.err.log`. A `last exit = cut off` in `status` is normal after the PC restarts.
  - Linux and Raspberry Pi: `journalctl --user-unit solar-monitor.service -e`.
  - Docker: `docker compose logs`, which has everything.

## Move to another computer

The history and settings move between all systems, for example from a Mac to a Raspberry Pi.

1. On the new computer, follow this README up to step 3, but copy your `.env` from the old one instead of filling in a new one.
2. On the old computer, make a backup (see [Maintenance](#maintenance)) and copy it to the new computer's home folder, with `roof.json` if you have one.
3. On the new computer, put the backup in place before the service first runs there (skip `mkdir` if there is a `data` folder already):
   ```sh
   mkdir data
   cp ~/solar-backup.db data/solar.db
   ```
   Copy `roof.json` into `data` as well.
4. On the old computer, run `python3 -m solar_monitor.service uninstall`, or `docker compose down` if it uses Docker.
5. On the new computer, do step 4.

If the new computer uses Docker, skip point 3. Start the container (step 4), then run this from the `docker` folder; it replaces the container's database with your backup:

```sh
docker compose cp "$HOME/solar-backup.db" solar:/tmp/solar-backup.db
docker compose exec solar python -c "import sqlite3; sqlite3.connect('file:/tmp/solar-backup.db?mode=ro', uri=True).backup(sqlite3.connect('/data/solar.db'))"
docker compose cp "$HOME/roof.json" solar:/data/roof.json
docker compose restart
```

Leave out the line with `roof.json` if you have none.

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
```

If your pge.com login has more than one electric account, also set `PGE_ACCOUNT` to the account number or its last digits.

It needs the `opower` package (the library Home Assistant uses to read PG&E's data). In Docker it is already there, so only run `docker compose restart`. On a Mac or Windows, install it with the same `python3` the service uses, then restart the service:

```sh
python3 -m pip install opower
python3 -m solar_monitor.service install
```

Debian, Ubuntu and Raspberry Pi OS don't let you add packages to their own Python, so on Linux the package goes in a virtual environment in the project folder, and the service runs from there:

```sh
sudo apt install python3-venv
python3 -m venv .venv
.venv/bin/python -m pip install opower
.venv/bin/python -m solar_monitor.service install
```

From then on, use `.venv/bin/python` instead of `python3` whenever you run `service install`, also after an update.

On a Mac, Python from python.org also needs its **Install Certificates.command** run once. Until then it can't check pge.com's security certificate, so it can't connect, and the PG&E window says "Python on this Mac can't check PG&E's security certificate". In Finder, open Applications, then the Python folder (for example Python 3.14), and double-click **Install Certificates.command**; then restart the service as above. If this ever happens on another system, the window says what to do there.

Then press **Check against PG&E** at the bottom of the dashboard and **Pull from PG&E now**. The first time, PG&E asks to confirm it's you: choose email or text, and type in the code PG&E sends. After that, PG&E asks again only about every 6 months. The service also pulls once a day by itself (after 6 AM); it never asks PG&E for a code by itself, so when a new code is needed the window says so and waits for you to press the button. If PG&E rejects the username or password twice in a row, the daily pull stops, so it can't get your pge.com account locked; it starts again once you fix `.env` and restart the service, or when a pull from the button works.

When the check is on, Home's warnings card lists its warnings too: hours this past week that don't match PG&E's meter, and a sign-in or pull that needs attention. Tap one to open the **Check against PG&E** window. Without a PG&E sign-in in `.env` (or until `opower` is installed), Home shows no PG&E warnings at all.

PG&E publishes its hourly data 1-2 days late, so the newest hours are always missing. An hour is flagged when the two differ by more than 0.5 kWh or 10% of the larger one, whichever is more. Hours the PVS has no reading of its own for (before its first reading, while the logger is down, or shared out after an outage, whether marked estimated or filled in from PG&E's data) are counted but not compared, and the kWh totals leave them out. **Reversed** means PG&E saw power coming in while the PVS counted it as going out (or the other way round): a current sensor that reads backwards does this. When the two disagree, PG&E's meter is right and the PVS reading is the one that's off; the window says which hours and by how much. When PG&E publishes its own hourly cost, the window shows it next to the app's estimate, for information only.

Your PG&E password is stored only in `.env`. After the code, PG&E hands back a sign-in token that lets the next sign-in skip the code; it is saved in `data/` (for example `data/solar.pge-login.json`), readable only by your user. Both are private: never share or commit them. Delete that file to make PG&E ask for a code again.

### Filling in outages from PG&E's data

When the logger misses readings (the computer was off, or the PVS lost Wi-Fi), the PVS keeps counting, so the totals come back right, but the hours in between are lost: the charts put everything in the hour the readings come back, and money spreads it evenly. Once PG&E has published those hours (1-2 days later), the dashboard uses them to share each outage over its hours, and draws those bars, or the part of a bar they make up, striped in **PG&E's colors** (gold for solar, blue for home use; in **$**, gold for without solar and blue for your cost), so they still read as estimates but show where they came from:

- The totals don't change: the outage's solar, home use and grid energy stay what the PVS's counters say. PG&E's hours only decide which hour gets how much.
- Grid energy follows PG&E's meter, hour by hour. Hours without sun have no solar, so home use in them is exactly what came from the grid.
- PG&E's meter can't see solar the house uses as it's made. Each hour gets at least the solar it sent out, and at most what the panels made at that time of day in the week before and after; within that, home use is taken as even. That split is the estimate.
- Only whole clock hours the logger missed are filled. An hour it missed only part of (like the PVS's short nightly drop-outs) stays striped as before. Nothing is written to the database, and the check against PG&E never compares PG&E with these filled hours.
- If PG&E is missing any hour of an outage, or its numbers don't fit the PVS's (less solar than what went out, as when a current sensor reads backwards), the outage stays striped as before.

To try it without a PG&E account, run the demo (`python3 -m solar_monitor.run --demo --port 8081`): it has a pretend PG&E whose code is always `123456`, with one afternoon of EV charging that the PVS counted backwards.

## Safety: it can only read from the PVS

The app never changes anything on the solar equipment. This is enforced in code and covered by tests:

- Every request to the PVS passes one check first (`check_allowed_request` in `solar_monitor/pvs.py`), and the client only ever sends HTTP `GET`.
- Only two requests are allowed. `/auth?login` starts a read session (the PVS's own owner login). `/vars?` reads values, and only with the `name=`, `match=` and `fmt=` parameters.
- Anything else is refused before a connection is even opened. That includes the PVS's `set=` setting writes, the dl_cgi commissioning, grid-profile and firmware endpoints, and any other path.
- The dashboard's own code never talks to the PVS (a test checks every module it loads). With the optional check against PG&E on, it also signs in to pge.com (never to the solar equipment) and saves PG&E's hourly data in the database. It reads the local database over a read-only connection (it creates the database file once at startup). The one thing the dashboard can change is the drawing of where the panels are on your roof, which has a file of its own (`data/roof.json`). The one thing it can start is the connection test behind **Troubleshoot**: the service hands the dashboard that single function at startup, nothing in the request can change what it does or where it connects, and it goes through the same read-only request check as everything else.
- It answers `GET` and `HEAD`. `POST` is accepted only for signing in, signing out, running the connection test, the PG&E pull and its sign-in code, and saving the drawing of your roof, and one a browser sends from another website is refused; any other `POST`, and every `PUT`, `DELETE` and `PATCH`, gets `501 Not Implemented`. Requests addressed to any name other than an IP address, `localhost` or a `.local` name get `421 Misdirected Request` (a short page naming the right address, or JSON under `/api/`), so a web page elsewhere can't read the dashboard through a look-alike domain.
- The logger reads the PVS once every 5 minutes, well within SunStrong's guidance of no more than once every few seconds. `poll_seconds` in `config.toml` can be set from 300 to 600; outage detection assumes that pace, so other values are clamped with a warning.

## How it handles real-world problems

| Situation | What happens |
|---|---|
| Wi-Fi or internet outage | The panels keep producing. The logger retries after 1, 2 and then 5 minutes. When the connection returns, the energy produced during the gap is recovered from the lifetime counters and shown as **estimated**. With the check against PG&E on, the gap's hours are filled in from PG&E's hourly data 1-2 days later and drawn striped in PG&E's gold and blue ([Filling in outages](#filling-in-outages-from-pges-data)). After a day without a connection, Home suggests switching the PVS's breaker off and on. |
| The PVS gets a new address | After 3 minutes without contact, the logger looks for a PVS with your serial and switches to it: first at the new address of its MAC address (if `PVS_MAC` is set), then by scanning the network. In Docker it can look only with host networking (step 4). A DHCP reservation in the router avoids this entirely. |
| The app crashes, or the computer restarts | The system starts it again by itself, within about a minute of a crash. On a Mac, someone must be logged in; on Windows too, unless it was installed from an administrator prompt. What was produced in between is recovered as after any outage. |
| The PVS's nightly reboot (around 07:00 UTC) | Treated as a short, expected outage. Gaps up to 25 minutes are not marked estimated. |
| A login expires (about every 5 minutes) | The logger logs in again automatically. |
| A microinverter is replaced | The new one takes over the old panel's number once the old one has been silent for a day. |
| A SunStrong firmware update | The logger records the change in its event log. Raw responses are kept for 30 days, so the data can be re-processed if field meanings change. |

## Future features

Ideas being considered, in no particular order:

- **An iPhone app.**
- **Open to everyone, reachable from anywhere:** easy setup for any PVS owner, and a safe way to see the dashboard away from home.
- **Notifications for problems**, such as the PVS going offline, a panel that stops reporting or missing data.
- **An MCP server**, so AI agents can read the solar data and answer questions about it.
- **Better hosting and data collection**, so it doesn't depend on one always-on computer.
- **Bill import:** upload a PG&E bill and fill in the plan details (rate schedule, NEM version, true-up month, and so on) automatically.
- And more.

## Development

```sh
python3 -W error::ResourceWarning -m unittest discover -s tests -t .
uvx ruff check . && uvx ruff format --check .
node --test 'tests/js/*.test.mjs'
```

`python3 -m solar_monitor.run --mock` runs the logger and dashboard against a practice PVS, and `python3 -m solar_monitor.dev.mockpvs` runs that PVS by itself. The last command needs Node.js 22 or newer. The few Python tests that run the page's JavaScript need macOS and are skipped elsewhere.

### Code layout

- `solar_monitor/pvs.py`: the read-only PVS client, its request check, and the PVS's data formats.
- `solar_monitor/discover.py`: finds the PVS on the home network.
- `solar_monitor/config.py`: settings from `.env` (private) and `config.toml`, and the time zone.
- `solar_monitor/system.py`: everything that differs between macOS, Linux and Windows (network tables, time zone, clock, advice).
- `solar_monitor/logger.py` and `store.py`: the 24/7 poll loop and the SQLite database it writes.
- `solar_monitor/live.py`: the live numbers on Home, read from the PVS while the dashboard is open.
- `solar_monitor/energy.py` and `billing.py`: energy from the lifetime counters, and the PG&E money estimates.
- `solar_monitor/pge.py` and `pge_sync.py`: the optional check against PG&E (signing in through `opower`, the demo's pretend PG&E, and the on-demand and daily pulls).
- `solar_monitor/outage_fill.py`: shares a logger outage over its hours with PG&E's hourly data (the striped gold and blue bars).
- `solar_monitor/tariffs/pge/`: the PG&E rate tables the money estimates read.
- `solar_monitor/api/`: the dashboard's answers, one module per screen (`home_view`, `history_view`, `panels_view` with `timelapse_view` for its replay, `pge_view`), plus the shared chart scales (`scales`) and helpers (`common`).
- `solar_monitor/roof.py`: checks and keeps the roof drawing, the only thing the dashboard can change.
- `solar_monitor/web.py`: the dashboard's HTTP server, and `auth.py`: its sign-in (session cookies and the brake on guessing).
- `solar_monitor/static/`: the dashboard page; `app.js` loads one module per screen from `static/js/`. The `roof-*.js` modules there read the roof file, draw the roof and edit it; `replay.js` and `timelapse.js` play a day back.
- `solar_monitor/run.py` and `check.py`: the service, and the connection test (also run by **Troubleshoot**, through `check.diagnose`).
- `solar_monitor/service.py`: `install`, `status` and `uninstall`, through `service_macos.py` (launchd), `service_linux.py` (systemd) or `service_windows.py` (Task Scheduler); `service_state.py` is what they share.
- `solar_monitor/dev/`: the practice PVS and the demo-data generator, used by tests, `--mock` and `--demo`. `fixtures/` holds the scrubbed real PVS responses the practice PVS serves, and `practice-certificate.pem` its certificate, whose private key is public on purpose: it protects nothing.
- `Dockerfile` and `docker/`: the Docker image, its Compose files, its start-up script and its health check.
- `esp32/`: the firmware for an ESP32 board, with its own [README](esp32/README.md), design notes and tests.
- `tests/`: the unit tests.

`docs/research-brief.md` documents the PVS local API, the app's terminology, and their quirks, with sources. It opens with a summary of what the app actually does and marks designs it doesn't use as "Not used".

### Releases

The version number lives in `solar_monitor/__init__.py` (`__version__`) and `pyproject.toml`; a test keeps them equal. It follows [semantic versioning](https://semver.org). To release, bump both, commit, tag that commit with an annotated tag (`git tag -a vX.Y.Z -m "vX.Y.Z"`), push the tag (`git push origin vX.Y.Z`) and publish a GitHub release from it.

## License

MIT. See `LICENSE`. The test fixtures from pypvs keep their own MIT notice in `solar_monitor/dev/fixtures/README.md`.
