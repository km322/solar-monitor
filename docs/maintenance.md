# Maintenance

Run the commands in the project folder. On Windows, use **Terminal (Admin)** and write `python` instead of `python3`. The `docker compose` commands belong in the `docker` folder.

## Update

Press **Check for updates** at the bottom of the page, next to the version. If there is a newer one, press **Update**:

1. Solar Monitor downloads it and tests it with your settings on a copy of your data. If the test fails, nothing changes.
2. It keeps a copy of the database as `data/solar.before-update.db`, in place of the one from the last update.
3. It switches to the new version and restarts, and open dashboards reload themselves. If the new version doesn't start, the old one comes back.

To put that copy of the database back, run this and then [restart Solar Monitor](settings.md#use-a-changed-setting). It loses what was recorded since the update:

```sh
python3 -c "import sqlite3; sqlite3.connect('file:data/solar.before-update.db?mode=ro', uri=True).backup(sqlite3.connect('data/solar.db'))"
```

In Docker, use these instead:

```sh
docker compose exec solar python -c "import sqlite3; sqlite3.connect('file:/data/solar.before-update.db?mode=ro', uri=True).backup(sqlite3.connect('/data/solar.db'))"
docker compose restart
```

Solar Monitor asks GitHub only when someone presses the button, and installs only this project's own releases. Without a [sign-in](settings.md#sign-in), anyone on your home network can press it.

| Where it runs | Good to know |
|---|---|
| Windows | The restart can take a minute longer. |
| Docker | The new version is kept in the data volume and runs from there, so the container needs no access to Docker. `docker compose exec` commands, such as the connection test, still run the version of the image. |
| ESP32 board | The button comes with version 0.12.0, so an older board needs the USB cable [one more time](../esp/esp32/README.md#with-the-usb-cable). The new version tests itself while it runs, and there is no copy of the history. |
| ESP8266 board | It has no button. You [copy the new files](../esp/esp8266/README.md#update) to it. |

### By hand

| Where it runs | Commands |
|---|---|
| Mac, Linux, Windows | `git pull`, then `python3 -m solar_monitor.service install` |
| Linux with the [PG&E check](pge-check.md) | `git pull`, then `.venv/bin/python -m solar_monitor.service install` |
| Docker | `git pull`, then `docker compose up -d --build`. The new image replaces a version from the button, unless that one is newer. |
| ESP32 board | [Use the USB cable](../esp/esp32/README.md#with-the-usb-cable) |

Some updates need this. The page then says why:

| Why | What to do |
|---|---|
| You changed a file that the update changes too, such as `config.toml` | Run `git pull --autostash` instead of `git pull`: it keeps your settings. |
| The code has changes of its own | You made commits. `git pull --no-rebase` merges the new version into them. |
| It needs other Python packages | Install the ones its release notes name before `service install`. |
| It needs a new container | The commands for Docker make one. |
| It needs the USB cable | It divides the board's memory in another way, which the button can't change. Follow the steps for the ESP32 board above. |

**If there is no button,** update by hand once: versions up to 0.9.3 don't have it. If it is still missing, the code was not made with `git clone`, or on Windows the service isn't installed. Then follow your [install guide](../README.md#install-it) again, and bring your `.env` and `data` folder along to a new copy of the code.

**After you upgrade Python**, run `service install` again with the new one. On Windows, run `python -m pip install tzdata` first. If you use the PG&E check, [install `opower`](pge-check.md#turn-it-on) again too.

## Back up

The PVS can't give you the history a second time, so keep a copy. This puts one in your home folder while Solar Monitor runs:

```sh
python3 -c "import sqlite3; sqlite3.connect('data/solar.db').backup(sqlite3.connect(r'$HOME/solar-backup.db'))"
```

If you drew your roof, copy `data/roof.json` too.

In Docker, use these instead. Leave out the last one if you have no roof drawing:

```sh
docker compose exec solar python -c "import sqlite3; sqlite3.connect('/data/solar.db').backup(sqlite3.connect('/tmp/solar-backup.db'))"
docker compose cp solar:/tmp/solar-backup.db "$HOME/solar-backup.db"
docker compose cp solar:/data/roof.json "$HOME/roof.json"
```

## Move to another computer

The history and the settings move between all systems except the ESP32 and ESP8266 boards, for example from a Mac to a Raspberry Pi.

1. On the new computer, follow its [install guide](../README.md#install-it) up to and including the connection test. Instead of making a new `.env`, copy your old one into the `solar-monitor` folder (on a Mac, **Cmd+Shift+.** shows it in Finder). Type [protected passwords](passwords.md) into it again, because only the old computer can read them. For Docker, also add your time zone to it, for example `TZ=America/Los_Angeles`.
2. On the old computer, [make a backup](#back-up). Copy it to the new computer's home folder, with `roof.json` if you have one.
3. On the new computer, put the backup in place. If there is a `data` folder already, skip the first line, and without a roof drawing the last one:
   ```sh
   mkdir data
   cp ~/solar-backup.db data/solar.db
   cp ~/roof.json data/roof.json
   ```
4. On the old computer, [remove Solar Monitor](#remove).
5. On the new computer, follow the rest of the install guide.

If the new computer uses Docker, do this instead of point 3, while the container runs. It replaces the container's database with your backup:

```sh
docker compose cp "$HOME/solar-backup.db" solar:/tmp/solar-backup.db
docker compose exec solar python -c "import sqlite3; sqlite3.connect('file:/tmp/solar-backup.db?mode=ro', uri=True).backup(sqlite3.connect('/data/solar.db'))"
docker compose cp "$HOME/roof.json" solar:/data/roof.json
docker compose restart
```

## When something is wrong

1. **The dashboard opens:** press **Troubleshoot** at the bottom. It tests the connection from the computer that runs Solar Monitor, shows the last reading, and says what to try for each problem.
2. **It doesn't open:** check that the computer is on, then run this there:
   ```sh
   python3 -m solar_monitor.service status
   ```
   It says whether Solar Monitor runs and how the last reading went. In Docker, use `docker compose ps`.
3. **Still stuck:** read the log, `logs/solar.log`. If Solar Monitor stopped before it could write there, look here:

   | Where it runs | Look at |
   |---|---|
   | Mac | `logs/launchd.err.log` |
   | Windows | `logs/service.err.log` |
   | Linux | `journalctl --user-unit solar-monitor.service -e` |
   | Docker | `docker compose logs` has everything |

On a Mac, the usual causes are the Local Network permission ([step 6](install-mac.md#6-start-it-for-good)), a Mac that waits for its password after a power outage, or a PVS that lost the Wi-Fi. On Windows, `last exit = cut off` is normal after the PC restarts.

## What it handles by itself

| What happens | What Solar Monitor does |
|---|---|
| The Wi-Fi or the PVS is down | It tries again after 1, 2 and then every 5 minutes. The energy made meanwhile is recovered from the PVS's counters and marked as estimated. [PG&E's data](pge-check.md#fill-in-outages) can fill in the hours later. After an hour, it can [email you](settings.md#email-alerts). After a day, Home suggests switching the PVS's breaker off and on. |
| The PVS gets a new address | It looks for the PVS after 3 minutes: first by `PVS_MAC`, then in the whole network. |
| Solar Monitor crashes, or the computer restarts | The system starts it again, within about a minute after a crash. A Mac has to be logged in for this. |
| The PVS restarts at night | Gaps up to 25 minutes are not marked as estimated. |
| A panel's microinverter is replaced | The new one gets the old panel's number after the old one has been silent for a day. |

## Remove

```sh
python3 -m solar_monitor.service uninstall
```

In Docker, use `docker compose down`. Your history and settings stay in both cases.
