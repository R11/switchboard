#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && NBA_CUE="NBA Jam - Tournament Edition (USA) (3S).cue" /usr/bin/python3 -m unittest -v test_hook
(about 15 minutes; skipped without NBA_CUE or the kit)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402

CUE = os.environ.get("NBA_CUE")
RUNS = 4000                         # the intros, the title, four joins, team pick, the matchup, play with pauses


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs NBA_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("nba", CUE, tempfile.mkdtemp(prefix="nba-plain-"))

    def check(self, st, runs=RUNS, changed=30):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], changed)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_four_seats_join_and_the_tap_is_there(self):
        st = lsharness.run("nba", self.cue, "--seats", 4, "--runs", 3000, "--scripted", "--peek", "0607F5D8:2")
        self.check(st, 3000)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["peek_0607f5d8"], "0000")           # a six-player tap on port 1: the four-player modes

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("nba", self.cue, "--seats", 2, "--runs", 1500, "--rare")
        self.check(st, 1500, changed=10)                        # the console's own pad: the logos ignore it
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], 1500 // 2)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py NBA_LOGIC) is equal at every run."""
        a = lsharness.run("nba", self.cue, "--seats", 4, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("nba", self.cue, "--seats", 4, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])


if __name__ == "__main__":
    unittest.main()
