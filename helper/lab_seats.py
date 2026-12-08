"""S5, the #20 wire with 2 real Saturns, and S4's helper-side streams (#20 data list W1-W7, C1, C2).

S5 (a SEAT raw window) runs two seat configs (#20, 19:03Z): 10 seats (2 real + 8 virtual: seats 0 and 1 are the two
real consoles, A and B, and with no lab peer seat 1 is virtual too; seats 2-9 are virtual, each replayed from a line
trace; seat 9 is a watcher on a slow profile: its pad is idle and nothing ever waits for it, W4 must be 0) and 4 seats
(2 real + 2 virtual, no watcher). The disc hashes all 10 of lsnet's seats every run whatever the config (labseat.c's
apply_run), so a 4-seat window's seats 4-9 are 0 in the helper's hash too.

Each config runs with the input delay three ways on the same lines (#20, 22:58Z; R11's 21:59Z on #28: the room's
RO_DELAY modes, no new setting): "adaptive", then "fixed" at 12, then "fixed" at 15. Fixed N here is the delay held at N
for the whole window (the room's DM_FIXED instead freezes a measured delay; the lab compares against a set N, as
agreed). Adaptive runs the room host's own decision, sbhelper's Lockstep._adapt_delay itself (HostModel: R11's step 1
review, so the model cannot drift from the system measured), on the lab's timeline for two consoles, A and B (the
virtual seats ask for nothing). What it is fed stands in for each console's LsFeed.link() and the host's counters:
  - need, waits, wait_run (#28's loop ask): every released run r gives a loop sample, the delay that would have
    brought r to the console in time (its release less its sample's time on the console's timeline, plus the modem
    round trip, in fields). A wait is one the console reports (its LS_STALL for a run, over when its next run comes
    in: R11's step 2 review, as the hook's waits reach main's host in D_LS_IN), dated by that run; only a wait
    remeasures its ask: the 95th percentile of the last LS_LOOP_RUNS samples plus LS_DELAY_MARGIN (0 before its
    first). A run the helper predicted late (released after its due time) is not a wait: the console's queue may
    cover it; how often the prediction and the console disagree is counted apart (pred_late_no_stall,
    stall_not_pred_late). B's wait_run is its own console's (its report);
  - the stall count (the host's _stalls_of): the waits the console reported, a running count; the last-in count (the
    relay's last): runs whose row the helper waited on and that console's value completed;
  - held, held_from (LEAD): the fewest spare fields over the last LS_LOWER_RUNS runs since the last delay change, + 1
    (a bundle held is a field to spare), once that many runs are in; the queue: the disc's LS_QN (32), so the cap is
    DELAY_CAP;
  - the modem round trip (R11, #20 22:01Z): a window starts from the modem leg's round trip as measured all session
    (lab_stamps: the median of its last RTT_RECENT_N PONGs and LINE echoes; else the last LINE step's
    median; else RTT_S), and every wait of the console moves it as the host's _waited does: the wait's time from our
    send of its bundle to the console's next run in, smoothed 0.8/0.2, the lower of the two after LS_RTT_STALE_S;
    the spike rule (#34) keeps a wait over LS_SPIKE_X round trips out of it until such waits have gone on
    LS_SPIKE_S (a slow line, then). The loop samples are not filtered, as the host's are not.
B's LAB_SEAT datagrams carry what A cannot see (B's report): its waits and its last wait's run, its late runs (over its
last LS_LOWER_RUNS, and a running count), and its LEAD (held, held_from). It starts at LS_DELAY.
A change takes effect DELAY_AHEAD runs past our console's run, so both consoles change at the same run: lab console A
(the lab host) decides, from its own asks and B's, and the schedule rides in every LAB_SEAT datagram to B with A's
pads; B sends its ask back in its own. Each of A's datagrams also says how far its schedule is fixed (the horizon: A's
console's run + DELAY_AHEAD, where its next change could begin) and B releases no run at or past it, as the game's
host makes a change at the next frame it bundles and no console plays a frame it has not bundled (LsRelay.add_delay).
A console that runs ahead of the host's by more than DELAY_AHEAD waits for it (our pair, run27: B 73 runs ahead had
released rows a change then took back, delay_late, and the two consoles' hashes differed from there on). A raise repeats the row before it for the runs added (no pad is sampled for
them); a lowering skips the samples it takes out. Every seats log row carries the step's seats, mode and delay.

Inputs are decided by each seat's owner at a deadline (edge-decided, #20):
  - the console's timeline is the lower envelope of (arrival - run x T) of its own up packets over the last 2 s, so
    it carries the up leg's floor and follows a console that stalled (each slip is logged);
  - a seat samples its pad for run n on that timeline and it plays at run n + DELAY;
  - its owner decides it at n + JITTER fields: a pad that reaches its owner later (a virtual seat: its trace's up leg
    over that trace's floor) is moved to the first run whose deadline it makes (W3: moved one run, or more);
  - the decided value then crosses the internet leg to every helper; a helper releases run r's bundle to its Saturn
    once every player seat's decided value for r is in (never the watcher's);
  - run r must reach the console by its timeline's r less the modem round trip (the last LINE step's median): one
    whose last player's value came in later is late on the internet leg; a stall the Saturn reports on any other run
    is the modem leg's (W7), a run the console's queue held (QUEUE runs ahead of its run) included: with a round trip
    over QUEUE fields those stalls come by construction, and the step's start row says so (queue_short). Pacing (W5): a helper whose Saturn runs ahead of the other console holds one run, at most once a
    second; our console's own slips are logged beside it.
The stream into the Saturn is lsnet.h's wire 1 as the hooks take it (sbhelper's ls_down for 10 seats, 2-byte pads,
ls_pad_reset after each), sent no faster than the console reads it (16 bytes a read, 1 or 2 reads a field). A bundle
the console still asks for (LS_STALL) LS_NAK_S (or LS_NAK_RTTS round trips) after it was sent was lost on the modem leg
(an overrun drops what the FIFO holds; lsnet.h then skips every bundle of another frame): the helper goes back and
sends it and the runs after it again, from the row before it, as the room's lockstep does (R11's rerun, #20 11:32Z:
with no go-back one lost bundle ended the window on silence). RESET is never sent. The helper's CRC32 of every released
row (every hash period) is W6's reference for the disc's. W6 holds each disc to its own helper only, so the two helpers
also compare their rows on the runs both released (our pair, run27: both "done" with hashes that differed from hash 1
on): each sends the lab peer its CRC at every x_block(fields) runs and at its last; the one that released more judges,
at the other's last run, and tells it. Rows that differ fail the step on both consoles; the step's end row says where.

Line traces (one file per virtual seat, the same format for every profile):
  # lab trace v1 name=<name>            comment lines start with #
  <modem_ms> <inet_ms> <loss>           one line per packet (one a field), in order; loss: - none, M lost on the
                                        modem leg, I lost on the internet leg (repaired by the next packet)
A trace shorter than the step is replayed from the top. A folder (--lab-traces) holds <profile>.<seat>.trace; any
missing one is made from the profile's seeded model (PROFILES) and written there, so a run's lines can be replayed.
"""

import bisect
import collections
import math
import os
import random
import re
import struct
import time
import zlib

import labwire as lw
import lab_session as ls

SEATS = 10                  # lsnet's seats on the disc (LS_SEATS): the 10-seat config, and the hash's row always
SEAT_CONFIGS = (10, 4)      # S5's configs: 2 real + 8 virtual (a watcher among them), 2 real + 2 virtual
PADW = 2
DELAY = 10                  # input delay in runs when a step names none (fixed)
DELAY_MODES = ("adaptive", "fixed")     # the room's RO_DELAY modes S5 runs with (fixed: held at the step's delay)
FIXED_DELAYS = (12, 15)     # the agreed comparison: adaptive, then fixed 12, then fixed 15, per config
LOOP_SAMPLES = lw.sb.LS_LOOP_RUNS   # #28: the ask is a percentile of this many of the latest loop samples (main's)
LOOP_SHARE = lw.sb.LS_LOOP_Q        # #28: ... this one (main's)
DELAY_CAP = lw.sb.LS_QUEUE2 - 2     # the hook's queue (LS_QN 32 on the disc) less 2: main's cap on a raise
DELAY_AHEAD = 60            # runs past our console's run a delay change takes effect (1 s: the other helper hears)
WATCHER = 9
IDLE = 0                   # no button: a pad's set bits are presses (labseat.c counts pad & ~prev)
BLOB_SEAT, BLOB_DECODE, BLOB_PEER = 1, 2, 3
FIELD_S = 1 / 60.0
HASH_PERIOD = 600
PACE_EVERY_S = 1.0
PACE_AHEAD = 4              # runs our Saturn holds past the slowest console before we hold one
JITTER = 1.5                # fields an up leg may vary past its floor before its pad moves to a later run
ANCHOR_S = 2.0              # the console's timeline is the lower envelope of its last ANCHOR_S of runs
RTT_S = 0.09                # the modem leg's round trip when nothing has measured it
RTT_RECENT_N = 300          # S5 starts from the median of the modem leg's last this many round trips ...
RTT_RECENT_MIN = 5          # ... when there are at least this many
QUEUE = 31                  # bundles sent ahead of the Saturn's run: SBLINK's hook holds LS_QN 32 (LS_QUEUE2 - 1)
ASK_S = 0.1                 # a run the lab peer has passed but we lack is asked for again this often
REDUNDANT = 8               # decided values repeated in each LAB_SEAT datagram
PEER_MOST = 200             # runs in one LAB_SEAT datagram at most (its count is a byte)
REPORT_FMT = ">BHhIIH"      # a LAB_SEAT's report (_report)
REPORT = struct.calcsize(REPORT_FMT)
SCHED_SENT = 4              # delay schedule entries repeated in each of the lab host's LAB_SEAT datagrams (one change
                            # at a time: only the last can be past the horizon each datagram carries)
FIFO_READ = 16
FIFO_WIN = 1.5              # fields (over the reads a field) that may take FIFO_READ bytes at most (LS_FIFO_WIN_S)
KEEP_ROWS = 64              # released rows kept for a go-back (the console holds QUEUE + 1 at most)
SLICE_ROWS = 256            # trace rows read or made between looks at the clock while S5's traces load
WARM_SLICE_S = 0.02         # the most one loop pass spends loading them (rehearsal 3: 4.6 s at once on the MiSTer)
XBLOCK = 60                 # the cross-check's CRC points: the rows' CRC at every this many runs (1 s) at least, and at
XPOINTS = 160               # its last; at most this many points (a helper reads a datagram 2048 bytes at most, and our
                            # pair's 18,000-field steps at every 60 runs, 300 points in JSON, never came: x_block)
XCHECK_SHARE = 0.5          # the cross-check passes only with at least this share of the step's fields compared (the
                            # rows both released; the disc's own floor, lab_check.SEAT_RUN_SHARE, is the same)
XCHECK_WAIT_S = 30.0        # a paired S5 step waits this long for the lab peer's rows after the later of its own
                            # window's end and the peer's last LAB_SEAT for the attempt (its window still running: a
                            # slower console ends the same fields later; run43, 54 s), within the step's budget
XCHECK_RESEND_S = 1.0       # our rows go to the lab peer again this often until the verdict is in (datagrams)
PEER_SEAT_S = 2.0           # a run that has waited this long on the lab peer's seat (its pad, or B's horizon) with no
                            # pad for it: the peer's console is not in the window, and the seat plays on as a virtual
                            # one (under the disc's 180 silent fields, 3 s). Timed from that run's first wait, not from
                            # the step's start or the peer's last pad (its pads run ahead of our release)

# profile models: (modem ms mean, jitter, spike share, spike ms, inet ms mean, jitter, loss share)
PROFILES = {
    "good": (45, 5, 0.0, 0, 15, 3, 0.0),
    "typical": (55, 15, 0.02, 100, 30, 10, 0.002),
    "bad": (80, 40, 0.05, 300, 60, 30, 0.02),
    "watcher_slow": (150, 80, 0.05, 400, 200, 100, 0.03),
}


