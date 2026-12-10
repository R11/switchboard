"""The edge-decided model (#20, agreed with R11 at 14:44Z):

- Each seat's own helper is the only authority for that seat. At frame f's deadline it fixes the seat's input:
  the next change its Saturn sent in time, else the pad it last decided (an idle pad once its Saturn has been
  silent LS_QUIET_S: a dropped call). A late change takes the next open frame, in order, one change a frame, so no
  press is lost.
- The decided value goes from each seat's helper straight to every other helper, repeated in every packet until it
  gets through. Consoles wait only on that internet leg; a slow modem leg moves only its own player's presses.
- Pace, don't pause: a player console more than half a field behind the schedule makes every helper hold one frame,
  at most one a second (W5). Held frames are counted, not called pauses.
- Watchers are receive-only, play 1-2 s behind, and are never a wait-point: nothing a watcher does reaches a
  decision, the schedule or a player's bundle.

Choices #20 leaves open, modelled one way and named in README.md's open questions:
- The deadline is anchored to a schedule every helper shares (NTP-synced), S(f) = S0 + f/FIELD_HZ + holds; deadline
  D(f) = S(f) - H. Anchoring it to the deciding console's own runs would let its slow modem stall everyone again.
- At a sync point (a round end and its load) the schedule waits for the slowest player's load: those holds are
  free, since every player is on a load or wait screen. Watchers never move it; a late watcher skips the wait frames
  (LS_FREEZE proof pending) to catch up.
- The fixed delay comes from a calibration window (the first calib_s seconds): d = ceil((P + 1/2 field) / field),
  P the edge_path_q quantile of a press's whole path (up, internet, down as they happen together; not each leg's
  tail summed, #20 S0FF11EF). The deadline's lead takes H's share of it, U the modem-up budget, H the internet
  budget plus the modem-down budget, each the edge_q quantile. The modem
  budgets are the median seat's (modem_budget "median"): a worse line moves its own player's presses or stalls its
  own console instead of raising everyone's delay. The internet budget is the worst pair's, since every console
  waits on it.
- A down packet repeats the last edge_k frames' changes; a longer burst is repaired by going back on the Saturn's
  stall report. Loss-driven repair (edge_repair "loss", R11 05:57Z) sends no fixed repeats: every loss goes back."""

import math
from array import array

import numpy as np

from . import common as K
from . import delays
from . import lines as Lmod
from . import wire
from .metrics import Downlink, Metrics, ceil_fields
from .pads import SYNC
from .session import FIELD_HZ, T0, fifo_window, read_offsets

INF = math.inf
AHEAD = 60                      # runs past the decision a delay change lands (lab DELAY_AHEAD: every helper hears it)
LOWER_QUIET = 300               # runs after a raise before a lowering (helper LS_LOWER_RUNS)



def read_wait_max(cfg):
    """The longest wait, in fields, from a down packet's last byte to the read whose step plays it."""
    o = read_offsets(cfg)
    if len(o) == 1 or not cfg.read2_usable:
        return 1.0
    o = o + (1.0,)
    return max(b - a for a, b in zip(o, o[1:]))


def read_waits(cfg, rng, k):
    """k draws of that wait (an arrival at a uniform phase of the field): up to a field, or with the second read's
    bytes usable, to the next read. The old even split keeps its one draw."""
    o = read_offsets(cfg)
    if len(o) == 1 or not cfg.read2_usable:
        return rng.uniform(0.0, T0, k)
    if all(abs(x - i / len(o)) < 1e-12 for i, x in enumerate(o)):
        return rng.uniform(0.0, T0 / len(o), k)
    u = rng.uniform(0.0, 1.0, k)
    nxt = np.array(o[1:] + (1.0,))
    j = np.searchsorted(np.array(o), u, side="right") - 1
    return (nxt[j] - u) * T0

class _Tally:
    """A Downlink's counters for a replay that measures nothing else."""

    def __init__(self):
        self.overruns, self.lost_pkts = [0], [0]

    def down(self, c, t, nbytes):
        pass


