# Keriotosse! (Japan): four players online, from the retail disc

Four consoles, one player each: console k's pad is P*k*. Made from the **retail Redump image** of Keriotosse! (Japan)
(T-30306G V1.003, Track 01 md5 `dbad4a2f0025e096b9b1033c0fe44d8e`) and Sega's XBAND files in `lib/`, as Guardian
Heroes and Death Tank are. The game logic is **LikeAGFeld's Keriotosse XBAND port** (K10a with its atan2(0,0) fix,
K11's GAME5 fix, see "GAME5 lightning"), on this repository's lockstep transport (`patches/common/lsnet.h`, `hook.mk`).
Disc: SBKER4; the two-seat relay disc SBKERIO (XBAND build val6 rc r2) stays as it is.

## Build

```sh
./build.sh                                        # build/hook.bin (hook.c + ker_asm.S; TEXT2: hook_boot in .text2)
/usr/bin/python3 -m unittest -v test_k4p          # rules, mkker4.py, the user's choices (host cc)
/usr/bin/python3 prove_fail.py                    # every mutation fails its case
python3 ../../mkonline.py SBKER4 "Keriotosse! (Japan).cue" OUT --lib LIB   # mkker4.py, then mkdisc.py
KER4_CUE="Keriotosse! (Japan).cue" KER4_DISC="OUT/AetherOnlineGames/SBKER4/SBKER4.cue" /usr/bin/python3 -m unittest -v test_k4p
```

The input is the retail disc only: `mkker4.py` refuses any other Track 01 (K10a, val6 and every other build
included); every track after 01 is the player's own. A TOSEC image whose 2,048-byte sectors equal Redump's rebuilds to
the same Track 01 (all 36,718 sectors measured). The layout is the user's K10a one, built from the retail files:

- root: `0` = XBAND LOADER.BIN, FLD_KNL.BIN, KERIIP.BIN, XBMAP.BIN, GAMEINFO/{GAMEINFO.BIN, XBLIBNET.BIN},
  XBAND/{DRAMDB.BIN, XBAND.BIN, XBAND.DAT}, KERI/;
