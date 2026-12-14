# Saturn Bomberman (USA): 10 players online from the offline multitap battle

Disc: Saturn Bomberman (USA) MK-81070 V1.003 (19970512), the Redump "(1S)" set on the NAS. The `6_NETLINK` copy
has a modified XBAND/XBAND.BIN; its 0KRNL.BIN is the same file.

## Build

```sh
./build.sh                                                  # build/hook.bin (lobby-saturn-build image)
/usr/bin/python3 -I mkbomb.py "SRC.cue" OUT                 # OUT/BM8.cue: hook, LOADER, untouched audio tracks
/usr/bin/python3 -I ../../mkdisc.py OUT/BM8.cue SB --dial '#199#' --wait '#099#' --mailbox 06005FFC \
    --save BOMBERSO_01:06002EB0:C                                                    # the switchboard in XBAND.BIN
$RIG/.venv/bin/python run8.py OUT/BM8.cue SHOTS             # Beetle, no modem: stock offline play
HARNESS=1 ./build.sh && BOMB_CUE=SRC.cue /usr/bin/python3 -m unittest test_hook          # the hook in Beetle, no switchboard
```

`harness.py` runs one console's session in Beetle in process: the stock disc, a HARNESS=1 hook (a RAM mailbox, `_mb`
in hook.sym, in place of the UART, and 8 bundles held, not 32) put in RAM once 0KRNL.BIN is loaded, and the helper's own relay and feed in place of
the call; the other seats are scripted bots. Its default program plays from the title to a Wide-stage battle.

mkdisc prints the disc's match id (it follows 0KRNL.BIN's bytes, so every hook build has a new one); a session
file names it.

## What the patch does

- `0` (the US disc's NetLink launcher: browser / XBAND / PlanetWeb icons, never reaching XBAND.BIN on the rig)
  becomes Sega's XBAND LOADER.BIN from the H2H library (md5 24302e3f..., the same file as Die Hard H7's `0`), and
  the IP's first-read address and its own `jmp` literal (IP offset 0xE28) go from 0x06010000 to 0x00280000. With a
  modem the LOADER boots XBAND/XBAND.BIN, the switchboard; without one it shows XBAND's "hit any button" screen.
