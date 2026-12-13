# Fighters Megamix (USA): two-player versus online, with the host's online save

Disc: Fighters Megamix (USA) MK-81073 V1.004 (19970418), NAS `roms/sega/saturn/1_FIGHTING/Fighters Megamix/` (Track
01 data, 41 CD-DA tracks); 1ST_READ.DAT md5 4daea65694c29511d9bef8af5ef8cbb9. No XBAND files on the stock disc.

## Build

```sh
./build.sh                                                            # build/hook.bin (DIAG=1: the bench dump)
HARNESS=1 ./build.sh && FM_CUE="SRC.cue" [FM_SAV=vf.sav] /usr/bin/python3 -m unittest -v test_hook   # rig/lsharness.py
/usr/bin/python3 -I mkfm.py "SRC.cue" OUT --name SBMEGA               # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBMEGA.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save FIGHTERS_ON:06003A58:574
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

## The hook (FMIP.BIN tail, 0x06002E40-0x06003A2C; bss 0x06002200; shared save 0x06003A58-0x06003FF8; mailbox 0x06003FF8/0x06003FFC)

- Boot (the IP's jmp literal 0xE28): zeroes the hook's bss (in the IP's security code, which nothing runs or reads
  once the IP has jumped: 1ST_READ has no literal into 0x06002100-0x06003FFF and its stack is 0x060FFC00), takes
  START's seed (`4C53 <seats> 02`) and the session seed from the mailbox, zeroes 0x0609DD30-0x060FFC00 and low RAM
  (the game clears only 0x0608F820-0x0609DD30 and its stack page), enters 0x06004000.
- Lockstep starts at the title's init (state table entry 1, 0x060272E4); before it each console boots on its own (Sega
  logo, backup RAM, title fade). There the hook sets slRandom's state (0x060FFF3C) to the session seed and patches:
  the title's countdown to the attract movie (0x06027516 bt -> bra: the title waits for START), the ABC+Start soft
  reset (0x0602035A: it would replay the boot, which takes a console-dependent number of passes), slSynch's call to
  slRandom (0x0605B630: blocking CD waits call slSynch a console-dependent number of times; the hook draws once per run
  instead) and the play-time vblank callback (0x06034BC0 -> rts). A dropped call puts them back.
- One run per pass of the main loop (0x0602007A): in place of its pad update 0x0602F168 the hook sends this console's
  port-1 pad, waits for the run's bundle (interrupts on: nothing in them touches the UART, and the callbacks that would
  differ are patched) and writes both ports' cur/edge/prev at 0x060948D0/0x060948E8 from it, type 2 (digital).
  The wire is Bomberman's, negotiated (notes/design.md, Lockstep sessions): A5 with an older helper, A6 after a span of
  0, A4 with LEAD after a rate; 32 bundles held, spans taken.
- Port types (0x0602F0AC, three callers), the edgeless copy (0x0602F1B8) and port presence (0x0602F0FC, four callers;
  forced both present) come from the bundles too: a console with no second pad plays P2 like any other.
- SGL's vblank count (gbr+34, 0x060FFC22) is read through 21 literal pools by menu and select timing (below). In a
  session 20 of them point at the hook's own count, which advances by SGL's fields per frame (gbr+18) once per run,
  so every console reads the same value at the same run. 0x06014990 keeps the real count: a sound command's 50-field
  timeout (0x06014962), which must not stall when no run passes.
- VDP1's end-of-frame status: the fight camera backs off while VDP1 overruns (game facts below), which is each
  console's own timing. In a session the vblank callback stores the status in the hook (its literal 0x0603A45C), each
  console sends "VDP1 had not finished at the last vblank" in bit 0 of its pad, and the getter (literal 0x0603A468)
  reads "finished" only when no seat's bundle pad has that bit: every console's camera moves alike, a delay later.
- CD read errors: the loader gives up after 7 failed reads in a row (code 0x102, to the CD player). In a session the
  hook lets it retry up to 64 more times between two runs, each counted in the "drops" count the helper logs. The
  other ways to the CD player are left alone: an open tray or disc change (GFS -23, DCHG) needs the disc
  authenticated again before data reads work (Beetle: a tray opened and closed during a stage load gave 42401 failed
  reads in a row with the exit suppressed), so leaving is still the right answer there.
- A RESET from the helper goes back to Aether through its in-game-reset guard when it is installed (0x0600026C =
  0x060003C0), as the other games do; otherwise SMPC SYSRES, sent again about every frame (lsnet.h ls_sysres).
- Pads: SGL's digital bits active high, `R L D U St A C B | R X Y Z L 0 0 V`, V the VDP1 bit above (the hook strips it
  before the game sees the pad); bits 1-2 are never set, so a pad never reads as the helper's FFFF / FFFE.
- MACL (checked 2026-11-24; the Bomberman 12-pad crash, patches/bomberman/NOTES.md): no hook code runs in an interrupt,
  so the hook is built without `-mhitachi`. Its entries are reached only through the literals mkfm.py patches, loaded
  in the main loop (0x06020094), select and mode code, the save module and the loader; the vblank callbacks
  0x0600C152, 0x06034BC0 and 0x0603A44C call none of them. Its two multiplies (`patch`, `ls_bup`'s stat) clobber
  MACL across calls the game expects to keep it, but no caller reads MACL after them: 0x06020096 (main loop, no MACL
  use), 0x06034688 and 0x060346CA (`sts macl` before the call, the next `mul.l` after), 0x0603502E (likewise). The
  game has 2144 multiply -> `sts macl` windows, so hook code that ever runs from an interrupt needs `-mhitachi`.

## The online save (user decisions 2026-11-23, 2026-12-12)

The retail save is FIGHTERS_MM (comment FI.MEGAMIX, 0x574 bytes, RAM image 0x0609FA00): the options (GAME TYPE at +0x15C:
0 Fighting Vipers, 1 Virtua Fighter; key config) and the unlocks. The online disc follows notes/design.md, Online saves:

- Its own save: mkfm.py renames the save module's name string (0x060345E0) to FIGHTERS_ON, so the disc never reads or
  writes FIGHTERS_MM, in a session or not.
- Unlocked from the start: the boot loads BUP_DATA.DAT (0x538 bytes, the sector's zeros after it) into the image as the
  fresh save before any read (0x0602EBFC from 0x06034580). mkfm.py sets four things in it: +0xA8 (the fighters, a bit
  each; the select reads 0xFFFFFFFF as all) 07FF85FF -> FFFFFFFF, which is also the published "Enable All Characters"
  code (0609FAA8 and 0609FAAA = FFFF); +0x102 (the options menu's rows, a bit each, ORed with 0x060F at 0x06036700)
  060F -> FFFF, what the game's own 23-press code at 0x060368AE stores; +0x104 (the courses cleared, a bit each;
  the 1P course list shows E-I only once they are set) 0 -> 01FF, as after all nine; +0x185-0x188 0 -> 1, the four
  flags the course-clear (0x06044446: a course whose fighter is 33) and count checks (0x06037AF0) set. So a host with no
  FIGHTERS_ON (shared as "none") plays unlocked on every console, and so does the disc offline; every FIGHTERS_ON
  starts from it, so a host's own keeps its options and the unlocks. No hook bytes.
- The host's save in a session: each switchboard reads its FIGHTERS_ON (bupraw.c, reading only) and sends it
  (SAVE_PUT); the lockstep host's helper sends it with LS_START / LS_SAVE; each seat's helper checks it (CRC-32) before
  its Saturn gets START; each switchboard asks for it (SAVE?) before GO and leaves it at 0x06003A58 (`SAV1`, length,
  own, BupDir, data). notes/design.md has the messages.
- The game's backup RAM calls (the SBL wrappers 0x06053618-0x060538CC, called from its save module 0x06034580-
  0x060351CC) go through the hook (eight 4-byte entries into patches/common/lssave.h's `ls_bup`): in a session they
  see one internal device holding exactly that save (cart devices absent, free space as the BIOS counts it), a write
  lands in the RAM copy (every console then reads back the same), and the date stamp is the save's own. On the host's
  console (own 1) a write also goes through the SBL Write wrapper to its backup RAM; every console answers 0. Verify
  (0x06053838) has no caller and is left alone. Stat: free bytes 58 per free block less 30, and "datanum" the blocks
  left after the size asked about; a 0 there made the boot say "insufficient memory to save a new file".
- The game saves on leaving Options, after matches, and (by the boot code's message) when it finds no file at boot.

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
- VDP1 status: a one-shot vblank callback (0x0603A44C, registered each pass from 0x060258C8) stores EDSR
  (0x25D00010) at 0x06095A38; the fight camera (0x06006E90, 0x0601A9D0) reads it through 0x0603A460 and adds 0x148
  per pass to its distance (object +0x1A8, up to 0x18000-0x28000) while bit 1 (CEF, drawing finished) is clear, and
  takes it back every 16 passes otherwise. In Beetle it read 3 (finished) at every fight run after the fight's first
  4 (the load, before the first store). Forcing the getter to 0 for a whole run zoomed the camera out while every
  logged value (slRandom, the pass counter, the mode, 0x060E1000-0x060E1100) stayed equal over 16000 runs, a match
  end included: a picture difference, not (there) a state one.
- CD: one file, FMM_DATA.DAT, opened at boot (0x0602DE3C) and read by the blocking loader 0x0602DF54 (GFS_Fread
  0x0604922C; -23 = tray open -> CD player 0x101, any other failure retried, the 7th in a row -> 0x102). The CD-player
  exit 0x0602EC54 (BIOS vector 0x0600026C) is also taken by the main loop's check 0x0602EC84 (codes 10/11: tray open,
  HIRQ DCHG), the open loop 0x0602DE3C (3) and the GFS init (0); SGL's slSynch jumps to the vector itself when HIRQ
  DCHG is set and gbr+180 is 0, which the main loop sets each pass. An async read queue (16 entries at 0x06094770,
  pumped by 0x0602E0C0) runs only in the title and mode 13/14, not in VS.
- Sound: 0x06014950 (stage loads, 0x06042B22) sends two commands and waits for the driver's FFFF at 0x25A03EFE with
  the real vblank count (50 fields); on a timeout 0x060147D4 reloads the sound driver from the disc within the same
  pass. By the code nothing outside sound reads what it sets (0x060E101A, 0x0606F300); not exercised.
- Backup RAM: SBL BUP 1.21; the game's directory entry is built at 0x06094AE0, its write request at 0x06094B40; it
  saves on leaving Options and after matches. The save image has no checksum: the read lands on it whole.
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

### The camera, the CD exits, a CPU fighter (2026-11-23, night)

Beetle, headless (/tmp scratch harness, the same as for the vblank fix: the hook makes its own bundles from a scripted
pad table and logs slRandom's state, the pass counter, the mode, the countdown 0x060E106C and a hash of
0x060E1000-0x060E1100 every run; two runs from one title state with the same pads must log the same values). Jitter:
stalls of 1-N fields at random runs (a console waiting for its bundle) and a busy loop in the pad hook. "KO pads": P1
walks in and attacks in turn, P2 picks; matches end by K.O., with the replay and the winner screen, about 5000 runs each.

| Run (this build unless named) | Measured |
|---|---|
| VS, KO pads, 45000 runs: none against busy 20000 + stalls <=30 @20/256 (54194 stalled fields), busy 50000 + <=60 @40/256 (217454), busy 20000 + <=120 @8/256 (83539) | 0 of 45000 runs differ in slRandom, pass counter, mode or countdown, each; 8 fights, 7 matches ended by K.O. and replay, 7 selects and stage loads. The window hash differed for single runs (101 / 313 / 46; mostly select, 15 / 35 / 13 in fights), always back the next run |
| VS, random pads (matches end on time): 30000 runs against the first two jitters, 60000 against the third | 0 differing runs; 4 and 8 fights |
| 1P mode (against the CPU), KO pads, 20000 runs, busy 20000 + stalls <=30 @20/256 and <=120 @8/256 | 0 differing runs; one CPU fight with K.O.s and a replay, lost, then game over and the title |
| VDP1: forcing this console's own status to "not finished" every frame | logs and screenshots equal to the run without it (16000 runs): the console's own VDP1 no longer reaches the camera |
| VDP1: the bundle's bit set for every run | the camera backs off (screens differ from the run without it) with the logs equal: the bundle drives the camera |
| VDP1, 29bcd79: the getter forced to 0 / 2 for a whole run | screens differ (the camera), every logged value equal |
| Tray opened during a fight, closed 120 fields later | 29bcd79 left for the CD player at once (the harness's RAM wiped); with the DCHG exit suppressed (a scratch build) the fight played on and every logged value matched the run without the eject (7000 runs). Opened during the stage load: reads failed 42401 times in a row once closed, so the DCHG exits stay stock in this build |

Bench: MiSTer (R11, seat 1, host) and the Mac Beetle rig (MAC, seat 2), delay 6, test disc SBMTEST (match id
0A7D10A9, NAS `online-test/`, removed after), rig/fm2.py on both pads (the MiSTer's through rig/padd.py), release build.

| Session | Measured |
|---|---|
| 9A5D156F | 0 desyncs over 135236 frames; 12 matches (P1's win count on both screens at the end); bundles 0-134999 digest 6f3fcf5321c7be61 on both; drops 0 on both (no CD read retried); MiSTer rx errors 321, go-backs 680; no CD-player drop |
| 14A02F33 | 0 desyncs until frame 108504, then 5879 by 132336 (first sample: seat hashes 26/31); bundles 0-132599 digest 97b16f2782fcb064 on both; drops 0 on both; no CD-player drop. Before it the Mac's screen showed SELECT CPU FIGHTER (frame 103358: P1 picking a CPU opponent in VS mode) and then a fight against Jeffry; at the end the Mac was in B.M. vs Picky with 15 wins, the MiSTer in Kumachan vs Jeffry with 14. The session's VDP1 flag read "finished" in all 1870 samples (one per ~70 runs, fights and select) |

### 1P VS 2P (2026-11-24)

Every session above played GAME TYPE 1 (1P VS CPU): fm2.py pressed down before A. fm2.py now checks the cursor
(0x0609441A) reads 0 before A; it read 0 in all three sessions, and the Mac's shot shows 1P VS 2P lit. Installed SBMEGA
(MiSTer's Track 01 md5 7067455316a2fb5da11269e20b0b6f8a; the Mac's copy the same; the hook build byte for byte in it),
release build, delay 6, fm2.py on both pads. Referents as above; matches are fm2.py's count of entries into a fight
(mode 8), checked against the win counts on both screens; runs/s is runs between fm2.py's timed mode changes.

| Session | Measured |
|---|---|
| 22BD3951: session file, MAC seat 1 host (sbdiag, hold on desync), R11 seat 2 | 0 desyncs over 100778 frames (31 min; the first 10 idle in select, the MiSTer pad not started); 8 matches ("8 WINS" on the Mac); bundles 0-100199 digest 44935617bec4577e on both; drops 0; rx errors MiSTer 2, Mac 0; MiSTer go-backs 3; 52 runs/s over play. Ended in the 9th stage load: the MiSTer stood at LOADING...PLEASE WAIT (run 100771) for 26 min, the Mac at ROUND 1; no CD player; CIFS 0 failed reads, 0 reconnects, no reads in 20 s |
| 42266E23: the same setup | 0 desyncs over 124841 frames (44 min); 15 matches (13 + 2 wins on both screens); bundles 0-124799 digest 2ca189bf04c9170d on both; drops 0; rx errors 0 / 0; MiSTer go-backs 5; no stall, no CD player. Fights 55.6 runs/s (1652 s), between fights 26.9. Held at frame 124841: both at TIME OVER, 340 of 315392 pixels differ (scattered polygon-edge and dither pixels) |
| 39667DA5: room, MACEMU (rig/macemu.py, host) P1, R11 P2, BOT3 (rig/botround.py) watching | 0 desyncs over 131620 frames (43 min); 16 matches (1, then 12 + 3 wins on both screens); bundles 0-131999 digest 2a63fe3119db50ba on all three helpers (also 0-21599, 0-24599, 0-51599 equal around the moves); drops 0; rx errors 0 / 0; no go-backs; fights 58.9 runs/s. 10 page moves (ports from frames 9635, 10722, 21470, 24053, 31854, 34423, 38005, 40588, 48172, 50724): BOT3 in for R11 at P2 and back three times, in for MACEMU at P1 and back twice |

In 39667DA5 the first move put BOT3 into P2 in character select (frame 9635); at run 9709 the game left select for MODE
SELECT on every console. fm2.py re-entered VS from there (--menu); later moves were made in fights only and the game
stayed in select/fight. botround's pad is Bomberman's one byte, so in Megamix's 2-byte pad it lands on R X Y Z and
bit 1. Not explained.

## On a modem line (2026-11-25, the v3 wire)

Mac rig as in patches/guardian-heroes/NOTES.md (On a modem line), rig/fm2.py on SAT1 (1P VS 2P), taps on SAT2, 10 min
of play, 5 fights each:

| Line model | 1P VS 2P |
|---|---|
| 14400,15 | delay 9-10 in fights, 6 between them (30 runs/s), spell -> 25, back to 10 after ~60 s; 60 frames/s; 0 desyncs |
| 14400,60 | 15-17 in fights, spell -> 30, back to 15 after 12 s (then once 26 for ~35 s); 60; 0 |
| 2400,120 | every 5th run, delay 28-30; 57 median; 0 |
| 14400,60, the NAS disc 0A7D10A9 (v1) | delay 6, 27 frames/s, 5328 stalls |

After CONNECT the boot sends CKCHG352, MSHON, SSHOFF, SSHON, SNDOFF, SNDON (SMPC 0E 00 03 02 07 06) once; no NetLink
power cycle, no UART access. CKCHG352 with a call up: Open, below.

## Installed (2026-11-25, the v3 wire)

- NAS `Saturn/online/SBMEGA/` and `device-sdcards/satiator/real-hw-test-20261124/online/SBMEGA/`: Track 01 md5
  a5d4ee6255a9fe70202e838520c96f35, match id 3BFAA740. The ones before (7d6b4096..., match id 0A7D10A9) and the cue
  (unchanged) are in `/volume1/games/sb-backup-ghmega-v3/{mister,rhw}/SBMEGA/`.
- The helper did not change; nothing installed on the MiSTer or the DreamPi.

## Installed (2026-11-23)

- NAS `Saturn/online/SBMEGA/` (SBMEGA.cue, `SBMEGA SWITCHBOARD (Track 01).bin`, the other 41 tracks hard-linked
  from the NAS's own copy). Track 01 md5 7067455316a2fb5da11269e20b0b6f8a, match id 0A7D10A9 (the VDP1 flag and the
  CD read retry; byte for byte the Track 01 benched as SBMTEST); the one before (c38a93ebcb48b35d54e19fac6361e229,
  match id CBE69D72) and its cue are in `/volume1/games/sb-backup-megamix3/`, the one before that in
  `/volume1/games/sb-backup-megamix2/`. The cue did not change.
- MiSTer: `/media/fat/netlink-mgl/sb-mega.mgl`; this branch's helper in `.netlink/sbhelper/` (the earlier one and
  netlink.ini in `.netlink/backup-megamix-20261123/`).
- DreamPi: this branch's helper (`/home/pi/sbhelper/sbhelper.py.bak-megamix-20261123` is the one before).
- The helper did not change in this branch.

## Open

- Desyncs in fights, game-side (equal digests, no new rx errors): EA8930B9 (frame 43220, a fight's last round before
  its replay) and 14A02F33 (frame 108504, a VS fight that followed SELECT CPU FIGHTER). Not explained. Ruled out in
  Beetle under jitter: K.O.s, replays, stage loads, selects (VS, 45000 runs x3) and a CPU fight in 1P mode. Found and
  fixed on the way: the fight camera followed each console's own VDP1 timing (a picture difference only, there).
  Not the hook's MACL (The hook, above: no hook code runs in an interrupt).
  Leads: both bench desyncs and the early one below came with a CPU fighter or a K.O.; how SELECT CPU FIGHTER comes up
  in VS mode with fm2.py's pads is not known; what MiSTer timing the game reads besides VDP1 is not known. A DIAG
  session with hold-on-desync would dump both work RAMs at the first sample.
- SELECT CPU FIGHTER in VS (investigation parked 2026-11-24, nothing changed in the hook). The GAME TYPE menu's
  cursor is 0x0609441A: 0 "1P VS 2P", 1 "1P VS CPU" (shown "CPU VS 2P" when P2 opened the menu); up/down toggles it
  (0x06029344). fm2.py's flow pressed down then A (fixed 2026-11-24), so every VS session before then played type 1, where
  the second player joins in. At the end of select (0x06029D0C), with type 1: winner (0x060941F0) 1 and P2's select
  state (0x060944C7) nonzero sets 0x060E1001 = 1 (only P1 human: SELECT CPU FIGHTER); winner 2 and P1's
  (0x06094421) sets 2; 3 is both human. The bench shots show SELECT CPU FIGHTER in 9A5D156F (no desync) and twice in
  14A02F33 (the first, 4 wins, no desync; the second, 12 wins, before the desync): a CPU fight alone does not desync.
  Which press reaches it is still not known: in Beetle, P2 idle after losing left P1 in select for 28000 runs, P2's
  slot cycling states 0/2/3/1 about every 16 runs (0x0602D090-0x0602D232). The 21 literal pools holding SGL's vblank
  count are all accounted for (20 patched, 0x06014990 kept); slRandom has 60 call sites, most in 0x0601D308-
  0x0601F1FC. Not exercised: the DIAG raw work RAM dump; the MiSTer's helper is the stock sbhelper.py, so a MiSTer
  dump also needs rig/sbdiag.py there.
- The MiSTer's drop to the CD player during a stage load (5A2FDC25): not reproduced (two sessions, 267572 frames, 27
  matches, each with its stage load, no drop). The MiSTer's CIFS mount reported 0 failed reads and 0 reconnects. The exit is one
  of: 7 failed reads in a row (now retried in a session and counted as drops, which stayed 0) or DCHG (an open tray or
  a disc change as the CD block saw it; still leaves). The CD player showed TRACK 00.
- The MiSTer stuck in a stage load (22BD3951, 1P VS 2P): LOADING...PLEASE WAIT for 26 min at run 100771, the Mac at
  ROUND 1; no CD player this time; CIFS 0 failed reads, no reads at all over 20 s. Same place as the 5A2FDC25 drop (the
  MiSTer only, the load into a fight). Not explained; the next session (42266E23, 15 stage loads) did not repeat it.
- The game left character select for MODE SELECT right after a page move put BOT3 into P2 (39667DA5, above).
- The window 0x060E1000-0x060E1100 differs for single runs under stall jitter (above), in select (0x060E1040/41, the
  costume bytes, both 0x80 at the start of select run 1047) and now also in fights; slRandom, the counters and the mode
  stay equal and it is back the next run. Not localised.
- The fight's frame rate on the bench is the Mac rig's (above). A MiSTer or real Saturn pair has not been measured.
- One early MiSTer + Mac run (before the shared save, both consoles with differing backup RAM: Beetle's formatted, the
  MiSTer's blank) counted 2 isolated desyncs right after a K.O., and a later hold of the same run found the two at
  different screens ("SELECT CPU FIGHTER": Grace vs Raxel / Grace vs Bahn). Not reproduced since: the shared save makes
  every console's backup RAM calls answer alike, which a blank and a formatted device did not.
- Held RAM tables in a fight also differ over 0x060E4000-0x060F8FFF (and once 0x060A6000) while screens, HP and hashes
  agree; read as SGL's double-buffered VDP work, swapped by vblanks during the hold, not localised further.
- The desync hash is weak in menus (slRandom is not drawn there). A state hash over the game's fight structures would
  catch more; their addresses are not mapped yet.
- Unlocks: the unlocked default (above) is not yet run on the bench: test_hook's save tests, and the hidden fighters
  at character select.
- Real Saturn: not run. A real NetLink keeps its pads and UART polled from the main loop only; loads (character and
  stage) send nothing for seconds, which the helper tolerates.
- CKCHG352 with the call up (the boot, ~1 s after GO): the SMPC manual resets VDP1, VDP2, SCU and SCSP and lists no
  cartridge; Last Bronx's boot (the same SGL init, BIOS 0x06000320) sends the same SMPC sequence after its relay's GO
  on the rig, and LB has played online on real Saturns. Whether the NetLink keeps the call through it on hardware:
  not run.
- The title's first 128 passes ignore START; a press then is lost (as on the stock game).
