#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && WH_CUE="Winter Heat (USA).cue" /usr/bin/python3 -m unittest -v test_hook
(about 25 minutes; skipped without WH_CUE or the kit)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402

CUE = os.environ.get("WH_CUE")
RUNS = 6000                         # title, 11 EVENT HEAT, four joins, speed skiing's two heats, ski jumping


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs WH_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("wh", CUE, tempfile.mkdtemp(prefix="wh-plain-"))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_four_seats_join(self):
        st = lsharness.run("wh", self.cue, "--seats", 4, "--runs", 1500, "--delay", 20, "--scripted",
                           "--peek", "060631A8:4")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertLessEqual(st["ring_max"], 3 * lsharness.sb.LS_FIFO)     # nothing streamed ahead into a load (#38)
        self.assertEqual(st["peek_060631a8"], "00010203")       # players 1-4 on the tap's connectors 1-4

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("wh", self.cue, "--seats", 3, "--runs", 1500, "--rare", "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        unchanged = st["pads_checked"] - st["changed"]      # a rare line saves only these: a changed pad always goes
        self.assertLessEqual(st["packets"], st["changed"] + unchanged // lsharness.sb.LS_UPK + 16)    # #38, as in #39

    def test_the_title_waits_for_start(self):
        """No pad pressed for 3000 runs (stock: the attract demo when the countdown reaches 0x100000, which restarts
        it): the countdown runs past it and the title is still up."""
        st = lsharness.run("wh", self.cue, "--seats", 2, "--runs", 3000, "--idle", "--peek", "06061DC8:4",
                           "--peek", "060601B6:2")
        self.assertGreater(int(st["peek_06061dc8"], 16), 0x100000)
        self.assertEqual(st["peek_060601b6"], "0001")

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py WH_LOGIC) is equal at every run."""
        a = lsharness.run("wh", self.cue, "--seats", 4, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("wh", self.cue, "--seats", 4, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])


if __name__ == "__main__":
    unittest.main()