- Hook code is appended to `XBAND/H2HLIBUS.BIN` (loaded at 0x06002F00, 8850 bytes) at 0x06005194, and the file
  moves to the extent of `XBAND/THEME00/XBANDSET.BMP` (36 sectors; an XBAND OS screen the switchboard never shows),
  since its own 5 sectors end at 0x06005700. The switchboard copies the whole file to 0x06002F00; the code runs to
  the seeds at 0x06005FF8-0x06005FFF. Its state (`S`, `G`) is at 0x06002300-0x060024D8, in the IP's security code:
  dead once 0KRNL.BIN runs (Beetle: a pattern written there at the title survived Story and Battle; of
  0x06002100-0x06002EFF the game writes only 0x06002D80-0x06002D83), below Aether's in-game-reset stub (0x06002800).
  The session's save is in the IP's zero tail, 0x06002EB0-0x06002EE7 (SAMPLEIP.BIN's code ends at 0x06002EAB).
- Two 0KRNL.BIN literals (loaded at 0x06006000) point at the hook:
  - 0x06007514, SBL's per-get, called from the vblank-out pad read 0x06007454 (installed as vector 0x41 at
    0x06006486). The hook reads the real pad (this console's), drains the UART into its parser, and reports a
    six-player tap on each port, as SBL reads two taps: 12 records, seats 1-10 pads with no buttons, the rest empty
    connectors (`F0 0F 0000`), port counts 6 and 6 (every field, even one where SBL read nothing).
  - 0x060070D0, the input task's per-frame step 0x06029364 (raw pad tables to the logical set 0x06006070). The
    hook calls it, sends this run's pad up, and writes this run's bundle into the logical set (active high, pad
    byte in the high byte).
- The wait for a missing bundle happens in the vblank-out pad read, before the field is counted, with every
  interrupt masked: the console's game is frozen, interrupt work included, so a stall costs no game time.
- Without a seed at 0x06005FFC (the switchboard's lockstep START leaves `4C53 <seats> 01` there) the hook passes
  the stock per-get through and plays exactly as the stock disc. It clears the seed when it takes it.
- If the call drops while it waits (the carrier low on two reads in a row; one low read is taken for a glitch), it
  resets the console (SMPC SYSRES, as on the helper's RESET; lsnet.h LS_DROP_RESETS): on a Satiator, back to the
  menu that launched the disc, so the player is not left in a game nobody else plays.
- H2HLIBUS.BIN's init (dispatch entry 1, 0x0600343C, which the game's boot calls at 0x06028FCC) power-cycles the
  NetLink (SMPC NETLINKOFF, NETLINKON: 0x060038C4) and re-initialises the UART at 28800 bps (DLL 4: 0x06004880), and
  entry 9 re-initialises it again. On a real NetLink either one ends the session's call (the switchboard's call runs
  at 14400, DLL 8). mkbomb.py points the four literals that reach them (0x06004B1C, 0x06004B58, 0x06004634,
  0x06004C10) at the hook, which does nothing in a session and calls through otherwise. XBAND OS avoided both by
  stubbing entries 1-5; a lockstep launch keeps the library as it is.

## One game on every console

Lockstep gives every console the same pads at the same input step; the game must then do the same with them. The
stock game also runs on the clock and on the CD drive, which differ between consoles (a MiSTer and Beetle split at
frames 1116 and 4772 in round 1; RAM dumps of both, held at the same run, localised each case). In a session:

- Movies play and step in lockstep. The player 0x0600B494 jumps to `hook_movie` (its first three words, and its pool
  word 0x0600B568, which held the skip test's pad pointer). While it plays, the vblank pad read counts a tick only once
  the next run's bundle is in, so the input task steps only then and never waits (a console that waited inside a movie
  hung in the draw-end loop at 0x0600B5D2); the skip test reads every seat's buttons since the movie began
  (`G.skipw`), so any seat's Start skips it on every console. After it, every console waits in the stream wait's
  LS_PAD_SYNC barrier until every seat's movie is over. `hook_movie`, `movie_body` and the title's START latch are
  `.text2`, which mkbomb.py writes over 0KRNL.BIN's network-mode round sync body (0x060295F4-0x060296B3, reached only
  when 0x060C0AA8 is 2, which H2HLIBUS's local record never makes).
- The title's CD-DA start polls the drive (0x06051FBC, sleep 2 per poll, up to 1800) and sleeps 150 or 30 ticks by
  what the drive said; the poll is replaced by "not playing" (0x06052058).
- The game's clocks count input steps: the scheduler counts sleeps down by 0x26006038 deltas, and many timers test
  bits of 0x26006038 and 0x26006034. A field passes for the game only while its input task sleeps and the scheduler
  has counted the last tick; any other field (a slow frame, a load) is held back, and 0x26006034 follows 0x26006038.
- Sync points: the wait for a CD stream (0x06009F02, called at every round start and scene start; a sleep-2 poll of
  the AIF stream) ends on a bundle, not on the drive. The game plays on as stock while it waits (the poll's task sleeps
  2, every other task runs), and once this console's stream is ready it sends pad 0xFF; the wait ends at the first
  bundle with 0xFF in every seat (the host puts 0xFF in every seat without a console, empty or a bench player, while
  any console sends it). Every console therefore plays the same runs with the same pads through the wait, however long
  its own drive took. A watching console is safe either way: the helper still holds the bundle until it is ready, and
  a console released before its own stream is done holds that run's step, interrupts open and every game task frozen,
  calling the stream task's own pass (server, then its finish at status 5) until the stream is done (lsnet `ls_hold`;
  with LS_FREEZE the pad read counts no tick meanwhile), then plays the release as the others did. A seat that has said ready reads as no buttons until the wait ends. A run's pad goes up once, in the first packet for that run: when the pad read stalls before the run's step, that stall packet is first, so it too carries 0xFF from a ready console, and no state hash (one taken there is from before the step). The game's own network mode
  syncs at 0x06029582 right after this wait (round start, 0x0602F836); in local mode it returns at once.
- The soft reset is off: the vblank pad read (0x06007150) calls 0x060293A4, which ends in SYS_EXECDMP, when the pads
  it reads hold A+B+C and START; in a session they are every console's, so its literal 0x060071EC points at an rts
  (0x06029380) instead. A+B+C+START on this console's own pad is the leave (notes/design.md, *Leaving a game*); the
  CD tray's call of 0x060293A4 (0x06007264) stays.
