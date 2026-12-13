# Play online in an emulator

`emu/sbemu.py` runs a Saturn in Beetle (an emulator) with an emulated NetLink modem, the MiSTer's modem daemon and
this repo's helper. It plays in the same online lobby as real Saturns and MiSTers. The menu is Aether, booted from a
folder that stands in for a Satiator SD card. There is no memory cartridge: the cartridge slot holds the modem.

It needs Python 3.9 or newer with Pillow, and the NetLink Beetle kit: the core, its `beetle-modem` worker and the
daemon's `bridge` folder. The kit is built separately and will come as CI release zips for macOS, Linux and
Windows. On Windows the emulated Satiator is not in the core yet, so this guide works on macOS and Linux for now.

## First run

1. **Get the kit and Pillow.** Unzip the kit anywhere, then run `python3 -m pip install pillow`.
2. **Put your BIOS in a folder.** Use `mpr-17933.bin` (US/EU) and/or `sega_101.bin` (Japan), dumped from your own
   Saturn. Setup checks each file by its MD5.
3. **Make the online discs** from your own disc images with `mkonline.py` ([patch-your-own.md](patch-your-own.md)).
   It writes one folder per game in `online/`.
4. **Make the SD folder.** Get Aether from its releases (https://github.com/likeagfeld/Aether/releases) and copy
   `autoboot.iso` and the `aether/` folder into a new folder. Then add the `online/` folder from step 3, or
   Aether's `AetherOnlineGames/`.
5. **Set up**, from this repo, with your player name (up to 12 of A-Z 0-9 space . ! ? _ -):

   ```sh
   python3 emu/sbemu.py setup --name MYNAME --sd SDFOLDER --bios BIOSFOLDER --worker KIT/beetle-modem --stun
   ```

   Every line must say `ok` (or `WARN`), and the last line `wrote .../sbemu.ini`. A `FAIL` line says what to fix.
   `--stun` shows the address the internet sees. Your router must let UDP reach this computer on the `udp` port
   (default 20012) for players outside your home.
6. **Play.** Run `python3 emu/sbemu.py run`. About 30 seconds later Aether's menu is up. Choose *Aether Online*,
   then *Connect*, then *Go online*.

## Every day

| Command | What it does |
|---|---|
| `sbemu.py run` / `run --fg` | start, in the background or in this window (Ctrl-C stops) |
| `sbemu.py stop` | stop; `stop --force` ends the emulator, lobby helper and console by their recorded pids when nothing answers |
| `sbemu.py status` | running or not, the modem's state; also says when a console was left running without sbemu |
| `sbemu.py page` | the companion page's address: open it on a phone or laptop on your home network |
| `sbemu.py ctl tap A` | press buttons: `tap A`, `tap DOWN DOWN A`, `hold DOWN 9`, `hold A+B+C+START 90` |
| `sbemu.py ctl shot NAME` | a screenshot; prints where it went |

Run the commands from the folder holding `sbemu.ini`, or add `--config PATH`. Logs are in
`sbemu-data/run-<date>/mac/` (`sbhelper.log` for the lobby, `stdout.log` for the emulator). Your name and identity
stay in `sbemu-data/state/` between runs.

The emulated call is modelled on a real modem: 14400 bps with 15 ms each way (`line = 14400,15` in sbemu.ini; `off`
turns it off). Two players on one computer need different `ports = dlink,pad,udp,page,call`.
