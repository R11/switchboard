"""Edge's own delay rule on the calibrated lines: no more delay or pauses than the host's helper (host+loop+pace)."""

import dataclasses
import math
import unittest

import numpy as np

from sim import calib, run
from sim.edge_model import EdgeModel
from sim.session import FIELD_HZ, Config, Session, T0

TUNING, HELD_OUT = (1, 2, 3), (7,)


def _cfg(n):
    return dataclasses.replace(Config(), seats=n, watchers=0, minutes=5.0)


def _spiked(sess, seat, t0, t1, add):
    """sess with seat's modem legs (up and down) add seconds slower over [t0, t1)."""
    from sim import lines as L
    orig = sess.lines

    def lines():
        up, down, net = orig()
        for legs in (up, down):
            ln = legs[seat]
            g = np.frombuffer(ln.d, dtype=np.float32).astype(np.float64)
            g = np.where(g < 0, np.nan, g)
            g[int(t0 * L.GRID_HZ):int(t1 * L.GRID_HZ)] += add
            legs[seat] = L.Line(g, rate=ln.rate, fifo=ln.fifo, name=ln.name, drops=ln.drops)
        return up, down, net
    sess.lines = lines
    return sess


def _seat_live(n, measure, minutes=5.0, **kw):
    return dataclasses.replace(_cfg(n), minutes=minutes, edge_repair="loss", reads_per_field=2, edge_path_down="own",
                               edge_seat_delay=True, edge_seat_cap=2, edge_seat_reeval=True, edge_measure=measure, **kw)


