# Batsugun (Japan): can it get a two-player co-op lockstep hook?

Disc: Batsugun (Japan) T-20605G V1.001 (19960912), NAS `roms/sega/saturn/2_SHMUP/Batsugun (Japan)/` (Track 01 data md5
f926cebcc89bc05f85133987c2dde2da, 33 CD-DA tracks). First read `00BT.BIN` (688,488 B, md5
ac2f3a610b3b6e8c27fdc8852a6cda67, loaded at 0x06004000). The hook, the disc builder and the tests are built (Build,
below); nothing has run on a bench yet.

## Build

```sh
./build.sh                                                            # build/hook.bin (HARNESS=1: build-harness/)
/usr/bin/python3 -m unittest -v test_bats && /usr/bin/python3 prove_fail.py           # host cc only
BATS_CUE="SRC.cue" BATS_LIB=<Sega's XBAND files> /usr/bin/python3 -m unittest -v test_bats   # + both discs
HARNESS=1 ./build.sh && BATS_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook   # rig/lsharness.py (Beetle)
/usr/bin/python3 -I mkbats.py "SRC.cue" OUT --name SBBATS --lib DIR   # lockstep layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBBATS.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save BATSUGUN_ON:002FC000:2D0 --game-id 402C9A54
/usr/bin/python3 ../../mkonline.py SBBATS "SRC.cue" OUTDIR --lib DIR    # both steps, as a release disc
```

mkbats.py --plain boots the stock layout with the grown IP as the system IP (no modem; the hook plays as the stock
game), for one-console probes and rig/lsharness.py. Rooms give BATSUGUN 2P two lockstep seats, 2-byte pads, delay 6
(helper ROOM_GAMES); the title does not wait for START. Not yet in the Aether feed (mkaether.py DISPLAY_NAMES gets
"Batsugun (Aether)" when it goes in).

### The disc

