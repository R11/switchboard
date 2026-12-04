#!/usr/bin/env python3
"""Properties over many seeded random sessions (bounded: a few simulated minutes each, single process):
- edge-decided never lets a watcher delay a player: every player's run times and the decided stream are the same
  with the watchers in, with their lines and drives made worse, and with no watchers at all;
- no press is ever lost (edge-decided), and none is played that was never pressed (both);
- every console in a session plays identical inputs (both models): no desync, no frame run before its inputs.
  python3 -m unittest -v sim.tests.test_properties      (about a minute)"""

import random
import unittest

from sim.tests import util
from sim import run, scenarios
from sim.edge_model import EdgeModel
from sim.host_model import HostModel
from sim.session import Session
from sim.tests.test_models import scenario

CASES = 6


def cases(seed=20):
    rng = random.Random(seed)
    names = [s.name for s in scenarios.matrix()]
    for i in range(CASES):
        yield dict(name=rng.choice(names), seed=rng.randrange(1, 10000),
                   cfg=util.small(seats=rng.choice([2, 3, 5, 6]), watchers=rng.choice([1, 2]),
                                  width=rng.choice([1, 2]), reads_per_field=rng.choice([1, 2]),
                                  minutes=rng.choice([1.5, 2.5])))


def trace(model, cfg, sc, seed):
    m = model(Session(cfg, sc, seed), keep_players=True)
    r = m.run()
    return r, m.players_trace


class Properties(unittest.TestCase):
    def test_identical_consoles_and_presses(self):
        for c in cases():
            sc = scenarios.by_name(c["name"])
            for model in ("host", "edge"):
                with self.subTest(model=model, **{k: v for k, v in c.items() if k != "cfg"}):
                    r = run.run_one(sc, c["cfg"], c["seed"], model)     # raises run.Broken on a desync
                    self.assertEqual(r["W6_desyncs"], 0)
                    self.assertEqual(r["invariant_violations"], 0)
                    self.assertEqual(r["presses_phantom"], 0)
                    if model == "edge":
                        self.assertEqual(r["presses_lost"], 0)

    def test_edge_watchers_never_delay_a_player(self):
        for c in cases(31):
            sc = scenarios.by_name(c["name"])
            seats = c["cfg"].seats
            worse = scenario("worse", modem="good", access="cable", watcher_modem="bad", watcher_access="bloat",
                             slow_watchers=(0, 1), seats=seats)
            base = scenario("base", modem="good", access="cable", seats=seats)
            for s in (sc, (base, worse)):
                with self.subTest(name=c["name"], seed=c["seed"], seats=seats):
                    if isinstance(s, tuple):
                        _, with_bad = trace(EdgeModel, c["cfg"], s[1], c["seed"])
                        _, with_good = trace(EdgeModel, c["cfg"], s[0], c["seed"])
                        self.assertEqual(run.players_differ(with_bad, with_good), (0.0, True))
                    else:
                        worst, same = run.watcher_effect(s, c["cfg"], c["seed"])
                        self.assertEqual(worst, 0.0)
                        self.assertTrue(same)

    def test_the_check_can_see_a_watcher_today(self):
        """Not vacuous: the same comparison finds today's host model waiting on a slow watcher."""
        cfg = util.small(minutes=2.5)
        sc = scenario("slow", slow_watchers=(0,))
        _, a = trace(HostModel, cfg, sc, 1)
        import dataclasses
        _, b = trace(HostModel, dataclasses.replace(cfg, watchers=0), sc, 1)
        worst, _ = run.players_differ(a, b)
        self.assertGreater(worst, 0.5)


if __name__ == "__main__":
    unittest.main()
