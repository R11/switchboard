#!/usr/bin/env python3
"""satiator_return (satret.c) on the host: with Aether's in-game-reset guard installed (0x0600026C = 0x060003C0) it
clears HIRQ DCHG and jumps to the guard before touching anything else; otherwise it is the in-game reset's steps and
SYSRES as before.  /usr/bin/python3 -m unittest -v test_satret"""

import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
SATRET = os.environ.get("SATRET_UNDER_TEST") or os.path.join(REPO, "satret.c")     # prove_fail.py: a mutated copy

OLD_PATH = ["sr f0", "cmd 7500", "cmd 0600", "cmd 11ff", "cmd 48fc", "api 1", "cmd 0400", "call ad", "call ac",
            "cd_mode", "sr 00", "ret -5 com 0d"]


class Return(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = os.path.join(cls.tmp.name, "csatret")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-DSATRET_HOST",
                               "-I", os.path.join(HERE, "stub"), "-I", REPO, "-o", cls.exe,
                               os.path.join(HERE, "csatret_main.c"), SATRET])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_with(self, execdmp, api=1):
        return subprocess.run([self.exe, "%08x" % execdmp, str(api)], stdout=subprocess.PIPE,
                              universal_newlines=True, check=True).stdout.strip().split("\n")

    def test_the_guard_installed_clears_dchg_then_jumps_to_it_first(self):
        self.assertEqual(self.run_with(0x060003C0), ["sr f0", "r32 0600026c", "jump 060003c0 ffdf"])

    def test_no_guard_is_the_old_path(self):
        for word in (0x00001A40, 0, 0x060003C4, 0x060003BF):       # a BIOS SYS_EXECDMP, nothing, near misses
            self.assertEqual(self.run_with(word), OLD_PATH[:1] + ["r32 0600026c"] + OLD_PATH[1:], hex(word))

    def test_no_guard_and_no_satiator_returns_minus_1(self):
        self.assertEqual(self.run_with(0, api=0), ["sr f0", "r32 0600026c", "cmd 7500", "cmd 0600", "cmd 11ff",
                                                   "cmd 48fc", "api 0", "sr 00", "ret -1 com 00"])


if __name__ == "__main__":
    unittest.main()
