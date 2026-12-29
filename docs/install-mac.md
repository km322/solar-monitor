# Install on a Mac

You need a SunPower PVS6 and a Mac that stays on, such as a Mac mini. Follow the steps from top to bottom, and type the commands in the **Terminal** app: press **Cmd+Space**, type `Terminal` and press Enter.

## 1. Put the PVS on your main Wi-Fi

The PVS and the Mac must be on the same network. A guest network doesn't work: most routers keep its devices apart from all others.

1. In the SunStrong Connect app, stand near the PVS, open **Profile > Wi-Fi Settings** and choose your main network. The PVS can take 15 minutes to connect.
   If it can't find your network, turn on your router's 2.4 GHz option (sometimes called "legacy devices") for the time being. The PVS can't use 5 GHz.
2. Best, but you can skip it: in your router's app, reserve the PVS's address (a DHCP or IP reservation), so that it never changes, and write it down. Without it, Solar Monitor looks for the PVS by itself.

## 2. Get Python and the code

1. Install Python from [python.org](https://www.python.org/downloads/macos/). The one that comes with macOS is too old.
2. Open a new Terminal window. This must print 3.11 or newer:
   ```sh
   python3 --version
   ```
   If it prints an older version, use the command with the number of the version you installed, such as `python3.14`, wherever this guide says `python3`.
3. Get the code (skip `git clone` if you have it from the demo):
   ```sh
   cd ~
   git clone https://github.com/km322/solar-monitor.git
   cd solar-monitor
   ```
   If macOS offers to install its command line developer tools, click **Install**, wait until it is done, and run the three commands again.

Leave the folder there. macOS blocks background services from reading Downloads, Desktop, Documents, iCloud Drive and other disks.

Run all other commands in this folder. In a new Terminal window, type `cd ~/solar-monitor` first.

## 3. Fill in your settings

Your settings live in a file named `.env`, which only you can read. Make it and open it:

```sh
cp .env.example .env
chmod 600 .env
nano .env
```

Fill in these three lines. Then press **Ctrl+O** and **Enter** to save, and **Ctrl+X** to close.

- `PVS_SERIAL`: the serial number on the PVS's label, or just its last 5 characters.
- `PVS_HOST`: the address you reserved, for example `192.168.1.50`. Leave it empty if you skipped that.
- `SOLAR_SITE_NAME`: the name to show on the dashboard.

The rest is optional.

## 4. Test the connection

Do this in daylight, because the panels stop reporting at night:

```sh
python3 -m solar_monitor.check
```

It prints the live numbers and every panel, and ends with `RESULT: connection test passed`. If something is wrong, it says what to try.

## 5. Keep the Mac awake

In **System Settings > Energy**, turn on:

- **Prevent automatic sleeping when the display is off**
- **Start up automatically after a power failure**

On a laptop, turn on **Battery > Options > Prevent automatic sleeping on power adapter when the display is off** instead. Keep it plugged in with the lid open, and start it yourself after a power outage.

**Optional: no password after a power outage.** The Mac normally waits for someone to log in before Solar Monitor starts. Readings are missed until then, but the energy is recovered afterwards as an estimate. To let the Mac log in by itself, turn off **Privacy & Security > FileVault**, then choose your user under **Users & Groups > Automatically log in as**. Without FileVault, someone who steals the Mac can read its files, including `.env`.

## 6. Start it for good

1. Run this and stay at the Mac:
   ```sh
   python3 -m solar_monitor.service install
   ```
   When macOS asks whether Python may find devices on your local network, click **Allow**. Solar Monitor now runs all the time: it starts at every login, and again by itself if it crashes or hangs.
2. After about 5 minutes, check it:
   ```sh
   python3 -m solar_monitor.service status
   ```
   It should say `Last poll: OK`. If it says `FAILED` although the test in step 4 passed, turn on Python under **System Settings > Privacy & Security > Local Network** and restart the Mac.
3. If the Mac's firewall is on, allow incoming connections for Python under **System Settings > Network > Firewall > Options**. Check this again after you upgrade Python.

## 7. Open the dashboard

This prints the dashboard's addresses:

```sh
grep "dashboard: http" logs/solar.log
```

Open one of them on any phone, tablet or computer on the home Wi-Fi.

On an iPhone or iPad, tap **Share > Add to Home Screen** to open it like an app.

## Next

- [Show the panels on your roof](roof.md)
- [Turn on a sign-in](settings.md#sign-in) and other settings
- [Protect your passwords](passwords.md)
- [Turn on the money estimates](money.md)
- [Check the readings against PG&E's meter](pge-check.md)
- [Update, back up and fix problems](maintenance.md)
