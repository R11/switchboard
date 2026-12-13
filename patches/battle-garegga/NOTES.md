# Battle Garegga (Japan): can it get a two-player co-op lockstep hook?

Disc: Battle Garegga (Japan) T-10627G V1.000 (19980203), NAS `roms/sega/saturn/2_SHMUP/Battle Garegga (Japan)/`
(Track 01 data md5 b0c6d96fe425ac8468f9ea0eff44143d, 7365 sectors, 32 CD-DA tracks). First read `00GR.BIN` (660,072 B,
md5 99a9e7ee30985008fd22417b9488af2c, loaded at 0x06004000, ends 0x060A5268). The hook, the disc builder and the
tests are built (Build, below); nothing has run on a bench yet.

## Verdict

**Feasible, and built.** Garegga is Batsugun's structure: the same native shell (the private calling convention, the
pad decode, the reset check, the blocking loader and the BUP wrapper are the same code, some byte for byte, the BUP
wrapper even at the same addresses), wrapped around Raizing's arcade 68000 program statically recompiled to SH-2. Two
differences matter:

1. **The recompiler is a later one.** No "GAZELLE" credit on this disc (Batsugun has one); the recompiled code keeps
   the 68000 register file at GBR = 0x060A7FE0 (set by 0x060282A4 before each entry) instead of fixed RAM. Native
   frame routines put SGL's GBR back (0x0601B410) before the pad decode, so the hook entries run with SGL's GBR and
   never touch it. They keep r7, MACH and MACL as Batsugun's do.
2. **The arcade RNG is fed by timing.** The port replaced the arcade's random source with a 256-byte pool at
   0x0601ADDC that the vblank wait (0x0601BAC4) stirs on every spin with VDP2's HCNT and its spin count. The arcade code
   reads it through the pointer 0x0601ADD8 (12 sites). In a session the hook turns the stir off, fills the pool from
   the session seed at arming and stirs one byte per step from that seed, so every console holds the same pool. The
   game's own replays do the same thing their own way: SUPER PLAY points 0x0601ADD8 at a fixed table (0x0605BA08).

Caveats:

- **The save is 5,328 bytes**, larger than the switchboard and the helper carried (4,096): both caps go up (main.c
  g_save, sbhelper.py SAVE_MAX), and the data has no RAM home for the whole session (Saves, below).
- **One more timing-gated branch:** the frame-time burner 0x0602A060 (an option at 0x0601A940, WAIT CONTROL by its
  behaviour) runs a BCD loop on the 68000 registers when the last frame did not overrun (0x0601BC10). A session points
  its read at a hook byte that is always set, so the burner never runs online.
- **The IP tail is not free during play**: the shell's layer copy 0x060262FC uses 0x06003000-0x06003FFF as an SCU DMA
  staging buffer (32 rows of 128 B, in screen modes NORMAL A/B and ARCADE). The hook's body lives in low RAM
  0x002FE000- instead, copied there from the IP tail by a 52-byte entry before the game starts (Hook space, below).
- The 3D pad's stick is not sent; its buttons and D-pad are.

## Build

```sh
./build.sh                                                            # build/hook.bin (HARNESS=1: build-harness/)
/usr/bin/python3 -m unittest -v test_bgg && /usr/bin/python3 prove_fail.py            # host cc only
BGG_CUE="SRC.cue" BGG_LIB=<Sega's XBAND files> /usr/bin/python3 -m unittest -v test_bgg    # + both discs
HARNESS=1 ./build.sh && BGG_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # rig/lsharness.py (Beetle)
/usr/bin/python3 -I mkbgg.py "SRC.cue" OUT --name SBGAREG --lib DIR   # lockstep layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBGAREG.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save GAREGGA_ON:002FC000:14D0 --game-id 3E7A892F
/usr/bin/python3 ../../mkonline.py SBGAREG "SRC.cue" OUTDIR --lib DIR    # both steps, as a release disc
```