Every stock sector of Track 01 stays where it was. The stock root (with CG/, COL/, SND/ under it) becomes the game
directory BT/; after the last data sector come the path tables (the whole tree), a one-sector root (`0` = LOADER.BIN,
FLD_KNL.BIN, BTIP.BIN, XBMAP.BIN, BT/, BTINFO/, XBAND/), BTINFO/ and XBAND/. Track 01 grows by 1109 sectors (5173 ->
6282), so the audio tracks move by as many, and the 33 BT/ records that point past Track 01 (BGM_*.DA, BGM_*.ADA, the
CD-DA music) move with them. BTIP.BIN is the IP grown to 0x2000 bytes (size field 0x1190 -> 0x2000) with the hook at
+0x1200 and the jmp literal IP+0xF64 -> hook_boot. 00BT.BIN (BT/'s first file: FLD_KNL loads it) is patched in place:

| 00BT.BIN literal | stock | hook |
|---|---|---|
| 0x06023294 | 0x060234C8 (the two-player read) | hook_pad_entry: the step |
| 0x06023554 | 0x0602355C (record -> game pad) | hook_rec: the run's pads in a session |
| 0x060210C8 | 0x06073820 (the arcade program) | hook_arcade_entry: arms, then tail-jumps |
| 0x0600F608 | 0x06000358 (BUP_Init) | hook_bup_init_ptr |
| 0x0600F654, 0x0600F66C, 0x0600F734 | 0x06000354 (BIOS BUP table) | hook_bup_tbl |

and the save name at 0x06021D6C, BATSUGUN___ -> BATSUGUN_ON.

### The hook (BTIP.BIN tail 0x06003200-0x06003DB0; bss 0x06002100-0x060021CC; save 0x06002500; mailbox 0x06003FF8)

- Boot (IP+0xF64): zeroes its bss, takes START's seed and the session seed, moves the shared save from its staging
  0x002FC000 to 0x06002500 (block 764 B, ending before Aether's stub at 0x06002800), zeroes 0x060AC168-0x06100000 and
  low RAM, enters 0x06004000.
- Entries: the shell's private convention (caller pushes PR, callee returns with `rts; lds.l @r15+,pr`); the asm
  entries keep r7 (0 for the recompiled code), MACH and MACL; C code calls private-convention functions through
  priv_call. Nothing runs in an interrupt; the UART is read at the step and while waiting.
- Lockstep starts at the shell's first entry into the arcade program; each console plays its own boot, logos and
  warnings before it. Arming sets slRandom's state to the session seed, the spin count 0x06020BD4 and the wait count
  0x06020BC4 to 0, and patches (put back when the call drops): the A+B+C+Start reset check off (literal 0x06023270 ->
  hook_nop) and the vblank wait's spin store off (0x06021B98 -> nop; the step counts it instead).
- The step: this console's pad (the record the stock assignment made P1's, wire layout `R L D U St A C B | R X Y Z L
  0 0 0`) goes up, the bundle comes, then the stock read runs with hook_rec answering P1's and P2's bundle pads in the
  game's layout, so the stock masks, opposite-direction table and key tables do the rest. A console with no second pad
  plays P2 like any other.
- Check: the arcade frame counter 0x060B0E72, the scene 0x060B13AE and a sum over 0x060B0000-0x060B0FFF.
- Saves: lssave.h behind the BIOS table (Stat, Read, Write, SetDate), as Winter Heat's.
- Sizes: code 2992 of 3576 bytes (HARNESS 3044), bss 204 of 1024.

### Tests (run here, host only)

- test_bats.py Logic: every record reaches the game as the stock decode 0x0602355C makes it (3,000 random records over
  five ids plus the extremes; BATS_ALL=1 all 65,536 data values), no record goes up as FFFF/FFFE or with bits 0-2 set,
  each step's packet decodes in the helper's LsUpParser to its run and pad, 200 bundles from the helper's encoder come
  out per run as both players' game pads, the check word tells frame, scene and sum apart.
- test_bats.py Source: the entries keep r7/MACH/MACL and return as the shell's callee, the arcade entry tail-jumps,
  hook_rec's order and fallback, the step's order, a lost call disarms, arming patches once and zeroes both counts, and
  the save, staging and session-patch addresses agree across hook.c, hook.ld, mkbats.py and mkonline.py.
- test_bats.py Disc (retail image): the BGM records keep their offset into their audio track after the move, the
  audio files are the source's, BT/ is the stock tree and the path table lists every directory, 00BT.BIN differs only
  at the 7 literals and the save name, both IPs carry the hook and the jmp, the rest of the IP stock.
- prove_fail.py: 27 mutations, 0 survived.
- test_hook.py (Beetle, rig/lsharness.py game `bats`) and rig/lsroom.py `--game bats`: written, not run.

## Verdict

**Feasible, with caveats. It is the easiest of the shooters so far.** The game is Toaplan's arcade 68000 program,
statically recompiled to SH-2 by Gazelle ("REPROGRAMMED GAME @ GAZELLE"), with a thin native shell. The arcade logic
advances exactly one arcade frame per call of a native frame routine, every frame routine reads the pads through one
function, every disc read blocks, and the game never calls slRandom. The caveats:

1. **Hook calling convention.** The shell's functions use a private convention: the caller pushes its own PR before
   `jsr`, and the callee returns with `rts; lds.l @r15+,pr`. The recompiled code also keeps 68000 state in fixed
   registers (r7 = 0 across calls). The hook entry needs a small asm shim that saves r7-r14, MACH/MACL and GBR and
   returns the same way.
2. **Options come from the save.** Difficulty, game mode (ORIGINAL / SPECIAL VER.), screen mode (which also rotates
   the pad and switches the CG directory between CG_X and CG_Y) and sound mode are read by the arcade logic. Every
   console must play the host's online save.
3. **Hook space is a little tighter than it looks.** The IP's own boot code uses 0x06003184-0x060031F3 as work RAM
   after the AIP, so the usable tail is 0x06003200-0x06003FF7 (3,576 B), not the full 3,696 B.
4. **One timing-fed counter.** A spin count while waiting for vblank (0x06020bd4) feeds the Saturn-side menu effects.
   By the code it is display-only, but it is one patch to pin in a session.

## Game facts (stock disc)

- **Boot.** IP size 0x1190 (IP+0xE0), first read 0x06004000 (IP+0xF0). After the AIP the IP runs its own code to
  0x06003190 (hardware init and a VDP1 list built at 0x06003194), then `jmp` through the literal at IP+0xF64
  (0x06002F64 = 0x06004000). 00BT.BIN: SGL crt (GBR and stack 0x060FFC00), `main` 0x0600F53C -> 0x06020DCC: init
  0x06020E0C, 0x06021A34, the shell's main loop 0x06020FF4, then the BIOS CD-player exit 0x0600F550 (*0x0600026C).
- **Libraries.** SGL 3.0x (slRandom 0x06005994, slSynch 0x0600589E), GFS_SGL 2.11, STM_SGL 2.11 (linked, no caller in
  game code), SND driver 2.04 (SDO.BIN / SDO.DAT), SBL BUP through the BIOS (lib at 0x060C0000, work 0x060C4000).
- **Layout.** 0x06004000-0x06029FFF: SGL, GFS and the native shell. 0x0602A000-0x060AC168: the recompiled 68000
  program (68000 data registers in RAM at 0x0602A088-0x0602A0A7; arcade work RAM emulated at 0x060B0000-). Low RAM:
  BT_0020.BIN (581,700 B, the arcade ROM data) loaded at 0x00200000 by init (0x06020F78); the loader's double buffer
  0x002E0000-0x002EFFFF.
- **Frame structure.** The recompiled main loop (0x0602AA5E ... 0x0602AAC6, arcade frame counter 0x060B0E72) calls
  the native frame routine 0x060211D8 once per arcade frame. There are six variants of that routine (0x06021108,
  0x060211D8, 0x060212A0, ...) plus 0x060296E0 for the Saturn-side screens (logos, options); each:
  - waits for VDP1 end (EDSR CEF, 0x06021548) and for the next vblank-in tick (0x06021B80: arms 0x06020BC8, the
    vblank-in handler 0x06021C98 increments 0x06020BC4 once per wait)
  - changes the VDP1 frame buffer, runs sound and the BGM step (0x060245D6)
  - reads the pads synchronously (0x06020F98: an FRT delay, then SGL's polled INTBACK 0x060046C0)
  - decodes them (0x0602322C, below) and waits for vblank-out to pass (0x060215A4)
  So one arcade frame is one call, however many fields it took. No frame skip or catch-up was found.
- **Interrupts.** The shell replaces SGL's vectors: vblank-in 0x06021C98 (the counter above), vblank-out 0x06021CD0
  (SGL's SMPC command queue 0x0600477C and SGL's field count gbr+34), L0/L1 DMA end. SCU mask 0xB3FC (SMPC and PAD
  interrupts masked). No game logic runs in an interrupt.
- **Slave SH-2:** SGL's only, and slSynch is not called in play (only at init, in the Saturn-side screens, and after
  the sound driver load), so the slave is idle during the arcade game.

### Pad read

- SGL's peripheral records: the pointer `Smpc_Peripheral` is at 0x06004AE4 (records 0x18 bytes, port 1 records 0-14,
  port 2 from +0x168). SGL's polled read is called by the shell itself in main-loop context (0x06020F98 ->
  0x060046C0), not from SGL's interrupt.
