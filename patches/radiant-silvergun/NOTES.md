# Radiant Silvergun (Japan): can it get a two-player co-op lockstep hook?

Disc: Radiant Silvergun (Japan) T-32902G V1.002 (19980611), NAS `roms/sega/saturn/2_SHMUP/Radiant Silvergun/` (Track 01
data md5 86a11ab20e5f78ee4244cadda558cc25, 18 CD-DA tracks). First read `0BIOS.BIN` (78,324 B, loaded at 0x06003000).
This began as a feasibility check. The step-only hook (hook.c), the disc layout (mkrsg.py) and the rig's `rsg` game
(rig/lsharness.py) now exist; see *Status* at the end.

## Verdict

**Feasible, with caveats.** There is a single pad read to substitute, and both RNGs are seeded with 0 when a game
starts. Stage loads are either blocking or polled reads that can be forced to finish. Three hook homes survived 20
minutes of two-player stage play and the opening movie: nothing wrote to them, and filling them did not change the
game. The caveats:

1. **Background reads in stages.** Stage code starts reads and polls them once a frame. The frame on which a poll
   sees "done" depends on the CD, so a session has to make them finish when they start (the GH fix).
2. **Elapsed-field count.** The game counts fields per frame and feeds the count into one piece of game logic. A
   session pins it to 1.
3. **Saves and options.** Weapon levels, difficulty, game speed and other options come from each console's save, so
   a session needs the host's save (`--save`) or forced defaults.
4. **Loading the hook.** 0BIOS.BIN sits where the usual second IP page would be, so the hook has to be loaded into
   its home some other way (below).

## Game facts (stock disc)

- Boot: the IP is 0x1000 bytes and its AIP ends with `jmp` through the literal at IP+0xE30 (0x06003000). 0BIOS entry
  0x06003000 sets r15 = 0x060FFC00 and GBR = 0x060FFC00, then jumps to 0x0600B938. That clears 0x06016200-0x0604227B
  (0BIOS bss) and 0x060FFC00-0x060FFFFF (SGL work), then runs the state machine 0x060082F0. The state machine loads
  overlays to 0x06043000 through the blocking loader 0x0600A650 (name, address) and runs them: BACK_CHK.BIN,
  OPENING.BIN, GAME.BIN (title, options, play) and ENDING.BIN. Stage code STG0x.BIN loads at 0x0607C000.
  The game is GCC code on SGL 3.0x (FLIRT: sgl300/sgl302j, 615 hits), with GFS-style reads at 0x0600A514 (open),
  0x0600EAD8 (NwFread), 0x0600EDAC (NwExecOne) and 0x0600ED00 (NwGetStat). The sigs do not name GFS.
- Directories: `SS/` holds Saturn mode and `STV/` holds the arcade port, with the same file names. Title "GAME START"
  ran Saturn mode (SS/STG01.BIN, the in-game Stage 3).
- Main loop (GAME.BIN 0x0604305A, one pass per game frame):
  - elapsed fields: `0x0601D559 = vblank count 0x0601CDD0 - last` (1 normally, 2 in slowdown; 87 in 13 sampled passes of the play run, not placed)
  - pad read 0x06009EA8, then 0x0600B8FC
  - unless paused (0x0601CF7C bit 15): frame counter 0x0601CDF4 += 1
  - frame counter 0x0601D534 += 1 every pass
  - GFS server step 0x0600A718
  - `*0x060FFC13 = 0`, then SGL slSynch 0x0600605A, which waits one field: 60 steps/s
  BACK_CHK, OPENING and ENDING have loops of the same shape.
- **Pads.** SGL fills its peripheral records (pointer `Smpc_Peripheral` at 0x06003C40, holding 0x06003E7C; 0x18 bytes
  per record; port 1 is record 0, port 2 is record 15). The game's pad read 0x06009EA8 is the only reader. Its record
  pointer is the literal at 0x06009F38. It takes records with id 0x02 (digital) and the multitap ids 0xE1/0xE2 (0xFF
  is none). It inverts data (+2) to active-high and writes the raw block 0x0603D5A0. The block has 2 ports x 8 bytes:
  cur +0, changed +2, pressed +4, released +6. The bits are SGL's `R L D U St A C B | R X Y Z L 0 0 0`. It then maps
  A/B/C/X/Y/Z/L/R through the key config 0x0603D5C0 (8 u16 per port, from the options) into the game block 0x0603D5B0
  (same layout). Callers through literal pools: GAME.BIN 0x06043144, BACK_CHK, OPENING, ENDING. Menus and RANK read
  0x0603D5A0. Play reads 0x0603D5B0.
