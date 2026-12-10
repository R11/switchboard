#!/usr/bin/env python3
"""Edge-decided lockstep (#20, B1 validated by R11 11:33Z): the delay rule (EdgeDelay).
/usr/bin/python3 -m unittest -v test_edge"""

import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_e2e  # noqa: E402

sb = test_e2e.sb
HERE = os.path.dirname(os.path.abspath(__file__))


def a_leg():
    with open(os.path.join(HERE, "edge_a_leg.json")) as f:
        return json.load(f)


class Delay(unittest.TestCase):
    def test_s0ff11ef_a_leg_gives_the_sims_delay_within_a_field(self):
        """S0FF11EF console A's first 60 s of S1's A/A line, its helper-to-helper echoes over them and the sim's FIFO
        waits for two seats on that line: the sim (aether-sim 8ca421f, path q0.995, two reads) chose 13 fields."""
        d = a_leg()
        e = sb.EdgeDelay(reads=2)
        for i, x in enumerate(d["modem_rtt_ms"]):
            e.modem(i * 0.03, x / 1000.0)
        for i, x in enumerate(d["internet_rtt_ms"]):
            e.internet(i * 0.016, x / 1000.0)
        for i, x in enumerate(d["fifo_wait_ms"]):
            e.fifo(i * sb.EDGE_FIELD_S, x / 1000.0)
        want = d["sim_delay"]["fields"]
        self.assertLessEqual(abs(e.fields(e.budget(60.0)) - want), 1)

    def test_the_budget_is_the_tail_of_the_sum_not_the_sum_of_the_tails(self):
        e = sb.EdgeDelay(reads=2)
        for i in range(1000):
            e.modem(i * 0.05, 0.100 + (0.060 if i % 100 == 0 else 0.0))     # 1% spikes on each leg, never together
            e.internet(i * 0.05, 0.020 + (0.060 if i % 100 == 50 else 0.0))
            e.fifo(i * 0.05, 0.003)
        b = e.budget(50.0)
        self.assertLess(b, 0.190)          # one spike, its leg's (the legs' tails summed: 0.215)
        self.assertGreater(b, 0.100 + 0.010)

    def test_only_the_last_window_counts(self):
        e = sb.EdgeDelay(reads=2)
        for i in range(600):
            e.modem(i * 0.1, 0.300)
            e.internet(i * 0.1, 0.020)
        for i in range(600, 1200):
            e.modem(i * 0.1, 0.100)
            e.internet(i * 0.1, 0.020)
        self.assertLess(e.budget(120.0), 0.150)

    def test_a_raise_at_once_a_lowering_one_frame_after_300_quiet_runs(self):
        nd = sb.EdgeDelay.next_delay
        self.assertEqual(nd(15, 18, 1000, 900), 18)
        self.assertEqual(nd(15, 12, 1000, 900), 15)
        self.assertEqual(nd(15, 12, 1200, 900), 14)
        self.assertEqual(nd(15, 15, 5000, 0), 15)

    def test_too_few_modem_round_trips_is_unknown_not_a_short_path(self):
        e = sb.EdgeDelay(reads=2)
        for i in range(sb.EDGE_MIN_SAMPLES - 1):
            e.modem(i * 1.0, 0.300)
        self.assertIsNone(e.budget(59.0))
        e.modem(59.0, 0.300)
        self.assertGreater(e.budget(59.0), 0.300)


    def test_lead_round_trips_alone_give_a_budget_without_the_reads_phase_again(self):
        """A LEAD sample runs to the step that read its bundle, so the read's phase is in it; a wait's is not."""
        lead, wait = sb.EdgeDelay(reads=1), sb.EdgeDelay(reads=1)
        for i in range(3600):
            lead.lead(i / 60.0, 0.100)
            wait.modem(i / 60.0, 0.100)
        self.assertAlmostEqual(lead.budget(60.0), 0.100 + lead.up_s, delta=0.0015)
        self.assertGreater(wait.budget(60.0) - lead.budget(60.0), 0.9 * sb.EDGE_FIELD_S)

    def test_a_thin_window_raises_but_never_lowers(self):
        T = sb.EDGE_FIELD_S
        e = sb.EdgeDelay(reads=2)
        for i in range(100):
            e.lead(i * 0.5, 0.080)
        self.assertEqual(e.fields(e.budget(50.0, 12)), 12)     # 100 samples ask fewer: kept
        self.assertLess(e.fields(e.budget(50.0)), 12)
        hi = sb.EdgeDelay(reads=2)
        for i in range(100):
            hi.lead(i * 0.5, 16 * T)
        self.assertGreater(hi.fields(hi.budget(50.0, 12)), 12)  # ... a raise goes through
        for i in range(100, 300):
            e.lead(i * 0.2, 0.080)
        self.assertLess(e.fields(e.budget(60.0, 12)), 12)       # 300 in the window: it lowers


