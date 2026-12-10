"""What a run measures (#20's data list W1-W7, plus the scaling numbers), the same for both models."""

import bisect
import collections
import math
import zlib

from . import wire
from .session import FIELD_HZ, T0, fifo_window

LEGS = ("modem", "internet", "clock")      # pauses: the modem leg, the internet leg (W7), or clock drift (host)
QUIET = ("sync", "pacing")                 # waits that are not pauses: a sync point's wait, a pacing hold
DIGEST_EVERY = 600                          # helper LS_DIGEST_EVERY
HIST = 65                                   # bytes per field 0..64 (64: 64 or more)


class PressBook:
    """Each seat's presses (a bit going from released to pressed) as its console sent them, matched in order with
    the presses the decided stream plays: moved (played after the run it was meant for) or lost (never played)."""

    def __init__(self, seats, width):
        self.bits = [1 << i for i in range(8 * width)]
        self.src = [[collections.deque() for _ in self.bits] for _ in range(seats)]
        self.prev_src = [0] * seats
        self.prev_dec = [0] * seats
        self.last_src = [-1] * seats
        self.sync = {1: 0xFF, 2: 0xFFFF}[width]
        self.presses = self.moved1 = self.moved_more = self.lost = self.phantom = 0
        self.moved_frames = 0
        self.seat = [[0, 0, 0, 0] for _ in range(seats)]     # per seat: presses, moved 1, moved > 1, lost

    def source(self, seat, run, pad):
        if pad == self.sync:
            return
        up = pad & ~self.prev_src[seat]
        self.prev_src[seat] = pad
        if up:
            for i, b in enumerate(self.bits):
                if up & b:
                    self.src[seat][i].append(run)

    def decided(self, seat, run, pad, src):
        """The decided stream plays pad as the input of `run`, carrying the state its console sent at run `src`
        (src <= run; earlier when a late change was moved, or a lost up packet was filled from the run before).
        Each bit that rises is the earliest press of that bit since the last decided state's source; any other
        press of it in that span, or before it, can never be played: lost."""
        got = []
        q_all = self.src[seat]
        last = self.last_src[seat]
        self.last_src[seat] = src
        for q in q_all:
            while q and q[0] <= last:
                q.popleft()
                self.presses += 1
                self.lost += 1
                self.seat[seat][0] += 1
                self.seat[seat][3] += 1
        if pad == self.sync:
            return got
        up = pad & ~self.prev_dec[seat]
        self.prev_dec[seat] = pad
        for i, b in enumerate(self.bits) if up else ():
            if up & b:
                q = q_all[i]
                if not q or q[0] > src:
                    self.phantom += 1
                    continue
                n = q.popleft()
                got.append(n)
                self.presses += 1
                self.seat[seat][0] += 1
                mv = run - n
                if mv > 0:
                    self.moved_frames += mv
                    if mv == 1:
                        self.moved1 += 1
                        self.seat[seat][1] += 1
                    else:
                        self.moved_more += 1
                        self.seat[seat][2] += 1
        self._drop_upto(q_all, src, seat)
        return got

    def _drop_upto(self, q_all, src, seat):
        """Presses at or before src that this state did not play (two of one button played as one, or pressed and
        released between two states the decided stream carries) can never be played: lost."""
        for q in q_all:
            while q and q[0] <= src:
                q.popleft()
                self.presses += 1
                self.lost += 1
                self.seat[seat][0] += 1
                self.seat[seat][3] += 1

    def close(self, last_run):
        """Presses sent at least 120 runs before the last run played and never played: lost."""
        for seat, qs in enumerate(self.src):
            for q in qs:
                while q and q[0] < last_run - 120:
                    q.popleft()
                    self.presses += 1
                    self.lost += 1
                    self.seat[seat][0] += 1
                    self.seat[seat][3] += 1