- The title waits for START: its countdown to the attract demo (`add #-1,r14` at 0x06052EB6, 900 ticks from 0x384 at
  0x06052F54) becomes a nop. Every menu after it is the stock game's, answered by P1's pad: GAME MODE / OPTION, then
  NORMAL / BATTLE / MASTER GAME. Normal Game's 2 PLAYER GAME makes seat 2 player 2; Master Game has one player.
- The online disc's own saves: mkbomb.py renames every save file (the `%s%02d` prefix at 0x060B6B58) from
  BOMBERSS_ to BOMBERSO_, so it never reads or writes a retail save. BOMBERSO_01 (comment NORMAL, 12 bytes) is Normal
  Game's: three slots of (world, stage), 0-based, FF for empty; four checks of those 6 bytes (sum, or, 0, FF xor);
  the last stage saved. BOMBERSO_02 (MASTER, 0xF0) and BOMBERSO_03.. (BATTLE, 0x2A0) are the other modes'.
- The host's save (user decision 2026-12-12): a session plays BOMBERSO_01 as the host has it (mkdisc --save; the
  switchboard leaves it at 0x06002EB0 with `own` set on the host's console). BUP_Init's vector literal (0x060390CC,
  read by 0x06038FF6, which every BUP use goes through) points at the hook: the BIOS's BUP_Init still runs, with this
  console's devices reported to the hook only; the game's device list shows one internal device and the BIOS's table
  pointer (0x06000354) is the hook's: Stat answers a 32 KB device with 0x1F0 blocks free, Read and Dir find only
  BOMBERSO_01 (the shared copy), Write of it updates the copy on every console and, on the host's console only, calls
  the BIOS's own Write too (its answer is not the game's: every console sees 0). Other files are neither found nor
  kept; Delete does nothing; SetDate is the shared save's date. A host with no BOMBERSO_01 shares none, and every
  console plays the built-in default: slots at stages 3-1, 4-1 and 5-1 (the save holds no other unlocks: Master and
  Battle are open on a fresh save). A session with no save block (a helper without the shared save) sees no device
  at all and saves nothing, as before. Sharing saves with guests later: `own` is the switch.
- A START P1 presses while the title's logo flies in counts. The game's main loop calls 0x06053C60 (literal
  0x060522E4) and then the title's dispatcher (0x06052A7A), which plays the logo animation, a fade and a 120-tick sleep
  before the title loop starts; the animation reads START only to skip itself, so the press was gone when the loop
  polled. The hook latches P1's START edge from the bundles, clears the latch at that 0x06053C60 call, and the loop's
  edge read (`mov.w @r4,r4` at 0x06052E9C,
  through the pointer literal 0x06052F78) becomes a call that adds the latched START. The helper shows "Waiting for P1
  to press START" on the page until P1's first START is in a bundle.
- While it sends nothing else (a load), the hook sends an old run (its run - 2) every 8 fields. The helper plays no
  pad from it; it only tells a reset console (silent) from a loading one. A helper that has seen one and then hears
  nothing for 1.5 s leaves the session, and the host plays that seat as an idle pad at once; 6 s when the last packet
  said it waits for a bundle (a wait repeats it only every ~2 s).
- A press shorter than an input step still counts: the pad sent up is every button held in any field since the last
  send, not the last field's.
- A seat with nobody in it at the start (a gap between players, or a console the host started without) is pad 0xFE
  from the first bundle: the hook reports that connector empty, and the game makes it a COM (or OFF), so character
  select never waits for it. Seats keep their numbers: room P3 is the game's player 3.

- Live seating (notes/design.md, Rooms): the hook never knows whose pad a port carries, so a port changing owner
  mid-round is only a new byte in the bundle and the game keeps reading it. A port unplugged at the start stays so
  (the hook latches 0xFE at run 0 only; 0xFE later in a plugged port would read as every button but B), so the
  helper never puts 0xFE in mid-game: a player put out leaves an idle pad there (a bomber that stands still).

## Game facts (stock disc)

