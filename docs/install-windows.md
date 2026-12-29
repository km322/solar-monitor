# Install on Windows

You need a SunPower PVS6 and a Windows 10 or 11 PC that stays on. Follow the steps from top to bottom. The commands go in **PowerShell**: open the Start menu, type `PowerShell` and press Enter. Paste one command at a time and press Enter after each.

## 1. Put the PVS on your main Wi-Fi

The PVS and the PC must be on the same network. A guest network doesn't work: most routers keep its devices apart from all others.

1. In the SunStrong Connect app, stand near the PVS, open **Profile > Wi-Fi Settings** and choose your main network. The PVS can take 15 minutes to connect.
   If it can't find your network, turn on your router's 2.4 GHz option (sometimes called "legacy devices") for the time being. The PVS can't use 5 GHz.
2. Best, but you can skip it: in your router's app, reserve the PVS's address (a DHCP or IP reservation), so that it never changes, and write it down. Without it, Solar Monitor looks for the PVS by itself.

## 2. Get Python and the code

1. Install the **Python install manager** from [python.org](https://www.python.org/downloads/windows/). The Python 3 apps from the Microsoft Store can't run as a background service.
2. Install [Git for Windows](https://git-scm.com/downloads/win). Its default choices are fine.
3. Open a new PowerShell window. This must print 3.11 or newer, and may download Python first:
   ```powershell
   python --version
   ```
   If it opens the Microsoft Store instead, open **Manage app execution aliases** from the Start menu and turn on **Python (default)**.
4. Get the time zones, which Python can't read from Windows itself, and the code (skip `git clone` if you have it from the demo):
   ```powershell
   python -m pip install tzdata
   cd ~
   git clone https://github.com/km322/solar-monitor.git
   cd solar-monitor
   ```

Run all other commands in this folder. In a new PowerShell window, type `cd ~/solar-monitor` first.

## 3. Fill in your settings

Your settings live in a file named `.env`. Make it and open it:

```powershell
cp .env.example .env
notepad .env
```

Fill in these three lines and save the file:

- `PVS_SERIAL`: the serial number on the PVS's label, or just its last 5 characters.
- `PVS_HOST`: the address you reserved, for example `192.168.1.50`. Leave it empty if you skipped that.
- `SOLAR_SITE_NAME`: the name to show on the dashboard.

The rest is optional.

## 4. Test the connection

Do this in daylight, because the panels stop reporting at night:

```powershell
python -m solar_monitor.check
```

It prints the live numbers and every panel, and ends with `RESULT: connection test passed`. If something is wrong, it says what to try.

## 5. Prepare the PC

1. Under **Settings > System > Power & battery > Screen, sleep & hibernate timeouts**, set the sleep time when plugged in to **Never**.
2. Under **Settings > Network & internet**, open your Wi-Fi or Ethernet connection and choose **Private network**. On a public one, Windows keeps other devices away from the dashboard.
3. Many PCs stay off after a power outage. To change that, look in the PC's BIOS for a setting such as "Restore on AC power loss".

## 6. Start it for good

1. Right-click the Start button, choose **Terminal (Admin)** or **Windows PowerShell (Admin)**, and run:
   ```powershell
   cd ~/solar-monitor
   python -m solar_monitor.service install
   ```
   Solar Monitor now runs all the time: it starts with the PC, even when nobody is logged on, and again by itself if it crashes or hangs. Windows Firewall gets a rule named "Solar Monitor" that lets other devices at home open the dashboard. From a normal window it would run only while you are logged on, and without that rule.
2. After about 5 minutes, check it in the same window:
   ```powershell
   python -m solar_monitor.service status
   ```
   It should say `Last poll: OK`. If it says `FAILED` although the test in step 4 passed, a firewall or antivirus program may be blocking `pythonw.exe`, the Python that runs the service.

## 7. Open the dashboard

This prints the dashboard's addresses:

```powershell
Select-String "dashboard: http" logs/solar.log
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
