# Solar Monitor

See what your SunPower panels are doing, on any phone or computer at home. Solar Monitor reads the PVS6, the monitoring box that came with the panels, over your home network: no SunStrong cloud, no subscription, and your data stays at home.

[Try the demo](#try-the-demo) · [Install it](#install-it) · [How it works](docs/how-it-works.md)

![The Solar Monitor dashboard in use: live solar, home and grid power, then a day of every panel on the roof played from morning to evening](docs/images/hero.webp)

> This project was made with AI assistance. Review the code before you rely on it, and treat the money figures as estimates, not a bill.

## What you get

### Your home at a glance

Live power at the top, as in the clip above. The picture follows the sun, the moon and the seasons, and works out the clouds from what your panels make. Below it: what needs a look, today's totals and what you saved. The dollars are [estimates for one PG&E solar plan](docs/money.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/home-dark.webp">
  <img src="docs/images/home.webp" alt="The Home screen below the live power: two panels that need a look, today's solar, home use and grid energy, and the money saved today">
</picture>

### Every panel at its place on your roof

A weak panel stands out. Tap one to see its last 7 days.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/roof-dark.webp">
  <img src="docs/images/roof.webp" alt="The Panels screen: the roof from above, each panel colored by the power it makes right now. One is not producing and one has no signal">
</picture>

Drag the panels into place yourself, or [start with a spreadsheet file](docs/roof.md). One button numbers them in the order they are on your roof.

![The roof editor: panels are dragged to their places on the roof](docs/images/roof-editor.webp)

### Replay a day

Pick a date, press play, and watch [every panel at work](docs/replay.md) from morning to evening.

![A day replayed: the panels on the roof change color as the hours pass](docs/images/replay.webp)

### History in energy or dollars

Charts by day, week, month, year and lifetime.

![The History screen: bars for solar production and home consumption, with the totals above them](docs/images/history.webp)

### Made for phones too

Add it to the home screen and it opens like an app. A [sign-in](docs/settings.md#sign-in) is optional.

![Three phone screens side by side: Home, the panels on the roof, and a month of solar energy by week](docs/images/phone.webp)

### Problems found and explained

- **Troubleshoot** tests the connection and says what to try.
- **[Check against PG&E](docs/pge-check.md)** (optional) compares the readings with PG&E's own meter, hour by hour.
- **[Email alerts](docs/settings.md#email-alerts)** (optional) tell you when there has been no reading for an hour, or when a panel stops working.
- **After an outage**, the energy made in the meantime is recovered from the solar system's own counters.
- **Nothing on your solar equipment can be changed**: the app [only reads](docs/how-it-works.md#it-can-only-read-from-the-pvs).

## Try the demo

You need no solar panels for this, only [Git](https://git-scm.com/downloads) and [Python 3.11 or newer](https://www.python.org/downloads/). In a terminal on a Mac or Linux:

```sh
git clone https://github.com/km322/solar-monitor.git
cd solar-monitor
python3 -m solar_monitor.run --demo --port 8081
```

On Windows, in PowerShell:

```powershell
git clone https://github.com/km322/solar-monitor.git
cd solar-monitor
python -m pip install tzdata
python -m solar_monitor.run --demo --port 8081
```

With Docker instead of Python, replace the last command with these two:

```sh
docker build -t solar-monitor .
docker run --rm --init -p 8081:8080 solar-monitor --demo
```

Open <http://localhost:8081> to see two months of made-up data. On another device, write this computer's IP address instead of `localhost`. **Ctrl+C** stops the demo.

## Install it

You need:

- **A SunPower PVS6**, the monitoring box that came with the panels, on firmware build 61840 or newer. The connection test checks the build.
- **Something that stays on** in the same home network, from the table below.
- **For the dollars:** PG&E electricity on NEM 2.0 with the E-TOU-C rate. The check against PG&E needs a pge.com account. Everything else works with any utility.

Each guide goes from start to finish. On a computer, you connect the PVS to your Wi-Fi, test the connection, start Solar Monitor, and open it on your phone.

| Where do you want to run it? | Good to know |
|---|---|
| [Mac](docs/install-mac.md) | A Mac that stays on, such as a Mac mini |
| [Windows 10 or 11](docs/install-windows.md) | A PC that stays on |
| [Linux or Raspberry Pi](docs/install-linux.md) | A Raspberry Pi is enough |
| [Docker](docs/install-docker.md) | For a Linux computer that already uses Docker |
| [ESP32 board](esp/esp32/README.md) | For hobbyists: a board for about $10, so no computer has to stay on. You download its software and copy it over USB. Not yet tested on a real board. An SD card can keep every reading. No dollars, no email alerts and no battery values |
| [ESP8266 board](esp/esp8266/README.md) | An older, smaller board that some people already have. It shows only the power right now and a chart of today. Not yet tested on a real board |

The Mac version has been in use the longest; the others are new. If a step doesn't work for you, please [open an issue](https://github.com/km322/solar-monitor/issues). Issues are public, so leave out serial numbers.

## More guides

- [Settings](docs/settings.md): the Settings screen, email alerts, sign-in, the PVS's address, time zone and port
- [Protect your passwords](docs/passwords.md), so that they are not in a file as plain text
- [Panels on your roof](docs/roof.md)
- [Replay a day](docs/replay.md)
- [Money estimates](docs/money.md)
- [Check against PG&E](docs/pge-check.md)
- [Maintenance](docs/maintenance.md): update with a button, back up, move to another computer, fix problems
- [How it works](docs/how-it-works.md): safety, privacy, code and tests. Built with Python's standard library, SQLite and plain JavaScript

## License

MIT, see [LICENSE](LICENSE). The test fixtures from pypvs keep [their own MIT notice](solar_monitor/dev/fixtures/README.md). The ESP32's check against PG&E is based on opower, under the [Apache License 2.0](esp/esp32/components/solar_core/LICENSE-opower.txt). The ESP32's firmware files contain ESP-IDF and other libraries, whose licenses are in `solar-monitor-licenses.txt` beside them.
