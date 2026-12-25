# Install with Docker

Choose this if you already use Docker on a Linux computer that stays on, such as a home server. You need a SunPower PVS6, `git`, and [Docker Engine with the Compose plugin](https://docs.docker.com/engine/install/). You don't need Python.

On a [Mac](install-mac.md) or [Windows PC](install-windows.md), follow that guide instead, because a container there can't look for the PVS by itself. On a 32-bit Raspberry Pi OS, which new Docker versions don't support, follow the [Raspberry Pi guide](install-linux.md).

## 1. Put the PVS on your main Wi-Fi

The PVS and the computer must be on the same network. A guest network doesn't work: most routers keep its devices apart from all others.

1. In the SunStrong Connect app, stand near the PVS, open **Profile > Wi-Fi Settings** and choose your main network. The PVS can take 15 minutes to connect.
   If it can't find your network, turn on your router's 2.4 GHz option (sometimes called "legacy devices") for the time being. The PVS can't use 5 GHz.
2. Best, but you can skip it: in your router's app, reserve the PVS's address (a DHCP or IP reservation), so that it never changes, and write it down. Without it, Solar Monitor looks for the PVS by itself.

## 2. Get the code and fill in your settings

Your settings live in a file named `.env`, which only you can read. Get the code (skip `git clone` if you have it from the demo), make the file and open it:

```sh
git clone https://github.com/km322/solar-monitor.git
cd solar-monitor
cp .env.example .env
chmod 600 .env
nano .env
```

Fill in these lines. Then press **Ctrl+O** and **Enter** to save, and **Ctrl+X** to close.

- `PVS_SERIAL`: the serial number on the PVS's label, or just its last 5 characters.
- `PVS_HOST`: the address you reserved, for example `192.168.1.50`. Leave it empty if you skipped that.
- `SOLAR_SITE_NAME`: the name to show on the dashboard.
- `TZ`: your time zone, for example `TZ=America/Los_Angeles`. Remove the `#` before it.

The rest is optional.

## 3. Start it

```sh
cd docker
cp compose.host.yaml compose.override.yaml
docker compose up -d --build
```

The second command lets the container use this computer's network, so that it can look for the PVS when its address changes. The container starts again by itself after a crash, and with the computer as long as Docker does.

Run every `docker compose` command in this `docker` folder. In the folder above it, Compose would read your `.env` as its own settings, and a `$` or a quote in a password could confuse it.

If this computer has a firewall, open the dashboard's port in it, for example with `sudo ufw allow 8080/tcp`.

## 4. Test the connection

Do this in daylight, because the panels stop reporting at night:

```sh
docker compose exec solar python -m solar_monitor.check
```

It prints the live numbers and every panel, and ends with `RESULT: connection test passed`. If something is wrong, it says what to try.

## 5. Open the dashboard

This prints the dashboard's addresses:

```sh
docker compose logs | grep "dashboard: http"
```

Open one of them on any phone, tablet or computer on the home Wi-Fi. If the one that ends in `.local:8080` doesn't work, install Avahi on this computer, which makes the name known: `sudo apt install avahi-daemon`.

On an iPhone or iPad, tap **Share > Add to Home Screen** to open it like an app.

## Everyday commands

| To | Run |
|---|---|
| Read the log | `docker compose logs -f` |
| See whether it is running | `docker compose ps` |
| Use a changed `.env` or `config.toml` | `docker compose restart` |
| Stop and remove it, but keep the data | `docker compose down` (with `-v` it **deletes the data** too) |

**Another port than 8080:** put a line such as `SOLAR_PORT=8081` in a new file `docker/.env`, then run `docker compose up -d`. The port in `config.toml` does nothing in Docker.

**Without `compose.override.yaml`**, the container has a network of its own. Then `PVS_HOST` must be filled in. Also set `SOLAR_HOSTNAME` in `.env` to this computer's name, which the container can't see.

## Next

- [Show the panels on your roof](roof.md)
- [Turn on a sign-in](settings.md#sign-in) and other settings
- [Turn on the money estimates](money.md)
- [Check the readings against PG&E's meter](pge-check.md)
- [Update, back up and fix problems](maintenance.md)
