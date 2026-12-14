# Guardian Heroes (USA): six players online from the offline multitap read

Disc: Guardian Heroes (USA) MK-81035 V1.002 (19960328), NAS `roms/sega/saturn/Guardian Heroes/` (Track 01 data, 23
CD-DA tracks). No XBAND files on the stock disc. Final online disc: NAS `Saturn/online/SBGH/SBGH.cue` (match id
A06F0BFF, Track 01 md5 2aa9b1f2a79adbaa73ebd2c7440c623a), MiSTer MGL `/media/fat/netlink-mgl/sb-gh.mgl`.

## Build

```sh
./build.sh                                                            # build/hook.bin (lobby-saturn-build image)
HARNESS=1 ./build.sh && GH_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # the hook in Beetle (rig/lsharness.py)
/usr/bin/python3 -I mkgh.py "SRC.cue" OUT --name SBGH                 # XBAND layout + hook, untouched audio
                                                                      # --plain: stock boot + hook, for one-console probes
/usr/bin/python3 -I ../../mkdisc.py OUT/SBGH.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save GUARDIAN_ON:002FC000:488
```

`--mailbox 06003FFC` is required: the game's first file covers the default 0x06005FFC (see the switchboard commit).
A session file names the disc's match id, the seats and `"pad": 2`:
`{"game": "A06F0BFF", "seats": ["MAC", "R11", "BOT3", "BOT4", "BOT5", "BOT6"], "delay": 6, "pad": 2}`.

## The disc

Sega's XBAND layout (H2H library `XBAND.SCR`), as on the XBAND discs the switchboard already runs from: root `0` =
LOADER.BIN (the system IP's first read and its AIP's jsr literal 0xF98 now 0x00280000), XBMAP.BIN, FLD_KNL.BIN,
GHIP.BIN (the game's own 0x2000-byte IP with the hook in its tail), GHINFO/{GAMEINFO.BIN, XBLIBNET.BIN},
XBAND/{XBAND.BIN = the switchboard, DRAMDB.BIN, XBAND.DAT}. With a modem the LOADER boots the switchboard; a
lockstep START launches GHIP.BIN, FLD_KNL.BIN loads GH/0KRNL.BIN and GHIP.BIN's jsr to it goes through the hook.

- The game's files stay in the root: its GFS (1996-03) reads the root, not the boot-directory field 0x06000CCC that
  FLD's manual says needs GFS 2.10 (files moved into GH/ sat at the license screen). GH/ holds 0KRNL.BIN alone.
- The XBAND entries come first in the root, out of ISO order: the CD block reads 254 records at a time and the
  LOADER looked for XBAND in the first batch only (sorted, it was record 490 and never started). The game finds its
  files by name.

## The hook (GHIP.BIN tail 0x06003320-; mailbox 0x06003FF8/0x06003FFC; save and bss in the IP's security code)

- Boot (AIP jsr): zeroes the hook's bss, moves the session's save from where the switchboard stages it (0x002FC000)
  to 0x06002100, zeroes 0x0601D6A4-0x06100000 and low RAM below the stack, as a cold boot leaves it; the game reads
  some RAM it never writes, and after a launch that RAM held the switchboard.
- srand: START's seed `4C53 <seats> 02` in the mailbox makes a session of 1-6 seats seeded with the session seed
  (the same on every seat); otherwise the RTC seed, as stock.
- Lockstep starts at the first movie (DEMO.BIN, the intro), after each console's own boot and save check (BUP_CHK.BIN:
  in a session its device check sees one internal device, so its prompts come out alike). The first run comes about
  15 s after boot in Beetle, inside the helper's LS_NO_SHOW_S.
- Movies (DEMO.BIN: the intro and the attract): its vblank-in's pad step (literal 0x0606053C) goes to hook_step, which
  there takes a run only once its bundle is in (never a wait), so the movie plays at its own speed and either player's
  Start skips it on every console. When the next overlay loads, every console steps on with LS_PAD_SYNC (masked)
  until a bundle where every seat is SYNC, so all leave the movie at one run.