- **The one decode, 0x0602322C** (called once per frame by every frame routine, through 7 literal pools: 0x06021264,
  0x06021324, 0x06021428, 0x060214C0, 0x06021534, 0x06021864, 0x0602971C):
  - 0x0602329C assigns players to records: P1 = the first record with id 0x02 (digital) in 30, P2 = the next
    (offsets in 0x06020BF0 / 0x06020BF4, -1 for none; a full rescan when 0x06020BB0 is 0).
  - 0x060234C8 (its only caller is 0x0602322C, through the literal 0x06023294) reads both through 0x0602355C, which
    converts a record to a 13-bit active-high pad: bits 0-3 `U D L R`, 4-7 `B C A Start`, 8-11 `Z Y X R`, 12 `L`
    (SGL's data inverted and reordered into the arcade's layout). Cur P1 0x06020BD8, P2 0x06020BDC; held-until-
    released masks 0x06020BE8 / 0x06020BEC (Saturn screens OR keys into them on mode changes); effective pad P1
    0x06020BE0, P2 0x06020BE4 (cur less the masks, opposite directions cancelled by the table 0x06023520).
  - 0x0602338C maps the effective pads through the key tables 0x06020C28 (P1) / 0x06020C48 (P2), 8 masks each,
    chosen by 0x06020C08 from two fixed tables (0x060230A0, 0x060230C0: the screen mode's pad rotation), into the
    arcade input bytes P1 0x060B6495 and P2 0x060B6499. 0x0602342C sets 1P START / 2P START (bits 5/6) of the system
    byte 0x060B649D from each player's Start (mask 0x06020C44 / 0x06020C64).
  - 0x06023488: A+B+C+Start held on either pad sets the reset request 0x06020BB4 (edge via 0x06020BB6). The arcade
    main loop (0x0602AAA2) then leaves to the shell's title; the Saturn screens' frame routine 0x060296E0 leaves for
    the BIOS CD player (0x0600F550).
- The Saturn screens read 0x06020BE0 / 0x06020BE4; the arcade reads only its input bytes.

### RNGs and time

- **slRandom** (0x06005994, state 0x060FFF3C) has one caller, slSynch, and slSynch does not run in play. The game
  never draws from it.
- **The arcade RNG** lives in the emulated arcade RAM (0x060B0000-) and is advanced by the recompiled code only; the
  recompiled code touches no Saturn register (all hardware goes through native helpers: tilemap writes 0x0602715C,
  0x060271C8, 0x060272AC, 0x06027320, 0x06027360, sound, loads, a distance helper 0x060258BC). Its routine was not
  located; nothing was found that seeds it from the RTC or a free-running counter. No RTC read in game code except the
  save's date stamp (below).
- **Time-fed values in the shell:**
  - 0x06020BD4: incremented (byte-swapped) on every spin of the vblank wait 0x06021B80, so it follows CPU timing. Read
    only by the Saturn-side menu effect code 0x06027BF4, 0x06027DB2, 0x06027E00 (tables 0x06027B34-0x06027BB4, after
    the arcade program returns to the shell with 0x06020DB8 negative). Display by the code; pin it in a session.
  - 0x06020BC4 (vblank waits): +1 per wait call whatever the timing, so it is a count of frame-routine calls; read for
    blinking (0x06027D32, 0x06029376).
  - Sound: the BGM fade step 0x0602514C and the command writer poll the SND driver's busy byte (0x25A00700); CD-DA
    state 0x06020C68 / 0x06020C6C / 0x06020C78. Native-only; the arcade code reads none of them.
- **Native variables the arcade code reads:** 0x06020BB0, 0x06020BB4 (reset), 0x06020BD0, 0x06020C0C, 0x06020C14
  (game mode, 71 sites), 0x06020C18 (difficulty), 0x06020CF8, 0x06020D02-0x06020D74 (option and screen-mode tables),
  0x06020DB4 / 0x06020DB8 (shell <-> arcade mode), 0x06020DC4 (backup RAM present) / 0x06020DC8. All are set from
  options or by code paths, none from a timer.

### Disc reads

- All reads go through the shell's loader, and **all block**: 0x0602467C (open + GFS_Fread, file id r0 to r1, r2
  sectors) and 0x06024710 (GFS_NwFread into the 32 KB double buffer at 0x002E0000, a NwExecOne/NwGetStat loop, each
  chunk copied out by 0x060242E0). Ten tries per open; GFS -23 (tray open) or the tenth failure goes to the BIOS CD
  player (0x06024978 -> 0x0600F550). None of them takes a frame step or calls slSynch.
