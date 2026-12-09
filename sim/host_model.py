"""Today's model, from helper/sbhelper.py (Lockstep, LsRelay, LsFeed) and notes/design.md's lockstep section.

One helper (player 0's) hosts. It bundles frame f once every seat's pad for f is in (at a sync point, every
watching console's too); the delay starts at LS_DELAY and rises to the largest new ask (a console waited: its round
trip in frames + LS_DELAY_MARGIN) by repeating a bundle, and falls by LEAD (the fewest bundles every hook held over
LS_LOWER_RUNS runs) by leaving out a pad frame equal to the bundle before it, put back with a backoff when a console
then waits. Each seat's helper feeds its Saturn under the FIFO window and repairs a lost bundle by going back once it
was sent max(LS_NAK_S, LS_NAK_RTTS round trips) ago (or at once when the Saturn's rx error count rose), on the hook's
stall repeat. Up-leg gaps take the pad of the run before (LsFeed.feed).

Simplified, and said so: one ask batch per bundle; no pace-setter exclusion (LS_PACE_STALLS) or floor from quick
consoles' asks in host, host+loop and host+loop/wait (host+loop+pace has them: the helper as it is; host+loop+floor is
switchboard aether-lower-rule); hooks send every run (v3 on a line under LS_FAST_RTT); adaptive mode only (no fixed
or breaks)."""

import heapq
import math
from array import array
from collections import deque

from . import common as K
from . import wire
from .metrics import LEGS, Downlink, Metrics, ceil_fields
from .pads import SYNC
from .session import FIELD_HZ, T0

LS_QUEUE2 = 32
LS_NAK_S = 0.4
LS_NAK_RTTS = 2.5
LS_DELAY_MARGIN = 3
LS_RTT_STALE_S = 10.0
LS_DELAY_MIN = 2
LS_LOWER_RUNS = 300
LS_LOWER_SPARE = 1
LS_LOWER_BACKOFF_S = (10.0, 80.0)
LS_PACE_STALLS = 0.02       # a player stalled on more than this share of the last LS_LOWER_RUNS bundles beside one that
                            # did not is faster than the session: its LEAD and waits do not move the delay, it asks
                            # without the margin, and that is its floor (Lockstep._adapt_delay)
LS_PACE_LAST = 0.05         # aether-lower-rule: never a player whose pad was the last in on more than this share
LS_FLOOR_RUNS = 1800        # aether-lower-rule: every player's ask is a floor this many bundles after its wait
INF = math.inf