class EdgeDelay(unittest.TestCase):
    def test_the_budget_is_the_tail_of_the_whole_path_not_each_legs_tail_summed(self):
        """The budget is a quantile of the path's sum, not the sum of each leg's tail."""
        for n in (2, 4):
            m = EdgeModel(Session(_cfg(n), calib.scenario(n), 1))
            up, down, net = m.sess.lines()
            U, inet, dn, _, _, _ = m.budgets(up, down, net)
            stacked = U + inet + sorted(dn[:n])[len(dn[:n]) // 2]
            self.assertLess(m.path_budget(up, down, net), stacked - 2 * T0, n)

    def test_the_senders_window_and_the_budgets_fifo_term_change_alone(self):
        """The budget's FIFO term is a measured wait, so the sender's window moves it only through what it measures."""
        from unittest import mock
        from sim import wire
        from sim.metrics import Downlink
        m = EdgeModel(Session(_cfg(10), calib.scenario(10), 1))
        line = m.sess.lines()[1][0]
        a = Downlink(line, 0, None)
        with mock.patch.object(m.sess.cfg, "edge_path_q", 0.5):
            b = Downlink(line, 0, None)
        self.assertEqual((a.cap, a.win_s), (b.cap, b.win_s))
        w = m.fifo_waits()
        self.assertEqual(len(w), int(m.sess.cfg.calib_s * FIELD_HZ))
        with mock.patch.object(wire, "FIFO", 1000):
            self.assertLess(float(np.quantile(m.fifo_waits(), 0.995)), float(np.quantile(w, 0.995)))
        two = EdgeModel(Session(_cfg(2), calib.scenario(2), 1)).fifo_waits()
        old = (wire.WINDOW_FIELDS * T0 + T0) + wire.FIFO / 1440.0          # the window's worst case, as it was
        self.assertLess(float(np.quantile(two, 0.995)), old / 2)

    def test_the_host_sends_what_the_hardware_measured(self):
        """S0FF11EF, 10 seats: p99 14-15 bytes a field, at most 16 a read."""
        r = run.run_one(calib.scenario(10), _cfg(10), 1, "host+loop+pace")
        self.assertIn(r["W1_down_bytes_per_field"]["p99"], (13, 14, 15, 16))

    def test_loss_driven_repair_sends_no_fixed_repeats(self):
        """10 players: repeat only what the hook's report shows missing; with repeats, 10 seats overfill the FIFO window."""
        m = EdgeModel(Session(dataclasses.replace(_cfg(10), edge_repair="loss"), calib.scenario(10), 1))
        k2 = EdgeModel(Session(_cfg(10), calib.scenario(10), 1))
        self.assertLess(float(np.quantile(m.fifo_waits(), 0.995)), float(np.quantile(k2.fifo_waits(), 0.995)) / 2)

    def test_at_10_players_loss_repair_and_two_reads_hold_no_more_delay_than_the_host(self):
        """Loss-driven repair and two reads a field against the host's helper, on the 10-player calibrated lines."""
        sc = calib.scenario(10)
        for seed in TUNING + HELD_OUT:
            e = run.run_one(sc, dataclasses.replace(_cfg(10), edge_repair="loss", reads_per_field=2), seed, "edge")
            for reads in (1, 2):
                h = run.run_one(sc, dataclasses.replace(_cfg(10), reads_per_field=reads), seed, "host+loop+pace")
                self.assertLessEqual(e["delay_frames"]["mean"], h["delay_frames"]["mean"], (seed, reads))
                self.assertLessEqual(e["pauses_per_10h"], h["pauses_per_10h"], (seed, reads))   # 0 = 0 is no worse
            self.assertEqual(e["W6_desyncs"], 0)

    def test_the_delay_rule_raises_at_once_and_lowers_one_frame_after_300_quiet_runs(self):
        """Re-evaluated every 60 s over the last 60 s: a raise lands at the next horizon, a lowering 300 runs after the last raise."""
        nd = EdgeModel.next_delay
        self.assertEqual(nd(15, 18, 1000, 900), 18)
        self.assertEqual(nd(15, 12, 1000, 900), 15)        # 100 runs after a raise: held
        self.assertEqual(nd(15, 12, 1200, 900), 14)        # 300 runs on: one frame down
        self.assertEqual(nd(15, 15, 5000, 0), 15)

    def test_re_evaluating_the_delay_adds_no_pauses_to_the_fixed_one(self):
        """The design as it ships (loss-driven repair, two reads), over the seeds together."""
        for n in (2, 4, 10):
            kw = dict(edge_repair="loss", reads_per_field=2)
            sc = calib.scenario(n)
            fixed = live = 0.0
            for seed in TUNING + HELD_OUT:
                cfg = dataclasses.replace(_cfg(n), **kw)
                fixed += run.run_one(sc, dataclasses.replace(cfg, edge_reeval_s=0.0), seed, "edge")["pauses_per_10h"]
                r = run.run_one(sc, dataclasses.replace(cfg, edge_reeval_s=60.0), seed, "edge")
                live += r["pauses_per_10h"]
                self.assertEqual(r["W6_desyncs"], 0)
                self.assertEqual(r["presses_lost"], 0)
            self.assertLessEqual(live, fixed, n)

    def test_a_slow_seat_takes_the_extra_frames_and_its_console_the_offset(self):
        """Per-seat delay: a seat with a slower line raises its own d, and every press reaches every console in time."""
        P = [0.200, 0.205, 0.300, 0.198]
        th = T0 / 2
        d, o, h = EdgeModel.seat_delays(P, T0, th, 0.4, 3)
        self.assertEqual(d, [int(math.ceil((x + th) / T0 - 1e-9)) for x in P])
        self.assertEqual(max(d), d[2])
        self.assertEqual(o.index(max(o)), 2)
        for s in range(4):
            for c in range(4):
                if s != c:
                    self.assertGreaterEqual(d[s] * T0 + o[c] - o[s], (P[s] + P[c]) / 2 + th - 1e-9)
        d2, _, _ = EdgeModel.seat_delays(P, T0, th, 0.4, 3, cap=2)
        self.assertEqual(d2[2], sorted(d2)[2] + 2)

    def test_a_seats_delay_comes_down_after_a_spike_only_with_an_always_on_measure(self):
        """Per-seat delays only go up from waits; the oracle and every step's LEAD bring a slow seat back down."""
        out = {}
        for measure in ("oracle", "waits", "lead"):
            sess = _spiked(Session(_seat_live(4, measure, minutes=10.0), calib.scenario(4), 1), 1, 120.0, 180.0, 0.15)
            r = EdgeModel(sess).run()
            lv = out[measure] = r["edge_seat_live"]
            lv["peak"] = max(d for _, s, d in lv["changes"] if s == 1)
            self.assertGreaterEqual(lv["peak"], lv["initial"][1] + 3, measure)
            self.assertEqual(r["W6_desyncs"], 0)
        self.assertEqual(out["waits"]["final"][1], out["waits"]["peak"])     # stuck: no wait after it, no budget
        self.assertLessEqual(out["lead"]["final"][1], out["oracle"]["final"][1] + 1)
        self.assertLessEqual(out["lead"]["final"][1], out["lead"]["peak"] - 4)

    def test_the_lead_measure_keeps_each_seats_delay_within_a_field_of_the_lines_own(self):
        """The LEAD-measured per-seat delays against the same rule fed the lines themselves, and the pauses against the host."""
        for n in (4, 10):
            sc = calib.scenario(n)
            for seed in TUNING + HELD_OUT:
                h = run.run_one(sc, dataclasses.replace(_cfg(n), reads_per_field=2), seed, "host+loop+pace")
                o = run.run_one(sc, _seat_live(n, "oracle"), seed, "edge")
                e = run.run_one(sc, _seat_live(n, "lead"), seed, "edge")
                self.assertLessEqual(e["delay_frames"]["mean"], o["delay_frames"]["mean"] + 1.0, (n, seed))
                self.assertLessEqual(e["delay_frames"]["max"], o["delay_frames"]["max"] + 1, (n, seed))
                self.assertLessEqual(e["pauses_per_10h"], h["pauses_per_10h"], (n, seed))
                self.assertEqual(e["W6_desyncs"], 0)

    @unittest.expectedFailure
    def test_press_to_reaction_against_the_host_reading_twice(self):
        """Press-to-reaction p90 and p99 no more than the host's reading twice in every scenario; open on one-bad."""
        from sim import scenarios
        for sc, slack in ((calib.scenario(10), 0.0), (scenarios.by_name("one-bad"), 1.0)):
            for seed in TUNING + HELD_OUT:
                e = run.run_one(sc, dataclasses.replace(_cfg(10), edge_repair="loss", reads_per_field=2,
                                                        edge_path_down="own"), seed, "edge")
                h = run.run_one(sc, dataclasses.replace(_cfg(10), reads_per_field=2), seed, "host+loop+pace")
                # whole fields: each lag is a number of a console's fields, off the nominal by its clock's ppm
                le = {k: round(v) for k, v in e["press_to_reaction_frames"].items()}
                lh = {k: round(v) for k, v in h["press_to_reaction_frames"].items()}
                self.assertGreater(le["n"], 1000)
                self.assertLessEqual(le["p50"], lh["p50"] + slack, (sc.name, seed, le, lh))
                self.assertLessEqual(le["p90"], lh["p90"], (sc.name, seed, le, lh))
                self.assertLessEqual(le["p99"], lh["p99"], (sc.name, seed, le, lh))

    def test_edge_holds_no_more_delay_than_the_host_with_no_more_pauses(self):
        for n in (2, 4):
            sc = calib.scenario(n)
            for seed in TUNING + HELD_OUT:
                e = run.run_one(sc, _cfg(n), seed, "edge")
                h = run.run_one(sc, _cfg(n), seed, "host+loop+pace")
                self.assertLessEqual(e["delay_frames"]["mean"], h["delay_frames"]["mean"], (n, seed))
                self.assertLessEqual(e["pauses_per_10h"], h["pauses_per_10h"], (n, seed))
                self.assertEqual(e["W6_desyncs"], 0)


if __name__ == "__main__":
    unittest.main()