- The file table is id -> (directory, name) at 0x06024A00 / 0x06024B0C, directories by absolute path (0x06024EA4); the
  screen mode switches the VDP2 CG directory between `CG/VDP2/CG_X` and `CG_Y` (0x06024408).
- Loads come from native helpers that the arcade code calls synchronously at fixed logical points (0x06025F20,
  0x06025F54, 0x06025FA8, 0x06025FDC, 0x06026028, 0x06026068, 0x060260E0, 0x06026128, 0x06026180): each writes the
  scene number into arcade RAM 0x060B13AE and loads that stage's sets (BG_n.CG, OB_CS_0n.CG, OB_BS_0n.CG, OB_SYS_2,
  OB_CMPL, OB_BLAST ...). The boot loads BT_0020.BIN, SDO.BIN, SDO.DAT, the logos, WARNING screens and the title CG.
- **Music is CD-DA**, played as GFS "files": the root's BGM_*.DA (ORIGINAL) and BGM_*.ADA (ARRANGE) records point into
  tracks 2-34. 0x06024494 opens one and starts it (blocking, 10 tries); 0x060245D6 steps it once per frame (fade
  through the SND driver, the end-of-track countdown 0x06020C78 that replays through CDC play 0x0600F798).
- No background or streaming read: the Nw* calls appear only inside the blocking loops, and STM is never called.
- GFS_Init (SGL's 0x0601618C from 0x06024340): 24 open files, a 128-record directory table at 0x060B7000. The stock
  root has 48 records (with . and ..), so either layout fits (Megamix's 12-record limit does not apply). Directories
  are opened by absolute path, but a leading "/" (SGL's 0x0601623C) goes back to the table GFS_Init loaded, the boot
  directory, so the game's tree works from BT/ as Winter Heat's does from WH/ (a bench check).

### Saves

- BUP name `BATSUGUN___`, comment `ﾊﾞﾂｸﾞﾝdata`, 0x2D0 bytes (BupDir at 0x06021D6C), RAM image 0x060C6000 (0x300).
  Contents: a write counter and checksum (+0/+2, copies at +0x2CC/+0x2CE), "BATSUGUN" (+4), eight TOP PLAYERS tables
  at +0x10 (8 entries each: score, name, stage; one table per game mode x difficulty), the options (7 longs) at +0x290.
  Option defaults (0x06022224): difficulty NORMAL, the rest 0. No unlock state was found: SPECIAL VER. is an option.
- Calls: BUP_Init through *0x06000358 (0x0600F5D8); Stat (+12, 0x0600F614: device 1 first, then device 0), Read
  (+20, 0x0600F658, into 0x060C6000), Write (+16, 0x0600F674, after SetDate +40 from SGL's RTC copy) through the BIOS
  table *0x06000354, whose address the three wrappers load from the literals 0x0600F654, 0x0600F66C, 0x0600F734.
- Writes: at boot when there is no file (0x06021DF8), leaving the options (0x06022C22, 0x0602618A) and after name
  entry (0x0606F84C, from the arcade code).
- **Plan under the online-save rule:**
  - mkbt.py renames `BATSUGUN___` to `BATSUGUN_ON` (patches/common/onlinesave.py); the disc never touches the retail
    save.
  - Point the three literals at a hook table whose Stat / Write / Read / SetDate entries go to `ls_bup()`
    (lssave.h); LS_SAVE_MAX 0x2D0, block 764 B, and BUP_Init stays the BIOS's.
  - In a session every console sees one internal device holding the host's BATSUGUN_ON (device 1 answers BUP_NON);
    only the host's console writes it back.
  - A host with no online save shares "none". The game then builds its own defaults, the same on every console (the
    date stamp is the shared one). With nothing to unlock, no `--save-default` is needed.

### Two players

- Arcade simultaneous co-op: P1 = the first digital pad found, P2 = the next. The title asks "PRESS 1P OR 2P START
  BUTTON". A player joins with Start on their own pad, which sets 1P START / 2P START in the arcade system byte. A
  second player can join mid-game as in the arcade.
- Modes: ORIGINAL and SPECIAL VER. (an option, not a separate menu entry), four difficulties. Screen mode ARCADE is
  rotated (DISP=X, PAD=X).
- Credits, continues and the arcade's free play are handled in arcade RAM; not traced (bench).

## Hook space and entry

- **The IP can grow.** Raising IP+0xE0 from 0x1190 to 0x2000 makes the BIOS load 0x06002000-0x06003FFF. Disc bytes
  0x1190-0x1FFF of the system area are all zero now, and no literal in 00BT.BIN points into 0x06002000-0x06003FFF.
  The first read stays 0x06004000.
- **Text:** 0x06003200-0x06003FF7 (3,576 B; the IP's boot code writes 0x06003184-0x060031F3, so the hook cannot start
  at 0x06003190). Mailbox 0x06003FF8 / 0x06003FFC.
- **bss and the shared save:** the IP's security code 0x06002100-0x060027FF (1,792 B: save block 764 B + bss), dead
  once the IP has jumped. Leave alone 0x06002800-0x06002D47 (Aether's in-game-reset stub) and 0x06002E00-0x060031F3:
  the IP's vblank handlers (0x06002FC6 / 0x06002FD0) stay installed until the game's init replaces the vectors.
- **Boot:** the jmp literal at IP+0xF64 (0x06002F64) -> hook_boot, which zeroes its bss, takes START's seed and the
  session seed, moves the shared save into place, clears the RAM a cold boot leaves zero, and enters 0x06004000.
- **Per-step hook:** the literal 0x06023294 (0x0602322C's call of 0x060234C8) -> hook_pad, through the shim
  (caveat 1):
  - the stock port assignment stays
  - in a session the hook sends this console's port-1 pad (0x0602355C on P1's record, 13 bits, so never the helper's
    FFFF / FFFE), waits for the run's bundle, writes cur P1 / P2 and runs the stock mask and edge lines
  - a console with no second pad plays P2 like any other, because the bundle replaces both reads
  - one patch covers every frame routine (arcade and Saturn screens), so the step is "one arcade frame" in play
- **Session patches** (runtime, put back when the call drops):
  - the A+B+C+Start reset 0x06023488 off (the room's restart replaces it)
  - 0x06020BD4 counted per step instead of per spin
  - slRandom's state set to the session seed (harmless: unused)
  - the title's countdown to the attract demo, if the room wants the title to wait for START (not located; bench)
  - the CD error exits stay stock, as in Megamix
- **Arming:** the first step after the shell's init. The boot's loads take no step and every screen from there steps
  through hook_pad. Alternatively arm at the first call of the arcade program (the main loop's literal 0x060210C8 ->
  0x06073820).
- Built without `-mhitachi` if nothing runs in an interrupt (the UART is read only at the step and while waiting).
  The shim saves MACH/MACL anyway, because recompiled code may hold MACL across the call.

## Determinism risks, ranked

1. **Options and key tables per console** (caveat 2). The host's save fixes them. Until lssave is wired, two consoles
   with different saves desync.
2. **The calling-convention shim.** A clobbered r7 or r8-r14 breaks the recompiled code at once rather than subtly,
   so the first rig run shows it.
3. **Arcade-RAM writes from native code** (0x060B13AE, 0x060B6A7C-0x060B6B00, 0x060B8000-, 0x060B7800- the loader's
   variables): all seen are synchronous with the arcade call that asks for them. A rig hash of 0x060B0000-0x060BFFFF
   under stall jitter is the check.
4. **The spin counter 0x06020BD4** (above): display by the code; pinned anyway.
5. **CD-DA and SND driver timing**: native-only state by the code. The rig counts 0x06020C68-0x06020C78 and 0x06024F50-
   0x06024F9C as noise until something reads them.
6. **Tray open / disc change** go to the CD player, as on the stock disc.

## Bench checklist (in order; none run yet)

Mac Beetle rig (no cart, `beetle_saturn_cart` none), then the MiSTer. Each step names its referent.

1. **Plain boot.** `HARNESS=1 ./build.sh`; `rig/lsharness.py bats PLAIN.cue OUT --offline 3600 --peek 06003200:16`
   on a `mkbats.py --plain` disc: the logos, warnings and the arcade title come up as on the stock disc (screenshots
   against a stock run), and the hook's first 16 bytes are still the build's (nothing in the game wrote the IP tail).
2. **Hook homes.** Fill 0x06002100-0x060027FF and 0x06003DB0-0x06003FF7 with a pattern at the title, play the first
   stage and a continue: no word written, screenshots and BATS_LOGIC equal to the run without the fill (the method in
   patches/radiant-silvergun/NOTES.md, Hook homes).
3. **The shim, no session.** The plain disc idles into the attract demo and plays a stage with scripted pads:
   screenshots equal to the stock disc's at the same fields (hook_pad_entry, hook_rec and hook_arcade_entry only pass
   through).
4. **test_hook.py**, `BATS_CUE=... /usr/bin/python3 -m unittest -v test_hook`: fast line, slow line, waits, the
   two-console A/B (BATS_LOGIC equal at every one of 6000 runs, one console with cache data_only and 40% jitter),
   A+B+C+Start (reset request 0x06020BB4 stays 0), and the four save cases. If the A/B differs, `--dump-at` the first
   differing run and localise before widening BATS_NOISE: a byte goes into the noise list only with the code that
   writes it named.
5. **Longer A/B**: the same pair over a stage clear, a boss, game over with name entry, in ORIGINAL and SPECIAL VER.
   and in screen mode ARCADE (CG_Y, the rotated pad), from the host's save setting each.
6. **P2 and credits**: seat 2 joins mid-stage with Start; note whether the Saturn port is free play or counts credits,
   and what a continue asks for. If the arcade attract demo starts while a seat waits at the title, find the title
   timer (TITLE_START is not set for BATSUGUN 2P until then).
7. **The lockstep layout** (`mkonline.py SBBATS`): boot through the switchboard on the rig (rig/macemu.py): FLD_KNL
   loads BT/00BT.BIN, the game finds its files under BT/ (the GFS "/" is the boot directory), the BGM plays from the
   moved tracks (stage 1's music and the title's), no CD-player exit.
8. **Room**: `rig/lsroom.py run OUT --game bats --players 2 --line 14400,15 --mixed SAT2 --line2 14400,60`: desyncs 0,
   bundle digests equal on both helpers, frames/s per phase.
9. **Saves on a room**: the host's BATSUGUN_ON options (a screen mode and difficulty) show on the guest; the guest's
   backup RAM md5 unchanged after the session; the host's written back only when the game writes (leaving OPTION,
   name entry); the retail BATSUGUN___ untouched on both.
10. **MiSTer + Mac** session (the NAS disc), then real Saturns: one CKCHG352 note as Megamix's, and the CD-DA music
    with the call up.

## Effort

About the size of Megamix, less the game-specific timing work:
- hook.c (shim, pad step, lssave routing, two patches) and mkbt.py (IP grown, jmp literal, the online save name,
  Track 01 growth moving the 33 BGM records that point into the audio tracks) and test_hook / the rig driver:
  2-3 worker days.
- One bench day for the rig runs, then a MiSTer + Mac session.
