# Fighters Megamix (USA): two-player versus online, with the host's save

Disc: Fighters Megamix (USA) MK-81073 V1.004 (19970418), NAS `roms/sega/saturn/1_FIGHTING/Fighters Megamix/` (Track
01 data, 41 CD-DA tracks); 1ST_READ.DAT md5 4daea65694c29511d9bef8af5ef8cbb9. No XBAND files on the stock disc.

## Build

```sh
./build.sh                                                            # build/hook.bin (DIAG=1: the bench dump)
/usr/bin/python3 -I mkfm.py "SRC.cue" OUT --name SBMEGA               # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBMEGA.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save FIGHTERS_MM:06003A58:574
```

`--mailbox` and `--save` are required: the mailbox sits at the end of FMIP.BIN's tail, and `--save` makes the session
share the host's save (below). mkfm.py --plain builds a disc that boots as the stock one with the hook in the system IP
(no modem needed; the hook then plays as the stock game): for single-console probes. A session file names the disc's
match id, the seats and `"pad": 2`; rooms give FIGHTERS MEGAMIX two lockstep seats, 2-byte pads, delay 6.

## The disc

mkgh.py's layout (`0` = LOADER.BIN, XBMAP.BIN, FLD_KNL.BIN, FMIP.BIN, FMINFO/, XBAND/), with one difference: the game's
GFS_Init (0x060481C4 from 0x0602DDBE) reads at most 12 records of the root (its directory table 0x06094620), so the root
lists `0`, then the 8 game files, then the XBAND entries. With the XBAND entries first its open of FMM_DATA.DAT failed
and the game went back to the CD player (error 2 through the BIOS's 0x0600026C). FM/ lists the game files again,
1ST_READ.DAT first (FLD_KNL loads the game directory's first file).

## The hook (FMIP.BIN tail, 0x06002E40; shared save 0x06003A58-0x06003FF8; mailbox 0x06003FF8/0x06003FFC)

- Boot (the IP's jmp literal 0xE28): takes START's seed (`4C53 <seats> 02`) and the session seed from the mailbox, zeroes
  0x0609DD30-0x060FFC00 and low RAM (the game clears only 0x0608F820-0x0609DD30 and its stack page), enters 0x06004000.
- Lockstep starts at the title's init (state table entry 1, 0x060272E4); before it each console boots on its own (Sega
  logo, backup RAM, title fade). There the hook sets slRandom's state (0x060FFF3C) to the session seed and patches:
  the title's countdown to the attract movie (0x06027516 bt -> bra: the title waits for START), the ABC+Start soft
  reset (0x0602035A: it would replay the boot, which takes a console-dependent number of passes), slSynch's call to
  slRandom (0x0605B630: blocking CD waits call slSynch a console-dependent number of times; the hook draws once per run
  instead) and the play-time vblank callback (0x06034BC0 -> rts). A dropped call puts them back.
- One run per pass of the main loop (0x0602007A): in place of its pad update 0x0602F168 the hook sends this console's
  port-1 pad, waits for the run's bundle (interrupts on: nothing in them touches the UART, and the callbacks that would
  differ are patched) and writes both ports' cur/edge/prev at 0x060948D0/0x060948E8 from it, type 2 (digital).
- Port types (0x0602F0AC, three callers), the edgeless copy (0x0602F1B8) and port presence (0x0602F0FC, four callers;
  forced both present) come from the bundles too: a console with no second pad plays P2 like any other.
- SGL's vblank count (gbr+34, 0x060FFC22) is read through 21 literal pools by menu and select timing (below). In a
  session 20 of them point at the hook's own count, which advances by SGL's fields per frame (gbr+18) once per run,
  so every console reads the same value at the same run. 0x06014990 keeps the real count: a sound command's 50-field
  timeout (0x06014962), which must not stall when no run passes.
- Pads: SGL's digital bits active high, `R L D U St A C B | R X Y Z L 0 0 0`; the low 3 bits are never set, so a pad
  never reads as the helper's FFFF / FFFE.

## The shared save (user decision 2026-11-23)

The save (BUP name FIGHTERS_MM, comment FI.MEGAMIX, 0x574 bytes, RAM image 0x0609FA00) holds the options (GAME TYPE at
+0x15C: 0 Fighting Vipers, 1 Virtua Fighter; key config) and the unlocks. In a session every console uses the host's:

- Each switchboard on the disc reads its own FIGHTERS_MM straight from the internal backup RAM's blocks (bupraw.c;
  reading only) and sends it to its helper (SAVE_PUT); the lockstep host's helper waits for it, then sends it with
  LS_START / LS_SAVE; each seat's helper checks it (CRC-32) before its Saturn gets START; each switchboard asks for it
  (SAVE?) before GO and leaves it at 0x06003A58 (`SAV1`, length, BupDir, data). notes/design.md has the messages.
