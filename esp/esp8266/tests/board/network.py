"""The board's ``network`` module, as far as ``main.py`` needs it: Wi-Fi that connects at once."""

AP_IF = STA_IF = 0


def hostname(name):
    pass


class WLAN:
    def __init__(self, interface):
        pass

    def active(self, on):
        pass

    def connect(self, name, password):
        pass

    def isconnected(self):
        return True

    def ifconfig(self):
        return ("127.0.0.1",)
