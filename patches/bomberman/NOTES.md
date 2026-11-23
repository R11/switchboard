# Saturn Bomberman (USA): 8 players online from the offline multitap battle

Disc: Saturn Bomberman (USA) MK-81070 V1.003 (19970512), the Redump "(1S)" set on the NAS. The `6_NETLINK` copy
has a modified XBAND/XBAND.BIN; its 0KRNL.BIN is the same file.

## Build

```sh
./build.sh                                                  # build/hook.bin (lobby-saturn-build image)
/usr/bin/python3 -I mkbomb.py "SRC.cue" OUT                 # OUT/BM8.cue: hook, LOADER, untouched audio tracks
/usr/bin/python3 -I ../../mkdisc.py OUT/BM8.cue SB --dial '#199#' --wait '#099#'   # the switchboard in XBAND.BIN
$RIG/.venv/bin/python run8.py OUT/BM8.cue SHOTS             # Beetle, no modem: stock offline play
```

mkdisc prints the disc's match id (it follows 0KRNL.BIN's bytes, so every hook build has a new one); a session
file names it.

## What the patch does

- `0` (the US disc's NetLink launcher: browser / XBAND / PlanetWeb icons, never reaching XBAND.BIN on the rig)
  becomes Sega's XBAND LOADER.BIN from the H2H library (md5 24302e3f..., the same file as Die Hard H7's `0`), and
  the IP's first-read address and its own `jmp` literal (IP offset 0xE28) go from 0x06010000 to 0x00280000. With a
  modem the LOADER boots XBAND/XBAND.BIN, the switchboard; without one it shows XBAND's "hit any button" screen.
- Hook code is appended to `XBAND/H2HLIBUS.BIN` (loaded at 0x06002F00, 8850 bytes) at 0x06005194, and the file
  moves to the extent of `XBAND/THEME00/XBANDSET.BMP` (36 sectors; an XBAND OS screen the switchboard never shows),
  since its own 5 sectors end at 0x06005700. The switchboard copies the whole file to 0x06002F00, so the hook may
  reach 0x06005E00, where its state (`S`) sits: RAM the game never wrote from cold boot through battles (RAM dumps of
  both consoles, 0x060057A0-0x06005FF7 all zero); the seed is at 0x06005FF8-0x06005FFF.