- The game's backup RAM calls (the SBL wrappers 0x06053618-0x060538CC, called from its save module 0x06034580-
  0x060351CC) go through the hook: in a session they see one internal device holding exactly the shared save (cart
  devices absent, fixed free space), a write lands in the RAM copy only (every console then reads back the same), and
  the save's date stamp is the shared one rather than each console's clock. Nothing reaches the real backup RAM.
  Verify (0x06053838) has no caller and is left alone. Stat answers as the BIOS counts (Yabause's bios.c): free
  bytes 58 per free block less 30, and "datanum" the blocks left after the size asked about; a 0 there made the boot
  say "insufficient memory to save a new file" (seen once in the room run below, fixed before its fights).
- A host with no save shares "none": every console plays as on a fresh one.

## Game facts (stock disc)

- Main loop 0x0602007A: CD status check 0x0602EC84, pad update 0x0602F168, port types 0x0602F0AC, soft-reset check
  0x06020348, the state's function (table 0x0602069C, 16 bytes per state, init/run pairs; mode at 0x060E105C), then
  slSynch 0x0605B62A (waits for the vblank flag, gbr+19; calls slRandom 0x0605B6F8 each time). 0x060E106C counts down
  and 0x060E1070 up once per pass unless bit 5 of 0x060E1064 is set.
- States seen: 0 boot, 1/2 title, 19/20 mode select, 7/9/10 VS setup, 8 fight (slRandom is reseeded at a fight's
  start: two stock runs from different boots had equal state there).
- Title (0x06027480): ignores pads for its first 128 passes (0x0609DB04), START on either pad leaves, the countdown
  0x060E106C (512 from the init) runs into the attract movie (state 25).
- Pads: SGL record pointer 0x0605C6F8 (port 2 at +0x168); game block 0x060948D0, 0x18 per player: type, id, cur,
  edge, prev. Soft reset: P1 or P2 cur == 0x0F00 with a START edge.
- vblank user callbacks (list 0x06069B94, run by 0x06006A90): 0x0600C152 (line-table DMA, counts 0x0606E774, which
  nothing reads) and 0x06034BC0 (play time in the save image, 0x0609FA80-0x0609FA94).
- Backup RAM: SBL BUP 1.21; the game's directory entry is built at 0x06094AE0, its write request at 0x06094B40; it
  saves on leaving Options and after matches.
- SGL's vblank-in handler counts every field at gbr+34 (0x060608A4); slSynch waits gbr+18 fields per frame (1 in a
  fight, 2 in menus and select). The game tests bits of that count for blinking and pacing: the title (0x060201FE),
  mode select (0x06038xxx), character select (0x0602A1CE-0x0602D2FA), and more. In character select a confirmed pick
  blinks until a per-player count (P1 0x0609447B, P2 0x060944B1) reaches 8, counted only on passes where bit 2 of the
  vblank count is set; then 0x06094478 starts an 8-pass fade (0x0602A96C, counter 0x06080E8C) and 0x0602AAE8 sets
  the fight (mode 8). With the real count, two consoles that had spent different numbers of fields (stalls, loads)
  reached the fight a few runs apart.

## Bench (2026-11-23)