class HostModel:
    name = "host"
    loop = False    # True: the ask covers the whole loop (switchboard aether-delay-ask), not the modem's round trip
    detach = False  # True: no wait for a watcher at a sync point; one not ready at the release is detached for the rest
                    # of the session (switchboard aether-watcher-detach)
    pace = False    # True: the helper's pace-setter rule (LS_PACE_STALLS) and its floor from faster consoles' asks
    floor = False   # True: aether-lower-rule: a player the host waits on is never faster, and every player's ask is a
                    # floor under a lowering until LS_FLOOR_RUNS after the wait that measured it

    def __init__(self, sess, keep_players=False):
        self.sess = sess
        self.keep_players = keep_players
        self.players_trace = None

    def run(self):
        sess, cfg = self.sess, self.sess.cfg
        N, n, w = cfg.seats, sess.n, cfg.width
        up, down, net = sess.lines()
        m = self.metrics = Metrics(sess, self.name)
        T = sess.period
        SY = SYNC[w]
        host, d0 = 0, cfg.host_delay0
        upser = K.up_ser(w)
        syncs = K.Syncs(sess.rounds)
        dl = [Downlink(down[c], c, m, cfg.reads_per_field, sess.boot[c], T[c]) for c in range(n)]
        cal = min(cfg.calib_s, sess.seconds)
        base_up = [K.med(up[c], cal, upser) for c in range(n)]
        base_dn = [K.med(down[c], cal, 6.0 / 1440.0) for c in range(n)]
        base_to = [0.0 if c == host else K.med(net[c][host], cal) for c in range(n)]
        base_from = [0.0 if c == host else K.med(net[host][c], cal) for c in range(n)]
        drop_at = sess.drop_at
        dead_t = [INF] * n          # when the host stops waiting for a dropped console (its helper's LS_END)
        for c in range(n):
            if drop_at[c] < INF and c != host:
                q = drop_at[c] + K.LS_QUIET_S
                dead_t[c] = q + net[c][host].eff(q)

        start = [array("d", [sess.boot[c]]) for c in range(n)]      # run's step start: its pad goes up then
        upa = [array("d") for _ in range(n)]                         # ... reaches its helper (gaps: next packet)
        uplost = [bytearray() for _ in range(n)]
        R = [array("d") for _ in range(n)]
        sent_at = [array("d") for _ in range(n)]
        alive = [True] * n
        sync_i = [0] * n
        load_end = [-INF] * n
        rdy_prev = [0.0] * n
        last = [None] * n            # (kind, sent, arr, count) of the last packet to each Saturn
        rtt, rtt_t = [None] * n, [0.0] * n
        loops = [deque(maxlen=LS_LOOP_RUNS) for _ in range(n)]   # host+loop: each bundle's loop outside the modem
        pend = [deque([0]) for _ in range(n)]       # runs whose LEAD (bundles held at the step) is not known yet
        held = [deque() for _ in range(n)]
        last_leg = [None] * n
        asks = []
        stall_b = [deque() for _ in range(N)]      # pace: bundles each player stalled on (last LS_LOWER_RUNS)
        last_in = deque()                           # pace: (bundle, the player whose pad was the last in)
        last_n = [0] * N                            # ... bundles in last_in per player
        ask_of = [0] * N                            # pace: each player's latest ask at the host, and its wait's bundle
        ask_b = [-INF] * N
        judged = None
        eff_prev = [0] * N
        eff_run = [-1] * N
        eff_src = [-1] * N
        srcs = [-1] * N

        def step_start(c, ns):
            """Run len(start[c])'s step begins at ns: its pad goes up."""
            r = len(start[c])
            start[c].append(ns)
            self._up(c, r, ns, up, upa, uplost, upser)
            pend[c].append(r)
            if c < N and ns < drop_at[c]:
                m.book.source(c, r, K.sent_pad(sess, syncs, c, r))

        for c in range(n):
            self._up(c, 0, start[c][0], up, upa, uplost, upser)
            if c < N:
                m.book.source(c, 0, K.sent_pad(sess, syncs, c, 0))

        def host_arr(c, r):
            """When the host has console c's run r (INF: never)."""
            if r >= len(upa[c]):
                return INF
            a = upa[c][r]
            return a if c == host else a + net[c][host].eff(a)

        rows, rowb = [], []
        brun = []                   # bundle -> the run whose pads it plays (a repeat: the one it repeats)
        lastin = []                 # bundle -> when the last player's pad for that run reached the host
        E = array("d")
        crit = array("i")
        crit_run = array("i")
        shift = repeat = lower = 0
        pnext = 0
        changed = 0
        lowered = None
        lower_after, backoff = 0.0, LS_LOWER_BACKOFF_S[0]
        frames = sess.frames
        idle = tuple([0] * N)
        end_t = INF
        last_b = 0

        for b in range(frames):
            e_prev = E[b - 1] if b else 0.0
            have = d0 + shift + repeat - lower
            # -- asks that reached the host: raise to the largest, put back a lowering a console then waited on
            want, batch = 0, []
            while asks and asks[0][0] <= e_prev:
                batch.append(heapq.heappop(asks))
            if self.pace and (batch or b % 60 == 0):
                judged = self._judged(N, alive, stall_b, last_n, b)
            if batch:
                cap = min(LS_QUEUE2 - 2, cfg.host_delay_cap or LS_QUEUE2)
                if self.pace:
                    for a in batch:
                        if a[1] < N:
                            ask_of[a[1]], ask_b[a[1]] = a[2], a[3]
                    # a faster player's ask loses the margin, and its waits never put a lowering back
                    batch = [a if a[1] >= N or a[1] in judged else (a[0], a[1], a[2] - LS_DELAY_MARGIN, -1)
                             for a in batch]
                top = max(batch, key=lambda a: a[2])
                want = min(top[2], cap)
                if lowered and any(a[3] >= lowered[0] for a in batch):
                    want = max(want, min(have + lowered[1], cap))
                    lower_after, backoff = e_prev + backoff, min(backoff * 2, LS_LOWER_BACKOFF_S[1])
                    lowered = None
                if want > have:
                    lift = want - have
                    if top[1] >= N and top[2] >= want:
                        m.watcher_raise += lift
                    if lower:
                        k = min(lift, lower)
                        lower -= k
                        lift -= k
                    repeat += lift
            if lowered and b - lowered[0] >= LS_LOWER_RUNS:
                lowered, backoff = None, LS_LOWER_BACKOFF_S[0]
            have = d0 + shift + repeat - lower
            if b % 60 == 0 and not repeat and not lower and e_prev >= lower_after and b - changed >= LS_QUEUE2:
                if self.pace:
                    floor = max([LS_DELAY_MIN] + [
                        ask_of[c] - LS_DELAY_MARGIN * (c not in judged) for c in range(N)
                        if ask_of[c] and alive[c] and (self.floor or c not in judged) and
                        (not self.floor or b - ask_b[c] < LS_FLOOR_RUNS)])
                    k = self._lower_k([held[c] if c in judged else None for c in range(N)], alive, changed, have,
                                      floor)
                else:
                    k = self._lower_k(held[:N] if self.loop else held, alive, changed, have)
                if k > 0:
                    lower += k
                    lowered, changed = (b, k), b
            # -- bundle b
            while True:
                if repeat and b and pnext >= d0:
                    row, eb = rows[-1], e_prev
                    repeat -= 1
                    shift += 1
                    changed = b
                    cs, cr = crit[-1], crit_run[-1]
                    run = None
                    break
                p = pnext
                run = p - d0
                rn = max(run, 0)
                t_need, cs, cr = e_prev, -1, rn
                t_last = -INF
                pads_ = list(idle)
                for s in range(N):
                    a = host_arr(s, rn)
                    if a > dead_t[s]:
                        a = dead_t[s]
                        pad, srcs[s] = 0, run
                    elif run < 0:
                        pad = 0
                    else:
                        pad, srcs[s] = self._eff_pad(s, run, sess, syncs, uplost, eff_prev, eff_run, eff_src)
                    if a == INF:
                        continue
                    pads_[s] = pad
                    t_last = max(t_last, a)
                    if a > t_need:
                        t_need, cs = a, s
                syncing = run >= 0 and syncs.in_wait(run)
                if syncing and self.detach:
                    if syncs.open_k() is not None and run == syncs.F[syncs.open_k()] + 1:     # the release
                        for c in range(N, n):
                            if alive[c] and t_need < min(host_arr(c, rn), dead_t[c]) < INF:
                                alive[c] = False        # it gets no more bundles: it never steps this one
                                m.watchers_detached += 1
                elif syncing:
                    t_w = max([min(host_arr(c, rn), dead_t[c]) for c in range(N, n) if alive[c]] or [0.0])
                    if t_w > t_need and t_w < INF:
                        if t_need >= cfg.warm_s:
                            m.watcher_delay_s += t_w - t_need
                            m.watcher_delay_events += 1
                        t_need = t_w
                row = tuple(pads_)
                if lower and b and p >= d0 and not syncing and row == rows[-1]:
                    lower -= 1
                    shift -= 1
                    changed = b
                    pnext += 1
                    if run >= 0:
                        for s in range(N):
                            m.decided(b, s, run, row[s], srcs[s])
                    continue
                eb = t_need
                pnext += 1
                if syncing and syncs.open_k() is not None and run == syncs.F[syncs.open_k()] + 1:
                    syncs.release(b)
                    m.syncs += 1
                break
            if eb == INF:
                end_t = e_prev
                m.notes["ended"] = "no console left to bundle for"
                break
            rows.append(row)
            if self.pace and run is not None and 0 <= cs < N:
                last_in.append((b, cs))
                last_n[cs] += 1
                while last_in[0][0] <= b - LS_LOWER_RUNS:
                    last_n[last_in.popleft()[1]] -= 1
            brun.append(run if run is not None else brun[-1])
            lastin.append(t_last if run is not None else lastin[-1])
            rb = K.row_bytes(row, w)
            rowb.append(rb)
            E.append(eb)
            crit.append(cs)
            crit_run.append(cr)
            m.delay(d0 + shift)
            if run is not None and run >= 0:
                for s in range(N):
                    m.decided(b, s, run, row[s], srcs[s])
            same = b > 0 and row == rows[b - 1]
            prev = rows[b - 1] if b else idle
            # -- each console's helper feeds its Saturn
            avail = [INF] * n
            rdy_at = [INF] * n
            for c in range(n):
                if not alive[c]:
                    continue
                rdy = eb if c == host else eb + net[host][c].eff(eb)
                if rdy < rdy_prev[c]:
                    rdy = rdy_prev[c]
                rdy_prev[c] = rdy
                if b >= LS_QUEUE2 - 1 and b - (LS_QUEUE2 - 1) < len(upa[c]):
                    rdy = max(rdy, upa[c][b - (LS_QUEUE2 - 1)])
                rdy_at[c] = rdy
                lp = last[c]
                if same and lp and lp[0] == "span" and rdy <= lp[1] and lp[3] < wire.SPAN_MAX:
                    arr, ts = lp[2], lp[1]
                    last[c] = (lp[0], lp[1], lp[2], lp[3] + 1)
                else:
                    size = wire.SPAN if same else wire.ls_down_size(prev, row, w)
                    ts, arr = dl[c].send(rdy, size)
                    if arr is None:
                        ts, arr = self._goback(c, b, ts, size, start, up, dl, rtt, m, upser, base_dn, drop_at)
                    last[c] = ("span" if same else "down", ts, arr, 1)
                avail[c] = arr
                r0 = brun[b]
                if self.loop and 0 <= r0 < len(upa[c]) and upa[c][r0] > load_end[c]:
                    # its pad in to the bundle back at its helper, less its lead on the last player's pad in
                    a_c = host_arr(c, r0)
                    lead = lastin[b] - a_c if a_c < lastin[b] < INF else 0.0
                    back = eb if c == host else eb + net[host][c].eff(eb)
                    loops[c].append(max(0.0, back - upa[c][r0] - lead))
                sent_at[c].append(ts)
                pq = pend[c]
                while pq and (arr > start[c][pq[0]] or b - pq[0] >= LS_QUEUE2 - 1):
                    r0 = pq.popleft()
                    held[c].append((r0, b - r0))
                hq = held[c]
                while len(hq) > LS_LOWER_RUNS + 50:
                    hq.popleft()
            # -- each console steps frame b
            for c in range(n):
                if not alive[c]:
                    continue
                s = start[c][b]
                if s >= drop_at[c]:
                    alive[c] = False
                    m.dropped.append(c)
                    if c == host:
                        end_t = s
                        m.notes["ended"] = "the host's console dropped its call"
                    continue
                a = avail[c]
                if a == INF:                # its call dropped while it waited
                    alive[c] = False
                    m.dropped.append(c)
                    if c == host:
                        end_t = s
                        m.notes["ended"] = "the host's console dropped its call"
                    continue
                if a <= s:
                    rb_t = s
                else:
                    rb_t = s + ceil_fields(a - s, T[c])
                    dur = rb_t - s
                    leg, other = self._why(c, b, s, rdy_at[c], eb, syncs, crit, crit_run, start, upa, host,
                                           base_up, base_dn, base_to, base_from, last_leg, dead_t, rb_t)
                    m.stall(c, s, dur, leg, other)
                    if self.pace and c < N:
                        stall_b[c].append(b)
                    if leg in LEGS:
                        last_leg[c] = (leg, rb_t)
                    # its helper times the wait (a bundle sent before a load measures nothing) and asks the host
                    if sent_at[c][b] > load_end[c]:
                        t_end = rb_t + upser + up[c].eff(rb_t)
                        x = t_end - sent_at[c][b]
                        if rtt[c] is not None and t_end - rtt_t[c] >= LS_RTT_STALE_S:
                            rtt[c] = min(rtt[c], x)
                        rtt[c] = x if rtt[c] is None else 0.8 * rtt[c] + 0.2 * x
                        rtt_t[c] = t_end
                        ask = rtt[c]
                        if self.loop and loops[c]:
                            q = sorted(loops[c])
                            ask = max(q[min(len(q) - 1, int(LS_LOOP_Q * len(q)))] + rtt[c], rtt[c])
                        need = int(math.ceil(ask / T[c])) + LS_DELAY_MARGIN
                        t_ask = t_end if c == host else t_end + net[c][host].eff(t_end)
                        if not (self.loop and c >= N):      # host+loop: a watcher never moves the delay
                            heapq.heappush(asks, (t_ask, c, need, b))
                R[c].append(rb_t)
                m.apply(c, b, rowb[b])
                if c < N:
                    m.played(c, b, rb_t, start[c])
                ns = rb_t + T[c]
                if sync_i[c] < len(syncs.F) and b == syncs.F[sync_i[c]]:
                    ns += ceil_fields(sess.loads[sync_i[c]][c], T[c])
                    load_end[c] = ns
                    sync_i[c] += 1
                step_start(c, ns)
            last_b = b
            if end_t < INF:
                break
        t_end = min(end_t, max(R[c][-1] for c in range(n) if len(R[c])))
        m.finish(sess, t_end, last_b - d0 - shift)
        m.notes["host_seat"] = host
        if self.keep_players:
            self.players_trace = ([bytes(R[c]) for c in range(N)], rowb[:])
        return m.summary(sess)

    # -- pieces ---------------------------------------------------------------------------------------------------
    @staticmethod
    def _up(c, r, s, up, upa, uplost, upser):
        a = s + upser + up[c].eff(s)
        if upa[c] and a < upa[c][-1]:
            a = upa[c][-1]
        upa[c].append(a)
        uplost[c].append(up[c].peek(s) is None)

    @staticmethod
    def _eff_pad(s, run, sess, syncs, uplost, eff_prev, eff_run, eff_src):
        """(the pad the host plays for run, the run it came from): the run's own, or (its packet lost) the one
        before's (LsFeed.feed)."""
        while eff_run[s] < run:
            r = eff_run[s] + 1
            if r < len(uplost[s]) and not uplost[s][r]:
                eff_prev[s] = K.sent_pad(sess, syncs, s, r)
                eff_src[s] = r
            eff_run[s] = r
        return eff_prev[s], max(eff_src[s], 0)

    def _judged(self, N, alive, stall_b, last_n, b):
        """The players whose LEAD and waits move the delay (Lockstep._adapt_delay's pace-setter rule)."""
        players = [c for c in range(N) if alive[c]]
        if b < LS_LOWER_RUNS:
            return set(players)
        share, last = {}, last_n
        for c in players:
            q = stall_b[c]
            while q and q[0] <= b - LS_LOWER_RUNS:
                q.popleft()
            share[c] = len(q) / float(LS_LOWER_RUNS)
        pace = [c for c in players if share[c] <= LS_PACE_STALLS]
        fast = [c for c in players if share[c] > LS_PACE_STALLS and
                not (self.floor and last[c] > LS_PACE_LAST * LS_LOWER_RUNS)]
        return set(c for c in players if c not in fast) if pace and fast else set(players)

    @staticmethod
    def _lower_k(held, alive, changed, have, floor=LS_DELAY_MIN):
        """held[c] None: not judged (pace), its LEAD does not hold a lowering."""
        mins = []
        for c, hq in enumerate(held):
            if not alive[c] or hq is None:
                continue
            win = [h for r, h in hq if r >= changed + LS_QUEUE2]
            if len(win) < LS_LOWER_RUNS:
                return 0
            mins.append(min(win[-LS_LOWER_RUNS:]))
        if not mins:
            return 0
        return min(min(mins) - 1 - LS_LOWER_SPARE, have - floor)

    @staticmethod
    def _goback(c, b, ts, size, start, up, dl, rtt, m, upser, base_dn, drop_at):
        """A lost bundle: the Saturn stalls on it and repeats its stall packet; its helper goes back once the bundle
        was sent max(LS_NAK_S, LS_NAK_RTTS round trips) ago, or at once when its rx error count rose (the
        corrupted bytes show in the next run's aux, which went up before the stall)."""
        t_stall = start[c][b]
        nak = max(LS_NAK_S, LS_NAK_RTTS * rtt[c]) if rtt[c] else LS_NAK_S
        rx_known = ts + base_dn[c] + 2.5 * T0 + upser + up[c].eff(ts + base_dn[c] + 2.5 * T0)
        j = 0
        while True:
            m.gobacks[c] += 1
            while True:
                rep = max(t_stall, ts) + j * K.STALL_REPEAT_S
                if rep >= drop_at[c]:
                    return ts, INF
                tj = rep + upser + up[c].eff(rep)
                if tj - ts >= nak or rx_known <= tj:
                    break
                j += 1
            dl[c].floor = tj
            ts2, arr = dl[c].send(tj, size)
            if arr is not None:
                return ts2, arr
            ts, j = ts2, j + 1
            rx_known = INF

    @staticmethod
    def _why(c, b, s_t, rdy, eb, syncs, crit, crit_run, start, upa, host, base_up, base_dn, base_to, base_from,
             last_leg, dead_t, now):
        """Which leg made console c wait for bundle b (W7), and whether another player's line caused it: the first
        hop along host -> c's helper -> its Saturn that, at its typical delay downstream, still misses the step."""
        if syncs.in_wait(b):
            return "sync", False
        if rdy + base_dn[c] <= s_t:
            return "modem", False                   # its own modem leg (or its FIFO window) was slow
        if c != host and eb + base_from[c] + base_dn[c] <= s_t:
            return "internet", False                # the host's bundle was late on its way to c's helper
        s = crit[b]
        r = crit_run[b]
        if s < 0 or r >= len(upa[s]):
            return "internet", False
        if dead_t[s] < math.inf and eb >= dead_t[s] - 1e-9:
            return "modem", s != c                  # waiting for a dropped call to be noticed
        up_x = (upa[s][r] - start[s][r]) - base_up[s]
        to_x = (eb - upa[s][r]) - base_to[s] if s != host else 0.0
        late = start[s][r] - start[c][r] if r < len(start[c]) else 0.0
        if late > T0 and late > up_x and late > to_x:
            ll = last_leg[s]
            if ll and now - ll[1] < 5.0:
                return ll[0], s != c                # it waited itself first: a stall passed on
            return "clock", s != c
        if up_x >= to_x:
            return "modem", s != c
        return "internet", s != c


