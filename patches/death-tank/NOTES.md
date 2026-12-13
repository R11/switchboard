# Death Tank Zwei: two to seven players online, from Duke Nukem 3D (USA)

Disc: Duke Nukem 3D (USA) MK-81071 V1.018 (19971008), NAS `mister/Saturn/5_OTHER/Duke Nukem 3D/` (Track 01 md5
653f4d65c053e2f5b44ab1bd09ceb69a, 22 CD-DA tracks). Death Tank Zwei is `DUKE/BONUS.BIN` (202988 bytes, md5
bc10816032c43dc65f393bfa45c6ceac), with `DUKE/BONUS.DAT` (8f3948a1...) and `DUKE/BONUS2.DAT` (d86b64d8...). Duke runs it
from its own menu once unlocked; this patch never runs Duke.

## Build

```sh
./build.sh                                                            # build/hook.bin (DIAG=1: the bench dump)
HARNESS=1 ./build.sh && DT_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # rig/lsharness.py
/usr/bin/python3 -I mkdt.py "SRC.cue" OUT --name SBTANK               # its own Track 01 + Duke's audio tracks
/usr/bin/python3 -I ../../mkdisc.py OUT/SBTANK.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save DEATHTNK_ON:060FE000:C80
```

The disc's title is DEATH TANK ZWEI: rooms give it seven lockstep seats, 2-byte pads, delay 6 (helper/sbhelper.py
ROOM_GAMES), and its title waits for START (TITLE_START). mkdt.py --plain boots the game from the system IP (no modem;
the hook then plays as the stock game); --no-hook leaves the hook out.

## The disc

mkdt.py writes a new Track 01 holding only Death Tank, in the XBAND layout of mkdh.py: a one-sector root with `0` (XBAND
LOADER.BIN), FLD_KNL.BIN, TANKIP.BIN, XBMAP.BIN, TANKINFO/ (GAMEINFO.BIN, XBLIBNET.BIN), XBAND/ (XBAND.BIN, DRAMDB.BIN,
XBAND.DAT, Sega's H2H library) and TANK/ with BONUS.BIN first (FLD_KNL loads the game directory's first file), BONUS.DAT
and BONUS2.DAT. The game's GFS (SBL, 2.10 or later) reads the boot directory the BIOS records at 0x06000CCC, which a
lockstep launch sets to TANK/. TANKIP.BIN is Duke's own IP (DUKEIP.BIN, 0xE2C bytes) at 0x2000 bytes, first read
0x06004000, its jmp literal (0xE28) through hook_boot. Duke's 22 audio tracks stay: a round starts only once CD-DA track
21 plays (below). Track 01 is 1797 sectors (Duke's was 29827).

## The hook (TANKIP.BIN tail 0x06002E40-; bss 0x06002200; mailbox 0x06003FF8/0x06003FFC; session save 0x060FE000)

- Boot (the IP's jmp literal): zeroes the hook's bss, takes START's seed (`4C53 <seats> 02`, 1-7 seats) and the session
  seed, zeroes 0x060E5AC8-0x06100000 but the session save, and low RAM, then enters 0x06004000. The game's crt0 clears
  only its bss (0x060358EC-0x060E5AC8).
- Lockstep starts at the title's first frame wait (main's call of the title 0x06018DFC, literal 0x0600C6F4). Before it
  each console boots on its own: BUP read, BONUS.DAT load. At arming the hook sets rand()'s index (0x06031F3C) from the
  session seed and resets the pad read's 16-entry history (0x0603DBD4, index 0x060E5AC4, AND 0x0603CC5C), which the
  vblank-out filled for as many fields as each console took to boot.
- The frame wait 0x06025DD0 (every game loop calls it once per frame; it requests a frame and waits for the vblank-in
  to take it, unless 0x060354D4 says 0 fields a frame): its first 12 bytes jump to `hook_wait`, which waits as stock
  and then, in a session, steps: this console's port 1 (every button held in any field since the last step) goes up,
  the hook waits for the run's bundle, and the game's pad read 0x06004020 runs once with its SBL per-get (literal
  0x06004174) answered with two six-player taps: seats 1-6 on port 1's connectors, seat 7 on port 2's first, seats
  past the room's count empty connectors (`F0 0F 0000`). The game lists the connected pads in port order (0x0603D9F4,
  count 0x0603E988), so a seat is the same pad index on every console.
- The vblank-out (0x06004340) calls the pad read every field (literal 0x06004368): in a session it only reads this
  console's port 1 (`hook_vbo`), so the game's pad table changes at a step only.
- The FIFO is read twice a field (`LS_READ2`): at the step, just after the vblank-in, and in `hook_vbo` at the
  vblank-out unless the step is running.
- The title takes START only once the CD drive has once reported PAUSE (its call of 0x060175F8, literal 0x060191B4):
  CD time. In a session the hook answers PAUSE from the first step.
