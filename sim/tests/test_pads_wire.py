#!/usr/bin/env python3
"""sim/pads.py and sim/wire.py: pad streams, and byte counts checked against helper/sbhelper.py's own encoders
and constants (today's model is read from the code, so the code is the reference).
  python3 -m unittest -v sim.tests.test_pads_wire"""

import os
import random
import tempfile
import unittest

from sim.tests import util
from sim import common, host_model, pads, wire
from sim.session import FIELD_HZ

sb = util.load_sbhelper()


class Pads(unittest.TestCase):
    def test_synthetic_pads_are_human_like(self):
        st = pads.synth_pads(3, 6000, seed=4)
        again = pads.synth_pads(3, 6000, seed=4)
        for s in range(3):
            self.assertEqual(st.runs[s].tolist(), again.runs[s].tolist())
            r = st.runs[s]
            self.assertTrue(all(bin(int(x) & 0xF0).count("1") <= 1 for x in r))    # one direction at a time
            self.assertFalse(any(int(x) in (0xFF, 0xFE) for x in r))               # never the sync or absent pad
            ch = st.changes(s)
            n = sum(bin(pads.presses(a[1], b[1])).count("1") for a, b in zip(ch, ch[1:]))
            per_s = n / (6000 / FIELD_HZ)
            self.assertTrue(1.5 < per_s < 6.0, per_s)

    def test_a_press_is_held_at_least_min_hold_runs(self):
        r = pads.synth_pads(1, 20000, seed=1).runs[0].tolist()
        for bit in [1 << i for i in range(8)]:
            held = 0
            for x in r:
                if x & bit:
                    held += 1
                elif held:
                    self.assertGreaterEqual(held, 2)
                    held = 0

    def test_recorded_round_trip(self):
        st = pads.synth_pads(2, 3000, seed=2, width=2)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "pads.csv")
            pads.write_pads(p, st)
            back = pads.read_pads(p, 3000)
        self.assertEqual(back.width, 2)
        for s in range(2):
            self.assertEqual(back.runs[s].tolist(), st.runs[s].tolist())


class TodaysWire(unittest.TestCase):
    def test_bundle_sizes_match_ls_down(self):
        rng = random.Random(1)
        for seats in (2, 6, 8, 10):
            for width in (1, 2):
                for _ in range(200):
                    prev = [rng.choice([0, 0, 0x10, 0x84]) for _ in range(seats)]
                    row = [p if rng.random() < 0.7 else rng.choice([0, 0x20, 0x41]) for p in prev]
                    pb, rb = common.row_bytes(prev, width), common.row_bytes(row, width)
                    self.assertEqual(wire.ls_down_size(prev, row, width), len(sb.ls_down(5, pb, rb, width)))
        self.assertEqual(wire.SPAN, len(sb.ls_span(5, 3)))
        for width in (1, 2):
            self.assertEqual(wire.UP_PACKET[width], len(sb.ls_up(5, 0, 0, width, lead=0)))

    def test_constants_are_the_helpers(self):
        self.assertEqual(host_model.LS_QUEUE2, sb.LS_QUEUE2)
        self.assertEqual(host_model.LS_NAK_S, sb.LS_NAK_S)
        self.assertEqual(host_model.LS_NAK_RTTS, sb.LS_NAK_RTTS)
        self.assertEqual(host_model.LS_DELAY_MARGIN, sb.LS_DELAY_MARGIN)
        self.assertEqual(host_model.LS_RTT_STALE_S, sb.LS_RTT_STALE_S)
        self.assertEqual(host_model.LS_DELAY_MIN, sb.LS_DELAY_MIN)
        self.assertEqual(host_model.LS_LOWER_RUNS, sb.LS_LOWER_RUNS)
        self.assertEqual(host_model.LS_LOWER_SPARE, sb.LS_LOWER_SPARE)
        self.assertEqual(host_model.LS_LOWER_BACKOFF_S, sb.LS_LOWER_BACKOFF_S)
        self.assertEqual(common.LS_QUIET_S, sb.LS_QUIET_S)
        self.assertEqual(wire.FIFO, sb.LS_FIFO)
        self.assertAlmostEqual(wire.WINDOW_FIELDS / 60.0, sb.LS_FIFO_WIN_S)
        self.assertEqual(util.small().host_delay0, sb.LS_DELAY)
        self.assertEqual(pads.SYNC[1], sb.LS_SYNC[1])
        self.assertEqual(pads.SYNC[2], sb.LS_SYNC[2])

    def test_change_coding_counts_buttons_and_sync_as_one(self):
        self.assertEqual(wire.toggles((0, 0x10), (0x84, 0x20)), 4)
        self.assertEqual(wire.toggles((0x10, 0), (0xFF, 0)), 1)
        self.assertEqual(wire.change_size(0, ()), 4)
        self.assertEqual(wire.change_size(2, (1, 0)), 4 + 3 + 2)


if __name__ == "__main__":
    unittest.main()