- KERI/ (the game directory, in the retail root's own two sectors): the 66 other retail files at their retail LBAs,
  and `0` = the retail kernel with three pool words on the hook, the hook image (.text and .data) after it;
- KERIIP.BIN: the retail IP (0x2000 bytes) with `hook_boot` (.text2) at 0x06003400 in its zero tail and the AIP's jsr
  literal IP+0xFB4 (sole loader 0x06002F56) on it. The shared save's home 0x06003300-0x06003387 stays zero;
- the boot IP (sectors 0-15) as the user's K10a has it: the retail header with area JTUBKAEL, IP size 0x1000, first
  read 0x00280000, the retail security code, Sega's eight area codes and a jump to the LOADER (every region boots);
- GAMEINFO title `KERIOTOSSE 4P` (the helper's `ROOM_GAMES` has `("KERIOTOSSE 4P", 4, K_LOCKSTEP, 2, 6)`).

New sectors go after the last retail file (36,568) with a fresh postgap. mkonline runs mkdisc with
`--mailbox 060F3BFC --save KERIOTOSSO0:06003300:5C --zero-unread`. This hook (hook.bin md5
`4fd3cbcc71af8283c83ab0e45de62175`, code+data+bss 9,640 of 22,416 bytes at 0x060F6000, .text2 288 of 3,072 at
0x06003400) gives match id **C1D6678E** and Track 01 md5
`2da9ce8ea86dc509d27dd7ddcd079421` with switchboard.bin c5f53bf1 (another switchboard build gives another Track 01;
the match id does not depend on it). A `DIAG=1` build (lsnet's bench dump) must be redone clean before mkonline
(`test_k4p` checks build/ has no dump). There is no `HARNESS=1` build (no rig mailbox for this hook).

## What it hooks, and why

The kernel's three pool words point at the hook: 0x060040A4 (first kernel call, retail 0x0600B024), 0x060042E0
(main-loop slIntFunction, retail 0x06012570), 0x060042FC (module dispatch, retail 0x0601D000), the user's K10a sites.
K10a's game files are the retail ones byte for byte (66 of 67; its kernel differs only in those three words), so the
rest is K10a's: `ker_logic.h`, `ker_patches.h` (RAM patches of MENU, STORY, GAME1-9; every entry reads its orig on the
retail files, `test_k4p` Customisations with `KER4_CUE`), `ker_cdda.h` (equal to the retail cue's), `ker_asm.S`,
`ker_abi.h` and the addresses in `keriotosse.h`, plus K11's two GAME5 entries and `ker_g5_rand` under `-DKER_R1_FIX`.

**Boot (`hook_boot`, replacing K10a's stub).** The switchboard copies KERIIP.BIN to 0x06002000, writes the mailbox
and the shared save, and enters the IP; FLD_KNL loads KERI/0 to 0x06004000; the game's own AIP then calls `hook_boot`
in place of the kernel. It copies the hook image from 0x060170E8 (cache-through: the CD load wrote it) to 0x060F6000,
zeroes LWRAM and 0x060170E8-0x06100000 but the mailbox's 16 bytes and the image (K10a's stub zero table, plus its own
body 0x060E2000-0x060E2FC0, 0x060EEC00-0x060EF000, its XBLIBNET 0x060F3C00-0x060F5DB0 and the glue past the hook; a
range holding the stack pointer stops 1 KB below it: `k4_zero_range`, case boot), takes the shared save into its bss
and clears its magic, and jumps to 0x06004000 as the AIP would have. It touches nothing below 0x060170E8 but the
save's magic: Aether's guard home 0x06000034, SYS_EXECDMP 0x0600026C, guard 0x060003C0-0x060003FF and stub
0x06002800-0x06002D47 are outside every range (`test_k4p` case boot; `test_igr_ranges` covers this hook and its save).

| K10a (XBAND, 2 consoles) | Here (lockstep, 1-4 consoles) |
|---|---|
| XBLIBNET exchange, once per hooked slSynch | `ker_step()` once per hooked slSynch: this console's pad up, this run's bundle in (lsnet.h, 2-byte pads, 4 seats) |
| P1/P3 on the dialling console, P2/P4 on the other | seat k (console k, its first valid pad) is P*k*; seats past the session, or absent at run 0, are CPU players |
| the dialling console's RNG and flag byte adopted at bring-up | RNG = the helper's session seed; flag byte \|= 0x20 (CHEK sets 0x80 and clears 0x40 on every console: CHEK 0x0601D0D0, unconditional) |
| load barriers (H9 trampoline) | none: a slower load only makes the others wait at the next step |
| the XBAND VBL task | V-Blank-IN chained (K10a's synthetic-RTE ISR): reads the UART every field, an old run (info 0) after 30 quiet fields |
| post-match Main Menu / pause Quit -> XBAND OS | the same exits, back to Aether through its guard (`ls_sysres`; SMPC SYSRES only without the guard); a player's A+B+C+Start is the leave (below) |

- **Transport:** `lsnet.h` with `LS_SEATS 4`, `LS_PADW 2`, `LS_TX_MASKED`, `LS_KEEPALIVE` (info 0) and
  `LS_DROP_RESETS`. lsnet runs in the VBL or in the main context with interrupts masked, except
  `ls_wait`: while the step waits (`k4_in_wait`) the game's VBL keeps running and the hook's VBL does no UART work.
  The aux hash is the lockstep RNG folded to 8 bits. The wait resends its STALL by lsnet's own spin clock (~0.5 s
  under v2), as the old 30-field cadence. A keepalive with `LS_STALL` would, when its run is the
  last one the helper had (the run before a load went unsent), open a wait there: a go-back and the load measured as
  a round trip, raising the input delay (`test_k4p` case keepalive, against the helper's `LsFeed`).
- **Saves (the user's choice, as SBBOMB v0.2): every console plays the host's online record; only the host writes.**
  The online save is `KERIOTOSSO0` (MENU's name string 0x06021848 `KERIOTOSSE0` -> `...SO0` online), never the retail
  `KERIOTOSSE0`. The switchboard leaves the host's file (mkdisc `--save KERIOTOSSO0:06003300:5C`, own = host) at
  0x06003300; `hook_boot` takes it. At each MENU entry (`ker_menu_bup_wrap`) only the host's console runs MENU's BUP
  init (BUP_Init for its writes); then every console copies the shared record when MENU's loader would take it (92
  bytes, its checksum: `k4_save_ok`, case save), else MENU's defaults (0x0603F94C). Flag 0x20 keeps the game's own
  writers off on every console; the record writer's three callers (pools 0x0601F6A8, 0x0601FDF4, 0x06021B48) go to
  `ker_menu_save_wrap`: 0 on every console (as with flag 0x20), and on the host the writer itself with the flag
  cleared for the call, the checksum byte it stores put back, so every console's record stays alike. Its failure
  dialog (pool 0x06021A60) is a no-op online, as the loader's (0x06021908). The host's BUP init and write only take
  that console longer: the others wait at the next step. STORY's reload-and-write (0x0601D69A, behind flag 0x20) stays
  off online, as in K10a: STORY progress is not saved online (every character is unlocked online anyway).
- **Mailbox 0x060F3BF8/0x060F3BFC** (session seed, START seed `4C53 <seats> 02`), as before; `hook_boot`'s zero pass
  keeps 0x060F3BF0-0x060F3BFF. The default 0x06005FFC lies inside the kernel load (0x06004000-0x060170E8). The hook
  reads both words in the kernel's first call and clears them; a seed outside 1-4 seats of this wire is the offline
  game.
- **Hook memory:** 0x060F6000-0x060F85A8 (code, data; bss zeroed by `hook_boot`), in K10a's glue window
  (0x060F6000-0x060FB790, which `hook.ld` asserts; the user's ledger found no pool load into 0x060F0000-0x060FB7FF and
  0x060F2000-0x060FB7FF untouched under a canary; SGL's TransList starts at 0x060FB800). .text2 (`hook_boot`)
  0x06003400-0x06003520 in KERIIP.BIN's tail (the IP's code ends at 0x060032AB, its RAM words are 0x060032B0/2, the
  shared save 0x06003300-0x06003387; `hook.ld` asserts .text2 between 0x06003388 and the kernel at 0x06004000), dead
  once the kernel runs. Nothing is linked in Aether's in-game-reset stub 0x06002800-0x06002D47.
- **The user's choices, all on (the disc is online only):** every character and stage unlocked, GAME9 in VS (below),
  the 60 s VS select timer with auto-pick and CPU fill, straight to the VS select, the intro movie and the TrueMotion
  splash skipped, post-match / pause quit back to the menu, the atan2(0,0) and GAME5 lightning fixes
  (`test_k4p` Customisations).
- **GAME9 in VS:** MENU's stage count is the unlock byte + 3 (0x06020B12 `add #3,r13`); with the unlock at 5 it is 8
  (GAME1-8). `ker_menu_always` makes it `add #4`, so 9: stage 8 is module 19, GAME9 (MENU 0x06020F74 returns stage +
  11). Mednafen (offline, below): Down from the first stage picks it and GAME9 runs. STAGE.SPR has only eight
  previews, so its preview is garbage and its sign is blank; GAME9 is the story's last stage, the dragon, with one
  player on the field (its pad binder 0x0601D670 takes the first pad for player 0 only).
- **Leaving:** St A C B held together in one field of this console's own pad (`k4_field`, judged in the VBL and at
  each step) is the leave: that step's pad goes up with all four, which lsnet's LEAD says as 0x80. The helper idles
  that pad from that packet on, so the press never reaches a bundle; the host's leave ends the game for everyone,
  anyone else's takes only that console out (RESET) and the others play on with an idle pad in its seat. A step's pad
  never carries all four unless one field held them (`k4_step_pad`): presses from different fields since the last
  step (a load, a slow frame) are OR'ed into it, and a bundle pad holding all four, from a guest, once reset every
  console at one run (the path in the game is not located; the kernel's own combo is gated). The game's own
  A+B+C+Start reset stays gated off online (K10a's `ker_kernel_online` 0x06004448 -> `ker_zero8`).
- **Session end:** the helper's RESET (a leave, a switch, a restart), K10a's post-match Main Menu / pause Quit, or
  carrier lost while waiting (`LS_DROP_RESETS`): SYSRES. The helper sees the last two as the line going, not as a
  leave.
- **D24/D25:** every game routine is called through a volatile pointer; every entry saves MACH/MACL; built with
  `-mhitachi`.

## GAME5 lightning (K11's fix)

GAME5 registers a V-blank function, 0x06022478, that runs a lightning flash. Every 30 VBLs it draws `slRandom`
(0x06012270), whose state 0x060FFF3C is the lockstep RNG and the check word. The lockstep wait makes the number of
VBLs per step differ between consoles, so the draws land on different steps and the consoles fork. K11 points the
hook's two `slRandom` pool words, 0x0602260C (loader 0x060225C0) and 0x060226D0 (loader 0x06022670), at
`ker_g5_rand`. That is the same LCG and return shaping on a private word (`ker_g5_seed`), with no call and MACL kept,
so only lockstep code draws the RNG. Two `ker_game5_online` entries and `ker_asm.S` `ker_g5_rand`, both behind
`-DKER_R1_FIX` (Makefile `HOOK_CFLAGS` and `HOOK_ASFLAGS`). The lightning and thunder still run per VBL on each
console, at different moments on each. That is cosmetic: the flash state 0x06048AD8..0x06048AE8 has no reader outside
the hook.

GAME5 is reachable online: K10a's `ker_menu_always` makes MENU's stage select read 5 for the unlock byte
(0x06020B0E), so VS offers 8 stages and Up x4 from the first stage is GAME5 (MENU 0x06020AE8 returns the stage,
module index = stage + 11).

## Evidence

- `test_k4p.py` (42 tests; 10 need `KER4_CUE`/`KER4_DISC` or build/): eight logic cases over a host build of `lsnet.h` configured
  as `hook.c` (`host_test.c`): seats, local pad, pad map, step pad, and the leave read back with the helper's
  `LsUpParser` (LEAD 0x80 exactly from a field holding St A C B; never from presses in different fields, three of the
  four, or the keepalive; no LEAD byte before the rate), and the keepalive: after 30 quiet fields, run - 2, pad 0,
  info 0, which the helper's `LsFeed` takes with no go-back, wait or delay. Source rules:
  `hook.c`'s LS_ knobs are the host build's, the VBL does no UART work during a wait and the flag brackets the unmask,
  the step ends nothing on a bundle's pads. The shipped build has no DIAG dump. R1Fix: the GAME5 table holds both
  redirects with orig 0x06012270; the Makefile builds both objects with the flag; `ker_g5_rand` in build/hook.lst has
  no jsr/bsr/jmp/braf/bsrf/trapa, no MACH/GBR, MACL saved then restored, the state word `_ker_g5_seed`; with
  `KER4_CUE`, both pool words read 0x06012270 on the retail disc and each has exactly one mov.l @(disp,PC) loader in
  GAME5.BIN. The wire
  itself is `patches/common/tests/test_lsnet.py`'s.
- Retail (2026-12-13): `test_k4p` 42 tests (with `KER4_CUE` and `KER4_DISC`, none skipped): the logic cases plus
  save (the checksum of MENU 0x06021804, the shared save taken only when MENU's loader would) and boot (the zero
  ranges); Retail (only the Redump Track 01; the kernel's three words and the image after it; KERIIP.BIN and the boot
  IP); Boot (hook_boot's order, cache-through read, one jump out, its link); Save; Customisations (every @table entry
  reads its orig on the retail files, over 150); Guard; Online (mkonline's retail entry); Layout (the built disc: the 66
  files at their retail LBAs, KERI/0, KERIIP.BIN, the boot IP, the title, LOADER first, the audio tracks untouched).
- `prove_fail.py`: 53 mutations, each fails its case or test class (against an unchanged copy that passes).
- Mednafen 1.32.1 (`ss.cart none`, offline, a probe of the built disc with KERIIP.BIN as the system IP and the root on
  KERI/): `hook_boot` copied the hook and entered the kernel; Masudaya logo, title menu, VS character select with every
  character (offline timer 20), stage select, a four-fighter GAME2 match, and GAME9 from the stage select. Not the
  switchboard launch, no session.
- The rig runs below (Aether's bench, not in this repository) were on the K10a build before the move to lsnet.h (its
  own copy of the same wire, hook.bin md5 `ee0b3479525e159c96423a98c3e6ff4d`, match A7EE8FB3). The game logic is the
  same; the retail build has not been run on the rig or on hardware.
- Emulator rig (2026-12-02): four Windows modem-kit Beetle consoles booting this disc cold, each switchboard dialling
  its own Aether sbhelper (session file, P1-P4, pad 2; the kit's modeled CONNECT; bytes into each Saturn paced at 16
  per 2 emulated fields at 14400 baud spacing). Every switchboard launched the game and every hook took the mailbox
  (session from frame 1287-1289); VS select, then a four-fighter GAME1 match; 0 desyncs (the host's RNG hash compare)
  and the same bundle digest on all four helpers to bundles 0-3599; 0 rx errors, 0 go-backs. An earlier run without
  the rig's pacing (the helper paces by wall time; the rig ran at 0.4x real time) overran the kit's 16-byte FIFO
  1,000-2,000 times per console and logged desyncs: the 8-bit check let corrupted bundles through. On a real line the
  helper's pacing keeps the FIFO from overrunning; not measured on hardware. (lsnet.h now resyncs after an overrun.)
- GAME5, four consoles (2026-12-02, the same rig, P1 picks stage 5 with Up x4 then A):
  - **Without the fix** (match 59224F10): all four entered GAME5 at run 535. The host's hash compare logged
    653 desyncs, the first at lockstep frame 620 (seat 2's hash differed from the other three). The lockstep RNG,
    sampled at each run's first field, differed between consoles on 2,571 of 4,008 GAME5 runs. The hook's
    VBL counter 0x06048AE4 differed on 3,924 of them.
  - **With the fix** (match 5E9B64AE): all four entered GAME5 at run 551 (field ~3,345) and played 4,971 runs there, to
    field 14,000. 0 desyncs, the same bundle digest on all four helpers (bundles 0-5399), and the lockstep RNG equal on
    every run. 0 rx errors, 0 go-backs. The hook's VBL counter still differed on 4,618 of 4,971 runs (the phase
    difference is still there). `ker_g5_seed` moved 339 times on console 1 and differed between consoles on 443 runs, so
    the lightning drew its private word and stayed out of the check.
  - Fixed disc, VS GAME1 for 10,000 fields with 0 desyncs and the same digest on all four helpers (bundles 0-3599).
- The leave, with this repository's unmodified helper (becbe1f `helper/`, sbhelper.py md5
  0ea7aca3041906667845a2e7bf3625f2), 2026-12-03: four modem-kit Beetle consoles boot the disc (match A7EE8FB3) cold,
  SAT1 makes the room and picks the game, the others join, SAT1 starts. A press is A+B+C+Start held 30 fields from
  3,000 fields after the hook armed, in a match. 0 UART overruns on every console in every run.
  - Guest leaves alone: SAT2's hook set its leave at run 781; its helper "pressed A+B+C+Start at run 780: leaving",
    RESET; SAT2 reset 13 fields later and its front end dialled again. The host played seat 2 as an idle pad; SAT1,
    SAT3 and SAT4 played on to runs 2592-2599, the same bundle digest on all three helpers, 0 desyncs.
  - Host ends for all: SAT1's leave at run 789; "every console stops at frame 796", all four consoles reset at run 796
    and dialled again.
  - Line drop: SAT3's DCD low and its call closed (MODELED): its hook reset 20 fields later (carrier lost while
    waiting) and its front end dialled again; the other three played on to runs 2550-2553, digests equal, 0 desyncs.
  - Before (A/B, the disc before the leave, 5E9B64AE): SAT2's A+B+C+Start went into the bundles, and all four
    consoles reset at run 856 by themselves with no stop frame.

## Open

- The retail build: not run on the rig, MiSTer or hardware. Measure there: the switchboard launch to the first run on
  every console (D18), RAM read before written after `hook_boot` (D16), every return through Aether's guard as host
  and as guest, the host's save written and read back, a US console (the JTUBKAEL boot IP).
- The AIP's 22-word write (0x06002E20: r7 = *0x06000260, the 22 longs at 0x06002E48 to r7, 0x060002DC = r7, the old
  0x060002DC kept in its copy's last long) lands at 0x06000D00-0x06000D57: 0x06000260 = 0x06000D00 on JP BIOS 1.01 and
  US BIOS 1.00 (Mednafen, measured 2026-12-13; the IP only reads it). Retail boot, JP, before/after: of 0x06000000-
  0x06000FFF only BIOS words, 0x060002DC and 0x06000D00-0x06000D57 changed; Aether's 0x06000034-0x0600007F, 0x0600026C,
  0x06000284, 0x060003C0-0x060003FF and stub 0x06002800-0x06002D47 are outside it. No overlap (emulator tier).
- GAME9 in VS is the dragon with one player: keep it or not is the user's call.
- Real hardware: not run.
- One Saturn left plays on (the helper's rule); the hook takes the helper's RESET if it ever sends one.
- The Satiator's behaviour after SYSRES (back to the switchboard image, or to the menu) is not measured.

## Credits

LikeAGFeld: the Keriotosse XBAND port (val6 rc r2, K10a with the atan2(0,0) fix, K11's GAME5 fix) whose game logic,
patches, choices and boot IP this disc carries. R11: the switchboard, lsnet.h, hook.mk, mkdisc, mkonline and the
lockstep hook pattern.
