"""Per-player delay (delays.py and the edge model's per-player mode)."""

import dataclasses
import unittest

import numpy as np

from sim.tests import util  # noqa: F401 - puts the repo root on sys.path
from sim import delays, run, scenarios
from sim.edge_model import EdgeModel
from sim.session import T0, Session

TH = 0.5 * T0


def _check(sol, U, DN, I):
    """Every one-way constraint holds with the solved d and offsets (internet split half each way)."""
    d, o = sol["d"], sol["o"]
    N = len(d)
    for s in range(N):
        assert d[s] * T0 >= U[s] + DN[s] + TH - 1e-9
        for c in range(N):
            if s != c:
                L = U[s] + 0.5 * (I[s][c] + I[c][s]) + DN[c]
                assert d[s] * T0 + o[c] - o[s] >= L + TH - 1e-9, (s, c)


class Solver(unittest.TestCase):
    U = [0.05] * 4
    DN = [0.10] * 4

    def test_alike_seats_get_alike_delays(self):
        I = [[0.0 if a == b else 0.01 for b in range(4)] for a in range(4)]
        sol = delays.solve(self.U, self.DN, I, T0, TH)
        self.assertLessEqual(max(sol["d"]) - min(sol["d"]), 1)
        _check(sol, self.U, self.DN, I)

    def test_the_far_seat_pays_and_the_near_ones_keep_theirs(self):
        far = 0.2
        I = [[0.0 if a == b else (far if 3 in (a, b) else 0.005) for b in range(4)] for a in range(4)]
        sol = delays.solve(self.U, self.DN, I, T0, TH)
        near = delays.solve(self.U[:3], self.DN[:3], [r[:3] for r in I[:3]], T0, TH)["d"]
        self.assertEqual(sol["d"][:3], near)
        self.assertGreater(sol["d"][3], max(near) + 10)
        self.assertGreater(sol["o"][3], max(sol["o"][:3]))       # the far console runs its frames later
        _check(sol, self.U, self.DN, I)

    def test_pairs_and_own_loops_are_met_and_the_sum_is_least(self):
        import itertools
        I = [[0.0, 0.03, 0.08], [0.03, 0.0, 0.05], [0.08, 0.05, 0.0]]
        U, DN = [0.05, 0.12, 0.05], [0.1, 0.1, 0.2]
        sol = delays.solve(U, DN, I, T0, TH)
        _check(sol, U, DN, I)
        P, own = sol["pair_need"], sol["own_need"]
        best = min(sum(x) for x in itertools.product(range(40), repeat=3)
                   if all(x[i] >= own[i] for i in range(3)) and
                   all(x[int(k[0])] + x[int(k[2])] >= v for k, v in P.items()))
        self.assertEqual(sum(sol["d"]), best)


class Model(unittest.TestCase):
    def test_off_is_the_shared_delay_model(self):
        # pinned from the edge model before per-player delay (aether-sim 5aaab7a), same session; re-pinned at the
        # Saturn's measured field rate (59.825 Hz, S0FF11EF), and again for the path budget with the measured FIFO wait
        r = run.run_one(scenarios.by_name("pathological"), util.small(minutes=1.5, edge_reeval_s=0.0), 1, "edge")
        got = (r["delay_frames"]["fixed"], r["pauses_per_10h"], r["W2_stalls_per_h"], r["W3_presses"],
               r["W3_moved1_per_1000"], r["W3_moved_more_per_1000"], r["overruns"], r["gobacks"], r["repairs"],
               r["W5_pacing_holds_per_session_h"])
        want = (21, 723.2737027609155, 96.43649370145542, 814, 22.11302211302211, 163.39066339066338, 22, 4, 25,
                2340.4386943851714)
        self.assertEqual(got[0], want[0])
        for g, w in zip(got[1:], want[1:]):
            self.assertAlmostEqual(g, w, places=6)
        cfg = util.small(minutes=2)
        sc = scenarios.by_name("home-mix")
        a = run.run_one(sc, cfg, 3, "edge")
        b = run.run_one(sc, dataclasses.replace(cfg, edge_per_player=False, edge_pp_modem="median"), 3, "edge")
        for x in (a, b):
            x.pop("wall_s")
        self.assertEqual(a, b)

    def test_per_player_keeps_every_press_and_never_desyncs(self):
        cfg = util.small(minutes=3, edge_per_player=True)
        for name in ("us-geo", "one-bad", "pathological"):
            r = run.run_one(scenarios.by_name(name), cfg, 1, "edge")       # raises on a desync or a violation
            self.assertEqual(r["presses_lost"], 0, name)
            pp = r["edge_per_player"]
            self.assertEqual(len(pp["d"]), cfg.seats)
            for k, need in pp["pair_need"].items():
                i, j = int(k.split("-")[0]), int(k.split("-")[1])
                self.assertGreaterEqual(pp["d"][i] + pp["d"][j], need)

    def test_per_player_watchers_never_delay_a_player(self):
        cfg = util.small(minutes=2.5, watchers=2, edge_per_player=True)
        sc = scenarios.by_name("pathological")
        e = EdgeModel(Session(cfg, sc, 2), keep_players=True)
        e.run()
        worst, same = run.watcher_effect(sc, cfg, 2, e.players_trace)
        self.assertEqual(worst, 0.0)
        self.assertTrue(same)

    def test_geography_scenario_paths(self):
        s = Session(util.small(minutes=1, seats=4, watchers=0), scenarios.by_name("us-geo"), 1)
        med = lambda a, b: float(np.nanmin(s.traces["net"][a][b].delay[:600]))     # noqa: E731
        self.assertLess(med(0, 1), med(0, 2))           # New York-Boston nearer than New York-Chicago
        self.assertLess(med(0, 2), med(0, 3))           # ... nearer than New York-Los Angeles
        self.assertGreater(med(0, 3), 0.033)


if __name__ == "__main__":
    unittest.main()
