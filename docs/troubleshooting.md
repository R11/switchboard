# Troubleshooting

Logs first. On a DreamPi: `journalctl -u sbhelper -n 300` and `journalctl -u dreampi -n 300`. On any helper,
open its page at `http://<DreamPi or MiSTer address>:7926/`. Note the time of the problem to the minute.

## The call comes up slow, or at 2400 bps (real Saturn)

On real hardware, a first dial with the modem fresh from power-on connected at CONNECT 2400, with a 0.86 s
round trip. Redials that sent `ATZ` first got CONNECT 14400 and about 0.1 s. Every dial of 7926 now sends `AT`
then `ATZ` first (`nlc_modem_reset`, in `nlc.c`). A third-party menu must do the same before each dial (see
[integrating-a-menu.md](integrating-a-menu.md)). LINK TEST (SBLINK) shows the CONNECT line and the round trip.

## After a disc boots, its call to 7926 never connects (DreamPi)

When a disc boots, the old call drops. The new disc then dials 7926. When that answer does not connect, DreamPi's
own answer (`ATA`) waits a full 60 s and ignores NO CARRIER. Meanwhile the Saturn's redial goes nowhere, and the
room was dropped at 2 minutes. This happened in 2 of 4 room switches on 2026-12-01.

Fix: run `helper/install-dreampi.sh` again from a current checkout. It installs `dreampi_answer.py`, after which a
7926 answer that does not connect frees the line within 25 s, and a loading Saturn keeps its room seat for 4
minutes. DreamPi's journal then logs each answer's result, for example `ATA: NO CARRIER after 24.9 s`. Copy those
lines into any report.

## "Online play" never appears, or 7926 goes nowhere (DreamPi)

- `systemctl status sbhelper` must be active.
- `/boot/noautoupdates.txt` must not exist. With it, DreamPi ignores `netlink_config.ini` and its `[server:7926]`.
- The NetLink must be in the cartridge slot, with no memory cartridge anywhere.

## A game disc on a Satiator does not load the next game itself

When a room switches games, a running disc asks the Satiator to mount the next image and boots it. This works on
the rig, but on a real Satiator it is **being fixed**. From a running disc, the Satiator never answered the
first command (9300), so the disc stopped on a red screen or hung. The fix is on the unmerged branch
`claude/probe-colours`: knock with E000 alone, then boot. Real-Satiator probes of that fix are pending.

Until it lands, power-cycle back to the Satiator menu. From there, "Online play" (or your menu's pick) loads the
disc. The Reset button reboots the same image, not the menu.

## The DreamPi froze after LINK TEST

Fixed in the helper (`881ac8e`): it keeps the line's queue short and lets the Saturn's hang-up end the call.
Update the helper.

## Build problems

- `build.sh: set SATURN_LIBS ...`: clone saturn-libs beside this repo, or set `SATURN_LIBS` to its path
  ([building.md](building.md)).
- `Unable to find image 'lobby-saturn-build:latest'`: `SB_BUILD_IMAGE` is not set. Build the toolchain image and set
  it ([building.md](building.md), step 1).
- `$'\r': command not found` from a script: the checkout has Windows line endings. Clone inside WSL, not under
  `/mnt/c` with Windows git.
- `missing .../lib/LOADER.BIN`: the lockstep discs need Sega's XBAND files ([patch-your-own.md](patch-your-own.md)).
