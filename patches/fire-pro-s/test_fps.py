#!/usr/bin/env python3
"""The hook's logic (fps_logic.h) and lsnet.h's sender on the host, against the helper's own encoders and parser.

  python3 -m unittest -v test_fps        (from patches/fire-pro-s; needs a host cc)
  python3 prove_fail.py                  (every mutation must fail its case)

host_test.c is built from fps_logic.h and ../common/lsnet.h with the host cc and fed one script; every case's lines
must match. Records are the game's SBL per-get records (11 bytes: kind, size, 9 data bytes; a pad's buttons in data
bytes 0-1, active low), ports two bytes each (type, connectors)."""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("FPS_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

W = 2
SEATS = 6
SRC = ("host_test.c", "fps_logic.h")
LSNET = HERE.parent / "common" / "lsnet.h"
A = sb.LS_ABSENT[2]
Y = sb.LS_SYNC[2]


def h(b):
    return bytes(b).hex()


def rec(pad):
    """A connected digital pad's record, as SBL gives it (buttons active low)."""
    return "0002%02x%02x" % (~pad >> 8 & 0xFF, ~pad & 0xFF) + "00" * 7


EMPTY = "f00f" + "00" * 9
TAP = "1006f000"


def fake(pads, absent=()):
    """What hook_getper hands the game: port 1 a six-player tap, port 2 nothing, six records (seat k = connector k)."""
    return TAP + " " + "".join(EMPTY if i in absent else rec(p) for i, p in enumerate(pads))


def packet(run, pad, leave, info=None):
    def check(got):
        try:
            p = sb.LsUpParser(W).feed(bytes.fromhex(got))
        except ValueError:
            return False
        if len(p) != 1:
            return False
        r, pd, inf, lead = p[0]
        ok = r == run & 0xFF and pd == pad and (inf == info if info is not None else inf & 0xC0 == sb.LS_VALID)
        return ok and lead is not None and bool(lead & sb.LS_LEAD_LEAVE) == leave
    check.text = "run %d pad %04x leave %d info %s" % (run, pad, leave, info)
    return check


def case_seats():
    """A START seed for this disc: 4C53 <1..6 seats> 02; anything else is the stock game."""
    out = [("seats %x" % sb.ls_start_seed(n, 2), str(n)) for n in range(1, 7)]
    out += [("seats %x" % sb.ls_start_seed(7, 2), "0"), ("seats %x" % sb.ls_start_seed(6, 1), "0"),
            ("seats %x" % 0x12340602, "0"), ("seats 0", "0"), ("seats %x" % sb.ls_start_seed(0, 2), "0")]
    return out


def case_local():
    """This console's pad from SBL's real records: the first connected pad on port 1 (direct or on a tap), else port
    2's; active high, the 13 button bits (R L D U St A C B | R X Y Z L)."""
    direct = "f001f001 " + rec(0x0800) + rec(0x0400)
    tap_gap = "1006f001 " + EMPTY + rec(0x8000) + EMPTY * 4 + rec(0x0100)
    only_p2 = "f000f001 " + EMPTY + rec(0x4000)
    nothing = "f000f000 " + EMPTY + EMPTY
    return [("local " + direct, "0800"), ("local " + tap_gap, "8000"), ("local " + only_p2, "4000"),
            ("local " + nothing, "0000"), ("local f001f000 " + rec(0xFFFF), "fff8"),
            ("local f001f000 0016" + "f7ff" + "00" * 7, "0800"),                    # a 3D pad's buttons
            ("local f001f000 00e3" + "0000" + "00" * 7, "0000")]                    # a mouse is no pad


def case_fill():
    """A bundle row into the fake per-get: connector k is seat k's pad; a sync mark is no buttons; seats past the
    session and seats absent at run 0 are empty connectors."""
    return [("fill 6 0 8000 4000 2000 1000 0800 0400", fake([0x8000, 0x4000, 0x2000, 0x1000, 0x0800, 0x0400])),
            ("fill 6 0 %x 0f00 0 0 0 fff8" % Y, fake([0, 0x0F00, 0, 0, 0, 0xFFF8])),
            ("fill 3 0 0100 0200 0400 0 0 0", fake([0x100, 0x200, 0x400, 0, 0, 0], absent=(3, 4, 5))),
            ("fill 6 0 0100 %x 0400 %x 0 0" % (A, A), fake([0x100, 0, 0x400, 0, 0, 0], absent=(1, 3))),
            ("fill 6 5 0100 0200 0400 0 0 0", fake([0x100, 0x200, 0x400, 0, 0, 0], absent=(1, 3))),   # keeps run 0's
            ("fill 1 0 0800 0 0 0 0 0", fake([0x800, 0, 0, 0, 0, 0], absent=(1, 2, 3, 4, 5)))]


def case_bundle():
    """Through lsnet.h: the helper's bundles, parsed, then the fake per-get: seat k's pad lands in connector k on the
    run it was sent for."""
    rows = [[0x8000, 0x4000, 0x2000, 0x1000, 0x0800, 0x0400], [0x0800, 0, 0, 0, 0, 0x0F00],
            [0x0800, 0x0100, 0, 0, 0, 0x0F00]]
    out = [("lsinit 6", "ok"), ("rx " + h(sb.ls_pad_reset(sb.ls_rate(0, 1))), "ok")]
    prev = bytes(SEATS * W)
    for run, r in enumerate(rows):
        cur = sb.ls_row(r, W)
        out += [("rx " + h(sb.ls_down(run, prev, cur, W)), "ok"), ("play", fake(r)), ("next", "ok")]
        prev = cur
    return out


def case_leave():
    """R11's leave through lsnet.h's sender, read by the helper's LsUpParser: LEAD 0x80 exactly when this console's
    pad holds Start, A, C and B (the game's own A+B+C+Start restart is off in a session: hook.c's patch)."""
    out = [("lsinit 6", "ok"), ("rx " + h(sb.ls_pad_reset(sb.ls_rate(0, 1))), "ok")]
    pads = [0x0F00, 0x0E00, 0x0700, 0x0B00, 0x0D00, 0x0F08, 0x8F00, 0x0800, 0, 0xFFF8, 0x0F00]
    for run, p in enumerate(pads):
        out += [("step %04x" % p, packet(run, p, p & 0x0F00 == 0x0F00)), ("next", "ok")]
    return out


def case_seed():
    """The session seed sets the game's random state: the frame counter 0x0605E538, the reseed word 0x060CB1F8 and
    the C library's rand state 0x06056250, the same on every console from one seed."""
    return [("seed 12345678", "00001234 12345678 12345678"), ("seed 0", "00000000 00000000 00000000"),
            ("seed deadbeef", "0000dead deadbeef deadbeef")]


CASES = {"seats": case_seats, "local": case_local, "fill": case_fill, "bundle": case_bundle, "leave": case_leave,
         "seed": case_seed}


def body(src, head):
    return src.split(head, 1)[1].split("\n}\n", 1)[0]


# hook.c's own rules, read from its source (name, what must hold); prove_fail breaks each.
SOURCE_RULES = {
    "stock_path": lambda s: "    if (!S.armed)\n        return ret;\n    in_step = 1;" in
                            body(s, "int hook_getper(unsigned char **recs, unsigned char **ports)"),
    "arms_first": lambda s: "int ret = SBL_GETPER(recs, ports);\n\n    if (S.seats && !S.armed)" in
                            body(s, "int hook_getper(unsigned char **recs, unsigned char **ports)"),
    "fake_out": lambda s: "*recs = G.recs;\n    *ports = G.ports;" in
                          body(s, "int hook_getper(unsigned char **recs, unsigned char **ports)"),
    "step_waits_masked": lambda s: "sr = ls_mask_irq();\n    ls_next();\n    ls_unmask_irq(sr);" in
                                   body(s, "int hook_getper(unsigned char **recs, unsigned char **ports)"),
    "restart_off": lambda s: "W16(ABCS_TST) = 0x0018;" in body(s, "static void arm(void)"),
    "bup_online": lambda s: "if (S.seats) {\n        L(BUP_DEVICE) = BUP_NONE;\n        return;\n    }" in
                            body(s, "void hook_bup_boot(void)"),
    "seeded": lambda s: all(w in body(s, "static void arm(void)") for w in
                            ("L(FRAMES) =", "L(RESEED) =", "L(RAND) =")),
    "lsnet_knobs": lambda s: all("#define %s\n" % k in s for k in ("LS_KEEPALIVE", "LS_DROP_RESETS", "LS_TX_MASKED"))
                             and "#define LS_SEATS 6\n" in s and "#define LS_PADW  2\n" in s
                             and "LS_NO_GUARD" not in s and "#include \"lsnet.h\"" in s,
    "vbl_skips_step": lambda s: "if (!S.armed || in_step)\n        return;" in body(s, "void ls_vbl_core(void)"),
}


def source_failures(src):
    return sorted(n for n, rule in SOURCE_RULES.items() if not rule(src.replace("\r\n", "\n")))


class Source(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(source_failures((HERE / "hook.c").read_text()), [])


def plan():
    return [(name, cmd, exp) for name, fn in CASES.items() for cmd, exp in fn()]


def cc():
    return shutil.which("cc") or shutil.which("gcc")


def run_host(script, edits=None):
    """Builds host_test.c (with edits: {file: (old, new)}) and feeds it the script; its output lines, or None when a
    mutated build failed. The unedited build is -Werror and raises if it fails."""
    tmp = Path(tempfile.mkdtemp(prefix="fps-host-"))
    try:
        for f in SRC:
            text = (HERE / f).read_text().replace("\r\n", "\n")
            if edits and f in edits:
                old, new = edits[f]
                assert text.count(old) == 1, (f, old)
                text = text.replace(old, new)
            (tmp / f).write_text(text)
        shutil.copy(str(LSNET), str(tmp / "lsnet.h"))
        flags = ["-w"] if edits else ["-Wall", "-Wextra", "-Werror"]
        r = subprocess.run([cc(), "-std=c99", "-O1"] + flags + ["-o", str(tmp / "t"), str(tmp / "host_test.c")],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        if r.returncode:
            if not edits:
                raise AssertionError("host_test.c does not build with -Werror:\n" + r.stdout)
            return None
        return subprocess.run([str(tmp / "t")], input=script, stdout=subprocess.PIPE, universal_newlines=True,
                              check=True).stdout.splitlines()
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def failures(lines, cases):
    bad = {}
    lines = lines or []
    for (case, cmd, exp), got in zip(cases, lines + [None] * (len(cases) - len(lines))):
        ok = exp(got) if callable(exp) and got is not None else got == exp
        if not ok:
            bad.setdefault(case, (cmd[:60], getattr(exp, "text", exp), got))
    return bad


@unittest.skipUnless(cc(), "no host cc")
class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = plan()
        cls.bad = failures(run_host("".join(cmd + "\n" for _, cmd, _ in cls.plan)), cls.plan)

    def check(self, name):
        self.assertNotIn(name, self.bad, self.bad.get(name))


for _name in CASES:
    setattr(Logic, "test_" + _name, lambda self, n=_name: self.check(n))


BUILD = HERE / "build"


@unittest.skipUnless((BUILD / "hook.sym").exists(), "needs build/ (build.sh)")
class Built(unittest.TestCase):
    """build/hook.bin: in the IP tail below the mailbox, bss in the unused match monitor, the entries mkfps.py needs."""

    def test_sizes_and_entries(self):
        sym = {}
        for line in (BUILD / "hook.sym").read_text().splitlines():
            w = line.split()
            if len(w) == 3:
                sym[w[2]] = int(w[0], 16)
        for n in ("_hook_boot", "_hook_getper", "_hook_bup_boot"):
            self.assertIn(n, sym)
        self.assertEqual(sym["_hook_start"], 0x06002E40)
        self.assertLessEqual(sym["_hook_end"], 0x06003FF8)
        self.assertGreaterEqual(sym["_bss_start"], 0x06016398)
        self.assertLessEqual(sym["_bss_end"], 0x06016E80)
        self.assertEqual(len((BUILD / "hook.bin").read_bytes()), sym["_hook_end"] - sym["_hook_start"])


if __name__ == "__main__":
    unittest.main()