- **RNGs.**
  - SGL slRandom 0x06006164 (`x = x*0x41C64E6D + 0x3039`, state 0x060FFF3C). It is advanced once by every slSynch
    and called by stage code (STG01 10 literal sites, STG04 34).
  - The game's own LCG 0x06049E80 (`x = 5x + 0x3573`, state 0x06076700, returns x mod r4). It has 56 literal sites
    in GAME.BIN and 52-64 in each STG file.
  - Both are seeded by 0x06049E68(r4), whose only caller is the game start 0x06045092 (r4 = 0). The game start also
    zeroes 0x0601D534 and 0x0601CDF4 when 0x0601CF78 == 0. No RTC.
  - slSynch has one caller per overlay loop plus slInitSystem. Neither loader calls it, so slRandom moves once per
    loop pass plus the game's own calls.
- **Per-field work.** SGL's user vblank function 0x06008560 runs up to 4 functions from the table at 0x06016208
  (count at 0x06016200):
  - 0x0600852C: vblank count 0x0601CDD0 += 1; it goes to the CD player (SYS_EXECDMP) if HIRQ reports DCHG
  - 0x06063258: the DMA request queue
  - 0x06073AEA: slGouraudTblCopy
  None of them advances game logic.
- **Slave SH-2.** Only SGL's. slInitSystem installs SlaveControl 0x060053E0 and slSynch kicks it through 0x21000000.
  GAME.BIN's 12 uses of 0x21000000 are SGL calls (slPutPolygon, slDispSprite and similar). STG02/04/05 have 2-12
  more that were not read.
