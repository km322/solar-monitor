# Install on Linux or a Raspberry Pi

You need a SunPower PVS6 and a Linux computer that stays on, such as a Raspberry Pi. It needs systemd, which Raspberry Pi OS, Debian, Ubuntu and Fedora have. Follow the steps from top to bottom, and type the commands in a terminal.

## 1. Put the PVS on your main Wi-Fi

The PVS and the computer must be on the same network. A guest network doesn't work: most routers keep its devices apart from all others.

1. In the SunStrong Connect app, stand near the PVS, open **Profile > Wi-Fi Settings** and choose your main network. The PVS can take 15 minutes to connect.
   If it can't find your network, turn on your router's 2.4 GHz option (sometimes called "legacy devices") for the time being. The PVS can't use 5 GHz.
2. Best, but you can skip it: in your router's app, reserve the PVS's address (a DHCP or IP reservation), so that it never changes, and write it down. Without it, Solar Monitor looks for the PVS by itself.

## 2. Get Python and the code

1. Python must be 3.11 or newer. Raspberry Pi OS and Debian 12 (Bookworm), Ubuntu 24.04 and anything newer have that. Get it and the code (skip `git clone` if you have it from the demo):
   ```sh
   sudo apt install git python3
   cd ~
   git clone https://github.com/km322/solar-monitor.git
   cd solar-monitor
   ```
   On a Linux without `apt`, install `git` and `python3` with its own package manager.
2. Check the time zone, because the dashboard's days and prices follow it:
   ```sh
   timedatectl
   ```
   If it is wrong or UTC, set yours, for example:
   ```sh
   sudo timedatectl set-timezone America/Los_Angeles
   ```

Run all other commands in this folder. In a new terminal, type `cd ~/solar-monitor` first.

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

## 5. Keep the computer awake

A Raspberry Pi doesn't go to sleep, so there is nothing to do.

On a desktop or laptop, turn off automatic suspend in its power settings. Many PCs also stay off after a power outage. To change that, look in the BIOS for a setting such as "Restore on AC power loss".

## 6. Start it for good

1. Run this, without `sudo`:
   ```sh
   python3 -m solar_monitor.service install
   ```
   If it prints a command for you to run once, run that too: it lets Solar Monitor start at boot, or opens the dashboard's port in the firewall. Solar Monitor now runs all the time: it starts at every boot, before anyone logs in, and again by itself if it crashes or hangs.
2. After about 5 minutes, check it:
   ```sh
   python3 -m solar_monitor.service status
   ```
   It should say `Last poll: OK`. If it says `FAILED`, it also says what to try.

## 7. Open the dashboard

This prints the dashboard's addresses:

```sh
grep "dashboard: http" logs/solar.log
```

Open one of them on any phone, tablet or computer on the home Wi-Fi. If the one that ends in `.local:8080` doesn't work, install Avahi, which makes the name known. Raspberry Pi OS already has it:

```sh
sudo apt install avahi-daemon
```

On an iPhone or iPad, tap **Share > Add to Home Screen** to open it like an app.

## Next

- [Show the panels on your roof](roof.md)
- [Turn on a sign-in](settings.md#sign-in) and other settings
- [Protect your passwords](passwords.md)
- [Turn on the money estimates](money.md)
- [Check the readings against PG&E's meter](pge-check.md)
- [Update, back up and fix problems](maintenance.md)