class Lead(unittest.TestCase):
    """--sync edge's always-on modem leg (#20, likeagfeld 2026-12-10 11:42Z): an A4 hook's packet for run r goes right
    after the step that held bundle r + LEAD - 1, so its arrival less that bundle's send is >= the round trip."""

    F = 1 / 60.0
    DOWN, UP, DELAY = 0.035, 0.025, 12

    def run_line(self, runs=600, pause=None, goback=None, delay=DELAY):
        """One console stepping every field behind a fixed modem line; its helper releases bundle r + delay when run
        r's pad arrives. pause: (run, fields) the console stops before that run; goback: the run whose packet is
        followed by a spurious go-back (a STALL with an rx error), its resends paced out by the FIFO window."""
        import heapq
        clock = Clock()
        f = sb.LsFeed(0, 1, 0, clock)
        f.fast = True
        hook = sb.LsDownParser(1)
        for fr in range(delay):
            f.add(fr, bytes([fr & 0x3F]))
        ev, n, leads, fifo = [], [0], [], []

        def at(t, kind, x):
            n[0] += 1
            heapq.heappush(ev, (t, n[0], kind, x))

        def pump(t):
            clock.t = t
            out = f.out()
            if out:
                at(t + self.DOWN, "down", out)
        t0, off = 1000.0, 0.0
        at(t0 - 0.5, "up", (0, sb.LS_LEAD_NONE))
        for r in range(1, runs):
            if pause and r == pause[0]:
                off += pause[1] * self.F
            at(t0 + r * self.F + off, "step", r)
        while ev:
            t, _, kind, x = heapq.heappop(ev)
            clock.t = t
            if kind == "down":
                hook.feed(x)
            elif kind == "step":
                lo = min(hook.next - x, 30)
                self.assertGreater(lo, 0, "the delay covers the line")
                at(t + self.UP, "up", (x, lo))
            elif kind == "up":
                r, lo = x
                f.feed(sb.ls_up(r, 0, 0, v2=True, lead=lo | sb.LS_LEAD_EVERY))
                f.add(r + delay, bytes([(r + delay) & 0x3F]))
                if r == goback:
                    f.aux["rx_bad"] += 1
                    f.feed(sb.ls_up(r, 0, sb.LS_STALL, v2=True, lead=sb.LS_LEAD_NONE | sb.LS_LEAD_EVERY))
                    self.assertEqual(f.sent, r)
                pump(t)
                while f.lead_samples:
                    leads.append(f.lead_samples.popleft()[1])
            elif kind == "pump":
                pump(t)
            if f.sent < f.have and kind != "pump":
                at(t + 0.004, "pump", None)
            while f.fifo_samples:
                fifo.append(f.fifo_samples.popleft()[1])
        return f, leads, fifo

    def test_a_covered_line_measures_its_round_trip_every_step_with_no_waits(self):
        f, x, _ = self.run_line()
        self.assertEqual(f.waits, 0)
        self.assertGreater(len(x), 200)
        self.assertGreaterEqual(min(x), self.DOWN + self.UP - 1e-9)
        self.assertLessEqual(max(x), self.DOWN + self.UP + self.F + 0.005)

    def test_a_bundle_that_sat_out_a_console_pause_is_no_sample(self):
        f, x, _ = self.run_line(pause=(300, 5))
        self.assertGreater(len(x), 200)
        self.assertLessEqual(max(x), self.DOWN + self.UP + self.F + 0.005)

    def test_a_bundle_resent_by_a_go_back_is_no_sample(self):
        f, x, _ = self.run_line(goback=300, delay=20)
        self.assertEqual(f.naks, 1)
        self.assertGreater(f.resent, 0)
        self.assertGreater(len(x), 200)
        self.assertGreaterEqual(min(x), self.DOWN + self.UP - 1e-9)

    def test_the_fifo_wait_is_measured_from_release_to_send(self):
        _, _, w = self.run_line()
        self.assertGreater(len(w), 200)
        self.assertGreaterEqual(min(w), 0.0)
        self.assertLess(max(w), 0.25)                       # the start's burst of DELAY bundles through the window
        self.assertLess(max(w[20:]), 1.5 * self.F)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Seats(unittest.TestCase):
    """The lockstep host's per-seat delays (R11 13:32Z and 15:32Z): each seat's own path, capped at median + 2,
    raised at once, lowered one field at a time 300 runs after that seat's last raise, every 60 s."""

    T = sb.EDGE_FIELD_S

    def b(self, fields):
        return (fields - 0.5) * self.T - 0.001         # the budget that asks for exactly this many fields

    def test_each_seat_gets_its_own_paths_delay(self):
        p = sb.EdgeSeats(4)
        self.assertEqual(p.evaluate(30.0, 1800, [self.b(12)] * 4, [12] * 4), [])     # not a minute yet
        got = p.evaluate(60.0, 3600, [self.b(12), self.b(14), self.b(12), self.b(13)], [12] * 4)
        self.assertEqual(got, [(1, 14), (3, 13)])                                 # only the slow seats move

    def test_a_bad_line_is_capped_at_the_median_seat_plus_two(self):
        p = sb.EdgeSeats(4)
        got = p.evaluate(60.0, 3600, [self.b(12), self.b(30), self.b(12), self.b(13)], [12] * 4)
        self.assertEqual(got, [(1, 15), (3, 13)])        # median (upper, as the sim) 13 + 2

    def test_a_lowering_waits_300_runs_after_that_seats_own_raise(self):
        p = sb.EdgeSeats(2)
        self.assertEqual(p.evaluate(60.0, 3600, [self.b(16), self.b(10)], [14, 14]), [(0, 16), (1, 13)])
        # seat 0 raised at run 3600: a minute on, 3700 is under 300 runs, so it keeps 16; seat 1 goes on down
        self.assertEqual(p.evaluate(120.0, 3700, [self.b(10), self.b(10)], [16, 13]), [(1, 12)])
        self.assertEqual(p.evaluate(180.0, 3900, [self.b(10), self.b(10)], [16, 12]), [(0, 15), (1, 11)])

    def test_an_unknown_or_dropped_seat_keeps_its_delay(self):
        p = sb.EdgeSeats(3)
        got = p.evaluate(60.0, 3600, [None, self.b(14), self.b(14)], [12, sb.EDGE_DROP, 12])
        self.assertEqual(got, [(2, 14)])