MiSTer (seat 2, R11; NAS `Saturn/online/SBMEGA`, MGL `/media/fat/netlink-mgl/sb-mega.mgl`) and the Mac Beetle rig (no
cart; seat 1 and host), delay 6, session file. Referents: desyncs compare a 6-bit fold of slRandom's state, the pass
counter and the mode, sent by each Saturn every 4th run; digests are SHA-1 over the bundles, computed by each helper;
held screenshots are MiSTer Main's and Beetle's own at one run (the host's hold file), compared by rig/pxdiff.py; RAM
tables are the DIAG build's per-4 KB hashes of work RAM high, taken by each Saturn while held; backup RAM sums are the
DIAG build's over the internal backup RAM at boot and while held, and the Mac's whole backup RAM read by the emulator
(libretro save RAM) before and after.

| What | Measured |
|---|---|
| step 1, Mac + one lsbots seat | boot, title, mode select, VS, 1P VS 2P, select (P2 by the bot), stage, fight; 60 frames/s, 361 B/s up 241 down, 1 stall, 0 rx errors |
| MiSTer + Mac, no shared save | 0 desyncs over 23400 frames; bundles 0-23399 digest 3ec9b831a8d0de8c on both; Mac 2013 stalls (waiting for the MiSTer), MiSTer 5; 0 drops, 0 rx errors |
| held RAM tables, title and fight | equal but for: BIOS work, the hook's own counters, SGL's pad records, the vblank-counted 0x06069C18/0x0606E774, CD status (0x0609DD1x), the save directory's date, stack pages, and 0x06080897-0x0608090B (event-list counters left from each console's boot) |
| MiSTer + Mac, the Mac's save shared | the MiSTer has no save of its own (backup RAM sum 0); the Mac's sets GAME TYPE VIRTUA FIGHTER. Both Options screens held at run 1141 show VIRTUA FIGHTER, 0 of 157696 pixels differ |
| the same session, VS fights | 0 desyncs over 17400 frames; bundles 0-17399 digest 99a49caec8059d98 on both; held fight frame: same fighters, poses, HP |
| room (MACEMU = the Mac rig's lobby disc, host; R11 = the MiSTer; BOT3 a rig/botround.py console), live seating from the host's companion page | BOT3 watching runs the game; 4 moves at fight frames 4540 (BOT3 in for R11 at P2), 6253 (R11 back), 6956 (BOT3 in for MACEMU at P1), 7853 (MACEMU back); P2 played by the bot knocks P1 down; 0 desyncs; bundles 0-9599 digest e76126f4ef27455b on all three helpers |
| backup RAM, before and after | Mac: emulator save RAM md5 c7f5acf84a547684f8ebb46c3aa0d103 before and after (the session left Options, which on the stock game writes the save); DIAG sums Mac b160a444 / b160a444, MiSTer 00000000 / 00000000 |

### The second character select (2026-11-23, evening)

MiSTer (R11, seat 1, lockstep host, its backup RAM holding a test save shared to the Mac) and the Mac Beetle rig (MAC,
seat 2, no save), delay 6, test disc SBMTEST (NAS `online-test/`, since removed), rig/fm2.py playing both pads (the
MiSTer's through rig/padd.py). A DIAG build now sends work RAM high itself (1 MB) and the two backup RAM sums.

| Session | Measured |
|---|---|
| EA8930B9, the fix (release) | 0 desyncs until frame 43220, then 2197 by 52014 (first sample: seat hashes 11/33); bundles 0-53999 digest 6f4241072c85e3cb on both. Start: the last round of a match, before its replay; MiSTer rx errors steady at 30 and no go-backs across it. Held at 52014: Mac in the next fight, MiSTer still in select. Not explained (Open) |
| B97ACEEF, the fix (DIAG), hold on desync armed | 0 desyncs over 117229 frames, many matches, each back through select; bundles 0-116999 digest f0a5b1088c9827cf on both |
| 5A2FDC25, the fix (release) | 0 desyncs over 61259 frames, at least 4 matches; bundles 0-61199 digest bef6f6c4e87a0b34 on both. Then the MiSTer's game left for the BIOS CD player while the next stage loaded (MiSTer screenshot), so the session stood still |
| BCEA9149, the fix (release), MiSTer without a save | 0 desyncs over 8353 frames; bundles 0-8399 digest 5314b6b5778f8ace on both |
| 8EBC6FD7, 8ce293c (speed A/B only) | 0 desyncs over 19658 frames |

Speed: frames/s on the helpers count input steps. Character select and the menus run 2 fields per frame (SGL's gbr+18),
so 30 there is the game's own rate (Mac Saturn 59.9 fields/s, 30.0 runs/s). In fights (1 field per frame) the session
follows the Mac rig: its emulator process was CPU-bound (105%), and the Mac Saturn's own field count (SGL's gbr+34
against the wall clock) ran 40-55 fields/s in busy scenes, 58-60 in quiet ones. 10 s windows in fights, both pads
pressing (rig/fm2.py's moves, no peeks): 8ce293c 51.3 fields/s -> 38.0 runs/s; the fix (DIAG) 50.9 -> 37.6; the fix
without a shared save 52.3 -> 38.5; with fm2.py's peeks and screenshots 50.6 -> 37.4; pads idle at 59.6-60 fields/s
-> 56-60 runs/s. MiSTer go-backs: 200 in 19658 frames (8ce293c), 243 in 61259 (the fix).

## Installed (2026-11-23)

- NAS `Saturn/online/SBMEGA/` (SBMEGA.cue, `SBMEGA SWITCHBOARD (Track 01).bin`, the other 41 tracks hard-linked
  from the NAS's own copy). Track 01 md5 c38a93ebcb48b35d54e19fac6361e229, match id CBE69D72 (the vblank fix);
  the one before (c5d8356d09044c141363b64f95816155, match id 8D55D670) and its cue are in
  `/volume1/games/sb-backup-megamix2/`.
- MiSTer: `/media/fat/netlink-mgl/sb-mega.mgl`; this branch's helper in `.netlink/sbhelper/` (the earlier one and
  netlink.ini in `.netlink/backup-megamix-20261123/`).
- DreamPi: this branch's helper (`/home/pi/sbhelper/sbhelper.py.bak-megamix-20261123` is the one before).

## Open

- One desync with the fix (EA8930B9 above): it began in a fight's last round, before the replay, with the same bundles
  on both, no new rx errors and no go-backs. Beetle under stall, busy-loop and real-pad jitter, K.O.s and replays
  included, has not reproduced it; a DIAG session with hold-on-desync ran 117229 frames without one.
- In Beetle under stall jitter, 0x060E1040 (the costume bytes, P1 and P2) held an odd value (both bytes alike) at
  about one run in thirty in character select, gone by the next run; the picks, the fights and every logged state
  agreed. Not localised.
- The fight's frame rate on the bench is the Mac rig's (above). A MiSTer or real Saturn pair has not been measured.
- One early MiSTer + Mac run (before the shared save, both consoles with differing backup RAM: Beetle's formatted, the
  MiSTer's blank) counted 2 isolated desyncs right after a K.O., and a later hold of the same run found the two at
  different screens ("SELECT CPU FIGHTER": Grace vs Raxel / Grace vs Bahn). Not reproduced since: the shared save makes
  every console's backup RAM calls answer alike, which a blank and a formatted device did not.
- Held RAM tables in a fight also differ over 0x060E4000-0x060F8FFF (and once 0x060A6000) while screens, HP and hashes
  agree; read as SGL's double-buffered VDP work, swapped by vblanks during the hold, not localised further.
- The desync hash is weak in menus (slRandom is not drawn there). A state hash over the game's fight structures would
  catch more; their addresses are not mapped yet.
- Unlocks: shared with the rest of the save, but not shown on the bench (no save with unlocks was made); the options are.
- Real Saturn: not run. A real NetLink keeps its pads and UART polled from the main loop only; loads (character and
  stage) send nothing for seconds, which the helper tolerates.
- The title's first 128 passes ignore START; a press then is lost (as on the stock game).
