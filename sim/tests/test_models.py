#!/usr/bin/env python3
"""Both models on small sessions: identical conditions, determinism, and the behaviour each is meant to have.
  python3 -m unittest -v sim.tests.test_models      (about half a minute)"""

import dataclasses
import os
import unittest

import numpy as np

from sim.tests import util
from sim import run, scenarios
from sim.edge_model import EdgeModel
from sim.host_model import HostModel
from sim.session import FIELD_HZ, Session, T0


def scenario(name="custom", modem="good", access="cable", drops=None, slow_watchers=(), watcher_modem=None,
             watcher_access=None, seats=4):
    def m(c, rng):
        return watcher_modem if (watcher_modem and c >= seats) else (modem(c) if callable(modem) else modem)

    def a(c, rng):
        return watcher_access if (watcher_access and c >= seats) else (access(c) if callable(access) else access)
    return scenarios.Scenario(name, name, m, a, drops=drops, slow_watchers=slow_watchers)


class SameConditions(unittest.TestCase):
    def test_same_seed_same_session(self):
        cfg = util.small()
        a, b = Session(cfg, scenarios.by_name("one-bad"), 3), Session(cfg, scenarios.by_name("one-bad"), 3)
        self.assertEqual(a.ppm.tolist(), b.ppm.tolist())
        self.assertEqual(a.loads, b.loads)
        self.assertEqual(a.rounds, b.rounds)
        ua, _, na = a.lines()
        ub, _, nb = b.lines()
        self.assertEqual(ua[2].d, ub[2].d)
        self.assertEqual(na[1][3].d, nb[1][3].d)
        self.assertEqual(a.pads.runs[1].tolist(), b.pads.runs[1].tolist())

    def test_a_players_conditions_do_not_depend_on_the_watchers(self):
        sc = scenarios.by_name("pathological")
        a = Session(util.small(watchers=2), sc, 5)
        b = Session(util.small(watchers=0), sc, 5)
        self.assertEqual(a.ppm[:4].tolist(), b.ppm[:4].tolist())
        self.assertEqual(a.boot[:4], b.boot[:4])
        self.assertEqual([r[:4] for r in a.loads], [r[:4] for r in b.loads])
        la, lb = a.lines(), b.lines()
        for c in range(4):
            self.assertEqual(la[0][c].d, lb[0][c].d)
            self.assertEqual(la[1][c].d, lb[1][c].d)
            for d in range(4):
                if c != d:
                    self.assertEqual(la[2][c][d].d, lb[2][c][d].d)

    def test_console_clocks(self):
        s = Session(util.small(seats=10, watchers=2), scenarios.by_name("all-good"), 1)
        for p in s.period:
            self.assertLessEqual(abs(p * FIELD_HZ - 1.0), 50e-6 + 1e-12)
        self.assertGreater(len(set(round(p, 12) for p in s.period)), 5)


