# Die Hard Arcade (USA): two-player co-op online from the retail disc

Disc: Die Hard Arcade (USA) MK-81057 V1.001 (19961101), NAS `mister/Saturn/5_OTHER/Die Hard Arcade (USA)/` (Track 01
data md5 cf92e7e4283e4b00a74855d5ec98a35f, 42 CD-DA tracks); 0.BIN md5 a61f8d27fcf808efa87812f8c0878ebd. No XBAND
files on the stock disc. The XBAND build H7 (its relay disc SBDH, retired for this one) is a different disc: its game is
this 0.BIN with Catapult's own exchange patched in; this patch does not use it.

## Build

```sh
./build.sh                                                            # build/hook.bin (DIAG=1: the bench dump)
HARNESS=1 ./build.sh && DH_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # rig/lsharness.py
/usr/bin/python3 -I mkdh.py "SRC.cue" OUT --name SBDHL                # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBDHL.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC
```

The disc's title is DIE HARD ARCADE 2P: the helper's rooms give that title two lockstep seats, 2-byte pads, delay 6
(helper/sbhelper.py ROOM_GAMES); an old XBAND-build disc, titled DIE HARD ARCADE, still plays through the relay.
mkdh.py --plain builds a disc that boots as the stock one with the hook in the system IP (no modem: the hook plays as
the stock game).

## The disc

mkfm.py's layout (`0` = LOADER.BIN, XBMAP.BIN, FLD_KNL.BIN, DHIP.BIN, DHINFO/, XBAND/) with a one-sector root holding
only those, as the XBAND build H7's: the game's files are in DH/ alone (0.BIN first: FLD_KNL loads the game
directory's first file; the game's GFS reads the directory it was booted from), which takes the stock root's 5-sector
extent. With the game's files in the root as well (mkfm.py's way, a 6-sector root), XBAND LOADER.BIN never found
XBAND/: a Satiator boot of the image stopped at the SEGA license screen with 0x06004000 empty. The IP's header says
0x1000 bytes; DHIP.BIN (and the --plain system IP) say 0x2000, the hook's tail being in the second 4 KB.

## The hook (DHIP.BIN tail 0x06002E40-; bss 0x06002200; mailbox 0x06003FF8/0x06003FFC)