- Per-get output: 12 records of `[id, size, data16]` (data active low; id 0x00 size 2 = digital pad) packed in
  port order, plus 4 port bytes `[port1 type<<4 | ..., count, port2 ..., count]` (0x10 = 6-player tap,
  0xF0 = direct). The game adds the two counts into 0x0600606E.
- Game tables: 0x0600604A 12 words active high (0xFFFF = absent), 0x06006062 12 type bytes, 0x0600606E count;
  copied to the logical set 0x06006070 / 0x06006088 / 0x06006094 (count) / 0x06006096, OR of all at 0x060060AE.
- Players in the setup screen: MAN for every connected pad, OFF for the rest. Stage Normal allows 8, Wide 10.
- Ten players: two six-player taps, players 1-6 on port 1, 7-10 on port 2's first four connectors; port 2's last two
  are never players. Stock in Beetle with 12 pads plugged (and with 10) reaches a 10-bomber Wide battle; SBL then
  reports both ports as `10 06` and an empty connector as the record `F0 0F 0000`; the pad read (0x06007454) always
  converts all 12 records and stores the two port counts' sum (12) at 0x0600606E.
- The game is Hitachi SHC code: MACL is kept across calls, and an interrupt that changes it corrupts the code it
  interrupted (the scheduler computes a slot as `muls.w` ... `sts macl` at 0x06006CE8-0x06006CF0). The hook is built
  with `-mhitachi`, so every function of it that multiplies saves MACL. This was the 2026-11-22 crash with 12 pads
  (BIOS exception loop 0x0600094E after Start): 12-byte queue rows made rx(), which runs in the vblank interrupt,
  index them with `mul.l`, where the 8-pad build's 8-byte rows took shifts. Reproduced in harness.py with 10-byte
  rows: a CPU address error at 0x06006D08 (`mov.l @(20,r14)`, r14 = 0x060BC1AE, not a slot) at run 88 with 9 seats,
  run 241 with 1; with `-mhitachi` every seat count from 1 to 10 runs 2420 runs to the same point.
- Title and setup menus answer pad 1 only; in character select each player picks with their own pad.
- Title loop (0x06052E9A): polls the edges at 0x260060B0 every 2 ticks; any button reloads the countdown, START
  (0x0800) leaves; at 0 the attract demo runs (a recorded Normal Game stage, loaded from the disc). The next scene is the function pointer at 0x060C0FE8 (0x06052FFA: GAME
  MODE / OPTION; then 0x060531D0: NORMAL / BATTLE / MASTER, its cursor kept at 0x060C1048). 0x060C17DC is the mode
  being played (1 Normal, 2 Battle, 3 Master), 0x060C17DB Normal Game's player count.
- Pad bits used: D-pad, A/C confirm, B cancel, Start pause, C drops a bomb (A did not, in the first battle
  test). The game keeps a full 16-bit word per pad; the buttons it reads in play fit in a byte.
- RNG: 55-entry subtractive generator, state 0x060BF4F8, index 0x060BF4F4, reset with the constant 1234 at
  0x0600A018 (entry 0x0600A0B4, referenced from 0x0600AE04, 0x0600BAC0 and the netplay code at 0x060296E4);
  draws via 0x0600A08C/0x0600A0B8/0x0600A0EC/0x0600A10E. No timer or RTC seed found.
- Interrupts (set at 0x06006474-0x06006492): vblank-in 0x060073F8 counts 0x26006034; vblank-out 0x06007454 is
  the pad read, counting 0x26006038 after it; 0x4D (VDP1 sprite draw end) 0x060074E8 sets 0x2600603C to 1.
- The movie player (entry 0x0600B494; four callers: boot, title attract, story, ending) clears 0x2600603C, sleeps
  one tick and spins at 0x0600B5D2 until the next draw end.
- Tasks: a cooperative scheduler (0x06006BE4, 18 slots of 88 bytes at 0x060BC190: sleep count at +0, stack at
  +20, state at +80). A task sleeps n with 0x06006D36(n); at each pass over the slots 0x06006B9C counts sleeps down
  by the change in 0x26006038 since 0x060BD050, never below 1 (ready). The main loop (stack 0x060BBB24) sleeps 1. The input task
  (created at 0x060073B8: entry 0x06007014, stack 0x060BD064) calls 0x06029364 once per run, computes edges and
  sleeps 2, so it runs once per tick when nothing else overruns. 0x26006144 counts its runs and is reset at
  battle start.
