#!/usr/bin/env python3
"""sim/metrics.py: the press book, stall episodes, the downlink's FIFO window and reads, digests.
  python3 -m unittest -v sim.tests.test_metrics"""

import unittest

import numpy as np

from sim.tests import util
from sim import lines as L
from sim import metrics as M
from sim import scenarios
from sim.session import Session, T0


def metrics():
    s = Session(util.small(minutes=0.5), scenarios.by_name("all-good"), 1)
    return s, M.Metrics(s, "test")


class Presses(unittest.TestCase):
    def test_on_time_moved_and_lost(self):
        b = M.PressBook(1, 1)
        b.source(0, 10, 0x04)       # A at run 10
        b.source(0, 12, 0x00)
        b.source(0, 13, 0x04)       # A again at 13
        b.source(0, 14, 0x00)
        b.decided(0, 10, 0x04, 10)  # on time
        b.decided(0, 12, 0x00, 12)
        b.decided(0, 15, 0x04, 13)  # moved 2
        self.assertEqual((b.presses, b.moved1, b.moved_more, b.lost), (2, 0, 1, 0))

    def test_a_press_inside_a_gap_is_lost(self):
        b = M.PressBook(1, 1)
        b.source(0, 5, 0x01)        # B pressed at 5 and released at 6, and the host saw neither run
        b.source(0, 6, 0x00)
        b.decided(0, 7, 0x00, 7)    # the next state the host has: B up
        self.assertEqual((b.presses, b.lost), (1, 1))

    def test_sync_pad_is_not_a_press(self):
        b = M.PressBook(1, 1)
        b.source(0, 1, 0x10)
        b.source(0, 2, 0xFF)
        b.source(0, 3, 0x10)        # still held after the wait: no new press
        b.decided(0, 1, 0x10, 1)
        b.decided(0, 2, 0xFF, 2)
        b.decided(0, 3, 0x10, 3)
        self.assertEqual((b.presses, b.lost, b.phantom), (1, 0, 0))


class Stalls(unittest.TestCase):
    def test_episodes_merge_and_pause_threshold(self):
        s, m = metrics()
        m.stall(0, 10.0, 2 * T0, "modem")
        m.stall(0, 10.0 + 3 * T0, 5 * T0, "internet")     # within 3 fields: one episode of 7 fields, mostly internet
        m.stall(0, 20.0, T0, "modem")                     # a new, short one
        m.stall(1, 1.0, 1.0, "modem")                     # in the warm-up: not counted
        m.stall(2, 30.0, 1.0, "sync")
        m.finish(s, s.seconds, 0)
        self.assertEqual(sum(m.stalls.values()), 2)
        self.assertEqual(dict(m.pauses), {"internet": 1})
        self.assertEqual(m.quiet["sync"], 1)

    def test_digests_detect_a_desync(self):
        s, m = metrics()
        for f in range(1200):
            for c in range(s.n):
                m.apply(c, f, b"\x99" if (c == 1 and f == 700) else bytes([f & 0xFF]))
        m.finish(s, s.seconds, 0)
        self.assertEqual(m.desyncs, 1)                    # checkpoint 600 agrees, 1200 differs


class DownlinkFifo(unittest.TestCase):
    def test_never_more_than_16_bytes_in_a_window(self):
        s, m = metrics()
        dl = M.Downlink(L.Line(np.full(6000, 0.040), rate=L.MODEM_RATE, fifo=True), 0, m)
        sends = [dl.send(10.0, 10)[0] for _ in range(20)]
        for i, t in enumerate(sends):
            self.assertLessEqual(sum(10 for u in sends[:i + 1] if u > t - 1.5 * T0), 16)
        self.assertEqual(m.overruns[0], 0)

    def test_a_drained_resend_buffer_overruns_the_fifo(self):
        s, m = metrics()
        d = np.full(6000, 0.040)
        d[600:640] = 0.400                                # a resend holds the line, then it drains back to back
        dl = M.Downlink(L.Line(d, rate=L.MODEM_RATE, fifo=True), 0, m)
        t = 9.9
        for _ in range(60):
            t = dl.send(t, 16)[0] + 1.5 * T0
        self.assertGreater(m.overruns[0], 0)
        self.assertEqual(m.lost_pkts[0], m.overruns[0])

    def test_reading_twice_a_field_takes_twice_the_bytes(self):
        took = []
        for reads in (1, 2):
            s, m = metrics()
            dl = M.Downlink(L.Line(np.full(6000, 0.040), rate=L.MODEM_RATE, fifo=True), 0, m, reads=reads)
            took.append([dl.send(10.0, 16)[0] for _ in range(40)][-1] - 10.0)
        self.assertAlmostEqual(took[0] / took[1], 2.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