class Models(unittest.TestCase):
    def test_both_models_are_deterministic_and_never_desync(self):
        cfg = util.small()
        for model in ("host", "edge"):
            a = run.run_one(scenarios.by_name("home-mix"), cfg, 2, model)
            b = run.run_one(scenarios.by_name("home-mix"), cfg, 2, model)
            a.pop("wall_s"), b.pop("wall_s")
            self.assertEqual(a, b, model)
            self.assertEqual(a["W6_desyncs"], 0)
            self.assertEqual(a["invariant_violations"], 0)
            self.assertGreater(a["W3_presses"], 500)

    def test_edge_a_bad_modem_costs_only_its_own_player(self):
        sc = scenario(modem=lambda c: "bad" if c == 1 else "good")
        r = run.run_one(sc, util.small(minutes=4), 1, "edge")
        self.assertEqual(r["pauses_from_another_players_line_per_10h"], 0)
        h = run.run_one(sc, util.small(minutes=4), 1, "host")
        self.assertGreater(h["pauses_from_another_players_line_per_10h"], 0)

    def test_edge_internet_stalls_are_reported_by_leg(self):
        sc = scenario(access="bloat")
        r = run.run_one(sc, util.small(minutes=4, calib_s=10.0, edge_q=0.9), 1, "edge")
        self.assertGreater(r["W7_stalls_per_h"]["internet"], 0)

    def test_dropped_call_stalls_everyone_today_and_nobody_edge_decided(self):
        sc = scenario(drops={2: (0.5, 30.0)})
        cfg = util.small(minutes=3)
        h = run.run_one(sc, cfg, 1, "host")
        e = run.run_one(sc, cfg, 1, "edge")
        self.assertEqual(h["dropped_consoles"], [2])
        self.assertEqual(e["dropped_consoles"], [2])
        self.assertGreater(h["pauses_from_another_players_line_per_10h"], 0)
        self.assertEqual(e["pauses_from_another_players_line_per_10h"], 0)
        self.assertEqual(e["presses_lost"], 0)

    def test_today_a_slow_watcher_holds_players_at_a_sync_point(self):
        sc = scenario(slow_watchers=(0,))
        h = run.run_one(sc, util.small(minutes=3), 1, "host")
        self.assertGreater(h["sync_points"], 0)
        self.assertGreater(h["W4_watcher_delay_s_per_session_h"], 0)

    def test_host_loop_a_slow_watcher_is_detached_and_never_holds_a_player(self):
        sc = scenario(slow_watchers=(0,))
        r = run.run_one(sc, util.small(minutes=3), 1, "host+loop")
        self.assertGreater(r["sync_points"], 0)
        self.assertEqual(r["W4_watcher_delay_s_per_session_h"], 0)
        self.assertGreater(r["watchers_detached"], 0)
        self.assertEqual(r["W6_desyncs"], 0)

    def test_host_loop_wait_holds_a_sync_point_for_a_slow_watcher_and_detaches_none(self):
        sc = scenario(slow_watchers=(0,))
        cfg = util.small(minutes=3)
        w = run.run_one(sc, cfg, 1, "host+loop/wait")
        d = run.run_one(sc, cfg, 1, "host+loop")
        self.assertGreater(w["sync_points"], 0)
        self.assertGreater(w["W4_watcher_delay_s_per_session_h"], 0)
        self.assertEqual(w["watchers_detached"], 0)
        self.assertEqual(w["W6_desyncs"], 0)
        self.assertEqual(d["W4_watcher_delay_s_per_session_h"], 0)
        self.assertGreater(d["watchers_detached"], 0)

    def test_todays_delay_climbs_from_ls_delay_and_comes_down(self):
        h = run.run_one(scenario(modem="home"), util.small(minutes=4), 1, "host")
        self.assertEqual(h["delay_frames"]["min"], 4)
        self.assertGreater(h["delay_frames"]["max"], 6)
        self.assertGreaterEqual(h["delay_frames"]["changes"], 2)

    def test_an_ask_over_the_whole_loop_covers_a_long_internet_path(self):
        sc = scenarios.by_name("transcontinental")
        cfg = util.small(minutes=4)
        h = run.run_one(sc, cfg, 1, "host")
        f = run.run_one(sc, cfg, 1, "host+loop")
        self.assertEqual(f["W6_desyncs"], 0)
        self.assertGreater(f["delay_frames"]["mean"], h["delay_frames"]["mean"])
        self.assertLess(f["W2_stalls_per_h"], h["W2_stalls_per_h"] / 2)

    def test_host_loop_a_watcher_never_raises_the_delay(self):
        sc = scenario(watcher_access="bloat", watcher_modem="bad")
        r = run.run_one(sc, util.small(minutes=3), 1, "host+loop")
        self.assertEqual(r["W4_watcher_raised_delay_frames"], 0)

    def test_edge_fixed_delay_and_override(self):
        cfg = util.small(edge_reeval_s=0.0)         # the delay from the calibration window only
        e = run.run_one(scenarios.by_name("all-good"), cfg, 1, "edge")
        self.assertGreaterEqual(e["delay_frames"]["fixed"], cfg.edge_k + 2)
        self.assertEqual(e["delay_frames"]["changes"], 0)
        o = run.run_one(scenarios.by_name("all-good"), cfg, 1, "edge", edge_delay=e["delay_frames"]["fixed"] + 5)
        self.assertEqual(o["delay_frames"]["fixed"], e["delay_frames"]["fixed"] + 5)

    def test_up_repeats_are_what_keeps_every_press(self):
        sc = scenario(modem="noisy")            # error control off: bursts of corrupted packets both ways
        cfg = util.small(minutes=3)
        on = run.run_one(sc, cfg, 1, "edge")
        off = run.run_one(sc, dataclasses.replace(cfg, edge_up_repeat=False), 1, "edge")
        self.assertEqual(on["presses_lost"], 0)
        self.assertGreater(off["presses_lost"], 0)
        self.assertGreater(off["W3_moved1_per_1000"] + off["W3_moved_more_per_1000"], 0)

    def test_wide_pads_and_reading_twice(self):
        for kw in ({"width": 2}, {"reads_per_field": 2}):
            for model in ("host", "edge"):
                r = run.run_one(scenarios.by_name("home-mix"), util.small(**kw), 1, model)
                self.assertEqual(r["W6_desyncs"], 0)
                if "reads_per_field" in kw:
                    self.assertAlmostEqual(r["W1_down_bytes_per_field"]["budget_mean"], 2 * 16 / 1.5)


    def test_the_pace_rule_and_the_lower_rule(self):
        """host+loop+pace: a player stalling past 2% of 300 bundles beside one that does not is faster than the
        session; host+loop+floor: never one whose pad was the last in on more than 5% of them (aether-lower-rule)."""
        from collections import deque
        from sim.host_model import HostFloorModel, HostPaceModel
        stalls = [deque(), deque(range(1000, 1300, 30))]      # player 1 stalled on 10 of the last 300 bundles
        last = [0, 280]                                         # ... and its pad was the last in on 280 of them
        pace = HostPaceModel(None)._judged(2, [True, True], [deque(q) for q in stalls], last, 1300)
        floor = HostFloorModel(None)._judged(2, [True, True], [deque(q) for q in stalls], last, 1300)
        self.assertEqual((pace, floor), ({0}, {0, 1}))
        self.assertEqual(HostFloorModel(None)._judged(2, [True, True], [deque(q) for q in stalls], [280, 0], 1300),
                         {0})                                   # one the host does not wait on is still faster
        self.assertEqual(HostPaceModel._lower_k([deque((r, 9) for r in range(400)), None], [True, True], 0, 14, 10),
                         4)                                     # the floor bounds a lowering; None: not judged

    def test_a_lowering_on_a_steady_line_is_never_put_back(self):
        """R11's LowerRule reference (switchboard claude/adapt-putback a97497e: the real LsRelay, _adapt_delay and LsFeed):
        a 250 ms line from 19 frames goes 19 -> 18 -> 17 and is never put back. A lowering drops pad frames that have
        arrived and equal the bundle before, so the consoles lose exactly the k bundles held, and no wait follows."""
        import tempfile
        from sim import lines as L
        from sim.session import Session
        from sim.host_model import HostPaceModel
        tmp = tempfile.mkdtemp()
        secs = 200.0
        t = [i / 60.0 for i in range(int(secs * 60))]

        def trace(name, ms, leg):
            p = os.path.join(tmp, name)
            L.write_trace(p, L.Trace(t, [ms / 1000.0] * len(t), {"leg": leg}))
            return p
        files = {("up", 0): trace("u0", 100, "modem"), ("down", 0): trace("d0", 150, "modem"),
                 ("up", 1): trace("u1", 5, "modem"), ("down", 1): trace("d1", 5, "modem"),
                 ("net", 0, 1): trace("n01", 3.5, "internet"), ("net", 1, 0): trace("n10", 3.5, "internet")}
        sc = scenarios.Scenario("steady250", "a steady 250 ms line", scenarios.by_name("mac-mister").modems,
                                scenarios.by_name("mac-mister").access, files=files)
        cfg = util.small(seats=2, watchers=0, minutes=2.0, host_delay0=19, round_s=(1e6, 1e6))   # no sync points
        m = HostPaceModel(Session(cfg, sc, 1))
        r = m.run()
        steps = [d for _, d in m.metrics.delay_steps]
        self.assertEqual(r["W6_desyncs"], 0)
        self.assertTrue(steps and all(b <= a for a, b in zip(steps, steps[1:])), m.metrics.delay_steps)
        self.assertLess(steps[-1], 19)

    def test_the_mac_mister_pair_runs_every_host_variant(self):
        cfg = util.small(seats=2, watchers=0, minutes=2.0)
        for model in ("host+loop+pace", "host+loop+floor"):
            r = run.run_one(scenarios.by_name("mac-mister"), cfg, 1, model)
            self.assertEqual(r["W6_desyncs"], 0)
            d = r["delay_frames"]
            share = sum(k * n for k, n in d["bundles_at"].items()) / float(sum(d["bundles_at"].values()))
            self.assertAlmostEqual(share, d["mean"], places=6)  # the time share is the mean's
            self.assertGreaterEqual(r["delay_frames"]["min"], 4)


if __name__ == "__main__":
    unittest.main()
