# sim: the #20 lockstep simulator

A virtual-time model of a lockstep session that compares **today's host model** with the **edge-decided model**
(issue #20) under identical, seeded conditions: the same line timelines, pads, console clocks, loads and sync points
for both. No network, no emulator. Python 3.9+ and numpy (scipy for per-player delay).

```
python -m sim matrix --seats 10 --watchers 2 --minutes 20 --seeds 3 --json out.json --table out.md
python -m sim run --scenario one-bad --model edge --seed 4
python -m sim trace --modem home --minutes 5 --out home.csv        # a synthetic trace file
python -m sim twin --sim run.json --real real.json                 # a simulated session against a real one
python -m unittest discover -s sim/tests -t .                      # from the repo root, about a minute
```

`matrix` runs every scenario (all-good, home-mix, one-bad, transcontinental, pathological) for three variants:
`host` (today), `edge`, and `edge@host` (edge-decided held to today's mean delay for the same seed). It prints a
comparison table and writes every run plus the aggregate as JSON. `--jobs N` runs seeds in N processes; the
default is 1.

Everything in `scenarios.py` is **synthetic, not measured**: plausible guesses until lab mode's traces replace them.
The numbers compare the two models under the same conditions; they do not predict a real session.

## What is modelled

**Lines** (`lines.py`). Each direction of each leg is a timeline of per-packet one-way delays, resampled onto a
60 Hz grid (sample and hold, looped if the run is longer than the trace):
- the modem leg, Saturn to its own helper and back: 1440 B/s (14400 8N1), in order, and never faster than that
  rate, so a resend buffer that drains after a spike arrives back to back;
- the internet leg, every helper to every other helper, each direction on its own: no rate cap, may reorder.

A packet that repeats a frame until it is acknowledged (helper to helper in both models, and the edge model's up
leg) gets through in the first grid slot whose packet is not lost.

**Consoles.** 59.825 Hz (the Saturn's measured field rate, S0FF11EF), each off by up to `--ppm` (50). A run's pad goes up when its step starts; the step then
waits for its bundle, in whole fields. At a sync point (a round end, every 90-150 s) every console loads for its own
time, then sends the sync pad until every port shows it.

**Downlink into a Saturn** (`metrics.Downlink`, both models): never more than 16 bytes in any 1.5 fields (helper
`LS_FIFO_WIN_S`; the window halves with `--reads 2`), down the modem line, into the 16-byte FIFO the hook reads on
its own field grid. More than 16 bytes between two reads overruns it and that packet is lost. This is pessimistic
while a console waits, since the hook then polls continuously.

**Today's model** (`host_model.py`, from `helper/sbhelper.py` `Lockstep`, `LsRelay`, `LsFeed` and design.md).
Player 0's helper hosts and bundles frame f once every seat's pad for it is in (at a sync point, every watching
console's too). The delay starts at `LS_DELAY` (4), rises to the largest new ask (`ceil(rtt x fps) + 3`, rtt from
the bundle being sent to its wait ending) by repeating a bundle, and falls by LEAD (the fewest bundles every hook held
over 300 runs, less 2) by leaving out a pad frame equal to the bundle before it, put back with a 10-80 s backoff. A
lost bundle goes back once it was sent `max(0.4 s, 2.5 rtt)` ago, or at once when the Saturn's rx error count rose,
on the hook's stall repeat (~0.5 s). An up-leg gap takes the pad of the run before. A dropped call costs everyone
until the helper sees its Saturn silent for 1.5 s. The constants are checked against the helper's in the tests.
Left out: the pace-setter rule (`LS_PACE_STALLS`), the floor from quick consoles' asks, every-5th-run hooks, and the
fixed and breaks delay modes. Asks reach the host in one batch per bundle.

`host+loop` (not in the default matrix: `--variants host,host+loop`; `edge@loop` holds edge-decided to its mean delay) is today's model with the ask over the whole
loop, as in switchboard's `aether-delay-ask`: `ceil((q + rtt) x fps) + 3`, where q is the 95th percentile of the
console's last 600 bundles' times from its pad reaching its helper to the bundle that plays it coming back (less its
lead on the last player's pad in at the host; a pad in before a load counts no loop). A watcher never moves the
delay: neither its asks nor its LEAD count. `--delay-cap N` stops today's delay at N frames.
Nor does a watcher hold a sync point (switchboard aether-watcher-detach): the release is decided from the players
alone, and a watcher whose pad for the release frame is not in by then is detached for the rest of the session
(`watchers_detached`). `host+loop/wait` is host+loop without the detach (a sync point still waits for every
watcher), so the two on the same seeds isolate it: `--variants host+loop,host+loop/wait`.

**Edge-decided** (`edge_model.py`, #20 as agreed at 14:44Z):
- each seat's helper fixes its seat's input at the frame's deadline: the next change its Saturn sent in time, else
  the pad it last decided (an idle pad once its Saturn has been silent 1.5 s). A late change takes the next open
  frame, one change a frame, in order, so no press is lost;
- the decided value goes to every other helper directly, repeated until it gets through;
- a console waits only for the internet leg, plus its own modem;
- pacing: a player more than half a field behind the schedule makes every helper hold one frame, at most one a
  second; a console ahead of it holds itself a field, at most one a second;
- watchers are receive-only, 1.5 s behind, and never a wait-point.

Choices the thread leaves open, modelled one way (see the questions on the PR):
- the deadline is anchored to a schedule every helper shares (NTP-synced): `S(f) = S0 + f/FIELD_HZ + holds`, deadline
  `S(f) - H`;
- at a sync point the schedule waits for the slowest **player's** load (those holds are free, since every player is
  on a load or wait screen); a late watcher skips the wait frames to catch up (`LS_FREEZE` proof pending);
- the fixed delay is `ceil((P + half a field) / field)` from the first `calib_s` (60) seconds: P the `edge_path_q`
  (0.995) quantile of a press's whole path as it happens (up leg, internet leg to its worst receiver, the sender's
  measured FIFO window wait and bytes, down leg, the read), the median seat's. Not each leg's tail summed: that
  stacked three independent tails (#20 S0FF11EF). The deadline's lead H takes its share of the delay as U (the
  modem-up budget) and H (the internet budget plus the modem-down budget, each the `--edge-q` (0.999) quantile)
  share their sum. With a delay forced (`edge@host`), U and H share it in the same proportion;
- the up leg repeats a change until the console sees it in a bundle (`edge_up_repeat`; off, a lost up packet's run
  is never seen, as today);
- the down stream is change-coded (`wire.change_size`, an assumption until lsnet.h's wire 2 exists): a 4-byte
  header per packet, then one byte per frame with changes and one byte per changed button (reaching or leaving the
  sync pad: one), and each packet repeats the last `--edge-k` (2) frames' changes. A longer burst goes back on the
  hook's next up packet.

**Per-player delay** (`--variants ...,edge+pp,edge+pp/med`; `delays.py`, R11's requirement on #20 at 19:03Z). Seat i's
press at its run n plays at frame n + d_i, and console c plays frame f at S(f) + o_c, its own wall-clock offset. Seat
s's press has to reach console c (up s's modem, helper s to helper c, down c's modem: L_sc) in time:
`d_s T + o_c - o_s >= L_sc + theta`, and its own press back on its own console: `d_s T >= U_s + DN_s + theta`. The two
directions of a pair add up to R11's `d_i + d_j >= RTT_ij` (the full loop, both ways). From the calibration window's
budgets (each seat's own modem up and down, each pair's internet leg; the same `--edge-q` quantile) the simulator
**solves** for integer d with `scipy.optimize.milp`: the least sum of d_i (the average delay a player feels), then,
among those, the least largest d_i. The largest alone is degenerate: the farthest pair fixes it and leaves every other
seat's d free, so it does nothing for the near players; the sum puts the cost on the long paths. The internet leg is
split half each way (only round trips are measurable, as agreed); with that split the pair constraints are enough,
and the smallest offsets come from longest paths over the difference constraints. Each seat's helper then decides at
its own deadline `S(f) - h_s`, early enough for its value to reach every player console in time. Pacing, sync-point
loads and watchers (who run 1.5 s behind the latest console) use each console's own offset. `edge+pp/med` gives every
seat the median seat's modem budgets, so only the internet legs differ: it separates geography from modem quality.
Per-seat results (each seat's d_i, offset and lead, pauses, stalls, moved presses) are in each run's JSON
(`edge_per_player`, `per_seat`).

**Geography** (`--scenarios us-geo`, not in the default matrix): 2 consoles on the US East Coast (New York, Boston),
1 Central (Chicago), 1 West (Los Angeles), seats 0-3 in that order. Each city pair's internet floor is half its average
round trip from WonderNetwork's published city-to-city pings (`scenarios.CITY_RTT_MS`), each home's access on top as in
every scenario, and the home-mix modem legs. Synthetic until RIPE Atlas timelines replace it.

## Metrics

| Field | Meaning |
|---|---|
| W1 | bytes arriving into each Saturn per field (the field its last byte lands in, so up to 24): mean, p99, max; the budget is 16 per 1.5 fields |
| W2, stalls | a step that waited a field or more; consecutive waits within 3 fields are one episode |
| pauses | an episode of `--pause-ms` (100) or more, per 10 player-hours |
| W3 | presses (a button going down) played after the run they were meant for, by 1 frame or more; lost presses |
| W4 | watcher-caused player delay. Today: time the host held a bundle for a watcher at a sync point, per session-hour (every player waits it), plus delay frames raised on a watcher's ask. Edge: every player's run times with the watchers and with none must be identical; the matrix asserts it |
| W5 | frames the schedule held for a late player, per session-hour; players' own one-field holds are counted apart |
| W6 | every console's digest of the frames it played, every 600 frames, must agree; a run that differs, or plays a frame before its inputs, raises |
| W7 | each episode's leg: the modem leg, the internet leg, or (today) clock drift. A heuristic: the first hop whose excess over its median still misses the step; a stall passed on from another console takes that console's leg. "From another player's line" counts pauses whose cause was another seat's |

## Files

**`simtrace 1`**, one direction of one leg:

```
# simtrace 1
# leg: modem
# dir: down
# rate_Bps: 1440.0
# order: fifo
# base: variation
# rtt_min_ms: 92.0
# drops: 120.000+30.000
# source: lab session S0001234, console A
t_ms,delay_ms
0.000,3.210
16.683,
33.366,2.950
```

- `leg`: modem or internet; `dir`: up, down, or a>b between helpers.
- `rate_Bps`: a serialisation cap (`none`: no cap); `order`: fifo (never reorders) or free.
- `base`: absolute one-way delays, or `variation` over the direction's own minimum, with `rtt_min_ms`.
- `drops`: dropped calls, start+length in seconds; the console leaves the session.
- An empty delay is a lost packet.

The modem leg has no common clock between a Saturn and its helper, so lab mode reports each direction's variation
and the round-trip minimum; `base: variation` takes that as it is and splits the minimum half each way, labelled
uncalibrated. Internet legs are NTP-mapped one-way delays (`base: absolute`).

**`simpads 1`**, a recorded pad stream: `# seats: N`, `# width: 1|2`, then `seat,run,pad` (hex) at each change.
Without one, pads are synthetic: d-pad and face-button presses with exponential gaps and log-normal holds
(`pads.DEFAULT_STATS`).

**Synthetic profiles** (`lines.synth`): `base_ms`, `jitter_ms`, `jitter_corr`; `spikes {per_min, ms, len_ms}` (a
queue that fills at once and drains); `loss {p, burst}` (bursty); `periodic {every_s, ms, len_ms, loss}`;
`reorder {p, ms}`; `drop {at_s, len_s}`.

## The twin check

`twin.twin_check(sim_summary, RealSummary)` compares a simulated session with the real one it models, field by
field (`twin.FIELDS`: W1-W7, the delay, overruns), and reports each deviation against its tolerance and every field
missing on one side. `RealSummary.from_lab` waits for lab mode's log format; until then the real numbers are given
as a JSON object keyed by those ids.

## Speed

About 14-17 simulated player-minutes a second per model on one core (10 seats + 2 watchers); a million
player-minutes is about 17-20 core-hours, so use `--jobs`. The edge model has almost no feedback and could be
vectorised per second of play if one core has to do more.
