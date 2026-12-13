#!/usr/bin/env python3
"""patches/common/lssave.h, a session's save in RAM, built for the host (lssave_host.c) and driven call by call.

  /usr/bin/python3 -m unittest -v test_lssave      (from patches/common/tests; needs a host cc)"""

import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MAX = 0x574
WRITE, STAT, READ = 4, 3, 5


class LsSave(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.tmp, "lssave")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-o", cls.exe,
                               os.path.join(HERE, "lssave_host.c")])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_(self, *cmds):
        out = subprocess.run([self.exe], input="\n".join(cmds) + "\n", stdout=subprocess.PIPE, universal_newlines=True,
                             timeout=10, check=True).stdout.split("\n")
        return [l for l in out if l]

    def answers(self, out):
        return [l.split()[1] for l in out if l.startswith("= ")]

    def reals(self, out):
        return [tuple(int(x) for x in l.split()[1:]) for l in out if l.startswith("R ")]

    def test_outside_a_session_every_call_is_the_consoles_own(self):
        out = self.run_("session 0", "save ONLINE_SV 0102 0", "stat 0 10", "write 0 ONLINE_SV 0a0b", "read 0 ONLINE_SV",
                        "dir 1 X 1", "delete 0 ONLINE_SV", "setdate")
        self.assertEqual([r[0] for r in self.reals(out)], [3, 4, 5, 7, 6, 10])
        self.assertEqual([r[1] for r in self.reals(out)][:5], [0, 0, 0, 1, 0])
        self.assertEqual(self.answers(out), ["119"] * 5 + ["77"])
        self.assertIn("S 2 0 ", "\n".join(self.run_("session 0", "save ONLINE_SV 0102 0", "write 0 ONLINE_SV 0a0b0c",
                                                    "dump")))

    def test_a_guest_writes_the_ram_copy_only(self):
        out = self.run_("session 1", "own 0", "none", "write 0 ONLINE_SV 112233", "read 0 ONLINE_SV", "dump")
        self.assertEqual(self.reals(out), [])
        self.assertEqual(self.answers(out), ["0", "0"])
        self.assertIn("data 112233", out)
        self.assertTrue(any(l.startswith("S 3 0 ") for l in out))

    def test_the_host_also_writes_its_own_backup_ram_and_answers_as_everyone(self):
        out = self.run_("session 1", "own 1", "none", "write 0 ONLINE_SV 445566", "read 0 ONLINE_SV",
                        "stat 0 0", "dir 0 ONLINE_SV 1", "delete 0 ONLINE_SV", "write 0 ONLINE_SV 77")
        self.assertEqual(self.reals(out), [(WRITE, 0), (WRITE, 0)])      # writes only: the rest is the RAM copy's
        self.assertEqual(self.answers(out), ["0", "0", "0", "1", "0", "0"])

    def test_a_write_past_the_block_is_refused_on_every_console(self):
        out = self.run_("session 1", "own 1", "save ONLINE_SV aa 0", "write 0 ONLINE_SV " + "00" * (MAX + 1), "dump")
        self.assertEqual(self.answers(out), ["4"])
        self.assertEqual(self.reals(out), [])
        self.assertIn("D aa", out)

    def test_only_the_sessions_file_is_found(self):
        out = self.run_("session 1", "save ONLINE_SV 0102 0", "read 0 OTHER_FILE", "dir 0 OTHER_FILE 1",
                        "read 0 ONLINE_SV", "dir 0 ONLINE_SV 0", "dir 0 ONLINE_SV 1")
        self.assertEqual(self.answers(out), ["5", "0", "0", "-1", "1"])
        self.assertTrue(out[-1].startswith("dir 4f4e4c494e455f5356"))
        out = self.run_("session 1", "none", "read 0 ONLINE_SV", "dir 0 ONLINE_SV 1", "delete 0 ONLINE_SV")
        self.assertEqual(self.answers(out), ["5", "0", "5"])               # a host with no save: nothing there
        out = self.run_("session 1", "save ONLINE_SV 0102 0", "delete 0 ONLINE_SV", "read 0 ONLINE_SV",
                        "dir 0 ONLINE_SV 1")
        self.assertEqual(self.answers(out), ["0", "5", "0"])               # deleted: its BupDir no longer counts

    def test_another_device_is_absent(self):
        out = self.run_("session 1", "own 1", "save ONLINE_SV 01 0", "stat 1 0", "read 1 ONLINE_SV",
                        "write 1 ONLINE_SV 02", "dump")
        self.assertEqual(self.answers(out), ["1", "1", "1"])
        self.assertEqual(self.reals(out), [])
        self.assertIn("D 01", out)

    def test_the_date_stamp_is_the_sessions(self):
        out = self.run_("session 1", "save ONLINE_SV 01 1789abcd", "setdate")
        self.assertEqual(self.answers(out), ["1789abcd"])
        self.assertEqual(self.reals(out), [])

    def test_free_space_counts_as_the_bios_does_for_every_length(self):
        for n in (0, 1, 24, 25, 26, 84, 85, 86, 0x200, 0x573, MAX):
            out = self.run_("session 1", ("save ONLINE_SV %s 0" % ("5a" * n)) if n else "none", "stat 0 100")
            tb = [int(x) for x in out[-1].split()[1:]]
            blocks = 1 + -(-(n + 36 - 30) // 60) if n else 0           # a header block, then 60 bytes a block
            free = 0x1FE - blocks
            self.assertEqual(tb, [0x8000, 0x200, 0x40, 58 * free - 30, free, (58 * free - 30 - 100) >> 6], n)


if __name__ == "__main__":
    unittest.main()