- Two 0KRNL.BIN literals (loaded at 0x06006000) point at the hook:
  - 0x06007514, SBL's per-get, called from the vblank-out pad read 0x06007454 (installed as vector 0x41 at
    0x06006486). The hook reads the real pad (this console's), drains the UART into its parser, and reports a
    six-player tap on each port with `seats` pads, no buttons (every field, even one where SBL read nothing).
  - 0x060070D0, the input task's per-frame step 0x06029364 (raw pad tables to the logical set 0x06006070). The
    hook calls it, sends this run's pad up, and writes this run's bundle into the logical set (active high, pad
    byte in the high byte).
- The wait for a missing bundle happens in the vblank-out pad read, before the field is counted, with every
  interrupt masked: the console's game is frozen, interrupt work included, so a stall costs no game time.
- Without a seed at 0x06005FFC (the switchboard's lockstep START leaves `4C53 <seats> 01` there) the hook passes
  the stock per-get through and plays exactly as the stock disc. It clears the seed when it takes it.
- If the call drops while it waits, it plays on as the stock disc (and puts back the code below).

## One game on every console

Lockstep gives every console the same pads at the same input step; the game must then do the same with them. The
stock game also runs on the clock and on the CD drive, which differ between consoles (a MiSTer and Beetle split at
frames 1116 and 4772 in round 1; RAM dumps of both, held at the same run, localised each case). In a session:

- Movies are skipped: the player 0x0600B494 returns at once. A movie's length in input steps depends on the console;
  a console that waited for another's pads inside one also hung (the draw-end loop at 0x0600B5D2), so the round-1
  draw-end re-set is gone.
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
  its own drive took (watching consoles too: the helper holds the bundle until they are ready). A seat that has said ready reads as no buttons until the wait ends. The game's own network mode
  syncs at 0x06029582 right after this wait (round start, 0x0602F836); in local mode it returns at once.
- The title waits for START and START goes straight to Battle: the title's countdown to the attract demo
  (`add #-1,r14` at 0x06052EB6, 900 ticks from 0x384 at 0x06052F54) becomes a nop, and the two menus after it return
  without asking: GAME MODE / OPTION (0x06031D9E called at 0x06053078) returns 1, NORMAL / BATTLE / MASTER (called at
  0x0605324A) returns 2. Quit in Battle goes back to the title as on the stock disc. Story and Master mode are not
  reachable online.
- A START P1 presses while the title's logo flies in counts. The game's main loop calls 0x06053C60 (literal
  0x060522E4) and then the title's dispatcher (0x06052A7A), which plays the logo animation, a fade and a 120-tick sleep
  before the title loop starts; the animation reads START only to skip itself, so the press was gone when the loop
  polled. The hook latches P1's START edge from the bundles, clears the latch at that 0x06053C60 call, and the loop's
  edge read (`mov.w @r4,r4` at 0x06052E9C,
  through the pointer literal 0x06052F78) becomes a call that adds the latched START. The helper shows "Waiting for P1
  to press START" on the page until P1's first START is in a bundle.
- While it sends nothing else (a load), the hook sends an old run (its run - 2) every 8 fields. The helper plays no
  pad from it; it only tells a reset console (silent) from a loading one. A helper that has seen one and then hears
  nothing for 1.5 s leaves the session, and the host plays that seat as an idle pad at once.
- A press shorter than an input step still counts: the pad sent up is every button held in any field since the last
  send, not the last field's.
- A seat with nobody in it at the start (a gap between players, or a console the host started without) is pad 0xFE
  from the first bundle: the hook reports that tap port empty, and the game makes it a COM (or OFF), so character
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
- Title and setup menus answer pad 1 only; in character select each player picks with their own pad.
- Title loop (0x06052E9A): polls the edges at 0x260060B0 every 2 ticks; any button reloads the countdown, START
  (0x0800) leaves; at 0 the attract demo runs. The next scene is the function pointer at 0x060C0FE8 (0x06052FFA: GAME
  MODE / OPTION; then 0x060531D0: NORMAL / BATTLE / MASTER, its cursor kept at 0x060C1048).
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

Referents: ticks are the game's own vblank-out count (0x26006038), input steps the hook's run count, 0x06006144 the
game's own per-step counter; desyncs compare a 6-bit sum of the RNG state computed on each console; digests are
SHA-1 over the bundles, computed independently by each helper; the pixel diff is of MiSTer Main's and Beetle's own
screenshots. Stalls, drops and rx errors are the hook's counts (drops: runs that began 2-8 fields after the last
one ended; loads are longer and not counted).

Input delay: 6 frames (100 ms). On the Mac rig 4 stalled about 18% of battle runs: the rig steps whole frames and
injects bytes 8.7 ms into the next one, so a round trip is 3-4 frames; 6 gave none alone and 7% of runs with the
MiSTer, where the faster console waits for the slower one (frozen, so it costs no game time). The MiSTer's own
link is faster (its feed ran 5.5 bundles ahead); a session of MiSTers and real Saturns needs its own measurement,
and a phone line (DreamPi) adds tens of milliseconds each way.

Lost peers: a seat's helper silent 3 s, or a seat that resets out of the game, is played as an idle pad by the
host (its bomber stands still); the others go on. A seat whose host disappears plays on alone. A console whose
call drops plays on as the stock disc. A console that hangs with its helper alive holds everyone (helper tests:
test_lockstep; not run on the bench).

## Open

- The bench fixed the delay at 6 for the Mac rig. A MiSTer-only or real-Saturn session should measure its own
  (the helpers log the lead and who completed each frame last).
- The repeat interval while waiting (0x2000 UART polls, about 30 ms by estimate) is uncalibrated on hardware.
- Why VDP2's VBLANK flag did not serve as a timer on the MiSTer while waiting with interrupts masked.
- Whether the offline RNG reset runs at boot only or per round (no desync seen, so not needed yet).
- Real hardware: not run.
- 12 pads (two full taps): a build with 12-byte queues and a second mask byte crashed into the BIOS's fatal
  exception loop (0x0600094E) when Start was pressed at the title, in a 3-seat session in Beetle; the 8-pad build
  with the same switchboard did not. Not found why. The helper's wire takes 12 seats; rooms give Bomberman 8.
- Other real-time waits not yet behind a sync point: 0x06009EDA (stream busy) polled directly at 0x06056830,
  0x0605689A, 0x0608C018, 0x06090068; the ending's CD status poll (0x0606492C). Story mode (Normal Game) split once
  at a stage start before the sync point existed; it has not been run since.
- Instruments: `DIAG=1 ./build.sh` builds a hook that, held at one run for about 2 s, sends the console's work RAM
  high up the call; rig/sbdiag.py (in place of the helper) logs every state hash, holds the session at the first
  desync and writes those dumps.
