# Keriotosse! (Japan): four players online from the XBAND build K10a

Four consoles, one player each: console k's pad is P*k*. Made from **Aether's Keriotosse XBAND port K10a** (an XBAND
build with the atan2(0,0) fix; Track 01 md5 `d0fc4bbcf3741c69739ef2a160dfa4fd`) and K11's GAME5 fix (see "GAME5
lightning"), on this repository's lockstep transport (`patches/common/lsnet.h`, `hook.mk`). Disc: SBKER4; the two-seat
relay disc SBKERIO (XBAND build val6 rc r2) stays as it is.

## Build

```sh
./build.sh                                        # build/hook.bin (hook.c + K10a's ker_asm.S, patches/common/hook.mk)
/usr/bin/python3 -m unittest -v test_k4p          # the rules over lsnet.h against the helper's encoders (host cc)
/usr/bin/python3 prove_fail.py                    # every mutation fails its case
python3 ../../mkonline.py SBKER4 "K10A.cue" OUT   # mkker4.py, then mkdisc.py --mailbox 060F3BFC
KER4_CUE="K10A.cue" KER4_DISC="OUT/online/SBKER4/SBKER4.cue" /usr/bin/python3 -m unittest -v test_k4p   # + layout
```

The input is K10a itself, not the retail disc: its XBAND files, layout and stub are already on it, so no `lib/` files.
K10a is shared as an image like the other XBAND builds. `mkker4.py` changes only `/KERI/0` (same size, same extent)
and the title in `GAMEINFO.BIN` (`KERIOTOSSE 4P`), and refuses any other Track 01. This hook (hook.bin md5
`1b3a10f8fe61f0d885748f813ebf2ec9`, 7,768 bytes) gives match id **154E45FB** (Track 01 md5
`1af1745f3a7e8f34e3a279f2597f3042` with switchboard.bin a06e7c4b). The helper's `ROOM_GAMES` already has
`("KERIOTOSSE 4P", 4, K_LOCKSTEP, 2, 6)`. A `DIAG=1` build (lsnet's bench dump) must be redone clean before mkonline
(`test_k4p` checks build/ has no dump). There is no `HARNESS=1` build (no rig mailbox for this hook).

## What it hooks, and why

K10a's three kernel pool words now point at the hook (`/KERI/0` kernel image): 0x060040A4 (first kernel call,
was 0x060F9384), 0x060042E0 (main-loop slIntFunction, 0x060F93C8), 0x060042FC (module dispatch, 0x060F9468).
Everything else is K10a's: `ker_logic.h`, `ker_patches.h` (orig-verified RAM patches of MENU, STORY, GAME1-9),
`ker_cdda.h`, `ker_asm.S`, `ker_abi.h` and the addresses in `keriotosse.h` come from K10a's glue, plus K11's two GAME5
entries and `ker_g5_rand` under `-DKER_R1_FIX`.

