#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && DH_CUE="Die Hard Arcade (USA).cue" /usr/bin/python3 -m unittest -v test_hook
(about 15 minutes; skipped without DH_CUE or the kit)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402

CUE = os.environ.get("DH_CUE")
GO = lsharness.DH_GO
RUNS = GO + 1500


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs DH_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("dh", CUE, tempfile.mkdtemp(prefix="dh-plain-"))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_both_seats_play(self):
        runs = GO + 1100                    # P1 started at GO, the bot's P2 at GO + 700
        st = lsharness.run("dh", self.cue, "--runs", runs, "--delay", 20, "--peek", "0609FD74:1")  # a delay past 8
        self.check(st, runs)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertEqual(st["peek_0609fd74"], "02")             # credits: 4, less one for each player who started

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("dh", self.cue, "--runs", RUNS, "--rare")
        self.check(st)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], RUNS // 2)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py DH_LOGIC) is equal at every run."""
        a = lsharness.run("dh", self.cue, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("dh", self.cue, "--runs", RUNS, "--scripted", "--logic", "--cache", "data",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])


if __name__ == "__main__":
    unittest.main()
