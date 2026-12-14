# WarCraft II (USA): two players online, on the Redump image

Two consoles, one player each; the room's host is DIAL (seat 1), the other console WAIT. Made from the Redump image
**WarCraft II - The Dark Saga (USA)** (Track 1 md5 `634edb3622c00b75f55bbcf8d377420e`) and **LikeAGFeld's WarCraft II
XBAND port RC2** of it (xbandpatcher `ba6dc0b`, build id 0x5743320A; Track 1 md5 `5c03a0c3748e338d2cadc5173dd3dbe6`),
moved onto this repository's lockstep wire at the helper's transport width (`LS_TRANSPORT`, 12-byte slots;
`patches/common/lsnet.h`, `hook.mk`). Disc: SBWC2; players see "WarCraft II (Aether)". In games.json and Aether's
feed (v0.2, untested, not AETHER_READY); mkonline.py's MATCH_IDS pins 0B92CDD7, so a library rebuild keeps the id.

## Build

```sh
./build.sh                                        # build/hook.bin: the library image (hook.c, hook.ld)
/usr/bin/python3 -m unittest -v test_wc2          # the logic against the helper's own code (host cc)
/usr/bin/python3 prove_fail.py                    # every mutation of the logic fails a case
python3 ../../mkonline.py SBWC2 "Redump.cue" OUT --rc2 "RC2.cue"   # mkwc2.py, then mkdisc.py --zero-unread
WC2_CUE="Redump.cue" WC2_RC2="RC2.cue" WC2_DISC="OUT/AetherOnlineGames/WarCraft II (Aether)/WarCraft II (Aether).cue" /usr/bin/python3 -m unittest -v test_wc2
WC2_CUE="Redump.cue" WC2_RC2="RC2.cue" /usr/bin/python3 prove_fail.py          # + mkwc2/mkonline mutations
```

RC2 (build-side only, never a player's input; the feed's source is the Redump Track 1): in xbandpatcher at `ba6dc0b`,
`python -m xbp build games/warcraft2.yaml --orig "<Redump> (Track 1).bin" --out OUT` (template/ from the working tree,
Docker for the glue) gives Track 1 `5c03a0c3...` byte for byte.

`mkwc2.py` refuses any Track 1 but the Redump one and any RC2 but `5c03a0c3...`, checks that RC2's copy of the system
IP is the Redump one, then /RALLY/0's md5, stub words, copy and zero tables and the library segment's md5, and changes
only /RALLY/0 (the library segment and one zero-table entry, same size), GAMEINFO (title `WARCRAFT II 2P`, text) and
the system IP: the Redump one (area `U`, maker `SEGA TP T-50`) with two words at LOADER 0x00280000, the first read
(0xF0) and the AIP's jump literal (0xE28: the AIP is `mov.l (0xE28),r1; jmp @r1`, not a jump through 0xF0 as Winter
Heat's). The audio track is the player's. mkdisc.py `--zero-unread` zeroes XBAND.DAT, DRAMDB.BIN and the old XBAND.BIN
past the switchboard, so the built Track 1 carries no Sega library data the Redump one lacks but what the disc reads
(LOADER, FLD_KNL.BIN, RALLY_IP.BIN, GAMEINFO/XBLIBNET.BIN). The match id is mkdisc's CRC over GAMEINFO, the IP, GAMEINFO's
XBLIBNET.BIN and /RALLY/0, which holds the library, so it changes with every library build. The helper takes the disc
by its title, `ROOM_GAMES` `("WARCRAFT II 2P", 2, K_LOCKSTEP, LS_TRANSPORT, 6)`; the relay disc WARCRAFT II XBAND keeps
the default. The system IP is not in the match id: 0B92CDD7 with RC2's IP and with the Redump one (hook.bin 499c97e5).

## What changes: the library, not the game