class Metrics:
    def __init__(self, sess, model):
        cfg = sess.cfg
        self.model = model
        self.seats, self.n = cfg.seats, sess.n
        self.warm = cfg.warm_s
        self.pause_s = cfg.pause_ms / 1000.0
        self.book = PressBook(cfg.seats, cfg.width)
        self.pressed = {}               # (frame, seat) -> the runs whose presses that frame plays
        self.react = []                 # press to reaction (s): its step's start to its own console playing it
        self.ep = [None] * self.n               # current stall episode per console: [start, end, dur, {leg: s}, other]
        self.stalls = collections.Counter()     # (leg) -> stall episodes of players
        self.pauses = collections.Counter()
        self.pause_other = 0                    # pauses whose cause was another player's line
        self.seat_stalls = [0] * cfg.seats      # per player: stall episodes, pauses, pauses from another's line
        self.seat_pauses = [0] * cfg.seats
        self.seat_pause_other = [0] * cfg.seats
        self.stall_s = collections.Counter()
        self.quiet = collections.Counter()      # sync / pacing waits of players (count)
        self.quiet_s = collections.Counter()
        self.w_stalls = self.w_pauses = 0       # watchers' stalls outside sync points
        self.w_stall_s = 0.0
        self.w_lag_max = 0.0
        self.w_skipped = 0
        self.watcher_delay_s = 0.0              # W4: session time every player spent waiting on a watcher
        self.watcher_delay_events = 0
        self.watcher_raise = 0                  # host: delay frames added on a watcher's ask
        self.watchers_detached = 0              # host+loop: watchers not ready at a sync point's release
        self.holds = 0                          # W5: frames the schedule held for a late player (session-wide)
        self.session_s = 0.0
        self.sync_hold_s = 0.0
        self.delay_sum = self.delay_n = 0
        self.delay_hist = collections.Counter()     # delay -> bundles made at it
        self.delay_steps = []                       # (bundle, delay) at each change, in order
        self.stalls_at = collections.Counter()      # delay -> players' stall episodes that began at it
        self.delay_min, self.delay_max = 10 ** 9, 0
        self.delay_changes = 0
        self.fixed_delay = None
        self.hist = [[0] * HIST for _ in range(self.n)]     # W1: bytes arriving per field, per console
        self.fcur = [None] * self.n
        self.facc = [0] * self.n
        self.down_bytes = [0] * self.n
        self.overruns = [0] * self.n
        self.lost_pkts = [0] * self.n
        self.repairs = [0] * self.n
        self.gobacks = [0] * self.n
        self.digests = [dict() for _ in range(self.n)]
        self.crc = [0] * self.n
        self.applied = [0] * self.n
        self.desyncs = 0
        self.violations = 0
        self.dropped = []
        self.active_s = [0.0] * self.n
        self.syncs = 0
        self.notes = {}

    # -- stalls ---------------------------------------------------------------------------------------------------
    def stall(self, c, t, dur, leg, other=False):
        """Console c waited dur seconds from t at a step, for this reason (a LEGS leg, or a QUIET one)."""
        if t < self.warm or dur <= 0:
            return
        if c >= self.seats:
            if leg != "sync":
                e = self.ep[c]
                if e is not None and t - e[1] < 3 * T0:
                    e[1] = t + dur
                    e[2] += dur
                else:
                    self._close_w(c)
                    self.ep[c] = [t, t + dur, dur, None, False]
            return
        if leg in QUIET:
            self.quiet[leg] += 1
            self.quiet_s[leg] += dur
            return
        e = self.ep[c]
        if e is not None and t - e[1] < 3 * T0:
            e[1] = t + dur
            e[2] += dur
            e[3][leg] = e[3].get(leg, 0.0) + dur
            e[4] = e[4] or other
            return
        self._close(c)
        self.ep[c] = [t, t + dur, dur, {leg: dur}, other, getattr(self, "_last_delay", None)]

    def _close(self, c):
        e = self.ep[c]
        self.ep[c] = None
        if e is None:
            return
        leg = max(e[3], key=e[3].get)
        self.stalls[leg] += 1
        self.stalls_at[e[5]] += 1
        self.stall_s[leg] += e[2]
        self.seat_stalls[c] += 1
        if e[2] >= self.pause_s - 1e-9:
            self.pauses[leg] += 1
            self.pause_other += e[4]
            self.seat_pauses[c] += 1
            self.seat_pause_other[c] += e[4]

    def _close_w(self, c):
        e = self.ep[c]
        self.ep[c] = None
        if e is None:
            return
        self.w_stalls += 1
        self.w_stall_s += e[2]
        if e[2] >= self.pause_s - 1e-9:
            self.w_pauses += 1

    # -- bytes into a Saturn --------------------------------------------------------------------------------------
    def down(self, c, t, nbytes):
        if t < self.warm:
            return
        self.down_bytes[c] += nbytes
        k = int(t * FIELD_HZ)
        cur = self.fcur[c]
        if cur is None:
            self.fcur[c], self.facc[c] = k, nbytes
            return
        if k == cur:
            self.facc[c] += nbytes
            return
        h = self.hist[c]
        h[min(HIST - 1, self.facc[c])] += 1
        h[0] += k - cur - 1
        self.fcur[c], self.facc[c] = k, nbytes

    # -- the decided stream --------------------------------------------------------------------------------------
    def delay(self, d):
        if self.delay_n and d != self._last_delay:
            self.delay_changes += 1
            self.delay_steps.append((self.delay_n, d))
        self._last_delay = d
        self.delay_sum += d
        self.delay_n += 1
        self.delay_hist[d] += 1
        self.delay_min = min(self.delay_min, d)
        self.delay_max = max(self.delay_max, d)

    def decided(self, frame, seat, run, pad, src):
        """The decided stream's frame `frame` plays seat's pad as run's input (PressBook.decided); its presses are
        timed when the seat's own console plays that frame (played)."""
        got = self.book.decided(seat, run, pad, src)
        if got:
            self.pressed.setdefault((frame, seat), []).extend(got)

    def played(self, c, frame, t, start):
        """Console c plays frame at t: each press of its own seat in it, from the start of the step that sampled
        it (start[run]); waits and pauses included."""
        runs = self.pressed.pop((frame, c), None)
        if runs and t >= self.warm:
            for n in runs:
                self.react.append(t - start[n])

    def apply(self, c, frame, row_bytes):
        """Console c plays this row as frame `frame` (in order)."""
        self.crc[c] = zlib.crc32(row_bytes, self.crc[c])
        self.applied[c] = frame + 1
        if (frame + 1) % DIGEST_EVERY == 0:
            self.digests[c][frame + 1] = self.crc[c]

    def finish(self, sess, end_t, last_run):
        for c in range(self.n):
            if c < self.seats:
                self._close(c)
            else:
                self._close_w(c)
            if self.fcur[c] is not None:
                self.hist[c][min(HIST - 1, self.facc[c])] += 1
        self.book.close(last_run)
        # W6: every console's digest at every checkpoint it reached must agree
        marks = collections.defaultdict(set)
        for c in range(self.n):
            for f, crc in self.digests[c].items():
                marks[f].add(crc)
        self.desyncs = sum(1 for v in marks.values() if len(v) > 1)
        for c in range(self.n):
            end = min(end_t, sess.drop_at[c])
            self.active_s[c] = max(0.0, end - self.warm)
        self.session_s = max(0.0, end_t - self.warm)

    # -- summary --------------------------------------------------------------------------------------------------
    def summary(self, sess):
        cfg = sess.cfg
        ph = sum(self.active_s[:self.seats]) / 3600.0
        wh = sum(self.active_s[self.seats:]) / 3600.0
        sh = self.session_s / 3600.0
        per = lambda x: x / ph if ph else 0.0           # noqa: E731
        per_s = lambda x: x / sh if sh else 0.0         # noqa: E731 - session-wide: every player sees it
        hist = [0] * HIST
        for c in range(self.seats + cfg.watchers):
            for i, v in enumerate(self.hist[c]):
                hist[i] += v
        fields = sum(hist)
        mean = sum(i * v for i, v in enumerate(hist)) / fields if fields else 0.0
        p99 = _hist_q(hist, 0.99)
        mx = max((i for i, v in enumerate(hist) if v), default=0)
        budget = wire.FIFO / fifo_window(cfg)
        pr = self.book.presses
        out = {
            "model": self.model,
            "player_hours": ph,
            "session_hours": sh,
            "watcher_hours": wh,
            "W6_desyncs": self.desyncs,
            "pauses_per_10h": 10 * per(sum(self.pauses.values())),
            "W7_pauses_per_10h": {k: 10 * per(self.pauses[k]) for k in LEGS},
            "pauses_from_another_players_line_per_10h": 10 * per(self.pause_other),
            "W2_stalls_per_h": per(sum(self.stalls.values())),
            "W7_stalls_per_h": {k: per(self.stalls[k]) for k in LEGS},
            "stall_s_per_h": per(sum(self.stall_s.values())),
            "sync_waits_per_h": per(self.quiet["sync"]),
            "W5_pacing_holds_per_session_h": per_s(self.holds),
            "W5_paced_waits_per_h": per(self.quiet["pacing"]),
            "W3_presses": pr,
            "W3_moved1_per_1000": 1000.0 * self.book.moved1 / pr if pr else 0.0,
            "W3_moved_more_per_1000": 1000.0 * self.book.moved_more / pr if pr else 0.0,
            "presses_lost": self.book.lost,
            "press_to_reaction_frames": _lag(self.react),
            "presses_phantom": self.book.phantom,
            "delay_frames": {"fixed": self.fixed_delay,
                             "mean": self.delay_sum / self.delay_n if self.delay_n else None,
                             "min": self.delay_min if self.delay_n else None, "max": self.delay_max,
                             "changes": self.delay_changes,
                             "bundles_at": {d: n for d, n in sorted(self.delay_hist.items())},
                             "stalls_at": {d: n for d, n in sorted(self.stalls_at.items()) if d is not None}},
            "W1_down_bytes_per_field": {"mean": mean, "p99": p99, "max": mx, "budget_mean": budget,
                                        "mean_Bps": mean * FIELD_HZ, "budget_Bps": budget * FIELD_HZ},
            "overruns": sum(self.overruns), "down_packets_lost": sum(self.lost_pkts),
            "gobacks": sum(self.gobacks), "repairs": sum(self.repairs),
            "W4_watcher_delay_s_per_session_h": per_s(self.watcher_delay_s),
            "W4_watcher_delay_events": self.watcher_delay_events,
            "W4_watcher_raised_delay_frames": self.watcher_raise,
            "watchers_detached": self.watchers_detached,
            "watcher_stalls_per_h": self.w_stalls / wh if wh else 0.0,
            "watcher_pauses_per_h": self.w_pauses / wh if wh else 0.0,
            "watcher_lag_max_s": self.w_lag_max,
            "watcher_wait_frames_skipped": self.w_skipped,
            "sync_points": self.syncs,
            "sync_hold_s": self.sync_hold_s,
            "dropped_consoles": self.dropped,
            "invariant_violations": self.violations,
            "per_seat": {"hours": [a / 3600.0 for a in self.active_s[:self.seats]], "stalls": self.seat_stalls,
                         "pauses": self.seat_pauses, "pauses_other": self.seat_pause_other,
                         "presses": [x[0] for x in self.book.seat], "moved1": [x[1] for x in self.book.seat],
                         "moved_more": [x[2] for x in self.book.seat], "lost": [x[3] for x in self.book.seat]},
        }
        out.update(self.notes)
        return out


