# Simulated-time bench (rig/simtime.py)

A lockstep room where every part runs on one virtual clock: headless Beetle consoles, the phone line and the Saturn's
own modem, the helpers, the network between them, and the bots. Nothing sleeps, so a run goes as fast as its Beetles
can emulate, and the same scenario gives the same bytes every time.

```sh
/usr/bin/python3 rig/simtime.py discs            # once: both hooks built here, Death Tank's plain disc
/usr/bin/python3 rig/simtime.py quick            # every change: Death Tank, 3 seats, 14400,15, 60 s (~1 min)
/usr/bin/python3 rig/simtime.py full             # before shipping: the matrix (FULL in simtime.py)
/usr/bin/python3 rig/simtime.py run OUT --game bomb --seats 10 --line 14400,15 --secs 600 [--helper PY]
/usr/bin/python3 rig/simtime.py compare OUT REF  # against a real-time rig/bomb10.py or rig/lsroom.py OUT
```

Every row of every table names its link model (`14400,15` is 14400 bit/s LAPM frames, 15 ms one way).

## What runs, and what stands in for what

| Part | In the real-time rigs | Here |
|---|---|---|
| Saturn | Beetle in `dlink.py`, paced to 59.94 fields/s of wall time | the same core and frontend (`simprobe.py` = `beetle_probe.py` + two lines), one process per console, one field per request, unpaced |
| Saturn's UART | `emu/modem.py` (the kit's 16550) | `rig/simmodem/modem.py`: the same model with the hook's hot registers on a short path; `SIMTIME_SLOW_MODEM=1` turns it off, and the two give byte-identical helper logs |
| The Saturn's modem to the UART | `dlink.py` hands each field the bytes that reached the modem by the field's start (at most two fields' worth), one character apart | `--deliver exact` (default): each byte one character after the previous one, from the moment it arrives; `--deliver rig`: dlink's per-field hand-over, to reproduce the rig (below) |
| The daemon between line and helper | NLB's `SaturnPort` on dlink's fd-less Wire: a read with nothing waiting sleeps its 50 ms timeout, so the Saturn's bytes reach the helper in batches (`rig/daemonpoll.py` measures it: reads 53-55 ms apart, 3.3 packets each, on this Mac under bench load) | `exact`: nothing (a DreamPi reads a real serial port, the MiSTer's daemon selects on the HPS fd); `rig`: a read every 54.5 ms on Beetle seats |
| Phone line | `emu/modemline.py`, ticked every 1 ms of wall time | the same class; frames formed at the instant the line is free (its `form()`), arrivals booked as events |
| Helper | `helper/sbhelper.py` as a process per seat, behind the MiSTer daemon copy (NLB) and TCP | the same module in this process (`Links`, `Rooms`, `Lockstep`, `Helper`, `Companion`), driven as `Server.step` drives it: woken by a datagram, by its Saturn's bytes, or by its own `next_due()`; whatever arrives at one instant is read in one wake |
| Network between helpers | 127.0.0.1 UDP, a local matchmaker | `helper/tests/test_lobby.py`'s simulated internet (each helper its own public address, the measured matchmaker), datagrams 0.5 ms one way (`peer_ms`) |
| Bots | `rig/botround.py` + `rig/hookbot.py` on the wall clock | the same `HookConsole` (its parser, packets, UART and line), its play loop as events (a field every 1/59.94 s, a FIFO poll every 2 ms while it waits) |
| Room | the companion page over HTTP | the same `Companion.act` calls: SAT1 creates, picks the game, the rest join in order, SAT1 starts |
| Front stage | the disc's switchboard dials, takes START, says GO, boots the game | not run: the helper gets GO directly; the console boots a disc whose hook gets START's seeds as the switchboard leaves them (below) |

Death Tank boots a `mkdt.py --plain` disc (the stock image, the hook built in this checkout, the system IP); its
seeds go in the hook's mailbox once the hook is in RAM, as `rig/lsharness.py` does. Bomberman boots its stock image
and gets the hook, START's seed and the two 0KRNL literals put in RAM once 0KRNL is in (`patches/bomberman/harness.py`'s
way, with the UART hook), the modem's scratch register reading open bus until then so the US disc's NetLink launcher
boots the game instead of its menu. Both hooks built here are byte-identical to the ones in the installed SBTANK and
SBBOMB. The UART is left as the switchboard leaves it: sbc.h's SB_UART_DIVISOR, DCD up.

Drivers: Death Tank's Beetle seats play `rig/dtplay.py`'s pattern by field from the hook's arrival (as `lsroom.py`
runs it), bots `botround.py`'s tank mode; measured from GO. Bomberman's SAT1 taps `bomb10.py`'s MENU and AFTER_SELECT
by its hook's run, the others take its select and idle modes, then every pad is busy (`lsbots.busy_pad`, `macemu.py`'s
2-field step on Beetle seats) and the measuring starts, as `bomb10.py`'s p1. `SIMTIME_BOMB_FLOW=story`: SAT1 takes
Normal Game's 2 PLAYER GAME instead (`Bomberman.STORY`), and every pad is busy in stage 1-1.

