#!/usr/bin/env python3
"""Every dial of the helper resets the modem first, as the link test's redial did: nlc.c's AT until OK then ATZ, and each
7926 dial opening the modem, resetting it, then dialling. /usr/bin/python3 -m unittest -v test_dial"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))

# (file, function): every place that dials SB_HELPER_CODE
DIALS = (("main.c", "helper_dial"), ("lobby/main.c", "connect"), ("linktest/main.c", "dial"))


def read(path):
    with open(os.path.join(REPO, path)) as f:
        return f.read()


def body(path, name):
    src = read(path)
    m = re.search(r"^static \w+ %s\(void\)\n\{\n(.*?)^\}\n" % name, src, re.M | re.S)
    if not m:
        raise AssertionError("%s: no function %s" % (path, name))
    return m.group(1)


class Sequence(unittest.TestCase):
    def test_each_helper_dial_opens_resets_then_dials(self):
        for path, name in DIALS:
            b = body(path, name)
            self.assertIn("SB_HELPER_CODE", b, "%s %s" % (path, name))
            at = [b.find(s) for s in ("saturn_io_open()", "nlc_modem_reset(", "saturn_io_connect()")]
            self.assertTrue(-1 < at[0] < at[1] < at[2], "%s %s: open %d, reset %d, connect %d" % (path, name, *at))

    def test_no_other_dial_of_the_helper(self):
        """A new 7926 dial must be added to DIALS (and so reset the modem)."""
        for path in ("main.c", "lobby/main.c", "linktest/main.c"):
            src = read(path)
            funcs = re.findall(r"^static \w+ (\w+)\(void\)\n\{\n(.*?)^\}\n", src, re.M | re.S)
            dialing = sorted(n for n, b in funcs if "saturn_io_connect()" in b and "SB_HELPER_CODE" in b)
            self.assertEqual(dialing, sorted(n for p, n in DIALS if p == path), path)


class CReset(unittest.TestCase):
    """nlc_modem_reset on the host against a scripted modem."""

    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = os.path.join(cls.tmp.name, "cnlc")
        nlc = os.environ.get("NLC_UNDER_TEST") or os.path.join(REPO, "nlc.c")     # prove_fail.py
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Werror", "-I", os.path.join(HERE, "stub"), "-I", REPO,
                               "-o", cls.exe, os.path.join(HERE, "cnlc_main.c"), nlc])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_mode(self, mode):
        return subprocess.run([self.exe, "reset", mode], stdout=subprocess.PIPE, check=True).stdout.decode().split("\n")

    def test_at_then_atz(self):
        self.assertEqual(self.run_mode("ok")[:3], ["AT", "ATZ", "atz 1 at_ok 1 s 0"])

    def test_an_echoing_modem_still_answers_ok(self):
        self.assertEqual(self.run_mode("echo")[:3], ["AT", "ATZ", "atz 1 at_ok 1 s 0"])

    def test_at_is_sent_again_until_ok(self):
        """A NetLink just after a hang-up can miss an AT: the reset waits for its OK, not for one reply window."""
        self.assertEqual(self.run_mode("late-at")[:5], ["AT", "AT", "AT", "ATZ", "atz 1 at_ok 1 s 5"])

    def test_atz_goes_out_when_at_is_never_answered(self):
        """Bounded: a modem that never answers AT still gets ATZ and the dial, about 12 s later."""
        out = self.run_mode("silent-at")
        n = out.index("ATZ")
        self.assertEqual(out[:n], ["AT"] * n)
        self.assertEqual(n, 5)
        self.assertEqual(out[n + 1], "atz 1 at_ok 0 s 12")

    def text(self, mode, cmd, cap):
        return subprocess.run([self.exe, "text", mode, cmd, str(cap)], stdout=subprocess.PIPE,
                              check=True).stdout.decode().split("\n")

    def test_the_whole_response_is_kept_for_lab_mode(self):
        """nlc_cmd_text (a DIAL step's L7): every line the modem sent, *NL lines too; info as nlc_cmd gives it."""
        out = self.text("stats", "AT&V1", 256)
        self.assertEqual(out[0], "AT&V1")
        self.assertEqual(out[1], "1 info 14400 LAPM")
        self.assertEqual(out[2:6], ["TX 1234 RX 5678", "*NL1: 14400 LAPM", "RETRAINS 2", "OK"])

    def test_the_kept_text_is_cut_to_its_buffer(self):
        out = self.text("stats", "AT&V1", 12)
        self.assertEqual(out[1:3], ["1 info 14400 LAPM", "TX 1234 RX"])


if __name__ == "__main__":
    unittest.main()
