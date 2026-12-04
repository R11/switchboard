# Winter Heat (USA): two to four players online from the multitap mode

Disc: Winter Heat (USA) MK-81129 V1.001 (19980105), NAS `mister/Saturn/Winter Heat (USA)/` (Track 01 md5
3a10f37b8fec880a0981868242809b28, 30 CD-DA tracks); 00EXEC.EXE md5 402ec3902a283e084ac6f04398f57fb5. The XBAND build
(`7_XBAND/Winter Heat XBAND W16 rate2`, two consoles through the relay) was the retired disc SBWHEAT.

## Build

```sh
./build.sh                                                            # build/hook.bin (DIAG=1: the bench dump)
HARNESS=1 ./build.sh && WH_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # rig/lsharness.py
/usr/bin/python3 -I mkwh.py "SRC.cue" OUT --name SBWH4                # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBWH4.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save WINTER_HEAT:002FC000:8C8
```

The disc's title is WINTER HEAT 4P: rooms give it four lockstep seats, 2-byte pads, delay 6 (helper/sbhelper.py
ROOM_GAMES), and its title waits for START (TITLE_START). mkwh.py --plain boots the game from the system IP with the
hook (no modem: the hook plays as the stock game), for one-console probes.

hook.bin is two pieces: WHIP.BIN's tail (to `_hook_end`), then `.text2` for 00EXEC.EXE's fill at 0x06018000.

## The disc

Every stock sector of Track 01 stays where it was. The stock root (1215 records, 29 sectors) becomes the game
directory WH/; after the last data sector come a one-sector root (`0` = XBAND LOADER.BIN, FLD_KNL.BIN, WHIP.BIN,
XBMAP.BIN, WH/, WHINFO/, XBAND/), the path tables (STAFF/ under WH/), WHINFO/ and XBAND/. Track 01 grows by 1109
sectors, so the audio tracks move by as many, and the 30 WH/ records that point past Track 01 (BGM*, the event themes
`aerial` ... `speedski`, CONT, END, NAME, Over) move with them. The game's GFS (SBL 2.14) reads the boot directory, so
it finds its files in WH/ by name; its GFS_Init directory table holds 1400 records. 00EXEC.EXE (WH/'s first file:
FLD_KNL loads it) is patched in place. WHIP.BIN is the game's IP (0x1400 bytes) at 0x2000 with the hook in its tail and
the AIP's last jump (through *0x060020F0, the first-read field) going through `hook_boot_ptr` instead.

## The hook

Text in WHIP.BIN's tail 0x06003400-; more in 00EXEC.EXE's "SEGA" fill 0x06018000-0x06018D74 (no literal points into it
and no run so far wrote it); bss 0x06002A00-, in the IP's security code and AIP, dead once hook_boot runs; mailbox
0x06003FF8/0x06003FFC; the shared save 0x06002100-0x060029F4 (staged by the switchboard at 0x002FC000).

- Boot (the AIP's jump): zeroes the hook's bss, takes START's seed (`4C53 <seats> 02`, 1-4 seats) and the session seed,
  moves the shared save from low RAM into the IP's security code, zeroes 0x06059800-0x06100000 (above 00EXEC.EXE; the
  game clears none of it) and low RAM, enters 0x06004000.
- Lockstep starts at the first slSynch after the title's fade-in (the literal 0x06028990 of its first call after the
  30-frame wait goes through `hook_title`). There the hook sets slRandom's state (0x060FFF3C) to the session seed and
  zeroes the field counts and the pad history.
- The step is slSynch (0x06010796, every frame of every loop in 00EXEC.EXE and the six event overlays; its first 10
  bytes jump to `hook_synch`): this console's port 1 goes up, the hook waits for the run's bundle and fills SGL's pad
  records from it: seats 1-4 on a six-player tap's first four connectors, the other 26 records empty. Every game read of
  SGL's records (five literals of 0x0600FA6C, Smpc_Peripheral) goes through `hook_per`, which is SGL's own table outside
  a session.