| K10a (XBAND, 2 consoles) | Here (lockstep, 1-4 consoles) |
|---|---|
| XBLIBNET exchange, once per hooked slSynch | `ker_step()` once per hooked slSynch: this console's pad up, this run's bundle in (lsnet.h, 2-byte pads, 4 seats) |
| P1/P3 on the dialling console, P2/P4 on the other | seat k (console k, its first valid pad) is P*k*; seats past the session, or absent at run 0, are CPU players |
| the dialling console's RNG and flag byte adopted at bring-up | RNG = the helper's session seed; flag byte \|= 0x20 (CHEK sets 0x80 and clears 0x40 on every console: CHEK 0x0601D0D0, unconditional) |
| load barriers (H9 trampoline) | none: a slower load only makes the others wait at the next step |
| the XBAND VBL task | V-Blank-IN chained (K10a's synthetic-RTE ISR): reads the UART every field, an old run (info 0) after 30 quiet fields |
| post-match Main Menu / pause Quit -> XBAND OS | the same exits (every console does SMPC SYSRES at that run, back to its switchboard); a player's A+B+C+Start is the leave (below) |

- **Transport:** `lsnet.h` with `LS_SEATS 4`, `LS_PADW 2`, `LS_TX_MASKED`, `LS_KEEPALIVE` (info 0) and
  `LS_DROP_RESETS`. lsnet runs in the VBL or in the main context with interrupts masked, except
  `ls_wait`: while the step waits (`k4_in_wait`) the game's VBL keeps running and the hook's VBL does no UART work.
  The aux hash is the lockstep RNG folded to 8 bits. The wait resends its STALL by lsnet's own spin clock (~0.5 s
  under v2), as the old 30-field cadence. A keepalive with `LS_STALL` would, when its run is the
  last one the helper had (the run before a load went unsent), open a wait there: a go-back and the load measured as
  a round trip, raising the input delay (`test_k4p` case keepalive, against the helper's `LsFeed`).
- **Saves:** none online: each MENU entry copies MENU's 92-byte defaults (0x0603F94C) over the record; flag 0x20 keeps
  both writers from running. No backup RAM access online.
- **Mailbox 0x060F3BF8/0x060F3BFC** (session seed, START seed `4C53 <seats> 02`). K10a's stub zeroes
  0x060EF000-0x060F3C00 after its copies (its zero table, measured from the K10a disc); mkker4 cuts 16 bytes off that
  entry. The default 0x06005FFC lies inside the kernel load (0x06004000-0x060170E8). The hook reads both words in
  the kernel's first call and clears them; a seed outside 1-4 seats of this wire is the offline game.
- **Stub data:** the K10a stub copied the frontend's dial strings into the old glue's buffer at 0x060FA9A0 (inside
  the hook now); mkker4 sets its rebase flag to 0.
- **Hook memory:** 0x060F6000-0x060F82B0 (code, data, bss, shipped as zeros), inside K10a's glue segment
  (0x060F6000-0x060FB790; the stub zeroes from 0x060FB790, so `hook.ld` asserts the end).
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

- `test_k4p.py` (19 tests; 5 need `KER4_CUE`/`KER4_DISC`): six logic cases over a host build of `lsnet.h` configured
  as `hook.c` (`host_test.c`): seats, local pad, pad map, step pad, and the leave read back with the helper's
  `LsUpParser` (LEAD 0x80 exactly from a field holding St A C B; never from presses in different fields, three of the
  four, or the keepalive; no LEAD byte before the rate), and the keepalive: after 30 quiet fields, run - 2, pad 0,
  info 0, which the helper's `LsFeed` takes with no go-back, wait or delay. Source rules:
  `hook.c`'s LS_ knobs are the host build's, the VBL does no UART work during a wait and the flag brackets the unmask,
  the step ends nothing on a bundle's pads. The shipped build has no DIAG dump. R1Fix: the GAME5 table holds both
  redirects with orig 0x06012270; the Makefile builds both objects with the flag; `ker_g5_rand` in build/hook.lst has
  no jsr/bsr/jmp/braf/bsrf/trapa, no MACH/GBR, MACL saved then restored, the state word `_ker_g5_seed`; with
  `KER4_CUE`, both pool words read 0x06012270 on the K10a disc and each has exactly one mov.l @(disp,PC) loader in
  GAME5.BIN. With `KER4_DISC`, the built disc's layout, and mkker4 refuses a /KERI/0 that is not K10a's. The wire
  itself is `patches/common/tests/test_lsnet.py`'s.
- `prove_fail.py`: 22 mutations, each fails its case or test class: 13 of the logic and of lsnet.h's leave encoding and
  keepalive, 6 of hook.c's source rules, 3 of K11's fix.
- The rig runs below (Aether's bench, not in this repository) were on the build before the move to lsnet.h (its own
  copy of the same wire, hook.bin md5 `ee0b3479525e159c96423a98c3e6ff4d`, match A7EE8FB3). The game logic is the
  same; the transport changed since and this build has not been run on the rig or on hardware.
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

- This build (lsnet.h): not run on the rig or on hardware.
- Real hardware: not run.
- One Saturn left plays on (the helper's rule); the hook takes the helper's RESET if it ever sends one.
- The Satiator's behaviour after SYSRES (back to the switchboard image, or to the menu) is not measured.

## Credits

Aether: the Keriotosse XBAND port K10a, K11's GAME5 fix and this lockstep port. R11: the switchboard, lsnet.h and the
hook pattern.
