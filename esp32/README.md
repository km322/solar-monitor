# Solar Monitor on an ESP32

An ESP32 is a tiny computer on a board as big as a matchbox. It costs about $10, runs on a phone charger and uses less than a watt. With this firmware it does the whole job alone: it reads the SunPower PVS every 5 minutes, keeps the history for over ten years and shows the same dashboard at `http://solar-monitor.local`. No other computer has to stay on.

**This is new.** It was tested with a simulated board and a practice PVS, not yet on a real board at a real house. If you need your numbers for something important, run the [computer version](../README.md) too.

## What it leaves out

Compared with the version for a Mac, Windows PC, Linux computer or Docker, the board has:

- no money estimates, no check against PG&E and no filling of outages from PG&E's data;
- no battery values;
- no updates by itself: you update it over USB;
- only US, Canadian and Mexican time zones that are whole hours from UTC;
- a history of its own. It starts empty, and one made by the computer version can't be copied to it.

It keeps the energy of every hour, and of every panel on every day, for over ten years (at least eight in the worst case), and single 5-minute readings for one to four weeks. **Replay a day** needs those readings: it goes back about three weeks with 20 panels and 8 days with 48.

## What to buy

- **A board** with one of these chips and at least **4 MB of flash**: **ESP32**, **ESP32-S3**, **ESP32-C3** or **ESP32-C6**. Good choices are Espressif's own ESP32-DevKitC, or any "ESP32 development board" with a USB socket and a button marked **BOOT**. An ESP32-S2, ESP32-C2, ESP32-H2 or ESP8266 does not work.
- **A USB cable** that fits the board and carries data. Many cables that came with small gadgets only charge.
- **A USB charger**, such as an old phone charger.

You also need:

- **A SunPower PVS6** on firmware build 61840 or newer, and its serial number (on its label, or in the SunPower app). It must be on your home's main Wi-Fi, not a guest network. To change that, stand near it and open **Profile > Wi-Fi Settings** in the SunStrong Connect app.
- **Wi-Fi with 2.4 GHz** where the board will be. Nearly every router has it. The board can't use 5 GHz.

## 1. Make the firmware file

