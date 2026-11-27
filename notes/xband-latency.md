# Input delay: the XBAND games against our lockstep games

Mac Beetle rig only (rig/realsat.py: two Satiator-menu players, each call through `dlink --line BPS,MS` with
`--drop-on-boot 22`, room created and started from the companion page). Discs: the installed NAS images (SBDH
c32eacef, SBLB 12c68629, SBBOMB a85f45d2) with this checkout's helper. No real modem, no real Saturn.

## Method

- dlink's `watch` control logs every frame: wall time, the console's frame count, the buttons the rig held, and any
  watched work-RAM bytes that changed. `rig/inputdelay.py` drives presses and reads both consoles' logs.
- Delay = frames from the first frame the rig holds the button on console 1 to the first frame the game's own state
  holds it, on console 1, and on console 2 counted on console 2's frame clock from the wall time of the press.
- What is watched (found with `inputdelay.py padfind`, a held button against two dumps before and after):

  | game | watched | what it is |
  |---|---|---|
  | Bomberman v3 | 0x06006070 (seat 1, high byte) | the logical pad set the hook writes each run (patches/bomberman/NOTES.md) |
  | Last Bronx H9 | 0x060964BD | the game's pad for 1P, active high, the same frame on both consoles |
  | Die Hard H7 | 0x060D23C8 (+3 master, +7 slave) | the pair XBExchangeGameData hands back; the game's pad 0x0609FCB9 changes the same frame |

