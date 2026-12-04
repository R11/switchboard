#!/usr/bin/env python3
"""sim/lines.py: trace files, synthetic generators and the Line a model sends on.
  python3 -m unittest -v sim.tests.test_lines      (from the repo root)"""

import math
import os
import tempfile
import unittest

import numpy as np

from sim.tests import util  # noqa: F401  (puts the repo root on the path)
from sim import lines as L


def grid_line(delays_ms, **kw):
    d = np.array([np.nan if x is None else x / 1000.0 for x in delays_ms])
    return L.Line(d, **kw)


class TraceFiles(unittest.TestCase):
    def test_round_trip_keeps_delays_losses_and_metadata(self):
        tr = L.Trace([0.0, 0.0167, 0.0333, 0.05], [0.040, float("nan"), 0.0425, 0.041],
                     {"leg": "modem", "dir": "up", "rate_Bps": 1440.0, "drops": [(12.5, 30.0)], "source": "test"})
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.csv")
            L.write_trace(p, tr)
            back = L.read_trace(p)
        self.assertTrue(np.allclose(back.t, tr.t, atol=1e-6))
        self.assertTrue(math.isnan(back.delay[1]))
        self.assertAlmostEqual(back.delay[2], 0.0425, places=6)
        self.assertEqual(back.meta["leg"], "modem")
        self.assertEqual(back.meta["order"], "fifo")
        self.assertEqual(back.meta["rate_Bps"], 1440.0)
        self.assertEqual(back.meta["drops"], [(12.5, 30.0)])

    def test_variation_base_adds_half_the_round_trip_minimum(self):
        tr = L.Trace([0.0, 0.1], [0.0, 0.010], {"base": "variation", "rtt_min_ms": 90.0})
        self.assertTrue(np.allclose(tr.absolute(), [0.045, 0.055]))

    def test_a_file_without_the_format_line_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.csv")
            with open(p, "w") as f:
                f.write("t_ms,delay_ms\n0,1\n")
            with self.assertRaises(ValueError):
                L.read_trace(p)

    def test_resample_holds_the_last_packet_and_loops(self):
        tr = L.Trace([0.0, 0.5], [0.010, 0.020])        # span 1.0 s
        g = tr.resample(120)                             # 2 s at 60 Hz
        self.assertAlmostEqual(g[0], 0.010)
        self.assertAlmostEqual(g[30], 0.020)
        self.assertAlmostEqual(g[60], 0.010)             # looped
        self.assertAlmostEqual(g[95], 0.020)


class Synthetic(unittest.TestCase):
    def test_same_seed_same_trace_and_different_seed_differs(self):
        p = {"base_ms": 40, "jitter_ms": 3, "loss": {"p": 0.01, "burst": 3}}
        a, b, c = L.synth(p, 60, 7), L.synth(p, 60, 7), L.synth(p, 60, 8)
        self.assertTrue(np.array_equal(np.nan_to_num(a.delay), np.nan_to_num(b.delay)))
        self.assertFalse(np.array_equal(np.nan_to_num(a.delay), np.nan_to_num(c.delay)))

    def test_floor_jitter_and_loss_rate(self):
        tr = L.synth({"base_ms": 40, "jitter_ms": 3, "loss": {"p": 0.02, "burst": 4}}, 1200, 1)
        d = tr.delay[~np.isnan(tr.delay)] * 1000
        self.assertGreaterEqual(d.min(), 40 - 2 * 3 - 1e-9)
        self.assertAlmostEqual(float(np.median(d)), 40, delta=1.0)
        self.assertAlmostEqual(tr.loss(), 0.02, delta=0.006)
        lost = np.isnan(tr.delay)
        runs = np.diff(np.flatnonzero(np.diff(np.concatenate([[0], lost.astype(int), [0]]))))[::2]
        self.assertGreater(runs.mean(), 2.0)            # bursty, not independent

    def test_spikes_periodic_and_a_dropped_call(self):
        base = {"base_ms": 20}
        sp = L.synth(dict(base, spikes={"per_min": 30, "ms": [200, 200], "len_ms": [500, 500]}), 120, 1)
        self.assertGreater(np.nanmax(sp.delay), 0.19)
        per = L.synth(dict(base, periodic={"every_s": 15, "ms": 40, "len_ms": 100, "loss": 0.0}), 60, 1)
        self.assertAlmostEqual(float(np.nanmax(per.delay)), 0.060, places=3)
        dr = L.synth(dict(base, drop={"at_s": 10, "len_s": 5}), 30, 1)
        self.assertTrue(np.all(np.isnan(dr.delay[int(10 * 60):int(15 * 60)])))
        self.assertEqual(dr.meta["drops"], [(10.0, 5.0)])


class LineSend(unittest.TestCase):
    def test_rate_cap_serialises_packets(self):
        ln = grid_line([10] * 600, rate=1440.0, fifo=True)
        s1, a1 = ln.send(1.0, 144)       # 0.1 s on the wire
        s2, a2 = ln.send(1.0, 144)
        self.assertAlmostEqual(s2, 1.1)
        self.assertAlmostEqual(a1, 1.11)
        self.assertAlmostEqual(a2, 1.21)

    def test_fifo_line_never_reorders_and_drains_at_its_rate(self):
        d = [100] * 60 + [10] * 60       # a drop in delay: packets queue behind the slow ones
        ln = grid_line(d, rate=1440.0, fifo=True)
        _, a1 = ln.send(0.99, 16)
        _, a2 = ln.send(1.0, 16)
        self.assertGreaterEqual(a2, a1 + 16 / 1440.0 - 1e-9)
        free = grid_line(d, rate=None, fifo=False)
        _, b1 = free.send(0.99, 16)
        _, b2 = free.send(1.0, 16)
        self.assertLess(b2, b1)          # an internet leg may reorder

    def test_lost_slot_and_eff_repeats_until_through(self):
        ln = grid_line([10, None, None, 20, 10, 10])
        self.assertIsNone(ln.send(1 / 60.0 + 1e-6, 4)[1])
        self.assertIsNone(ln.peek(2 / 60.0 + 1e-6))
        # sent at slot 1, first through at slot 3: two slots' wait plus that slot's delay
        self.assertAlmostEqual(ln.eff(1 / 60.0 + 1e-6), 2 / 60.0 + 0.020, places=5)
        self.assertAlmostEqual(ln.eff(0.0), 0.010, places=6)

    def test_quantile_leaves_out_a_dropped_call(self):
        d = [10.0] * 600
        ln = L.Line(np.array([np.nan if 300 <= i < 400 else x / 1000 for i, x in enumerate(d)]),
                    drops=[(5.0, 100 / 60.0)])
        self.assertAlmostEqual(ln.eff_quantile(1.0), 0.010, places=5)


if __name__ == "__main__":
    unittest.main()
