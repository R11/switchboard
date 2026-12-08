#!/usr/bin/env python3
"""A+B+C+Start back to the Satiator menu on every disc: pad_combo (smpcpad.c) on the host, and each disc's pad read
feeding it.  /usr/bin/python3 -m unittest -v test_combo"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
A, B, C, START, UP = 4, 1, 2, 8, 16
ABCS = A | B | C | START


class Combo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = os.path.join(cls.tmp.name, "ccombo")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Werror", "-Wno-int-to-pointer-cast",
                               "-I", os.path.join(HERE, "stub"), "-I", REPO, "-o", cls.exe,
                               "-include", os.path.join(HERE, "stub", "host_smpc.h"),
                               "-DREG8(a)=host_smpc[(a) - 0x20100000u]",
                               os.path.join(HERE, "ccombo_main.c"), os.path.join(REPO, "smpcpad.c"),
                               os.path.join(REPO, "sbc.c"), os.path.join(REPO, "sbframe.c")])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def fires(self, reads):
        out = subprocess.run([self.exe], input="".join("%d %x\n" % r for r in reads).encode(),
                             stdout=subprocess.PIPE, check=True).stdout.decode()
        return [int(x) for x in out.split()]

    def collect(self, lines):
        """Lines for ccombo ("r F HELD FIELDS": a PAD, "p F HELD"): ({frame: pad_collect()}, [combo fires])."""
        out = subprocess.run([self.exe], input="".join(l + "\n" for l in lines).encode(), stdout=subprocess.PIPE,
                             check=True).stdout.decode().splitlines()
        held = {int(l.split()[1]): int(l.split()[2], 16) for l in out if l.startswith("h ")}
        return held, [int(l) for l in out if not l.startswith("h ")]

    def test_pad_collect_reads_the_hardware_pad(self):
        held, _ = self.collect(["p 1 %x" % (A | UP), "p 2 0"])
        self.assertEqual(held, {1: A | UP, 2: 0})

    def test_the_remote_pad_is_ored_in_for_its_fields(self):
        held, _ = self.collect(["r 100 %x 6" % A] + ["p %d %x" % (f, UP if f == 102 else 0) for f in range(100, 108)])
        self.assertEqual(held, {100: A, 101: A, 102: A | UP, 103: A, 104: A, 105: A, 106: 0, 107: 0})

    def test_fields_0_releases_the_remote_pad(self):
        held, _ = self.collect(["r 10 %x 50" % START, "p 11 0", "r 12 %x 0" % START, "p 13 0"])
        self.assertEqual(held, {11: START, 13: 0})

    def test_the_combo_fires_from_the_remote_pad(self):
        held, fires = self.collect(["r 200 %x 20" % ABCS] + ["p %d 0" % f for f in range(200, 240)])
        self.assertEqual(fires, [208])
        self.assertEqual(held[219], ABCS)
        self.assertEqual(held[220], 0)

    def test_held_a_few_frames_fires_once(self):
        self.assertEqual(self.fires([(f, ABCS) for f in range(100, 160)]), [108])

    def test_passing_through_does_not_fire(self):
        reads = [(f, ABCS if f % 10 < 5 else A | B) for f in range(100, 200)]
        self.assertEqual(self.fires(reads), [])

    def test_other_buttons_held_too(self):
        self.assertEqual(self.fires([(f, ABCS | UP) for f in range(0, 20)]), [8])

    def test_released_and_held_again_fires_again(self):
        reads = [(f, ABCS) for f in range(0, 12)] + [(12, 0)] + [(f, ABCS) for f in range(13, 30)]
        self.assertEqual(self.fires(reads), [8, 21])

    def test_one_read_short_of_the_hold(self):
        self.assertEqual(self.fires([(f, ABCS) for f in range(0, 8)] + [(8, A)]), [])


class Wired(unittest.TestCase):
    """Each disc's pad read feeds pad_combo, and what it sets leads to the Satiator menu."""

    def src(self, path):
        with open(os.path.join(REPO, path)) as f:
            return f.read()

    def test_each_disc_feeds_its_reads(self):
        for path, flag in (("main.c", "g_pad_combo"), ("lobby/main.c", "g_combo"), ("linktest/main.c", "g_combo")):
            self.assertRegex(self.src(path), r"if \(pad_combo\(now, g_frames\)\) %s = true;" % flag, path)

    def test_each_disc_says_it_takes_the_remote_pad(self):
        self.assertRegex(self.src("sbc.h"), r"#define SB_CAPS +\(.*\| SB_CAP_DEBUG\)")
        for path in ("main.c", "lobby/main.c", "linktest/main.c"):
            self.assertRegex(self.src(path), r"SB_CAPS \|", path)
        self.assertIn("else if (h[0] == LTC_PAD) sbc_pad_in(h + 1, hl - 1);", self.src("linktest/main.c"))

    def test_each_disc_waits_for_the_release_before_the_reset(self):
        for path in ("main.c", "lobby/main.c", "linktest/main.c"):
            s = self.src(path)
            for m in re.finditer(r"satiator_return\(\)", s):
                self.assertIn("PAD_ABCS) == PAD_ABCS", s[max(0, m.start() - 300):m.start()], path)


if __name__ == "__main__":
    unittest.main()
