# Protect your passwords

You type your sign-ins for the dashboard and pge.com, and Gmail's app password, into `.env`. Nobody can read that file over your network, but they are in it as plain text: whoever gets a copy of the file, for example from a backup, can read them. One command changes that.

## Protect them with one command

**Not with Docker:** the container can't read protected passwords, also when you run the command outside it. The features would be off, and nobody could sign in.

This needs Solar Monitor 0.11.2 or newer. Fill in `.env` first. Then run this in the project folder:

| Where it runs | Command |
|---|---|
| Mac, Linux, Raspberry Pi | `python3 -m solar_monitor.passwords` |
| Windows | `python -m solar_monitor.passwords` |

If Solar Monitor is already running, [restart it](settings.md#use-a-changed-setting) after that.

`.env` then has a text such as `PGE_PASSWORD=protected:…` for each of them. PG&E's sign-in token in the `data` folder is protected too, from the next time Solar Monitor uses it.

- **To turn a feature off,** empty its lines. On a Mac, its "Solar Monitor" entry stays in the **Keychain Access** app until you delete it there.
- **Old copies stay as they were.** Delete the copies of `.env` that you made before.

## Change a password

1. Open `.env` in the project folder, with `nano .env` on a Mac or Linux, or `notepad .env` on Windows.
2. Replace everything after the `=` with the new password, for example `PGE_PASSWORD=myNewPassword`. Put it in single quotes if it starts with `#` or with a quote, contains a space followed by `#`, or starts or ends with a space. Save the file.
3. [Run the command](#protect-them-with-one-command) again. It protects the new password and leaves the others as they are.
4. [Restart Solar Monitor](settings.md#use-a-changed-setting).

## Where they are then

| System | Kept by | Who can still read them |
|---|---|---|
| Mac | Your Keychain, under "Solar Monitor" | Programs that run as you while you are logged in |
| Windows | Windows's own encryption (DPAPI), with a key of this PC | Programs on this PC that can open `.env`: in your user folder, that means yours and an administrator's |
| Linux, Raspberry Pi | `systemd-creds`, with a key of this computer that only its administrator can read | Programs that run as you, and the administrator |
| Docker | Not possible: leave them in `.env` as they are | Your user, and whoever controls Docker |
| [ESP32](../esp/esp32/README.md#before-you-give-the-board-away) | Not possible. It also has your pge.com password if you turned on the [check against PG&E](../esp/esp32/README.md#check-against-pge) | Whoever holds the board |
| [ESP8266](../esp/esp8266/README.md#safety) | Not possible. `settings.py` has only your Wi-Fi password and the PVS's serial number | Whoever holds the board, and whoever can open the file on your computer |

**Linux needs systemd 256 or newer.** Debian 13, Raspberry Pi OS (Trixie), Ubuntu 26.04 and Fedora have it. Older ones, such as Debian 12, Raspberry Pi OS (Bookworm) and Ubuntu 24.04, don't. The command says so and changes nothing. `chmod 600 .env` then keeps other users of the computer out.

## See them in a Mac's Keychain

Open the **Keychain Access** app (not Passwords, which doesn't show them), choose the **login** keychain and search for `Solar Monitor`. The **Account** of each entry starts with the name of its line in `.env`. Or list them in Terminal, which shows no passwords:

```sh
security dump-keychain | grep -A 3 '="Solar Monitor"' | grep acct
```

- **Show password** shows a text that is not your password: it is encoded (base64), so that unusual characters survive.
- Don't change or delete an entry that is in use, or Solar Monitor can't read it. Change the password in `.env` instead.
- Other users of the Mac can't read the entries. Another app that asks the Keychain for one should make macOS ask you first. But a program that runs as you can get them without that, through the `security` tool that Solar Monitor uses too.

## What it doesn't do

- **It doesn't stop a harmful program that runs as you.** Solar Monitor starts without asking you for a password, so another program of yours can get them the same way.
- **It doesn't replace disk encryption.** Whoever steals a Raspberry Pi's memory card, or a PC with an unencrypted disk, has the key along with the file. Turn on FileVault on a Mac, or BitLocker on Windows (**Device encryption** on Windows Home).
- **The PVS's serial number, the Gmail address and the PG&E account number stay as they are.** The end of the serial number is the PVS's password, but it is also printed on the PVS, and no reading works without it.

The surest way is to store less: without the PG&E sign-in, only the [check against PG&E](pge-check.md) is missing.

## When it can't read them

They can only be read on the computer where you ran the command. Type them into `.env` again and run it again after you:

- move to another computer or install the system again
- get a new Keychain, which can happen when a Mac's password is reset
- update the BIOS or Secure Boot of a Linux PC, which its software updates can do too (only with systemd 256 to 258, as in Debian 13)

Until then Solar Monitor goes on reading your panels, but the emails and the PG&E check are off. If it is the dashboard's sign-in, nobody can sign in, so that the dashboard doesn't open to everyone. Restart with the [command](settings.md#use-a-changed-setting) then, because the Settings screen needs the sign-in. The log says which ones it can't read.

Google shows an app password only once, so [make a new one](settings.md#email-alerts). Before you go back to a version older than 0.11.2, type them in again too: it can't read protected ones and doesn't say so.

Over SSH on a Mac, the command can't read them either, because the Keychain is locked there. Solar Monitor itself still can.