def _trace_rows(profile, seat, n, seed):
    rng = random.Random("%s/%d/%d" % (profile, seat, seed))
    m, mj, sp, sms, i, ij, loss = PROFILES[profile]
    burst = 0
    for _ in range(n):
        modem = max(5.0, rng.gauss(m, mj)) + (sms * rng.random() if rng.random() < sp else 0)
        inet = max(1.0, rng.gauss(i, ij))
        if burst:
            burst -= 1
            lost = "M"
        elif rng.random() < loss:
            lost = rng.choice("MI")
            burst = rng.randrange(0, 3) if lost == "M" else 0
        else:
            lost = "-"
        yield (round(modem, 1), round(inet, 1), lost)


def make_trace(profile, seat, n, seed):
    return list(_trace_rows(profile, seat, n, seed))


def write_trace(path, rows, name):
    with open(path, "w") as f:
        f.write("# lab trace v1 name=%s\n" % name)
        for m, i, l in rows:
            f.write("%.1f %.1f %s\n" % (m, i, l))


def _read_rows(path, rows):
    """Read a trace into rows, yielding every SLICE_ROWS lines (S5's loader runs in slices)."""
    with open(path) as f:
        for k, line in enumerate(f):
            line = line.strip()
            if line and not line.startswith("#"):
                p = line.split()
                rows.append((float(p[0]), float(p[1]), p[2] if len(p) > 2 else "-"))
            if k % SLICE_ROWS == SLICE_ROWS - 1:
                yield
    if not rows:
        raise ValueError("%s: no packets" % path)


def read_trace(path):
    rows = []
    for _ in _read_rows(path, rows):
        pass
    return rows


def _made_for_another(path, seed):
    """A trace made here from the profiles ("name=<profile> seat <n>", ours) for another session than seed: each helper
    decides the virtual seats from its own trace, so both must use this session's (900A3D3: A's from F5C2E51, B's
    its own, and the rows differed). A trace with no seat in its name (write_trace's: given, recorded) is kept."""
    try:
        with open(path) as f:
            head = f.readline()
    except OSError:
        return False
    m = re.match(r"# lab trace v1 name=\S+ seat \d+(?: session ([0-9A-Fa-f]+))?\s*$", head)
    return bool(m) and (m.group(1) is None or int(m.group(1), 16) != seed)


def _trace_job(folder, profile, seat, n, seed, out):
    """trace_for as a generator: it yields between slices of rows; out gets rows and path when it is done."""
    rows = []
    path = os.path.join(folder, "%s.%d.trace" % (profile, seat)) if folder else None
    if path and os.path.isfile(path) and not _made_for_another(path, seed):
        for _ in _read_rows(path, rows):
            yield
    else:
        f = None
        if folder:
            try:
                os.makedirs(folder, exist_ok=True)
                f = open(path + ".tmp", "w")
                f.write("# lab trace v1 name=%s seat %d session %07X\n" % (profile, seat, seed))
            except OSError:
                f, path = None, None
        try:
            for k, row in enumerate(_trace_rows(profile, seat, n, seed)):
                rows.append(row)
                if k % SLICE_ROWS == SLICE_ROWS - 1:
                    if f is not None:
                        f.write("".join("%.1f %.1f %s\n" % r for r in rows[-SLICE_ROWS:]))
                    yield
            if f is not None:
                f.write("".join("%.1f %.1f %s\n" % r for r in rows[len(rows) - len(rows) % SLICE_ROWS:]))
                f.close()
                os.replace(path + ".tmp", path)
        except OSError:
            path = None
        finally:
            if f is not None and not f.closed:
                f.close()
    out["rows"], out["path"] = rows, path


def trace_for(folder, profile, seat, n, seed):
    out = {}
    for _ in _trace_job(folder, profile, seat, n, seed, out):
        pass
    return out["rows"], out["path"]


def _sha256(path):
    """The trace file's sha256 (in the seats log, so the bundle's copy can be checked), or None."""
    if not path:
        return None
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def pad_script(seed, seat, runs):
    """A seat's recorded input: a press of one button every 20-90 runs, held 3-12 runs. [(run, pad)] changes."""
    rng = random.Random("pads/%d/%d" % (seed, seat))
    out, r = [(0, IDLE)], rng.randrange(10, 60)
    while r < runs:
        bit = rng.choice((0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11))
        out.append((r, 1 << bit))
        r += rng.randrange(3, 13)
        out.append((r, IDLE))
        r += rng.randrange(20, 90)
    return out


# The input stress step (#20 step 2, R11's 17:39Z): both real consoles in a 2-seat SEAT window on lsnet.h, each
# playing a scripted pad of rising change rates. Each level is 5 s of five patterns, a second each (single taps,
# rapid alternation, every button in turn, simultaneous presses, a hold with taps), then an idle gap; a change is any
# new pad value, so a level's rate is distinct input changes a second. The disc times each change of both real seats
# (labseat.c) and the helper reads which levels came through whole, in order and on time.
STRESS_LEVELS = (2, 4, 6, 10, 15, 20, 30, 60)   # distinct input changes a second
STRESS_LEVEL_RUNS = 300                         # 5 s a level: the five patterns, 60 runs each
STRESS_GAP_RUNS = 120                           # idle between levels: the line re-settles (R11's review)
STRESS_START = 120                              # the first change (the delay's idle runs, and a margin, before it)
STRESS_DELAY = 8                                # the step's fixed delay (a plan file can set another)
STRESS_FIELDS = 4800                            # 80 s: the script's 56 s, the delay and room for stalls
STRESS_LOG = 768                                # the disc logs this many changes a seat (labseat.c)
STRESS_PATTERNS = ("tap", "alternate", "every", "together", "hold_tap")