- Measured offline in Beetle from cold boot (ticks vs input-task runs per field): no runs at all during loads
  (Bomber Stadium: 341 fields), sporadic runs during the intro movie (the decoder starves the tasks), one run per
  tick in menus and for 668 fields of an 8-player battle. Loads therefore consume no input frames.
- H2HLIBUS.BIN (Hudson's library) puts its dispatch table in its first 0x80 bytes and its record (magic DA41A555,
  default type 0 = local) at +0x80, the reverse of Sega's XBLIBUS.BIN. The game calls through 0x06002F1C-0x06002F7C
  every frame, even playing locally.
- Boot: the disc's `0` is a NetLink launcher (PlanetWeb strings); the IP's own code is `jmp 0x06010000`.

## Online play (step 2)

Wire format, pacing and session messages: `notes/design.md`, Lockstep sessions. A session is a file for now
(`sbhelper_session.json` beside the helper's state file): game (the disc's match id), seats by player name, delay.

```sh
/usr/bin/python3 rig/fakemm.py [--host 10.0.0.22]                         # matchmaker + STUN stand-ins
/usr/bin/python3 rig/lsbots.py DIR --session S.json --names BOT2,... --port 20012 --matchmaker ... --stun ...
rig/mac.sh start DISC OUT --ini netlink.ini                                # [helper] args = ... --session S.json
$RIG/.venv/bin/python rig/bm8.py --from modes [--at-select 'ssh mister "echo press a > /tmp/padfifo"']
```

With a modem the disc boots the LOADER, the switchboard dials the helper, and when every seat is in the
switchboard the game starts on all of them. Start reaches GAME MODE / NORMAL-BATTLE-MASTER (take screenshots: the
number of presses depends on where the intro is), then bm8.py runs the menus as seat 1.

Results (2026-11-20; final disc `Saturn/online/SBBOMB`, match id BEA659FF):

| Bench | What | Measured |
|---|---|---|
| (a) Mac Beetle rig + 7 bot seats, delay 6 | setup | players 1-8 MAN; all eight pick at character select; 8-bomber battle |
| | 600 battle fields | 602 ticks, 602 input steps, 0x06006144 +602, 0 stalls, 0 drops, 10.0 s wall |
| (b) MiSTer (seat 2) + Mac rig (seat 1, host) + 6 bots, delay 6 | both screens | same menus at every step; both paused by seat 1 at 2:33: pixel-identical (0 of 71680 px) |
| | consistency | 0 desyncs over frames 0-8602; same bundle digest on every helper (0-8399 269b2838f848aca4) |
| | MiSTer in battle | 60 frames/s, 0 stalls, 0 drops; Saturn link 299 B/s up, 250 B/s down (MiSTer paces 830 B/s) |
| | Mac rig in battle | 60 frames/s; 42 stalls in 600 frames, all waiting for the MiSTer's pads (seat 2 completed 4586 of the frames last) |