def _hist_q(hist, q):
    total = sum(hist)
    if not total:
        return 0
    k, acc = q * total, 0
    for i, v in enumerate(hist):
        acc += v
        if acc >= k:
            return i
    return len(hist) - 1


def _lag(v):
    v = sorted(x / T0 for x in v)
    if not v:
        return {"n": 0, "p50": None, "p90": None, "p99": None, "max": None}
    q = lambda p: v[min(len(v) - 1, int(p * len(v)))]       # noqa: E731
    return {"n": len(v), "p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "max": v[-1]}


class Downlink:
    """A helper's bytes to its Saturn: never more than FIFO bytes in any 1.5 fields (helper LS_FIFO_WIN_S; the
    window halves when the hook reads twice a field), down the modem line, into the 16-byte FIFO the hook empties at
    each read. Reads fall on the console's own field grid (a wait or a hold lasts whole fields, so the grid holds).
    Bytes arrive at the line's rate, spread over each packet's last n/rate seconds; more than FIFO bytes between two
    reads overrun it, and the packet that overran is lost (counted)."""

    def __init__(self, line, c, metrics, reads=1, phase=0.0, period=T0, win_fields=None, offsets=None):
        """win_fields: the window in fields (None: the old even split, 1.5 over the reads); offsets: each field's
        reads as shares of the field (None: evenly spaced). Cfg-driven callers pass Downlink.of(cfg, ...)."""
        self.line, self.c, self.m = line, c, metrics
        self.cap = wire.FIFO
        self.win_s = (wire.WINDOW_FIELDS / reads if win_fields is None else win_fields) * T0
        self.read_s = period / reads
        self.period = period
        offs = tuple(offsets) if offsets is not None else None
        if offs is not None and all(abs(o - i / len(offs)) < 1e-12 for i, o in enumerate(offs)):
            offs = None                 # evenly spaced: the reads are read_s apart
        self.offs = offs
        self.phase = phase
        self.rate = line.rate or 1e9
        self.win = collections.deque()
        self.wbytes = 0
        self.k = None               # the read interval bytes are landing in, and how many so far
        self.kbytes = 0.0
        self.floor = 0.0
        self.last = 0.0

    @classmethod
    def of(cls, cfg, line, c, metrics, phase=0.0, period=T0):
        """The downlink a config's hook and helper make (session.fifo_window, session.read_offsets)."""
        from .session import fifo_window, read_offsets
        return cls(line, c, metrics, cfg.reads_per_field, phase, period, fifo_window(cfg), read_offsets(cfg))

    def _ri(self, t):
        """The read interval t falls in (interval k ends at read k + 1)."""
        if self.offs is None:
            return int((t - self.phase) // self.read_s)
        x = (t - self.phase) / self.period
        f = math.floor(x)
        j = bisect.bisect_right(self.offs, x - f) - 1
        return int(f) * len(self.offs) + max(0, j)

    def _rbounds(self, k):
        if self.offs is None:
            return self.phase + k * self.read_s, self.phase + (k + 1) * self.read_s
        R = len(self.offs)
        f, j = divmod(k, R)
        hi = self.offs[j + 1] if j + 1 < R else 1.0
        return self.phase + (f + self.offs[j]) * self.period, self.phase + (f + hi) * self.period

    def _room(self, t, nb):
        win, ws = self.win, self.win_s
        while True:
            while win and win[0][0] <= t - ws:
                self.wbytes -= win.popleft()[1]
            if self.wbytes + nb <= self.cap:
                return t
            t = win[0][0] + ws + 1e-9

    def _land(self, a, nb):
        """Bytes of one packet ending at a: False if they overran the FIFO."""
        t0 = a - nb / self.rate
        k0 = self._ri(t0)
        k1 = self._ri(a)
        if k0 == k1:                    # the usual case: the whole packet lands between two reads
            if k1 != self.k:
                self.k, self.kbytes = k1, 0.0
            self.kbytes += nb
            return self.kbytes <= self.cap + 0.5
        ok = True
        per = self.rate
        for k in range(k0, k1 + 1):
            rlo, rhi = self._rbounds(k)
            lo = max(t0, rlo)
            hi = min(a, rhi)
            x = (hi - lo) * per if k1 > k0 else nb
            if k != self.k:
                self.k, self.kbytes = k, 0.0
            self.kbytes += x
            if self.kbytes > self.cap + 0.5:
                ok = False
        return ok

    def send(self, t, nbytes):
        """(when it went, when its last byte arrived or None if lost or overrun)."""
        if t < self.floor:
            t = self.floor
        if t < self.last:
            t = self.last
        if nbytes <= self.cap:          # the usual case: one piece
            win, ws = self.win, self.win_s
            while win and win[0][0] <= t - ws:
                self.wbytes -= win.popleft()[1]
            if self.wbytes + nbytes > self.cap:
                t = self._room(t, nbytes)
            win.append((t, nbytes))
            self.wbytes += nbytes
            self.last = t
            _, a = self.line.send(t, nbytes)
            if a is not None and self._land(a, nbytes):
                self.m.down(self.c, a, nbytes)
                return t, a
            if a is not None:
                self.m.overruns[self.c] += 1
            self.m.lost_pkts[self.c] += 1
            return t, None
        first, arr, lost = None, None, False
        left = nbytes
        while left > 0:
            piece = min(left, self.cap)
            left -= piece
            t = self._room(t, piece)
            if first is None:
                first = t
            self.win.append((t, piece))
            self.wbytes += piece
            _, a = self.line.send(t, piece)
            if a is None:
                lost = True
                continue
            if not self._land(a, piece):
                self.m.overruns[self.c] += 1
                lost = True
                continue
            self.m.down(self.c, a, piece)
            arr = a
        self.last = first
        if lost:
            self.m.lost_pkts[self.c] += 1
            return first, None
        return first, arr


def ceil_fields(x, period):
    return math.ceil(x / period - 1e-9) * period