- A+B+C+Start held two fields (port 1's first record, read in every vblank-out pad read, from hook_boot on) leaves at
  once through lsnet's ls_sysres (Aether's guard; none: the console stops on orange). Loads read no pad.
- .text2 (the movie code, the save's BUP_Init and the background read's wait) runs from the AIP's dead code at
  0x06002E00: mkgh.py appends it to BUP_CHK.BIN (0x1508 bytes, in its last sector) and hook_ovl copies it when that
  file loads, before it runs.
- Per game step: the next run's pad goes up and its bundle is awaited in the vblank-out pad read, after the frame's
  step and before the main loop is released, with every interrupt masked; the pad step fills a six-player tap with
  `seats` pads, forces the key config and counts 0x0601D6B8.
- The wire is Bomberman's (notes/design.md, Lockstep sessions), negotiated with the helper: A5 and 8 bundles' worth of
  window with an older helper; A6 once a span of 0 comes (a pad only when it changed, every 5th run, after and before
  a wait; repeats every ~0.5 s while waiting); A4 with LEAD once a rate comes (every run on a short round trip). It
  holds 32 bundles and takes spans.
- The gameplay vblank handlers (0x060042DA in, 0x0600432E out, through 0x060042B0's literals) go through the hook.
  In a session they only alternate: a vblank-out releases a frame, and the first vblank-in after the main loop has
  finished it is a step. What else the SCU delivers never reaches the game: a wait with every interrupt masked leaves
  it holding a vblank-in and a vblank-out for the fields the wait spanned, and a vblank-in can land inside the
  vblank-out (during or after the wait) while the main loop still waits on the frame before (Story co-op, below).
- 0x0602BF35 (pad reads skipped after a PER init) and 0x0601D6B8 count steps in a session, not fields.
- GFS_NwFread in the background read 0x06009262 completes before it returns in a session.
- A lost call plays on with the real pads.
- Built with `-mhitachi`. The game is Hitachi SHC code, which keeps MACL across calls and has multiply -> `sts macl`
  windows throughout (0KRNL.BIN 417, GAME.BIN 790, VS.BIN and TVS.BIN 1408 each, by a scan of the files). The hook's
  `rx()` (the bundle store indexes 12-byte queue rows with `mul.l`) runs in every vblank-out pad read, including a
  dropped field's, when the main loop is mid-frame; `hook_step` multiplies in the vblank-in. With `-mhitachi` both save
  MACL in their prologues (MACL section below).

Key config: every step, before the pad step, the hook writes the identity mapping (button k to action k, 8 bytes
for each of the 6 players at 0x0601DB2C), which is what the game's own initializer 0x06004C34 writes for a new
save. Each console's own save mapping is ignored for the session; a change in the options screen is undone at the
next step.

Pads and bandwidth: 13 bits per pad, sent as 2 bytes. Up: 6 bytes per step (360 B/s at 60 steps/s; A4, every run:
7 bytes, 420 B/s; A4 every 5th run: a fifth of that plus changes). Down: a bundle
is A5, frame, seat mask, 2 bytes per changed pad, check: 4 bytes when nothing changed, 16 when all six changed,
which is exactly the 16-byte RX FIFO; the helper's per-packet budget is at least the largest bundle. Every pad
changing every step would be 960 B/s, over the MiSTer daemon's pacing (pace_us 1200, about 830 B/s), so only changes
are sent; measured 240-285 B/s down.

## Game facts (stock disc)

- Pads: SBL PER, init 0x060072B6 (12 slots; sets 0x0602BF35 = 4, decremented by every vblank-out pad read, the pad
  step skips while it is non-zero). Raw records at `*0x0602BE3C`, port bytes at `*0x0602BE40`, logical players
  0x0602BED4 (6 x 8: flags, slot, data, press edge, change); player cap 0x0602BF34 = 6. Record data bytes:
  `[R L D U St A C B][R X Y Z L ...]`, active low. SBL's per-get only writes its record pointers on the calls where
  it read the ports (0x0601568A returns 0 without them otherwise).
- Key config 0x0601DB2C (8 bytes per player, identity by default; validated 0..7 at load, 0x06005058).
- The save: GUARDIAN_HE, comment GUR_HER, 0x488 bytes, image 0x0601D7BC-0x0601DC43, BIOS BUP called directly
  (*0x06000358 Init with lib 0x060D8000 and work 0x060D0000 before every use, inside SMPC RESDISA/RESENAB; then Read,
  Stat, Write and SetDate through *0x06000354; device byte 0x060473E4, present 0x060473E5). BUP_CHK.BIN (boot) reads it
  (0x06009DCC) or builds a fresh one (0x06004B1C). The versus roster is a byte a fighter at +0x16 (0x0601D7D2, 57 of
  them, 1 playable; the random pick at VSTART 0x06060844 walks the select grid 0x0601C182, 45 entries, and skips 0s
  unless 0x0601D6C0 is set); fresh: fighters 2-6 only; the load (0x06004F1C) refuses a roster byte outside 0-1 or a
  fighter 2-6 not 1. Credits at +0x3E8 (the published "Unl Credits" code, 0601DBA4).
- Other unlocks in the save: versus stages 0x0601D80B (16 bytes, 0-8 used; fresh: stage 0; story stage overlays set
  1-8; VSTART's stage select 0x06064938-0x0606497E skips a 0 unless 0x0601D6C0), endings seen 0x0601D81B (7, set by
  ENDING.BIN, which then sets 0x0601D7CE), and 0x0601D7CE, the option tier (OPTION.BIN 0x060607F6: more rows).
- The online disc (notes/design.md, Online saves): mkgh.py renames the save to GUARDIAN_ON (0x0601D5F0) and makes the
  fresh save store 1 for the roster, the stages, the endings and the option tier (FRESH_FILL, `mov.b r4,@r5` ->
  `mov.b r14,@r5`); VSTART's two stage-lock reads and OPTION's tier read are `mov #1` (UNLOCK_READS), so a save made
  before this has every stage and the tier too. Offline and in a session; the retail save is never read or written.
  No hook bytes.
  In a session every console plays the host's save and only the host's console writes it back (patches/common/
  lssave.h): mkgh.py points the literals for 0x06000358 and 0x06000354 in the save's Read and Write (0KRNL.BIN
  0x06009E68/74, 0x06009FD0/E4) and in BUP_CHK.BIN (+0x168/+0x178) at hook_bup_init_ptr and hook_bup_tbl. The BIOS's
  Init still runs; in a session the game then sees one internal device (its config 1 1 0 0 0 0) and a table into
  ls_bup, so BUP_CHK.BIN's checks, prompts and Read come out alike on every console.