`SIMTIME_SHOT_RUNS=R,...` takes a screenshot on every Beetle when its hook's run first reaches each R
(`<seat>/beetle/sat/rNNNNNN.png`), and `SIMTIME_RUN_PEEK=ADDR:N,...` reads that RAM in the same field (meta.json,
`run_log`), so consoles can be compared at the same run.

The numbers come from each helper's own 10 s lines, parsed by `rig/bomb10.py`'s parser, so the sim and the real-time
rigs are read by the same code.

## How the clock works

Each Beetle has run up to its own time `c`; the event queue (helpers, network, bots, line arrivals) has run up to `p`.
A byte pushed onto a line at `t` cannot arrive before `t + L`, where `L` is one byte's frame plus the one-way delay
(19.4 ms at 14400,15; 64.4 ms at 14400,60). So:

- a Beetle may run its next field `[c, c + F]` once `c + 1.25 F <= p + L` (every byte that reaches its UART in that
  field is already booked; the worker's modem holds any booked past the field's real end);
- the queue may run to `min(c) + L` before the fields come back (nothing those fields send can arrive sooner).

With `2F < 2L` (any line whose one-way delay is above about 4 ms) every Beetle runs every step, all in parallel, and
nothing is approximated. When no Beetle may run, the earliest runs anyway and every byte booked too late for it is
counted ("clamps" in the report); a run with clamps is not exact, and says so. Consoles start at golden-ratio phases
of a field from GO, so their fields are not aligned (real consoles' are not).

Determinism: helper ids, keys and session ids come from a seeded generator (`--seed`), `random` is seeded, and the
process runs with `PYTHONHASHSEED=0`; the event queue breaks ties by insertion order. Two runs of one scenario give
byte-identical helper logs (checked: the fast and slow modem runs above, run in separate processes).

## What it cannot see

Simulated time removes everything the wall clock does to a run. These stay real-time-only:

- **CPU starvation.** A real-time Beetle whose field takes longer than 16.7 ms of wall time falls behind; a helper
  that is descheduled answers late. Here neither happens: a Beetle field takes as long as it takes, and a helper
  answers at the instant its input arrives. The hook's wait loop polls the UART through a Python callback per read,
  so a waiting Beetle field costs several times a normal one; in real time that cost lands on the wall clock (the
  rig's "emulator N fields/s" line), here only on the run's length.
- **The real MiSTer** (and any real Saturn): its core, its daemon's 1200 us pacing, its own field timing (it runs
  Bomberman's battle a little slower than Beetle, which set the 10-seat room's pace). It stays a real-time seat;
  in a sim run a bot takes its place.
- **Wall-clock jitter in the rigs**: dlink's steps drifting off their 59.94 Hz grid and catching up, its 1 ms line
  ticks, sleeps overshooting under load, the GIL between dlink's threads, the bots' 2 ms polls landing late, loopback
  latency. `--deliver rig` models the rig's fixed mechanisms (the per-field hand-over and stamping, the daemon's
  read period) at their nominal times, not their jitter.
- **The front stage**: dialling, the switchboard's HELLO/POLL/START/GO, the shared save, a Satiator image boot.
- **The emulator against hardware**: everything here is Beetle, as in the Mac rigs.

## Validation against real time

`compare` lines a sim run up against a real-time OUT by seat kind (Beetle seats, bots) and phase, each metric the
median over that kind's seats. Tolerances: frames/s +-2; delay (top of the phase's range) +-1 frame; down and up B/s
+-10% (at least 10); rx errors and go-backs per 10 min +-50% (at least 5); desyncs exact.