- The game's SGL vblank callback (0x060277EC, registered through the literal 0x0602559C, now `hook_vbl`) does per-field
  work that a session moves to the step, once per field of the frame (SGL's fields per frame, gbr+18): the 3-deep pad
  history the events read (0x0604C774 -> 0x0606D4B4), the sound sequencer (0x0603D6A6) and the palette requests
  (0x06031F74); the field counts 0x06061DC4 (+1, the events' clock) and 0x06061DD0 (+109) count by steps too. Its
  frame work (0x06042C42, the pad tables, and three more) runs when the main loop's flag 0x06056D13 is set; a session
  takes that flag at the step and hands it to the callback, so a vblank between the main loop setting it and the step
  cannot run the frame's pad work early. These are runtime literal patches (`patch`), put back when the call drops.
- Pads: SGL-style digital bits active high, `R L D U St A C B | R X Y Z L` and three low bits: A C B as the frame's
  first field read them, XORed with the second field (so a pad from a console without them reads as steady). The
  history gets the first field's pad, then the second's: a tap inside one frame still makes its two edges, as it does
  on the stock game at 30 frames a second. A pad with U and D together drops D, so no pad reads as the helper's FFFF or
  FFFE. The wire is Bomberman's v3.
- A player with no pad reads record -1: the hook keeps a no-buttons record in front of the table (the stock table has
  SGL's "SEGA" fill there). Without it, whatever the hook kept there was read as a pad, and in Beetle the session
  left for the BIOS CD player 16 fields after arming.
- Records' dates: in a session the game's reads of SGL's status (six literals of 0x0600FA64; the RTC goes into every
  record and the save's checksum) go through `hook_stat`, a fixed 1998-01-05 12:00, from boot: two consoles that
  formatted their records at different times otherwise differ from run 0.
- The title's countdown to the attract demo (0x06061DC8 against the literal 0x06028BEC, 0x100000) never ends in a
  session: the title waits for START. The soft reset (A+B+C held and a START edge on any player's pad, back to the
  title) is off in a session (its mask, the word literal 0x06025342, 0x0700 -> U+D): the room's restart does that.
- The shared save: the game's backup RAM calls (SBL BUP 1.25's wrappers; literals 0x0601AA80 BUP_Init, 0x0601AA98 and
  0x0601AC40 the BIOS table) go through the hook: in a session one internal device holding exactly the host's
  WINTER_HEAT (0x8C8 bytes: options and records), writes in RAM only, the date stamp the shared one. The game calls
  Stat, Dir, Read, Write and SetDate.
- The UART is read only in main-loop context: at the step, while waiting for a bundle, and through SGL's idle
  callback (gbr+972, which slSynch calls while it waits for the vblank), so the 16-byte FIFO is read through an event's
  two-field frame. No interrupt touches the cart.
- The check (lsnet LS_PARTS) comes in four parts by run: slRandom ^ the main loop's frame clock, SGL's fields per
  frame, the field count 0x06061DC4, and the drive's status code with HIRQ's PEND (CR1 and HIRQ read at the step).
  Each part goes up at one run in 16 (fields per frame at 16k+4), so a change of fields per frame one step off on one
  console shows as fields first with fpf equal (below, run E).
- While the step waits for a bundle (lsnet LS_FREEZE) hook_vbl samples port 1 and does not call the game's callback.
- Built with `-mhitachi` (hook_vbl runs in the vblank-in interrupt).

## Game facts (stock disc)

- SGL game (GCC) with SBL GFS 2.14 / CDC 1.22 / BUP 1.25 / SND. 00EXEC.EXE loads at 0x06004000 (350192 bytes); main
  0x060250CC; gbr 0x060FFC00, stack below it. The six event overlays PRG_*.BIN load at 0x06070000.
- slSynch 0x06010796 (its entry from slInitSystem falls through from 0x0601077C) calls slRandom 0x0601088C (C rand,
  0x41C64E6D / 0x3039, state gbr+0x33C) every call, then waits for gbr+19 with the idle callback.
- The main loop 0x060251BC: flag 0x06056D13 = 0x80, 0x0604375E, slSynch, the state's function. Other loops (the
  events, fades) call slSynch directly or through 0x06027864.
- Loads block: GFS_Fread (0x06047D64 -> 0x0601B2B2) and the NwFread loop 0x06024C56 poll the drive without a frame
  wait, so a load takes no step on any console.
- Pads: SGL's Smpc_Peripheral (30 records of 0x18 at 0x0600FCA8). The game maps players to records through
  0x060631A8 (-1: none) and keeps its pad tables at 0x06062D5C-0x06062D94 (0x06042C42, frame work) and the 3-deep
  per-field history 0x0606D4B4 (6 bytes a player, 0x0604C774) the events' mash speed (0x0604C8FE) counts edges in.
- Main menu: 11 EVENT HEAT, ARCADE MODE, INDIVIDUAL MATCH, CUSTOM HEAT, OPTIONS. Character select: players join with
  START on their pad. Events seen with four players: speed skiing (two at a time, 1P/2P then 3P/4P heats), ski jumping,
  downhill and skeleton (one at a time), short track (all four at once), slalom (two at a time), aerial.
- A+B+C held with a START edge on any player's pad (0x06025228, every main loop frame) goes back to the title.
- Fields per frame (SGL's SynchConst, gbr+18): 1 in menus, 2 in the events. Only main-loop code writes it: SGL's init
  (0x0600DC3E, slInitSystem 0x06010340), its TV mode change 0x0600E764 (0x0600E81A-0x0600E822 round it up to even when
  a 640/704-wide mode starts), slDynamicFrame 0x0600E9C4 (3 while it waits for VDP1's draw end, put back before it
  returns), and the game: 1 at ten 00EXEC.EXE sites (eight right after TV mode 29), 2 after slDynamicFrame(1) at 13
  overlay sites (KATA 2, MITS 4, MUTO 5, SAT2 1, SATO 1), 1 after slDynamicFrame(1) at MUTO 0x0609B022 and
  0x0609B22E. The dynamic frame (gbr+176 bit 7, on in the events) holds SynchCount (gbr+19) in SGL's vblank-in: it
  changes how many fields a step takes, never the count the step reads.
- 0x060601EB (the game's 60/s flag, the frame clock's second +0x444): 1 at 13 sites (11 in 00EXEC.EXE, 2 in MUTO), 0
  at 2 (0x0602D876 and 0x0602F9BA, an event's entry after TV mode 13). It goes to 0 some steps before the overlay sets
  fields per frame to 2 (9 steps at the first event below, 11 at the second, 3 of them with the dynamic frame on).

## Fields per frame against timing (2026-12-04)

rig/lsharness.py, 4 seats, `--scripted --logic`, 6000 runs (title to the second event), the same bundles in every run.
Referent: each held step's 0x060FFC12-13, 0x060601EB, gbr+176 and SGL's vblank count gbr+34 (`--step-peek`), and its
WH_LOGIC hash. `--poke-at` writes fields per frame at one held step of one run: the fault one console alone takes.

| Run | Measured |
|---|---|
| A, on time | fields per frame 1 to step 886 (3 vblanks a step in the menus), 2 from 887 (2 a step, 3 on 6 steps), 1 from 4819 (the event's end, the same step 0x060601EB went to 1), 2 from 5615 |
| B, CPU cache data-only, 40% of fields sent nothing, a queue of 2 (1694 stalls) | vblanks a step differed from A's on 1778 of 5998 steps (up to 9 in an event); fields per frame, 0x060601EB, TV mode and WH_LOGIC equal at every step |
| C, CPU cache data-only only | vblanks a step differed on 7 steps (loads); the rest as B |
| D, 2 one step early (step 886, the first event's start) | WH_LOGIC differed at 886-936, equal from 937 to the end |
| E, 1 one step early (step 4818, the event's end) | WH_LOGIC differed from 4818 to the end (1182 runs). Parts: fields differed at 4824 and every 16 runs after; fpf equal at every run it went up; slRandom and the frame clock equal to the end |

## Per-vblank roots (D5 census, 2026-12-04)

The vblank callback slot (SGL gbr+0x14, 0x060FFC14, called by SGL's vblank-out at 0x06010122) in 00EXEC.EXE and the
six PRG_*.BIN:

| Writer | What | Covered |
|---|---|---|
| 0x0600DC40 | SGL's work area cleared at boot | yes: before the game registers |
| 0x060103B0 | slInitSystem (0x06010310): SGL's empty callback 0x060103D4 | yes: one call (0x0605038C, the game's init 0x0605031C from 0x06025530), before the game registers |
| 0x06010B86 | slIntFunction (0x06010B7C) | yes: one call (0x06025568), its function the literal 0x0602559C (`hook_vbl`) |

- No overlay holds 0x06010B7C, 0x060FFC14 or 0x060FFC00; their three `mov.l r0,@(20,gbr)` encodings (MITS 0x06070D2A,
  MUTO 0x06075936 and 0x0607F14A) sit among words no SH-2 decodes (data). 0x060601B8 also gets the literal 0x0602559C;
  it is only tested (0x06028266, MUTO 0x0609B63E) to pick the wait-a-frame wrapper. The game registers its callback
  once and no load path replaces it.
- SGL's vblank-out also calls gbr+832 (0x060FFF40): only slInitSystem writes it (its empty callback); the overlays'
  `mov.l r0,@(832,gbr)` encodings (MUTO 2, SAT2 13, SATO 13) are data too. SYS_SETSINT (*0x06000300) is called only by
  slInitSystem. Not audited: interrupts SBL's GFS/CDC take for themselves.

## CD-DA ends (D2 audit, 2026-12-04)

Referent: 00EXEC.EXE and the six PRG_*.BIN at 0x06070000 (where 0x0602FEF2 loads them), disassembled, with
tools/poll_census.py and sh2pool.py (main 069de6a). flirt_scan names SGL here (139 hits) but no SBL function (sbl60 and
sbl601: 0), so the CDC and GFS functions below are named by what they do [static].

- Only SBL's CDC layer touches the CD block: every 0x2589xxxx literal is loaded in 0x0601C492-0x0601C674 (HIRQ
  0x25890008, its mask, CR1-CR4, the data port). No overlay holds one.
- HIRQ readers (CDC_GetHirqReq 0x0601C492, 5 calls): GFS and CDC internals 0x0601FB84, 0x06020A40, 0x06020B1A,
  0x060213D0, inside a load; and the game's vblank callback 0x06027844, which tests DCHG (0x20, the lid) and calls the
  BIOS's *0x0600026C. Nothing tests PEND or a play's end.
- CD status (CDC_GetPeriStat 0x06020C58, the status check over it 0x06020C18): called from GFS only (0x0601FB72). No
  game code or overlay calls a CDC status function.
- Play: 0x0603D49A (59 calls: exe 17, EXPL 1, KATA 6, MITS 18, MUTO 12, SAT2 4, SATO 1) -> 0x0603D7DC -> CDC_CdPlay
  0x0601C390, from the table 0x06055472 (track, index, mode): 9 tracks loop (mode 0x0F: 4 5 10 11 13-16 18), 21 play
  once (0x00: 2 3 6-9 12 17 19-31). Its result (0x06062CFC) is stored, never read. Stop: 0x0603D8E0 (CDC_CdSeek
  0x0601C42E, or a play; 7 calls: 6 in the exe, one of them every load-by-name, and MUTO 1).
- Verdict: no screen advances and no loop exits on a track's end or on PAUSE; nothing in the game reads either. A
  once-only track ends, the drive pauses, play goes on by steps. The check's cd part (CR1's status, PEND) can differ
  between consoles at those ends without a split: the helper counts it as a hint.

## Loads and CD polls (D3 audit, 2026-12-04)

- The GFS calls the game makes (SBL GFS 2.14, named by use): Init 0x0601AC44, LoadDir 0x0601AD2C, SetDir 0x0601ADB8,
  NameToId 0x0601ADFC, Open 0x0601AF82, Close 0x0601B02C, GetFileInfo 0x0601B1CE, Load 0x0601B2B2, NwFread 0x0601B44E,
  NwGetStat 0x0601B64C, NwExecOne 0x0601B786. No game code or overlay calls NwIsComplete, NwExecServer or another GFS or
  CDC entry.
- poll_census (`--sym` NwExecOne and NwGetStat): 2 pool words, both in 00EXEC.EXE, 0x06024D10 (loaded at 0x06024CB2) and
  0x06024D14 (0x06024CC4), the loop of 0x06024C56. The overlays: none. Per-tick polls: 0.
- Every file read goes one of two ways; both block, and neither calls slSynch:
  - load-by-name 0x06047D64: stops CD-DA (0x0603D8E0(1)), SetDir, NameToId (spins if the name is missing), then GFS_Load
    0x0601B2B2, which loops inside GFS.
  - 0x06024C56: NwFread, then NwExecOne and NwGetStat until the read is done, three tries, Close. Reached through
    0x06024D20 (one file) and 0x06024D92 (two), and their wrappers 0x06024FA2, 0x06024FF8 and 0x06025068.
- 0x06047D64's sites: 24 pool words (22 in the exe, PRG_MITS 0x0609DF24, PRG_MUTO 0x0609B7A8; #18's 0x0602DF24 and
  0x0602B7A8 are these two as file offset + 0x06000000), 36 calls (0x0602FC3A's load is data). W16's 22 are the exe's 22
  words (the count matches; their list not seen). By what they load [the phase by file name, static]:
  - title and menus: 0x060253C0 and 0x06027E82 SCR_ADV.BIN, 0x06028C52 and 0x0604F9AE SCR_MENU.BIN, 0x0604FBFA
    SCR_BKUE.PRS, 0x0603AF84 FD_TT.PRS;
  - selects: 0x060300B0/C0 CH_SELJ/E, 0x0603219C/AC G_SELJ/E;
  - an event's start: 0x0602FEF2 the event's PRG_*.BIN (table 0x06057020) and 0x0602FE84 PRG_EXPL.BIN to 0x06070000,
    0x060366D8/E8 and MITS 0x0609DEB2/C2 SCR_GAMJ/E.PRS, 0x0603C5DC SDDRVS.TSK, 0x0603C5E8 MAP.BIN, 0x0603C7D4 (sound
    RAM 0x05A0B000), 0x0603CFFC;
  - an event's end and results: 0x06039EEC-0x0603A10A (11: SC_ECOMJ/E, SCR_NCOM, SCR_END, SCR_SIRY and the event's
    SC_E*/SCR_N* by register, to 0x00298000-0x002C0000), 0x0603A862, MUTO 0x0609B6B2 (by register, to 0x002B0000),
    0x0603E3FC RESULTJ.PRS, 0x06036A2E RANKING.PRS, 0x0604259C ALL_OVER.PRS.
- 0x06024C56's sites, pool-word loads per image (not each classified as a call): 0x06024D92 59 calls (exe 3, EXPL 13,
  KATA 4, MITS 6, MUTO 23, SAT2 5, SATO 5); 0x06024FA2 148 (exe 1, EXPL 20, KATA 12, MITS 50, MUTO 62, SAT2 2, SATO 1);
  0x06024FF8 47 (exe 1, EXPL 11, KATA 3, MITS 4, MUTO 23, SAT2 3, SATO 2); 0x06025068 8 (MITS 6, MUTO 2). The overlays'
  model and texture loads; none goes through 0x06047D64, so W16 doesn't bracket them.

Against the hook:

| Path | Sites | The hook today | An `LS_LOAD_BARRIER` on 0x06047D64 |
|---|---|---|---|
| 0x06047D64 (GFS_Load) | 36 calls | safe: the load runs inside one step on every console; the next slSynch meets at the bundle | covered |
| 0x06024C56 (NwFread loop) | 3 calls in the exe, about 260 loads through its four entries | safe, the same | not covered; one entry hook on 0x06024C56 (as slSynch's) would cover all |
| per-tick GFS_Nw* polls | 0 | | nothing for "poll to completion inside the step" |

- A barrier here buys wall-clock alignment, not step alignment: each step already waits for every console's input, so
  the step after a load has the same number everywhere. Run C (CPU cache timing alone) moved vblanks a step on 7 steps,
  all loads, with WH_LOGIC equal at every step.
- SGL holds SynchCount at 0 while no frame is handed over (vblank-in 0x06010244-0x0601028C; the flag it tests, gbr+0xA8,
  is set at 0x0601A3B4), so a load leaves no backlog of fields and the slSynch after it waits for a vblank as usual
  [static].
- Fixture (not run): a load takes no step here, so "one console's load N steps late" becomes N more fields inside it.
  The equivalent in rig/lsharness.py is a stall at the run after a load: a new `--stall-at RUN:FIELDS` (the helper sends
  that console nothing for FIELDS fields while it waits on RUN), 4 seats `--scripted --logic` to 6000 runs, stalled at
  4819 (speed skiing's end, run A) for 2, 30 and 300 fields, WH_LOGIC and the parts against run A. This audit predicts
  equal at every step, the old check too.

## Hazards from likeagfeld (R11/switchboard#18, 2026-12-04)

Their tags: [hw] seen on real Saturns, [emu] in emulation, [static] disassembly only. Then where this disc stands.

- Phase change [static + emu]: 60/s menus, 30/s events; 0x060601EB's 15 writers (2 store 0, 13 store 1) across the exe
  and the overlays; in their speed skiing run it flipped inside the event's load and at its end. They took fields per
  frame's 0x0600E81A writer for SGL's dynamic-frame adjust, which could differ per console [static, unverified], and
  named it their first suspect for an event-end split. Here: that writer is the TV mode change and every writer is
  main-loop code (Game facts), and timing that moved vblanks a step on 1778 steps moved it on none (run B). A one-step
  skew would split (run E).
- VBL roots (D5) [static]: W16 re-stores its callback after every wrapped load, which suggested the game re-registers
  in load paths (inferred). Here: it registers once (the census).
- CD-DA (D2): 30 audio tracks. Here: nothing in the game reads a track's end or PAUSE (the D2 audit).
- Non-blocking reads (D3): here every read blocks and no GFS_Nw* poll runs per tick, in the exe or an overlay (the D3
  audit). W16's barriers bracket 0x06047D64's 36 calls but not the overlays' loads through 0x06024C56.
- D11 [static]: PRG_KATA's 6 slSynch calls W16 never hooked: the step hooks slSynch's entry, so they step.
- Hardware: they have no Winter Heat hardware run; their rate-2 A/B build was never played.

## Beetle (no cartridge), one console, rig/lsharness.py

Referent: the helper's own relay and feed (helper/sbhelper.py) in place of the call; seats past 1 bots; `--scripted`
plays seat 1 by run too, so two runs get the same bundles. `--logic` holds each step (HARNESS build) and hashes the
game's state (lsharness.py WH_LOGIC: 0x06052000-0x060C0000, low RAM, slRandom; WH_NOISE zeroed). Run B: CPU cache
emulation data-only, 40% of fields sent nothing, a queue of 2. The script (lsharness.py wh_bits): seat 1 takes the title
and 11 EVENT HEAT, the others join with START, then everyone mashes A at their own pace with a still 60 runs in every
600 and B now and then.

| Run | Measured |
|---|---|
| step 1, 4 seats, 6000 runs | title, 11 EVENT HEAT, four joins at character select, speed skiing (1P/2P, then 3P/4P), ski jumping |
| 4 seats, 40000 runs | the same, then downhill, short track (four at once), skeleton, slalom, aerial's intro |
| held A/B, 4 seats, 70000 runs (B 9020 stalls), the build before the soft-reset mask | 1 differing run (33316: 0x060634B0, a camera angle, equal again the next run); from run 39704 one byte, the sound driver's count of busy retries 0x06062CF4 (masked since) |
| held A/B, 4 seats, 72000 runs (B 9274 stalls) | 1996 differing runs: 33316 as above, and spans in 46090-53015 (bobsled), each 2-8 bytes in low RAM 0x0026D5A8-0x0026D75B: fields malloc'd effect objects never initialise, holding leftovers (one a return address into SGL's peripheral code, 0x0600F540); every other byte of WH_LOGIC equal in every dumped run; equal again from 53016 to 71999 |
| held A/B, 4 seats, 6000 runs, each fix taken out (a scratch build) | per-field pad history in the vblank: 8 differing runs; field counts per field: from run 8; frame flag not taken at the step: run 861; all fixes: 0 |
| held A/B, 4 seats, 6000 runs, the final hook (idle-callback UART) | 0 differing runs (B 699 stalls) |

## On a modem line (2026-11-28)

Mac rig, rig/whbench.py: rig/realsat.py Satiator-menu players in Beetle (pad-back-to-room kit, no cart), every call
through `dlink.py --line` and `--drop-on-boot 22`, the room from SAT1's page, rig/whplay.py on every console. Referents:
desyncs the host helper's (6-bit fold of slRandom ^ 0x06061DC8, every 4th run); digests SHA-1 over the bundles on each
helper; delays and frames/s the host helper's 10 s lines (frames/s counts runs: 30 is full speed in an event). The hook
before the UART change (the rig's Beetle consoles count 0 rx errors either way).

| Room, line model | Measured |
|---|---|
| 4 seats, 14400,15 (10 min) then 14400,60 (8 min) | 0 desyncs over 28906 frames; bundles 0-28799 digest eb257fb1747179d3 on all four; delay 6-13 (median 7) then 9-18 (median 9); 29-30 frames/s; stalls 33 / 49, 0 drops, 0 rx errors; speed skiing, ski jumping, downhill, short track, skeleton |
| 3 seats, 14400,15 (7 min) then 14400,60 (5 min) | 0 desyncs over 21270 frames; digest 0-20999 cc1024fc042a0ccd on all three; delay 6-12 then 8-9; 30 frames/s |
| 2 seats, the same | 0 desyncs over 19780 frames; digest 0-19199 0d32653466f46b0f on both; delay 6-12 then 8-16; 29-30 frames/s |

After GO the game sends SMPC 07 06, 03 0E 00 03 02 (SNDOFF/ON, SSHOFF, CKCHG352, MSHON, SSHOFF, SSHON) and 07 06: no
NetLink power cycle, no UART access by the game. CKCHG352 with the call up: as Megamix (its Open item).

## Four seats with the MiSTer (2026-11-28)

R11 = the MiSTer (Saturn_NetLink core, LAN, the NAS disc, rig/padd.py, room host), SATEMU = rig/macemu.py --satiator
(14400,15, drop 22), MACEMU = rig/macemu.py (lobby disc, real LAN), BOT4/BOT5 = rig/botround.py heat mode (BOT5
watching); real matchmaker, room -1. Referents as above (the host is R11).

| Session | Measured |
|---|---|
| B69D279F (match id 9E90BB37: UART read at steps only) | 4 live moves (BOT5 for SATEMU at P2 and back, for R11 at P1 and back): each a swap, 0 desyncs. R11's hook counted 20430 rx errors over 46114 frames (0 in the menus, growing in the events) and from frame 41936 its hash differed (6 against 15) with every digest equal (0-46199 e04a03f2b451c421 on all five): a bundle the MiSTer took wrong. A bot's START had paused the event from ~12500 |
| 71E2D9AF (21D578F8: FIFO drained in hook_vbl) | the MiSTer's game stopped at run 7623 on a black screen (ski jumping, between jumps), sending nothing; the others played on once R11 was moved out |
| D947DAEB (1242C543, installed) | 13454 frames, no moves: 0 desyncs, rx errors 18 at 3550 and 85 by 13055, 15-20 frames/s (SATEMU's helper had gone to rare sending: a stray process of this bench held a Mac core) |
| page switches, rig/switchbench.py | DEATH TANK ZWEI and back: restart DEATH TANK ZWEI all in 1.2 s, switch to WINTER HEAT 4P 16.9 s, restart it 17.9 s, 60 s of play after each, 0 desyncs. The first switch, to Death Tank, took over 240 s: whplay was pressing A on MACEMU's switchboard panel, which kept asking the host for P1 |
| 374A1D77 (1242C543) | 4 live moves at 3-min steps from frame 6443, each a swap, 0 desyncs, rx errors 75 by 16627; 16 frames/s in events. 22 runs after R11 came back to P1 (frame 16596) the MiSTer's game stopped at run 16618 on a black screen (downhill, between skiers), sending nothing |

Backup RAM: the MiSTer's Saturn saves folder before and after: one file, Sega Rally's, md5 ad35a2c5... both times, and
no new file: the game's writes went to the shared save in RAM. R11 had no WINTER_HEAT save, so every session shared
"none".

## Installed (2026-11-28)

- NAS `Saturn/online/SBWH4/` and `device-sdcards/satiator/real-hw-test-20261124/online/SBWH4/`, new: Track 01
  a26a1f757988adc0390744990379535d (match id 1242C543), SBWH4.cue 4760b8b7..., out.desc 34df9c7a...; the 30 audio
  tracks hard links of `Saturn/Winter Heat (USA)/`. The two earlier Track 01s of tonight are in
  `/volume1/games/sb-backup-wh4/SBWH4-*`. real-hw-test PATCH-YOUR-OWN (SBWH4, hook-wh, mkwh.py, README) and both
  MD5SUMS.txt updated; its DREAMPI/sbhelper.py is this helper. The old kit files, MD5SUMS.txt and DREAMPI helper are in
  `/volume1/games/sb-backup-wh4/real-hw-test/`.
- MiSTer: this helper in `.netlink/sbhelper/` (the previous one, 9780a12d..., and the state files in
  `.netlink/backup-wh4-20261128/`; sbhelper_state.json restored md5-identical after the bench),
  `/media/fat/netlink-mgl/sb-wh4.mgl`.
- DreamPi: this helper (`/home/pi/sbhelper/sbhelper.py.bak-wh4-20261128` is the one before), service restarted.
- MACEMU (/tmp/macemu): this helper (/tmp/macemu/sbhelper-wh4.py), SBWH4 in its online folder (/tmp/sbonline-wh4),
  left in the lobby.

## Open

- The MiSTer's game stopped on a black screen twice in a load between heats (ski jumping, downhill), both a few runs
  after a live move, both with SATEMU on a modem line; the Beetle consoles never did (rig: 0 in 70000 frames of three
  rooms; held A/B: 0 in 72000 runs). The hook does nothing during a load (no step, no UART access in the final build),
  so the suspect is the core: bytes arriving at the cart UART while the CD block reads (the helper sends bundles to a
  console that stopped reading). Megamix saw a MiSTer stall in a stage load too (its Open item). Not chased: core repo.
- The MiSTer sessions ran at 13-20 frames/s in events (full speed 30); the rig ran 29-30.
- Real Saturn: session 7DCCCA07 (two real Saturns, 2026-12-04, before the check in parts) split at an event's end; its
  cause is not known. Fields per frame, D2 and D3 give no mechanism under this hook (above).
- The bobsled heap words (above) are leftovers of uninitialised fields; nothing seen reads them for game state.
