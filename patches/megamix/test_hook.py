#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && FM_CUE="Fighters Megamix (USA) (RE).cue" [FM_SAV=vf.sav] \
      /usr/bin/python3 -m unittest -v test_hook
(about 2 minutes; skipped without FM_CUE or the kit). FM_SAV: a shared save in the hook's layout (SAV1, length, BupDir,
data) whose GAME TYPE is VIRTUA FIGHTER, e.g. a console's FIGHTERS_MM as the switchboard reads it (bupraw.c)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402

CUE = os.environ.get("FM_CUE")
RUNS = 1500
SAV1_VF = (Path(os.environ["FM_SAV"]).read_bytes() if os.environ.get("FM_SAV") else None)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs FM_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("mega", CUE, tempfile.mkdtemp(prefix="fm-plain-"))

    def check(self, st):
        self.assertGreaterEqual(st["run"], RUNS)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], RUNS - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_holds_32(self):
        st = lsharness.run("mega", self.cue, "--runs", RUNS, "--delay", 20, "--peek", "0609FB5C:1")  # a delay past 8
        self.check(st)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertGreaterEqual(st["packets"], RUNS)
        self.assertIsNotNone(st["spare"])                   # LEAD reported
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertEqual(st["peek_0609fb5c"], "00")         # no shared save: GAME TYPE as on a fresh save

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("mega", self.cue, "--runs", RUNS, "--rare")
        self.check(st)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], RUNS // 2)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("mega", self.cue, "--runs", RUNS, "--jitter", 0.2, "--window", 2, "--delay", 8)
        self.check(st)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)
        self.assertGreaterEqual(st["waits"], st["aux"]["stalls"] * 9 // 10)

    @unittest.skipUnless(SAV1_VF, "needs FM_SAV")
    def test_the_shared_save_is_what_the_game_reads(self):
        sav = Path(tempfile.mkdtemp(prefix="fm-sav-")) / "vf.sav"
        sav.write_bytes(SAV1_VF)
        st = lsharness.run("mega", self.cue, "--runs", 300, "--save", sav, "--peek", "0609FB5C:1")
        self.assertEqual(st["peek_0609fb5c"], "01")         # the save's GAME TYPE (VIRTUA FIGHTER) in the game's RAM


if __name__ == "__main__":
    unittest.main()
