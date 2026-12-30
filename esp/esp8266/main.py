"""A small dashboard for a SunPower PVS6, on an ESP8266 with MicroPython.

Every minute the board reads the power of now from the PVS, and it keeps the last 24 hours in memory. A
browser gets ``index.html`` and all readings as they are in memory, and does the rest: the board has only
38 KB for everything, and a secure connection to the PVS takes a good part of that.
"""

import binascii
import gc
import json
import socket
import ssl
import struct
import time

import machine
import network
from settings import PVS_ADDRESS, PVS_SERIAL, WIFI_NAME, WIFI_PASSWORD

SECONDS_BETWEEN_READINGS = 60
READINGS_PER_LOGIN = 4
PVS_TIMEOUT_SECONDS = 15
BROWSER_TIMEOUT_SECONDS = 3
PASSWORD_LENGTH = 5
SERIAL_NAME = "/sys/info/serialnum"
LIVE_PREFIX = "/sys/livedata/"

READING = "<Ifff"
READING_BYTES = 16
SECONDS_PER_PLACE = 300
PLACES = 288
readings = bytearray(PLACES * READING_BYTES)


def join_wifi():
    """Join the home's Wi-Fi, and turn off the board's own, whose password everybody can look up."""
    network.WLAN(network.AP_IF).active(False)
    network.hostname("solar-monitor")
    wifi = network.WLAN(network.STA_IF)
    wifi.active(True)
    wifi.connect(WIFI_NAME, WIFI_PASSWORD)
    print("Joining", WIFI_NAME)
    while not wifi.isconnected():
        time.sleep(1)
    print("The dashboard is at http://" + wifi.ifconfig()[0])


def ask_pvs(path, header=""):
    """The JSON that the PVS answers. HTTP/1.0, so that it comes in one piece."""
    gc.collect()
    connection = socket.socket()
    try:
        connection.settimeout(PVS_TIMEOUT_SECONDS)
        connection.connect(socket.getaddrinfo(PVS_ADDRESS, 443)[0][-1])
        tls = ssl.wrap_socket(connection)
        tls.write(f"GET {path} HTTP/1.0\r\nHost: {PVS_ADDRESS}\r\n{header}\r\n")
        status = tls.readline().split()[1]
        while tls.readline().strip():
            pass
        if status != b"200":
            raise OSError("the PVS answered with status " + status.decode())
        return json.load(tls)
    finally:
        connection.close()


def log_in():
    """A new session, good for five minutes. The password goes only to the device with your serial number."""
    serial = PVS_SERIAL.strip().upper()
    reported = ask_pvs(f"/vars?name={SERIAL_NAME}&fmt=obj")[SERIAL_NAME].strip()
    if len(serial) < PASSWORD_LENGTH or not reported.endswith(serial):
        raise OSError("the device at " + PVS_ADDRESS + " has another serial number")
    login = binascii.b2a_base64("ssm_owner:" + serial[-PASSWORD_LENGTH:]).decode().strip()
    return ask_pvs("/auth?login", f"Authorization: basic {login}\r\n")["session"]


def read_live(session):
    """Put the solar, home and grid power (kW) into the place that these 5 minutes of the day have."""
    values = ask_pvs(f"/vars?match={LIVE_PREFIX}&fmt=obj", f"Cookie: session={session}\r\n")
    moment = int(values[LIVE_PREFIX + "time"][:10])
    power = [float(values.get(LIVE_PREFIX + name, "nan")) for name in ("pv_p", "site_load_p", "net_p")]
    place = moment // SECONDS_PER_PLACE % PLACES
    struct.pack_into(READING, readings, place * READING_BYTES, moment, *power)


def answer(browser):
    """Send the page or the readings. The whole request is read first, or closing would lose the answer."""
    path = browser.readline().split()[1]
    while browser.readline().strip():
        pass
    if path == b"/":
        browser.write("HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n")
        with open("index.html", "rb") as page:
            while part := page.read(512):
                browser.write(part)
    elif path == b"/readings":
        browser.write(f"HTTP/1.0 200 OK\r\nContent-Length: {len(readings)}\r\n\r\n")
        browser.write(readings)
    else:
        browser.write("HTTP/1.0 404 Not Found\r\n\r\n")


def serve(listener, seconds):
    """Answer browsers for some time, one after the other."""
    end = time.ticks_add(time.ticks_ms(), seconds * 1000)
    while (left := time.ticks_diff(end, time.ticks_ms())) > 0:
        listener.settimeout(left / 1000)
        try:
            browser = listener.accept()[0]
        except OSError:
            continue
        try:
            browser.settimeout(BROWSER_TIMEOUT_SECONDS)
            answer(browser)
        except Exception as error:
            print("A browser got no answer:", repr(error))
        finally:
            browser.close()


def main():
    machine.freq(160_000_000)
    join_wifi()
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(socket.getaddrinfo("0.0.0.0", 80)[0][-1])
    listener.listen(4)
    readings_left = 0
    while True:
        try:
            if not readings_left:
                session = log_in()
                readings_left = READINGS_PER_LOGIN
            read_live(session)
            readings_left -= 1
        except Exception as error:
            readings_left = 0
            print("No reading:", repr(error))
        serve(listener, SECONDS_BETWEEN_READINGS)


main()