RC2's glue reaches the network only through XBLIBNET's dispatch table at lib + 0x80, and every network step it takes
is one XBExchangeGameData (bring-up barriers, setup handshake, load barriers, port syncs, keepalives, the exit protocol,
the game's own message stream). So `hook.c` takes XBLIBNET's place (the 0x21B0 bytes the stub copies to 0x002D0200)
and answers the same calls over the wire. The game and the glue are byte for byte RC2's, desync checks, halter and
quit included.

| XBLIBNET call | here |
|---|---|
| XBInitXBAND | network game when the mailbox holds a 2-seat transport START (`4C53 02 0C`); the seat comes from the runs (the helper never sends a seat its own slot, so the one that changes is the other); else local (offline play). The other console never showing (600 runs without it, or 3 minutes): SYSRES, since the glue's watchdog is not armed yet |
| XBLocalIsMaster | seat 1 (the room's host) is DIAL |
| XBOpenSession(12, rate) | checks the size; the glue paces its own calls |
| XBExchangeGameData | our packet k goes up as run k's slot; the pair of exchange k - 8 comes back (gameDataQueueSize 8); before that, the pair of exchange 0, as XBLIBNET primes its queue with each side's first packet |
| XBGetInfo | queue 8, packet size 12, lsnet's counters; inside the library span as the glue checks |
| XBVBLTask | the FIFO is read and the up queue drains once a field, unless the library itself is inside lsnet |
| XBCloseSession, XBHangupModem | after Close (the glue's quit, both consoles past its END barrier): the leave (below); Hangup alone (the halter): DTR off, the screen stays |

- **The wire.** A slot is the packet's tag low byte (its sequence), pad_a, pad_b, kind (bit 7: NAK), info, check and
  an ack (the next sequence expected from the other console). lsnet.h at `LS_TRANSPORT` reads and sends whole slots,
  queues the 17-byte up packets for the 16-byte FIFO, sends no hash (each console runs its own side of the game) and
  resyncs after an overrun as every hook does. The helper leaves a seat's own slot out of the bundles it sends it, so a
  bundle is one FIFO window.
- **Nothing lost, repeated or reordered (`chan.h`).** The wire plays a run the helper never got as the run before, and
  a delay change repeats bundles; XBLIBNET's callers expect neither. Each console's packets are a numbered stream: the
  receiver takes the expected one only (a repeat is dropped); one ahead means one was lost on the way up, so it sets
  NAK until it comes and the sender goes back to the ack; a sender that hears nothing goes back once its oldest unacked
  packet is twice the longest ack old (plus 8 runs).
- **Concurrency.** The glue's VBL task (XBVBLTask) reads the UART only while the library's main context is not inside
  lsnet (`t_busy`); the main context never masks. A caller that masks (the VBL then stops) is served by lsnet's own
  wait loop.
- **No keepalive.** The helper's quiet rules arm only after a hook's first old-run keepalive, and this library sends
  none, so WarCraft II's masked loads can last as long as the glue's own bounds allow.
- **Mailbox 0x002E5DB8/BC** (session seed, START seed): right above the glue's `_end` (0x002E5DB0), in RC2's LWRAM free
  tail; mkwc2 starts the stub's zero entry for that tail 16 bytes later.
- **Library memory:** code and data from 0x002D0200 (4,479 of RC2's 8,624 bytes; the stub restores the XOS header over
  the first 0x80, which the library never reads); the table at lib + 0x80; XBGetInfo's struct at lib + 0x200 and the
  receive count the glue's masked-load drain reads at lib + 0x226/0x227. Bss from 0x002E6000 (to 0x002E7345), in the
  stub-zeroed free tail. Rows are 16 bytes, so no index needs a multiply: `test_wc2.py` refuses any multiply or
  MACH/MACL use in the compiler's assembly (the glue may keep MACL across a call; built `-mhitachi` too).
- **Watchers:** none (WarCraft II has no observer): a console that sees both seats change plays offline.
- **A live console's slot is never all zeros, so the seat test and the 600-run bound cannot misfire on one.** Before
  its first packet the library sends a hello: byte 0 the run's low byte (it changes every run), byte 5 kind 0x7E
  (`chan.h` `ch_slot`). After it, byte 5 is the glue packet's kind, which RC2's glue keeps in 0x40-0x5F for its own
  kinds and 0x60-0x6F for the port's (`struct xb_pkt` and its kinds in xbandpatcher's `glue/lockstep.h`, the glue
  RC2 carries). Only the helper's idle pad (zeros) or LS_ABSENT (FF) has no such kind; `ch_kind_ok` takes neither.

## Leaving

As in the other hooks, A+B+C+Start on this console's own pad is the player leaving: the library reads RC2's port-1 pad
(0x060FCFBC, the game's active-high copy, Start A C B = 0x0F00) every run and from then on every packet says LEAD 0x80
(`LS_LEAVE_OF`). The helper idles our slot and ends the game: for everyone when this player is the host, else for this
console. The game's own soft reset never runs in a session (RC2 turns that A+B+C+Start into its exchanged quit).
Because the helper idles a leaving console's slot, RC2's exchanged quit cannot finish over the wire; the other console
sees that slot idle and, after 30 runs, leaves the same way (LEAD 0x80), so both end through the helper's leave and back
to the room rather than through a bare reset. The glue's quit from its menus (End Scenario, the Rematch prompt's Quit)
ends in XBCloseSession: from then on every packet says LEAD 0x80 and the runs the helper still bundles are stepped
through (`run_leave`), so the host's stop frame is reached at once. Any leave waits at most 720 fields (12 s; the host's
helper waits at most LS_STOP_S, 8 s, for the stop frame) for the helper's RESET, then SYSRES; the call gone is SYSRES.

## Evidence

- `test_wc2.py`: the library's logic (run.h, chan.h over lsnet.h, built on the host) against the helper's own code:
  its bundles, spans, rates and RESET; our up packets through its parser (A5, A6, A4 with LEAD 0x40, no hash at
  run % 4 == 0); the seat from the runs (and a watcher); the channel (repeat, gap, NAK, ack, silent go-back, master
  first); and two-console sessions through the helper's real `LsRelay` and `LsFeed` on one virtual clock, every pair
  checked on both consoles: clean (320 exchanges), up packets lost, the delay raised and lowered, down bytes lost, the
  other console gone, A+B+C+Start on either seat, and the close's leave. `Leave` checks hook.c's three leave paths and
  their bounds (each check can fail). `prove_fail.py`: every mutation of run.h and chan.h fails a case; the wire's own
  are `patches/common/tests`. Layout (`test_wc2.Layout`): against RC2 only the library segment, 8 bytes of the zero
  table and GAMEINFO's text changed; mkwc2 refuses RC2 with one bit changed. `NoMultiply`: no multiply or MACH/MACL in
  the compiler's assembly, no undefined symbol.
- Emulator rig (two modem-kit Beetle consoles, each front end dialling its own Aether helper; Aether's bench, before
  the move onto lsnet.h, with the library's own copy of the wire and its leave after the close only): lobby 30,000
  fields (12,777 exchanges each, no halt, 0 UART overruns, 0 lost slots), play to the map on both, the glue's quit
  both ways (both consoles reset and back in the room), a line drop (the survivor reset 58-60 fields later). The lsnet
  library and the A+B+C+Start leave have not been run on the rig.
- Layout against the Redump image (`test_wc2.Layout`, `Inputs`): the system IP is the Redump one but for the two words,
  every sector 0-15 with good EDC/ECC; `mkaether.unread_added(Redump, built)` is empty; the audio track is the Redump
  one; mkwc2 refuses RC2 as the source and the Redump image as RC2. `Online`: mkonline's SBWC2 takes the Redump md5 and
  `--rc2`, and gets `--zero-unread`. `prove_fail.py` breaks each of those rules once.
- Mednafen 1.32.1, `ss.cart none`: the built disc boots through the Redump IP and LOADER to the switchboard's
  Online screen.
- Real hardware: not run.

## Port gates (Mednafen, the Redump image booted alone, no session)

- **Clock:** 352 wide (TVMD 0x8011, 28 MHz clock) at 20, 45, 90 and 110 s after power on (loading, loading, intro
  movie, title); a match not measured. The return needs `SYS_CHGSYSCK(0)`: Aether's LAUNCHER `ret_clock` does it.
- **Intro vs no-show:** RC2's glue opens the session at the intro hook (the dispatcher's mode-8 call, after 2.BIN's
  load); the intro and the language screen never run online. Booted alone the language screen shows by 60 s after
  power on (Sega logo at 10 s, loading to at least 45 s): under `LS_NO_SHOW_S` (90 s) with the BIOS logo included.
- **Return:** through Aether's guard (no `LS_NO_GUARD`); else SYSRES.
- **CD at the return:** streaming is possible: the drive is playing Track 1 (status 3) during the intro movie and the
  title; Aether's return stops it (`rl_cd_stop`). Not measured at a return.
- **Delay:** the room's (6, `ROOM_GAMES`); none fixed. Not measured on a line.
- **Both consoles return on every exit** (A+B+C+Start on either, the glue's quit from End Scenario or the Rematch
  prompt, the other console gone): `Leave` and the session cases on the host; not run on the rig on this build.

## Open

- Real hardware, MiSTer and the rig on this build: two consoles, returns as host and guest. Latency on a real line is
  unmeasured (LIB_Q is 8 exchanges, 16 fields). The clock and CD state in a match and at a real return.
- Card Manager "Make Aether Online discs" on the Redump image (and a TOSEC image normalised to it) against the feed's
  target md5.

## Credits

LikeAGFeld: the WarCraft II XBAND port RC2 (its glue and game logic, carried byte for byte) and all its customisations
(Rematch/Quit with sync text, the post-match keepalive, the desync fixes, Hold ignored online, replicated deselects,
the end-of-match check, the stats screen's 20 s auto-close, a pulled pad not pausing one side, postgap 150, mouse,
3D Control Pad analog, keyboard and mouse on a 6P tap or in any port, Opponents hidden, the Game speed slider and
WAIT's Select Scenario/Start Game disabled online). Aether: this library. R11: the switchboard, the lockstep wire,
lsnet.h, hook.mk, mkdisc, mkonline and the hook pattern.
