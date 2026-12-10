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

    def test_reads_at_the_vblank_edges_need_the_longer_window(self):
        """R11 (claude/read2, LS_FIFO_WIN2_S): the second read sits at the other VBlank edge, 39 lines on, so the
        longer gap between reads is 0.85 field; a window of 1.35 fields (that gap and the send jitter) never overruns
        a steady line, the old even split's 0.75 does, and a read in mid-field (gap 0.5) holds with 1.0."""
        def run(win, at):
            s, m = metrics()
            dl = M.Downlink(L.Line(np.full(6000, 0.040), rate=L.MODEM_RATE, fifo=True), 0, m, reads=2,
                            win_fields=win, offsets=(0.0, at))
            for _ in range(400):
                dl.send(10.0, 8)
            return m.overruns[0], dl
        vb = 39.0 / 263.0
        self.assertGreater(run(0.75, vb)[0], 0)
        self.assertEqual(run(1.35, vb)[0], 0)
        self.assertEqual(run(1.0, 0.5)[0], 0)
        self.assertAlmostEqual(run(1.35, vb)[1].win_s, 1.35 * T0)

    def test_a_drain_after_a_spike_overruns_the_long_gap_whatever_the_window(self):
        """The 10-player overruns at 1.35 (#20 window rerun): when the modem leg's delay falls (a spike ends), the bytes
        the helper spaced by its window arrive back to back at the line's 1440 B/s, about 24 a field. The VBlank-edge
        reads leave a gap of 0.85 field (about 20 bytes at that rate, more than the FIFO), so no window stops the
        overrun; a mid-field read's gap of half a field (about 12 bytes) never fills it."""
        def run(win, at):
            s, m = metrics()
            d = np.full(6000, 0.040)
            d[600:660] = 0.400                        # a spike: what was sent meanwhile drains back to back
            dl = M.Downlink(L.Line(d, rate=L.MODEM_RATE, fifo=True), 0, m, reads=2, win_fields=win, offsets=(0.0, at))
            t = 9.5
            for _ in range(400):
                t = dl.send(t, 4)[0]
            return m.overruns[0]
        self.assertGreater(run(1.35, 39 / 263.0), 0)
        self.assertEqual(run(1.0, 0.5), 0)

    def test_the_window_and_reads_follow_the_config(self):
        """One place decides the window and the reads (session.fifo_window / read_offsets): unset, the old even split
        (1.5 fields over the reads); set, what the hook and the helper ship."""
        import dataclasses
        from sim import session as S
        c = util.small()
        self.assertEqual(S.read_offsets(dataclasses.replace(c, reads_per_field=2)), (0.0, 0.5))
        self.assertAlmostEqual(S.fifo_window(dataclasses.replace(c, reads_per_field=2)), 0.75)
        self.assertAlmostEqual(S.fifo_window(c), 1.5)
        v = dataclasses.replace(c, reads_per_field=2, fifo_window_fields=1.35, read2_at=39 / 263.0)
        self.assertAlmostEqual(S.fifo_window(v), 1.35)
        self.assertEqual(S.read_offsets(v), (0.0, 39 / 263.0))
        self.assertAlmostEqual(S.read_gap(v), 224 / 263.0)
        self.assertEqual(S.read_offsets(dataclasses.replace(v, reads_per_field=1)), (0.0,))

    def test_the_budgets_read_wait_is_a_field_when_the_second_read_only_fills_the_queue(self):
        """lsnet.h ls_read2 (claude/read2): "it only fills the queue sooner, so a bundle is never played at another
        run": its bytes wait for the main read, so the budget's read wait stays a field (read2_usable False)."""
        import dataclasses
        from sim import edge_model as E
        c = dataclasses.replace(util.small(), reads_per_field=2, fifo_window_fields=1.35, read2_at=39 / 263.0)
        self.assertAlmostEqual(E.read_wait_max(c), 224 / 263.0)
        ship = dataclasses.replace(c, read2_usable=False)
        self.assertEqual(E.read_wait_max(ship), 1.0)
        w = E.read_waits(c, np.random.default_rng(1), 20000) / T0
        self.assertLessEqual(w.max(), 224 / 263.0 + 1e-9)
        self.assertAlmostEqual(w.mean(), ((224 / 263.0) ** 2 + (39 / 263.0) ** 2) / 2, delta=0.01)
        self.assertAlmostEqual(E.read_waits(ship, np.random.default_rng(1), 20000).mean() / T0, 0.5, delta=0.01)
        old = dataclasses.replace(util.small(), reads_per_field=2)
        self.assertEqual(E.read_wait_max(old), 0.5)


if __name__ == "__main__":
    unittest.main()