- **File reads.**
  - Blocking: 0x0600A650 calls NwFread, then loops NwExecOne/NwGetStat. It is used for overlays and for in-stage
    loads (one literal in each STG file).
  - Background: 0x0600A734 starts a read and 0x0600A7DC polls it. GAME.BIN, TITLE, RANK and every STG file use
    them. STG01 0x0607C25E/0x0607C288 is a per-frame state machine that moves from state 12 to state 13 when the
    poll says done.
  - What the play run read and when (2 KB sectors matched in RAM against Track 01): files at boot and title; STG01
    and the SCRDAT/TNE_M sets at game start; then, mid-stage, SEN_EFT/SENSHA/TNE_ST11-13 (frame 3276), MIKEL
    (7500), R9_EFT/S3TATE/TNE_ST22 (22380-22500), SEQ_M2/TNE_M2/M5 (26252), S3JAMA/ANDO/TNE_ST14/23 (40404-40524),
    UPER/UPER_E/TNE_ST15 (51164), then STG02 and its set at the stage change (69792-70152).
  - So there are data reads inside stages, mostly boss and enemy code and sound banks.
  - A per-field trace of 14,000 fields across sections 3C-3D, including the ANDO boss, from a mid-stage state:
    - no pass took more than 2 fields (delta 1 in 13,809 fields, 2 in 191; 13,901 passes for 14,003 vblanks)
    - so that boss load went through the background path
    - the 87-field passes (13 of the play run's samples, one every 6 frames) were not placed
- **Music** is CD-DA (`*.CDA` directory entries point into tracks 2-19).
- **Saves.** The BUP name is `RADIANT_S_G`. Options seen in OPTION.BIN: difficulty, extend, mono/stereo, Game Speed,
  Player Speed, Look HitArea, INVINCIBLE, Stage Select, plus the key config. Saturn mode keeps weapon levels across
  plays.
- **Other time dependence.** 0BIOS 0x0600B402-0x0600B6xx computes elapsed vblanks against start stamps at 0x0601AE18,
  0x06041988 and 0x06041994. This looks like play-time statistics (not traced to a display).
- **Pause and quit.** Pause is bit 15 of 0x0601CF7C. While paused, A+B+C (`(0x0603D5A0 & 0x0700) == 0x0700`) calls
  0x060657F4 with 0x060468BC. This is probably quit to title; not confirmed.
- **Lives** (used by the survey's script): P1 0x06076AB6, P2 0x06076AB7. P2's byte is 0 until P2 joins with Start
  in a stage ("PRESS START BUTTON").

## Hook homes (Beetle survey)

Rig: in-process Beetle (patches/bomberman/beetle.py, the kit's core, `beetle_saturn_cart` None, full cache
emulation). The scripts were throwaway and lived in /tmp. Referent for "no effect": the same run without the fill.
In-process Beetle is deterministic: two reference runs of 6000 frames gave equal hashes at all 10 checkpoints. Each
checkpoint hashes all of LWRAM and HWRAM (zeroing only the tested regions) and the frame buffer.

Scenes covered, from the title (frame 1500 state):

- **Attract:** 15,000 frames. The title, then the opening movie (OPENING.CPK); no gameplay demo came up in that time.
- **Options:** 6,000 frames of moving the cursor.
- **Play:** 72,000 frames (20 minutes) of Saturn mode, 2 players.
  - Both ships play all of in-game Stage 3 (STG01): every section, its bosses and REPORT screens.
  - Then the change to Stage 2 (STG02) and its start.
  - The script fires and moves both ships, holds lives at 2 by poking, P2 joins with Start, and pauses and unpauses
    with Start.
- **Not covered:** arcade mode (STV/), later stages, game over, continue, the save and ranking screens (game over
  and the save screen were seen in an early run without a fill), the ending, the gameplay demos (DEMO1-4) and
  soft reset.

Method, in two passes:

1. **Find regions the game leaves alone.** One pass recorded every word written after the title. A fill from power-on
   is useless here: the BIOS clears all of work RAM in the first 60 frames. The candidates were the zero runs of at
   least 1 KB that were never written (21 runs, 324 KB), plus the IP area 0x06002100-0x06002FFF.
2. **Check that filling them changes nothing.** Each candidate was filled with a per-word pattern at the title, and
   the run was compared with a run without the fill.

Rejected candidates:

- 0x060C5408-0x060C58BB: filling it froze the title at once (SGL's work near 0x060C5600).
- 0x0601DDC8-, 0x06023090-, 0x0602DB30- and 0x0603C118- (0BIOS bss): the opening movie writes them.
- 0x060179A4-0x060182E3 and 0x060D8D6C-0x060E3CA7: written late in play. With all candidates filled, the play run
  diverged from frame ~59000.
- 0x06078FA0-0x0607BFFF: its first 0x80 bytes are GAME.BIN's 32-entry interrupt handler table (0x06069B90 calls
  through it), so a fill there is a crash waiting for that interrupt.

Proposed homes (the final A/B fills only these three):

| Region | Size | Evidence |
|---|---|---|
| 0x06002100-0x060027FF | 1,792 B | the IP's security code, dead once the AIP jumps; not written after frame 1080 in any run. Words that look like pointers into it appear in DEMO1/3, STG05 (SS and STV) and SEQ/TNE data; the one in GAME.BIN (0x06058898) is two 16-bit constants, and the others were not read |
| 0x06002D48-0x06002FFF | 696 B | the IP's tail and AIP, past Aether's in-game-reset stub 0x06002800-0x06002D47 (which also survived every run) |
| 0x06042280-0x06042FFF | 3,456 B | the gap between 0BIOS's bss end (0x0604227C) and the overlay base 0x06043000: no literal points into it, no file loads there, crt0 does not clear it |

Final A/B with only these three filled: attract 25 of 25 checkpoints equal and 0 words written; play (to frame 73,596) 120 of 120 equal and 0 words written.

The fill tests make two of these claims. A region the game never writes is free to use. A region the game reads
would have changed behaviour when filled. 0x06042280- holds zeros on a cold boot, and a run launched from the
switchboard would find whatever the switchboard left there. The hook's boot has to zero it before use, as GH does
for the RAM it clears.

## Hook entry and loading

- **Per step:** 0x06009EA8, the pad read. It runs once per loop pass in main-loop context, so it is not an interrupt
  (MACL rules as in Megamix). It is resident in 0BIOS for the whole game, so one patch covers every overlay. The
  hook would:
  - send this console's port 1 and wait for the run's bundle
  - point the record literal 0x06009F38 at its own record table, with port 1 = seat 1 and port 2 = seat 2, id 0x02,
    data inverted. This keeps SGL's interrupt-time INTBACK out of the session (the Winter Heat way).
  - pin 0x0601D559 to 1 and force the key config 0x0603D5C0 (or take the host's save)
  - run the stock body
- **Start of lockstep:** the game start 0x06045092 (`jsr 0x06049E68`, seed 0) is a natural sync point, as Die Hard
  arms at its heap. Lockstep could also start at the title after BACK_CHK, if the title and menus are to run in
  lockstep.
- **Loading (as built).** The IP is 0x1000 bytes and FLD loads 0BIOS over 0x06003000, so a 0x2000-byte game IP
  loses its second page before the AIP runs. Neither route first proposed here was needed: RSIP.BIN is the IP grown
  to 0x2000 bytes with its first-read address (+0xF0) moved to 0x060E0000, so FLD (and the BIOS, with --plain) puts
  0BIOS there and the second page survives. The AIP's jmp literal (+0xE30) goes to an entry stub in the IP tail
  (0x06002E40), which copies the body from the second page to 0x06042280; hook_boot then copies 0BIOS down to
  0x06003000, zeroes the RAM a cold boot leaves zero and enters 0BIOS. FLD_KNL runs in low RAM (0x00200000), so
  0x060E0000 is free during the load. No security-code shim and no extra file. Proven in the Beetle rig (--plain);
  the full layout (LOADER, FLD_KNL, RSIP.BIN) is built but not yet booted.

## Determinism risks, ranked

1. **Background reads polled per frame** (0x0600A734/0x0600A7DC in every STG file, GAME.BIN, TITLE, RANK). The step
   that sees "done" follows each console's CD, and stage objects change state on it. Fix as built: in a session the
   poll's first NwGetStat (literal 0x0600A850) runs NwExecOne until the read is idle, so the first poll returns done
   everywhere. Finishing the read inside 0x0600A734 instead (the first try) hung Stage 2's entry: STG02's init starts
   a 431 KB read to 0x00259A88 and then runs its setup (0x06062AF0) in the same step, expecting the read in flight.
2. **Elapsed fields 0x0601D559.** One reader in GAME.BIN, 0x060469F4: under a state test, an object's
   0x58 accumulator gets `delta * rate` instead of 0x10000. The delta follows slowdown and load time. Fix: pin it
   to 1 at the step. The object was not identified.
3. **Saves and options**, as in the Verdict.
4. **slRandom**: advanced once per slSynch and by stage code. Lockstep keeps loop passes equal and no wait loop calls
   slSynch, so it should hold. This rests on code reading. The trace above saw no blocking load to test it against.
5. **Vblank-counted statistics** (0x0600B402-0x0600B6xx) and the per-field DMA and Gouraud callbacks. These are
   display or bookkeeping, not traced to game logic.
6. **Slave SH-2:** SGL's polygon and sprite work, display only, as in Megamix. STG02/04/05's own 0x21000000 sites
   were not read.
7. **Pause-menu A+B+C** goes to 0x060657F4 and probably the title. It needs the GH and Megamix treatment (patch it
   out, or let it run identically everywhere).
8. **Tray open** goes to the CD player through 0x0600852C, as on the stock disc.
9. **slAtan(0, 0)** (GAME.BIN 0x0606A2F0) divides by zero on the SH-2's divider; the result follows CPU timing. Found
   by the rig's A/B (a hit spark's direction, 90 degrees apart). Fixed: hook_atan returns 0 for (0, 0) in a session.
10. **Sound:** play-SE 0x060094C8 asks the 68K driver whether a channel is free, so the sound task 0x0601D920 and the
    command buffer 0x060162F4 follow sound timing. Nothing else read them in the A/B; the rig counts them as noise.
    The per-field DMA queue (0x06076714-0x0607683F, read for logic only by STV/OPENING) and SGL's sprite buffer
    pointer 0x060FFC34 are the same kind.

Not seen: no RTC read and no SMPC area-code branch. The only SMPC command the game sends itself is 0x07 SNDOFF at
0x0600B9F8, for the sound driver load.

## Status

- Done: the loading route, the step-only hook (pad read 0x06009EA8 from the bundle, elapsed fields pinned, background
  reads finished at their first poll, the attract movie skipped, slAtan(0, 0)), RAM a cold boot leaves zero cleared
  at boot, the online save name RADIANT_ON (mkrsg.py renames 0BIOS's), mkonline's SBRSG (match id D9B290D9, not in a
  release) and the helper's RADIANT SILVERGUN.
- Saves, for the next step: 0BIOS calls the BIOS's BUP table (*0x06000354) directly, Write (+16) at 0x0600B478
  with device byte 0x06041938, the BupDir built on the stack and data 0x06041940, 0x74C bytes (datasize at
  0x0600B458); Verify (+32) with the name, SetDate (+40) at 0x0600AE0E. No hook home is free for a 0x790-byte SAV1
  block yet (the IP's security code has 1224 bytes left after the bss).
- Not done: the host's save in RAM for everyone (lssave.h), a default with everything unlocked, the key config and
  options from the host's save (until then two consoles with different saves can desync), the two-console room rig
  (rig/lsroom.py has no `rsg` driver), the switchboard's registration (mkonline, games.json, the helper's ROOM_GAMES),
  arcade mode (STV/), later stages, game over and continue in a session.
