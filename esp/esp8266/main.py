"""Print a SunPower PVS6's live numbers every minute, on an ESP8266 with MicroPython.

Fill in the four settings and copy this file to the board as ``main.py``. It only reads from the PVS. The
names are the PVS's own: ``pv`` is solar, ``site_load`` the home and ``net`` the grid, which is negative while
power goes out. ``_p`` is the power now in kW, and ``_en`` the energy since the PVS was installed in kWh.
"""

import binascii
import gc
import json
import socket
import ssl
import time

import network

WIFI_NAME = ""
WIFI_PASSWORD = ""
PVS_ADDRESS = "192.168.1.50"
PVS_SERIAL = ""

SECONDS_BETWEEN_READINGS = 60
TIMEOUT_SECONDS = 15
SERIAL_NAME = "/sys/info/serialnum"
LIVE_PREFIX = "/sys/livedata/"


def join_wifi():
    print("Joining", WIFI_NAME)
    wifi = network.WLAN(network.STA_IF)
    wifi.active(True)
    wifi.connect(WIFI_NAME, WIFI_PASSWORD)
    while not wifi.isconnected():
        time.sleep(1)


def get(path, header=""):
    """The JSON that the PVS answers. HTTP/1.0, so that it comes in one piece."""
    gc.collect()
    connection = socket.socket()
    try:
        connection.settimeout(TIMEOUT_SECONDS)
        connection.connect(socket.getaddrinfo(PVS_ADDRESS, 443)[0][-1])
        tls = ssl.wrap_socket(connection)
        tls.write(f"GET {path} HTTP/1.0\r\nHost: {PVS_ADDRESS}\r\n{header}\r\n".encode())
        status = tls.readline().split()[1]
        while tls.readline().strip():
            pass
        if status != b"200":
            raise OSError("the PVS answered with status " + status.decode())
        return json.loads(tls.read())
    finally:
        connection.close()


def log_in():
    """A new session. The password is sent only to the device with the right serial number."""
    if get(f"/vars?name={SERIAL_NAME}&fmt=obj")[SERIAL_NAME].strip() != PVS_SERIAL:
        raise OSError("another device answers at " + PVS_ADDRESS)
    login = binascii.b2a_base64("ssm_owner:" + PVS_SERIAL[-5:]).decode().strip()
    return get("/auth?login", f"Authorization: basic {login}\r\n")["session"]


def read_live():
    """Every live value by its name, as the PVS sends it."""
    values = get(f"/vars?match={LIVE_PREFIX}&fmt=obj", f"Cookie: session={log_in()}\r\n")
    return {name[len(LIVE_PREFIX) :]: value for name, value in values.items()}


join_wifi()
while True:
    try:
        print(read_live())
    except Exception as error:
        print("No reading:", repr(error))
    time.sleep(SECONDS_BETWEEN_READINGS)