- Soft reset: A+B+C+START on any seat's pad makes the running overlay return -1; 0KRNL then calls 0x06004A5A (from
  0x06004A46 or 0x06004830), which goes back to the title when 0x0601D7C8 or 0x0601D6C4 is set and else jumps through
  SYS_EXECDMP (Beetle, rig/lsharness.py --trap: PR 0x06004A4A at the title). It is not patched out: the overlays' own
  checks were not found. A session never carries it from a hook with LEAD bit 80 (its helper idles a leaving pad).
  An empty seat's ABSENT (FFFE) or SYNC pad is idle in hook_step: passed through, it is START A B C held.
- Vblank handlers: loads 0x060041A6/0x060041E4, play 0x060042DA/0x0600432E. In play the vblank-in runs 0x06005F30
  (VDP1 frame change), the pad step and 0x060095D8 (DMA) only when the main loop waits (bit 1 of 0x0601D6B4);
  otherwise it sets bit 7 (a drop). The vblank-out runs the frame's work (incl. GFS_NwExecServer 0x06012E7A and a
  slave job) and releases the main loop only after a step. Overlays end each frame with 0x060043DC (slave barrier
  0x06005B74, VDP1 end wait 0x06005F76, then the wait on bit 1). The vblank-in's 0x060095D8 starts the frame's SCU
  DMA lists and resets their pointers (0x06046BB8, 0x06046BBC).
