# DoDonPachi (Japan): can it get a two-player co-op lockstep hook?

Disc: DoDonPachi (Japan) T-14419G V1.002 (19970804), NAS `roms/sega/saturn/2_SHMUP/DoDonPachi/` (Track 01 data md5
52a1db1f0a2f60b8dc19e96a0ef39203, 12 CD-DA tracks). First read `00AAAAAA.BIN` (180,976 B, md5
212c0808a04506115e832bc72ecf78a5, at 0x06004000); the game is `01AAAAAA.BIN` (683,020 B, md5
9186e76b2056fd7a690a47c1a9952031, also at 0x06004000). The hook, the disc builder and the tests are built (Build,
below); nothing has run on a bench yet.

## Build

```sh
./build.sh                                                            # build/hook.bin (HARNESS=1: build-harness/)
/usr/bin/python3 -m unittest -v test_ddp && /usr/bin/python3 prove_fail.py            # host cc only
DDP_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_ddp      # + the stock executables and both discs
HARNESS=1 ./build.sh && DDP_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook   # rig/lsharness.py (Beetle)
/usr/bin/python3 -I mkddp.py "SRC.cue" OUT --name SBDDP --lib DIR     # lockstep layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBDDP.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save DODONPAC_ON:002FC000:1C0 --game-id A278D664
/usr/bin/python3 ../../mkonline.py SBDDP "SRC.cue" OUTDIR --lib DIR   # both steps, as a release disc
```

mkddp.py --plain boots the stock layout with the grown IP as the system IP (no modem; the hook plays as the stock
game), for one-console probes and rig/lsharness.py. Rooms give DODONPACHI 2P two lockstep seats, 2-byte pads, delay 6
(helper ROOM_GAMES); the title does not wait for START. The Aether feed's display name is to be "DoDonPachi (Aether)"
(not in mkaether.py DISPLAY_NAMES yet).

### The disc

Every stock sector of Track 01 stays where it was. The stock root becomes the game directory DD/; after the last data
sector come the path tables, a one-sector root (`0` = LOADER.BIN, FLD_KNL.BIN, DDIP.BIN, XBMAP.BIN, DD/, DDINFO/,
XBAND/), DDINFO/ and XBAND/. Track 01 grows, so the audio tracks move by as many sectors, and the 12 DD/ records that
point past Track 01 (ZBGM00-ZBGM12, the CD-DA as files) move with them; the game plays its music by track number
(CDC_CdPlay type 2, 0x060237DE), so they are cosmetic. DDIP.BIN is the IP grown to 0x2000 bytes (size field 0x127C ->
0x2000) with the hook at +0x1300 and the jsr literal IP+0xFB4 -> hook_boot. 00AAAAAA.BIN (DD/'s first file: FLD_KNL
loads it; it loads 01AAAAAA.BIN by name) changes only in its backup RAM check's save name (0x06004D38). 01AAAAAA.BIN is
patched in place:

| 01AAAAAA.BIN literal | stock | hook |
|---|---|---|
| 0x06004024 | 0x0601F260 (crt0 -> main) | hook_main |
| 0x0601F4C4 | 0x0601F9B0 (the main loop's first call) | hook_step: the step |
| 0x06024510 | 0x06023F74 (the frame's background-read poll) | hook_poll |
| 0x060240D8 | 0x06000358 (BUP_Init) | hook_bup_init_ptr |
| 0x060241B0, 0x060242E0, 0x06024358 | 0x06000354 (BIOS BUP table) | hook_bup_tbl |
| 28 pool words (mkddp.py PER_LITS) | 0x06005718 (SGL's Smpc_Peripheral) | hook_per |

and the save name at 0x06022DB0, DODONPACHIS -> DODONPAC_ON. 01ABCDEF.BIN (the vertical game) is stock.

### The hook (DDIP.BIN tail 0x06003300-0x06003F14; bss 0x06002100-0x06002204; save 0x06002300; mailbox 0x06003FF8)

- Boot (IP+0xFB4): zeroes its bss, takes START's seed and the session seed, moves the shared save from its staging
  0x002FC000 to 0x06002300 (block 492 B, ending before 0x06002500), enters 00AAAAAA.BIN.
- hook_main (01AAAAAA.BIN's crt0): in a session zeroes the RAM the loader's movie left (0x060C3D8C-0x060FFC00 and low
  RAM), as alike on every console; offline it only enters main.
- Lockstep starts at the main loop's first pass in 01AAAAAA.BIN; each console plays its own boot and Atlus movie before
  it. Arming sets P2's record index 0x060BFD30 to 1, the table RNG's index 0x06016370 and slRandom's state from the
  session seed, installs SGL's idle callback (gbr+972) to read the FIFO through slSynch's wait (LS_READ2), and patches
  (put back when the call drops): the A+B+C+Start reset off (0x060231A0 `bf` -> `nop`) and OPTION's switch to the other
  executable off (0x06022B1C `mov #1,r10` -> `mov #0,r10`).
- The step (hook_step, before the state machine 0x0601F9B0): this console's pad (port 1's first record, else port 2's,
  wire layout `R L D U St A C B | R X Y Z L 0 0 0`) goes up, the bundle comes, then two records are built, P1 as
  record 0 and P2 as record 1, data/push/pull as SGL's own update makes them from the last step's pads. Every game read
  of SGL's records goes through hook_per, so the session's records are what the game reads all frame, and SGL's
  interrupt-time refresh of its own records never reaches it.
- hook_poll: the frame's poll of the background read runs until 0x060BB400 clears, so a read ends in the frame it is
  first polled on every console (the FIFO is read meanwhile).
- Check: the RNG index, the main loop's count 0x06015272 and a sum over both players' work 0x060C0040-0x060C01BF.
- Saves: lssave.h behind the BIOS table (Stat, Write, Read, Dir, Verify, SetDate), as Batsugun's, Verify with its own
  entry.
- Sizes: code 3092 of 3320 bytes (HARNESS 3152), bss 260 of 512.

### Tests (run here, host only)

- test_ddp.py Logic: padmap (3,005 records over 8 ids: no record goes up as FFFF/FFFE or with bits 0-2, each as the
  buttons the game reads; DDP_ALL=1 all 65,536), edges (400 steps: both records are what SGL's update 0x060084BA would
  hold), wire (each step's packet decodes in the helper's LsUpParser to its run and pad), bundle (200 runs of the
  helper's encoder, pads with bits 0-2 among them, give both records), check.
- test_ddp.py Source: the step's order, a lost call disarms, hook_per is the session's records only in a session, P2's
  index at arming, the session patches agree with mkddp.py, hook_poll repeats the poll, hook_main zeroes only in a
  session, mkddp.py's stock targets are hook.c's, Verify's entry, the save layout across hook.c, hook.ld, mkddp.py and
  mkonline.py.
- test_ddp.py Disc (retail image; the XBAND files a stand-in unless DDP_LIB): every pool word holding 0x06005718 at
  0x06010000 or above in the stock 01AAAAAA.BIN is in PER_LITS, and the one below is SGL's own writer; each literal is
  the pool word its call site loads; no pool word in 00AAAAAA, 01AAAAAA or 01ABCDEF points into the hook homes; the ZBGM
  records keep their offset into their tracks; DD/ is the stock tree and the path table lists it; 01AAAAAA.BIN differs
  only at the literals and the save name, 00AAAAAA.BIN only at the save name; 01ABCDEF.BIN and 01ATLUS.CPK are stock;
  the IP carries the hook and the jsr, the rest stock.
- prove_fail.py: 34 mutations, 0 survived.
- A release-style disc (mkonline.py SBDDP with saturn/reference's XBAND files, Track 01 6448cc4dd63bacac5a451878f35337cd)
  carries match id A278D664 and title DODONPACHI 2P (test_manifest.Built OK).
- test_hook.py (Beetle, rig/lsharness.py game `ddp`) and rig/lsroom.py `--game ddp`: written, not run.

## Verdict

**Feasible, with caveats.** The game is a GCC program on SGL with one main loop that runs the state machine once per
pass, so one literal gives a per-frame step with the plain C convention. Its RNG is Cave's table RNG with a one-byte
index and no seed from time; slRandom is never called by game code. Disc reads during play exist (a background read
polled once a frame, gating stage and boss code), and one literal makes them finish in the frame they are first polled.
The caveats:

1. **No single pad read.** The game reads SGL's records directly in 28 places (pool words of `Smpc_Peripheral`). All of
   them are redirected through one hook variable (a static census proves none is missed), so the cost is literals, not
   risk. P2 is "the first connected record after record 0" (0x06050208, every frame); a session's records make it
   record 1.
2. **The vertical game is offline only.** OPTION's display mode re-runs the other executable (01ABCDEF.BIN, the tate
   build, by file id 4) from a stub at 0x00200000: where the horizontal game opens G08/G10/G12 (ids 20-22) the vertical
   one opens R12/R13/R14 (ids 35-37), files of the same sizes, so R00-R14 are the rotated art. A session holds the horizontal game: the
   switch is patched off while armed, and the option shows the new value without taking effect. Supporting tate online
   means the same patch at 01ABCDEF.BIN's addresses.
3. **Options come from the save.** Difficulty, extends and the rest are save bytes; every console must play the host's
   online save (lssave.h does).
4. **Blocking stage loads with the call up.** Stage starts read whole files (GFS_Fread loops) with no FIFO reads, as
   Batsugun's do. Bench check: no rx_bad across a stage change on a modeled line.

## Game facts (stock disc)

- **Boot.** IP size 0x127C (IP+0xE0), first read 0x06004000 (IP+0xF0). The IP's own code (0x06002EA0) installs
  vblank handlers, builds a VDP1 list (work RAM 0x06003270-0x060032E7), removes the handlers and `jsr`s through the
  literal at IP+0xFB4 (0x06002FB4 = 0x06004000). 00AAAAAA.BIN (SGL crt, main 0x0600503C) checks backup RAM for
  `DODONPACHIS`, plays 01ATLUS.CPK, then 0x06004F94 copies a 0x200-byte stub to 0x00200000, loads 01AAAAAA.BIN by name
  to 0x00200800, masks interrupts and jumps to the stub, which copies it to 0x06004000 and runs it.
- **01AAAAAA.BIN.** SGL crt; main 0x0601F260 clears its bss 0x060AAC10-0x060C3D8C and 0x060FFC00-0x060FFFFF, then
  0x0601F2B4: init, the initial loads (0x0601F5D4, GFS_Init with 24 files and a 39-record directory table), and the main
  loop 0x0601F3D6:
  - 0x0601F9B0, the state machine (flags in `*0x060AD1F4`)
  - 0x0602435C, the frame update: copies record 0's data and push to 0x060BE82A / 0x060AD1A6, then ~30 object and
    system updates, the background-read poll 0x06023F74 and P2's record index 0x06050208
  - 0x06015272 += 1
  - 0x060230C0, the A+B+C+Start check
  - 0x06023F1C (tray open -> the BIOS CD player), slIntFunction(0)
  - slInitSynch (waits for the vblank-in flag, then slSynch)
  - 0x060236B8, 0x06023954: sound and CD-DA requests
  slSynch has 12 other callers: fixed waits of one or two fields in scene changes, no loop.
- **Libraries.** SGL ("Ver-2.10", FLIRT sgl300/sgl302j: slSynch 0x06004676, slRandom 0x0600476C), GFS_SGL 2.11
  (0x060A1750-), CDC; SBL BUP through the BIOS (lib 0x002F8000, work 0x002FC000).
- **Interrupts and the slave.** SGL's vectors only; no game function per vblank. The slave SH-2 is SGL's (only SGL code
  writes 0x21000000).

### Pad read

- SGL refreshes its records (`*0x06005718` = 0x06005954, 0x18 bytes each: id +0, data +2, push +4, pull +6, active
  low) from SMPC in its interrupt work; push/pull come from 0x060084BA: `push = ~(old & ~new)`, `pull = ~(~old & new)`.
- The game reads them directly through 28 pool words (and SGL's own code through one more, 0x060052EC). Every read
  uses record 0 (P1) or record `*0x060BFD30 * 0x18` (P2), fields +0, +2 and +4.
- P2's index (0x06050208, every frame from the frame update): the first record from 1 to 14 whose id is not 0xFF, else
  15 (port 2's). A tap on port 1 makes P2 its second connector.
- Start on a record's push joins that player (P1 0x060452DC, P2 0x06045428), as the arcade's 1P/2P START.
- 0x060230C0: A+B+C held (`data & 0x700 == 0`) and Start pressed on P1 or P2 -> back to the title (reloading), or the
  CD player when the state machine's flag 0x80000000 is set.

### RNGs and time

- **The table RNG** (Cave's): 0x0604D054 and its kin (0x0604D074, 0x0604D098, ... 0x0604D22A, 0x0605C528, 0x06066C9A,
  0x060788B6) return `table[++index]` (tables 0x06016374, 0x06016474, 0x06016574, 0x06016634, 0x06019608, masked to
  their sizes); the index is one byte, 0x06016370, in 01AAAAAA.BIN's data (so equal at load on every console), never
  set from a timer. 127 sites call 0x0604D054.
- **slRandom** (0x0600476C, state 0x060FFF3C) is advanced by every slSynch; no game code calls it or reads its state.
- **No RTC read** in game code (SetDate for saves only). Game code reads no SGL frame counter (no reference to
  0x060FFC12/13 outside SGL and the movie library).
- **Native state with CD timing:** the background read's flag 0x060BB400 (below); CD-DA requests (0x06015294,
  0x06015295, 0x060BE590, 0x060C0358) are made by game logic and acted on after slSynch. The BGM code waits for
  0x060BB400 to clear before starting a track.

### Disc reads

- **Blocking:** 0x06023FD0 / 0x0602402C (GFS_Seek / GFS_Fread, five tries, then the CD player) and GFS_Load; scene
  and stage starts (0x0601F5D4, 0x060231EE, 0x0603D990-0x0603DED4, 0x06044930, 0x06045E90, ...).
- **Background:** 0x06023F44 (GFS_NwFread, sets 0x060BB400) from 30 sites in play (0x06023A42, 0x0602484A,
  0x06040AF2-0x06043CF8, 0x06044C96-0x06045144); 0x06023F74 (GFS_NwExecOne, once a frame from the frame update) clears
  the flag when done. Play code gates on the flag (0x06044808 skips its work until done; 0x06044D56, 0x06044E50;
  the BGM start 0x0602381A), so its frame depends on the drive. hook_poll makes it the first poll's frame.
- STM is not linked; no other Nw* call.
- The directory: GFS ids are record numbers (`.` 0, `..` 1, 00AAAAAA 2, 01AAAAAA 3, 01ABCDEF 4, ..., R14 37); the
  39-record table holds ids 0-38, so of the ZBGM records only ZBGM00 (by track number, unused).
  DD/ keeps the stock directory sector, so every id is the stock one; GFS_Init reading DD/ as the boot directory is
  Batsugun's bench check too.

### Hook space and entry

- **The IP can grow.** Raising IP+0xE0 from 0x127C to 0x2000 loads 0x06002000-0x06003FFF; IP bytes 0x127C-0x1FFF are
  zero now. The IP's boot code uses 0x06003270-0x060032E7 as work RAM, so the hook starts at 0x06003300: 3,320 B to the
  mailbox (0x06003FF8). The survey's 3,460 B counted from 0x0600327C.
- **bss and the save:** the IP's security code from 0x06002100, dead once the IP jumps, below 0x06002500: 01AAAAAA's
  main stores 0x060007F0 there (0x0601F2EE; nothing reads it back in 01AAAAAA). Aether's cheat block (0x06002580) and
  in-game-reset stub (0x06002800-0x06002D47) are past it.
- No pool word in 00AAAAAA, 01AAAAAA or 01ABCDEF points into 0x06002100-0x060024EF or 0x06003300-0x06003FFF (test_ddp
  Disc). The fill test is a bench check.
- Entries are plain GCC calls (r8-r14 kept, MACH/MACL free), built without `-mhitachi`: the replaced calls are GCC
  code's calls of GCC functions.

### Saves and unlocks

- BUP name `DODONPACHIS`, comment `ﾄﾞﾄﾞﾝﾊﾟﾁ` (0x06022FFC), 0x1C0 bytes, RAM image 0x060BE5B0. Contents: 10 option
  bytes (two sets of five: one per game mode, flag 0x06015284; defaults 01 00 02 02 00 00 00 00 04 00), two rank tables
  of 60 bytes (five BCD scores, stages, names), a byte sum at +0x1BF (+8). Byte 9 of a fresh save is the BIOS's
  mono/stereo setting (0x06005D58), read by the sound code only.
- Calls (01AAAAAA): BUP_Init before each operation (0x060240A0: lib 0x002F8000, work 0x002FC000); Load 0x060242E8 (Dir
  on device 0 then 1, Read); Save 0x060241B8 (Stat both, Dir, Write through 0x060240E4 with SetDate when the date is
  0, then Verify).
- Loads at boot (0x0602043A) and before a game (0x0603AFD6); writes when leaving OPTION (0x06022B28) and after a
  ranking (0x06030934). A bad sum makes the defaults.
- **Unlocks: none found.** The save holds options and rankings only. Aether's CHEATS.PAK record for T-14419G
  (tools/data/cheats/CHEATS.PAK in the Aether repo) has unlimited lives, unlimited bombs and invincibility for each
  player (P1 0x060C0060 / 0x060C0062 / 0x060C0044, P2 0xB0 on), no unlock code. So the online save needs no `--save-default`: a host
  with no online save shares "none" and every console builds the same defaults (byte 9 aside, which is audio only).
- The disc never touches the retail save: DODONPAC_ON is its own name, in 01AAAAAA.BIN and in 00AAAAAA.BIN's backup RAM
  check (0x06004D44, before the session, on each console's own backup RAM). That check reads, and can format an
  unformatted device (0x060048D8) or delete one copy when both devices hold the save (0x06004B54) after its own
  screens; with the modem in the cartridge slot only the internal device exists.

### Two players

- Arcade simultaneous co-op: P1 is record 0, P2 the first connected record after it. P2 joins with Start on their own
  pad, mid-game as in the arcade. The screens after Start (ship and shot type in the arcade), credits and continues:
  not traced (bench).
- In a session every console holds two records (ids 0x02), so the game sees two pads on every console, and a console
  with one pad plays P2 like any other.

## Determinism risks, ranked

1. **Options per console**: the host's save fixes them (lssave.h).
2. **A missed reader of SGL's records**: the census is static (pool words loaded by `mov.l @(disp,pc)`); a read through
   a computed pointer would not show. The rig A/B under jitter is the check.
3. **The loader's leftovers**: 01AAAAAA.BIN sees whatever 00AAAAAA.BIN's movie left above its bss and in low RAM;
   hook_main zeroes both in a session. Offline the game runs as stock.
4. **CD-DA and sound state**: native, acted on after slSynch; the rig counts 0x060BE590 and 0x060C0358 as state and
   watches them.
5. **Tray open / disc change** go to the CD player, as on the stock disc.

## Bench checklist (in order; none run yet)

Mac Beetle rig (no cart, `beetle_saturn_cart` none), then the MiSTer. Each step names its referent.

1. **Plain boot.** `HARNESS=1 ./build.sh`; `rig/lsharness.py ddp PLAIN.cue OUT --offline 3600 --peek 06003300:16` on
   a `mkddp.py --plain` disc: the Atlus movie, the logos and the title come up as on the stock disc (screenshots
   against a stock run), and the hook's first 16 bytes are still the build's.
2. **Hook homes.** Fill 0x06002100-0x060024EF and 0x06003F14-0x06003FF7 with a pattern at the title, play the first
   stage and a continue: no word written, screenshots and DDP_LOGIC equal to the run without the fill (the method in
   patches/radiant-silvergun/NOTES.md, Hook homes). Also whether anything reads 0x06002500.
3. **The redirect, no session.** The plain disc idles into the attract demo and plays a stage with scripted pads:
   screenshots equal to the stock disc's at the same fields (hook_per is SGL's records; hook_step and hook_poll pass
   through).
4. **test_hook.py**, `DDP_CUE=... /usr/bin/python3 -m unittest -v test_hook`: fast line, slow line, waits, the
   two-console A/B (DDP_LOGIC equal at every one of 6000 runs, one console with cache data_only and 40% jitter),
   A+B+C+Start, and the save cases. Calibrate ddp_bits' menu timings from the screenshots first (the script must reach
   a stage with both ships). If the A/B differs, `--dump-at` the first differing run and localise before widening
   DDP_NOISE: a byte goes into the noise list only with the code that writes it named.
5. **Longer A/B**: a stage clear, a boss (the background reads 0x06044C96-), game over with name entry, in each
   difficulty, from the host's save setting each.
6. **P2 and credits**: seat 2 joins mid-stage with Start; note whether the game counts credits and what a continue
   asks for; whether the attract demo starts while a seat waits at the title (TITLE_START is not set for DODONPACHI 2P).
7. **OPTION's display mode in a session**: changing it and leaving OPTION stays in the horizontal game on both
   consoles; offline it still switches to the vertical game.
8. **The lockstep layout** (`mkonline.py SBDDP`): boot through the switchboard on the rig (rig/macemu.py): FLD_KNL loads
   DD/00AAAAAA.BIN, the movie plays, 00AAAAAA finds 01AAAAAA.BIN by name in DD/, the game finds its files by id (the
   GFS "/" is the boot directory), the CD-DA plays (stage 1's music and the title's), no CD-player exit.
9. **Room**: `rig/lsroom.py run OUT --game ddp --players 2 --line 14400,15 --mixed SAT2 --line2 14400,60`: desyncs 0,
   bundle digests equal on both helpers, no rx_bad across a stage change, frames/s per phase.
10. **Saves on a room**: the host's DODONPAC_ON options (a difficulty) show on the guest; the guest's backup RAM md5
    unchanged after the session; the host's written back only when the game writes (leaving OPTION, a ranking); the
    retail DODONPACHIS untouched on both.
11. **MiSTer + Mac** session (the NAS disc), then real Saturns, with the CD-DA music and the call up.

## Effort

Done here: hook.c, mkddp.py, the registration, test_ddp/prove_fail and the rig tests (written). Left: one bench day
for steps 1-10 (ddp_bits' calibration first), then a MiSTer + Mac session. Tate online is a second set of the same
literals at 01ABCDEF.BIN's addresses and a per-executable address table in the hook (~0.5-1 day, and more hook room).
