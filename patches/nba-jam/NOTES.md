# NBA Jam Tournament Edition (USA): two to four players online

Disc: NBA Jam - Tournament Edition (USA) (3S), T-8102H V1.000 (19951003), NAS `mister/Saturn/5_OTHER/NBA Jam -
Tournament Edition (USA) (3S)/` (Track 1 md5 0b0d85c3ede75eb4409619d3af26368f, 7 CD-DA tracks). The game is the root's
`0` (362284 bytes, md5 b9baa0b52cb2df32d16157b6f664f013), loaded at 0x06010000.

## Build

```sh
./build.sh                                                            # build/hook.bin
HARNESS=1 ./build.sh && NBA_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # rig/lsharness.py
/usr/bin/python3 -I mknba.py "SRC.cue" OUT --name SBNBA               # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBNBA.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save "NBA JAM SAT:060FE000:5D2"
```

The disc's title is NBA JAM TE: rooms give it four lockstep seats, 2-byte pads, delay 6 (helper/sbhelper.py
ROOM_GAMES), and its title waits for START (TITLE_START). mknba.py --plain keeps the stock layout with the hook in the
system IP (one-console probes).

## The disc

The game's GFS reads the root from the PVD (0x06050F34: the root record at PVD+156), not the boot directory the BIOS
records, so the root stays the root. It is rewritten in its own sector (46 records, 1964 of 2048 bytes): `0` becomes XBAND
LOADER.BIN; FLD_KNL.BIN, NBAIP.BIN, XBMAP.BIN, NBA/ (NBA.BIN: the stock `0`'s extent, patched in place), NBAINFO/ and
XBAND/ join the stock records, XBAND/ in the first sector as LOADER needs. The game opens files by name (GFS_NameToId),
its directory table holds 60 records. New files follow the last data sector (49758); Track 01 grows by 956 sectors,
so the audio tracks and the root's CDDA1-7 records move by as many. The path tables are rewritten in place.

## The hook (NBAIP.BIN tail 0x06002F10-0x06003A48; bss 0x06002200; mailbox 0x06003FF8/0x06003FFC; shared save 0x060FE000)

- Boot (the IP's jmp literal 0xF08): seeds from the mailbox, zeroes 0x06004000-0x06010000, 0x06080100 up to the shared
  save, 0x060FF000-0x06100000 and low RAM, then enters 0x0604A910 with r15 = 0x06002000, the stack a BIOS boot gives
  it (the game's crt0 sets none; its stack was seen at 0x06001C00-0x06002000).
- Lockstep starts at the first pad latch (before the logos): rand()'s state (newlib's _rand_next, 0x06067B38, 1 at
  a cold boot) := the session seed.
- The step is the pad latch 0x06018894, which both frame ends (0x060178AC, 0x0603F160: every game loop's frame) call
  once a frame before they wait for the vblank (literals 0x06017A3C, 0x0603F1DC -> hook_latch): port 1 goes up, the hook
  waits for the run's bundle, puts seats 1-4 into pad slots 0-3 (0x060724B4) and runs the latch.
- The vblank-in's INTBACK parse (literal 0x06019C80 -> hook_vbi) refills the slots every field: in a session it runs,
  samples slot 0 (this console's port 1), then puts the step's pads back and says a six-player tap is on port 1
  (0x0607F5D8 = 0): the game offers MULTI PLAY and four players only with a tap.
- Pads: the game's own slot format, R L D U St A C B | R X Y Z L 0 0 0 active high, which is the wire's; no pad reads as
  the helper's FFFF / FFFE.
- The shared save: the save module's BUP literals (Init 0x060158C4, 0x06015AAC; the BIOS table 0x060158D4, 0x06015ABC)
  go through the hook: in a session one internal device holding exactly the host's NBA JAM SAT (0x5D2 bytes: options,
  records, initials), writes in RAM only. The game calls Stat, Read, Write, SetDate (Format if Stat says unformatted).
- Built with `-mhitachi` (hook_vbi runs in the vblank-in, whose handler saves MACH/MACL itself).

## Game facts (`0`)

- Hitachi-style C with newlib (rand 0x0604AE7A: 0x41C64E6D/0x3039 on _impure_ptr+48; srand never called), SBL-like
  GFS/CDC, BIOS BUP. Entry 0x0604A910 (bss 0x0606872C + 0x179CC), main 0x06016294.
- Interrupts (0x06019CE0): vblank-in 0x06019C14 (the peripheral library 0x0604F744, INTBACK 0x06019BCC, the parse
  0x06019AD4, CD 0x06012108), vblank-out 0x06019C88 (field count 0x060577B2, read by nobody), SMPC 0x06019D34 (copies
  OREGs into 0x06075414, CONTINUE while more data).
- INTBACK: no status block after the first, peripheral data 15-byte mode. The parse walks both ports: F0 none, F1 one
  device, 0x16 a six-player tap (six devices, 0x0607F5D8 = the port), 0x04 a four-connector one; digital pads into
  consecutive slots (inverted). Slots 0-3 are players 1-4 whatever is connected.
- With 0x0607F5D8 = -1 the player screens offer two players; with a tap four (0x060322DA ...).
- Free RAM: 0x06002F0C-0x06010000 was never written from the game's load to play (pattern check in Beetle); the top
  of work RAM above 0x060F884E stayed zero.

## Beetle (no cartridge), one console, rig/lsharness.py

Referent: the helper's own relay and feed (helper/sbhelper.py) in place of the call; seats past 1 bots; `--scripted`
plays seat 1 by run too, so two runs get the same bundles. `--logic` holds each step (HARNESS build) and hashes the
game's state (lsharness.py NBA_LOGIC: 0x06050000-0x06080100, 0x060F0000-0x060F9000, low RAM; NBA_NOISE zeroed). Run B:
CPU cache emulation data-only, 40% of fields sent nothing, a queue of 2. The script (lsharness.py nba_bits): seat 1
skips the logos and takes the title, MULTI PLAY and NO to initials; the others join with START; then everyone runs,
shoots, passes and steals, and every seat presses START twice a second apart every 600 runs.

| Run | Measured |
|---|---|
| 4 seats, 6000 runs | logos, title, MULTI PLAY, four initials screens, team select with markers 1-4, the matchup, tip-off and play (two fields a run in play: 30 frames/s) |
| A/B 4 seats, 6000 runs, before the noise list | from run 5: the INTBACK buffer, the parse's work, the peripheral library (0x0604F744's tables, called only by the vblank-in), the CD library's status, the sound driver's command slot pointers (0x06068780: which of the 68K's slots is next). Each read by its own library code only; now NBA_NOISE |
| A/B 4 seats, 20000 runs (B 2945 stalls) | 0 differing runs |
| A/B 4 seats, 3000 runs, hook_vbi not putting the step's pads back (scratch build) | 1912 differing runs from 119 (the first START) |