- Slave jobs: a queue of 16-byte entries (function, r4, r5, r6) from 0x2601DFD8, write pointer 0x0601DFD0, read
  pointer 0x0601DFD4, each push rung through 0x21000000. The main loop pushes during its frame (sprites: 0x06010E68
  copies their parameters to `*0x06046BBC` first) and the vblank-out pushes more (0x06005F8A); the frame-end barrier
  pushes 0x0600A612, waits for the slave's reply in the master's FTCSR (0xFFFFFE11 bit 7) and resets both pointers.
  The pushes are not atomic, so two pushers at once (the main loop and a vblank-out) corrupt an entry.
- File loads: LOAD_FILE 0x06009124 blocks (no steps); 0x0600920C/0x06009262/0x060092C2 is a background read polled
  per step (VS, GAME, TVS, stage files). CD-DA play 0x06008714 and the sound bank load 0x06008A0C block.
- RNG 0x06012336 (`x = 5x + 0x3573`, state 0x0601D6A0), seeded at boot from the RTC; called only from overlays.
- 0x0601D6B8: stock, +1 per vblank-in (both handler sets, drops included); reset in VS (0x060631BC); read by the VS
  transition 0x06062754 (>= 48), HUD blinks in VS/GAME/TVS and ENDING 0x06060D54 (bit 5 moves an object).
