# Three Dirty Dwarves (USA): three players online from the XBAND build val12

Three consoles, one player each: console k's pad is P*k*. Aether's port of the Three Dirty Dwarves XBAND build val12
(build_id 3DD1000C; Track 1 md5 `d90aadb743651196713b5780a5bb7639`) to this repository's lockstep: val12's hook sites,
game addresses, pad logic (`tdd_logic.h`) and rules, with `patches/common/lsnet.h` as the transport and
`patches/common/hook.mk` as the build. val12 is the newest 3DD gameplay build (a later disc adds only lobby-return
wiring). Disc: SBTDD3.

## Build

```sh
./build.sh                                        # build/hook.bin
/usr/bin/python3 -m unittest -v test_tdd3         # the logic and lsnet's sender against the helper's encoders (host cc)
/usr/bin/python3 prove_fail.py                    # every mutation of the logic and of hook.c's rules fails its check
python3 ../../mkonline.py SBTDD3 "VAL12.cue" OUT  # mk3dd.py, then mkdisc.py --mailbox 060FC0FC
TDD3_CUE="VAL12.cue" TDD3_DISC="OUT/online/SBTDD3/SBTDD3.cue" /usr/bin/python3 -m unittest -v test_tdd3   # + layout
```

`DIAG=1 ./build.sh` is the bench build (op log, reason word, lsnet's dump after ~2 s held at one run); it builds into
`build/` like the release, so run `./build.sh` again before mkonline (`test_tdd3` fails on a bench `build/hook.sym`).
lsnet's dump sends 1 MB over the line; a stage load on Beetle took up to 126 fields, so a bench session may dump while
another console loads.

The input is val12 itself, not the retail disc: its XBAND files, layout and stub are already on it, so no `lib/` files.
`mk3dd.py` refuses any Track 1 but val12's, checks every word it changes against val12's value, and changes only
/RALLY/0, LOGO.OVL, DUKSEGA.BIN, STAGE2/7/10/13/14.OVL (same sizes, same extents) and the GAMEINFO title
(`THREE DIRTY DWARVES 3P`). The match id is the CRC mkdisc takes over GAMEINFO, the IP, the library and /RALLY/0, so
it changes with every hook build: hook.bin md5 `6f2abeefb3ce73a88951ed6bfef0ec98` (5,952 B; 6,340 B to `_hook_end` of
14,440) gives match id **30B82B15**, Track 01 md5 `81f9ec40d0b6a5655da3da8f30dda53f` (switchboard.bin
`a06e7c4bc2c746a1d5a020631e733c3e`). The helper takes the disc as lockstep by its title, `ROOM_GAMES`
`("THREE DIRTY DWARVES 3P", 3, K_LOCKSTEP, 2, 6)`; val12's own title stays the two-seat relay disc.

## What it hooks, and why

val12 changed 45 words of the original game (measured: a byte diff of all 18 code images, original disc vs val12).
mk3dd points each at this hook, keeps it, or puts the original word back, and changes one word val12 left alone (the
sync read loop's, below): 46 sites.

| val12 site(s) | here |
|---|---|
| frame sync 0x0602E8F4, VBL-IN 0x0602904C, SMPC parser 0x0602EC0C, FS init 0x06028E54 | bring-up at the first frame, one `ls_step` per frame, the VBL reads the UART and sends lsnet's keepalive, the parser puts the exchanged block back |
| 11 load-by-name words, LOGO load 0x06028E7C, DUKSEGA load/post-video | one old-run STALL before each load; the ending quit; the INTRO skip |
| (not val12's) 0x06037818, GFS_NwExecOne in the sync read loop 0x060377B4 (every GFS_Load/Fread: the stage and DUKSEGA loads, all with SR.I = 15) | the masked-field clock: the FIFO read and lsnet's keepalive however long the load (below) |
| pause loops, CONTINUE, exit request, LOGO soft reset, pad resets, cdgate (0BOOT + STAGE14), R1 fade (0x0602E950/54) | val12's rules, unchanged |
| LOGO's 5 BUP words | no backup RAM online (below) |
| DUKSEGA VBL 0x060605EC | the VBL's UART work during videos |
| 3 heap-top words | kept: val12's 16,384 B carve, the hook lives above it |
| 3 name-resolve words, DUKSEGA present x3, audio push, malloc/calloc guards | original words back: no barriers, no foreground keepalives, no halter in lockstep |

| val12 (XBAND, 2 consoles) | here (lockstep, 1-3 consoles) |
|---|---|
| XBLIBNET exchange per frame, DIAL port 1 = P1, WAIT ports 1/2 = P2/P3 | `ls_step()` per frame: this console's pad (port 1, else port 2) up, the run's bundle in (lsnet.h, 2-byte pads); seat k is P*k*; a seat absent at run 0 or past the session is an unplugged pad |
| DIAL's RNG, counter, BUP record adopted at bring-up | RNG = the helper's session seed, VBL counter = 0, pads reset, on every console |
| load / name / CD-outcome barriers, video long ops | none: a slower load only makes the others wait at the next step; the CD poll still completes inside the step (cdgate) |
| quit to XBAND (ending, CONTINUE No) | the same exits (every console does SMPC SYSRES at that run); a player's A+B+C+Start is R11's leave (below) |

- **lsnet.h:** `LS_SEATS 3`, `LS_PADW 2`, `LS_TX_MASKED`, `LS_KEEPALIVE` (info 0, as before; `load_note()` sends
  STALLs), `LS_DROP_RESETS`. The helper's RESET and a carrier lost in `ls_wait` reset the console (`ls_sysres`); the
  ending and CONTINUE's No do too. `fatal()` (a CD read stuck 30 s, an unreachable BUP entry) still stops masked and silent.
- **Concurrency:** the main context's lsnet calls run masked, except `ls_wait`, during which `t_in_wait` keeps the VBL
  off the UART (the game's VBL work and music go on). The SMPC parser touches no lsnet state.
- **Pads on the wire:** the game's word (b0 Down .. b7 Start .. b12 L) is mapped one to one to the two bytes
  (R L D U St A C B | R X Y Z L), so A+B+C+Start is 0x0F00 as for every 2-byte hook. No pad the hook sends can be
  0xFFFF or 0xFFFE (bits 2-0 of the low byte are never set).
- **A step's pad:** the presses since the last step and the pad now, only the pad now after more than 8 fields
  without a step (a load, a loading screen, a video). St, A, C and B go up all four only when one parse of this
  console's pad held them together (or the last parse still holds them); presses of them at different moments keep
  only those held now.
- **Leaving (R11's leave):** lsnet's LEAD carries 0x80 on every packet whose pad has St A C B: the step's packet and
  `ls_wait`'s STALL resends of that run, never a keepalive (pad 0) and never before the helper's rate (A5 has no
  LEAD). The helper latches the first: it idles that pad, and the host's leave ends the game for everyone, anyone
  else's takes only that console out. The game's own soft reset stays off online (the title's SYS_EXECDMP does
  nothing, the in-game exit request is inert).
- **Keepalive:** lsnet's: an old run (info 0, as the port sent it) every 30 fields (8 before the rate) while nothing
  else went up; each load-by-name first sends one old-run STALL, so the helper allows 6 s of quiet there. Videos and loading screens keep the VBL, so the VBL sends it. The game
  reads files with SR.I = 15, so there the sync read loop's GFS_NwExecOne (pool 0x06037818, its only reference) polls
  the SH-2 FRC (0xFFFFFE12 H then L, masked; TCR 0xFFFFFE16's clock, phi/8 by default, 55,983 ticks a field at
  26.8435 MHz) and does the VBL's work for each whole field that went by. Polls come about 50 a field in a load
  (measured), far inside the FRC's 19.5 ms wrap. VDP2's TVSTAT VBLANK is no clock here: it reads 1 for the whole load
  (measured). Over the 18 code images no pool word reaches FRC, TCR or TOCR (the game uses the FRT only for its
  slave's input capture). Each load-by-name first sends one old-run STALL, masked.
- **Waiting:** `ls_wait`'s cadence (a STALL every ~0.5 s once the helper says v2, every ~30 ms of polls before)
  replaces the old field-counted resend, which was the same 30 fields; the field count does not move during a wait
  from a masked caller. The masked-field clock and the field counts the game logic uses (the pause loops' one step
  a field, the CD poll's 30 s limit) are unchanged.
- **Hash:** the step's check word (the RNG; once the counter is lockstepped also the counter, both fade counters, the
  pause flag and the exit timer), staged before `ls_offer` and folded (`v ^= v >> 16; v ^= v >> 8`) into the 6 bits
  lsnet sends, as the port's own send did.
- **Seats:** `t3_seats` takes 1-3 seats of a 2-byte seed, as `ls_take_seed` does with `LS_SEATS 3`.
- **Saves:** none online. Stat answers BUP_NON (1) and Read the same, Write writes nothing. LOGO(1)'s boot path then
  takes its own no-save branch (LOGO.OVL disassembly: Stat nonzero at 0x06060256 -> F54 = 0 -> 0x060602C0 ->
  defaults 0x06062FA8), the same on every console; F54 = 0 keeps LOGO's later save paths off.
- **Mailbox 0x060FC0F8/0x060FC0FC** (session seed, START seed `4C53 <seats> 02`): in val12's carve, below the hook.
  mk3dd cuts 16 bytes off the stub's 0x060EF000 zero range for it; the hook reads and clears it at the first FS init.
- **Hook memory:** 0x060FC100-0x060FF968 (val12's XBLIBNET + halter file area, one copy now; code, data, bss shipped as
  zeros; `hook.ld` asserts the end); the stub zeroes 0x060FF968-0x06100000 and restores the XOS header to 0x060FC000.
  val12's old glue in region A stays on the disc, unreferenced.
- **SHC:** every game routine is called through a volatile pointer; every entry the game calls goes through a thunk
  that saves MACH/MACL/PR, or is register-only asm (R1); built with `-mhitachi`.

## Evidence

- `test_tdd3.py` (host cc): 8 logic cases against `helper/sbhelper.py`'s encoders, and the leave through lsnet.h's
  own sender read back by the helper's `LsUpParser`: all 8,192 game words held in one parse (LEAD 0x80 exactly when
  B A C Start are all held), 1,500 random steps of 0-4 parses against a model, STALL resends, keepalives (pad 0, info
  0, no LEAD) and a packet before the rate (no LEAD). 10 source rules on hook.c (the masks, the wait flag, the VBL
  skip, the load STALL, the knobs, the staged and folded hash, no end in the step, no lsnet state in the parser).
  `prove_fail.py`: 38 mutations (26 of the logic, 12 of hook.c), each fails its case. With `TDD3_DISC`/`TDD3_CUE`
  set it checks the built disc's 46 sites, stub tables, hook image and title, that mk3dd refuses a val12 file with one
  bit changed, and that build/hook.sym has none of the bench build's symbols (a `DIAG=1` build fails it).
- The rig runs below are of the build before lsnet.h (its own copy of the same wire); the transport has changed since,
  the game logic not. Not re-run on this build.
- Offline smoke (one kit Beetle console, LOADER boot with Start held): the SEGA logo, then the title at frame 2400,
  then STAGE1 play; BUP works offline (F54 = 1). Offline, a STAGE1 clear shows STAGE CLEARED, waits for Start and loads
  STAGE2 (PIT BULLY).
- Emulator rig (Aether's bench, not in this repository): three (or two) Windows modem-kit Beetle consoles booting the
  disc cold, each front end dialling its own helper (session file, pad 2, the kit's modeled CONNECT, 16 bytes into
  each Saturn every 2 emulated fields at 14400-baud spacing). Every number below is rig-tier: emulated drive timing, a
  shared PC at 100% CPU, every console held to 20 fields per wall second, helpers with 10x Saturn-silence limits. Base
  = the build before the masked-load clock and the paced pause, run at the same time as the new one:

  | 12,000 frames, P2 pauses at session frame 3000 and 3200 | base | new |
  |---|---|---|
  | longest stretch the hook's field count stood still (masked) | 164 fields (STAGE1 load) | 25 (a copy after the load, no read) |
  | longest stretch a console sent nothing | 149 fields | 29 |
  | UART overruns in the session (P1/P2/P3) | 24/0/0 | 0/0/0 |
  | runs per field in the pause (most, any 120 fields) | 2.0-2.3 (earlier runs 4.2-5.3) | 1.0 |
  | sticky "every 5 runs" switch (helpers) | 2 of 3 | 0 of 3 |
  | input delay (host, frame-weighted median / at the end) | 28 / 27 | 9 / 10 |
  | desyncs / bundle digests | 0 / equal to 8999 | 0 / equal to 7799 |

  The masked STAGE1 load overran the FIFO and stretched the helper's round-trip samples, and the unpaced pause flooded
  the line; with both fixed the round trips were 319-417 ms. With the step-pad rule added: 12,000 frames, 0 desyncs,
  digests equal to bundle 7799, delay median 8, 0 overruns, longest silence 29 fields.
- Masked loads measured by the hook (the longest load of each stage, fields): STAGE1 126, STAGE2 92, STAGE3 119,
  STAGE6 78, STAGE4 123, STAGE13 60, STAGE5 114, STAGE12 53, STAGE11 80, STAGE8 100, STAGE7 114, STAGE15 94,
  STAGE10 77, STAGE9 101, STAGE14 99: at most 126 fields (2.1 s) on Beetle's CD timing.
- Stages, CONTINUE, ending (the bench build: an op and a run written ahead into every console, applied inside that
  run's step; 1 the stage is won as 0x0602A4FC(60, 1), 2 everyone is down as (60, 0)): all 15 stages in one session,
  every stage loaded on all three consoles, digests equal at all 20 checkpoints to bundle 11999, 0 desyncs, 0
  overruns; the ending video played on every console, then the LOGO load at 0x06028DAC reset the consoles. CONTINUE's
  countdown reset all three at one run; P1's Yes reloaded the stage and play went on.
- Two consoles (P3 unplugged): 9,000 frames with P2's pause, 0 desyncs, delay median 10, 0 overruns.
- The leave, with the helper at switchboard becbe1f: a guest's A+B+C+Start took only its console out (the others
  played on, digests equal at all 8 checkpoints); the host's ended the game for all three at one frame; a line drop
  reset that console 20 fields later and the others played on. Before the leave, a guest's A+B+C+Start told its helper
  nothing and did nothing in the game (the soft reset is off).

## Open

- Real hardware: not run. This build (lsnet.h): not run on the rig.
- Inherited from val12, not re-measured here: the counter's +1 per step, the fade's spins without a step, the heap
  carve's high-water. Every stage was reached, but each was won by the bench build ~20 runs in: the bosses, a natural
  win and STAGE14's boss race were not played.
- Masked work outside the read loop is not covered: after the STAGE1 load the game copies for 25 fields with no read
  (0.4 s). The longest load on a real drive is not measured.
- The Satiator's behaviour after SYSRES (back to the switchboard image, or to the menu) is not measured.

## Credits

The Three Dirty Dwarves XBAND build val12 and its port's hook sites, pad logic (`tdd_logic.h`), cdgate and R1 fixes
(xbandpatcher, BSD-3-Clause): reused here. Aether: this lockstep port. R11: the switchboard, lsnet.h, hook.mk and the
hook pattern.