mkbgg.py --plain boots the stock layout with the grown IP as the system IP (no modem; the hook plays as the stock
game). Rooms give BATTLE GAREGGA 2P two lockstep seats, 2-byte pads, delay 6 (helper ROOM_GAMES, match id 3E7A892F,
crc32 of "BATTLE GAREGGA 2P lockstep"); the title does not wait for START. Not yet in the Aether feed (mkaether.py
DISPLAY_NAMES gets "Battle Garegga (Aether)" when it goes in).

### The disc

As Batsugun's: every stock sector of Track 01 stays; the stock root (CG/, OMAKE/, REP/, SND/ under it) becomes GR/;
after the last data sector come the path tables, a one-sector root (`0` = LOADER.BIN, FLD_KNL.BIN, GRIP.BIN, XBMAP.BIN,
GR/, GRINFO/, XBAND/), GRINFO/ and XBAND/. Track 01 grows by 1109 sectors (7365 -> 8474), so the 32 GR/ records past
it (BGM_*.DA, BGM_*.ADA) move with the audio tracks. GRIP.BIN is the IP grown to 0x2000 bytes (size field 0x1180 ->
0x2000) with the hook image at +0x1200 and the jmp literal IP+0xFB8 -> hook_entry. 00GR.BIN is patched in place:

| 00GR.BIN | stock | hook |
|---|---|---|
| literal 0x0601C71C | 0x0601CA54 (the two-player read) | hook_pad_entry: the step |
| literal 0x0601CAF0 | 0x0601CB00 (record -> game pad) | hook_rec: the run's pads in a session |
| literal 0x0601B300 | 0x060292AC (the arcade program) | hook_arcade_entry: arms, then tail-jumps |
| literal 0x0600F608 | 0x06000358 (BUP_Init) | hook_bup_init_ptr |
| literals 0x0600F654, 0x0600F66C, 0x0600F734 | 0x06000354 (BIOS BUP table) | hook_bup_tbl |
| 0x0601BD18 | `B_GAREGGA__` | `GAREGGA_ON` |
| 0x06020424 + 4 x 23, 24, 88, 89 | -1, -1, 0, 0 | 0, 0, -1, -1 (the fresh save unlocked) |

### The hook (image GRIP.BIN tail 0x06003200-0x06003F07; body 0x002FE000-0x002FECD3; bss 0x06002100-0x060021D3; save header 0x06002700)

- Entry (IP+0xFB8 -> hook_entry, 0x06003200): copies the body to 0x002FE000, purges the cache, jumps to hook_boot.
- Boot: zeroes its bss, takes START's seed and the session seed, keeps the staged save's 44-byte header at
  0x06002700 and its data where the switchboard staged it (0x002FC02C), zeroes 0x060A5268-0x06100000 and low RAM but
  that data and the body, enters 0x06004000.
- Entries: the shell's private convention (caller pushes PR, callee returns `rts; lds.l @r15+,pr`); the asm entries
  keep r7, MACH and MACL. Nothing runs in an interrupt; the UART is read at the step and while waiting.
- Arming at the shell's first entry into the arcade program: the session patches (A+B+C+Start check 0x0601C6E4 ->
  hook_nop, the pool stir 0x0601BAF4 -> nop, the burner's byte 0x0602A100 -> hook_one; put back when the call drops),
  the wait count 0x0601A874 and missed-vblank word 0x0601BC10 to 0, the 8 rapid-fire countdowns 0x0601C8BE to 1, the
  held-until-released masks and their neighbours 0x0601A8A0-A8 / 0x0601A8B4-BC to 0, the pool from the session seed.
- The step: this console's pad (P1's record, digital or 3D pad buttons) goes up, the bundle comes, the stock read runs
  with hook_rec answering both players' bundle pads (and clearing each record's analog flag), then one pool byte is
  stirred.