Ten players (2026-11-24; disc `Saturn/online/SBBOMB`, match id 0B2E57F2; MiSTer R11 host on P1 with a virtual pad,
MACEMU (Mac Beetle, no cartridge), BOT2-BOT9 from rig/botround.py; room on the MiSTer's companion API; delay 6):

| Session | What | Measured |
|---|---|---|
| 4F140BF1, 10 seats | setup | Wide: players 1-10 MAN on both screens; ten picked at character select; ten bombers in battle |
| | two full 3-win matches | results screens at frames ~29k and ~66k; 0 desyncs over 68,621 frames |
| | live swaps | MACEMU P9 -> P3 with BOT8 to P9 (from frame 7105); BOT5 and BOT3 swap P4/P7 (from 12142) |
| | consistency | bundles 0-67199 digest 31c36d77657005b9 on all 10 helpers |
| | MiSTer | 55 frames/s median over 10 s windows (32-58); 7,862 stalls in 68,615 runs, mostly waiting for MACEMU's pads |
| FC1D6553, 8 seats (R11, MACEMU, 6 bots) | one full 3-win match, Normal stage | players 1-8 MAN, 9-10 OFF; 0 desyncs over 45,959 frames; digest 0-45599 6901ba3c62292b35 on all 8 |
| ADB5D99D, R11 P1, P2 empty, MACEMU P3 | one full 3-win match | players 1 MAN, 2 COM, 3 MAN, 4-5 COM; 0 desyncs over 76,601 frames; digest 0-76799 754ee6ac6cb8e860 on both |

The first ten-seat sessions (match ids 714C66DE, F2DCFC84) found the stall bug above: at a round start the MiSTer's
pads stayed 00 and MACEMU's alternated between 0xFF and its walk, so no bundle had 0xFF everywhere and both consoles
waited at the same 3:00 for minutes (bundles kept flowing). harness.py `--jitter 0.3 --slow 60` (a second console
that reaches every sync point 60 runs later) measures it: with the old hook 486 of 486 stall packets sent while ready
carried the walk pad, and 1 of 1013 state hashes the helper took differed from the one the step computes; with the
fix, 0 of 17 and 0 of 819. F2DCFC84 also logged one desync (frame 18,980, the title, hashes 14 and 15 a draw apart)
that never repeated in 34,000 frames: the stall packet's hash.

Referents: ticks are the game's own vblank-out count (0x26006038), input steps the hook's run count, 0x06006144 the
game's own per-step counter; desyncs compare a 6-bit check computed on each console, in parts by run (lsnet LS_PARTS): the RNG state, the
battle clock 0x060C1002, the battle step count 0x060C0630, and the stream task's state 0x060B2E84 (a hint, since a drive
may differ); the clocks are there because a battle with no COMs never draws the RNG; digests are
SHA-1 over the bundles, computed independently by each helper; the pixel diff is of MiSTer Main's and Beetle's own
screenshots. Stalls, drops and rx errors are the hook's counts (drops: runs that began 2-8 fields after the last
one ended; loads are longer and not counted).

Input delay: 6 frames (100 ms) to start; the host raises it to what the slowest console's measured round trip asks
for and lowers it to what every console's hook was seen to hold (notes/design.md, Lockstep sessions), between 2 and 30
frames with this hook. On the Mac rig 4 stalled about 18% of battle runs: the rig steps whole frames and
injects bytes 8.7 ms into the next one, so a round trip is 3-4 frames; 6 gave none alone and 7% of runs with the
MiSTer, where the faster console waits for the slower one (frozen, so it costs no game time). The MiSTer's own
link is faster (its feed ran 5.5 bundles ahead); a session of MiSTers and real Saturns needs its own measurement,
and a phone line (DreamPi) adds tens of milliseconds each way.

Lost peers: a seat's helper silent 3 s, or a seat that resets out of the game, is played as an idle pad by the
host (its bomber stands still); the others go on. A seat whose host disappears plays on alone. A console whose
call drops resets. A console that hangs with its helper alive holds everyone (helper tests:
test_lockstep; not run on the bench).

## Ten seats on modem lines (2026-11-28)

rig/bomb10.py, NAS disc E5C67C32 (unchanged). Every console but the MiSTer sits behind a modeled call (rig/modemline.py):
`--line 14400,15` (then some on 14400,60) with `--drop-on-boot 22`, and the Saturn's modem hands the UART a byte every
0.69 ms whether or not the FIFO has room. SAT1 (Satiator, host, P1) and MAC2 (MiSTer-style) are Beetle consoles; BOT4-10
are rig/hookbot.py consoles (this hook's wire, 59.94 fields/s, FIFO read once a field); R11 is the MiSTer (its own
call, the daemon's 1200 us a byte, 833 B/s). Wide stage, ten bombers, every pad busy (7.8 changes/s; the real player
in session 00089677 made 2.1). Referents: each helper's own 10 s lines (frames/s, B/s into its Saturn, delay), the
hooks' own counts (rx errors), the host's desyncs, SHA-1 digests on every helper.