You do this once for each version. It needs [Docker](https://docs.docker.com/get-docker/) on any Mac or Linux computer; on Windows use the Ubuntu terminal of [WSL](https://learn.microsoft.com/windows/wsl/install) with Docker Desktop. Nothing else gets installed, and the first time takes several minutes.

```sh
git clone https://github.com/km322/solar-monitor.git
cd solar-monitor
./esp32/build.sh esp32
```

For another chip write `esp32s3`, `esp32c3` or `esp32c6` instead of `esp32`. The file is then in `esp32/dist`, for example `solar-monitor-esp32.bin`. You can copy it to another computer for the next step.

## 2. Put it on the board

This uses `esptool`, the chip maker's own tool. It needs Python 3.10 or newer.

**On Windows**, install Python from [python.org](https://www.python.org/downloads/windows/), then open PowerShell:

```powershell
python -m venv $HOME\esptool
& $HOME\esptool\Scripts\Activate.ps1
pip install esptool
```

If PowerShell refuses to run the second line, enter `Set-ExecutionPolicy -Scope Process Bypass` first.

**On a Mac**, install Python from [python.org](https://www.python.org/downloads/macos/), then open Terminal. **On Linux**, run `sudo apt install python3-venv` and `sudo usermod -aG dialout $USER`, and log out and in again. On both, continue with:

```sh
python3 -m venv ~/esptool
source ~/esptool/bin/activate
pip install esptool
```

Then, on every system:

1. Connect the board to the computer with the USB cable.
2. Check that the computer sees it. This prints the chip and its flash size:
   ```sh
   esptool flash-id
   ```
3. Go to the folder with the firmware file and write it to the board. The `0` is where it starts:
   ```sh
   esptool write-flash 0 solar-monitor-esp32.bin
   ```

If that doesn't work:

- **No board is found:** try another USB cable first. On Windows, look in Device Manager: a device with a warning sign needs the driver of its USB chip, usually [CP210x](https://www.silabs.com/developer-tools/usb-to-uart-bridge-vcp-drivers) or [CH340](https://www.wch-ic.com/downloads/CH341SER_EXE.html).
- **It says "Connecting..." and gives up:** hold the BOOT button, start the command again, and let go when it prints the chip.
- **It says that this is another chip:** make the file for the chip that `esptool flash-id` printed.

## 3. Set it up with your phone

1. Plug the board into the USB charger, where your Wi-Fi is good.
2. On your phone, open the Wi-Fi settings and join **Solar Monitor setup**, password **`solarpanels`**. If the phone says that this network has no internet, stay connected.
3. The setup page opens by itself. If not, open `http://192.168.4.1` in the browser.
4. Fill in your home's Wi-Fi, the PVS's serial number and your time zone. Leave the PVS's address empty: the board finds it. With a username and password, only people who know them can see the dashboard. Choose a password that you use nowhere else.
5. Press **Save and start**, and connect the phone to your home's Wi-Fi again.
6. After a minute or two open **`http://solar-monitor.local`**. On a phone, add it to the home screen, so that it opens like an app.

The first numbers come within 5 minutes, and energy after the second reading. To see every panel at its place, [show the panels on your roof](../docs/roof.md).

**If the dashboard doesn't open,** a setting may be wrong, or your phone doesn't know `.local` names. Look up the board in your router's list of devices ("solar-monitor") and open its IP address instead. If the board isn't in the list, change the settings.

**To change the settings,** hold the board's **BOOT** button for 5 seconds while it runs. The setup network comes back for as long as you need it. After 10 minutes without use the board starts normally again, with its old settings. The history and the roof drawing stay. Saving signs everybody out of the dashboard.

**If there are no readings,** open **Troubleshoot** at the bottom of the dashboard. It tests the connection to the PVS and says what to try.

## Update without losing history

1. [Make the new file](#1-make-the-firmware-file): run `git pull` in the `solar-monitor` folder, then `./esp32/build.sh` as before.
2. [Make a backup](#back-up-the-history).
3. Write the new file with the same command as the first time:
   ```sh
   esptool write-flash 0 solar-monitor-esp32.bin
   ```

The settings, the roof drawing and the history are behind the program and stay as they are. **Never use `erase-flash` or the `--erase-all` option for an update:** they delete everything.

## Back up the history

**A complete copy** needs the USB cable. Copy the numbers exactly:

```sh
esptool read-flash 0x198000 0x268000 history.bin
```

To put it back, on this or on a new board that has the firmware:

```sh
esptool write-flash 0x198000 history.bin
```

The file has your energy history, the panels' serial numbers and the PVS's address, but no passwords. It fits every board, whatever its chip. The drawing of your roof is not in it: press **Download this roof** in its editor for a file of that. It leaves out where the sections are on the drawing.

**For a spreadsheet**, open these two addresses in a browser. They have everything the board keeps for years, up to the last reading. The second one can take several minutes when there are years of history, and the dashboard waits meanwhile:

- `http://solar-monitor.local/export/hours.csv`: solar, home and grid energy of every hour.
- `http://solar-monitor.local/export/panel-days.csv`: the energy of every panel on every day.

## Before you give the board away

The board holds your Wi-Fi password, the dashboard's username and password, the PVS's serial number and your history. Anyone who has the board can read them. This deletes all of it, and the program too:

```sh
esptool erase-flash
```

## Safety

- The board only reads from the PVS. It can't change anything on it. On the board, the dashboard can change only the drawing of where the panels are on your roof. The settings take the BOOT button or the USB cable.
- It checks the serial number each time before it sends the PVS's password.
- Keep it on your home network. Don't open it to the internet: the dashboard has no encryption.

## For developers

- `./esp32/build.sh qemu` runs the firmware in an emulator with a practice PVS. `./esp32/build.sh --help` lists the rest.
- [DESIGN.md](DESIGN.md) says how it works and why.
- `make -C esp32/components/solar_core -j test host headers` runs the tests on your computer and builds what the next two need.
- `python3 esp32/tools/contract_test.py` compares every answer with the computer version's, and `compare_energy.py` the energy of many made-up histories.
- `python3 esp32/tools/web_test.py <address>` and `load_test.py <address>` test a running board.