- Check: the waits since arming, a sum over the pool's 128 read bytes, a sum over 0x060B0000-0x060B1FFF.
- Sizes: image 3336 of 3576 bytes (HARNESS 3384; the body 3284 of it), bss 212 of 1536.

### Tests

- test_bgg.py Logic (host cc): every record (ids 02, 16, FF, E1, 00) reaches the game as 0x0601CB00 makes it (3,000
  random plus the extremes; BGG_ALL=1 all 65,536), none goes up as FFFF/FFFE or with bits 0-2 set; each step's packet
  decodes in the helper's LsUpParser to its run and pad; 200 bundles from the helper's encoder come out as both game
  pads; the check tells its parts apart; the pool equals a model written from these notes for five seeds, one stir
  moves at most one byte, seeds differ; the save with its data apart: a Write before the boot Read lands in the data,
  the Read serves the staged data and lets it go, later Writes keep the header and only the host's calls the real
  Write.
- test_bgg.py Source: the entries, hook_rec (order, fallback, analog flag), the step's order, a lost call disarms,
  arming's resets, the three session patches against mkbgg.py, the save letting go after Read, hook_boot keeping the
  data and the body, hook_entry's copy, purge and jump, the save and body addresses across hook.c, hook.ld, mkbgg.py
  and mkonline.py.
- test_bgg.py Disc (retail image, run here): the 32 BGM records keep their offset into their audio track, GR/ is the
  stock tree and the path table lists it, 00GR.BIN differs only at the 7 literals, the save name and the 4 unlock words,
  the patched game's fresh image is unlocked and passes the game's sums, both IPs carry the image and the jmp, the
  audio files are the source's.
- prove_fail.py: 48 mutations (bgg_logic.h, lssave.h's apart-data path, hook.c, hook.ld), 0 survived.
- test_hook.py (Beetle, rig/lsharness.py game `bgg`) and rig/lsroom.py `--game bgg`: written, not run.

## Game facts (stock disc)

- **Boot.** IP size 0x1180 (IP+0xE0), first read 0x06004000. After the AIP the IP runs its own code (VDP1 list at
  0x06003184, counters 0x06003174-0x06003183, a word at 0x060031E4) and `jmp`s through IP+0xFB8 (0x06004000). Its
  vblank handlers 0x06002FBC / 0x06002FC6 stay installed until the game's init replaces the vectors. 00GR.BIN: the same
  SGL crt as Batsugun (GBR and stack 0x060FFC00), `main` 0x0600F53C -> 0x0601AF0C: init 0x0601AF40, the main loop
  0x0601B1E0, then the BIOS CD player (0x0600F550).
- **Libraries.** The SGL code to 0x0600F54C is byte for byte Batsugun's (slRandom 0x06005994, never called; slSynch
  0x0600589E only at init, in a BUP helper and once in the shell); GFS_SGL / STM_SGL 2.11 (STM has no caller in game
  code); SBL BUP through the BIOS (lib 0x060C0000, work 0x060C4000).
- **Layout.** 0x06004000-0x060282BF SGL, GFS and the shell; 0x060282C0-0x060A5267 the recompiled program and its
  data; 0x060A5268- GFS work; 0x060A7FE0 the 68000 register file; 0x060B0000- arcade work RAM (inputs 0x060B0040/41,
  players 0x060B16F2 / 0x060B17F2, score tables 0x060BCEFC-); 0x060C6000 the save image (0x1500); 0x060C8000 the replay
  record and playback buffer; 0x060E8000 another game buffer. Low RAM: GR_0020.BIN (905,816 B) at 0x00200000, the
  loader's double buffer 0x002E0000-0x002EFFFF, the option screens' work 0x002E0000-0x002F8DFF, the boot logos at
  0x002D8000 (LOGO_LD.BIT to 0x002FD7FF).