- The session's save (notes/design.md, Online saves; patches/common/lssave.h): the game's backup RAM calls go through
  the BIOS's table (*0x06000354) after BUP_Init (*0x06000358); its four literals for those (0x06018BA0, 0x06018D10;
  0x06018D04, 0x06018DA0) point at the hook. BUP_Init is always the BIOS's (its table serves the host's write-back).
  In a session with a switchboard SAV1 at 0x060FE000 (len at most 0xC80) the table is bup_fake: one internal device
  holding only the host's DEATHTNK_ON, Read/Delete/Stat/SetDate from the RAM copy, a Write into it and, on the host's
  console only (own 1), into its own backup RAM too. Outside a session every call is the BIOS's.
- Pads: SGL-style digital bits active high, `R L D U St A C B | R X Y Z L 0 0 0`; the low 3 bits are never set, so a
  pad never reads as the helper's FFFF / FFFE (both read as no buttons). The wire is Bomberman's v3.
- Built with `-mhitachi` (hook_vbo runs in the vblank-out interrupt; the game's own interrupt wrapper 0x0602EC90 saves
  MACH, MACL and PR around it).

## Game facts (BONUS.BIN, loaded at 0x06004000)

- GCC code (Cygnus crt0 at 0x060191C0: bss 0x060358EC + 0xB01DC, stack 0x0605AA2C, main 0x0600C4DC). Duke copies it to
  0x06004000 and jumps there with r15 = 0x06001000 (DUKE/0 0x0601DF8C, 0x06055C90).
- Interrupts (0x06016144, 0x060043B0): vblank-in 0x0600419C (colour cycle into CRAM, VDP2 scroll ramps, the frame
  hand-over 0x06025E54, the CD tray check to the CD player), vblank-out 0x06004340 (VDP1 frame change, the field count
  0x0602EDA4, the pad read), hblank-in 0x0600400C (counts 0x0602EDA8, read by nobody).
- Pads: SBL PER (INTBACK 0x0602732C, per-get 0x06026910). The pad read 0x06004020 keeps the connected pads (record id 0
  or 0x10) in port order at 0x0603D9F4 (12 words, active low), their count at 0x0603E988, the AND of all at 0x0603CC5C
  and a 16-entry history 0x0603DBD4 (read by nobody). ABC+Start on the AND would go to the CD player only if 0x0602ED9C
  were set; it is a constant 0. Start held with A, B and C is a player's self-destruct: the player leaves the game.
- rand() 0x0600E580: entry *0x06031F3C of a 4096-word table at 0x0602FF3C, the index +1 per call; srand 0x0600E550 has
  no caller, so a cold boot always starts at index 0 and the title's frames advance it.
- Frame wait 0x06025DD0 (15 callers): sets 0x060354DC, which the vblank-in clears once 0x060354D4 fields have passed
  (1 in play, 0 means no wait). 0x0600E6B0 sleeps n vblank-outs by the field count (title exit, menus).
- CD: SBL GFS (GFS_Init 0x06027F68 with the boot directory), the game's open 0x060173BC strips a leading '+'. The title
  (0x06018DFC) loads BONUS.DAT and plays CD-DA track 23; main then loads BONUS2.DAT. PLAY GAME (0x06009498) plays track
  21 and polls the drive's position until 140 frames into it with no frame wait (0x060094E6): no step passes, and with
  no track 21 the game waits there for ever (a Track-01-only cue).