| Room | helper | frames/s | down B/s | delay | rx errors (Beetle / bots / R11) | digests |
|---|---|---|---|---|---|---|
| 10 seats, 14400,15, 10 min (BE9FD981) | main b46f76a | 2-5, then none from frame 8783 | max 349 | 11 | 156-199 / 52-75 / 0 | equal to 8399 |
| 10 seats, 14400,15, 10 min (24E0E1F1) | this | 50 (the game's own pace) | 296-299, max 371 | 10-11 | 8-24 / 0-1 / 0 | equal to 60599 |
| the same, 4 of 10 on 14400,60, 8 min | this | 60 (Team battles) | 347, max 371 | 14-16 | 6-15 / 0-2 / 0 | (same session) |
| 10 seats, MiSTer at 694 us, 8 min (9CBB78AB) | main | 3 | max 121-155 | 10-11 | 331-351 / 110-215 / 239 | equal to 6599 |
| 10 seats, MiSTer at 694 us, 8 min (477B7B17) | this | 50 | 294-295, max 363 | 11 | 6-11 / 0-1 / 0 | equal to 28799 |
| 5 seats (2 Beetle, 3 bots), 4 min + 4 min on 14400,60 (6D690A3D) | main | 4 | 18-69 | 14 | 207-279 / 39-49 / - | equal to 6599 |
| the same (C34B0EC3) | this | 50 | 200, max 239 | 10-11, then 14-17 | 2-4 / 0-2 / - | equal to 28799 |
| 2 seats (2 Beetle), the same (15B129B1) | main | none (a go-back every few seconds) | 4-52 | 14 | 5-21 / - / - | equal to 5399 |
| the same (2CE7E1D9) | this | 60 | 156, max 173 | 9-11, then 14-15 | 0-2 / - / - | equal to 32999 |
| 2 seats, old rig (FIFO held, "play" pads; A714A655) | main | 60 | 115 | 9, then 14 | 0 / - / - | equal to 32999 |
| the same (8B86061F) | this | 60 | 114 | 10, then 15 | 0 / - / - | equal to 32999 |

The 694 us rows are the hardware check: the MiSTer core's FIFO fed at a real NetLink's byte spacing. The old-rig rows
reproduce c1196bd's bench (2 players: 9-10 on 14400,15, 15 on 14400,60). Ten busy pads need
~300 B/s into each Saturn (21% of a 14400 call, 36% of the MiSTer's pace); the helper allows a v2/v3 hook at most
640 B/s (16 bytes in any 1.5 fields). In a ten-bomber Wide battle the game itself runs 46-50 runs/s with no network
(harness.py, 464 runs in 600 fields), so 50 frames/s is the game; the MiSTer runs it slightly slower than Beetle and is
the last pad in most frames, so faster consoles count stalls waiting for it. Bots never run the game, so their stall
counts are not comparable. The Beetle consoles' remaining rx errors are the rig's: dlink hands each emulated frame
the bytes that came in since the last one, so two of the helper's sends land in one frame when the rig's frames do not
keep wall time (of the 73 overruns dlink logged in these runs, 33 were in a frame handed more than 16 bytes and 26 came
with a frame longer than a field, overlapping; the rest are the next frame's share of such a burst); the bots and the MiSTer at 694 us, which read on time, count 0-2.

## Open

- The repeat interval while waiting (0x2000 UART polls, about 30 ms by estimate; 16 of them in v2) is uncalibrated on
  hardware.
- A packet every run (v3, a short round trip) on a real 14400 line: the rig's line model only.
- Ten real consoles on real lines: not run (one MiSTer, two Beetle consoles and seven modeled bots).
- Why VDP2's VBLANK flag did not serve as a timer on the MiSTer while waiting with interrupts masked.
- Whether the offline RNG reset runs at boot only or per round (no desync seen, so not needed yet).
- Real hardware: a room start on a real Saturn (Satiator, NetLink, DreamPi) reaches GO; before the fix above the
  call then dropped in the game's boot. With the fix: not yet run.
- Other real-time waits not yet behind a sync point: 0x06009EDA (stream busy) polled directly at 0x06056830,
  0x0605689A, 0x0608C018, 0x06090068; the ending's CD status poll (0x0606492C). None of them ran in Normal Game's
  stage 1-1 (2 players) or a Wide battle (counted with a stub on each literal); later stages, bosses and the ending are
  not run.
- Instruments: `DIAG=1 ./build.sh` builds a hook that, held at one run for about 2 s, sends the console's work RAM
  high up the call; rig/sbdiag.py (in place of the helper) logs every state hash, holds the session at the first
  desync and writes those dumps.