- Boot (the IP's jsr literal 0xE2C): zeroes the hook's bss, takes START's seed (`4C53 <seats> 02`) and the session
  seed from the mailbox, zeroes 0x060CB470-0x06100000 and low RAM (0.BIN's crt0 clears only its bss,
  0x06096D9C-0x060CB470) and enters 0x06004000.
- The frame wait 0x06029E24 (called once per game step by every loop, 60 or 30 steps a second): its first 12 bytes
  jump to `hook_wait`, which does what it did (in-wait flag, step count 0x0609FD60, wait for vblank-in then a flip,
  idle counts, clear the flip and field count) and then, in a session, the step.
- Lockstep starts at the first frame wait after the main state loop set up its heap (0x060971B8): before that the
  boot's LOADING screen streams DRAM.BIN to low RAM for as many steps as the CD takes. At arming the hook sets the
  step count 0x0609FD60 to the session seed's high half and the RNG 0x060A0840 to the seed, and patches (a dropped
  call puts them back): PRESS START's and the title menu's countdowns to the attract (0x060060BE, 0x060061C4: add
  #-1 -> add #0) and the CD prefetch 0x0600A0E4 (-> rts with 4, as when the drive is busy: area loads block).
- The step (main-loop context): this console's port 1 (as the last vblank-out read it) goes up, the hook waits for
  the run's bundle, and the game's own pad read 0x060158C8 runs twice, latest-pad pass (arg 1) then the step's update
  (arg 0, edges, credits, P2's join), with its SBL per-get (bsrf literal 0x0601597C) answered with both bundle pads
  as two digital ports. The stock vblank-out (0x06029F36) calls the pad read every field; in a session it only reads
  port 1 (bsrf literal 0x0602A028 -> hook_vbo_pad), so the game's pad blocks change at a step only.
- The FIFO is read twice a field (`LS_READ2`): at the step, just after the vblank-out, and at the vblank-in through a
  handler chained in front of vector 0x40 (`ls_vbl.h`) unless the step is running.
- The game picks a region table by the SMPC area code it read at boot (*0x0609FD3C + 1, table 0x06059808); a session
  pins it to 4 (US) every step.
- Pads: SGL-style digital bits active high, `R L D U St A C B | R X Y Z L 0 0 0`; the low 3 bits are never set, so a
  pad never reads as the helper's FFFF / FFFE. The wire is Bomberman's v3 (notes/design.md, Lockstep sessions).
- Built with `-mhitachi`: hook_vbo_pad runs in the vblank-out interrupt, and the game is SHC code.

## Game facts (stock disc)

- Entry 0x06004000 (crt0), main 0x06004068: SMPC RESENAB, SSHOFF, vectors 0x40/0x41/0x43 = vblank-in 0x06029EA0,
  vblank-out 0x06029F36, timer 0x06029FDC (line colour, display only); then the main state loop 0x06004488.
- Frame sync: 0x0609FC1C fields per step (1: 60 Hz, 2: 30 Hz in play), 0x0609FC20 fields since the last wait,
  0x0609FC32 flipped, 0x0609FC33 between vblank-in and vblank-out; 0x0609FC24/FC28 idle counts and 0x0609FD68 (slave
  idle) are written, never read.
- Pads: the vblank-out calls 0x060158C8(arg): arg 0 when fields == fields per step + 1 (once per step, right before the
  wait returns), else 1. It reads SBL's per data through 0x0604F114 (pointers 0x0609FD44 data, 0x0609FD40 status), maps
  each port through its key config (0x0609C3B0, function table 0x060954D4) and writes blocks of 0x18 at 0x0609FCB8
  (P1), +0x18 (P2), +0x30/+0x48 (0x0609FBE0 == 1), +0x60 (both): cur +0, latest +2, edge +4, release +6. Arg 0 also
  runs credits: START with a credit (0x0609FD74) joins P1 / P2 (0x0609FD90 / 0x0609FD94).
- RNG 0x0601627C (state 0x060A0840), seeded from the step count at game start (0x0600BEA0) and at 0x060078C2.
- Files: 0x06009DD4 blocking load (GFS_Fread retries, the CD player after 4 failures or -23/-25); 0x06009EAC
  starts a background read that 0x0600D0F0 finishes at an area change; 0x0600A0E4 (every step in play) starts one
  unless the drive reports busy (status 4).
- No backup RAM calls (no BUP vector, no SBL BUP): nothing to share.
- Deep Scan needs no unlock: the title menu (0x060061F2-0x0600622C) draws DIE HARD ARCADE, DEEP SCAN and OPTIONS
  (strings 0x06056400, 0x06056420, 0x06056414) with no condition, and its cursor (+0x40 of the menu's work) takes 0-2.
  With no save either, the online disc has no online save and no default to make (notes/design.md, Online saves).
- Soft reset: none found; the vblank-out's 0x0600A54C goes to the CD player on a tray change (stock, kept).

## Beetle (no cartridge), one console, rig/lsharness.py

Referent: the helper's own relay and feed (helper/sbhelper.py) in place of the call; seat 2 a bot pad; `--scripted`
plays seat 1 by run too, so two runs get the same bundles. `--logic` holds each step in the hook (HARNESS build) and
hashes the game's state (lsharness.py DH_LOGIC: 0x06094000-0x060AAFFF data and objects, 0x060CB970-0x060F7FFF the
malloc heap; DH_NOISE zeroed). Run B: CPU cache emulation off (other CPU timing against the CD), 40% of fields
sent nothing, a queue of 2 (1254 stalls in 9000 runs).

| Run | Measured |
|---|---|
| step 1 (2500 runs) | boot, intro, title menu, DIE HARD ARCADE, the bot's P2 joins with START, both fight; 2 fields a run in play |
| A/B, 9000 runs (play, game over, the attract, several restarts) | 0 differing runs |
| A/B, 4500 runs, arming at the first frame wait instead (no heap gate) | differs from run 15 (the boot's LOADING screen) |
| A/B, 20000 runs, 4 KB page hashes, no masks | 0x06094000-0x060AAFFF and the heap differ in no run outside the noise pages below |

What differs between the two runs, all each console's own timing and none read by the game's logic (by its code):
CD status 0x0609D5DC, GFS's work area 0x0609E8A4-0x0609FA43 (referenced only by GFS_Init; a handle there reads 3 or
0 in the attract), the frame sync 0x0609FC20-0x0609FC33, SBL's raw pad buffer 0x0609FD48, the slave's idle and
work counters 0x0609FD64-0x0609FD6B and 0x0609FD98-0x0609FDAB, the SCU DMA list 0x0609FA48 / 0x060F8000-,
0x060AB000-0x060CAFFF (display lists: their pointers are cached or cache-through by which CPU built them), stacks,
SBL's double-buffer pointers 0x060CB4A2.

## On a modem line (2026-11-26)

Mac rig, rig/realsat.py: two Satiator-menu players in Beetle (pad-back-to-room kit with rig/smpccore.sh's SMPC core),
both calls through `dlink.py --line` and `--drop-on-boot 22`, room started from the companion page, rig/dh2.py playing
both (walk, punch, Start every 20 s). Referents: desyncs are the helper's (a 6-bit fold of the RNG and the step count,
every 4th run); digests are SHA-1 over the bundles on each helper; delays are rig/inputdelay.py's (press B on console
1 to bit 0x02 of P1's game pad 0x0609FCB8 on each console, the method of notes/xband-latency.md).

| Line model | Measured |
|---|---|
| 14400,15 | 0 desyncs over 21252 runs (12 min: intro, play, game over, the attract, a new game); bundles 0-20999 digest b8fc842037109b68 on both; helper delay 6 runs; 30 runs/s in play; stalls 24 / 25; delay press to pad: console 1 13-14 frames (median 14, n=20), console 2 11.8-12.6 |
| 14400,60 | 0 desyncs over the next 21358 runs (10 min); bundles 0-42599 digest b780caf71428b0c3 on both; helper delay 8-17 runs (raised around loads, lowered after); press to pad 17-18 frames (median 17, n=20) on both |

After GO the game sends CKCHG352, MSHON, SNDOFF, SSHOFF, SNDON, SSHON (SMPC 0E 00 07 03 06 02), as Megamix: no
NetLink power cycle, no UART access. The XBAND build measured 17-18 frames at 14400,15 and 29-30 at 14400,60.

## MiSTer and a Satiator player (2026-11-26)

R11 = the MiSTer (Saturn_NetLink core, its daemon's held call, LAN; the NAS disc through its CIFS mount; virtual pad
through rig/padd.py), SATEMU = rig/macemu.py --satiator (the Satiator menu in Beetle, `--line 14400,15 --drop-on-boot
22`), BOT3 = rig/botround.py (headless, 1-byte pads). Real matchmaker, room -1, rooms from R11's companion page.

| Session | Measured |
|---|---|
| C186332B, R11 host P1, SATEMU P2 | 0 desyncs over 87630 runs (36 min, play with pauses, continues, the attract); bundles 0-87599 digest 071b81a4e3156477 on both; helper delay 10-14 runs (the MiSTer the slower console: SATEMU stalls 9710, R11 467); R11 rx errors 439, 150 go-backs (1794 bundles resent); drops 0 |
| B07A29F7, R11, SATEMU, BOT3 watching | 4 live moves from R11's page at 2.5-min steps: BOT3 in for SATEMU at P2, SATEMU back, BOT3 in for R11 at P1, R11 back; 0 desyncs over 24725 runs; bundles 0-25199 digest deb5190a71dba1d5 on all three helpers; R11 rx errors 5687 |
| rig/switchbench.py from R11's page | switch to FIGHTERS MEGAMIX: all 3 in 21.9 s; restart it 21.9 s; switch to DIE HARD ARCADE 2P 19.8 s; restart it 18.7 s; 60 s of play after each, 0 desyncs |

## Installed (2026-11-26)

- NAS `Saturn/online/SBDHL/` and `device-sdcards/satiator/real-hw-test-20261124/online/SBDHL/`, new (SBDH, the XBAND
  build, unchanged): Track 01 ee5c5d0abd1c538b61b19f8c67bd850e, match id 90BFC757, out.desc; the 42 audio tracks hard
  links of `Saturn/5_OTHER/Die Hard Arcade (USA)/`. real-hw-test PATCH-YOUR-OWN and MD5SUMS.txt updated; the old ones
  in `/volume1/games/sb-backup-diehard/` (README.txt there).
- MiSTer: this branch's helper in `.netlink/sbhelper/` (the previous one, f547e65a..., and the state files in
  `.netlink/backup-diehard-20261126/`), `/media/fat/netlink-mgl/sb-dhl.mgl`.
- MACEMU (/tmp/macemu): restarted with SBDHL in its online folder and this helper (`/tmp/macemu/sbhelper-diehard.py`).
- Not installed: the DreamPi helper and the SD folder's DREAMPI/sbhelper.py. A room on them treats DIE HARD ARCADE 2P
  as a relay game (two seats, no lockstep); a session file works.

## Open

- Real Saturn: not run. CKCHG352 with the call up as for Megamix (its Open item).
- The MiSTer's rx errors (439 in 36 min, 5687 in the session with the bot) cost go-backs, never a desync; not chased.
- The MiSTer sessions ran at a helper delay of 10-14 runs (20-28 frames at 30 Hz) against the rig's 6-8 on its line
  models: the MiSTer was the console the others waited on. Not measured with inputdelay.py there.
- The attract's streaming task (0x0600A60A) advances at each console's CD speed; in every A/B and session no game
  state followed it (only GFS's own handle state). A blocking version was tried and changed no hash.
- The area code is pinned to the US value; a session from a JP- or EU-set console has not been run.
- CD read failures in a session still leave for the CD player as on the stock disc (the loader's 4 retries).