- Calibration: Bomberman's helper logs its own delay. Press to logical pad = helper delay + 1 every time:
  14400,15 helper 10 -> 11 (23 presses), 14400,60 helper 14 -> 15 (26), slow spell helper 25 -> 26.
  The +1 is the rig's input frame before the game reads it. The XBAND games read the pad in the press frame or the
  next (Beetle's SMPC timing), so this ±1 is common to every row below.
- A second, independent referent for the XBAND games: the library's own state (below) predicts the measured step
  count in every timed session.

## Results

Frames at 59.94 Hz; ms are wall-clock on the rig. Console 2 is the remote console. Packets are what each console
sends per second; the line figure is dlink's own LAPM count with 7 B of framing per frame.

| game (screen) | link model | console 1 | console 2 | sends/s | bytes | line up |
|---|---|---|---|---|---|---|
| Last Bronx H9 (select) | 14400,15 | 10 (168 ms) in 42 of 43; 14 once, right after a spell | 9.5-11.5 | 60 | 4 | 659 B/s |
| Last Bronx H9 (select) | 14400,60 | 14 (234 ms), n=20 | 13.8 | 60 | 4 | 660 B/s |
| Last Bronx H9 (fight) | 14400,60 | 14-18, median 16 (266 ms) | 15.8 | 52-58 | 4 | 601 B/s |
| Last Bronx H9 | 14400,90 | no play: session opens, then H9's select sync hangs | | | | |
| Last Bronx H9 | 14400,120 / 2400,120 | no play: XBOpenSession -426 (XBTimeout) | | | | |
| Die Hard H7 (play, 30 Hz) | 14400,15 | 17-18 (300 ms), n=20 | 18.2 | 30 | 4 | 330 B/s |
| Die Hard H7 (play, 30 Hz) | 14400,60 | 29-30 (500 ms), n=20 | 30.9 | 30 | 4 | 329 B/s |
| Die Hard H7 | 2400,120 | no play: negotiation never completes (error page) | | | | |
| Bomberman v3, measured here | 14400,15 | 11 (183 ms) | 12.1 | 60 | 6 | 779 B/s |
| Bomberman v3, measured here | 14400,60 | 15 (250 ms) | 14.4 | 60 | 6 | 779 B/s |
| Bomberman v3, c1196bd helper | 2400,120 | 30 (+1) | | 60 runs, every 5th sent | 6 | 77-107 B/s payload |
| GH, 290c54e helper | 14400,15 / 14400,60 / 2400,120 | 9-10 / 15-18 / 30 (+1) | | 60 | 7 | 418-422 B/s payload at every run |
| Megamix, 290c54e helper | 14400,15 / 14400,60 / 2400,120 | 9-10 / 15-17 / 28-30 (+1) | | 60 in fights | 7 | as GH |
| Die Hard SBDHL (lockstep, play, 30 Hz), measured here | 14400,15 / 14400,60 | 13-14 (median 14, n=20) / 17-18 (median 17) | 11.8-12.6 / 17.0-18.1 | 30 | 7 | 209 B/s up at 30 runs/s |

"(+1)": the commits' numbers are the helper's delay; this method reads one more (the calibration above).

Die Hard's 30 Hz frames are two per game step: 17-18 frames is 9 steps, 29-30 is 15. Its game-over screen exchanges
at 60 Hz and measured 9 frames there (14400,15). Last Bronx fights ran 52-58 steps/s on the rig (select held 60), so
fight delays in frames spread 14-18 around 14 steps.

### Fixed or adaptive

Both XBAND games: measured once when the session opens, then fixed. The game slows rather than raise the delay.

- The library keeps, next to each other: a round-trip byte in ticks, and a queue byte. Last Bronx at 0x060BC243 /
  0x060BC248, Die Hard (library relocated to 0x060CF900) at 0x060CFB43 / 0x060CFB48:

  | session | round trip | queue | measured steps |
  |---|---|---|---|
  | LB 14400,15 | 16 | 9 | 10 |
  | LB 14400,90 | 32 | 16 | (no play) |
  | DH 14400,15 | 14 | 8 | 9 |
  | DH 14400,60 | 26 | 14 | 15 |

  queue = round trip / 2 + 1 (LB 14400,90 is 16, not 17, and the byte before the round trip went 02 -> 04), and the
  delay is queue + 1 steps, for both games: about the one-way time plus two steps. Watched every frame through
  DH's 14400,60 spell, the round trip and queue bytes never changed.
- Both games use the same queue rule in steps although Die Hard steps at 30 Hz, so Die Hard's delay in time is twice
  Last Bronx's on the same line. The bytes `02 01` in front read like XBOpenSession(2 bytes, rate 1); the call site
  was not found, so that reading is unverified. Same library code in both (identical bytes at library + 0x80C).
- Packets: 2 bytes of game data and a 2-byte CRC, one per step. Last Bronx: the pad word. Die Hard: a counter nibble
  (H7's queued witness) and the pad byte.

### Slow spell (both lines' one-way time raised for 20 s, then back)

| game | link -> spell | during | after |
|---|---|---|---|
| Last Bronx (select) | 14400,15 -> 150 ms | 25 steps/s, delay 13-35 frames | 10 again from the second press |
| Last Bronx (select) | 14400,60 -> 200 ms | 28 steps/s, 20-43 frames, two of 93 and 103 | 14 at once |
| Die Hard (play) | 14400,15 -> 150 ms | 21-23 steps/s, 22-29 frames; after ~14 s a stall, then the library's a/b/c resync, frozen 6-8 s | 30 steps/s and 17-18 frames 2 s after the spell |
| Die Hard (play) | 14400,60 -> 200 ms | 28-29 steps/s, 29-33 frames | 30 |
| Bomberman v3 | 14400,15 -> 150 ms | 60 frames/s, delay 26 (helper 25) | 11 after ~14 s, two waits of 107 and 118 frames at the changes |

A first Die Hard spell run ended on the GAME OVER screen with ~17 s frozen in resync; the players had been idle a
minute, so whether the spell or the enemies ended it is not known.

### Line ceiling on the model

Last Bronx plays at 14400,60, hangs after opening at 14400,90, and times out opening at 14400,120 and 2400,120: the
limit is latency, not bit rate (14400,120 fails like 2400,120). Die Hard plays at 14400,60 and fails at 2400,120
(14400,90/120 not run). The real calls connect at 14400 since 204d781, with a helper-measured 80-110 ms round trip.

## What the rig cannot show

- A real modem pair: V.42 retransmits, retrains, real LAPM timing and jitter; the model is a fixed one-way time.
- The relay path between the two DreamPis (localhost here, 0 ms) and real internet jitter.
- Whether the negotiation failures at 14400,90+ and 2400,120 happen on real calls, or the H9 select hang.
- The pad-read phase of a real SMPC (±1 frame here) and display latency of a real TV.
- Last Bronx's fight rate on hardware (52-58 steps/s here may be host load) and Die Hard's 30 Hz on hardware.