class Wire(unittest.TestCase):
    def test_an_edge_datagram_survives_its_codec(self):
        m = dict(seat=1, first=70000, pads=[0, 3, 0xFF, 7], have=[69990, 70003], horizon=70060, budget=231,
                 nsched=9, s0=7, sched=[(500, 0, 15), (1200, 1, sb.EDGE_DROP)], relay=[(0, 69991, [1, 2, 3])])
        self.assertEqual(sb.edge_unpack(sb.edge_pack(m, 1), 2, 1), m)
        m2 = dict(m, pads=[0x1234, 0xFFFF], budget=None, relay=[], sched=[])
        self.assertEqual(sb.edge_unpack(sb.edge_pack(m2, 2), 2, 2), m2)

    def test_a_short_datagram_is_refused(self):
        m = dict(seat=1, first=0, pads=[1], have=[0, 0], horizon=60, budget=None, nsched=2, s0=2, sched=[],
                 relay=[(0, 0, [1, 2, 3])])
        with self.assertRaises((ValueError, IndexError)):
            sb.edge_unpack(sb.edge_pack(m, 1)[:-1], 2, 1)


class Pair(unittest.TestCase):
    """Two helpers (seats 0 and 1, 0 the lockstep host), each with its console's pads, over a lossy internet leg."""

    def run_pair(self, frames=2000, loss=0.02, spike=(10.0, 0.3), seed=1):
        rng = random.Random(seed)
        T = sb.EDGE_FIELD_S
        hs = [sb.EdgeSession(s, 2, delay=8, host=(s == 0)) for s in range(2)]
        pads = [[0] * (frames + 400) for _ in range(2)]
        for s in range(2):
            p = 0
            for r in range(len(pads[s])):
                if rng.random() < 0.08:
                    p = rng.randrange(256) & 0xF7
                pads[s][r] = p
        for s in range(2):                  # a raise and a lowering, decided by the host, applied by both
            hs[0].schedule(500, s, 10)
            hs[0].schedule(1200, s, 9)
        wire = []                           # (arrival, to, bytes)
        released = [[], []]
        t, step = 0.0, 0.005
        while min(len(x) for x in released) < frames and t < frames * T * 3:
            for s in range(2):
                h = hs[s]
                while h.own_next <= int(t / T):         # its console's pad for each run, a field apart
                    h.own(h.own_next, pads[s][h.own_next])
                for f, row in h.release():
                    # no early release: every seat's pad decided, the schedule fixed for it
                    self.assertTrue(f < h.horizon)
                    released[s].append((f, row))
                data = h.send(t)
                if data is not None and rng.random() >= loss:
                    a = t + 0.010
                    if spike[0] <= t < spike[0] + spike[1]:
                        a = spike[0] + spike[1] + 0.010
                    wire.append((a, 1 - s, data))
            for x in [w for w in wire if w[0] <= t]:
                wire.remove(x)
                hs[x[1]].receive(x[2], t)
            t += step
        return released, pads, hs

    def test_two_helpers_release_the_same_bundles_through_loss_and_a_spike(self):
        rel, pads, hs = self.run_pair()
        n = min(len(rel[0]), len(rel[1]))
        self.assertGreaterEqual(n, 2000)
        self.assertEqual(rel[0][:n], rel[1][:n])                    # 0 desync
        self.assertEqual([f for f, _ in rel[0][:n]], list(range(n)))
        for f, row in rel[0][:n]:                                  # each seat's own pads, sampled by the schedule
            for s in range(2):
                self.assertEqual(row[s], pads[s][hs[0].sample(f)] if hs[0].sample(f) >= 0 else 0)
        self.assertEqual(hs[0].sample(500), hs[0].sample(499))            # the raise repeats a sample
        self.assertEqual(hs[0].sample(502), hs[0].sample(499) + 1)
        self.assertEqual(hs[0].sample(1200), hs[0].sample(1199) + 2)      # the lowering skips one
        self.assertEqual(hs[1].delay_at(1300), 9)