- **Frame structure.** The arcade loop (e.g. 0x0602B6C8) calls a native frame routine once per arcade frame
  (0x0601B444 in play; 0x0601B510, 0x0601B55C, 0x0601B618, 0x0601B664, 0x0601B6FC for the Saturn screens): put SGL's
  GBR back, wait for the VDP1 end and one vblank (0x0601BAC4), read the pads (0x0601B184: an FRT delay, then SGL's
  polled INTBACK 0x060046C0), the arcade's GBR, sprite work, SGL's GBR, the decode 0x0601C690, wait out vblank
  (0x0601B7F0). Then the loop checks the reset request 0x0601A860 and runs the game (0x06040AF8). One decode per
  arcade frame, however many fields; no frame skip found.
- **Interrupts.** vblank-in 0x0601BC14 (+1 to 0x0601A874 if a wait is armed, else marks 0x0601BC11), vblank-out
  0x0601BC64 (SGL's SMPC queue and field count), two DMA-end flags. SCU mask 0xB3FC. No game logic in an interrupt.
  The slave SH-2 idles (SGL's).

### Pad read

- SGL's records through `Smpc_Peripheral` (0x06004AE4), read by the shell in main-loop context.
- **The one decode, 0x0601C690** (one call per frame routine, five literals: 0x0601B4D8, 0x0601B5E0, 0x0601B650,
  0x0601B6D0, 0x0601B768):
  - 0x0601C724 assigns players: P1 the first record with id 0x02 (digital) or 0x16 (3D pad), P2 the next (offsets
    0x0601A8CC / 0x0601A8D0, ids 0x0601A8C4 / 0x0601A8C8; full rescan 0x0601C7EC when 0x0601A85C is 0).
  - 0x0601CA54 (its only caller is 0x0601C690, through 0x0601C71C) reads both through 0x0601CB00 (one literal,
    0x0601CAF0): the 13-bit active-high pad `U D L R | B C A Start | Z Y X R | L`, Batsugun's layout. For a 3D pad it
    also writes the stick to 0x0601A8E4 / 0x0601A8EC and sets the analog flag 0x0601A8DC / 0x0601A8E0 when the stick
    is off centre. Cur P1 0x0601A88C, P2 0x0601A890; masks 0x0601A8A0 / 0x0601A8B4; effective 0x0601A89C / 0x0601A8B0
    (opposite directions cancelled by 0x0601CAB4).
  - 0x0601C88C: rapid fire, eight countdowns at 0x0601C8BE reloaded from 0x0601C8B6, a bit mask at 0x0601A888.
  - 0x0601C8D4 maps each effective pad (with rapid fire and, if flagged, the stick) through the key tables 0x0601A968 /
    0x0601A99C into the arcade inputs 0x060B0040 / 0x060B0041; 0x0601C9BC sets 1P/2P START (bits 5/6) of 0x060A7F9C.
  - 0x0601CA14: A+B+C+Start on either pad sets 0x0601A860 (the arcade loop then leaves; the Saturn screens too).

### RNGs and time

- **slRandom**: no caller in game code.
- **The arcade RNG** is the pool above: 0x0601ADD8 points at 0x0601ADDC (reset there at 0x0602949A, 0x06029510,
  0x06029612, 0x060296EE, 0x06029FAA), or at the fixed table 0x0605BA08 for SUPER PLAY (0x06029D36). Readers add an
  arcade counter (0x060B002C) to a 7-bit index, so only the first 128 bytes are read. The pool starts zero (00GR.BIN
  data) and is never seeded; the only entropy is the vblank wait's stir: from the spin count left by the last wait
  (0x0601A884) less the wait count, plus HCNT/2 per spin, each spin adding its count to a byte. CPU timing, so two
  consoles' pools differ within one field of boot.
- No other hardware timing read in the recompiled code (no TVSTAT, HCNT, VCNT, FRT, SMPC literal there).
- **Time-fed values the arcade code reads:**
  - 0x0601A874, the vblank waits (+1 per wait whatever the timing): blinking (0x0603DB04 bit 0, 0x060404AC bit 3). A
    count of frame routine calls; zeroed at arming.
  - 0x0601BC10 / 0x0601BC11, missed vblank (the vblank-in handler shifts it each field and marks a field with no wait
    armed): read only by the burner 0x0602A060, redirected in a session.
  - Every other shell variable the arcade reads is set by options or code paths (the options block 0x0601ABD4-
    0x0601AD47, the mode words 0x0601A8F8-0x0601A948, the replay pointers 0x0601AB04 / 0x0601AB08); the CD-DA step's
    countdowns (0x0601A9D4-0x0601A9E4) are native-only.

### Disc reads

- All reads go through the shell's loader and **all block**, the same code as Batsugun's: 0x0601E598 (GFS_Fread by
  file id, 10 tries) and 0x0601E62C / 0x0601E66C (GFS_NwFread into 0x002E0000 / 0x002E8000 with a NwExecOne/NwGetStat
  loop). GFS -23 (tray open) or the tenth failure goes to the BIOS CD player (0x0601E894). No step or slSynch inside.
- GFS entry points are called only from the loader block 0x0601E314-0x0601E9xx; STM's from GFS/STM itself.
- Directories by absolute path (`/CG/VDP2/CG_X`, `/REP`, `/SND`, ... at 0x0601EF8A); root files (GR_0020.BIN,
  EALOGO.BIN, LOGO_LD.BIT, WARNING.*, BGM_*) from the boot directory, which is GR/ on the lockstep disc as BT/ is for
  Batsugun (a bench check there too).
- **Music is CD-DA**, BGM_*.DA (ORIGINAL) and BGM_*.ADA (ARRANGE) played as GFS files from tracks 2-33; stage loads
  happen at fixed points of the arcade code (BG_n.CG, OB_CS_0n.CG, OB_BS_0n.CG ...); replays REP_P?_n.BIN load to
  0x060C8000 (0x0601CBC4).

### Saves and unlocks

- BUP name `B_GAREGGA__`, comment `ﾊﾞﾄﾙｶﾞﾚｯｶﾞ`, **0x14D0 bytes** (BupDir 0x0601BD18, blocks 0x54), image 0x060C6000:
  write counter +0 (copy +0x14CE), a 16-bit sum of the signed bytes +0x10-0x14BF at +2 (copy +0x14CC), "GAREGGA" +4,
  4 x 6 score tables of 10 x 12 B at +0x10 (copied to and from arcade RAM 0x060BCEFC-: the arcade logic reads them,
  so the host's tables must be every console's), 56 score-attack tables of 3 at +0xB50, the options block (0x5D longs,
  0x0601ABD4) at +0x1330.
- Calls: the BUP wrapper is Batsugun's at the same addresses (BUP_Init 0x0600F5D8 through *0x06000358; Stat
  0x0600F614, Read 0x0600F658, Write 0x0600F674 with SetDate, through *0x06000354 via the three literals). The game
  Reads **once, at boot** (0x0601C2F0 from 0x0601BD3C: device 1 Stat first, then device 0), and Writes the image at
  0x060C6000 after its sums (0x0601C39C) when options change, after name entry and on an unlock.
- **Unlocks**, in the options block (index i at 0x0601ABD4 + 4i; -1 shows `?????` in OPTION SUB MENU):
  - 23 BLAST CHIP: unlocked by a score-attack clear with the player's +0xDC at 0 (0x06042940).
  - 24 WAIT CONTROL: unlocked by a clear with 89 set (0x060429A0).
  - 88: set by an input code at the title (sequence at 0x06040B9C: C B A R L R L D D U U), read at plane select
    (0x0602B940).
  - 89: set by clearing the game (0x06043D60, then a save); adds SUPER PLAY to the title menu.
  - Everything else in OPTION SUB MENU (GUEST PLAYERS, STAGE EDIT, RED BALL, S-OPTION, SMALL HIT SIZE, EASY MENU
    MODE) and the extra difficulties (TRAINING, VERY EASY) and lives (INVINCIBLE) are plain options.
- Aether's CHEATS.PAK (T-10627G) has no unlock codes: shot level, bombs, lives, invincibility for each player (arcade
  RAM 0x060B17xx / 0x060B18xx).
