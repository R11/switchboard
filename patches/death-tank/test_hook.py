#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && DT_CUE="Duke Nukem 3D (USA).cue" /usr/bin/python3 -m unittest -v test_hook
(about 10 minutes; skipped without DT_CUE or the kit)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402

CUE = os.environ.get("DT_CUE")
RUNS = 3000                         # the title, PLAY GAME, seven joins, names, a battle with shots and hits


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs DT_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("dt", CUE, tempfile.mkdtemp(prefix="dt-plain-"))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_seven_seats_join(self):
        st = lsharness.run("dt", self.cue, "--seats", 7, "--runs", 1500, "--delay", 20, "--peek", "0603E988:1")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertEqual(st["peek_0603e988"], "07")             # the game's pad count: two taps, seats 1-7

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("dt", self.cue, "--seats", 3, "--runs", 1500, "--rare")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], 1500 // 2)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py DT_LOGIC) is equal at every run."""
        a = lsharness.run("dt", self.cue, "--seats", 7, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("dt", self.cue, "--seats", 7, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_the_title_takes_start_at_the_same_run_whatever_the_cd(self):
        """Unheld runs (a hold spends a field per step, which lines CD time up differently): the console with fewer
        fields per step must still leave the title on the same run, so rand()'s index matches 1500 runs in."""
        a = lsharness.run("dt", self.cue, "--seats", 2, "--runs", 1500, "--scripted", "--peek", "06031F3C:4")
        b = lsharness.run("dt", self.cue, "--seats", 2, "--runs", 1500, "--scripted", "--peek", "06031F3C:4",
                          "--cache", "data_only", "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertEqual(a["peek_06031f3c"], b["peek_06031f3c"])


if __name__ == "__main__":
    unittest.main()