- Story (GAME.BIN): 0x0601DD68 counts main-loop passes; 0x0601DD6D bit 2 / bit 3 is set while 1P / 2P sits at
  "You Lost..." (CONTINUE / TRY AGAIN / GIVE UP, the cursor wrapping, default CONTINUE; Start picks; the game waits
  for that player with no time limit, and the screen ignores input for its first ~30 steps); continues left at
  0x0601DBA4 (9). Between stages EXP.BIN (stat points) runs, and dialogue can end in a branch ("Go to a nearby small
  village" / "Go to the forest and rest", before STAGE-05).

## Modes and menus

- Versus: each pad joins with its own Start (row 1P-6P), Start again = ready; "Are you sure?" and the stage select
  take A. Story: 2P joins at Player Select with its own Start. Title "press start": any pad; title menu: pad 1.
- The pause keeps animating the "1P" marker and the HUD portraits (they mirror each fighter's pose).

## Bench (2026-11-21)

MiSTer as seat 2 (R11; its own disc online/SBGH, the branch's helper installed for the run), Mac Beetle rig as
seat 1 and host, and for versus 4 lsbots seats; delay 6. Referents: frames are the host's bundles; desyncs compare a
6-bit hash of the RNG state xor 0x0601D6B8 sent by each Saturn every 4th run; digests are SHA-1 over the bundles,
computed by each helper; stalls, drops (fields with the game's own drop flag, bit 7 of 0x0601D6B4, between two steps
less than 9 fields apart) and rx errors are each Saturn's own counts; held screenshots are MiSTer Main's and Beetle's
own, both consoles stopped at the same run by the host's hold file (`rig/hold.sh`), compared by `rig/pxdiff.py`.

| What | Measured |
|---|---|
| versus, 6 seats (MAC, R11, 4 bots) | setup rows 1P-6P, the MiSTer joined as 2P with its own Start; a six-fighter battle |
| versus consistency | 0 desyncs over 12182 frames; bundles 0-12599 digest 8af64021a340d7ee on the Mac, the MiSTer, BOT5, BOT6 |
| versus rate and link | 60 frames/s; Mac 360 B/s up 284 down, MiSTer 358 up 285 down |
| versus stalls / drops | Mac 57 / 58, MiSTer 62 / 28, rx errors 0 |
| story co-op (MAC + R11) | Han and Randy (2P, the MiSTer) fighting in stage 1; 0 desyncs; digests equal at every 600 frames to 0-43199 |
| story stalls / drops | Mac 256 / 85, MiSTer 28 / 30; 360 B/s up 241 down at 60 frames/s |
| input delay | 6 steps in 6 of 6 trials: Z sampled by the hook before run r, logical player 1 changed by run r + 6 |
| held, story dialogue (2 frames) | 0 of 71680 pixels differ (over 48 levels, after Beetle's 5-pixel border) |
| held, versus battle (3 frames) | 465, 538, 488 pixels, all inside scaled sprites (HUD portraits) on equal poses, HP and positions |
| held, co-op "You Lost..." | 1027 pixels, inside the scaled HUD portraits and the scaled "You Lost..." text |
| long versus (2026-11-21, 6 seats, 38 min) | frames 0-132394, 0 desyncs, no seat given up; digest 0-131999 ebb7273ef438dc4d on all 6 helpers |
| long versus, end held frame | 460 pixels, inside scaled sprites, as above |
| long story co-op (2026-11-21) | desync at frame 56748 after a continue; the MiSTer stopped stepping at run 66311 (Story co-op, below) |

The versus held frames are not pixel-identical. Every differing pixel is inside a VDP1-scaled sprite (the HUD
portraits are scaled copies of the fighters; the same poses sampled differently), and everything else, HP numbers
and positions included, matches; the game state agrees by the hash and the digests. This is read as MiSTer's and
Beetle's VDP1 scaling differing, which no frame with HUD portraits can avoid; not proven against a second MiSTer.

Before the hook fixes (commit "the consoles stay in one game state"), every MiSTer + Mac versus diverged at the
battle start; the cause was steps run twice after a stall (114 on the Mac, 72 on the MiSTer in one run).

Story co-op diverged at 0-43799: both helpers' lobbies hung up their links after 10 minutes with no POLL. Fixed in
the helper (461e614) and re-run: the 38-minute versus kept every lobby link, and with both consoles back in the
switchboard untouched each showed the other IDLE and left the lobby 10:00 after its Saturn's HELLO.

## Story co-op (2026-11-24)

The 2026-11-21 story desync and the MiSTer's freeze on "You Lost..." had one cause, in the hook's wait rather than in
story mode: the wait masks every interrupt, and the SCU keeps what arrived meanwhile.

- A wait of a field or more in the vblank-out pad read leaves a vblank-out pending. When the handler returns it runs
  again at once, with the main loop already released: its frame work runs a second time for one step, and its slave
  pushes (0x06005F8A) land in the middle of the main loop's own. A corrupted queue entry sent the slave to a CPU
  address error at 0x0601107E (the BIOS loop 0x0600094E) and the master waited at the frame-end barrier 0x06005B92
  for ever, its vblank-outs taking the drop path and sending nothing: the bench freeze.
- A vblank-in pending at the end of the wait, or one that falls due while the rest of the vblank-out runs, arrives
  inside the vblank-out while the main loop still waits on the frame before (bit 1 is cleared only at the end of the
  vblank-out). It took a step: the pad step and the step count went one frame ahead of the main loop on that console
  only (0x0601DD68, the main loop's pass count, one apart at the same run), and the game states parted.

The unfixed build also hung under jitter in the title menu (below), so neither is specific to story mode; why the
versus benches showed neither is not established. The fix is the vblank handler bullet under The hook.

Harness: Beetle in-process (`beetle_saturn_cart` None), a plain build of this disc (`mkgh.py --plain`) with the hook
plus a scratch block that, in place of the UART, takes each run's two pads from a table the driver writes, logs every
run and adds jitter: stalls of 1-N fields at random runs in the pad wait with every interrupt masked (a console waiting
for its bundle) and a busy loop up to B iterations there (a slow console). Both players play from the title by a script
indexed by runs (walk right, attacks, C through dialogue, Start for each "You Lost..."); the reference run records it
and the jittered runs replay it. Logged every run: the RNG state, 0x0601D6B8, the run, the overlay, a hash of the
globals 0x0601D6BC-0x0601DFC0, a hash of one 8 KB block of 0x06020000-0x06100000 and of low RAM (in turn). Referents:
the same runs of the run without jitter (the same build, the same script); the stalled fields are the scratch block's
own count. The block hash also differs, alone, for 0x0602C000 (not identified; the pad state ends just below it) and
0x06046000 (the DMA list pointers) in every jittered run, and for 0x06064000 (inside the overlay area) at four runs of
player select and, in the runs that reached it, at nearly every sample of the title and attract mode after the attract
movie: never followed by any other difference. What it holds there is not identified. The scratch block's tables
belong in the hook's bss: the attract movie wrote a canary at 0x06001C00-0x06001C3F (the master stack runs down from
0x06002000).

| Build, jitter | Measured |
|---|---|
| eefa48f, stalls <=30 fields at 20/256 of runs | hung at run 2822: slave at the BIOS's exception loop, master at 0x06005B92 |
| eefa48f, busy 20000 + stalls <=4 at 60/256 | globals split at run 690 (GAME.BIN's first steps), RNG at 698; hung at 737 |
| eefa48f, busy 50000 + stalls <=60 at 40/256 | hung at run 279 (title menu) |
| eefa48f, the same as the second, 737 runs | non-drop vblank-outs per step: 1 at 563 steps, 2 at 149, 3 at 24 |
| only the pending-vblank rule (no in_vbo), the second jitter | globals split at run 866, RNG at 2858 (20000 runs); stalls alone: 0 split in 20000 |
| this build, 3 jitters as above, 20000 runs each | 0 runs differ in RNG, 0x0601D6B8, run, overlay, globals or low RAM |
| this build, 130000 runs from the title: no jitter; stalls <=30 at 20/256 (158315 stalled fields); busy 20000 + stalls <=4 at 60/256 (76638); busy 50000 + stalls <=8 at 40/256 (91720) | 0 runs differ (all six values); the three replays' recorded scripts equal the reference's byte for byte; non-drop vblank-outs per step 1 at 129988 steps in every run, the reference included |
| this build, booted 510 fields later (armed at field 1736, not 1226), busy 20000 + stalls <=4, 30000 runs | 0 runs differ from the reference |

The 130000 runs: title, player select (Han and Ginjirou), STAGE-01 Awakening (tavern, town), its EXP screen, the
graveyard stages, the scene that ends in the branch choice ("Go to a nearby small village" / "Go to the forest and
rest", run 69960), EXP, STAGE-05 Powerless Resistance to run 130000; 4 "You Lost..." answered, 3 EXP screens, 7
overlay loads. 2P played until about run 35000: the script's directions had moved one "You Lost..." cursor to GIVE
UP before its Start. From here on a "You Lost..." player sends nothing but Start until it is answered, and each run
chose its presses from its own state (adaptive) rather than replaying the reference's; the recorded scripts then show
they all pressed alike:

| This build, the same three jitters | Measured |
|---|---|
| 130000 runs, co-op with continues as the game counts them | 0 runs differ in any of the six values, scripts byte-identical. Both players through STAGE-01, EXP, the graveyard and village stages, 9 continues, game over at run 86701 (OVER.BIN), SEGA/TRE screens, the title, the attract movie (DEMO.BIN, which runs its own vblank-in and the stock vblank-out: no steps for over 3000 fields, and a different number of vblank-outs in each run), the attract versus demo to 130000. 552024 / 395648 / 469237 fields for 158315 / 76638 / 91720 stalled |
| 150000 runs, co-op, the scratch block sets the continues left (0x0601DBA4) to 9 at every step | 0 runs differ, scripts byte-identical. Both players throughout: STAGE-01, EXP, graveyard, village stages, 33 "You Lost..." answered, the three-way branch ("Approach castle from the forest" / "... from the town" / "Avoid the battle in town", run 130680), both EXP screens, STAGE-09 Den of Thieves to 150000; 566327 / 400031 / 482095 fields for 182486 / 88389 / 105630 stalled |

Bench: MiSTer (R11, seat 2, NAS `online-test/SBGHT`, MGL `sb-ght.mgl`, both since removed; main's helper) and the Mac
Beetle rig (MAC, seat 1, host, no cart, rig/sbdiag.py with hold on desync), delay 6, session file, this build (match id
17A6CE89, Track 01 md5 27fd9deefbd545958af1bc2bf1e0db77). rig/gh6.py --boot: the Mac skips its movie, the MiSTer
plays its own; story: 1P Han (Mac), 2P Ginjirou (MiSTer, its own Start), then both walk and attack, each "You
Lost..." answered with that player's Start alone. Referents as in Bench (2026-11-21); continues used are 0x0601DBA4
(9 at the start) read on the Mac at the end; frames/s is the host helper's own 10-second figure.

| Session | Measured |
|---|---|
| C1 5F8D209F, story | 0 desyncs over 42914 frames; bundles 0-42599 digest 3b1c56fea8dabe0a on both; co-op to about frame 28000, when the rig's directions had moved both "You Lost..." cursors to GIVE UP (game over); then title and attract demo in lockstep; stalls / drops Mac 971 / 285, MiSTer 40 / 260; rx errors 0 / 2 |
| C2 BC73D3D9, story, 25.6 min of frames | 0 desyncs over 92346 frames; bundles 0-92399 digest c38fb38251cf3c22 on both; STAGE-01 to its EXP screen, 7 continues; 60 frames/s in 135 of 176 ten-second samples (0 in 15: the MiSTer's movie, loads); stalls / drops Mac 496 / 664, MiSTer 52 / 502; rx errors 0 / 0; held at run 92346 (EXP screen): 0 of 71680 pixels differ |
| V1 0B039963, versus 2 seats | Han vs Randy (the MiSTer, 2P by its own Start) in the Arena, then the result and player registration; 0 desyncs over 45777 frames; bundles 0-45599 digest 75b967c21d2bfbb4 on both; 60 frames/s in 64 of 95 samples; stalls / drops Mac 168 / 147, MiSTer 100 / 44; held (player registration): 0 pixels differ |
| C3 8B388805, story, 25.7 min of frames | 0 desyncs over 92566 frames; bundles 0-92399 digest 278e3363a1a92381 on both; STAGE-01 to its EXP screen, 6 continues; 60 frames/s in 139 of 175 samples; stalls / drops Mac 378 / 433, MiSTer 40 / 257; rx errors 0 / 0; held at run 92566 (EXP): 0 pixels differ |

Each co-op session reached only the end of STAGE-01 in 25 minutes (the rig's play is slow); the later stages, the
branch and stage loads after STAGE-01 are covered by the harness, not the bench.

## MACL (2026-11-24)

Built without `-mhitachi` (every build up to 53d2c65), the hook's two `mul.l` (0x06003664 in `rx()`, 0x0600389E in
`hook_step`) clobbered MACL inside the vblank interrupts with nothing saving it: the cause of the Bomberman 12-pad
crash (patches/bomberman/NOTES.md). Here it bites only on a dropped field, when a bundle completes in that vblank-out's
`rx()`; otherwise the main loop is parked in its frame-end wait. Not seen on any bench (drops 28-664 per session).

Harness as in Story co-op above, with a probe: a multiply at the top of `rx()` (as its bundle store does), every
vblank-out. 30000 runs each from the title through the story script, compared with a run without jitter (the runs
without jitter, either build, with or without the probe, are equal in all six values); "drops" is the hook's own count
(S.drops).

| Build, jitter | Measured |
|---|---|
| no `-mhitachi`, probe, busy 20000 + stalls <=4 at 60/256 (7074 drops) | RNG split at run 7559, globals at 8679, low RAM at 19530, another overlay at 28330; 22440 runs differ in RNG |
| `-mhitachi`, probe, the same jitter (5655 drops); stalls <=30 at 20/256 (1195); busy 50000 + stalls <=8 at 40/256 (9632) | 0 runs differ in RNG, 0x0601D6B8, run, overlay, globals or low RAM |
| no `-mhitachi`, no probe, busy 20000 + stalls <=4 at 60/256 | 0 runs differ: the build's own multiplies did not hit a window in 30000 runs |
| `-mhitachi`, no probe: no jitter; busy 20000 + stalls <=4 at 60/256; busy 50000 + stalls <=8 at 40/256 | 0 runs differ |

Bench: MiSTer (R11, seat 2, NAS `online-test/SBGHM`, MGL `sb-ghm.mgl`, both since removed) and the Mac Beetle rig (MAC,
seat 1, host, no cart, rig/sbdiag.py with hold on desync), delay 6, session file, the `-mhitachi` build (match id
A06F0BFF, Track 01 md5 2aa9b1f2a79adbaa73ebd2c7440c623a), rig/gh6.py --boot. Referents as in Bench (2026-11-21).

| Session | Measured |
|---|---|
| C1 4C0BC92F, story co-op, 10 min | 0 desyncs over 36959 frames; bundles 0-35999 digest e2f7c7d3173e2b9b on both; 60 frames/s; stalls / drops Mac 132 / 147, MiSTer 14 / 106; rx errors 0 / 0; held at run 36959 (STAGE-01, both fighting): 102 of 71680 pixels differ, all inside the two scaled fighters on equal poses, HP and positions |
| V1 3D62EAE1, versus 2 seats, 10 min | 0 desyncs over 35002 frames; bundles 0-34199 digest df4f04b94c878816 on both; a battle (Han over Randy), then the versus score screens; 59 frames/s; stalls / drops Mac 103 / 627, MiSTer 89 / 582; rx errors 0 / 0; held at run 35002 (score table): 0 pixels differ |

## On a modem line (2026-11-25, the v3 wire)

Mac rig, rig/realsat.py: two Satiator-menu players in Beetle (SMPC core), both calls through `dlink.py --line` and
`--drop-on-boot 22`, room started from the companion page, rig/gh6.py on SAT1 and taps on SAT2, 10 min of play; the
spell is both lines' one-way time raised for 20 s. Delays are the host helper's, digests SHA-1 over the bundles on
each helper.

| Line model | Story co-op | Versus |
|---|---|---|
| 14400,15 | delay 9-10, spell -> 25, back to 10 after 11 s; 60 frames/s; 0 desyncs; digests equal | 9-11, spell -> 25, back to 10 after 11 s; 60; 0 |
| 14400,60 | 15-18, spell -> 30, back to 15 after 18 s; 60; 0 | 15-18, spell -> 30, back to 15 after 11 s; 60; 0 |
| 2400,120 | every 5th run, delay 30 (cap); 58 median; 0 | the same; 58; 0 |
| 14400,60, the NAS disc A06F0BFF (v1) | | delay 6, 28 frames/s, 6468 stalls |

After CONNECT the game sends only SNDOFF/SNDON and SSHOFF/SSHON (SMPC 07 06 03 02); no NetLink power cycle, no UART
access.

## Installed (2026-11-25, the v3 wire)

- NAS `Saturn/online/SBGH/` and `device-sdcards/satiator/real-hw-test-20261124/online/SBGH/`: Track 01 md5
  43e82aad213e73804d36fad28245b5cb, match id 928528A2. The ones before (9e6b22c8..., match id A06F0BFF) and the cue
  (unchanged) are in `/volume1/games/sb-backup-ghmega-v3/{mister,rhw}/SBGH/`.
- The helper did not change; nothing installed on the MiSTer or the DreamPi.

## Installed (2026-11-24, MACL)

- NAS `Saturn/online/SBGH/`: Track 01 md5 2aa9b1f2a79adbaa73ebd2c7440c623a (match id A06F0BFF, the `-mhitachi` hook;
  byte for byte the Track 01 benched as SBGHM), switchboard from this branch (main's). The one before
  (27fd9deefbd545958af1bc2bf1e0db77, match id 17A6CE89) and the cue are in `/volume1/games/sb-backup-macl/SBGH/`, the
  one before that in `/volume1/games/sb-backup-ghcoop/`. The cue did not change. The MiSTer reads the new Track 01
  through its mount (same md5).
- The helper did not change; nothing installed on the MiSTer or the DreamPi.

## Open

- Saves still differ per console apart from the key config and, on the online disc's fresh saves, the roster: options
  (read at boot) could desync two consoles until the session plays the host's save (above). A save written during a
  session stores the forced key config, to the console's own GUARDIAN_ON.
- The unlocked roster is not yet run on the bench: test_hook's test_a_fresh_online_save_has_every_fighter, and the
  versus select.
- The save-device prompt and movie are answered per console before lockstep; a console that never skips its movie
  holds everyone at the title until it ends.
- Real Saturn: not run (the v3 wire: the rig's line model only). What the SCU holds across a masked wait (one vblank-in
  and one vblank-out, delivered when the wait ends, the vblank-in first), VDP1 scaling and CD timing are measured only
  on Beetle and the MiSTer core.
- Ten-minute idle: a relayed (two-player XBAND) game still drops its other lobby links after ten minutes.