- **Under the online rule:**
  - mkbgg.py renames `B_GAREGGA__` to `GAREGGA_ON`; the disc never touches the retail save.
  - The fresh save starts unlocked: mkbgg.py pokes the four defaults in 00GR.BIN's table 0x06020424, the game's own
    fresh-save data, so it holds offline too and costs no hook bytes. A host with no online save shares "none"; every
    console then builds this unlocked default itself, alike (its date words are 0: the RTC copy happens after).
  - In a session every console sees one internal device holding the host's GAREGGA_ON (device 1 answers BUP_NON);
    only the host's console writes back. The data is not kept all session: the game Reads once, at boot, before
    anything loads over 0x002FC000, and then holds the image itself at 0x060C6000. So the data stays where the
    switchboard staged it and goes after that Read; lssave.h now takes LS_SAVE_DATA / LS_SAVE_HAS_DATA for this, and
    later Writes keep only the header (and the host's write-back). The one session-long low RAM home (0x002FD800-
    0x002FFFFF, 10 KB) carries the body; the 0x14FC-byte block would fit beside it if a later Read ever needs it.
  - The switchboard's save buffer and the helper's SAVE_MAX grow to carry 5,328 bytes.

### Two players

- Arcade simultaneous co-op: P1 the first pad found, P2 the next; a player joins with Start on their own pad (1P/2P
  START), mid-game too. CREDIT is an option (FREE PLAY or 1-11, default 6); continues as in the arcade (bench).
