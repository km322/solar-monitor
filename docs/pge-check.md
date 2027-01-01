# Check against PG&E

This optional check downloads PG&E's own hourly meter data and compares it with the PVS, hour by hour. PG&E's meter is the one on the bill.

It finds a current sensor that reads wrong within a day or two. The PVS measures the grid with its own sensors (CTs). If one is installed backwards or on the wrong wire, for example after an EV charger is added, power coming in can count as power going out. Then Grid, Home use and the dollars are all wrong.

To see it without a PG&E account, [run the demo](../README.md#try-the-demo). Its pretend PG&E always takes the code `123456`, and one afternoon of EV charging doesn't match.

## Turn it on

On an ESP32 board this works in another way, and has less: see [its own guide](../esp/esp32/README.md#check-against-pge).

1. Fill in your pge.com sign-in in `.env`:
   ```sh
   PGE_USERNAME=
   PGE_PASSWORD=
   ```
   If your login has more than one electric account, also put the account number, or its last digits, in `PGE_ACCOUNT`.
2. Install `opower`, the package that Home Assistant uses to read PG&E's data, and restart Solar Monitor. Do this in the project folder, with the same Python as in your install guide:

   **Mac.** First open **Applications** in Finder, then the Python folder (for example **Python 3.14**), and double-click **Install Certificates.command**. Without it, Python can't check pge.com's security certificate. Then run:
   ```sh
   python3 -m pip install opower
   python3 -m solar_monitor.service install
   ```

   **Windows**, in **Terminal (Admin)**:
   ```powershell
   python -m pip install opower
   python -m solar_monitor.service install
   ```

   **Linux and Raspberry Pi**, where the package goes in a folder of its own:
   ```sh
   sudo apt install python3-venv
   python3 -m venv .venv
   .venv/bin/python -m pip install opower
   .venv/bin/python -m solar_monitor.service install
   ```
   From now on, use `.venv/bin/python` instead of `python3` for `service install`, also when you update by hand.

   **Docker**, in the `docker` folder. The package is already there:
   ```sh
   docker compose restart
   ```
3. Press **Check against PG&E** at the bottom of the dashboard, then **Pull from PG&E now**. PG&E asks to confirm it's you: choose email or text, and type in the code.

From then on, Solar Monitor pulls the data once a day, after 6 AM. PG&E asks for a new code about every 6 months. Solar Monitor never asks for one by itself: the window says when it is time to press the button again.

If PG&E rejects the username or password twice in a row, the daily pull stops, so that your account doesn't get locked. It starts again when you fix `.env` and restart Solar Monitor, or when a pull from the button works.

## What it shows

The window lists the hours that don't match and by how much. Home's warnings card shows problems from the past week.

- PG&E publishes its data 1-2 days late, so the newest hours are always missing.
- An hour doesn't match when the two differ by more than 0.5 kWh or 10%, whichever is more.
- An hour can also go the wrong way: PG&E saw power coming in, but the PVS counted it as going out, or the other way round. A current sensor that reads backwards does this.
- Hours without a PVS reading of their own, such as during an outage, are counted but not compared.
- PG&E's hourly cost, when there is one, is shown next to the app's estimate for information only.

## Pull all historical data

PG&E keeps about 3 years of hourly data, also from before you installed Solar Monitor. To see it in History, press **Pull all historical data** at the bottom of the window. Once is enough: what was pulled stays, also after PG&E drops it.

- History then goes back to PG&E's first hour and shows **Grid**: what you bought minus what you sent out. Below zero, you sent out more.
- Solar and home use stay blank there, because PG&E's meter can't see them. The **$** view has nothing there either.
- The check doesn't use these hours, since there is nothing to compare them with.

## Fill in outages

While the logger is off or the PVS has lost the Wi-Fi, the PVS keeps counting. The totals come back right, but not the hours in between: the charts put everything in the hour the readings return, and the dollars are spread evenly.

Once PG&E has published those hours, the dashboard uses them to share the outage's energy over its hours. These parts are striped in PG&E's colors: gold for solar and blue for home use, or in **$**, gold for the cost without solar and blue for yours.

- The totals stay what the PVS counted. PG&E's data only decides which hour gets how much.
- PG&E's meter can't see solar that the house uses as it is made. That part is an estimate, limited by what the panels made at the same time of day in the week before and after.
- Only whole clock hours are filled. If PG&E is missing an hour of the outage, or its numbers don't fit the PVS's, the outage stays as it was.
- Nothing is written to the database, and the check never compares PG&E with these hours.

## Your PG&E password

It is stored only in `.env`. After the code, PG&E also hands back a sign-in token, which is saved in `data/solar.pge-login.json` for only your user to read. Never share either one. [One command](passwords.md) protects both, so that a copy of the files gives nothing away. Delete that file to make PG&E ask for a code again.