class Mesh(unittest.TestCase):
    """n helpers (seat 0 the lockstep host) and watchers in one process, over a lossy internet leg. Each console sends
    its pad for run r, then steps to r + 1 a field later and only once its helper released bundle r, as a Saturn waits.
    The desync check: every console's bundles identical, frame by frame."""

    T = sb.EDGE_FIELD_S

    def mesh(self, n, frames, delay=8, loss=0.0, seed=1, lat=0.010, cut=None, pause=None, die=None, revive=None,
             plan=(), watchers=0, pads=None, drop_lost=True, width=1, limit_s=None):
        rng = random.Random(seed)
        T = self.T
        hs = [sb.EdgeSession(s, n, delay, host=(s == 0), width=width) for s in range(n + watchers)]
        if pads is None:
            pads = [[0] * (frames + 2000) for _ in range(n)]
            for s in range(n):
                p = 0
                for r in range(len(pads[s])):
                    if rng.random() < 0.08:
                        p = rng.randrange(256) & 0xF7
                    pads[s][r] = p
        pause, die, revive = pause or {}, die or {}, revive or {}
        plan = sorted(plan, key=lambda x: x[0])
        released = [[] for _ in hs]
        cur, step_t = [0] * n, [0.0] * n
        for s in range(n):
            hs[s].own(0, pads[s][0])
        dead, revived = set(), set()
        wire = []                           # (arrival, from, to, bytes)
        t, step = 0.0, 0.004
        self.drops = {}
        end = limit_s or frames * T * 4 + 30
        while min(h.next_rel for s, h in enumerate(hs) if s not in dead) < frames and t < end:
            for at, fn in [x for x in plan if x[0] <= t]:
                plan.remove((at, fn))
                fn(hs, t)
            for s, at in die.items():
                if t >= at and s not in dead and s not in revived:
                    dead.add(s)
            for s, (at, fn) in list(revive.items()):
                if t >= at and s in dead:
                    dead.discard(s)
                    revived.add(s)
                    del revive[s]
                    fn(hs, t)
            for s, h in enumerate(hs):
                if s in dead:
                    continue
                for f, row in h.release():
                    self.assertLess(f, h.horizon)
                    released[s].append((f, row))
                if s < n and not (s in pause and pause[s][0] <= t < pause[s][1]):
                    if released[s] and released[s][-1][0] >= cur[s] and t >= step_t[s] + T:
                        cur[s] += 1
                        step_t[s] = t
                        h.own(cur[s], pads[s][cur[s]])
                data = h.send(t)
                if data is None:
                    continue
                for o in range(len(hs)):
                    if o == s or rng.random() < loss or (cut and cut(t, s, o)):
                        continue
                    wire.append((t + lat, s, o, data))
            if drop_lost:
                host = hs[0]
                for s in range(1, n):
                    if not host.gone(s) and t - host.heard.get(s, 0.0) >= sb.LS_LOST_S:
                        self.drops[s] = host.drop(s)
            keep = []
            for x in wire:
                if x[0] <= t:
                    if x[2] not in dead:
                        hs[x[2]].receive(x[3], t)
                else:
                    keep.append(x)
            wire = keep
            t += step
        return released, pads, hs, dead

    def same(self, rel, who, at_least):
        n = min(len(rel[s]) for s in who)
        self.assertGreaterEqual(n, at_least)
        for s in who:
            self.assertEqual(rel[s][:n], rel[who[0]][:n], "console %d" % s)
        self.assertEqual([f for f, _ in rel[who[0]][:n]], list(range(n)))
        return rel[who[0]][:n]

    def played(self, rows, pads, host, seats, sync=None):
        for f, row in rows:
            for s in seats:
                r = host.sample(f, s)
                if r is None:
                    live = [row[x] for x in range(len(row)) if not host.dropped(f, x)]
                    want = sync if sync is not None and sync in live else 0
                else:
                    want = pads[s][r] if r >= 0 else 0
                self.assertEqual(row[s], want, "frame %d seat %d" % (f, s))

    def test_four_seats_at_fixed_per_seat_delays_play_the_same_frames(self):
        def per_seat(hs, t):
            for s, d in enumerate([8, 11, 14, 9]):
                hs[0].schedule(0, s, d)
        rel, pads, hs, _ = self.mesh(4, 1500, plan=[(0.0, per_seat)], watchers=1)
        rows = self.same(rel, range(5), 1500)          # the watcher too
        self.played(rows, pads, hs[0], range(4))
        self.assertEqual([hs[0].delay_at(1000, s) for s in range(4)], [8, 11, 14, 9])
        for h in hs[1:]:
            self.assertEqual(h.sched, hs[0].sched)

    def test_per_seat_changes_land_at_the_same_frame_on_every_console(self):
        def at(seat, d):
            return lambda hs, t: self.at.append((hs[0].schedule(0, seat, d), seat, d))
        self.at = []
        plan = [(2.0, at(1, 14)), (4.0, at(2, 5)), (6.0, at(0, 11)), (8.0, at(1, 9)), (8.0, at(2, 12))]
        rel, pads, hs, _ = self.mesh(3, 1200, plan=plan)
        rows = self.same(rel, range(3), 1200)
        self.played(rows, pads, hs[0], range(3))
        h = hs[0]
        for f, s, d in self.at:
            self.assertEqual(h.delay_at(f, s), d)
            for o in set(range(3)) - {x for g, x, _ in self.at if g == f}:     # the others unmoved
                self.assertEqual(h.delay_at(f - 1, o), h.delay_at(f, o))
        f, s, _ = self.at[0]                                # a raise repeats the sample before it
        self.assertEqual(h.sample(f, s), h.sample(f - 1, s))
        f, s, _ = self.at[1]                                # a lowering of 3 skips 3 samples
        self.assertEqual(h.sample(f, s), h.sample(f - 1, s) + 4)

    def test_lost_datagrams_and_a_one_way_cut_change_nothing(self):
        cut = lambda t, a, b: a == 2 and b == 1 and 3.0 <= t < 4.0     # noqa: E731
        rel, pads, hs, _ = self.mesh(4, 1200, loss=0.10, cut=cut, seed=3, drop_lost=False)
        rows = self.same(rel, range(4), 1200)
        self.played(rows, pads, hs[0], range(4))

    def test_a_late_seat_holds_every_console_and_drops_nothing(self):
        rel, pads, hs, _ = self.mesh(3, 900, pause={2: (3.0, 4.5)}, drop_lost=False)
        rows = self.same(rel, range(3), 900)
        self.played(rows, pads, hs[0], range(3))

    def test_a_lost_seat_plays_idle_from_the_same_frame_everywhere_with_its_last_pads_relayed(self):
        # seat 3's last 0.5 s reached seat 1 alone: the host must not drop it under what seat 1 holds
        cut = lambda t, a, b: a == 3 and b != 1 and 2.5 <= t      # noqa: E731
        rel, pads, hs, _ = self.mesh(4, 900, cut=cut, die={3: 3.0})
        self.assertIn(3, self.drops)
        x = self.drops[3]
        self.assertGreater(x, hs[0].sample(0, 3) + 30)   # it played up to its death
        rows = self.same(rel, [0, 1, 2], 900)
        self.played(rows, pads, hs[0], range(4))
        self.assertTrue(all(row[3] == 0 for f, row in rows if f >= x))
        self.assertTrue(any(row[3] != 0 for f, row in rows if f < x))

    def test_a_dropped_seat_rejoins_at_the_hosts_horizon(self):
        self.joined = None

        def back(hs, t):
            self.joined = hs[0].join(2, 9, t)
        rel, pads, hs, _ = self.mesh(3, 1400, die={2: 2.0}, revive={2: (5.5, back)})
        self.assertIsNotNone(self.joined)
        rows = self.same(rel, range(3), 1400)
        self.played(rows, pads, hs[0], range(3))
        x, j = self.drops[2], self.joined
        self.assertTrue(x < j)
        self.assertEqual(hs[0].sample(j, 2), j - 9)
        self.assertTrue(all(row[2] == 0 for f, row in rows if x <= f < j))

    def test_a_dropped_seat_waits_at_a_sync_point_with_the_rest(self):
        sync = sb.LS_SYNC[1]
        pads = [[(s * 37 + r * 11) & 0x77 for r in range(3000)] for s in range(3)]
        for s in (0, 1):
            for r in range(500, 520):
                pads[s][r] = sync
        rel, pads, hs, _ = self.mesh(3, 700, die={2: 2.0}, pads=pads)
        rows = self.same(rel, [0, 1], 700)
        x = self.drops[2]
        self.assertLess(x, 500)
        self.played(rows, pads, hs[0], range(3), sync=sync)
        self.assertTrue(any(row == (sync, sync, sync) for _, row in rows))

    def test_a_helper_that_missed_entries_takes_no_horizon_until_it_holds_them_all(self):
        host = sb.EdgeSession(0, 2, 8, host=True)
        peer = sb.EdgeSession(1, 2, 8, host_seat=0)
        for k in range(70):
            host.schedule(0, k % 2, 8 + k % 3)
        for r in range(200):
            host.own(r, 0)
        host.receive(peer.send(0.0), 0.0)
        host.peer_nsched[1] = 0                             # as if it said it held none
        peer.sched = peer.sched[:1]
        peer.receive(host.send(1.0), 1.0)
        self.assertEqual(peer.horizon, 0)                   # entries 1.. never came: no horizon
        host.receive(peer.send(1.1), 1.1)
        peer.receive(host.send(1.2), 1.2)
        self.assertEqual(peer.sched, host.sched)
        self.assertEqual(peer.horizon, host.horizon)


if __name__ == "__main__":
    unittest.main()