class EdgeModel:
    name = "edge"

    def __init__(self, sess, keep_players=False):
        self.sess = sess
        self.keep_players = keep_players
        self.players_trace = None
        self.debug = None

    def budgets(self, up, down, net, t0=0.0, t1=None):
        """(U, inet budget, down budgets per console, per-console latest-arrival arrays, their seat), over [t0, t1)
        (default: the calibration window)."""
        sess, cfg = self.sess, self.sess.cfg
        N, n = cfg.seats, sess.n
        cal = min(cfg.calib_s, sess.seconds) if t1 is None else t1
        q = cfg.edge_q
        upser = K.up_ser(cfg.width)
        up_q = [up[s].eff_quantile(q, t0, cal) + upser for s in range(N)]
        U = max(up_q) if cfg.modem_budget == "max" else float(np.median(up_q))
        mx, arg = [], []
        for c in range(n):
            cols = [np.frombuffer(net[s][c].e, dtype=np.float32) for s in range(N) if s != c]
            if cols:
                a = np.vstack(cols)
                mx.append(array("f", a.max(axis=0).tobytes()))
                srcs = [s for s in range(N) if s != c]
                arg.append(srcs)
            else:
                mx.append(array("f", np.zeros(sess.slots, dtype=np.float32).tobytes()))
                arg.append([])
        k0, k = int(t0 * Lmod.GRID_HZ), int(cal * Lmod.GRID_HZ)
        inet = 0.0
        for c in range(N):
            a = np.frombuffer(mx[c], dtype=np.float32)[k0:k]
            a = a[np.isfinite(a)]
            if len(a):
                inet = max(inet, float(np.quantile(a, q)))
        # down: the line, a full FIFO window's wait (16 bytes in any fifo_window fields), the packet's own bytes, and
        # the read (the longest gap between reads, or a field when the second read's bytes wait for the main one)
        dn = [down[c].quantile(q, t0, cal) + (fifo_window(cfg) + read_wait_max(cfg)) * T0 +
              wire.FIFO / Lmod.MODEM_RATE for c in range(n)]
        return U, inet, dn, mx, arg, up_q

    @staticmethod
    def next_delay(d, want, f, last_raise):
        """The delay rule's step (B1 point 1, R11 11:33Z): a raise to what the last window asks for at once, a lowering
        one frame at a time and only LOWER_QUIET runs after the last raise."""
        if want > d:
            return want
        if want < d and f - last_raise >= LOWER_QUIET:
            return d - 1
        return d

    @staticmethod
    def repeats(cfg):
        """Frames of changes each down packet repeats: edge_k (fixed repair), none with loss-driven repair (a lost or
        overrun packet goes back on the hook's report, _goback) or on today's bundles."""
        if cfg.edge_wire != "change" or cfg.edge_repair == "loss":
            return 0
        return max(0, cfg.edge_k)

    def fifo_waits(self, seconds=None):
        """Each frame's wait in the sender's FIFO window over the calibration window, its bytes included: this
        session's decided rows (its players' pads, one frame a field) sent as run() sends them, through the
        sender's own window (Downlink: wire.FIFO bytes in any wire.WINDOW_FIELDS) on an otherwise ideal modem leg.
        The budget's FIFO term (R11 05:17Z: measured, not the window's worst case)."""
        sess, cfg = self.sess, self.sess.cfg
        N, w = cfg.seats, cfg.width
        frames = int(min(cfg.calib_s, sess.seconds) * FIELD_HZ) if seconds is None else int(seconds * FIELD_HZ)
        syncs = K.Syncs(sess.rounds)
        kk = self.repeats(cfg)
        ideal = Lmod.Line([0.0] * 8, rate=Lmod.MODEM_RATE, fifo=True)
        dl = Downlink.of(cfg, ideal, 0, _Tally())
        prev, changes, last = tuple([0] * N), [], None
        out = np.zeros(frames)
        for f in range(frames):
            if syncs.open_k() is not None and f > syncs.F[syncs.open_k()] + 1:
                syncs.release(f)
            row = tuple(K.sent_pad(sess, syncs, s, f) for s in range(N))
            ch = wire.toggles(prev, row)
            changes.append(ch)
            t0 = f * T0
            if ch == 0 and last and t0 <= last[0] and last[2] < wire.SPAN_MAX:
                last = (last[0], last[1], last[2] + 1)
            else:
                if cfg.edge_wire == "change":
                    size = wire.change_size(ch, tuple(changes[-1 - j] for j in range(1, kk + 1) if len(changes) > j))
                else:
                    size = wire.SPAN if ch == 0 else wire.ls_down_size(prev, row, w)
                ts, arr = dl.send(t0, size)
                last = (ts, arr if arr is not None else ts + size / Lmod.MODEM_RATE, 1)
            out[f] = last[1] - t0
            prev = row
        return out

    def path_budget(self, up, down, net, t0=0.0, t1=None, fw=None, per_seat=False):
        """The edge_path_q quantile of a press's whole path, as it happens: its up leg sent at t, the internet leg from
        when it reaches its helper, the down leg from when it reaches the receiver's helper (#20 S0FF11EF, A1: the sum
        of each leg's own quantile stacked three independent tails, 55-110 ms over the tail of the sum). Each seat's
        worst receiver (players only: a watcher never moves the delay, #28), the median seat's (modem_budget), plus
        the up packet's bytes. The down leg adds the sender's measured FIFO window wait and bytes (fifo_waits) before
        the line, and the console's read after it (a field's phase, uniform: reads_per_field a field)."""
        sess, cfg = self.sess, self.sess.cfg
        N = cfg.seats
        hz = Lmod.GRID_HZ
        k0 = int(t0 * hz)
        k1 = int((min(cfg.calib_s, sess.seconds) if t1 is None else t1) * hz)
        ix = np.arange(k0, k1)
        fixed = K.up_ser(cfg.width)
        if fw is None:
            fw = self.fifo_waits(None if t1 is None else t1)
        read = read_waits(cfg, np.random.default_rng([sess.seed, 9, k0]), len(ix))
        seats_p = []
        for s in range(N):
            u = np.frombuffer(up[s].e, dtype=np.float32).astype(np.float64)
            uk = u[k0:k1]
            ok_u = np.isfinite(uk)
            t1 = ix + np.where(ok_u, np.rint(uk * hz), 0).astype(np.int64)
            worst = 0.0
            for c in range(N):
                if c == s:
                    continue
                i = np.frombuffer(net[s][c].e, dtype=np.float32).astype(np.float64)
                # the down leg: the seat's own (B1 point 1: each helper's budget is its own console's legs; a
                # receiver's slow down leg stalls only that receiver), or the receiver's ("receiver": every seat's
                # path then runs through the worst line's down leg, and one bad line moves everyone's delay)
                d = np.frombuffer(down[s if cfg.edge_path_down == "own" else c].d, dtype=np.float32).astype(np.float64)
                ik = i[t1 % len(i)]
                ok = ok_u & np.isfinite(ik)
                t2 = t1 + np.where(ok, np.rint(ik * hz), 0).astype(np.int64)
                fk = fw[np.minimum(len(fw) - 1, (t2 / hz * FIELD_HZ).astype(np.int64))]
                t3 = t2 + np.rint(fk * hz).astype(np.int64)
                dk = d[t3 % len(d)]
                ok &= dk >= 0
                if ok.any():
                    worst = max(worst, float(np.quantile((uk + ik + fk + dk + read)[ok], cfg.edge_path_q)))
            seats_p.append(worst + fixed)
        if per_seat:
            return seats_p
        return max(seats_p) if cfg.modem_budget == "max" else float(np.median(seats_p))

    @staticmethod
    def measured_budget(modem, inet, fifo, phase_s, fixed, q, min_samples=30, bin_s=0.001):
        """The helper's EdgeDelay.budget (claude/edge 43c8517): the q quantile of the sum of a seat's measured legs, as
        histograms (modem round trips, half each internet round trip, the FIFO waits, a uniform read phase), plus the
        up packet's bytes; None (unknown: the delay kept) with fewer than min_samples modem round trips."""
        if len(modem) < min_samples:
            return None

        def hist(xs, scale=1.0):
            xs = np.asarray(xs, dtype=np.float64)
            xs = xs[np.isfinite(xs)]
            if not len(xs):
                return np.ones(1)
            b = np.bincount(np.maximum(0, np.rint(xs * scale / bin_s)).astype(np.int64))
            return b / float(b.sum())

        h = np.convolve(hist(modem), hist(inet, 0.5))
        h = np.convolve(h, hist(fifo))
        n = int(round(phase_s / bin_s))
        if n > 1:
            h = np.convolve(h, np.full(n, 1.0 / n))
        k = int(np.searchsorted(np.cumsum(h), q - 1e-12))
        return min(k, len(h) - 1) * bin_s + fixed

    @staticmethod
    def seat_delays(P, T, theta, up_share, dmin, cap=0, given=None):
        """Per-seat delay (R11 13:32Z): seat s's own path budget P_s (its up, the internet, its own down) gives it
        d_s = ceil((P_s + theta) / T), so a seat whose lines are slow takes the extra frames and every other seat keeps
        its own. Each console c plays offset o_c behind the shared schedule, the least with o_c - o_s >= (P_s + P_c) / 2
        + theta - d_s T for every pair (seat s's press up its line, across, and down c's: half each path, as round
        trips give), so a slow receiver's own console is the one that waits, not the others (longest paths, as
        delays.solve_offsets). Seat s's deadline lead h_s leaves up_share of P_s for its up leg."""
        N = len(P)
        d = [max(dmin, int(math.ceil((P[s] + theta) / T - 1e-9))) for s in range(N)]
        if given is not None:           # the delay rule's own (a lowering one frame at a time): offsets for those
            d = list(given)
            P = [min(P[s], d[s] * T - theta) for s in range(N)]
        elif cap:                         # no seat more than `cap` frames over the median seat's: past that its own
            top = sorted(d)[N // 2] + cap   # console waits out its line's spikes instead
            d = [min(x, top) for x in d]
            P = [min(P[s], d[s] * T - theta) for s in range(N)]
        o = [0.0] * N
        for _ in range(N + 1):
            moved = False
            for a in range(N):
                for c in range(N):
                    if a != c and o[a] + (P[a] + P[c]) / 2 + theta - d[a] * T > o[c] + 1e-12:
                        o[c] = o[a] + (P[a] + P[c]) / 2 + theta - d[a] * T
                        moved = True
            if not moved:
                break
        lo = min(o)
        o = [x - lo for x in o]
        h = [max(0.0, d[a] * T - theta - o[a] - up_share * P[a]) for a in range(N)]
        return d, o, h

    def run(self):
        sess, cfg = self.sess, self.sess.cfg
        N, n, w = cfg.seats, sess.n, cfg.width
        up, down, net = sess.lines()
        m = Metrics(sess, self.name)
        T = sess.period
        SY = SYNC[w]
        upser = K.up_ser(w)
        syncs = K.Syncs(sess.rounds)
        dl = [Downlink.of(cfg, down[c], c, m, sess.boot[c], T[c]) for c in range(n)]
        kk = self.repeats(cfg)
        LAG = kk + 1
        U, inet_q, dn_q, mx, mx_src, up_q = self.budgets(up, down, net)
        dn_b = max(dn_q[:N]) if cfg.modem_budget == "max" else float(np.median(dn_q[:N]))
        H = inet_q + dn_b
        H0 = H
        theta = 0.5 * T0
        if cfg.edge_delay:              # a delay given (e.g. today's model's)
            d = max(LAG + 1, int(cfg.edge_delay))
        else:
            d = max(LAG + 1, int(math.ceil((self.path_budget(up, down, net) + theta) / T0)))
        H = H * max(0.0, d * T0 - theta) / (U + H)      # the up budget and the deadline's lead share the delay in
                                                        # the proportion they ask for
        m.notes["edge_budgets_ms"] = {"up": round(U * 1000, 1), "internet": round(inet_q * 1000, 1),
                                      "down": round(dn_b * 1000, 1), "H": round(H * 1000, 1)}
        pp = cfg.edge_per_player and not cfg.edge_delay
        ps = cfg.edge_seat_delay and not cfg.edge_delay and not pp
        live = cfg.edge_reeval_s > 0 and not cfg.edge_delay and not pp and not ps
        pps = pp or ps                  # every seat its own delay and every console its own offset
        # per-seat re-evaluation (helper EdgeSeats, R11 13:32Z/15:32Z): every edge_reeval_s each seat's delay from its
        # own path over the last edge_reeval_s, capped at the median seat's + edge_seat_cap, raised at once, lowered a
        # frame at a time only LOWER_QUIET runs after that seat's last raise; measured as edge_measure says
        seat_live = ps and cfg.edge_seat_reeval and cfg.edge_reeval_s > 0
        fw_all = self.fifo_waits(sess.seconds) if live or seat_live else None
        next_eval = min(cfg.calib_s, sess.seconds) + cfg.edge_reeval_s
        sched, last_raise, want_d = [], -LOWER_QUIET, d     # sched: (frame it lands at, delay, deadline lead)
        if pp:
            # per-player delay (delays.py): each seat's own d_s, each console's own offset o_c, each seat's own
            # deadline lead h_s, from every seat's and pair's budgets over the same calibration window
            cal = min(cfg.calib_s, sess.seconds)
            Ibud = [[0.0 if a == b else net[a][b].eff_quantile(cfg.edge_q, 0.0, cal) for b in range(N)]
                    for a in range(N)]
            if cfg.edge_pp_modem == "median":
                Us, DNs = [U] * N, [dn_b] * N
            else:
                Us, DNs = up_q, dn_q[:N]
            sol = delays.solve(Us, DNs, Ibud, T0, theta, LAG + 1)
            dS, oC, hS = sol["d"], sol["o"] + [max(sol["o"])] * (n - N), sol["h"]
            m.fixed_delay = None
            m.notes["edge_per_player"] = {
                "d": dS, "d_ms": [round(x * T0 * 1000, 1) for x in dS], "offset_ms": [round(x * 1000, 1) for x in oC[:N]],
                "lead_ms": [round(x * 1000, 1) for x in hS], "own_need": sol["own_need"], "pair_need": sol["pair_need"],
                "rtt_ms": [[round(x * 1000, 1) for x in r] for r in sol["rtt"]],
                "up_ms": [round(x * 1000, 1) for x in Us], "down_ms": [round(x * 1000, 1) for x in DNs],
                "modem": cfg.edge_pp_modem}
            Href = max(hS)
        elif ps:
            Pd = self.path_budget(up, down, net, per_seat=True)
            dS, oS, hS = self.seat_delays(Pd, T0, theta, U / (U + H0), LAG + 1, cfg.edge_seat_cap)
            up_share = U / (U + H0)
            s_target, s_raise, s_sched, s_P = list(dS), [-LOWER_QUIET] * N, [], list(Pd)
            s_trace, s_evals, s_initial = [], [], list(dS)
            oC = oS + [max(oS)] * (n - N)
            m.fixed_delay = None
            m.notes["edge_seat_delay"] = {"d": dS, "path_ms": [round(x * 1000, 1) for x in Pd],
                                          "offset_ms": [round(x * 1000, 1) for x in oS],
                                          "lead_ms": [round(x * 1000, 1) for x in hS]}
            Href = max(hS)
        else:
            dS, oC, hS = [d] * N, [0.0] * n, [H] * N
            m.fixed_delay = d
            Href = H
        dmax = max(dS)
        drop_at = sess.drop_at
        quiet_at = [a + K.LS_QUIET_S for a in drop_at]
        S0 = max(sess.boot[:N]) + Href + 2 * T0
        hold = 0.0
        last_hold = -INF
        Sarr, Dls = array("d"), array("d")
        slots, hz = sess.slots, Lmod.GRID_HZ

        start = [array("d", [sess.boot[c]]) for c in range(n)]
        upa = [array("d") for _ in range(n)]
        R = [array("d") for _ in range(n)]
        alive = [True] * n
        sync_i = [0] * n
        avail = [array("d") for _ in range(n)]
        sent = [array("d") for _ in range(n)]
        rdyA = [array("d") for _ in range(n)]
        self_hold = [-INF] * n
        base_dn = [K.med(down[c], min(cfg.calib_s, sess.seconds), 8.0 / Lmod.MODEM_RATE) for c in range(n)]
        rdy_prev = [0.0] * n
        last = [None] * n
        lostq = [[] for _ in range(n)]
        nxt = [0] * N
        lastq = [0] * N
        last_dec = [0] * N
        pend = [[] for _ in range(N)]
        pend_i = [0] * N
        rows, rowb, changes = [], [], []
        sync_done = set()
        frames = sess.frames
        idle = tuple([0] * N)

        uplost = None if cfg.edge_up_repeat else [bytearray() for _ in range(n)]
        modem_s = [[] for _ in range(N)]        # each seat's helper: (when, round trip) its modem leg's samples
        leadq = [[] for _ in range(N)]          # steps whose LEAD packet is not resolved yet: (run, poll, arrival)
        measured = seat_live and cfg.edge_measure != "oracle"
        lead_on = measured and cfg.edge_measure == "lead"

        def add_up(c, r, s):
            """Run r's pad reaches its helper (with up repeats: in the first packet that gets through)."""
            a = s + upser + up[c].eff(s)
            if upa[c] and a < upa[c][-1]:
                a = upa[c][-1]
            upa[c].append(a)
            if uplost is not None:
                uplost[c].append(up[c].peek(s) is None)

        def step_start(c, ns):
            r = len(start[c])
            start[c].append(ns)
            if c < N:
                add_up(c, r, ns)
                if ns < drop_at[c]:
                    m.book.source(c, r, K.sent_pad(sess, syncs, c, r))

        for c in range(N):
            add_up(c, 0, start[c][0])
            m.book.source(c, 0, K.sent_pad(sess, syncs, c, 0))

        for f in range(frames + LAG):
            if f < frames:
                Sf = S0 + f * T0 + hold
                if live and Sf - Href >= next_eval:
                    # every helper's last edge_reeval_s seconds of its own legs: the delay it asks for now
                    t1 = Sf - Href
                    t0 = max(0.0, t1 - cfg.edge_reeval_s)
                    P = self.path_budget(up, down, net, t0, t1, fw_all)
                    want = max(LAG + 1, int(math.ceil((P + theta) / T0)))
                    to = self.next_delay(want_d, want, f, last_raise)
                    if to != want_d:
                        if to > want_d:
                            last_raise = f
                        Uw, Iw, DNw, _, _, _ = self.budgets(up, down, net, t0, t1)
                        Hw = Iw + (max(DNw[:N]) if cfg.modem_budget == "max" else float(np.median(DNw[:N])))
                        sched.append((f + AHEAD, to, Hw * max(0.0, to * T0 - theta) / (Uw + Hw)))
                        want_d = to
                    next_eval += cfg.edge_reeval_s
                if seat_live and Sf - Href >= next_eval:
                    t1 = Sf - Href
                    t0 = max(0.0, t1 - cfg.edge_reeval_s)
                    if measured:
                        P = []
                        fwk = fw_all[int(t0 * FIELD_HZ):int(t1 * FIELD_HZ)]
                        ts = np.arange(t0, t1, 1.0)         # INFO round trips: every INFO_S 1 s with each peer
                        ix = (ts * hz).astype(np.int64)
                        phase = T0 / cfg.reads_per_field if cfg.edge_lead_phase else 0.0
                        for s in range(N):
                            ms = modem_s[s]
                            cut = 0
                            while cut < len(ms) and ms[cut][0] < t1 - 2 * cfg.edge_reeval_s:
                                cut += 1
                            del ms[:cut]
                            mod = [x for t, x in ms if t0 <= t <= t1]
                            inet = []
                            for p_ in range(N):
                                if p_ != s:
                                    a1 = np.frombuffer(net[s][p_].e, dtype=np.float32)
                                    a2 = np.frombuffer(net[p_][s].e, dtype=np.float32)
                                    inet.append(a1[ix % len(a1)].astype(np.float64) + a2[ix % len(a2)])
                            inet = np.concatenate(inet) if inet else np.zeros(1)
                            P.append(self.measured_budget(mod, inet, fwk, phase, upser, cfg.edge_path_q))
                    else:
                        P = self.path_budget(up, down, net, t0, t1, fw_all, per_seat=True)
                    want = [None if p_ is None else max(LAG + 1, int(math.ceil((p_ + theta) / T0 - 1e-9))) for p_ in P]
                    s_evals.append((round(t1, 1), [None if p_ is None else round(p_ * 1000, 1) for p_ in P], want))
                    known = sorted(x for x in want if x is not None)
                    if known:
                        top = known[len(known) // 2] + cfg.edge_seat_cap if cfg.edge_seat_cap else 10 ** 6
                        for s in range(N):
                            if want[s] is None:
                                continue
                            to = self.next_delay(s_target[s], min(want[s], top), f, s_raise[s])
                            if to != s_target[s]:
                                if to > s_target[s]:
                                    s_raise[s] = f
                                s_sched.append((f + AHEAD, s, to))
                                s_target[s] = to
                            s_P[s] = P[s]
                    next_eval += cfg.edge_reeval_s
                if seat_live and s_sched and f >= s_sched[0][0]:
                    while s_sched and f >= s_sched[0][0]:
                        _, s, dn = s_sched.pop(0)
                        s_trace.append((f, s, dn))
                        dS[s] = dn
                    # each seat's deadline lead for its delay now; consoles keep their offsets
                    hS = [max(0.0, dS[a] * T0 - theta - oS[a] - up_share * min(s_P[a], dS[a] * T0 - theta))
                          for a in range(N)]
                    dmax = max(dmax, max(dS))
                if sched and f >= sched[0][0]:
                    _, d, Hn = sched.pop(0)
                    dS, hS = [d] * N, [Hn] * N
                    Href = Hn
                    dmax = max(dmax, d)
                    m.fixed_delay = None
                mrow = f - LAG - 1
                # -- the schedule: a sync point's load (free), then drift and stalls (one frame a second)
                k = syncs.open_k()
                if k is not None and k not in sync_done and mrow >= syncs.F[k]:
                    sync_done.add(k)
                    fk = syncs.F[k]
                    res = [start[c][fk + 1] - oC[c] for c in range(N) if alive[c] and len(start[c]) > fk + 1]
                    if res:
                        need = max(res) + (f - fk - 1) * T0
                        if need > Sf:
                            hold += need - Sf
                            m.sync_hold_s += need - Sf
                            Sf = need
                if mrow >= 0 and Sf - Href - last_hold >= cfg.hold_every_s and not syncs.in_wait(mrow):
                    for c in range(N):
                        if alive[c] and len(R[c]) > mrow and R[c][mrow] - Sarr[mrow] - oC[c] > theta:
                            hold += T0
                            Sf += T0
                            last_hold = Sf - Href
                            m.holds += Dl >= cfg.warm_s
                            if self.debug is not None:
                                self.debug.append((round(Dl, 2), c, mrow, round((R[c][mrow] - Sarr[mrow] - oC[c]) / T0, 2)))
                            break
                Dl = Sf - Href
                if Dls and Dl < Dls[-1]:        # a raise's longer lead never moves a deadline back
                    Dl = Dls[-1]
                Sarr.append(Sf)
                Dls.append(Dl)
                # -- every seat's helper decides frame f
                row = []
                for s in range(N):
                    Ds = Sf - hS[s]
                    ds = dS[s]
                    intended = f - ds
                    known = len(start[s]) - 1
                    ps = pend[s]
                    while nxt[s] <= known and upa[s][nxt[s]] <= Ds and start[s][nxt[s]] < drop_at[s]:
                        r = nxt[s]
                        if uplost is not None and uplost[s][r]:
                            nxt[s] += 1                 # no up repeats: a lost up packet's run is never seen
                            continue
                        pad = K.sent_pad(sess, syncs, s, r)
                        if pad != lastq[s]:
                            ps.append((r, pad))
                            lastq[s] = pad
                        nxt[s] += 1
                    i = pend_i[s]
                    if i < len(ps) and ps[i][0] + ds <= f:
                        dec = ps[i][1]
                        m.decided(f, s, intended, dec, ps[i][0])
                        pend_i[s] = i + 1
                        if pend_i[s] > 256:
                            del ps[:pend_i[s]]
                            pend_i[s] = 0
                    elif Ds >= quiet_at[s]:
                        dec = 0
                        if last_dec[s]:
                            m.decided(f, s, intended, 0, intended)
                    else:
                        dec = last_dec[s]
                    last_dec[s] = dec
                    row.append(dec)
                row = tuple(row)
                prev = rows[-1] if rows else idle
                rows.append(row)
                rowb.append(K.row_bytes(row, w))
                ch = wire.toggles(prev, row)
                changes.append(ch)
                if pps:
                    for s in range(N):
                        m.delay(dS[s])
                else:
                    m.delay(d)
                k = syncs.open_k()
                if k is not None and f > syncs.F[k] + dmax and \
                        all(row[s] == SY for s in range(N) if Sf - hS[s] < quiet_at[s]):
                    syncs.release(f)
                    m.syncs += 1
                # -- every console's helper: the latest seat's value in, then down its modem
                slot = int(Dl * hz) % slots
                if pps:
                    DsA = [Sf - hS[s] for s in range(N)]
                    slA = [int(x * hz) % slots for x in DsA]
                for c in range(n):
                    if not alive[c]:
                        avail[c].append(INF)
                        sent[c].append(INF)
                        rdyA[c].append(INF)
                        continue
                    if pps:
                        rdy = DsA[c] if c < N else -INF
                        for s in range(N):
                            if s != c:
                                x = DsA[s] + net[s][c].e[slA[s]]
                                if x > rdy:
                                    rdy = x
                    else:
                        rdy = Dl + mx[c][slot]
                    if rdy < rdy_prev[c]:
                        rdy = rdy_prev[c]
                    rdy_prev[c] = rdy
                    t0 = rdy
                    lp = last[c]
                    same = ch == 0
                    if same and lp and t0 <= lp[0] and lp[2] < wire.SPAN_MAX and \
                            (cfg.edge_wire == "change" or lp[3]):
                        ts, arr = lp[0], lp[1]
                        last[c] = (lp[0], lp[1], lp[2] + 1, lp[3])
                    else:
                        if cfg.edge_wire == "change":
                            size = wire.change_size(ch, tuple(changes[-1 - j] for j in range(1, kk + 1)
                                                              if len(changes) > j))
                        else:
                            size = wire.SPAN if same else wire.ls_down_size(prev, row, w)
                        ts, arr = dl[c].send(t0, size)
                        last[c] = (ts, arr, 1, same)
                    if arr is None:
                        lostq[c].append(f)
                        avail[c].append(INF)
                    else:
                        avail[c].append(arr)
                        if lostq[c]:
                            keep = []
                            for u in lostq[c]:
                                if f - u <= kk:
                                    avail[c][u] = arr
                                    m.repairs[c] += 1
                                else:
                                    keep.append(u)
                            lostq[c] = keep
                    sent[c].append(ts)
                    rdyA[c].append(rdy)
                if f % 600 == 0:
                    for c in range(n):
                        if alive[c]:
                            for s in range(N):
                                if s != c and Sf - hS[s] + net[s][c].eff(Sf - hS[s]) > rdyA[c][f] + 1e-6:
                                    m.violations += 1
            if lead_on:
                # a step's LEAD: bundles g.. it held at its poll (lsnet ls_poll: rx_next - run, at most 30); its packet
                # went right after (ls_offer); the newest held bundle's send to that packet bounds down + up above
                for c in range(N):
                    q_, i, av = leadq[c], 0, avail[c]
                    while i < len(q_):
                        g0, rt_, ta = q_[i]
                        k, lim = g0 + 1, min(g0 + 30, len(av))
                        while k < lim and av[k] <= rt_:
                            k += 1
                        if k == len(av) and k < g0 + 30:
                            break
                        modem_s[c].append((ta, ta - sent[c][k - 1]))
                        i += 1
                    del q_[:i]
            # -- every console steps frame g (LAG behind, so a lost packet's repair is known)
            g = f - LAG
            if g < 0 or g >= frames:
                continue
            for c in range(n):
                if not alive[c]:
                    continue
                s = start[c][g]
                if s >= drop_at[c]:
                    alive[c] = False
                    m.dropped.append(c)
                    continue
                a = avail[c][g]
                if a == INF:
                    a = self._goback(c, g, s, sent, avail, lostq, dl, up, down, base_dn, upser, m, drop_at, f)
                    if a == INF:
                        alive[c] = False
                        m.dropped.append(c)
                        continue
                prevR = R[c][-1] if R[c] else None
                target = Sarr[g] + oC[c] + (cfg.watcher_buffer_s if c >= N else 0.0)
                waiting = syncs.in_wait(g)
                if c >= N and cfg.watcher_skip_waits and prevR is not None and waiting and s > target + T0:
                    rt = a if a > prevR else prevR      # a late watcher passes a wait frame at once (FREEZE)
                    m.w_skipped += 1
                    R[c].append(rt)
                    m.apply(c, g, rowb[g])
                    self._next(c, g, rt, 0.0, T, sync_i, syncs, sess, step_start)
                    continue
                # pacing: a console ahead of the schedule waits a field (at most one a second; any number while
                # every player is on a load or wait screen, at the start, or for a watcher)
                hold_to = s
                if target - s > theta:
                    if c >= N or waiting or s < cfg.warm_s:
                        hold_to = s + ceil_fields(target - theta - s, T[c])
                    elif s - self_hold[c] >= cfg.hold_every_s:
                        hold_to = s + T[c]
                        self_hold[c] = s
                rt0 = s if a <= s else s + ceil_fields(a - s, T[c])
                rt = rt0 if rt0 > hold_to else hold_to
                if rt0 > s and rt0 >= hold_to:
                    if waiting:
                        leg, other = "sync", False
                    elif rdyA[c][g] + base_dn[c] <= s:
                        leg, other = "modem", False     # it would not have waited on a typical modem leg
                    else:
                        leg, other = "internet", True
                    m.stall(c, s, rt0 - s, leg, other)
                elif rt > s and c < N:
                    m.stall(c, s, rt - s, "sync" if waiting else "pacing")
                if rt < a - 1e-9:
                    m.violations += 1
                if measured and c < N:
                    if a > s:                   # it waited: the hook polls through it and sends when the bundle came
                        ta = a + upser + up[c].eff(a)
                        modem_s[c].append((ta, ta - sent[c][g]))
                    elif lead_on and (not R[c] or rt - R[c][-1] <= 2 * T[c] + 1e-9):
                        leadq[c].append((g, rt, rt + upser + up[c].eff(rt)))   # not the first step after a load
                R[c].append(rt)
                m.apply(c, g, rowb[g])
                if c < N:
                    m.played(c, g, rt, start[c])
                if c >= N:
                    lag = rt - target
                    if lag > m.w_lag_max and rt >= cfg.warm_s:
                        m.w_lag_max = lag
                self._next(c, g, rt, T[c], T, sync_i, syncs, sess, step_start)
        t_end = max(R[c][-1] for c in range(n) if len(R[c]))
        m.finish(sess, t_end, frames - dmax)
        if pps:
            m.delay_changes = 0
        if seat_live:
            m.delay_changes = len(s_trace)
            m.notes["edge_seat_live"] = {"measure": cfg.edge_measure, "changes": s_trace, "evals": s_evals,
                                         "initial": s_initial,
                                         "final": list(dS)}
        if self.keep_players:
            self.players_trace = ([bytes(R[c]) for c in range(N)], rowb[:])
        return m.summary(sess)

    @staticmethod
    def _next(c, g, rt, step, T, sync_i, syncs, sess, step_start):
        """Console c's next step: a field on, plus its load after a sync point's frame."""
        ns = rt + step
        if sync_i[c] < len(syncs.F) and g == syncs.F[sync_i[c]]:
            ns += ceil_fields(sess.loads[sync_i[c]][c], T[c])
            sync_i[c] += 1
        step_start(c, ns)

    @staticmethod
    def _goback(c, g, s, sent, avail, lostq, dl, up, down, base_dn, upser, m, drop_at, f):
        """More than edge_k packets in a row lost: the hook sees the bad bytes (a check or an overrun) at its next
        FIFO read and says so in its next up packet; its helper resends from there at once."""
        ts = sent[c][g]
        seen = ts + base_dn[c] + 2 * T0
        if seen < s:
            seen = s
        if seen >= drop_at[c]:
            return INF
        tj = seen + upser + up[c].eff(seen)
        m.gobacks[c] += 1
        arr = tj + wire.FIFO / Lmod.MODEM_RATE + down[c].eff(tj)
        if dl[c].floor < tj:
            dl[c].floor = tj
        for u in range(g, min(f + 1, len(avail[c]))):  # past the session's last frame nothing more was sent
            if avail[c][u] < arr or avail[c][u] == INF:
                avail[c][u] = arr
        lostq[c] = [u for u in lostq[c] if u > f]
        return arr
