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

    def test_re_evaluation_every_60_s_lands_at_the_horizon(self):
        e = sb.EdgeDelay(reads=2, delay=13)
        t = 0.0
        while t < 60.0:
            e.modem(t, 0.120)
            e.internet(t, 0.022)
            t += 0.05
        self.assertIsNone(e.evaluate(30.0, 1800))                   # not a minute yet
        self.assertEqual(e.evaluate(60.0, 3600), (12, 3600 + sb.EDGE_AHEAD))   # these lines ask for ~10: one down
        while t < 120.0:
            e.modem(t, 0.400)                                       # the line got slow
            e.internet(t, 0.022)
            t += 0.05
        d, at = e.evaluate(120.0, 7200)
        self.assertGreater(d, 13)
        self.assertEqual(at, 7200 + sb.EDGE_AHEAD)
        self.assertEqual(e.delay, d)

    def test_the_session_delay_is_the_median_seats(self):
        self.assertEqual(sb.EdgeDelay.session([0.2, 0.3, 0.25]), 0.25)
        self.assertEqual(sb.EdgeDelay.session([0.2, 0.3]), 0.25)


class Wire(unittest.TestCase):
    def test_an_edge_datagram_survives_its_codec(self):
        m = dict(seat=1, first=70000, pads=[0, 3, 0xFF, 7], have=[69990, 70003], horizon=70060,
                 sched=[(500, 15, 0), (1200, 14, 1)])
        self.assertEqual(sb.edge_unpack(sb.edge_pack(m, 1), 2, 1), m)
        m2 = dict(m, pads=[0x1234, 0xFFFF])
        self.assertEqual(sb.edge_unpack(sb.edge_pack(m2, 2), 2, 2), m2)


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
        hs[0].schedule(500, 10)             # a raise and a lowering, decided by the host, applied by both
        hs[0].schedule(1200, 9)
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


if __name__ == "__main__":
    unittest.main()