- Modes from the title: GAME START, OPTION, SCORE ATTACK, RANKING (and SUPER PLAY once 89 is set).

### Tate

- SCREEN MODE is an option: NORMAL A, NORMAL B, MINI (DISP=Y), SIDE (DISP=X, PAD=Y) and ARCADE (DISP=X, PAD=X), the
  rotated one. It picks the VDP2 CG directory (CG_X / CG_Y) and the pad rotation; **one executable** for every mode
  (00GR.BIN is the only program file; GR_0020.BIN is arcade data), unlike DoDonPachi. The mode is in the save, so the
  host's applies to every console.

## Hook space and entry

- The IP grows: IP+0xE0 0x1180 -> 0x2000; disc bytes 0x1180-0x1FFF of the system area are zero. First read stays
  0x06004000.
- **0x06003000-0x06003FFF is the game's**: 0x060262FC (from the layer refresh 0x060261BC, when 0x0601A900 is not 2,
  i.e. screen modes NORMAL A, NORMAL B and ARCADE) transposes a layer into 0x06003000 + 0x80 k and DMAs each row to
  VDP2. The only other literals into the IP's range are arcade data words. So the IP tail carries the hook's image
  and its entry only; the body runs from low RAM.
- **Low RAM 0x002F9000-0x002FFFFF is free after the boot logos**: GR_0020.BIN ends at 0x002DD800 (sector-rounded),
  the option screens' VRAM backups end at 0x002F9000 (0x0602258A-0x0602259E), stage 5's OB_BS_05.CG ends at 0x002F8E00,
  and the boot logos (files 66 and 67, 75 sectors at 0x002D8000) end at 0x002FD800; no literal points above. The body
  goes at 0x002FE000; the switchboard's staged save (0x002FC000-0x002FD4FB) is read before the logos load.
- Image 0x06003200-0x06003FF7 (3,576 B); mailbox 0x06003FF8 / 0x06003FFC (read by hook_boot before the game);
  bss and the save header in the IP's security code 0x06002100-0x060027FF; Aether's stub 0x06002800-0x06002D47 left
  alone.