The references are the real-time runs that used the same helper file as the sim run: `/tmp/rg-dt7e` (rig/lsroom.py,
Death Tank, 2 Beetle + 5 bots, regress-640's helper `rg640-h-cap5.py`), `/tmp/b10-q2-new` and `/tmp/b10-after3`
(rig/bomb10.py, Bomberman, this checkout's helper, sessions 2CE7E1D9 and 24E0E1F1 of commit 61786a4). The sim ran
`--deliver rig`. "rt" is real time; a cell is rt / sim.

| Game, seats | Phase, link model | Seats | frames/s | delay (most) | down B/s | up B/s | rx err / 10 min | go-backs / 10 min | desyncs |
|---|---|---|---|---|---|---|---|---|---|
| Death Tank 7 | 600 s, 14400,15 | Beetle | 60 / 60 | 11 / 10 | 267 / 290 | 420 / 419 | **67 / 13** | **63 / 14** | 0 / 0 |
| | | bots | 60 / 60 | 11 / 10 | 264 / 288 | 420 / 435 | 0 / 0 | 0 / 0 | |
| | 480 s, 14400,60 on P2, P4, P7 | Beetle | 60 / 60 | 17 / 16 | 273 / 281 | 419 / 419 | **43 / 1** | **35 / 1** | 0 / 0 |
| | | bots | 60 / 60 | 17 / 16 | 272 / 281 | 420 / 439 | 0 / 0 | 0 / 0 | |
| Bomberman 2 | 240 s, 14400,15 | Beetle | 60 / 60 | **11 / 9** | **156 / 224** | 360 / 359 | 2.6 / 0 | 1.3 / 0 | 0 / 0 |
| | 240 s, 14400,60 | Beetle | 60 / 60 | 15 / 14 | **163 / 201** | 360 / 359 | 0 / 0 | 0 / 0 | 0 / 0 |
| Bomberman 10 (rt: R11 the MiSTer in P10; sim: a bot) | 600 s, 14400,15 | Beetle | 50 / 50 | 11 / 10 | 299 / 308 | **340 / 304** | **16 / 0** | **10 / 0** | 0 / 0 |
| | | bots | 50 / 50 | 11 / 10 | 296 / 308 | 320 / 332 | 0 / 0 | 0 / 0 | |

Bold: outside the tolerance. What each one is:

- **Beetle seats' rx errors and go-backs** (Death Tank, Bomberman 10): the rig's. The bots, which have no dlink, are 0
  in both. dlink hands each field what arrived since its last step, and its steps drift off their grid and catch up,
  so a field can get two sends at once (61786a4 already put the Beetles' remaining rx errors down to the rig); `rig`
  models the hand-over at exact field starts only. The real-time count itself varies five-fold between runs of one
  rig: 12 and 9 in rg-dt7d against 65 and 67 in rg-dt7e.
- **Bomberman 2: down B/s, and the first phase's delay.** The real-time bundles reach the Saturn in bigger bursts:
  its helper's "bundles held" ran 1-5 against the sim's 1-3, so its spans cover more frames (fewer bytes) and its
  delay settles higher. Wall-clock jitter on top of the daemon's read period; with 7 and 10 seats, where more pads
  change, down B/s agrees within 10%. The real-time delay was 9 until a 45-51 frames/s dip at frame ~13000 and 11
  after; the sim's stayed 9.
- **Bomberman 10: Beetle up B/s.** Not the same room: in real time the MiSTer was the slowest console and the Beetles
  waited on it (2692-3294 waits each, every wait two more packets up); in the sim a bot holds that seat and the
  Beetles are the slowest (0-5 waits). bomb10's second phase is left out: in real time the battle had ended and the
  Team battles that followed ran at 60 frames/s; the sim's script stays in its battle at 50.

Death Tank 2 seats has no real-time run with this helper: the bench was in use by another worker throughout.

## What the rig adds (sim exact against sim rig, same seed)

| Game, seats | Link model | delay (most) | round trip, ms | down B/s |
|---|---|---|---|---|
| Bomberman 2 | 14400,15 | 5 exact / 9 rig (rt 9-11) | 54-59 / 80-103 (rt 98-119) | 262 / 224 (rt 156) |
| Bomberman 2 | 14400,60 | 11 / 14 (rt 14-15) | 119-131 / 161-179 (rt 170-195) | 262 / 201 (rt 163) |
| Death Tank 2 | 14400,15 | 8 / 10 | 59-60 / 89-120 | 267 / 160 |

The daemon's 54.5 ms read on the Mac rig's Beetle seats costs two to four frames of input delay at 14400,15. A real
Saturn's call has no such wait (a DreamPi reads a real serial port; the MiSTer's daemon selects on its fd), so the
rig's Beetle seats overstate the delay a real Saturn would get.

## Found with it

Death Tank, 7 seats (2 Beetle + 5 bots), this checkout's helper, `--deliver rig`, seed 1: the room freezes for good
at frame 4321 (virtual 170 s), every run of it, the same way. SAT1's hook waits for bundle 4309 (0xD5); the host
goes back every second and resends the same window, which ends with a span its hook rejects (`A7 E0 01 A9`: frame
0xE0 is not the one it waits for). Its parser is then in state 0 at that span's check byte, 0xA9, which is RESET:
state 9. The next resend starts `A5 D5`, and state 9 takes any byte that is not 0x52 as the end of a failed RESET
and drops it, so the A5 that starts bundle D5 is never seen as a SYNC. The window does not change while the room
waits on this seat, so neither does the outcome. All six hooks under patches/ have this parser; the bots'
(rig/hookbot.py) has no RESET state, so a bot never shows it. regress-640's helper (cap5) sent different bytes and
played the same scenario through. Reproduce:

    SIMTIME_TRACE=1 SIMTIME_PEEK=06002200:40 /usr/bin/python3 rig/simtime.py run OUT --game dt --seats 7 --secs 160 \
        --deliver rig        # OUT/trace.json: SAT1's hook state at 06002200 per field, and every call's bytes

Fixes to weigh (not made here): the hooks re-examine a byte that ends a failed RESET as in state 0 (new discs); or
the helper starts each go-back with a byte no parser state takes (no new discs).

## The full matrix (`--deliver exact`, this checkout's helper, seed 1)

| Run | Phase, link model | Seats | frames/s | delay | down B/s | up B/s | rx err / 10 min | go-backs / 10 min | desyncs |
|---|---|---|---|---|---|---|---|---|---|
| dt2 | 600 s, 14400,15 | Beetle | 60 | 5-8 | 267 | 418 | 4 | 3-4 | 0 |
| dt7 | 600 s, 14400,15 | Beetle | 59 | 6-9 | 321 | 417 | 117 | 70 | 0 |
| | | bots | 59 | 6-9 | 319 | 554 | 0 | 0 | |
| | 480 s, 14400,60 on P2, P4, P7 | Beetle | 57 | 8-13 | 318 | 408 | 121 | 68 | 0 |
| | | bots | 57 | 8-13 | 310 | 493 | 10 | 5 | |
| bomb2 | 240 s, 14400,15 | Beetle | 60 | 5 | 262 | 360 | 0 | 0 | 0 |
| | 240 s, 14400,60 | Beetle | 60 | 10-11 | 262 | 360 | 0 | 0 | 0 |
| bomb10 | 600 s, 14400,15 | Beetle | 51 | 6-8 | 314 | 306 | 0 | 0 | 0 |
| | | bots | 51 | 6-8 | 314 | 340 | 0 | 0 | |
| | 480 s, 14400,60 on P2, P3, P6, P9 | Beetle | 50 | 10-12 | 313 | 303 | 0 | 0 | 0 |
| | | bots | 50 | 6-12 | 313 | 341 | 0 | 0 | |

dt2's 4 rx errors per seat all fall in the first 30 s (the title and PLAY GAME's CD waits, when the hook does not
step). dt7's Beetle seats lose bytes from the first minute to the last (110 and 140 fields with a loss, 1-16 bytes
each). Seven two-byte pads make bundles of up to 19 bytes against a 16-byte FIFO the hook reads once a frame; that
is the likely cause, not checked. The bots, which read theirs every field, lose none on 14400,15.