LS_LOOP_RUNS, LS_LOOP_Q = 600, 0.95     # switchboard aether-delay-ask


class HostLoopModel(HostModel):
    """Today's model with the ask over the whole loop (switchboard aether-delay-ask, #20): the 95th percentile of the
    console's last 600 bundles' times from its pad reaching its helper to the bundle that plays it coming back, less
    its lead on the last player's pad in at the host, plus its modem round trip."""
    name = "host+loop"
    loop = True     # and watchers never move the delay (neither their asks nor their LEAD): switchboard #28
    detach = True   # and never hold a sync point: a late one is detached (switchboard aether-watcher-detach)


class HostLoopWaitModel(HostLoopModel):
    """host+loop as it was before switchboard aether-watcher-detach: the same delay ask over the whole loop and no
    watcher in the delay (#28), but a sync point still waits for every watching console. Paired with host+loop on
    the same seed, it isolates the detach's effect."""
    name = "host+loop/wait"
    detach = False


class HostPaceModel(HostLoopModel):
    """host+loop with the helper's pace-setter rule (LS_PACE_STALLS): a player that stalls on more than 2% of the last
    300 bundles beside one that does not is faster than the session, so its LEAD and waits do not move the delay, it
    asks without the margin, and that ask less the margin is the floor of a lowering. The helper as it is (switchboard
    main 85ae3a0)."""
    name = "host+loop+pace"
    pace = True


class HostFloorModel(HostPaceModel):
    """host+loop+pace with switchboard aether-lower-rule: a player whose pad was the last in at the host on more than
    5% of those bundles is never faster than the session, and every player's ask is a floor under a lowering until
    1800 bundles after the wait that measured it."""
    name = "host+loop+floor"
    floor = True
