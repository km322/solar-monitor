# Settings

Two files in the project folder hold the settings:

- **`.env`** has everything private: the PVS's serial number and address, the dashboard's name and sign-in, your bill details, and the sign-ins for pge.com and Gmail. Git ignores this file, so it stays on your computer. [One command](passwords.md) protects the passwords in it. `.env.example` explains every setting.
- **`config.toml`** has the time zone, the port and how often to read the PVS.

## The Settings screen

Press the gear at the top right of the dashboard to change what is no secret: the PVS's address, the dashboard's name, the Gmail address for alerts and your bill details. **Save and restart** checks the values, changes only those lines in `.env` and restarts Solar Monitor. That takes a few seconds, or up to a minute on Windows.

**Fill in from a bill (PDF)** reads your [bill details](money.md#turn-it-on) from a PG&E bill.

- **Secrets stay in the file.** Passwords, usernames, the PG&E account number and the PVS's serial number, which ends with the PVS's password, can't be seen or changed on the screen. It only says whether each one is set. After you change one in `.env`, press **Save and restart**.
- **Anyone on your home network can use it,** and see your Gmail address and bill details there. To prevent that, turn on the [sign-in](#sign-in).
- **In Docker,** and on Windows without the installed service, the screen only shows the settings.

## Use a changed setting

Changes in the files take effect after a restart. Press **Save and restart** on the Settings screen, or run:

| Where it runs | Restart with |
|---|---|
| Mac, Linux | `python3 -m solar_monitor.service install` |
| Linux with the [PG&E check](pge-check.md) | `.venv/bin/python -m solar_monitor.service install` |
| Windows, in **Terminal (Admin)** | `python -m solar_monitor.service install` |
| Docker, in the `docker` folder | `docker compose restart` |

## Sign-in

Without a sign-in, anyone on your home network can open the dashboard, change the drawing of the roof and the [settings](#the-settings-screen), and install updates. To ask for a username and password, fill in both in `.env`:

```sh
DASHBOARD_USERNAME=
DASHBOARD_PASSWORD=
```

- With only one filled in, the dashboard stays open, and the log says which one is missing.
- Capital letters don't matter in the username, but they do in the password.
- Put the password in single quotes if it starts with `#` or with a quote, contains a space followed by `#`, or starts or ends with a space: `DASHBOARD_PASSWORD='our #1 sun'`.
- Don't use a password that matters elsewhere: it crosses your home network unencrypted, like everything the dashboard shows.

Tick **Stay signed in for a week** to stay signed in on that phone or computer for 7 days. Otherwise you are signed out when you close the browser, or after 12 hours. **Sign out** is at the top right. After 5 wrong tries in a row, that device must wait 15 minutes. Changing the username or password signs everyone out.

## Email alerts

Solar Monitor can send you an email, from your own Gmail address to itself, about two things:

- **An outage:** there has been no reading for an hour. The PVS is unreachable or refuses the login, or this computer can't save the readings.
- **A panel that stopped working:** it reported no power in the last 8 hours of sun, while at least half of the panels did. Nights and dark days don't count, so the email usually comes the next day. It has the panel's number on the Panels screen, its serial number and when it last reported power.

1. Turn on [2-Step Verification](https://myaccount.google.com/security) for your Google account. Work and school accounts often don't allow the next step, so use a personal one.
2. Make an [app password](https://myaccount.google.com/apppasswords). Gmail refuses your normal password here.
3. Fill in both in `.env`. If you updated from an older version, add the two lines yourself:
   ```sh
   GMAIL_ADDRESS=
   GMAIL_APP_PASSWORD=
   ```
4. On the Settings screen, press **Save and restart**, then **Send a test email**. In Docker, run `docker compose restart` first.

What to expect:

- One email for each outage, 60 to 70 minutes after the last reading. The PVS's restart every night is too short for one.
- One email when a panel stops. Panels that stop together share it, and one that comes and goes gets no email each day.
- No email when something works again.
- A computer that is off or asleep can't send anything, and neither can Solar Monitor when it doesn't start. You get the email about 10 minutes after it runs again, with the time it missed. The same goes for an outage of your internet connection.
- If the test email says that Python can't check Gmail's certificate on a Mac, open **Applications**, then the Python folder, and double-click **Install Certificates.command**.

**Know what you store:** whoever has the app password can read your mail and send emails as you. It is only in `.env`, never on the dashboard, and you can [protect it](passwords.md) there. If that worries you, make a separate Gmail account for the alerts. To stop the emails, empty the Gmail address, and delete the app password in your Google account.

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