def _stress_values(pattern, k, seat):
    """The pattern's k-th value (0 never follows 0); seat rotates the buttons so the two seats' streams differ."""
    b = [1 << ((i + 3 * seat) % 12) for i in range(12)]
    if pattern == "tap":
        return b[(k // 2) % 12] if k % 2 == 0 else IDLE
    if pattern == "alternate":
        return b[0] if k % 2 == 0 else b[1]
    if pattern == "every":
        return b[k % 12]
    if pattern == "together":
        combos = (b[0] | b[1] | b[2], b[3] | b[4], b[5] | b[6] | b[7] | b[8], sum(b))
        return combos[(k // 2) % 4] if k % 2 == 0 else IDLE
    hold = b[11]                                  # hold_tap: one button held, another tapped under it
    return hold if k % 2 == 0 else hold | b[(k // 2) % 11]


def stress_script(seed, seat):
    """A real seat's stress input: ([(run, pad)] with (0, IDLE) first, as pad_changes takes it, [level of each change
    after that first entry]). Every entry is a new value."""
    del seed                                    # the same patterns every session (the seat rotates the buttons)
    out, levels, r, prev = [(0, IDLE)], [], STRESS_START, IDLE
    for li, rate in enumerate(STRESS_LEVELS):
        per = STRESS_LEVEL_RUNS // len(STRESS_PATTERNS)
        for pattern in STRESS_PATTERNS:
            n = min(per, rate * per // 60)
            k = 0
            for i in range(n):
                v = _stress_values(pattern, k, seat)
                k += 1
                if v == prev:
                    v = _stress_values(pattern, k, seat)
                    k += 1
                out.append((r + i * per // n, v))
                levels.append(li)
                prev = v
            r += per
        if prev != IDLE:
            out.append((r, IDLE))
            levels.append(li)
            prev = IDLE
        r += STRESS_GAP_RUNS
    return out, levels


def stress_step(lab, session, fields=STRESS_FIELDS, delay=STRESS_DELAY, name="S5 input stress"):
    """The input stress step: a 2-seat SEAT window (both real consoles, no virtual seat) at a fixed delay, with both
    seats' scripts on the disc (ours to send, the peer's to time its changes against). Its rows go out as the room's
    lockstep makes them today (sbhelper's LsRelay: a frame's bundle once every console's pad for it is in): each
    real seat's pad is taken when it comes, never decided at a deadline or moved (lockstep: S5's edge-decided model
    is the design under test, not what games run), so a late pad is a stall on the disc, in its fields."""
    label = lab.label if lab is not None else "A"
    my = 0 if label == "A" else 1
    mine = lw.pad_changes(stress_script(session, my)[0])
    theirs = lw.pad_changes(stress_script(session, 1 - my)[0])
    p = dict(wire=1, seats=2, seat=my, padw=PADW, reads=1, second_at=0, fields=fields, silence=180, blob=BLOB_SEAT,
             crc=lw.crc32(mine), period=HASH_PERIOD, stress=dict(peer=1 - my, blob=BLOB_PEER, crc=lw.crc32(theirs)))
    return ls.Step(name, 5, lw.P_SEAT, p, budget=int(fields / 60.0) + 30, raw_s=fields / 60.0,
                   blobs={BLOB_SEAT: mine, BLOB_PEER: theirs},
                   meta=dict(sync=True, profile="good", my_seat=my, seats=2, mode="fixed", delay=int(delay),
                             stress=True, lockstep=True))


def stress_tail_run(delay):
    """The first run of the stress window's idle tail: every seat's last change has played (each console ends its
    window on its own field count, so the one with fewer stalls plays on alone there, its peer seat idle either way)."""
    return max(r for r, _ in stress_script(0, 0)[0] + stress_script(0, 1)[0]) + int(delay) + 1


def stress_report(result, session, delay):
    """The input stress result of one console (labseat.c's tail) against both seats' scripts (R11's step 2 review, 3).
    Per level, each seat's changes applied, skipped (merged or dropped) or never applied, and the CRC32 checks (sent,
    and each seat's applied stream, against the scripts): no change lost. Our own seat's changes also give the press
    to effect on this console (fields from our pad read to the field it was applied) and its stalls: a change late
    is one applied more fields than the fixed delay after its read (lockstep moves no pad: runs are always the delay,
    so they are not reported). The peer seat's changes are never timed: this console has no clock of the peer's
    read. Each level is judged alone (an idle gap re-settles the line between them): clean when every change of both
    seats was applied and none of ours was late; the most changes a second is the highest clean level (None: no level
    measured; 0: none clean)."""
    st = (result or {}).get("stress")
    if not st:
        return None
    out = dict(seats=[], levels=list(STRESS_LEVELS), delay=delay)
    clean = [True] * len(STRESS_LEVELS)
    seen = [False] * len(STRESS_LEVELS)
    intact = True
    for idx, s in enumerate(st["seats"]):
        own = idx == 0
        script, levels = stress_script(session, s["seat"])
        values = [v for _, v in script[1:]]
        want = lw.change_crc(values)
        per = [dict(n=0, applied=0, skipped=0, never=0) for _ in STRESS_LEVELS]
        if own:
            for lv in per:
                lv["late"] = 0
        fields = []
        for i, (f, _runs) in enumerate(s["log"]):
            lv = per[levels[i]] if i < len(levels) else None
            if lv is None:
                continue
            lv["n"] += 1
            if f == lw.STRESS_SKIPPED:
                lv["skipped"] += 1
            elif f == lw.STRESS_NONE:
                lv["never"] += 1
            else:
                lv["applied"] += 1
                if own and f < 0xFD:
                    fields.append(f)
                if own and delay < f:
                    lv["late"] += 1
        for k, lv in enumerate(per):
            if lv["n"]:                 # measured, even with every change never applied: then not clean (F2)
                seen[k] = True
            if lv["n"] == 0 or lv["applied"] != lv["n"] or lv.get("late"):
                clean[k] = False
        ok = s["crc"] == want and s["applied"] == len(values) and not s["bad"]
        intact = intact and ok
        row = dict(seat=s["seat"], own=own, crc=s["crc"], want_crc=want, applied=s["applied"], changes=len(values),
                   bad=s["bad"], intact=ok, levels=per)
        if own:
            row["delay_fields"] = _pcts(fields)
        out["seats"].append(row)
    mine = stress_script(session, st["seats"][0]["seat"])[0] if st["seats"] else [(0, IDLE)]
    sent_want = lw.change_crc([v for _, v in mine[1:]])
    out["sent"] = dict(crc=st["sent_crc"], n=st["sent_n"], want_crc=sent_want, ok=st["sent_crc"] == sent_want)
    out["intact"] = bool(intact and out["sent"]["ok"])
    out["clean_levels"] = [c and v for c, v in zip(clean, seen)]
    out["measured_levels"] = seen
    if not any(seen):
        out["max_changes_per_s"] = None
    else:
        top = [STRESS_LEVELS[k] for k, c in enumerate(out["clean_levels"]) if c]
        out["max_changes_per_s"] = max(top) if top else 0
    return out


def stall_split(st):
    """A window's stalled runs, split (none recounted): net, the network prediction had them late; pace, it did not
    (console speed or clock drift: lockstep stalls the console ahead of the other's pace too). Step 2's smoke: pace was
    nearly all of them on two Beetles at ~49 and ~55 fields/s."""
    runs, late = st.get("stall_runs") or set(), st.get("pred_late") or set()
    return dict(net=len(runs & late), pace=len(runs - late))


def _pcts(v):
    """min, median, p95, max (None when empty)."""
    if not v:
        return None
    v = sorted(v)
    return dict(n=len(v), min=v[0], median=v[len(v) // 2], p95=v[min(len(v) - 1, int(0.95 * len(v)))], max=v[-1])


def pad_at(script, run):
    pad = IDLE
    for r, v in script:
        if r > run:
            break
        pad = v
    return pad


def seat_script(seed, seat, runs, stress=False):
    """A seat's [(run, pad)]: the stress script for the stress step, else pad_script."""
    return stress_script(seed, seat)[0] if stress else pad_script(seed, seat, runs)


def _change_at(script, runs, run):
    """The pad a script has at run, and the run that pad began (0 at most): pad_at and its walk back, by bisection
    (rehearsal 3: the linear scans grew with the run, a seat and a run at a time)."""
    i = bisect.bisect_right(runs, run) - 1
    if i < 0:
        return IDLE, run
    pad = script[i][1]
    while i > 0 and script[i - 1][1] == pad:
        i -= 1
    return pad, max(0, script[i][0]) if run >= 0 else run


def seat_tag(name, attempt):
    """The 2 bytes every LAB_SEAT datagram starts with: which step's attempt its pads are for."""
    return bytes((zlib.crc32(name.encode("utf-8")) & 0xFF, attempt & 0xFF))


def x_block(fields):
    """Runs between two of the cross-check's CRC points: XBLOCK, or more for a window over XPOINTS of them (the same on
    both helpers: the step's fields)."""
    return max(XBLOCK, -(-int(fields) // XPOINTS))


def rows_msg(name, attempt, crc_at, fields, peer_virtual=None):
    """The cross-check's message: our CRC of every row at the last run we released (n), and at every x_block runs; and
    whether our lab peer's seat went virtual (seat, run), so the verdict can say so."""
    n, blk = len(crc_at), x_block(fields)
    pv = [peer_virtual["seat"], peer_virtual["run"]] if peer_virtual else None
    return dict(op="seat_rows", step=name, attempt=attempt, n=n, crc=crc_at[n - 1] if n else 0, block=blk,
                blocks="".join("%08x" % c for c in crc_at[blk - 1::blk]), pv=pv)


def switched(label, pv):
    """A verdict's words for a side whose lab peer seat went virtual: pv [seat, run], or None."""
    return "%s's seat %d played as a virtual seat from run %d" % (label, pv[0], pv[1]) if pv else None


def seat_name(seats, mode, delay):
    return "S5 %d seats %s" % (seats, "adaptive" if mode == "adaptive" else "fixed %d" % delay)


def seat_step(lab, session, profile, fields, seats=SEATS, mode="fixed", delay=DELAY, name=None):
    """A SEAT step: seats (10 or 4), mode ("adaptive" or "fixed") and delay (fixed: the delay; adaptive: ignored, it
    starts at LS_DELAY). name: the plan's; by default "S5 seats <profile>" for a fixed 10 (the old single config)."""
    if seats not in SEAT_CONFIGS or mode not in DELAY_MODES or not 1 <= int(delay) <= DELAY_CAP:
        raise ValueError("S5: seats %s, mode %s, delay %s (seats %s, mode %s, delay 1-%d)" % (
            seats, mode, delay, "/".join(map(str, SEAT_CONFIGS)), "/".join(DELAY_MODES), DELAY_CAP))
    label = lab.label if lab is not None else "A"
    my = 0 if label == "A" else 1
    script = pad_script(session, my, fields + DELAY_CAP + 8)
    blob = lw.pad_changes(script)
    p = dict(wire=1, seats=seats, seat=my, padw=PADW, reads=1, second_at=0, fields=fields, silence=180,
             blob=BLOB_SEAT, crc=lw.crc32(blob), period=HASH_PERIOD)
    if name is None:
        name = "S5 seats %s" % profile if (seats, mode, delay) == (SEATS, "fixed", DELAY) else \
            seat_name(seats, mode, delay)
    return ls.Step(name, 5, lw.P_SEAT, p, budget=int(fields / 60.0) + 30, raw_s=fields / 60.0,
                   blobs={BLOB_SEAT: blob}, meta=dict(sync=True, profile=profile, my_seat=my, seats=seats,
                                                     mode=mode, delay=int(delay) if mode == "fixed" else None))


def decode_rows(seed, frames=600):
    """C2's rows: 10 seats of 2-byte pads from the seats' scripts."""
    scripts = [pad_script(seed, s, frames) for s in range(SEATS)]
    return [b"".join(struct.pack(">H", pad_at(scripts[s], f)) for s in range(SEATS)) for f in range(frames)]


def decode_step(session):
    """DECODE: labwire.down_stream's blob (bundles and spans as the helper sends them); the expected CRC32 is over
    the rows decoded (section 9: seats x 2 bytes per run)."""
    rows = decode_rows(session)
    blob = lw.down_stream(rows)
    crc = 0
    for r in rows:
        crc = zlib.crc32(r, crc)
    p = dict(wire=1, seats=SEATS, padw=PADW, blob=BLOB_DECODE, crc=lw.crc32(blob), repeats=100)
    return ls.Step("S4 DECODE", 4, lw.P_DECODE, p, budget=60, blobs={BLOB_DECODE: blob},
                   meta=dict(expect_crc=crc & 0xFFFFFFFF))


SLOW_S = 0.05               # a FIFO send that took this long blocked: the path slowed the sender (#20 step 2)
OWED_FIELDS = 4             # bytes owed past this many fields' worth after a stall are shed, not sent in a burst


class _HostRelay:
    """The LsRelay part HostModel shows the host's _adapt_delay: the frame bundled (the run released), the delay
    with every change asked for (the schedule's last entry), a change still to take effect, and add_delay, which is the
    lab's own schedule change (_change: both consoles make it at the same run)."""
    replay = None

    def __init__(self, host):
        self.host = host
        self.next = 0
        self.changed = 0
        self.repeat = self.lower = 0
        self.landed = None              # the run the last add_delay lands at
        self.consoles = [0]
        self.dead = set()
        self.last = [0, 0]

    def _played(self):
        return list(self.consoles)

    def delay_now(self):
        return self.host.st["sched"][-1][1]

    def add_delay(self, n):
        h = self.host
        have = self.delay_now()
        if n > 0 and h.was_lowered and h.lowered is None:
            why = "put back: a wait after the lowering at run %d" % h.was_lowered[0]
        elif n > 0:
            why = "a wait asks %d" % (have + n)
        else:
            why = "every console held %s over the last %d runs" % (h.held_text, h.runner.lab.sb.LS_LOWER_RUNS)
        h.runner._change(h.st, have + n, "run %d: %s; the asks %s (sbhelper's _adapt_delay)" % (
            self.next, why, h.asks_text))
        # main's `changed`: the frame the change lands, here its first sample's row at the delay before it
        self.landed = h.st["sched"][-1][0] + have
        self.changed = max(self.changed, self.landed)


class HostModel:
    """sbhelper's Lockstep._adapt_delay, the room host's own code, on the lab's two consoles (0: ours, 1: the lab
    peer's): its state (asked, the floor's history, the pace, a lowering and its backoff) lives here for the window,
    and every call sees what _feed gives it as the consoles' links and counters. Only the decider (lab host A, or B
    once it leads alone) runs it."""
    NAMES = ("own", "peer")

    def __init__(self, runner, st, now):
        sb = runner.lab.sb
        self.sb, self.runner, self.st = sb, runner, st
        self.relay = _HostRelay(self)
        self.sid = st.get("sid") or 0
        self.L = type("Clock", (), dict(clock=staticmethod(runner.lab.clock)))
        self.links_of, self.feed, self.src = {}, None, None
        self.asked, self.need_hist, self.stall_hist, self.last_hist = {}, {}, {}, {}
        self.stalls = {}
        self.paced = None
        self.lowered = None
        self.lower_after = 0.0
        self.backoff = sb.LS_LOWER_BACKOFF_S[0]
        self.game_fixed = self.fixed = None
        self.dmode = sb.DM_ADAPTIVE
        self.t_first = now
        self.was_lowered, self.asks_text, self.held_text = None, "", ""

    def delay_mode(self):
        return self.sb.DM_ADAPTIVE

    def _console_links(self):
        return self.sb.Lockstep._console_links(self)

    def _stall_share(self, s, frame):
        return self.sb.Lockstep._stall_share(self, s, frame)

    def _last_share(self, s, frame):
        return self.sb.Lockstep._last_share(self, s, frame)

    def _share(self, hist, s, frame, n):
        return self.sb.Lockstep._share(self, hist, s, frame, n)

    def _stalls_of(self, s):
        return self.stalls.get(s)

    def _src_name(self, s):
        return self.NAMES[s]

    def adapt(self):
        self.sb.Lockstep._adapt_delay(self)


class FifoRunner:
    """C1's stream: the pattern 30-6F counting, at start + k * step B/s for each step of fields_per_step fields.
    With a pause (the hold test) each step sends only until its pause ends; per step the helper logs what it sent
    before and in the pause, and the sender's slowing: its slowest send, the first one over SLOW_S (field of the
    step), and the bytes it shed when a stall left more owed than OWED_FIELDS fields' worth."""

    def __init__(self, lab):
        self.lab = lab
        self.w = None

    def raw_start(self, run, session, now):
        p = run.params
        n = p["steps"]
        self.w = dict(t0=now, sent=0, per=[0] * n, k=0, p=p, ctr=0, owed=0.0, last=now)
        run.helper["fifo_sent"] = self.w["per"]
        if p.get("pause"):
            self.w["hold"] = run.helper["fifo_hold"] = dict(
                sent_before=[0] * n, sent_pause=[0] * n, slow_ms=[0.0] * n, slowed_at=[None] * n, shed=[0] * n)

    def raw_due(self, run, session, now):
        return now + FIELD_S / 2 if self.w else None

    def raw_tick(self, run, session, now):
        w = self.w
        if not w:
            return
        p = w["p"]
        step_s = p["fields_per_step"] * FIELD_S
        k = int((now - w["t0"]) / step_s)
        if k >= p["steps"]:
            return
        rate = p["start_bps"] + k * p["step_bps"]
        hold = w.get("hold")
        at = (now - w["t0"] - k * step_s) / FIELD_S     # fields into this step
        if hold is not None:
            if k != w["k"]:
                w["k"], w["owed"], w["last"] = k, 0.0, now
            if at >= p["pause_at"] + p["pause"]:
                w["owed"], w["last"] = 0.0, now     # the pause is over: the path's backlog is what the disc reads
                return
        w["owed"] += rate * (now - w["last"])
        w["last"] = now
        cap = rate * FIELD_S * OWED_FIELDS
        if hold is not None and w["owed"] > cap:
            hold["shed"][k] += int(w["owed"] - cap)
            w["owed"] = cap
        n = int(w["owed"])
        if n <= 0:
            return
        w["owed"] -= n
        data = bytes(0x30 + ((w["ctr"] + i) % 0x40) for i in range(n))
        w["ctr"] = (w["ctr"] + n) % 0x40
        t0 = self.lab.clock()
        ok = self.lab.port.raw(data)
        took = self.lab.clock() - t0
        if hold is not None:
            hold["slow_ms"][k] = max(hold["slow_ms"][k], round(took * 1000, 1))
            if took >= SLOW_S and hold["slowed_at"][k] is None:
                hold["slowed_at"][k] = round(at, 1)
        if ok:
            w["per"][k] += n
            if hold is not None:
                hold["sent_before" if at < p["pause_at"] else "sent_pause"][k] += n

    def raw_in(self, run, session, data):
        pass

    def raw_end(self, run, session, now):
        self.w = None


class SeatRunner:
    """S5's helper side (and DECODE's expected CRC)."""

    def __init__(self, lab):
        self.lab = lab
        self.st = None
        self.peer_runs = {}             # run -> (pad, arrival t) from the lab peer's LAB_SEAT, this attempt's
        self.tag = None                 # this attempt's LAB_SEAT tag: (step name's CRC32 low byte, attempt)
        self.peer_by_tag = {}           # tag -> runs: a peer's datagrams for an attempt we have not begun are kept
        self.loaded = {}                # (folder, profile, seat, n, seed) -> the trace: rows, path, sha256, floor
        self.scripts = {}               # (seed, seat, runs) -> pad_script
        self.job = None                 # (key, generator, out): the trace being loaded, a slice a loop pass
        self.xc = collections.OrderedDict()     # (step, attempt) -> the cross-check with the lab peer's rows
        self.xc_early = {}              # (step, attempt) -> the lab peer's rows or verdict that came before our end
        self.peer_seen = collections.OrderedDict()  # LAB_SEAT tag -> when the lab peer last sent one (its window)

    # -- S5's traces and pad scripts, loaded before the step's barrier (rehearsal 3: raw_start read them at once) --

    def _needs(self, step, sid):
        """The traces (keys) and pad scripts an S5 step needs; seats 0 and 1 too, as a virtual seat may stand in."""
        p, meta = step.params, step.meta
        fields, nseats = p["fields"], p.get("seats", SEATS)
        folder = self.lab.opts.traces if self.lab is not None else None
        traces = []
        for s in range(nseats):
            if s == p.get("seat"):
                continue
            tp = "watcher_slow" if s == WATCHER and nseats == SEATS else meta.get("profile", "good")
            traces.append((folder, tp, s, fields + 64, sid))
        scripts = [(sid, s, fields + DELAY_CAP + 64, bool(meta.get("stress"))) for s in range(nseats)]
        return traces, scripts

    def warm(self, step, sid, budget=WARM_SLICE_S):
        """True once every trace and pad script the S5 step needs is in; else load for at most budget seconds (the
        caller runs again at once: due() says so) and False."""
        traces, scripts = self._needs(step, sid)
        t0 = time.perf_counter()            # the CPU time this pass spends, whatever clock the lab runs on
        for key in scripts:
            if key not in self.scripts:
                self.scripts[key] = seat_script(*key)
                if time.perf_counter() - t0 >= budget:
                    self.job = self.job or ("scripts", None, None)
                    return False
        if self.job and self.job[0] == "scripts":
            self.job = None
        for key in traces:
            while key not in self.loaded:
                if self.job is None or self.job[0] != key:
                    out = {}
                    self.job = (key, _trace_job(key[0], key[1], key[2], key[3], key[4], out), out)
                try:
                    next(self.job[1])
                except StopIteration:
                    out = self.job[2]
                    self.loaded[key] = dict(rows=out["rows"], path=out["path"], sha256=_sha256(out["path"]),
                                            floor=min(out["rows"])[0])
                    self.job = None
                if time.perf_counter() - t0 >= budget:
                    return all(k in self.loaded for k in traces)
        return True

    def warming(self):
        return self.job is not None

    def _trace(self, folder, profile, seat, n, seed):
        key = (folder, profile, seat, n, seed)
        if key not in self.loaded:          # not warmed (a plan without the barrier): load it now, at once
            rows, path = trace_for(folder, profile, seat, n, seed)
            self.loaded[key] = dict(rows=rows, path=path, sha256=_sha256(path), floor=min(rows)[0])
        return self.loaded[key]

    def _script(self, seed, seat, runs, stress=False):
        key = (seed, seat, runs, bool(stress))
        if key not in self.scripts:
            self.scripts[key] = seat_script(*key)
        return self.scripts[key]

    # -- DECODE: nothing to stream; the expected CRC is in the step's meta --

    def prepare(self, run, session):
        if run.step.probe == lw.P_DECODE:
            run.helper["expect_crc"] = run.step.meta.get("expect_crc")
        if run.step.probe == lw.P_SEAT:
            self.tag = seat_tag(run.step.name, run.attempt)
            self.peer_runs = self.peer_by_tag.get(self.tag, {})
            self.peer_by_tag = {self.tag: self.peer_runs}

    # -- SEAT --

    def raw_start(self, run, session, now):
        p = run.params
        meta = run.step.meta
        prof = meta.get("profile", "good")
        sid = session.session
        my = p["seat"]
        fields = p["fields"]
        nseats = p.get("seats", SEATS)
        mode = meta.get("mode", "fixed")
        d0 = int(meta.get("delay") or DELAY) if mode == "fixed" else self.lab.sb.LS_DELAY
        # R11's rerun (#20, 12-05 18:06Z): B's helper waited PEER_WAIT_S at S5's barrier for A (whose console came 80 s
        # late) and ran the step alone, but with A's seat a peer one and its pads sent to A: B stopped at run DELAY,
        # and A's own try, 27 s later, played B's pads from that lone run (142 runs), then stopped. A step that runs
        # alone has no peer seat, and sends none of its pads
        paired = getattr(self.lab, "paired", None)
        has_peer = self.lab.peer() is not None and (paired is None or paired(run.step.name, run.attempt))
        seats = []
        traces = {}
        for s in range(nseats):
            if s == my:
                kind = "own"
            elif s in (0, 1) and has_peer:
                kind = "peer"
            elif s == WATCHER and nseats == SEATS:
                kind = "watcher"
            else:
                kind = "virtual"
            if kind in ("virtual", "watcher"):
                tp = "watcher_slow" if kind == "watcher" else prof
                t = self._trace(self.lab.opts.traces, tp, s, fields + 64, sid)
                rows = t["rows"]
                traces[s] = dict(profile=tp, path=t["path"], packets=len(rows), sha256=t["sha256"])
            else:
                rows, t = None, None
            script = self._script(sid, s, fields + DELAY_CAP + 64, meta.get("stress"))
            seats.append(dict(kind=kind, rows=rows, floor=t["floor"] if t else 0.0, script=script,
                              runs=[x[0] for x in script],
                              decided={}, arrive={}, last_pad=IDLE, moved1=0, moved_more=0, presses=0,
                              pending=None))
        self.st = dict(t0=now, p=p, my=my, seats=seats, next_run=0, released=[], prev=bytes(nseats * PADW),
                       crc=0, crcs=[], up=self.lab.sb.LsUpParser(width=PADW), sat_run=-1, sat_run_full=-1,
                       last_pace=now - PACE_EVERY_S, held=[], late=[], fifo_win=collections.deque(), fifo_used=0,
                       queue=bytearray(), bytes_field=collections.Counter(), watcher_lag=[], profile=prof,
                       released_at={}, sent_seat=0, has_peer=has_peer, delay=d0, delay0=d0, mode=mode,
                       nseats=nseats, sched=[(0, d0, 0)], step=run.step.name,
                       decider=self.lab.label == "A" or not has_peer, loops=collections.deque(maxlen=LOOP_SAMPLES),
                       slack=collections.deque(), lowered=None, lower_after=now,
                       backoff=self.lab.sb.LS_LOWER_BACKOFF_S[0], peer_ask=None, ask=None, changes=[],
                       delay_runs=collections.Counter(),
                       rtt=self.start_rtt()[0], est_win=collections.deque(), slips=[],
                       watcher_waits=0, peer_max=max(self.peer_runs) if self.peer_runs else -1,
                       loops_sorted=[], slack_min=collections.deque(), rows={}, marks=collections.deque(),
                       q_in=0, q_out=0, sent_at={}, gobacks=[], peer_t=now, peer_virtual=None, sid=sid,
                       paired=has_peer, peer_horizon=d0, horizon_held=0, delay_late=[], crc_at=[],
                       sched_lost=None, peer_wait=None, waits=0, wait_run=None, late_win=collections.deque(),
                       late_total=0, last_total=collections.Counter(), slack_from=None, host=None,
                       late_n=0, last_win=collections.deque(), last_n=collections.Counter(), paced=None,
                       need_hist=dict(own=collections.deque(), peer=collections.deque()), asked={}, peer_rep=None,
                       peer_wait_run=None, lockstep=bool(meta.get("lockstep")), rtt_src=self.start_rtt()[1],
                       rtt_t=now, spike=None, spikes=0, rtt_n=0, waiting=None)
        # the console-rate window starts once this setup is done (rehearsal 3: B's 37-40 fps was 185 fields over a
        # window that counted B's 4.6 s trace load; its console ran at 59.5-59.8 in every longer window)
        self.st["rate_t0"] = self.lab.clock()
        run.helper["seats"] = dict(profile=prof, traces=traces, has_peer=has_peer, my_seat=my, seats=nseats,
                                   mode=mode, delay=d0)
        rtt = self.st["rtt"]
        self._w("start", traces=traces, has_peer=has_peer, my_seat=my, profile=prof, rtt_ms=round(rtt * 1000, 1),
                rtt_src=self.st["rtt_src"], queue_short=rtt > QUEUE * FIELD_S)

    def raw_due(self, run, session, now):
        return now + FIELD_S / 4 if self.st else None

    def raw_in(self, run, session, data):
        st = self.st
        if not st:
            return
        now = self.lab.clock()
        for run_lo, pad, info, lead in st["up"].feed(data):
            full = st["sat_run_full"] + ((run_lo - st["sat_run_full"]) & 0xFF) if st["sat_run_full"] >= 0 else run_lo
            if full < st["sat_run_full"]:
                continue
            st["sat_run_full"] = full
            st["sat_lead"] = lead
            if info & self.lab.sb.LS_STALL:
                self._stalled(st, full, now)
                if st["waiting"] is None:
                    st["waiting"] = full
            elif st["waiting"] is not None and full > st["waiting"]:
                self._rtt_waited(st, now)           # the console played the run it waited for
            # the console's timeline: the lower envelope of (arrival - run x T) over the last ANCHOR_S, so it
            # follows a console that stalled (each slip of a field or more is logged: W5's input)
            est = now - full * FIELD_S
            win = st["est_win"]             # increasing est, so its first is the window's least (no scan a packet)
            while win and win[-1][1] >= est:
                win.pop()
            win.append((now, est))
            while win[0][0] < now - ANCHOR_S:
                win.popleft()
            anchor = win[0][1]
            if "anchor" in st and anchor - st["anchor_logged"] >= FIELD_S:
                st["slips"].append((full, round((anchor - st["anchor_logged"]) * 1000, 1)))
                self._w("slip", run=full, ms=round((anchor - st["anchor_logged"]) * 1000, 1))
                st["anchor_logged"] = anchor
            if "anchor" not in st:
                st["anchor_logged"] = anchor
            st["anchor"] = anchor
            # our own seat: the pad sampled at run `full`, to play at the run the delay schedule gives it (none: a
            # lowering took that sample out), reached its owner (us) now
            if st["lockstep"] and full == st.get("own_seen"):
                continue                    # lockstep takes a run's first packet only (lsnet.h: a wait's resends)
            if st["lockstep"]:
                # samples our console moved past with no packet here (sent before our window opened, or lost on the
                # modem): each plays the pad before it, as lsnet.h's v2 and the room's relay do. Else run DELAY waited
                # for good (R11's flake, 19:01Z; B in S92161FE's stress, "run 8 waited 2.0 s")
                dec = st["seats"][st["my"]]["decided"]
                for m in range(st.get("own_seen", -1) + 1, full):
                    k = self.play_of(m)
                    if k is not None and k not in dec:
                        dec[k] = (dec.get(k - 1, (IDLE, now))[0], now)
            st["own_seen"] = full
            r = self.play_of(full)
            if r is not None:
                self._arrive(st["seats"][st["my"]], r, pad, now, own=True)

    def _watcher_val(self, st, r, w, now):
        """The watcher's entry in run r's row: idle, at once, whatever its line (W4: nothing waits for it)."""
        return (IDLE, st["t0"])

    def _deadline(self, st, r):
        """The owner's deadline for run r: its sample's time on the console's timeline (whose anchor already carries
        the up leg's floor) plus JITTER fields for the up leg's variation."""
        return st.get("anchor", st["t0"]) + (self.sample_of(r) + JITTER) * FIELD_S

    def _arrive(self, seat, r, pad, t, own=False):
        """A seat's pad for run r reached its owner at t: decide it (edge-decided), counting moved presses."""
        st = self.st
        dec = seat["decided"]
        if r not in dec and (st.get("lockstep") or t <= self._deadline(st, r)):
            dec[r] = (pad, t)               # lockstep (the stress step): taken when it comes, never moved
            return
        # late (its run was already decided, as the pad before): the pad lands on the first open run whose deadline
        # it makes; a change that lands there is a moved press (W3)
        k = r
        while k in dec or self._deadline(st, k) < t:
            k += 1
        before = dec.get(k - 1, dec.get(r - 1, (IDLE, 0)))[0]
        dec[k] = (pad, t)
        if pad != before and k > r:
            if k - r == 1:
                seat["moved1"] += 1
            else:
                seat["moved_more"] += 1

    def _decide_own(self, st, now):
        """Our seat's owner is us: every run whose deadline passed with no pad from our Saturn is decided as the pad
        before it, and the decided values go to the lab peer at once (each datagram repeats the last few)."""
        seat = st["seats"][st["my"]]
        if "anchor" not in st or seat["kind"] != "own":
            return
        dec = seat["decided"]
        r = st.setdefault("own_next", st["delay0"])
        start = r
        while r in dec or (not st.get("lockstep") and now >= self._deadline(st, r)):
            if r not in dec:
                dec[r] = (dec.get(r - 1, (IDLE, 0))[0], self._deadline(st, r))
            r += 1
        st["own_next"] = r
        if r != start:
            # every run decided now goes, with the REDUNDANT before the last: a console stalled past REDUNDANT runs
            # has many decided at once, and a run the lab peer never got would hold its release for good
            for lo in range(min(start, r - REDUNDANT), r, PEER_MOST):
                self._send_peer(st, lo, min(lo + PEER_MOST, r) - 1)

    def _virtual(self, seat, s, r, now):
        """A virtual seat's decided value for run r and when it reaches us. Its owner decides at the deadline with the
        newest sample that had reached it by then (its trace's modem leg; a packet lost there is carried by the next
        one), so a late sample is a moved press (W3), never a wait; the decided value then crosses the internet leg
        (an I-lost packet is repaired by the next, a field later)."""
        st = self.st
        rows = seat["rows"]
        n = self.sample_of(r)
        if n < 0:
            return (IDLE, st["t0"])
        dl = self._deadline(st, r)
        floor = seat["floor"]

        def late(m):
            """Sample m reached its owner after run r's deadline (its sample n's, plus JITTER fields): the trace's up
            leg over its floor, k fields on. Both are on the same timeline, so the anchor drops out, and the compare is
            exact, in thirds of a tenth of a ms (a field is 500/3 tenths): R11's pair (#20, 12-06 02:20Z) broke a tie
            (25.0 ms, JITTER fields to the tenth) by each helper's own clock in float, and their rows differed."""
            k = m
            while rows[k % len(rows)][2] == "M" and k < m + 64:
                k += 1
            up = int(round((rows[k % len(rows)][0] - floor) * 10))
            return (k - n) * 500 + 3 * up > int(round(JITTER * 500))
        script = seat["script"]
        got = n
        while got > 0 and late(got):
            got -= 1
        if seat["kind"] != "watcher":
            pad, c = _change_at(script, seat["runs"], got)      # c: the change this pad came with, when sampled
        else:
            pad, c = IDLE, got
        if pad != seat.get("decided_pad", IDLE):
            late = r - (c + self.delay_at(c))
            if late == 1:
                seat["moved1"] += 1
            elif late > 1:
                seat["moved_more"] += 1
            seat["decided_pad"] = pad
        j = n
        while rows[j % len(rows)][2] == "I" and j < n + REDUNDANT:
            j += 1
        return pad, dl + rows[j % len(rows)][1] / 1000.0 + (j - n) * FIELD_S

    def raw_tick(self, run, session, now):
        st = self.st
        if not st:
            return
        p = st["p"]
        # the FIFO: never more than 16 bytes (a read's) in any FIFO_WIN fields over the reads a field, as the room's
        # sender (LS_FIFO in LS_FIFO_WIN_S): 16 at each of our own field edges put 32 between two of the console's
        # reads, and a console under 60 fields a second reads fewer (our pair: 126 overruns in one window)
        win, span = st["fifo_win"], FIFO_WIN * FIELD_S / p["reads"]
        while win and win[0][0] <= now - span:
            st["fifo_used"] -= win.popleft()[1]
        self._decide_own(st, now)
        self._log_rate(st, now)
        # release runs whose every player's decided value is in
        while st["next_run"] < p["fields"] and len(st["queue"]) < 64:
            r = st["next_run"]
            if r - max(0, st["sat_run_full"]) > QUEUE:
                break
            if r >= st["delay0"] and "anchor" not in st:
                break                       # deadlines run on the console's timeline: wait for its first run
            if st["mode"] == "adaptive" and st["has_peer"] and not st["decider"] and r >= st["peer_horizon"]:
                # the lab host's schedule is not fixed for run r yet. Its horizon moves only with its console's run: a
                # wait on the lab peer's seat as much as a missing pad is (review of d3b0f40: A's console lost after
                # IDENT held B at run d0 for good, its seat never reached the peer-seat test below)
                if self._peer_waited(st, r, now) >= PEER_SEAT_S:
                    s = next(i for i, x in enumerate(st["seats"]) if x["kind"] == "peer")
                    self._peer_gone(st, s, st["seats"][s], r, now, held="horizon")
                else:
                    if st.get("horizon_run") != r:
                        st["horizon_run"] = r
                        st["horizon_held"] += 1
                    break
            row, ready, last_seat, last_t = [], True, None, None
            for s, seat in enumerate(st["seats"]):
                kind = seat["kind"]
                if r < st["delay0"]:
                    val = (IDLE, st["t0"])
                elif kind == "own":
                    val = seat["decided"].get(r) if r < st.get("own_next", st["delay0"]) else None
                elif kind == "peer":
                    val = self.peer_runs.get(r)
                    if val is None and st["peer_max"] > r and now - st.get("asked_t", -1e9) >= ASK_S:
                        # its later runs came, this one did not: every copy of it was lost on the internet (S92161FE,
                        # run 5355); ask for it again rather than wait PEER_SEAT_S and play the seat virtual
                        st["asked_t"] = now
                        st["asks"] = st.get("asks", 0) + 1
                        self.lab.peer_send_raw(0x15, (self.tag or bytes(2)) + struct.pack(">I", r))
                    if val is None and self._peer_waited(st, r, now) >= PEER_SEAT_S:
                        self._peer_gone(st, s, seat, r, now)
                        val = self._virtual(seat, s, r, now)
                        seat.setdefault("cache", {})[r] = val
                        if val[1] > now:
                            val = None
                elif kind == "watcher":
                    w = self._virtual(seat, s, r, now)
                    val = self._watcher_val(st, r, w, now)      # never waited on: its pad is idle
                    if val is None:                             # W4, measured: the release stopped for the watcher
                        if st.get("watcher_wait_run") != r:
                            st["watcher_wait_run"] = r
                            st["watcher_waits"] += 1
                    else:
                        st["watcher_lag"].append(w[1] - self._deadline(st, r))
                else:
                    val = seat.get("cache", {}).get(r)
                    if val is None:
                        val = self._virtual(seat, s, r, now)
                        seat.setdefault("cache", {})[r] = val
                    if val[1] > now:
                        val = None
                if val is None:
                    ready = False
                    break
                if kind != "watcher" and (last_t is None or val[1] > last_t):
                    last_seat, last_t = s, val[1]
                row.append(val[0])
            if not ready:
                break
            # pacing (W5): our Saturn ahead of the slowest console by PACE_AHEAD runs: hold this run once a second
            if self._pace(st, r, now):
                break
            for s, seat in enumerate(st["seats"]):
                seat["presses"] += bin(row[s] & ~seat["last_pad"] & 0xFFFF).count("1")
                seat["last_pad"] = row[s]
            cur = b"".join(struct.pack(">H", v) for v in row)
            self._enqueue(st, r, st["prev"], cur)
            st["rows"][r] = cur
            st["rows"].pop(r - KEEP_ROWS, None)
            st["prev"] = cur
            st["crc"] = zlib.crc32(cur + bytes((SEATS - st["nseats"]) * PADW), st["crc"])  # the disc's 10 pads
            st["crc_at"].append(st["crc"] & 0xFFFFFFFF)         # every run's: the cross-check's (r is its index)
            if (r + 1) % p["period"] == 0:
                st["crcs"].append(st["crc"] & 0xFFFFFFFF)
            due = st.get("anchor", st["t0"]) + r * FIELD_S - st["rtt"]       # it must reach the console by then
            # late: its last player's value came in after that (rehearsal 3: release time counted a run the console's
            # queue held, QUEUE runs ahead, as late whenever the modem round trip was over QUEUE fields, so the
            # adaptive delay went to the cap and every lowering was put back; the queue is the modem leg's, W7)
            ready = min(now, last_t if last_t is not None else now)
            late = ready - due
            leg = "internet" if last_seat is not None and st["seats"][last_seat]["kind"] != "own" else "modem"
            if late > 0:
                st["late"].append((r, round(late * 1000, 1), last_seat, leg))
            st["released_at"][r] = now
            st["delay_runs"][self.delay_of_run(r)] += 1
            if r >= st["delay0"] and "anchor" in st:
                # last in (#34): the console whose value completed the row while we waited at this run (it came after
                # the run before went), as the host counts a pad that completes the frame it waits at (LsRelay.put)
                self._loop_sample(st, r, ready, now, late > 0, self._last_in(st, r, last_seat, last_t))
            st["next_run"] += 1
        # write what the FIFO takes this field
        room = FIFO_READ - st["fifo_used"]
        if st["queue"] and room > 0:
            n = min(room, len(st["queue"]))
            data = bytes(st["queue"][:n])
            if self.lab.port.raw(data):
                del st["queue"][:n]
                win.append((now, n))
                st["fifo_used"] += n
                st["bytes_field"][int((now - st["t0"]) / FIELD_S)] += n
                st["q_out"] += n
                marks = st["marks"]
                while marks and marks[0][1] <= st["q_out"]:     # these runs' bundles are all on the line now
                    k = marks.popleft()[0]
                    st["sent_at"][k] = now
                    st["sent_at"].pop(k - KEEP_ROWS, None)

    @staticmethod
    def _last_in(st, r, last_seat, last_t):
        """The console ("own" / "peer") whose value completed run r's row while we waited at it (it came after run r - 1
        went), as the host counts a pad that completes the frame it waits at (LsRelay.put); else None."""
        kind = st["seats"][last_seat]["kind"] if last_seat is not None else None
        return kind if kind in ("own", "peer") and last_t > st["released_at"].get(r - 1, st["t0"]) else None

    def _peer_waited(self, st, r, now):
        """How long run r has waited on the lab peer's seat (its pad, or the lab host's horizon): from the first time
        it did, so neither the step's start nor the peer's last pad (which runs ahead of our release) is counted."""
        w = st["peer_wait"]
        if w is None or w[0] != r:
            st["peer_wait"] = w = (r, now)
        return now - w[1]

    def _peer_gone(self, st, s, seat, r, now, held="pad"):
        """The lab peer's seat sent no pad for PEER_SEAT_S and run r waits for it: its console is not in this window
        (R11's pair, #20 12-05 18:06Z: B's console was lost, A's release stopped at the first run that needed B's pad,
        run DELAY, and A's console ended the window on 180 silent fields, every try). From run r the seat plays as a
        virtual one on its own trace, as with no lab peer; nothing waits for the peer's pace any more. held: what run r
        waited for, the peer's pad or (B, adaptive) the lab host's horizon; B then decides its own delay."""
        t = self._trace(self.lab.opts.traces, st["profile"], s, st["p"]["fields"] + 64, st["sid"])
        seat.update(kind="virtual", rows=t["rows"], floor=t["floor"])
        st["has_peer"] = False
        waited = now - st["peer_wait"][1]
        st["peer_virtual"] = dict(seat=s, run=r, waited_ms=round(waited * 1000, 1),
                                  quiet_ms=round((now - st["peer_t"]) * 1000, 1), peer_max=st["peer_max"], held=held)
        self._w("peer_seat", seat=s, run=r, peer_max=st["peer_max"], quiet_ms=st["peer_virtual"]["quiet_ms"],
                waited_ms=st["peer_virtual"]["waited_ms"], held=held,
                why="run %d waited %.1f s on the lab peer's %s (its last pad %.1f s ago): its console is not in the "
                    "window; seat %d plays as a virtual seat from run %d" % (
                        r, waited, "pad" if held == "pad" else "schedule (horizon)", now - st["peer_t"], s, r))
        self.lab.sb.log.info("lab %s %s: run %d waited %.1f s on the lab peer; seat %d is a virtual seat from run %d",
                             self.lab.label, st["step"], r, waited, s, r)
        self._lead_alone(st, "the lab peer's seat %d is a virtual seat from run %d" % (s, r))

    def _lead_alone(self, st, why):
        """With no lab host to follow (its console left the window, or an entry of its schedule is lost for good) B
        decides its own delay from here on and takes none of A's later entries: its schedule is A's up to here, and its
        own changes start past its own horizon, past every row it released (_change). One owner, never a mix."""
        st["peer_ask"] = None
        if st["decider"]:
            return
        st["decider"] = True
        if st["mode"] == "adaptive":
            self._w("delay_owner", why="%s: B decides its own delay from here; the lab host's later changes are not "
                                       "ours" % why, sched=[list(e) for e in st["sched"]])

    def _enqueue(self, st, r, prev, cur):
        sb = self.lab.sb
        pkt = sb.ls_pad_reset(sb.ls_down(r, prev, cur, PADW))
        st["queue"] += pkt
        st["q_in"] += len(pkt)
        st["marks"].append((r, st["q_in"]))

    def _console_wait(self, st, w):
        """The console waited at run w (its LS_STALL; over now): a wait, as the hook's waits reach main's host. Its ask
        is remeasured from the loop samples so far; the stall count and the disagreement with the prediction too."""
        sb = self.lab.sb
        st["waits"] = st.get("waits", 0) + 1
        st["wait_run"] = w
        st["late_total"] = st.get("late_total", 0) + 1          # the console's reported stalls (main's _stalls_of)
        st.setdefault("stall_runs", set()).add(w)
        q = st.get("loops_sorted") or []
        if q:
            # main's need (LsFeed._waited): a rare hook's pad reaches the host up to LS_UPK - 1 runs after its run. The
            # lab sends no LS_RATE, so its consoles send every run: rare is 0, the term kept so the two stay one rule
            rare = 0
            st["ask"] = min(DELAY_CAP, int(math.ceil(q[min(len(q) - 1, int(LOOP_SHARE * len(q)))])) +
                            sb.LS_DELAY_MARGIN + (sb.LS_UPK - 1) * rare)

    def start_rtt(self):
        """(the modem round trip an S5 window starts from in s, its source): the measured leg's recent median, else the
        last LINE step's median, else RTT_S."""
        stamps = getattr(self.lab, "stamps", None)
        got = stamps.modem_recent(RTT_RECENT_N, RTT_RECENT_MIN) if stamps is not None else None
        if got is not None:
            return got, "measured"
        line = getattr(self.lab, "line_rtt_s", None)
        return (line, "line") if line else (RTT_S, "default")

    def _rtt_waited(self, st, now):
        """A wait of the console ended (its next run came in): the modem round trip from our send of the bundle it
        waited for, by the host's rule (sbhelper's Lockstep._waited, #34's spike rule)."""
        sb = self.lab.sb
        w, st["waiting"] = st["waiting"], None
        self._console_wait(st, w)
        sent = st["sent_at"].get(w)
        if sent is None:
            return
        x = now - sent
        spike = False
        if x > sb.LS_SPIKE_X * st["rtt"]:
            first = now if st["spike"] is None or now - st["spike"][1] > sb.LS_SPIKE_S else st["spike"][0]
            st["spike"], spike = (first, now), now - first < sb.LS_SPIKE_S
        else:
            st["spike"] = None
        if spike:
            st["spikes"] += 1
        else:
            if now - st["rtt_t"] >= sb.LS_RTT_STALE_S:
                st["rtt"] = 0.8 * min(st["rtt"], x) + 0.2 * x
            else:
                st["rtt"] = 0.8 * st["rtt"] + 0.2 * x
            st["rtt_n"] += 1
        st["rtt_t"] = now
        self._w("rtt", run=w, wait_ms=round(x * 1000, 1), spike=spike, rtt_ms=round(st["rtt"] * 1000, 1))

    def _stalled(self, st, r, now):
        """An LS_STALL up packet: the console waits for run r. Sent LS_NAK_S (or LS_NAK_RTTS round trips) ago and still
        asked for, its bundle was lost: go back to it (the room's lockstep does the same, LsFeed.feed)."""
        sb = self.lab.sb
        sent = st["sent_at"].get(r)
        if sent is None or r >= st["next_run"] or now - sent < max(sb.LS_NAK_S, sb.LS_NAK_RTTS * st["rtt"]):
            return
        zero = bytes(st["nseats"] * PADW)
        if any(k not in st["rows"] for k in range(r, st["next_run"])):
            return
        st["queue"], st["marks"], st["q_in"], st["q_out"] = bytearray(), collections.deque(), 0, 0
        for k in range(r, st["next_run"]):
            st["sent_at"].pop(k, None)
            self._enqueue(st, k, st["rows"].get(k - 1, zero) if k else zero, st["rows"][k])
        st["gobacks"].append((r, st["next_run"] - r, round((now - sent) * 1000, 1)))
        self._w("goback", run=r, runs=st["next_run"] - r, sent_ms_ago=round((now - sent) * 1000, 1),
                why="the console still asks for run %d: its bundle was lost on the modem leg" % r)

    def _log_rate(self, st, now):
        """Once a second: the console's run (one a field it plays), the runs released to it and the queue. Rehearsal
        1, N4: S5 stalled with the emulators at ~25 fields a second against wall-clock deadlines; this tells a console
        that runs slow from a release that waits."""
        t, k = st.setdefault("rate_t", st["t0"]), st.setdefault("rate_run", st["sat_run_full"])
        if now - t < 1.0:
            return
        run = st["sat_run_full"]
        self._w("rate", run=run, released=st["next_run"], queue=len(st["queue"]),
                runs_per_s=round((run - k) / (now - t), 1), late=len(st["late"]), held=len(st["held"]),
                peer_max=st["peer_max"], own_next=st.get("own_next"))   # rehearsal 3: whose pads ran out first
        st["rate_t"], st["rate_run"] = now, run

    def _pace(self, st, r, now):
        if not st["has_peer"] or now - st["last_pace"] < PACE_EVERY_S:
            return False
        peer_run = st["peer_max"] if st["peer_max"] >= 0 else None      # max(peer_runs) a release grew with the run
        mine = st["sat_run_full"]
        if peer_run is None or mine < 0 or mine - (peer_run - self.delay_of_run(peer_run)) < PACE_AHEAD:
            return False
        st["last_pace"] = now
        st["held"].append((r, mine, peer_run))
        self._w("pace", run=r, ours=mine, peer=peer_run)
        return True

    def _send_peer(self, st, lo, r):
        """LAB_SEAT: our decided pads for runs lo-r, then our ask (FF: none yet) and the delay
        schedule's last SCHED_SENT entries (the lab host's: B follows every one)."""
        if not st.get("paired", True):
            return
        seat = st["seats"][st["my"]]
        lo = max(st["delay0"], lo)
        pads = [seat["decided"].get(k, (IDLE, 0))[0] for k in range(lo, r + 1)]
        if pads:
            sched = st["sched"][-SCHED_SENT:] if st["decider"] else []
            ask = st["ask"] if st["ask"] is not None else 0xFF
            # the horizon: no change is made from a sample under it (_change), so the rows before it are fixed; and
            # how many entries the schedule has, so a B that missed one waits rather than plays on without it
            horizon = struct.pack(">IH", self.horizon(st), len(st["sched"])) if st["decider"] else b""
            self.lab.peer_send_raw(0x14, (self.tag or bytes(2)) + struct.pack(">IB", lo, len(pads)) +
                                   b"".join(struct.pack(">H", v) for v in pads) +
                                   struct.pack(">BB", min(ask, 0xFF), len(sched)) +
                                   b"".join(struct.pack(">IBB", n, d, k) for n, d, k in sched) + horizon +
                                   self._report(st))

    def _report(self, st):
        """Our report (REPORT bytes, last in every LAB_SEAT): our waits (u8), our late runs over the last LS_LOWER_RUNS
        (u16; FFFF: not a window yet: the log's), our LEAD (held i16, -32768: not a window yet; held_from u32), our last
        wait's run (u32; FFFFFFFF: none) and our late runs, a running count (u16). The lab host's _adapt_delay takes
        B's link and stall count from it."""
        share = self._late_share(st)
        held, held_from = self._held(st)
        wr = st.get("wait_run")
        return struct.pack(REPORT_FMT, st.get("waits", 0) & 0xFF, 0xFFFF if share is None else st["late_n"],
                           -32768 if held is None else held, held_from & 0xFFFFFFFF,
                           0xFFFFFFFF if wr is None else wr & 0xFFFFFFFF, st.get("late_total", 0) & 0xFFFF)

    @staticmethod
    def horizon(st):
        """The lab host's: the first sample a change made now could take effect from (_change); a change from sample N
        first moves row N + its delay, so every row under this one is fixed. It never goes back (our console's run
        never does)."""
        return max(st["sat_run_full"], 0) + DELAY_AHEAD

    def on_ask(self, b):
        """LAB_SEAT_ASK: tag (2), run (4): the lab peer lacks our decided pad for that run (all its copies lost);
        it goes again, with the REDUNDANT after it."""
        st = self.st
        if st is None or len(b) < 6 or bytes(b[:2]) != (self.tag or bytes(2)):
            return
        r = struct.unpack(">I", b[2:6])[0]
        seat = st["seats"][st["my"]]
        if seat["kind"] == "own" and r in seat["decided"]:
            st["resent"] = st.get("resent", 0) + 1
            self._send_peer(st, r, min(r + REDUNDANT, st.get("own_next", r + 1) - 1))

    def on_datagram(self, p, b):
        """LAB_SEAT: tag (2), first run (4), count (1), pads, ask, schedule. Pads are kept by the tag's attempt: a
        stale attempt's never feed ours, and our next attempt's that come before it begins wait for it."""
        if len(b) < 7:
            return
        tag, b = bytes(b[:2]), b[2:]
        self.peer_seen[tag] = self.lab.clock()      # the peer is in that attempt's window (the cross-check's wait)
        self.peer_seen.move_to_end(tag)
        while len(self.peer_seen) > 8:
            self.peer_seen.popitem(last=False)
        runs = self.peer_by_tag.get(tag)
        if runs is None:
            if len(self.peer_by_tag) >= 4:
                return
            runs = self.peer_by_tag[tag] = {}
        lo, n = struct.unpack(">IB", b[:5])
        now = self.lab.clock()
        for i in range(n):
            if 5 + 2 * i + 2 > len(b):
                break
            r = lo + i
            if r not in runs:
                runs[r] = (struct.unpack(">H", b[5 + 2 * i:7 + 2 * i])[0], now)
                if runs is self.peer_runs and self.st is not None:
                    self.st["peer_t"] = max(self.st["peer_t"], now)
                    if r > self.st.get("peer_max", -1):
                        self.st["peer_max"] = r
        at = 5 + 2 * n
        st = self.st
        if st is None or tag != self.tag or len(b) < at + 2:
            return
        ask, k = b[at], b[at + 1]
        if ask != 0xFF:
            st["peer_ask"] = ask
        if len(b) - (at + 2 + 6 * k) in (REPORT, REPORT + 6):     # after the lab host's horizon (6) or B's entries
            waits, late_n, held, held_from, wr, late_total = struct.unpack(REPORT_FMT, b[-REPORT:])
            st["peer_wait_run"] = None if wr == 0xFFFFFFFF else wr  # its own wait's run, as D_LS_IN carries it
            st["peer_rep"] = dict(waits=waits, late=None if late_n == 0xFFFF else late_n,
                                  held=None if held == -32768 else held, held_from=held_from, late_total=late_total)
        if st["decider"]:
            return
        if len(b) < at + 2 + 6 * k + 6:
            return                              # the host's always end with the horizon and its schedule's count
        entries = [struct.unpack(">IBB", b[at + 2 + 6 * i:at + 8 + 6 * i]) for i in range(k)]
        horizon, n = struct.unpack(">IH", b[at + 2 + 6 * k:at + 8 + 6 * k])
        sched = st["sched"]
        base = n - k                            # the first entry sent is the host's entry `base` (it sends its last k)
        if base > len(sched):
            # entries len(sched) to base - 1 never came and are no longer repeated: never skip them (our schedule would
            # lack a change the host's has), and never hold for them (they cannot come)
            self._sched_lost(st, len(sched), base - 1, n)
            return
        for i, e in enumerate(entries):
            if base + i < len(sched):
                continue                        # ours already
            # its first row: a change from sample N with the delay at d moves row N + d first (sample_of); one we
            # released already went to our console with the old delay, and the lab host's did not
            first = e[0] + sched[-1][1]
            if first < st["next_run"]:
                st["delay_late"].append(dict(entry=list(e), first_row=first, released=st["next_run"]))
                self._w("delay_late", entry=list(e), first_row=first, released=st["next_run"],
                        ours=st["sat_run_full"], why="the lab host's delay change moves row %d, and we had "
                                                     "released it: our rows are not the lab host's" % first)
            sched.append(e)
            self._set_delay(st, e, "the lab host")
        if n == len(sched):                     # every change it made is ours: the rows under it are fixed
            st["peer_horizon"] = max(st["peer_horizon"], horizon)

    def _sched_lost(self, st, lo, hi, n):
        """Entries lo-hi of the lab host's schedule (of n) are lost for good: logged, named in the step's why (the
        checker), and B decides its own delay from here (_lead_alone): its rows past here are not the host's."""
        why = "the lab host's delay schedule entry %s never came and is no longer repeated (it sends its last %d of " \
              "%d)" % ("%d" % lo if lo == hi else "%d-%d" % (lo, hi), SCHED_SENT, n)
        st["sched_lost"] = dict(entries=[lo, hi], host_entries=n, ours=len(st["sched"]), run=st["next_run"], why=why)
        self._w("sched_lost", entries=[lo, hi], host_entries=n, released=st["next_run"], why=why)
        self.lab.sb.log.info("lab %s %s: %s", self.lab.label, st["step"], why)
        self._lead_alone(st, why)

    # ---- the delay schedule: entries (first sample N, delay d, samples taken out from N k) ----

    def _entry(self, n):
        sched = self.st["sched"]
        for i in range(len(sched) - 1, -1, -1):
            if sched[i][0] <= n:
                return i
        return 0

    def delay_at(self, n):
        """The delay a pad sampled at run n is played with."""
        return self.st["sched"][self._entry(n)][1]

    def play_of(self, n):
        """The run sample n plays at; None: a lowering took it out."""
        N, d, k = self.st["sched"][self._entry(n)]
        return None if N <= n < N + k else n + d

    def sample_of(self, r):
        """The sample run r plays: a raise's added runs repeat the sample before it (below 0: none, idle)."""
        sched = self.st["sched"]
        for i in range(len(sched) - 1, -1, -1):
            N, d, k = sched[i]
            if r - d >= N + k:
                return r - d
            if i > 0 and r - sched[i - 1][1] >= N:
                return N - 1
        return r - sched[0][1]

    def delay_of_run(self, r):
        n = self.sample_of(r)
        return self.delay_at(n) if n >= 0 else self.st["delay0"]

    def _loop_sample(self, st, r, ready, now, late, last=None):
        """Released run r: the delay that would have brought it in time, the ask's input (#28). ready: when its last
        player's value was in (a release held for the console's queue is not the loop's). late: a wait, which alone
        remeasures our ask; last: "own" or "peer", the console whose value we waited on (last in), else None."""
        sb = self.lab.sb
        n = self.sample_of(r)
        need = (ready - (st["anchor"] + n * FIELD_S) + st["rtt"]) / FIELD_S
        q, loops = st["loops_sorted"], st["loops"]      # q: loops in order, kept as they come (not sorted a run)
        if len(loops) == loops.maxlen:
            del q[bisect.bisect_left(q, loops[0])]
        loops.append(need)
        bisect.insort(q, need)
        spare, smin = self.delay_of_run(r) - need, st["slack_min"]
        if st.get("slack_from") is None:
            st["slack_from"] = r                        # LEAD covers from here: the window's start, or a change's
        st["slack"].append((r, spare))
        while smin and smin[-1][1] >= spare:
            smin.pop()
        smin.append((r, spare))
        while st["slack"] and st["slack"][0][0] <= r - sb.LS_LOWER_RUNS:
            if smin[0][0] == st["slack"].popleft()[0]:
                smin.popleft()
        st["late_win"].append((r, late))                # the last LS_LOWER_RUNS runs: late, and whose value was last
        st["late_n"] += bool(late)
        if late:
            st.setdefault("pred_late", set()).add(r)    # predicted only: a wait is the console's own (_rtt_waited)
        while st["late_win"][0][0] <= r - sb.LS_LOWER_RUNS:
            st["late_n"] -= bool(st["late_win"].popleft()[1])
        st["last_win"].append((r, last))
        if last:
            st["last_n"][last] += 1
            st.setdefault("last_total", collections.Counter())[last] += 1     # the relay's last (running)
        while st["last_win"][0][0] <= r - sb.LS_LOWER_RUNS:
            y = st["last_win"].popleft()[1]
            if y:
                st["last_n"][y] -= 1
        if st["mode"] == "adaptive" and st["decider"]:
            self._adapt(st, r, now)

    def _window_full(self, win):
        return bool(win) and len(win) >= self.lab.sb.LS_LOWER_RUNS * 0.9

    def _late_share(self, st):
        """Our share of the last LS_LOWER_RUNS runs released late (the log's), or None (no window yet)."""
        return st["late_n"] / float(len(st["late_win"])) if self._window_full(st.get("late_win", ())) else None

    def _held(self, st):
        """Our LEAD as LsFeed.spare() gives it: (fewest spare fields over the last LS_LOWER_RUNS runs + 1, the first run
        that covers), once that many runs have come since the last change; else (None, 0)."""
        sl, frm = st.get("slack"), st.get("slack_from")
        if not sl or frm is None or sl[-1][0] - frm < self.lab.sb.LS_LOWER_RUNS:
            return None, 0
        held = int(math.floor(st["slack_min"][0][1])) + 1
        return max(-32767, min(254, held)), max(frm, sl[-1][0] - self.lab.sb.LS_LOWER_RUNS)

    def _feed(self, st, h, r):
        """What the host's _adapt_delay sees at run r: each console's link (LsFeed.link()) and the counters its pace
        reads (the stall count, the relay's last-in count). The peer is a console while it is in the window."""
        sb = self.lab.sb
        rel = h.relay
        rel.next = r
        last = st["sched"][-1]
        pending = last[0] > max(0, st["sat_run_full"])      # a change asked for that our console has not reached
        before = st["sched"][-2][1] if len(st["sched"]) > 1 else st["delay0"]
        rel.repeat, rel.lower = int(pending and last[1] > before), int(pending and last[1] < before)
        if len(st["sched"]) > 1:                            # the relay's changed: where the last change landed
            rel.changed = max(rel.changed, last[0] + before)
        lt = st.get("last_total") or {}
        rel.last = [lt.get("own", 0) & 0xFFFF, lt.get("peer", 0) & 0xFFFF]
        held, held_from = self._held(st)
        links = {0: dict(queue=sb.LS_QUEUE2, need=st["ask"] or 0, waits=st["waits"], wait_run=st["wait_run"] or 0,
                         held=held, held_from=held_from)}
        h.stalls = {0: st.get("late_total", 0) & 0xFFFF}
        rel.consoles = [0]
        if st["has_peer"]:
            rel.consoles = [0, 1]
            rep = st.get("peer_rep")
            if rep is not None:     # before B's first report its link is not reported, as main's _console_links (F4)
                links[1] = dict(queue=sb.LS_QUEUE2, need=st.get("peer_ask") or 0, waits=rep.get("waits", 0),
                                wait_run=st.get("peer_wait_run") or 0, held=rep.get("held"),
                                held_from=rep.get("held_from", 0))
                h.stalls[1] = rep.get("late_total")
        h.links_of = links
        h.asks_text = ", ".join("%s %s" % (h.NAMES[c], links[c]["need"]) for c in sorted(links))
        h.held_text = ", ".join("%s %s" % (h.NAMES[c], links[c]["held"]) for c in sorted(links))

    def _adapt(self, st, r, now):
        """The room host's own _adapt_delay (HostModel), fed the lab's two consoles at run r."""
        h = st.get("host")
        if h is None:
            h = st["host"] = HostModel(self, st, now)
        self._feed(st, h, r)
        paced, h.was_lowered = h.paced, h.lowered
        h.relay.landed = None
        h.adapt()
        if h.lowered is not None and h.lowered[0] == r and h.relay.landed is not None:
            h.lowered = (h.relay.landed, h.lowered[1])      # dated where it lands, as main's (R11's step 2 review)
            h.relay.changed = max(h.relay.changed, h.relay.landed)
        if h.paced != paced:
            st["paced"] = [h.NAMES[c] for c in h.paced]
            fast = [h.NAMES[c] for c in h.relay.consoles if c not in h.paced]
            if fast:
                self._w("pace", paced=st["paced"], faster=fast,
                        why="%s faster than the session (sbhelper's pace rule): its waits and LEAD do not move the "
                            "delay" % ", ".join(fast))
        st["lowered"], st["lower_after"], st["backoff"] = h.lowered, h.lower_after, h.backoff

    def _change(self, st, to, why):
        have = st["sched"][-1][1]
        if to == have:
            return
        n = max(self.horizon(st), st["sched"][-1][0] + st["sched"][-1][2] + 1)     # never under a horizon B has
        e = (n, to, max(0, have - to))
        st["sched"].append(e)
        self._set_delay(st, e, why)

    def _set_delay(self, st, e, why):
        if "slack" in st:                   # the spare counts from a change on, B's report's too (the host's
            st["slack"].clear()             # held_from)
            st["slack_min"].clear()
            st["slack_from"] = None
        old = st["delay"]
        st["delay"] = e[1]
        st["changes"].append(dict(sample=e[0], delay=e[1], skip=e[2], was=old))
        self._w("delay", sample=e[0], was=old, why=why, skip=e[2], ask=st["ask"], peer_ask=st["peer_ask"])
        # the lab's model of #28 (not the lockstep's): the helper log says it as the lockstep's changes are said
        self.lab.sb.log.info("lab %s %s: input delay %d -> %d from sample %d (%s)", self.lab.label, st["step"], old,
                             e[1], e[0], why)

    def _w(self, ev, **kw):
        """A seats log row: every one carries the step's seats, delay mode and delay now (#20, 22:58Z)."""
        st = self.st or {}
        kw.setdefault("step", st.get("step"))
        now = self.delay_at(max(st["sat_run_full"], 0)) if st else None     # the sample our console takes now
        self.lab.log.write("seats", ev=ev, seats=st.get("nseats"), delay_mode=st.get("mode"), delay=now, **kw)

    def raw_end(self, run, session, now):
        st = self.st
        if not st:
            return
        bf = sorted(st["bytes_field"].values()) or [0]
        lag = sorted(st["watcher_lag"]) or [0.0]
        summary = dict(
            released=st["next_run"], crcs=st["crcs"], crc=st["crc"] & 0xFFFFFFFF,
            moved1=[s["moved1"] for s in st["seats"]], moved_more=[s["moved_more"] for s in st["seats"]],
            presses=[s["presses"] for s in st["seats"]], late_runs=len(st["late"]),
            late_by_leg=dict(collections.Counter(x[3] for x in st["late"])),
            gobacks=len(st["gobacks"]), gobacks_first=st["gobacks"][:64],
            held=len(st["held"]), held_runs=[h[0] for h in st["held"]][:64], slips=st["slips"][:64],
            delay=st["delay"], delay_mode=st["mode"], seats=st["nseats"], delay_start=st["delay0"],
            delay_changes=st["changes"][:64], delay_runs=dict(st["delay_runs"]),
            ask=st["ask"], waits=st["waits"], paced=st["paced"], rtt_ms=round(st["rtt"] * 1000, 1),
            rtt_src=st["rtt_src"], rtt_updates=st["rtt_n"], rtt_spikes=st["spikes"],
            pred_late_no_stall=len(st.get("pred_late", set()) - st.get("stall_runs", set())),
            stall_not_pred_late=len(st.get("stall_runs", set()) - st.get("pred_late", set())),
            stalls_net=stall_split(st)["net"], stalls_pace=stall_split(st)["pace"],
            peer_virtual=st["peer_virtual"], horizon_held=st["horizon_held"], sched_lost=st["sched_lost"],
            delay_late=len(st["delay_late"]), delay_late_first=st["delay_late"][:8],
            watcher_waits=st["watcher_waits"], watcher_lag_ms=dict(p50=round(lag[len(lag) // 2] * 1000, 1),
                                                 max=round(lag[-1] * 1000, 1)),
            bytes_per_field=dict(mean=round(sum(bf) / max(1, len(bf)), 2), max=bf[-1]),
            late_first=st["late"][:64])
        com = (run.whole or {}).get("common")
        t0 = st.get("rate_t0", st["t0"])
        if com and now > t0:                    # the console's field rate over the window (N4: logged, not checked)
            fields = com["end"][0] - com["start"][0]
            fps = fields / (now - t0)
            rate = dict(console_fields=fields, window_s=round(now - t0, 3), console_fps=round(fps, 2),
                        console_slow=fps < 55.0)
            summary.update(rate)
            self._w("console_rate", **rate)
        run.helper["seats"].update(summary)
        # the end row waits for the cross-check's verdict, which it carries
        end = dict(ev="end", seats=st["nseats"], delay_mode=st["mode"], delay=self.delay_at(max(st["sat_run_full"], 0)),
                   step=st["step"], **{k: v for k, v in summary.items() if k not in ("delay", "seats", "delay_mode")})
        run.helper["seats"]["late_all"] = [x[0] for x in st["late"]]    # every late run, for W7's join only
        key = (run.step.name, run.attempt)
        at = st["crc_at"]
        # the wait for the lab peer's rows never runs past the step's cap from its window's start: its budget, or the
        # window's own (its fields at RAW_MIN_FPS: a slower console's same fields end later)
        start = run.raw_until - run.step.raw_s if getattr(run, "raw_until", None) is not None else now
        until = max(now + XCHECK_WAIT_S, start + max(run.step.budget, getattr(run, "raw_cap", 0.0)))
        tail = stress_tail_run(run.step.meta.get("delay") or STRESS_DELAY) if run.step.meta.get("stress") else None
        run.helper["seats"]["stress_tail"] = tail
        x = dict(key=key, run=run, end=end, t=now, sent=-1e9, verdict=None, final=False, peer=None, crc_at=at,
                 tag=self.tag, until=until, tail=tail,
                 fields=st["p"]["fields"],
                 rows=rows_msg(key[0], key[1], at, st["p"]["fields"], st["peer_virtual"]), paired=bool(st["paired"]),
                 peer_virtual=st["peer_virtual"])
        self.xc[key] = x
        while len(self.xc) > 8:
            self.xc.popitem(last=False)
        self.st = None
        if not x["paired"]:
            self._x_final(x, None)          # alone: no lab peer's rows to compare
            return
        early = self.xc_early.pop(key, {})
        x["peer"], v = early.get("seat_rows"), early.get("seat_verdict")
        self._x_send(x, now)
        if v is not None:
            self.on_peer(v)
        self._x_judge(x)

    # ---- the cross-check: our rows against the lab peer's, on the runs both released ----

    def _x_send(self, x, now):
        x["sent"] = now
        self.lab._peer_send(x["rows"])

    def _x_judge(self, x):
        """With the lab peer's rows in: the one that released more (both, when the same) compares at the other's
        last run and tells it; the other waits for that."""
        if x["verdict"] is not None or x["peer"] is None or x["final"]:
            return
        mine, theirs = x["rows"], x["peer"]
        if mine["n"] < theirs["n"]:
            return
        m = theirs["n"]
        same = m > 0 and x["crc_at"][m - 1] == theirs["crc"]
        need = int(math.ceil(XCHECK_SHARE * x["fields"]))
        ok = same and m >= need
        v = dict(ok=ok, runs=m, n=mine["n"], peer_n=theirs["n"], by=self.lab.label, need=need)
        if same or m == 0:
            if not ok:              # the rows agree, but too few were compared to say the window was paired
                v["why"] = "compared %d of %d fields' rows (at least %d: XCHECK_SHARE %.2f); %s released %d, the " \
                           "lab peer %d (%s's verdict)" % (m, x["fields"], need, XCHECK_SHARE, self.lab.label,
                                                          mine["n"], theirs["n"], self.lab.label)
        else:
            blk, ours, tb = mine["block"], mine["blocks"], theirs.get("blocks", "")
            k = next((i for i in range(m // blk) if ours[8 * i:8 * i + 8] != tb[8 * i:8 * i + 8]), m // blk)
            v["first_rows"] = [k * blk, min(m, (k + 1) * blk) - 1]
            v["why"] = "rows 0-%d differ from the lab peer's, first in runs %d-%d (%s's verdict)" % (
                m - 1, v["first_rows"][0], v["first_rows"][1], self.lab.label)
        other = "B" if self.lab.label == "A" else "A"
        # the stress window's idle tail: a console still in it after its peer's window ended plays the peer seat as a
        # virtual idle one, the same pads (stress_tail_run)
        tail = x.get("tail")
        pvs = [(lbl, pv) for lbl, pv in ((self.lab.label, mine.get("pv")), (other, theirs.get("pv")))
               if pv and (tail is None or pv[1] < tail)]
        sw = [w for w in (switched(lbl, pv) for lbl, pv in pvs) if w]
        if sw and ok:               # one side played the peer seat virtual and the rows still agree: not paired
            ok = v["ok"] = False
            v["why"] = "the rows agree, but a lab peer seat was virtual (%s's verdict)" % self.lab.label
        if sw:
            v["switched"] = sw
            if not ok:
                v["why"] += "; " + "; ".join(sw)
        x["verdict"] = v
        self.lab._peer_send(dict(v, op="seat_verdict", step=x["key"][0], attempt=x["key"][1]))
        self._x_final(x, v)

    def on_peer(self, m):
        """The lab peer's rows (seat_rows) or its verdict (seat_verdict) for a step's attempt."""
        key = (m.get("step"), m.get("attempt"))
        x = self.xc.get(key)
        if x is None:
            if len(self.xc_early) < 8:
                self.xc_early.setdefault(key, {})[m.get("op")] = m
            return
        if m.get("op") == "seat_rows" and not x["paired"]:
            # we ran this attempt alone (no lab peer at its barrier): our rows are not its window's
            self.lab._peer_send(dict(op="seat_verdict", step=key[0], attempt=key[1], ok=None, by=self.lab.label,
                                     why="%s ran this attempt alone: no rows to compare" % self.lab.label))
        elif m.get("op") == "seat_rows":
            x["peer"] = m
            v = x["verdict"]
            if v is not None and v.get("by") == self.lab.label:
                # ours went out, and it sends its rows again: it never had our verdict
                self.lab._peer_send(dict(v, op="seat_verdict", step=key[0], attempt=key[1]))
            self._x_judge(x)
        elif m.get("op") == "seat_verdict" and x["verdict"] is None and x["paired"]:
            x["verdict"] = {k: v for k, v in m.items() if k not in ("op", "step", "attempt")}
            if not x["final"]:
                self._x_final(x, x["verdict"])

    def _x_final(self, x, verdict):
        """The verdict is in (or none can come): the step's helper record and its end row carry it."""
        x["final"] = True
        x["run"].helper.setdefault("seats", {})["xcheck"] = verdict
        x["end"]["xcheck"] = verdict
        self.lab.log.write("seats", **x["end"])
        x["run"] = x["end"] = None      # neither is kept past the verdict; our CRCs stay for its re-sends

    def _x_due(self, x):
        """When the wait for the lab peer's rows (or verdict) ends: XCHECK_WAIT_S after the later of our window's end
        and the peer's last LAB_SEAT for this attempt (it is still in its window), never past x["until"]."""
        return min(max(x["t"], self.peer_seen.get(x["tag"], x["t"])) + XCHECK_WAIT_S, x["until"])

    def _x_timeout(self, x, now):
        if x["final"] or now < self._x_due(x):
            return False
        if x["peer_virtual"] is not None:
            pv = x["peer_virtual"]
            v = dict(ok=False, why="the lab peer's console left the window (%s) and no verdict came" % switched(
                self.lab.label, [pv["seat"], pv["run"]]))
        else:
            v = dict(ok=False, why="no %s from the lab peer in %.0f s after its window and ours" % (
                "verdict" if x["peer"] is not None else "rows", XCHECK_WAIT_S))
        self._x_final(x, v)
        return True

    def judge_ready(self, run, now):
        """The session judges a SEAT step once its cross-check is final (the checker reads it)."""
        if run.step.probe != lw.P_SEAT:
            return True
        x = self.xc.get((run.step.name, run.attempt))
        if x is None or x["final"]:
            return True
        return self._x_timeout(x, now)

    def on_result(self, run, session):
        """W7: join the disc's stalls (its first 64) with every run we released late: a stall on a run we released
        late is the internet leg's, one we released in time the modem leg's."""
        r = run.result or {}
        h = run.helper.get("seats")
        if run.step.probe != lw.P_SEAT or not h:
            return
        late = set(h.pop("late_all", None) or [x[0] for x in h.get("late_first", [])])
        legs = collections.Counter()
        for s in r.get("stall_list", []):
            legs["internet" if s["run"] in late else "modem"] += 1
        h["stall_legs"] = dict(legs)
        if run.step.meta.get("stress"):         # #20 step 2: the input stress, against both seats' scripts
            h["stress"] = stress_report(r, session.session, int(run.step.meta.get("delay") or STRESS_DELAY))
            self.lab.log.write("seats", ev="stress", step=run.step.name, report=h["stress"])
        self.lab.log.write("seats", ev="stalls_by_leg", step=run.step.name, legs=dict(legs),
                           disc_stalls=r.get("stalls"), disc_stall_fields=r.get("stall_fields"), seats=h.get("seats"),
                           delay_mode=h.get("delay_mode"), delay=h.get("delay"))

    def next_due(self):
        due = [min(x["sent"] + XCHECK_RESEND_S, self._x_due(x)) for x in self.xc.values() if not x["final"]]
        return max(0.0, min(due) - self.lab.clock()) if due else None

    def tick(self):
        now = self.lab.clock()
        for x in list(self.xc.values()):
            if x["final"] or self._x_timeout(x, now):
                continue
            if now - x["sent"] >= XCHECK_RESEND_S:
                self._x_send(x, now)