- Slave SH-2: during a round (0x06016D04: SSHOFF, entry 0x06016B20, SSHON; stopped by 0x06016C10 at a round's end) it
  runs a smoke effect over VDP2's bitmap 0x25E40000 and its RAM copy 0x0605AC74-0x06096C74, driven by its own LFSR. The
  master only draws into that copy and smooths it; no game logic reads it.
- Backup RAM: BIOS BUP. 0x06018BC0 (boot, from main 0x0600C59E, before the title and so before lockstep): Init, Stat
  on both devices, Read the save (retail `_DEATHTANK_`, the online disc's DEATHTNK_ON: mkdt.py renames the one string,
  0x06018AC0; comment "stats", 0xC80 bytes into 0x0603CC74), a broken one deleted, a missing one created on the first
  device with 50 blocks free (0x06018AD4); 0x06018D24 writes it after a game's final results (0x0600873E). The date
  comes from the SMPC RTC in SBL's PER status.
- The save is the stats page only: 100 records of 32 bytes, the name at +20 (a first byte of 0: an empty record),
  counts at +0-+0x13 (the stats sort divides +4 by +8, +16 by +8 and +12 by +0: KPR and PPR). A missing save is all
  zero (crt0's bss, then +20 of every record cleared). Nothing in BONUS.BIN is locked: its only BUP calls are these
  two functions', no other save name is in it, the only other reader of the save's state is 0x06018BB0 (a device holds
  it; called from 0x060063E2), and the manual's mystery tank needs a seventh player. LOBOQUAKE__ and __EXHUMED__ are
  Duke's (DUKE/0 0x0600A6FC: a BUP Dir of each sets 0x0606C840/41; 0x0600A928 answers 1 for either, else tests Duke's
  own 0x06076B0C, and Duke's menu, 0x0600C81A, then has five entries, DEATH TANK the fifth, not four); this disc never
  runs Duke. No default save.
- Memory: low RAM 0x00200000-0x00225800 (the game's allocator) and high RAM up to 0x060E5AC8; 0x060E5AC8-0x06100000 was
  untouched through a 7-player battle in Beetle (crt0's sbrk refuses any heap above the stack).

## Beetle (no cartridge), one console, rig/lsharness.py

Referent: the helper's own relay and feed (helper/sbhelper.py) in place of the call; seats past 1 bots; `--scripted`
plays seat 1 by run too, so two runs get the same bundles. `--logic` holds each step (HARNESS build) and hashes the
game's state (lsharness.py DT_LOGIC: 0x0602E000-0x060E5AC8 and low RAM 0x00200000-0x00226000; DT_NOISE zeroed). Run B:
CPU cache emulation data-only (the core reports it), 40% of fields sent nothing, a queue of 2. The script
(lsharness.py dt_bits, period 1200 runs): seat 1 takes the title and PLAY GAME, all join with A, seat 1 lowers the
rounds, Start finishes names; then seat 1 aims and fires, the others fire straight up (their own shells kill them, so
rounds end), and every third period they self-destruct, which ends the game; Start carries through results and the
shop.

| Run | Measured |
|---|---|
| step 1, 7 seats, 2400 runs | title, PLAY GAME, seven tanks joined (bots typed names and changed the rounds), a battle with shots and hits |
| held A/B, 7 seats, 29999 runs (B 4083 stalls) | 0 differing runs: rounds, kills, results, the shop, airplanes, nukes, final results, new games |
| held A/B, 4 seats, 19999 runs (B 2755 stalls) | 0 differing runs |
| held A/B, 2 seats, 19999 runs (B 2784 stalls) | 358 differing runs from 9164, all in the VDP1 command list and gouraud table being built (below); with those masked, 0 |
| held A/B without hook_vbo (the vblank-out's stock pad read in a session) | differs from run 5 |
| unheld (held only every 1000 runs): 7 seats 30000 runs (B 8367 stalls), 4 and 2 seats 20000 (5663, 5704) | 0 of 29, 19 and 19 held hashes differ; rand()'s index equal at the end |
| unheld, 2 seats, 1500 runs, the title's CD status left stock | rand()'s index 0x654 against 0xB00: B left the title about 600 runs earlier (its screens); with the fix equal |

A held run spends a field at every step, which lines CD time up with steps differently: the held A/B passed with the
title's CD gate left stock (its first failure, at run 420, was the pad history, reset at arming since). Hence the unheld
test (test_hook.py) and unheld long runs that hold only every 1000 runs.

The 2-seat difference: at run 9170, the battle's opening, B's draw list was one frame further on, and from then until
about run 9545 the same commands differ by one or two pixels in their vertices (an opening animation timed in fields);
every byte of the game's data and bss outside the list (0x06035908-0x06035918, 0x06036118-0x06038930: VRAM pointers,
counts, the gouraud table 0x06036130 and the command staging 0x06036930) was equal at every run. A picture difference.

What else differs between the two runs, all each console's own timing and none read by the game's logic (by its code):
the field counts 0x0602EDA4/0x0602EDA8, the vblank-in's colour angle 0x0602EDB4, SBL's PER work 0x0603C52C-0x0603C5C0
and buffer 0x0603DA0C-0x0603DBA3, the RTC 0x0603C56C and its pointer 0x0603E300, the stack, the BIOS's work, and the
slave's smoke bitmap copy.

## On a modem line (2026-11-27)

Mac rig, rig/dtbench.py: rig/realsat.py Satiator-menu players in Beetle (pad-back-to-room kit, rig/smpccore.sh's SMPC
core, no cart), every call through `dlink.py --line` and `--drop-on-boot 22`, the room from SAT1's companion page,
rig/dtplay.py on every console (A to join, Start every 5 s, aim, drive, fire; consoles past SAT1 fire straight up, so
their own shells end rounds). Referents: desyncs are the host helper's (a 6-bit fold of rand()'s index, every 4th
run); digests SHA-1 over the bundles on each helper; delays the host helper's 10 s lines; frames/s its count of
bundles per second.

| Room, line model | Measured |
|---|---|
| 2 seats, 14400,15 (10 min) then 14400,60 (8 min) | 0 desyncs over 62472 frames; bundles 0-62399 digest 66b2a37a10e995d1 on both; delay 6-10 (median 9) on 14400,15, 15-16 on 14400,60; 59-60 frames/s; stalls 12 / 8, 0 drops, 0 rx errors, 0 go-backs; games of 5 and 25 rounds with results and the shop |
| 4 seats, the same (9 min, 7 min) | 0 desyncs over 57124 frames; bundles 0-56999 digest ec837afb323a2952 on all four; delay 6-10 (median 9), then 16; 60 frames/s; stalls 10-13, 0 drops, 0 rx errors |

After GO the game sends SMPC 07 06 (SNDOFF, SNDON) and 03 02 (SSHOFF, SSHON) once a round, for the slave's smoke: no
NetLink power cycle, no clock change, no UART access.

## Seven seats with the MiSTer (2026-11-27)

R11 = the MiSTer (Saturn_NetLink core, LAN, the NAS disc over CIFS, virtual pad through rig/padd.py, room host P1),
SATEMU = rig/macemu.py --satiator (SBTANK booted from its SD, `--line 14400,15 --drop-on-boot 22`, P2), MACEMU =
rig/macemu.py (the lobby disc, real LAN, P3), BOT4-BOT7 = rig/botround.py (headless, `tank`/`tankup` modes, P4-P7).
Real matchmaker, room -1, the room from R11's page. Referents as above (the host is R11).

| Session | Measured |
|---|---|
| 24738C61, 7 seats, 25 min | 0 desyncs over 87000 frames; bundles 0-86999 digest b6ea8a4abc98b09e on all seven helpers; delay 11-13; 60 frames/s; R11 stalls 48, rx errors 4, 3 go-backs. Five tanks joined; the first round stalled with three on ground dug flat (no shot could finish the others), so this session stayed in one round |
| the same, 4 live moves from R11's page, 2 min apart | BOT6 in for SATEMU at P2 (frame ~48600) and back (~56400), BOT7 in for R11 at P1 (~64200) and back (~72300): each a swap; 0 desyncs |
| rig/switchbench.py from R11's page | switch to DIE HARD ARCADE 2P: all 7 in 19.9 s; restart it 21.1 s; switch to DEATH TANK ZWEI 19.0 s; restart it 17.9 s; 60 s of play after each, 0 desyncs, delay 10 |
| 0B7BEAC1, 7 seats, 15 min, everyone firing up | 0 desyncs over 67883 frames; bundles 0-67199 digest fdc52ce8171a3c9a on all seven; delay 12; R11 stalls 122, rx errors 62; rounds every few seconds, results and the shop (round 7 of 10 at 3 min) |

Not measured: press-to-pad frames (rig/inputdelay.py); the numbers above are the helpers' delays in runs (one run a
frame in play).

## Installed (2026-11-27)

- NAS `Saturn/online/SBTANK/` and `device-sdcards/satiator/real-hw-test-20261124/online/SBTANK/`, new: Track 01
  c667e8aa83e754a06e874ce24fe14ec5 (match id 7AC60B37), SBTANK.cue dda24e73..., out.desc 63047717...; the 22 audio
  tracks hard links of `Saturn/5_OTHER/Duke Nukem 3D/`. real-hw-test PATCH-YOUR-OWN (SBTANK, hook-dt, mkdt.py, README)
  and both MD5SUMS.txt updated; its DREAMPI/sbhelper.py is this helper. The old kit, MD5SUMS.txt and DREAMPI helper are
  in `/volume1/games/sb-backup-deathtank/real-hw-test/`.
- MiSTer: this helper in `.netlink/sbhelper/` (the previous one, 077773a2..., with the state files in
  `.netlink/backup-deathtank-20261127/`; sbhelper_state.json restored md5-identical after the bench),
  `/media/fat/netlink-mgl/sb-tank.mgl`.
- DreamPi: this helper (`/home/pi/sbhelper/sbhelper.py.bak-deathtank-20261127` is the one before), service restarted.
- MACEMU (/tmp/macemu): restarted with SBTANK in its online folder (/tmp/sbonline-deathtank) and this helper
  (/tmp/macemu/sbhelper-deathtank.py), left in the lobby.

## Open

- Real Saturn: not run (a Satiator + NetLink + DreamPi room).
- A round can stall when the last tanks sit on ground dug flat and no one can finish the others: no round timer showed
  on the bench (not looked for in the code); players end it themselves (self-destruct leaves the game).
- In a room of 7 only the seats whose player presses A in the join screen get a tank; bots joined late twice (five
  tanks of seven seats in both MiSTer sessions).
- The MiSTer's rx errors (4, then 62) cost go-backs, never a desync; not chased.
- A host's "end" leaves a Satiator console in the stock game at its title (it played on when the call ended); its
  player resets it, as the page says.
