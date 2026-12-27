# Settings

Two files in the project folder hold the settings:

- **`.env`** has everything private: the PVS's serial number and address, the dashboard's name and sign-in, your bill details and your pge.com sign-in. Git ignores this file, so it stays on your computer. Every setting is explained above its line.
- **`config.toml`** has the time zone, the port and how often to read the PVS.

## Use a changed setting

Changes take effect after a restart:

| Where it runs | Restart with |
|---|---|
| Mac, Linux | `python3 -m solar_monitor.service install` |
| Linux with the [PG&E check](pge-check.md) | `.venv/bin/python -m solar_monitor.service install` |
| Windows, in **Terminal (Admin)** | `python -m solar_monitor.service install` |
| Docker, in the `docker` folder | `docker compose restart` |

## Sign-in

Without a sign-in, anyone on your home network can open the dashboard, change the drawing of the roof and install updates. To ask for a username and password, fill in both in `.env`:

```sh
DASHBOARD_USERNAME=
DASHBOARD_PASSWORD=
```

- With only one filled in, the dashboard stays open, and the log says which one is missing.
- Capital letters don't matter in the username, but they do in the password.
- Put the password in single quotes if it contains a space followed by `#`, or starts or ends with a space: `DASHBOARD_PASSWORD='our #1 sun'`.
- Don't use a password that matters elsewhere: it crosses your home network unencrypted, like everything the dashboard shows.

Tick **Stay signed in for a week** to stay signed in on that phone or computer for 7 days. Otherwise you are signed out when you close the browser, or after 12 hours. **Sign out** is at the top right. After 5 wrong tries in a row, that device must wait 15 minutes. Changing the username or password signs everyone out.

## The PVS's address

The best way is to reserve an address in your router and put it in `PVS_HOST`. If you can't, leave `PVS_HOST` empty and fill in `PVS_MAC`, the PVS's own hardware address, which finds it faster than a search of the whole network. The connection test prints it.

If you move the PVS from Wi-Fi to an Ethernet cable, its MAC address changes. The log says so, and you update `PVS_MAC`.

## config.toml

| Setting | Meaning |
|---|---|
| `poll_seconds` | Seconds between two readings, from 300 to 600. |
| `timezone` | Empty means this computer's. Otherwise a name such as `America/Los_Angeles`. |
| `host` | `0.0.0.0` lets other devices open the dashboard. `127.0.0.1` allows only this computer. |
| `port` | The number at the end of the dashboard's address. After a change on Windows, `service install` also updates the firewall. On Linux, it prints the command for the firewall if you need one. |

In Docker, the port and the time zone are set [in another place](install-docker.md).

A real environment variable wins over the same setting in `.env`.
