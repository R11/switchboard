# Guardian Heroes (USA): six players online from the offline multitap read

Disc: Guardian Heroes (USA) MK-81035 V1.002 (19960328), NAS `roms/sega/saturn/Guardian Heroes/` (Track 01 data, 23
CD-DA tracks). No XBAND files on the stock disc. Final online disc: NAS `Saturn/online/SBGH/SBGH.cue` (match id
37B3D52C, Track 01 md5 063f32baebeff5bc51a8d2eb671c7f54), MiSTer MGL `/media/fat/netlink-mgl/sb-gh.mgl`.

## Build

```sh
./build.sh                                                            # build/hook.bin (lobby-saturn-build image)
/usr/bin/python3 -I mkgh.py "SRC.cue" OUT --name SBGH                 # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBGH.cue SB --dial '#199#' --wait '#099#' --mailbox 060033FC
```

`--mailbox 060033FC` is required: the game's first file covers the default 0x06005FFC (see the switchboard commit).
A session file names the disc's match id, the seats and `"pad": 2`:
`{"game": "37B3D52C", "seats": ["MAC", "R11", "BOT3", "BOT4", "BOT5", "BOT6"], "delay": 6, "pad": 2}`.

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

## The hook (GHIP.BIN tail, 0x06003400-0x06003BF4; mailbox 0x060033F8/0x060033FC)

- Boot (AIP jsr): zeroes 0x0601D6A4-0x06100000 and low RAM below the stack, as a cold boot leaves it; the game reads
  some RAM it never writes, and after a launch that RAM held the switchboard.
- srand: START's seed `4C53 <seats> 02` in the mailbox makes a session of 1-6 seats seeded with the session seed
  (the same on every seat); otherwise the RTC seed, as stock.
- Lockstep starts at the first overlay after the movie (the title), where the RAM clear after the movie already was.
  Before it each console answers its own save-device prompt and skips its own movie with its own pad: the prompt
  runs game steps (66 when answered at field 960 in Beetle), the movie none, and a console without a backup cart
  (the MiSTer) has no prompt at all.
- Per game step: the next run's pad goes up (6 bytes) and its bundle is awaited in the vblank-out pad read, after
  the frame's step and before the main loop is released, with every interrupt masked; the pad step fills a
  six-player tap with `seats` pads, forces the key config and counts 0x0601D6B8.
- A vblank-in taken with no completed main-loop frame since the last step (latched while a wait masked interrupts)
  is not a step: no bundle, no pad step.
- 0x0602BF35 (pad reads skipped after a PER init) and 0x0601D6B8 count steps in a session, not fields.
- GFS_NwFread in the background read 0x06009262 completes before it returns in a session.
- A lost call plays on with the real pads.

Key config: every step, before the pad step, the hook writes the identity mapping (button k to action k, 8 bytes
for each of the 6 players at 0x0601DB2C), which is what the game's own initializer 0x06004C34 writes for a new
save. Each console's own save mapping is ignored for the session; a change in the options screen is undone at the
next step.

Pads and bandwidth: 13 bits per pad, sent as 2 bytes. Up: 6 bytes per step (360 B/s at 60 steps/s). Down: a bundle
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
- Vblank handlers: loads 0x060041A6/0x060041E4, play 0x060042DA/0x0600432E. In play the vblank-in runs 0x06005F30
  (VDP1 frame change), the pad step and 0x060095D8 (DMA) only when the main loop waits (bit 1 of 0x0601D6B4);
  otherwise it sets bit 7 (a drop). The vblank-out runs the frame's work (incl. GFS_NwExecServer 0x06012E7A and a
  slave job) and releases the main loop only after a step. Overlays end each frame with 0x060043DC (slave barrier
  0x06005B74, VDP1 end wait 0x06005F76, then the wait on bit 1).
- File loads: LOAD_FILE 0x06009124 blocks (no steps); 0x0600920C/0x06009262/0x060092C2 is a background read polled
  per step (VS, GAME, TVS, stage files). CD-DA play 0x06008714 and the sound bank load 0x06008A0C block.
- RNG 0x06012336 (`x = 5x + 0x3573`, state 0x0601D6A0), seeded at boot from the RTC; called only from overlays.
- 0x0601D6B8: stock, +1 per vblank-in (both handler sets, drops included); reset in VS (0x060631BC); read by the VS
  transition 0x06062754 (>= 48), HUD blinks in VS/GAME/TVS and ENDING 0x06060D54 (bit 5 moves an object).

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
| long story co-op (2026-11-21) | desync at frame 56748 after a continue; the MiSTer stopped stepping at run 66311 (Open) |

The versus held frames are not pixel-identical. Every differing pixel is inside a VDP1-scaled sprite (the HUD
portraits are scaled copies of the fighters; the same poses sampled differently), and everything else, HP numbers
and positions included, matches; the game state agrees by the hash and the digests. This is read as MiSTer's and
Beetle's VDP1 scaling differing, which no frame with HUD portraits can avoid; not proven against a second MiSTer.

Before the hook fixes (commit "the consoles stay in one game state"), every MiSTer + Mac versus diverged at the
battle start; the cause was steps run twice after a stall (114 on the Mac, 72 on the MiSTer in one run).

Story co-op diverged at 0-43799: both helpers' lobbies hung up their links after 10 minutes with no POLL. Fixed in
the helper (461e614) and re-run: the 38-minute versus kept every lobby link, and with both consoles back in the
switchboard untouched each showed the other IDLE and left the lobby 10:00 after its Saturn's HELLO.

## Open

- Saves still differ per console apart from the key config: options and unlocks (about 0x0601D7C0-0x0601DBD0, read at
  boot). Two consoles with different unlocked characters or options could desync. A save written during a session
  stores the forced key config.
- The save-device prompt and movie are answered per console before lockstep; a console that never skips its movie
  holds everyone at the title until it ends.
- Real Saturn: not run. The SCU latching a vblank-in across a masked wait, VDP1 scaling and CD timing are measured
  only on Beetle and the MiSTer core.
- Story co-op after a continue: in a 2-seat session (Mac Han, MiSTer Randy) the state hashes split at frame 56748,
  between Randy's first continue (seat 2's Start near frame 47800) and his second "You Lost..." (on screen by 60813),
  with equal bundles (digests equal to 0-65999); both consoles stalled more than usual in the 10 s before. A MiSTer
  shot near frame 63000 still matched the Mac's 60813 (HP, cursor, continues). At run 66311 the MiSTer froze on
  "You Lost..." sending nothing (not the hook's wait, which repeats its pad), holding the host. Not localised.
- Ten-minute idle: a relayed (two-player XBAND) game still drops its other lobby links after ten minutes.
