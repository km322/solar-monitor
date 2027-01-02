# Solar Monitor on an ESP32

An ESP32 is a tiny computer on a board as big as a matchbox. It costs about $10, runs on a phone charger and uses less than a watt. With this firmware it does the whole job alone: it reads the SunPower PVS every 5 minutes, keeps the history for years and shows the same dashboard at `http://solar-monitor.local`. No other computer has to stay on.

**This is new.** It was tested with a simulated board and a practice PVS, not yet on a real board at a real house. If you need your numbers for something important, run the [computer version](../../README.md) too.

## What it leaves out

Compared with the version for a Mac, Windows PC, Linux computer or Docker, the board has:

- no money estimates;
- a [check against PG&E](#check-against-pge), but no older history and no filling of outages from PG&E's data;
- no battery values;
- no Settings screen and no emails;
- only US, Canadian and Mexican time zones that are whole hours from UTC;
- a history of its own. It starts empty, and one made by the computer version can't be copied to it.

How far back it goes depends on how many panels you have:

| Panels | The energy of every hour, and of every panel on every day | Single 5-minute readings | **Replay a day**, in June |
| --- | --- | --- | --- |
| 20 | over 7 years | about 15 days | 11 days back |
| 48 | over 5 years | about 7 days | 3 days back |
| 64 | 5 years | about 5 days | 1 day back |

If the PVS counts the grid wrong, the days go back less far: over 5 years with 20 panels, and over 4 with 48 or 64. The board shows at most 64 panels. If you have more, it leaves the others out, but the solar total still counts them.

A replay also needs the readings of the 3 days before it, so it goes back less far than they do. In winter, with its short days, both go back a few days more. With an [SD card](#save-everything-on-an-sd-card) the board keeps every reading for good.

## What to buy

- **A board** with one of these chips and at least **4 MB of flash**: **ESP32**, **ESP32-S3**, **ESP32-C3** or **ESP32-C6**. Good choices are Espressif's own ESP32-DevKitC, or any "ESP32 development board" with a USB socket and a button marked **BOOT**. An ESP32-S2, ESP32-C2, ESP32-H2 or ESP8266 does not work. For an ESP8266 there is [a much smaller dashboard](../esp8266/README.md).
- **A USB cable** that fits the board and carries data. Many cables that came with small gadgets only charge.
- **A USB charger**, such as an old phone charger.
- **If you like, an SD card and a reader** to [keep every reading](#save-everything-on-an-sd-card): a microSD card of up to 32 GB, a "microSD card module" with SPI pins, and six jumper wires. Some boards have a card slot already.
- **If you like, a small display** to [see your power at a glance](#show-your-power-on-a-small-display). Some boards have one built in.

You also need:

- **A SunPower PVS6** on firmware build 61840 or newer, and its serial number (on its label, or in the SunPower app). It must be on your home's main Wi-Fi, not a guest network. To change that, stand near it and open **Profile > Wi-Fi Settings** in the SunStrong Connect app.
- **Wi-Fi with 2.4 GHz** where the board will be. Nearly every router has it. The board can't use 5 GHz.

## 1. Download the firmware file

Open the [newest release](https://github.com/km322/solar-monitor/releases/latest), and under **Assets** click the file for your board's chip:

| Chip | File |
| --- | --- |
| ESP32 | `solar-monitor-esp32.bin` |
| ESP32-S3 | `solar-monitor-esp32s3.bin` |
| ESP32-C3 | `solar-monitor-esp32c3.bin` |
| ESP32-C6 | `solar-monitor-esp32c6.bin` |

The chip's name is usually printed on the silver box on the board. If not, the next step tells you which one it is.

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
3. Go to the folder with the firmware file, such as `cd Downloads`, and write it to the board. The `0` is where it starts:
   ```sh
   esptool write-flash 0 solar-monitor-esp32.bin
   ```

If that doesn't work:

- **No board is found:** try another USB cable first. On Windows, look in Device Manager: a device with a warning sign needs the driver of its USB chip, usually [CP210x](https://www.silabs.com/developer-tools/usb-to-uart-bridge-vcp-drivers) or [CH340](https://www.wch-ic.com/downloads/CH341SER_EXE.html).
- **It says "Connecting..." and gives up:** hold the BOOT button, start the command again, and let go when it prints the chip.
- **It says that this is another chip:** download the file for the chip that `esptool flash-id` printed.

## 3. Set it up with your phone

1. Plug the board into the USB charger, where your Wi-Fi is good.
2. On your phone, open the Wi-Fi settings and join **Solar Monitor setup**, password **`solarpanels`**. If the phone says that this network has no internet, stay connected.
3. The setup page opens by itself. If not, open `http://192.168.4.1` in the browser.
4. Fill in your home's Wi-Fi, the PVS's serial number and your time zone. Leave the PVS's address empty: the board finds it. With a username and password, only people who know them can see the dashboard. Choose a password that you use nowhere else.
5. Press **Save and start**, and connect the phone to your home's Wi-Fi again.
6. After a minute or two open **`http://solar-monitor.local`**. On a phone, add it to the home screen, so that it opens like an app.

The first numbers come within 5 minutes, and energy after the second reading. To see every panel at its place, [show the panels on your roof](../../docs/roof.md).

**If the dashboard doesn't open,** a setting may be wrong, or your phone doesn't know `.local` names. Look up the board in your router's list of devices ("solar-monitor") and open its IP address instead. If the board isn't in the list, change the settings.

**To change the settings,** hold the board's **BOOT** button for 5 seconds while it runs. The setup network comes back for as long as you need it. After 10 minutes without use the board starts normally again, with its old settings. The history and the roof drawing stay. Saving signs everybody out of the dashboard.

**If there are no readings,** open **Troubleshoot** at the bottom of the dashboard. It tests the connection to the PVS and says what to try.

## Save everything on an SD card

This is optional. The board copies every 5-minute reading of your home and of each panel to the card, in files that open in Excel, Numbers or Google Sheets.

1. **Format the card as FAT32** on a computer. Cards of up to 32 GB usually are already. This deletes everything on the card. The board itself never formats a card.
2. **Connect the reader** while the board has no power. These pins are free on most boards:

   | Reader | ESP32 | ESP32-S3 | ESP32-C3 | ESP32-C6 |
   | --- | --- | --- | --- | --- |
   | CS | 5 | 10 | 7 | 18 |
   | SCK (CLK) | 18 | 12 | 4 | 19 |
   | MOSI (DI) | 23 | 11 | 6 | 20 |
   | MISO (DO) | 19 | 13 | 5 | 21 |
   | GND | GND | GND | GND | GND |
   | VCC | see below | see below | see below | see below |

   **VCC:** a reader marked 3.3 V goes to the board's **3V3** pin. One that needs 5 V goes to **5V** (or VIN), and only if it has its own voltage converter, because a card and the board's pins take 3.3 V. The seller's page says which one yours is.
3. **Put the card in, and tell the board the pins:** hold BOOT for 5 seconds, open the setup page as in [step 3](#3-set-it-up-with-your-phone) and fill in **SD card**, for example `5, 18, 23, 19`. For a board with its own slot, look up the four pins in its manual.

Then open **Troubleshoot** on the dashboard: it says whether the card works and how much room is left. If the card stops working, Home shows a warning.

In the folder `solar` on the card are:

- `2026/2026-12-25.csv`: a day's readings, with a row for each panel, and for solar, home and grid. `lifetime_kwh` is the counter since the device was installed. Grid power is negative while you send power out.
- `events.csv`: when the board started, and when the PVS stopped and started answering.
- `replay/`: finished days for **Replay a day**, which then goes back to the first day on the card.

A day takes about 0.4 MB with 20 panels and 0.8 MB with 48, so 32 GB last for over a hundred years.

**You can take the card out** to copy its files, best with the board unplugged. The board goes on without it, and later adds what the card missed, as far back as its own memory has [single readings](#what-it-leaves-out). A new, empty card gets those too.

## Show your power on a small display

This is optional. A small color display shows what your home makes, uses, and sends or buys right now, and what it made today. Sun, moon and clouds follow the day, and at night the display dims.

![The display by day and at night: solar panels, a house and a power line, with the numbers below](../../docs/images/esp32-display.webp)

**No real display has shown this yet.** It was tested only in an emulator and against what the makers write about their boards. If yours works, or if it doesn't, please [tell us](https://github.com/km322/solar-monitor/issues).

Get one of these, or connect a display to the board you have:

| Board or display | Firmware | Its own SD card slot |
| --- | --- | --- |
| **Cheap Yellow Display**, 2.8 inches, sold as ESP32-2432S028R | `esp32` | pins `5, 18, 23, 19` |
| **LilyGO T-Display**, 1.14 inches | `esp32` | none |
| **Waveshare ESP32-S3-LCD-1.47** | `esp32s3` | pins `21, 14, 15, 16` |
| **Waveshare ESP32-C6-LCD-1.47** | `esp32c6` | not together with the display |
| **A display alone**, with SPI pins, a CS pin, the controller ILI9341 (320 x 240) or ST7789 (320 x 240 or 240 x 240) | any | |

The Cheap Yellow Display is the easiest to read, from a few steps away. The small ones are for a desk.

1. **Connect it**, if it isn't part of the board and while the board has no power: VCC to **3V3**, GND to GND, and CS, SCK (or SCL), MOSI (or SDA), DC (or RS), reset and light (BL or LED) to any free pins. On an ESP32 these six are free: `15, 14, 13, 2, 4, 21`.
2. **Choose it:** hold BOOT for 5 seconds, open the setup page as in [step 3](#3-set-it-up-with-your-phone) and choose your board under **Display**. For a display alone choose **Another one** with its controller, and type its six pins in the order that the page says. The display stays dark while the setup page is open.

**If the colors are wrong** (the sky should be blue and the word MAKING orange), open the setup page again. Under **Its colors** choose **Swap red and blue**, or **Invert them** if the picture looks like a photo negative. Boards with the same name are sold with different displays.

**If a Cheap Yellow Display shows a broken picture or none,** try the other line for it on the setup page. Some are sold with a third controller, the ILI9342, which this firmware can't use.

Good to know:

- The numbers are as new as the last reading, which comes every 5 minutes. When the PVS hasn't answered for 20 minutes, the display says since when instead of showing old numbers.
- **1 PANEL NEEDS A LOOK** is for panels with no signal or that don't produce. Which one it is, and panels that make less than the others, are only on the dashboard. History isn't on the display either, and touching it does nothing.
- **Together with an SD card:** an ESP32 has little memory left with both, so the dashboard may fail to load when several people open it, and an update may fail. Then nothing has changed: close the other dashboards and press the button again. An ESP32-S3 has room for both. An ESP32-C3 or ESP32-C6 can't use both.

## Check against PG&E

This is optional, and only for homes with PG&E. Once a day the board reads the hourly data of PG&E's own meter and compares it with the PVS. That finds a sensor of the PVS that reads wrong: [what the check shows](../../docs/pge-check.md#what-it-shows).

**This may not work.** It was only tested with a pretend PG&E. PG&E has no official way in for other programs, so the board signs in as a browser does, and any change to PG&E's pages can stop it. The rest of the dashboard goes on without it.

**Your pge.com password is readable on the board.** It is stored like your Wi-Fi password: anyone who takes the board can read it, and then do everything on pge.com that you can do. If your phone is too old for WPA3, somebody close by could also overhear it while you send the setup page. As far as we know, PG&E has no login that can only look. If that is not acceptable for you, use the [computer version](../../docs/pge-check.md), which can [protect its passwords](../../docs/passwords.md).

1. **Try it on a computer first,** in the `solar-monitor` folder. This runs the board's own code there. It asks for your pge.com login and doesn't save it:
   ```sh
   python3 esp/esp32/tools/pge_try.py
   ```
   It needs Python 3.11 or newer and a C++ compiler. On a Mac, get Python from [python.org](https://www.python.org/downloads/macos/), open **Install Certificates.command** in its folder in Applications once, and run `xcode-select --install` for the compiler. On Linux, run `sudo apt install build-essential`. If a step fails, it prints a report without your login or your energy use, which you can add to an [issue](https://github.com/km322/solar-monitor/issues).
2. **Give the board your login:** hold BOOT for 5 seconds, open the setup page as in [step 3](#3-set-it-up-with-your-phone) and fill in **Check against PG&E**. If your login has more than one electric account, also type the account number, or its last digits.
3. On the dashboard, press **Check against PG&E** at the bottom, then **Pull from PG&E now**. PG&E asks to confirm it's you: choose email or text, and type in the code.

From then on the board pulls the data once a day, after 6 AM, and keeps PG&E's last 60 days. Meanwhile the live numbers can stand still for up to 3 minutes. PG&E asks for a new code about every 6 months. The board never asks for one by itself: the window says when it is time to press the button again.

If PG&E rejects the username or password twice in a row, the daily pull stops, so that your account doesn't get locked. It starts again when you correct them on the setup page, or when a pull from the button works.

To turn the check off, delete the pge.com username on the setup page.

## Update

Press **Check for updates** at the bottom of the dashboard. If there is a newer version, press **Update**. The board downloads it from this project's releases on GitHub, checks the whole file and restarts with it. That takes a few minutes. The settings, the roof drawing and the history stay.

If the new version doesn't work, the old one comes back by itself. The new one stays once it has run for 2 minutes with your Wi-Fi and the dashboard working, and until then the page shows **Restart**. If that takes over 4 minutes, or the board restarts before, the old one runs again. So leave the board plugged in right after an update.

The board asks GitHub only when somebody presses the button. Without a username and password, anyone on your home network can press it.

### With the USB cable

A board with version 0.11.3 or older has no button yet, so it needs the cable one more time. Later you need it only if the page says so.

1. [Make a backup](#back-up-the-history). For version 0.11.3 or older, write `0x268000` instead of `0xF8000` there.
2. [Download the new file](#1-download-the-firmware-file).
3. Write it with the same command as the first time:
   ```sh
   esptool write-flash 0 solar-monitor-esp32.bin
   ```

The settings, the roof drawing and the history stay too. **Never use `erase-flash` or the `--erase-all` option for an update:** they delete everything.

Up to version 0.11.3 there was more room for the history. On a board from that time the energy of every hour and day stays, but the oldest single readings go, so **Replay a day** goes back less far than before.

## Back up the history

**A complete copy** needs the USB cable. Copy the numbers exactly:

```sh
esptool read-flash 0x198000 0xF8000 history.bin
```

To put it back, on this or on a new board, write [the firmware](#1-download-the-firmware-file) first and then the backup:

```sh
esptool write-flash 0 solar-monitor-esp32.bin
esptool write-flash 0x198000 history.bin
```

Don't leave out the first line: a backup from version 0.11.3 or older could overwrite the program that is running.

The file has your energy history, the panels' serial numbers and the PVS's address, but no passwords. It fits every board, whatever its chip. The drawing of your roof is not in it: in its editor, press **Use a file**, then **Download the roof** for a file of that. It leaves out the panels' numbers and where the sections are on the drawing.

**For a spreadsheet**, open these two addresses in a browser. They have everything the board keeps for years, up to the last reading. The second one can take several minutes when there are years of history, and the dashboard waits meanwhile:

- `http://solar-monitor.local/export/hours.csv`: solar, home and grid energy of every hour.
- `http://solar-monitor.local/export/panel-days.csv`: the energy of every panel on every day.

## Before you give the board away

The board holds your Wi-Fi password, the dashboard's username and password, your pge.com login if you gave it one, the PVS's serial number and your history. Anyone who has the board can read them. An SD card has your readings and the panels' serial numbers, so take it out. This deletes everything on the board, and the program too:

```sh
esptool erase-flash
```

## Safety

- The board only reads from the PVS. It can't change anything on it. On the board, the dashboard can change only the drawing of where the panels are on your roof, and install the newest version of this project. The settings take the BOOT button or the USB cable.
- It checks the serial number each time before it sends the PVS's password.
- With the check against PG&E it also reads from pge.com. It sends the login only to PG&E's own website, over a connection whose certificate it checks.
- It asks a public time server (pool.ntp.org) for the time. Nothing about your home is sent.
- Keep it on your home network. Don't open it to the internet: the dashboard has no encryption.

## For developers

- `./esp/esp32/build.sh esp32` makes the firmware file yourself, in `esp/esp32/dist`. It needs only [Docker](https://docs.docker.com/get-docker/), and on Windows the Ubuntu terminal of [WSL](https://learn.microsoft.com/windows/wsl/install). The first time takes several minutes.
- `./esp/esp32/build.sh qemu` runs the firmware in an emulator with a practice PVS, and `./esp/esp32/build.sh update-test` tries the Update button there. `./esp/esp32/build.sh --help` lists the rest.
- [DESIGN.md](DESIGN.md) says how it works and why.
- `make -C esp/esp32/components/solar_core -j test host headers` runs the tests on your computer and builds what the next two need.
- `python3 esp/esp32/tools/contract_test.py` compares every answer with the computer version's, and `compare_energy.py` the energy of many made-up histories.
- `python3 esp/esp32/tools/web_test.py <address>` and `load_test.py <address>` test a running board.
- `practice_pge.py` in the same folder is the pretend PG&E.
- Each release has the licenses of ESP-IDF and the other libraries in the firmware, as `solar-monitor-licenses.txt`.
- The code that reads from PG&E follows the Python package [opower](https://github.com/tronikos/opower), under [its license](components/solar_core/LICENSE-opower.txt).
