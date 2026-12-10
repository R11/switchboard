# Setting up the helper on your own DreamPi

The helper (`helper/sbhelper.py`) runs on the DreamPi next to DreamPi itself. The installer adds it as a service
and routes dial code 7926 to it. DreamPi itself keeps working as before for every other game.

## 1. What it works on

| Part | Tested | Expected to work |
|---|---|---|
| DreamPi | DreamPi 2.1 (github.com/Kazade/dreampi, released 2026-09-11) | other DreamPi versions that run `dreampi.py` from `/home/pi/dreampi/`, have `netlink.py` there, and start through `ExecStart=/usr/local/bin/dreampi --no-daemon` |
| NetLink tunnel | `netlink.py` 202610071802 (eaudunord/Netlink, `tunnel/netlink.py`) | later versions that keep `Netlink.modem_answer` and the `[server:N]` config sections |
| `dreampi.py` | Python 2.7.16, which is what DreamPi runs it with | Python 3 too; `dreampi_answer.py` is written for 2.7 and 3 |
| `sbhelper.py` | Python 3.7 (the suites in Docker, `helper/tests/py37.sh`) and 3.9 / 3.11 | any Python 3.5 or newer; the installer refuses anything older |

These versions come from the logs and tests recorded for this repo. They were not read off a live DreamPi for
this page, so check your own with:

```sh
python --version; python3 --version; head -3 /etc/os-release
grep -m1 -i version /home/pi/dreampi/netlink.py
systemctl show -p FragmentPath dreampi; grep ExecStart "$(systemctl show -p FragmentPath --value dreampi)"
```

## 2. Before you start

You need:

- a DreamPi that already works for Saturn NetLink games (a stock NetLink game can dial out through it);
- its address on your network: your router's device list, or `ping dreampi.local` if your network resolves
  `.local` names (not verified for every DreamPi image);
- its login: user `pi`, with the password your DreamPi was set up with. Raspberry Pi images historically
  defaulted to `raspberry`; we have not checked the DreamPi 2.1 image's default;
- SSH turned on. If `ssh pi@<address>` is refused, turn it on the standard Raspberry Pi way: power off, put the
  SD card in a PC, create an empty file named `ssh` in its boot partition, and boot again. This is not verified
  on the DreamPi image.

`/boot/noautoupdates.txt` must not exist. With it, netlink.py skips its config file and 7926 goes nowhere. The
installer checks for it and stops.

## 3. Install

### From Linux, macOS or WSL

```sh
helper/install-dreampi.sh pi@192.168.1.50          # your DreamPi's address
```

### From Windows

The easiest route is WSL ([windows.md](windows.md)): run the command above in the Ubuntu terminal.

Without WSL, use the OpenSSH client built into Windows 10/11 from PowerShell, in the repository folder. The
installer runs on the DreamPi, so only `scp` and `ssh` are needed here:

```powershell
scp helper\install-dreampi.sh helper\sbhelper.py helper\dreampi_answer.py pi@192.168.1.50:/tmp/
ssh -t pi@192.168.1.50 "sudo bash /tmp/install-dreampi.sh"
```

The three files must sit in the same folder on the Pi. `install-dreampi.sh` must have LF line endings, which
`.gitattributes` gives it in any clone.

Either way, type the password when asked. The last line must be `sbhelper-install: installed`. Run the installer
again at any time: it changes only what differs, and restarts DreamPi only when it is idle.

## 4. What it changes, and how to check each part

| Change | Check |
|---|---|
| `/home/pi/sbhelper/sbhelper.py` and `dreampi_answer.py` | `ls -l /home/pi/sbhelper/` |
| systemd service `sbhelper`: starts at boot, restarts if it stops, listens on 127.0.0.1:20011 for the call | `systemctl status sbhelper` shows `active (running)` |
| `[server:7926]` added to `netlink_config.ini` (`/boot/netlink_config.ini` if that exists, else `/home/pi/dreampi/`): name `Switchboard helper`, host 127.0.0.1, port 20011, handler `transparent` | `grep -A4 'server:7926' /home/pi/dreampi/netlink_config.ini` |
| `/etc/systemd/system/dreampi.service.d/sbhelper-answer.conf`: DreamPi now starts through `dreampi_answer.py`, so a 7926 answer that does not connect frees the line within 25 s instead of 60, and a 7926 answer is V.32bis (`AT+MS=V32B` before `ATA`; other numbers are untouched) | `systemctl cat dreampi` lists the drop-in; `ps -ef \| grep dreampi_answer` |
| backups of anything it replaces, named `<file>.bak-YYYYMMDD-HHMMSS` | `ls /home/pi/dreampi/*.bak-* /home/pi/sbhelper/*.bak-*` |