## Speed

End to end, the same scenario (setup, menus, the measured phases), while the other worker's real-time bench ran on
this Mac (2 Beetle consoles, bots, helpers) and, for the two long runs, a second sim beside it:

| Run | Real time (wall s) | Sim (wall s) | Speed-up |
|---|---|---|---|
| Bomberman 2, 480 s measured | 657 | 273 | x2.4 |
| Bomberman 10, 1081 s measured | 1264 | 797 | x1.6 |
| Death Tank 7, 1080 s measured | 1111 | 829 | x1.3 |
| quick check: Death Tank 3, 90 s of session | - | 47-49 | x1.9 of its session |

The ceiling is one Beetle's own speed (about 197 fields/s alone on this Mac, x3.3) when every Beetle has a core
and the helpers fit in the rest. A waiting hook polls the UART through a Python callback per read, so waiting fields
cost several times a normal one. The bigger gain is that sim runs do not need the bench: any number run beside it and
beside each other, each giving the same answer every time, so an A/B is one run per side.

## The NAS as a sim host

UGREEN DXP4800 Plus: Pentium Gold 8505 (1 P-core with 2 threads, 4 E-cores; 6 threads), 7.7 GB (4.1 GB available,
2.3 GB of swap in use), Docker 29.6, Python 3.11 on the host. Measured with a pure-Python loop: alone 0.22 s (the
Mac's P-core under load: 0.22 s, Python 3.9); six at once 0.26 s on one thread and 0.43-0.53 s on the other five.

What it would take, without installing anything on the host: a container with gcc to build the kit's core-source as a
Linux `.so` (rig/smpccore.sh's patch applied; that script is macOS-only: `sed -i ''`, the dylib name), Python 3 with
Pillow (worker_probe imports it), the BIOS, the switchboard checkout, the plain Death Tank disc and the stock
Bomberman image (both on the NAS already). SIM_CORE and RIG point the workers at them.

Rough throughput, untested: the emulator core is C and branchy, so per thread expect roughly half the M5's speed on
the P-core and a third on the E-cores, about 60-100 fields/s per Beetle. A 2-Beetle run (two emulator threads, one
coordinator) would go at about real time to x1.5; two such runs at once fill its six threads, about as much as one
run on the Mac. Worth it for overnight matrices beside the Mac, not to make a single run faster.
