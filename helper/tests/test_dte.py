#!/usr/bin/env python3
"""sbdte.c on the host: the dte= hint, the re-attach policy, the SBDTE line and the card read.
/usr/bin/python3 -m unittest -v test_dte"""
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
SBDTE = os.environ.get("SBDTE_UNDER_TEST") or os.path.join(REPO, "sbdte.c")


class Dte(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = os.path.join(cls.tmp.name, "csbdte")
        subprocess.check_call([cc, "-std=gnu99", "-Wall", "-Wextra", "-Werror", "-DSBDTE_HOST", "-I",
                               os.path.join(HERE, "stub"), "-I", REPO, "-o", cls.exe, os.path.join(HERE, "csbdte_main.c"),
                               SBDTE])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_(self, *args):
        return subprocess.run([self.exe] + [str(a) for a in args], stdout=subprocess.PIPE, universal_newlines=True,
                              check=True).stdout.strip()


class Pure(Dte):
    def test_parse(self):
        cases = {"dte=4\n": 4, "dte=8\n": 8, "dte=4": 4, "dte=4\r\n": 4,
                 "at_start=0\npop_all=1\nret=0\ndte=4\nmodem=0\nati=00000000\n": 4,
                 "at_start=0\npop_all=0\n": 0, "": 0, "dte=6\n": 0, "dte=44\n": 0, "dte=\n": 0, "xdte=4\n": 0,
                 "at_start=0\npop_all=0\nret=1\n": 0}
        for text, want in cases.items():
            self.assertEqual(self.run_("parse", text.encode().hex() or "-"), str(want), repr(text))

    def test_other(self):
        self.assertEqual(self.run_("other", 4), "8")
        self.assertEqual(self.run_("other", 8), "4")

    def test_reattach_hint_right_is_one_try_no_reopen(self):
        self.assertEqual(self.run_("reattach", 8, 8), "tries 1 used 8 opens -")
        self.assertEqual(self.run_("reattach", 4, 4), "tries 1 used 4 opens -")

    def test_a_fast_hint_falls_back_to_the_default(self):
        self.assertEqual(self.run_("reattach", 4, 8), "tries 2 used 8 opens 8")

    def test_the_default_never_tries_a_faster_rate(self):
        self.assertEqual(self.run_("reattach", 8, 4), "tries 0 used 8 opens -")

    def test_the_default_retries_at_the_default(self):
        self.assertEqual(self.run_("reattach_slow", 8, 8), "tries 2 used 8 opens -")
        self.assertEqual(self.run_("reattach_slow", 4, 4), "tries 0 used 8 opens 8")

    def test_no_hint_is_the_default(self):
        self.assertEqual(self.run_("reattach", 0, 8), "tries 1 used 8 opens -")
        self.assertEqual(self.run_("reattach", 0, 4), "tries 0 used 8 opens -")

    def test_a_lab_divisor_is_tried_as_opened_then_the_default(self):
        self.assertEqual(self.run_("reattach", 3, 3), "tries 1 used 3 opens -")
        self.assertEqual(self.run_("reattach", 3, 8), "tries 2 used 8 opens 8")

    def test_reattach_call_ended_is_not_retried(self):
        self.assertEqual(self.run_("reattach_ended", 8, 4), "tries 0 used 8 opens -")
        self.assertEqual(self.run_("reattach_ended", 4, 8), "tries 0 used 4 opens -")

    def test_reattach_no_helper_at_either_rate(self):
        self.assertEqual(self.run_("reattach", 4, 0), "tries 0 used 8 opens 8")
        self.assertEqual(self.run_("reattach", 8, 0), "tries 0 used 8 opens -")

    def test_line(self):
        line = self.run_("line", 4, "F", 1, 12)
        self.assertRegex(line, r"^SBDTE 4 F 1 12 [0-9A-F]{2}$")
        self.assertEqual(int(line[-2:], 16), sum(b"SBDTE 4 F 1 12") & 0xFF)
        self.assertFalse(set(line.encode()) & {0xA4, 0xA5, 0xA6, 0xA7, 0xA8, 0xA9, 0x7D, 0x2B})


class Latch(Dte):
    def test_a_16550_holds_the_divisor_written(self):
        self.assertEqual(self.run_("latch", "real", 8, 8), "latches 1 lcr 03 r3=03 w3=83 r0=08 r1=00 w3=03")
        self.assertTrue(self.run_("latch", "real", 4, 4).startswith("latches 1 "))

    def test_the_mister_cores_fixed_latch_is_not_a_rate(self):
        self.assertEqual(self.run_("latch", "fixed", 8, 8), "latches 0 lcr 03 r3=03 w3=83 r0=0C r1=00 w3=03")
        self.assertTrue(self.run_("latch", "fixed", 4, 4).startswith("latches 0 "))

    def test_a_different_divisor_is_not_the_one_written(self):
        self.assertTrue(self.run_("latch", "real", 4, 8).startswith("latches 0 "))

    def test_no_uart_is_assumed_to_matter(self):
        self.assertEqual(self.run_("latch", "none", 8, 8), "latches 1 lcr 03")


class Read(Dte):
    def read(self, sat, content):
        out = self.run_("read", sat, content.encode().hex() if content else ("none" if content is None else "-"))
        out = out.split("\n")
        return out[:-1], out[-1]

    def test_no_satiator_is_the_default_and_no_extra_mode_switch(self):
        trace, res = self.read(0, "dte=4\n")
        self.assertEqual(trace, ["api 0"])
        self.assertEqual(res, "div 8 src S")

    def test_no_file_is_the_default_and_back_to_cd_mode(self):
        trace, res = self.read(1, None)
        self.assertEqual(trace, ["api 1", "open /aether/ONLINE.INI", "cd_mode"])
        self.assertEqual(res, "div 8 src N")

    def test_the_hint_is_read_then_closed_then_cd_mode_last(self):
        trace, res = self.read(1, "at_start=0\npop_all=1\nret=0\ndte=4\nmodem=0\nati=00000000\n")
        self.assertEqual(trace, ["api 1", "open /aether/ONLINE.INI", "read 96", "buf 54", "close", "cd_mode"])
        self.assertEqual(res, "div 4 src F")

    def test_a_bad_value_is_the_default(self):
        self.assertEqual(self.read(1, "dte=6\n")[1], "div 8 src B")
        self.assertEqual(self.read(1, "at_start=0\npop_all=0\n")[1], "div 8 src B")

    def test_cd_mode_is_always_last_after_api_mode(self):
        for content in (None, "", "dte=8\n", "x" * 300):
            trace, _ = self.read(1, content)
            self.assertEqual(trace[-1], "cd_mode", content)
            self.assertEqual(trace.count("cd_mode"), 1, content)


if __name__ == "__main__":
    unittest.main()