The installer adds the drop-in only over DreamPi's stock start line. If yours differs, it prints a warning, adds
no drop-in, and DreamPi keeps its 60 s answer. A `[server:7926]` that points somewhere else is left alone, and
the installer exits with an error.

A 7926 answer sends `AT+MS=V32B` and waits up to 1 s for its reply before `ATA`. At the NetLink's 14,400 this
measured about 15 ms less round trip than the modem's default V.34. If the modem answers `ERROR` or nothing, the
answer goes ahead anyway. To change it, set `SB_ANSWER_MS` in a drop-in of your own, which the installer never
rewrites: empty sends nothing (the modem's own default), any other value is the `+MS` argument (for example `V34`).

```sh
sudo sh -c 'printf "[Service]\nEnvironment=SB_ANSWER_MS=\n" > /etc/systemd/system/dreampi.service.d/sbhelper-ms.conf'
sudo systemctl daemon-reload && sudo systemctl restart dreampi      # between calls
```

Log lines that show it working:

- `journalctl -u sbhelper -n 50`:
  - `version N listening on 127.0.0.1:20011 ... links on UDP 20011`;
  - `STUN: link port 20011 is <public address>:<port> outside` (it found its internet address);
  - `companion page on http://<pi>:7926/`.
- `journalctl -u dreampi -n 100` after a Saturn dials 7926: `AT+MS=V32B: OK`, `ATA`, then `ATA: CONNECT... after N s` (the modem's own CONNECT line). A failed
  answer shows `ATA: NO CARRIER after ...` or `ATA: no CONNECT in 25 s; listening again`.
- In a browser on your home network, `http://<pi address>:7926/` shows the lobby, the rooms and your room. It
  listens only on private addresses, never on the internet side. Its look can come from a theme file the installer
  copies to `/home/pi/sbhelper/themes/` (`aether.json` for Aether's menu; notes/design.md, *The browser companion*).

## 5. DreamPi's auto-updater

- DreamPi's updater replaces `netlink.py` whenever upstream publishes a newer version. The helper never edits
  `netlink.py`: `dreampi_answer.py` patches its answer in memory each time DreamPi starts, and only for 7926.
- The updater does not touch the systemd drop-in or `/home/pi/sbhelper/`.
- When netlink.py merges upstream's config, it keeps local-only `[server:...]` sections, so `[server:7926]`
  survives. We read that in netlink.py 202610071802; a later version could change it.
- If a future netlink.py drops `Netlink.modem_answer`, `dreampi_answer.py` logs
  `sbhelper: netlink has no Netlink.modem_answer ...` and changes nothing. Calls still work, with the old 60 s
  answer.
- Running the installer again after any DreamPi update is safe.

## 6. Network

| What | Direction | Port |
|---|---|---|
| matchmaker: `https://saturn.dreampipe.net/match_service.php` (the NetLink community server, lobby room -1) | out | TCP 443 |
| STUN: `stun.l.google.com` | out | UDP 19302 |
| links to other players' helpers, direct helper to helper | out and in | UDP 20011 on the Pi |
| LAN discovery of helpers in your own home | LAN broadcast | UDP 20011-20019 |
| companion page | home network only | TCP 7926 |

The helpers find each other through the matchmaker, learn their public addresses through STUN, and then open
direct UDP links. There is no relay server in between. Each helper sends to the other one first, which opens a
path through most home routers, and a keepalive every second holds it open. Two players behind one router find
each other on the LAN.

- **Port forwarding / UPnP**: the helper does not use UPnP and does not need a forward on common home routers.
  Not tested: which routers need one. If links to some players never come up, forward UDP 20011 to the DreamPi.
  Whether that helps behind a router that changes ports is also unverified.
- **CGNAT** (your router's WAN address is 100.64.x.x-100.127.x.x, or differs from what whatismyip shows): the
  UDP links may fail, especially to another player who is also behind CGNAT or a strict NAT. There is no relay
  fallback. Ask your ISP for a public IPv4 address. This is unverified on a CGNAT line.

## 7. Uninstall

```sh
helper/uninstall-dreampi.sh pi@192.168.1.50            # add --purge to delete the player name and known players
```

From Windows without WSL, copy `install-dreampi.sh` to the Pi as above and run
`ssh -t pi@192.168.1.50 "sudo bash /tmp/install-dreampi.sh --uninstall"`. This removes:

- the service;
- the drop-in, after which DreamPi starts as stock again;
- the `[server:7926]` section, after backing up the file.

It restarts DreamPi only when it is idle.

## 8. Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| The call connects at 2400 bps, with lag near a second (LINK TEST shows `CONNECT 2400`) | the modem is fresh from power-on and was not reset before the dial | every switchboard dial now sends `AT`, `ATZ` first; rebuild old discs with a current `mkonline.py`, and a third-party menu must do the same |
| A room switch: the new disc's call never connects, and the room is gone after 2 minutes | DreamPi's own answer waits 60 s and ignores NO CARRIER, so the Saturn's redial is lost | install the current helper: the drop-in frees the line in 25 s, and a loading Saturn keeps its seat for 4 minutes |
| `No helper answered on 7926` | `sbhelper` not running; no `[server:7926]`; `/boot/noautoupdates.txt` present; or DreamPi still in a previous answer | check section 4; wait 30 s and call again (the panel offers it); `journalctl -u dreampi` shows the answer |
| The call drops when the Satiator boots a disc | expected: a real NetLink's call does not survive a disc boot. The helper hangs up its side at once and the disc calls back in | nothing, unless the disc then fails to connect (row 2) |
| `dreampi has a call up: NOT restarting it` from the installer | a call was up | hang up and run the installer again, or reboot the DreamPi |
| `[server:7926] ... points elsewhere` | someone else's entry uses 7926 | remove or rename that section by hand, then run the installer again |

## 9. Lab answer wrapper (#20)

For the #20 measurement session only; a normal install never uses it. `helper/dreampi_lab.py` runs DreamPi's own
`dreampi.py` unchanged, with `dreampi_answer.py`'s answer, and adds two wraps in memory:

- before `ATA` on a switchboard code (`SB_ANSWER_CODES`, default 7926), it sends the current setup's commands to
  the modem one at a time and records each reply;
- after that call, before DreamPi's own `reset()`, it reads the modem's stats and sends `ATZ`. DreamPi resets the
  modem itself as well: `reset()` calls `start_dial_tone()`, which runs `Modem.reset()` (`ATZ0`, `AT&F0`,
  `ATE0W2`), and `stop_dial_tone()` resets it before every answer, unless DreamPi runs with
  `--disable-dial-tone`. So the wrapper's `ATZ` is a second, harmless restore.

While a control file is live, its setup replaces the `AT+MS=V32B` above, so every setup starts from the modem's
own default; without one, the answer is the normal one, `AT+MS=V32B` included.

It edits no DreamPi file (`netlink.py`, `dreampi.py`, `netlink_config.ini`, service files) and never sends `AT&W`.
If `netlink.Netlink` lacks `modem_answer()` or `reset()`, or either takes more than `self`, it prints `lab: ...` and
exits 3 before DreamPi starts. `helper/tests/py27_dreampi.sh NETLINK_PY` checks that against your netlink.py.

The lab helper writes the control file `/run/sb-lab/ctl.json`. The wrapper reads it only if root or the lab user
(`SB_LAB_UID`, set by `dreampi_lab.sh` from `SB_LAB_USER`, default `pi`) owns it and it is not group or world
writable. A control file asking for `AT&W` in any command (any case) is refused whole:

```json
{"setup": "ec_off", "answer_at": ["AT\N0", "AT%C0"], "stats_at": ["AT&V1"], "deadline": 1796400000}
```

With no control file, or once `deadline` (Unix time) has passed, the answer is the plain one. Every command and
reply goes to `/run/sb-lab/out.jsonl`, one JSON object per line (`ev` is `answer_at`, `stats` or `restore`).

To run it, copy `helper/dreampi_lab.py` next to `dreampi_answer.py` in `/home/pi/sbhelper/`, and
`helper/lab/dreampi_lab.sh` to `/home/pi/sbhelper/lab/`. It needs systemd 236 or newer (`systemctl --version`;
Raspbian buster has 241). Then, on the Pi:

```sh
sudo sh /home/pi/sbhelper/lab/dreampi_lab.sh start 3600    # at most an hour; the default is 7200 s
sudo sh /home/pi/sbhelper/lab/dreampi_lab.sh status
sudo sh /home/pi/sbhelper/lab/dreampi_lab.sh stop
```

`start` refuses while `sb-lab-dreampi` is already active (never two DreamPis on one modem). It creates
`/run/sb-lab` (mode 0700, owned by the lab user), passes `dreampi.service`'s own `SB_DREAMPI` and `SB_ANSWER_CODES`
through, then stops `dreampi.service` and runs the wrapper as the transient unit `sb-lab-dreampi`. That unit has
`RuntimeMaxSec` set to the limit, and `ExecStopPost=/bin/systemctl start dreampi.service`. So `dreampi.service`
comes back however the run ends: `stop`, the time limit, or a crash. If the unit does not start at all, the script
starts `dreampi.service` again itself.
