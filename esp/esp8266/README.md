# Solar Monitor on an ESP8266

An ESP8266 is an older and much smaller board than an [ESP32](../esp32/README.md), for example the NodeMCU with an ESP-12E. It can't hold the whole Solar Monitor, but it can do a small part of it alone, with no other computer on:

- the solar, home and grid power, read from the SunPower PVS every minute
- a chart of today's solar and home power

**This is new.** It was tested with a simulated board, against a practice PVS and a real PVS6, but not yet on a real board.

It has no history, panels, dollars or alerts. The board keeps the readings in memory, so the chart starts again when the board loses power. For more, run Solar Monitor on [a computer or an ESP32](../../README.md#install-it).

## What you need

- **An ESP8266 board with 2 or 4 MB of flash.** Every board with an ESP-12E has 4 MB.
- **A USB cable** that carries data, and a USB charger. Many cables that came with small gadgets only charge.
- **A SunPower PVS6** on firmware build 61840 or newer, and its serial number (on its label, or in the SunPower app).
- **Wi-Fi with 2.4 GHz** where the board will be. The PVS must be on the same network, not on a guest network. To change that, stand near it and open **Profile > Wi-Fi Settings** in the SunStrong Connect app.
- **The PVS's address.** Look it up in your router's list of devices and reserve it there (a DHCP or IP reservation), so that it never changes.
- **A computer** with [Python 3.10 or newer](https://www.python.org/downloads/), only to set up the board.

## 1. Get the files

Download the [newest version](https://github.com/km322/solar-monitor/archive/refs/heads/main.zip) and unpack it (on Windows, right-click it and choose **Extract All**). Open the **Terminal** app, or **PowerShell** on Windows, type `cd` and a space, drag the folder `esp/esp8266` into the window and press Enter.

Then install the two tools that talk to the board. On Linux, first run `sudo apt install python3-venv` and `sudo usermod -aG dialout $USER`, and log out and in again. On a Mac or Linux:

```sh
python3 -m venv ~/esptool
source ~/esptool/bin/activate
pip install esptool mpremote
```

On Windows, in PowerShell:

```powershell
python -m venv $HOME\esptool
& $HOME\esptool\Scripts\Activate.ps1
pip install esptool mpremote
```

If PowerShell refuses to run the second line, enter `Set-ExecutionPolicy -Scope Process Bypass` first.

In every new terminal, go to this folder and run the second line again first.

## 2. Put MicroPython on the board

This deletes everything on the board. If it already has MicroPython 1.29 or newer, go on with [step 3](#3-fill-in-your-settings).

1. Download [MicroPython 1.29.0 for the ESP8266](https://micropython.org/resources/firmware/ESP8266_GENERIC-20260824-v1.29.0.bin) into the same folder.
2. Connect the board to the computer and run:
   ```sh
   esptool erase-flash
   esptool --baud 460800 write-flash --flash-size detect 0 ESP8266_GENERIC-20260824-v1.29.0.bin
   ```

If no board is found, try another USB cable first. The board may also need the driver of its USB chip, usually [CP210x](https://www.silabs.com/developer-tools/usb-to-uart-bridge-vcp-drivers) or [CH340](https://www.wch-ic.com/downloads/CH341SER_EXE.html). If writing fails, try it without `--baud 460800`. If writing works but `mpremote` can't talk to the board in step 4, write it again with `--flash-mode dout` after `write-flash`.

## 3. Fill in your settings

Open `settings.py` in a text editor and write your values between the quotes: the name and password of your Wi-Fi, and the PVS's address and serial number. If a value contains `\` or `"`, write `\\` or `\"` instead. Save the file.

## 4. Copy the files to the board

```sh
mpremote cp main.py index.html settings.py :
mpremote
```

The second command shows what the board prints. Press **Ctrl+C** and then **Ctrl+D** to start the program. It prints the dashboard's address:

```
Joining MyWiFi
The dashboard is at http://192.168.1.77
```

Open that address on a phone or computer in the same Wi-Fi. The first numbers can take a minute. **Ctrl+]** ends `mpremote`; the board goes on by itself.

Now plug the board into the charger. It starts alone each time it gets power. Reserve its address in your router too (it is called "solar-monitor" there), so that the address stays the same.

## If something doesn't work

Connect the board to the computer again, run `mpremote` and press **Ctrl+C** and **Ctrl+D** as in step 4.

| The board prints | What to do |
|---|---|
| `SyntaxError` and `settings.py` | A value in `settings.py` has lost a quote or has one too many. The line's number is printed. |
| Only `Joining ...` | Check the Wi-Fi's name and password in `settings.py`. The Wi-Fi must have 2.4 GHz. |
| `No reading: OSError(103,)`, `(104,)`, `(110,)`, `(113,)` or `(-40,)` | The PVS is not at this address. Look it up in your router again. |
| `... has another serial number` | Check `PVS_ADDRESS` and `PVS_SERIAL`. |
| `the PVS answered with status ...` | Check `PVS_ADDRESS`. 403 usually means that the PVS's firmware is too old. If another status stays, switch the PVS's breaker off for 30 seconds, then back on. |
| `A browser got no answer: ...` | Nothing: browsers open connections that they don't use. |

After each change to `settings.py`, do step 4 again. While the board asks the PVS, the page waits for a few seconds.

## Update

Download the new version, open a terminal in its `esp/esp8266` folder and run `mpremote cp main.py index.html :`. Your settings stay on the board. Then unplug the board and plug it in again.

## Safety

- The board only reads from the PVS. It sends the PVS's password only to the device whose serial number matches yours.
- Everyone on your home network can see the dashboard. Don't open it to the internet: it has no sign-in and no encryption.
- Your Wi-Fi password and the PVS's serial number are in `settings.py`, on the board and on your computer. Don't share the file. Before you give the board away, run `esptool erase-flash`.

## For developers

The tests run `main.py` in a MicroPython with the ESP8266's TLS library and 32 of its 38 KB of memory, against the practice PVS:

```sh
docker build -t solar-esp8266 esp/esp8266/tests
docker run --rm -v "$PWD:/repo:ro" solar-esp8266
```