- Per-step hook: the literal 0x0601C71C (the decode's call of the two-player read), one patch for every frame
  routine.

## Determinism risks, ranked

1. **The pool.** Covered by the stir patch and the seeded fill; the check folds the pool in, so a miss shows at once.
2. **The host's save** (score tables in arcade RAM, options, key tables, screen mode): every console must boot it;
   the boot Read is the only one, which the save cases on the rig check.
3. **The calling-convention entries**: a clobbered register breaks the recompiled code at once.
4. **Native writes into arcade RAM** (score tables at boot and name entry, the loader's variables, the inputs): all
   seen are synchronous with the arcade code that asks for them. A rig A/B over 0x060B0000-0x060BFFFF is the check.
5. **The burner** (0x0602A060): redirected; if WAIT CONTROL is wanted online it needs a deterministic schedule.
6. CD-DA / sound timing and tray open, as Batsugun.

## Bench checklist (in order; none run yet)

Mac Beetle rig (no cart, `beetle_saturn_cart` none), then the MiSTer. Each step names its referent.

1. **Plain boot.** `HARNESS=1 ./build.sh`; `rig/lsharness.py bgg PLAIN.cue OUT --offline 3600 --peek 002FE000:16` on
   a `mkbgg.py --plain` disc: EA logo, warnings and the title as on the stock disc (screenshots against a stock run),
   the body's first 16 bytes the build's.
2. **Hook homes.** Write watches over the body 0x002FE000-0x002FECD3 and the bss and header 0x06002100-0x0600272B
   from hook_boot to a stage clear and a continue in NORMAL A and ARCADE: no write but the hook's. Fill the rest of
   0x002F9000-0x002FFFFF with a pattern at the title: still there after a stage, the option screen and SCORE ATTACK.
   0x002FC000-0x002FD4FB untouched from hook_boot to the game's boot Read. Confirm 0x06003000-0x06003FFF does take
   the layer copy's rows (the reason the body moved).
3. **The shim, no session.** The plain disc's attract demo and a scripted stage: screenshots equal to the stock disc's
   at the same fields.
4. **test_hook.py** (`HARNESS=1 ./build.sh && ./build.sh && BGG_CUE=... /usr/bin/python3 -m unittest -v
   test_hook`): fast line, slow line, waits, the two-console A/B (BGG_LOGIC, the pool inside it, equal at every one of
   6000 runs, one console with cache data_only and 40% jitter), the session patches in place (0x0601BAF4 0009,
   0x0602A100 hook_one, 0x0601C6E4 hook_nop), the body intact after a stage, A+B+C+Start (0x0601A860 stays 0), and the
   save cases: a host with no save boots the image mkbgg.fresh_image() predicts (the game's own code as the referent),
   unlocked, and writes it as GAREGGA_ON; every console reads the host's 5,328 bytes; a guest's backup RAM unchanged;
   offline the retail file untouched. A difference: `--dump-at` the first differing run, name the writer before adding
   a range to BGG_NOISE.
5. **Longer A/B** over a stage clear, a boss, game over with name entry, SCORE ATTACK, screen mode ARCADE (tate), and
   with WAIT CONTROL on in the host's save (the burner never runs).
6. **P2 and credits**: seat 2 joins mid-stage; whether the attract demo starts while a seat waits at the title.
7. **The lockstep layout** (`mkonline.py SBGAREG`) through the switchboard (rig/macemu.py): FLD_KNL loads
   GR/00GR.BIN, files found under GR/, BGM from the moved tracks, no CD-player exit, a 5,328-byte host save reaches the
   guest (the raised caps).
8. **Room**: `rig/lsroom.py run OUT --game bgg --players 2 --line 14400,15 --mixed SAT2 --line2 14400,60`.
9. **Saves on a room**: the host's GAREGGA_ON (an unlock cleared, a score) shows on the guest; the guest's backup RAM
   unchanged; the host's written back only when the game writes; B_GAREGGA__ untouched on both.
10. **MiSTer + Mac** session (the NAS disc), then real Saturns, with the helpers updated for SAVE_MAX.
