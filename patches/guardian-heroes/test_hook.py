#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && GH_CUE="Guardian Heroes (USA).cue" /usr/bin/python3 -m unittest -v test_hook
(about 2 minutes; skipped without GH_CUE or the kit)"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402

CUE = os.environ.get("GH_CUE")
RUNS = 1500
ROSTER = 0x0601D7D2                 # the save's versus roster, a byte a fighter (1: playable), 57 of them


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs GH_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("gh", CUE, tempfile.mkdtemp(prefix="gh-plain-"))

    def check(self, st):
        self.assertGreaterEqual(st["run"], RUNS)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], RUNS - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_holds_32(self):
        st = lsharness.run("gh", self.cue, "--runs", RUNS, "--delay", 20)    # a delay past 8 bundles
        self.check(st)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertGreaterEqual(st["packets"], RUNS)
        self.assertIsNotNone(st["spare"])                   # LEAD reported
        self.assertLess(st["aux"]["stalls"], 10)

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("gh", self.cue, "--runs", RUNS, "--rare")
        self.check(st)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], RUNS // 2)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("gh", self.cue, "--runs", RUNS, "--jitter", 0.2, "--window", 2, "--delay", 8)
        self.check(st)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)
        self.assertGreaterEqual(st["waits"], st["aux"]["stalls"] * 9 // 10)


    def test_a_fresh_online_save_has_every_fighter(self):
        """A console with no GUARDIAN_ON, in a session and offline: the game's fresh save (0x06004B1C, mkgh.py
        ROSTER_FILL) has the whole versus roster, where stock it has fighters 2-6."""
        d = tempfile.mkdtemp(prefix="gh-save-")
        Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([]))
        st = lsharness.run("gh", self.cue, "--runs", 300, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:57" % ROSTER, out=d)
        self.assertEqual(st["peek_%08x" % ROSTER], "01" * 57)
        st = lsharness.run("gh", self.cue, "--offline", 2400, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:57" % ROSTER, out=tempfile.mkdtemp(prefix="gh-save-"))
        self.assertEqual(st["peek_%08x" % ROSTER], "01" * 57)


if __name__ == "__main__":
    unittest.main()
