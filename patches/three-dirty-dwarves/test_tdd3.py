#!/usr/bin/env python3
"""The hook's logic against the helper's own encoders and parser (helper/sbhelper.py), and the built disc's layout.

  /usr/bin/python3 -m unittest -v test_tdd3       (from patches/three-dirty-dwarves; needs a host cc)
  TDD3_CUE="VAL12.cue" TDD3_DISC="OUT/online/SBTDD3/SBTDD3.cue" /usr/bin/python3 -m unittest -v test_tdd3   (+ disc)
  /usr/bin/python3 prove_fail.py                   (every mutation must fail its case)

host_test.c is built from tdd3_logic.h, tdd_logic.h and ../common/lsnet.h with the host cc and fed one script; every
case's lines must match. The wire itself is patches/common/tests/test_lsnet.py's."""

import importlib.util
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("TDD3_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

W = 2
SRC = ("host_test.c", "tdd3_logic.h", "tdd_logic.h")
LSNET = HERE.parent / "common" / "lsnet.h"

# game bit i -> wire bit (R L D U St A C B | R X Y Z L 0 0 0): Down Up Left Right B A C Start Z Y X R L
WIRE = (0x2000, 0x1000, 0x4000, 0x8000, 0x0100, 0x0400, 0x0200, 0x0800, 0x0010, 0x0020, 0x0040, 0x0080, 0x0008)
GLEAVE = 0x00F0     # game B A C Start


def h(b):
    return bytes(b).hex()


def to_wire(g):
    return sum(w for i, w in enumerate(WIRE) if g >> i & 1)


def up_pad(acc, local, fields, together):
    """A step's pad: presses since the step before and the pad now (only the pad now after 8 fields without a step);
    B A C Start all four exactly when one parse since the step before held them together."""
    g = (acc if fields <= 8 else 0) | local
    if together:
        g |= GLEAVE
    elif g & GLEAVE == GLEAVE:
        g = (g & ~GLEAVE) | (local & GLEAVE)
    return to_wire(g)


def packet(run, pad, leave, info=None, v3=True):
    """What one line of host packets must decode to with the helper's LsUpParser: one packet of that run and pad; v3:
    LEAD with LS_LEAD_LEAVE exactly when leave; info: that byte, else a step's (LS_VALID, the hash or an aux)."""
    def check(got):
        try:
            p = sb.LsUpParser(W).feed(bytes.fromhex(got))
        except ValueError:
            return False
        if len(p) != 1:
            return False
        r, pd, inf, lead = p[0]
        ok = r == run & 0xFF and pd == pad and (inf == info if info is not None else inf & 0xC0 == sb.LS_VALID)
        if not v3:
            return ok and lead is None
        return ok and lead is not None and bool(lead & sb.LS_LEAD_LEAVE) == leave
    check.text = "run %d pad %04x leave %d info %s" % (run, pad, leave, info)
    return check


def case_seats():
    """A START seed for this disc: 4C53 <1..3 seats> 02 (the game has three pads)."""
    out = [("seats %x" % sb.ls_start_seed(n, 2), str(n)) for n in (1, 2, 3)]
    out += [("seats %x" % sb.ls_start_seed(4, 2), "0"), ("seats %x" % sb.ls_start_seed(3, 1), "0"),
            ("seats %x" % 0x12340302, "0"), ("seats 0", "0"), ("seats %x" % sb.ls_start_seed(0, 2), "0")]
    return out


def case_wire():
    """The game's pad word and the wire's two bytes: one to one over all 8192 words, never the helper's marks."""
    return [("roundtrip", "bad 0 dup 0"), ("towire 00f0", "0f00"), ("towire 0001", "2000"), ("towire 0002", "1000"),
            ("towire 0004", "4000"), ("towire 0008", "8000"), ("towire 0080", "0800"), ("towire 1000", "0008"),
            ("towire 1fff", "fff8"), ("fromwire 0f00", "00f0"), ("fromwire fff8", "1fff"), ("fromwire 0007", "0000"),
            ("towire e000", "0000"), ("marks", "%04x %04x" % (sb.LS_SYNC[2], sb.LS_ABSENT[2]))]


def case_local():
    """This console's pad: Saturn port 1's, else port 2's, game format, 13 bits."""
    return [("local 1 0080 1 0020", "0080"), ("local 0 0080 1 0020", "0020"), ("local 0 0 0 0", "0000"),
            ("local 1 ffff 0 0", "1fff"), ("local 1 0 1 0020", "0000")]


def case_padmap():
    """Console k's pad is seat k and player k; an absent seat at run 0 and seats past the session have no buttons."""
    A = "%x" % sb.LS_ABSENT[2]
    return [("present 3 0 2000 0800 0f00 0 0", "7"),
            ("buttons 7 2000 0800 0f00 0", "0001 0080 00f0"),
            ("present 3 0 2000 %s 0f00 0 0" % A, "5"),
            ("present 3 1 2000 0800 0f00 0 5", "5"),                 # later runs keep the run-0 mask
            ("buttons 5 2000 0800 0f00 0", "0001 0000 00f0"),
            ("present 2 0 0400 0800 0 0 0", "3"),
            ("buttons 3 0400 0800 0100 0", "0020 0080 0000"),
            ("buttons 7 ffff 0 0 0", "0000 0000 0000"),              # a sync mark is no buttons
            ("buttons 7 0 %s 0 0" % A, "0000 0000 0000")]


def case_apply():
    """A bundle into the game's pad block through tl_pad_write: compaction, edges, src, the count flag."""
    return [("treset", "ok"),
            ("apply 7 2000 0800 0f00 0", "chg 1 count 3 any 1 held 0001 0080 00f0 edge 0001 0080 00f0 src 01 11 12"),
            ("apply 7 2000 0800 0f00 0", "chg 0 count 3 any 1 held 0001 0080 00f0 edge 0000 0000 0000 src 01 11 12"),
            ("apply 5 0 0800 0400 0", "chg 1 count 2 any 1 held 0000 0020 0000 edge 0000 0000 0000 src 01 12 00"),
            ("apply 3 0 0 0 0", "chg 1 count 2 any 1 held 0000 0000 0000 edge 0000 0000 0000 src 01 11 00")]


def case_clock():
    """The masked-field clock over the FRC (1000 ticks a field here): whole fields while masked (m), across the wrap,
    nothing unmasked, a restart at each load (r) and after an unmasked poll."""
    return [("clk 1000 0m 3e8m 7d0m bb8m", "3"),
            ("clk 1000 0m 1f4m 3e8m 5dcm", "1"),
            ("clk 1000 0m 2bcm 578m 834m bb8m", "3"),
            ("clk 1000 0 3e8 7d0 bb8", "0"),
            ("clk 1000 ff00m 2e8m 6d0m", "2"),
            ("clk 1000 0m 3e8m 9000 9100m 94e8m", "2"),
            ("clk 1000 0m 3e8m 8000rm 83e8m", "2"),
            ("clk 0 0m 3e8m 7d0m", "0")]


def case_uppad():
    """A step's pad (uppad acc local fields together): presses since the last step within 8 fields; St A C B only
    when one parse held them together (presses at different moments never make the leave)."""
    return [("uppad 0020 0000 1 0", "0400"), ("uppad 0020 0080 8 0", "0c00"), ("uppad 0070 0080 9 0", "0800"),
            ("uppad 0070 0080 600 0", "0800"), ("uppad 0000 0001 900 0", "2000"), ("uppad 0001 0080 9 0", "0800"),
            ("uppad 00f0 0000 1 0", "0000"), ("uppad 0071 0080 1 0", "2800"), ("uppad 00f0 00e0 1 0", "0e00"),
            ("uppad 00f0 0000 1 1", "0f00"), ("uppad 0000 0000 900 1", "0f00"), ("uppad 00f1 00f0 2 1", "2f00")]


def case_leave():
    """R11's leave through lsnet.h's sender, read by the helper's LsUpParser: LEAD 0x80 exactly when a parse of this
    console's pad since the last step (or its last parse, when none came since) held Start, A, C and B together; never
    on a keepalive (an old run, info 0, pad 0) or before the rate (A5: no LEAD); ls_wait's STALL resend carries the
    run's pad and its LEAD."""
    out = [("lsinit", "ok"), ("parse 00f0", "ok"), ("step 1", packet(0, 0x0F00, False, v3=False)), ("next", "ok"),
           ("lsinit", "ok"), ("rx " + h(sb.ls_pad_reset(sb.ls_rate(0, 1))), "ok")]
    run, local = 0, 0
    for g in range(0x2000):                                  # every game word, held in one parse
        out += [("parse %04x" % g, "ok"), ("step 1", packet(run, to_wire(g), g & GLEAVE == GLEAVE)), ("next", "ok")]
        run, local = run + 1, g
    rnd = random.Random(11)
    keys = [0x80, 0x40, 0x20, 0x10, 0x01, 0x08, 0x100, 0xF0, 0x70, 0xB0, 0xD0, 0xE0, 0]
    for k in range(1500):
        acc = together = 0
        for _ in range(rnd.choice((0, 1, 1, 2, 3, 4))):
            local = 0
            for _ in range(rnd.choice((1, 1, 2, 3))):
                local |= rnd.choice(keys)
            acc |= local
            together |= local & GLEAVE == GLEAVE
            out.append(("parse %04x" % local, "ok"))
        fields = rnd.choice((1, 1, 2, 8, 9, 40))
        pad = up_pad(acc, local, fields, together)
        leave = bool(together) or local & GLEAVE == GLEAVE     # the last parse (no parse since the step) still holds
        out.append(("step %d" % fields, packet(run, pad, leave)))
        if k % 7 == 0:
            out.append(("stall", packet(run, pad, leave, info=sb.LS_STALL)))
        if k % 11 == 0:
            out.append(("ka", packet(run - 2, 0, False, info=0)))
        out.append(("next", "ok"))
        run += 1
    return out


CASES = {"seats": case_seats, "wire": case_wire, "local": case_local, "padmap": case_padmap, "apply": case_apply,
         "clock": case_clock, "uppad": case_uppad, "leave": case_leave}


def body(src, head):
    return src.split(head, 1)[1].split("\n}\n", 1)[0]


# hook.c's own rules, read from its source (name, what must hold); prove_fail breaks each.
SOURCE_RULES = {
    "step_never_ends": lambda s: not any(w in body(s, "static void __attribute__((noinline)) ls_step(void)")
                                         for w in ("t_end", "sysres", "quit")),
    "step_pad": lambda s: "S.local = t3_up_pad(t_acc, t_local, t_fields - t_step_field, t_together);" in
                          body(s, "static void __attribute__((noinline)) ls_step(void)"),
    "parse_judges_each": lambda s: "if (t_active && t3_leave_parse(p))\n        t_together = 1;" in
                                   body(s, "u32 tdd_parse_c(void)"),
    "parse_no_lsnet": lambda s: not any(w in body(s, "u32 tdd_parse_c(void)") for w in ("S.", "ls_")),
    "wait_flag": lambda s: "t_in_wait = 1;\n        ls_wait();\n        t_in_wait = 0;" in
                           body(s, "static void __attribute__((noinline)) ls_step(void)"),
    "vbl_skips_wait": lambda s: 0 <= body(s, "static void vbl_core(void)").find(
        "if (!t_active || t_in_wait)\n        return;") < body(s, "static void vbl_core(void)").find("ls_rx();"),
    "load_stall": lambda s: "u32 sr = ls_mask_irq();\n        S.run -= 2;\n        ls_send(0, LS_STALL);\n"
                            "        S.run += 2;\n        ls_unmask_irq(sr);" in body(s, "static void load_note(void)"),
    "lsnet_knobs": lambda s: all("#define %s\n" % k in s for k in ("LS_KEEPALIVE", "LS_DROP_RESETS", "LS_TX_MASKED"))
                             and "LS_KEEPALIVE_INFO" not in s and "#include \"lsnet.h\"" in s,
    "hash_fold": lambda s: "u32 v = t_hash;\n\n    v ^= v >> 16;\n    v ^= v >> 8;\n    return v;" in
                           body(s, "static unsigned long ls_hash(void)"),
    "hash_staged": lambda s: "t_hash = check_word();\n    ls_poll();\n    ls_offer();" in
                             body(s, "static void __attribute__((noinline)) ls_step(void)"),
}


def source_failures(src):
    return sorted(n for n, rule in SOURCE_RULES.items() if not rule(src.replace("\r\n", "\n")))


class Source(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(source_failures((HERE / "hook.c").read_text()), [])

    def test_a_rule_can_fail(self):
        src = (HERE / "hook.c").read_text().replace("\r\n", "\n")
        bad = src.replace("    S.run++;\n    ls_unmask_irq(sr);\n    if (t_cnt_owned)",
                          "    S.run++;\n    ls_unmask_irq(sr);\n    if (t3_quit(row, t_present))\n        t_end();\n"
                          "    if (t_cnt_owned)", 1)
        self.assertNotEqual(bad, src)
        self.assertEqual(source_failures(bad), ["step_never_ends"])


def plan():
    """Every case's (name, command, expectation), in order."""
    return [(name, cmd, exp) for name, fn in CASES.items() for cmd, exp in fn()]


def run_host(script, edits=None):
    """Builds host_test.c (with edits: {file: (old, new)}, each old text found once) and feeds it the script; returns
    its output lines, or None when a mutated build failed. The unedited build is -Werror and raises if it fails."""
    tmp = Path(tempfile.mkdtemp(prefix="tdd3-host-"))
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
        cc = subprocess.run([shutil.which("cc"), "-std=c99", "-O1"] + flags +
                            ["-o", str(tmp / "t"), str(tmp / "host_test.c")], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, universal_newlines=True)
        if cc.returncode:
            if not edits:
                raise AssertionError("host_test.c does not build with -Werror:\n" + cc.stdout)
            return None
        return subprocess.run([str(tmp / "t")], input=script, stdout=subprocess.PIPE, universal_newlines=True,
                              check=True).stdout.splitlines()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def failures(lines, cases):
    """Case names whose lines differ from the expected ones (an expectation is a line or a check of the line)."""
    bad = {}
    lines = lines or []
    for (case, cmd, exp), got in zip(cases, lines + [None] * (len(cases) - len(lines))):
        ok = exp(got) if callable(exp) and got is not None else got == exp
        if not ok:
            bad.setdefault(case, (cmd[:60], getattr(exp, "text", exp), got))
    return bad


@unittest.skipUnless(shutil.which("cc"), "no host cc")
class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = plan()
        cls.bad = failures(run_host("".join(cmd + "\n" for _, cmd, _ in cls.plan)), cls.plan)

    def check(self, name):
        self.assertNotIn(name, self.bad, self.bad.get(name))


for _name in CASES:
    setattr(Logic, "test_" + _name, lambda self, n=_name: self.check(n))


CUE, DISC = os.environ.get("TDD3_CUE"), os.environ.get("TDD3_DISC")
BUILD = HERE / "build"


def site_files():
    sys.path.insert(0, str(HERE))
    import mk3dd
    return mk3dd, sorted({e[0] for e in mk3dd.SITES})


@unittest.skipUnless(DISC and (BUILD / "hook.sym").exists(),
                     "needs TDD3_DISC (the SBTDD3 cue mkonline.py made) and build/")
class Layout(unittest.TestCase):
    """The built disc: every val12 site holds this hook's entry, val12's carve or the original word; /RALLY/0 carries
    the hook where the stub copies it, the stub leaves the mailbox alone and zeroes past the hook; the title."""

    @classmethod
    def setUpClass(cls):
        cls.mk, names = site_files()
        cls.f = cls.mk.read_files(DISC, ["RALLY/" + n for n in names] + ["GAMEINFO/GAMEINFO.BIN"])
        cls.sym = cls.mk.symbols(BUILD / "hook.sym")

    def test_every_site(self):
        mk = self.mk
        for e in mk.SITES:
            b = self.f["RALLY/" + e[0]]
            self.assertEqual(mk.u32(b, mk.site_off(e[0], e[1])), mk.new_word(e, self.sym), "%s %08X" % e[:2])

    def test_hook_image_and_stub(self):
        mk, b = self.mk, self.f["RALLY/0"]
        hook = (BUILD / "hook.bin").read_bytes()
        o = 0x06061FC8 - mk.LOAD
        self.assertEqual(b[o:o + len(hook)], hook)
        self.assertEqual(b[o + len(hook):o + mk.HOOK_SPAN], bytes(mk.HOOK_SPAN - len(hook)))   # bss ships as zeros
        self.assertLessEqual(self.sym["_hook_end"], mk.HOOK_BASE + mk.HOOK_SPAN)
        self.assertEqual(mk.u32(b, mk.REBASE), 0)
        self.assertEqual(mk.u32(b, mk.HDR_DEST), 0x060FC000)
        zero = [(mk.u32(b, mk.ZERO + 8 * i), mk.u32(b, mk.ZERO + 8 * i + 4)) for i in range(mk.u32(b, mk.ZERO_N))]
        copy = [tuple(mk.u32(b, mk.COPY + 12 * i + 4 * j) for j in range(3)) for i in range(mk.u32(b, mk.COPY_N))]
        self.assertEqual((zero, copy), (mk.NEW_ZERO, mk.NEW_COPY))
        for a, n in zero:
            self.assertFalse(a < mk.MAILBOX + 4 and mk.MAILBOX - 4 < a + n, "zero %08X+%X hits the mailbox" % (a, n))
            self.assertFalse(n and a < mk.HOOK_BASE + mk.HOOK_SPAN and mk.HOOK_BASE < a + n,
                             "zero %08X+%X hits the hook" % (a, n))
        for d, _, n in copy:
            self.assertFalse(d < mk.MAILBOX + 4 and mk.MAILBOX - 4 < d + n, "copy %08X+%X hits the mailbox" % (d, n))

    def test_title_names_the_3p_rules(self):
        self.assertEqual(self.f["GAMEINFO/GAMEINFO.BIN"][8:8 + 23], b"THREE DIRTY DWARVES 3P" + bytes(1))


def debug_symbols(sym):
    """The bench build's symbols (DIAG: hook.c's and lsnet.h's) found in a hook.sym's names."""
    return sorted(n for n in sym if n.startswith(("_t_dbg", "_dbg_", "_t_ld_log", "_t_ld_run", "_t_ld_n", "_t_ldx",
                                                  "_ls_dump", "_ls_put")))


@unittest.skipUnless((BUILD / "hook.sym").exists(), "needs build/ (build.sh)")
class ReleaseHasNoDebug(unittest.TestCase):
    """build/hook.bin (what mkonline.py puts on a disc) carries none of the bench build (DIAG=1 builds into build/
    too: make clean all again before a disc)."""

    def test_release(self):
        names = [p[2] for p in (line.split() for line in (BUILD / "hook.sym").read_text().splitlines()) if len(p) == 3]
        self.assertIn("_tdd_frame", names)
        self.assertEqual(debug_symbols(names), [])

    def test_the_check_sees_a_bench_build(self):
        self.assertEqual(debug_symbols({"_t_dbg_op": 1, "_ls_dump": 2, "_tdd_frame": 3}), ["_ls_dump", "_t_dbg_op"])


@unittest.skipUnless(CUE and (BUILD / "hook.sym").exists(), "needs TDD3_CUE (the val12 cue) and build/")
class Patcher(unittest.TestCase):
    def test_patches_val12_and_refuses_anything_else(self):
        mk, names = site_files()
        files = {k.split("/", 1)[1]: v for k, v in mk.read_files(CUE, ["RALLY/" + n for n in names]).items()}
        hook = (BUILD / "hook.bin").read_bytes()
        sym = mk.symbols(BUILD / "hook.sym")
        new = mk.patch_files(files, hook, sym)
        sites = {(e[0], mk.site_off(e[0], e[1]) & ~3) for e in mk.SITES}
        for n in names:
            for i in range(len(files[n])):
                if files[n][i] != new[n][i]:
                    ok = (n, i & ~3) in sites or (n == "0" and (0x31C <= i < 0x3A0 or
                                                                0x58FC8 <= i < 0x58FC8 + mk.HOOK_SPAN))
                    self.assertTrue(ok, "%s +%X changed" % (n, i))
        for f, off in (("0", mk.ZERO + 8 * 4 + 4), ("0", mk.site_off("0", 0x0602E8F4)),
                       ("LOGO/LOGO.OVL", mk.site_off("LOGO/LOGO.OVL", 0x060601D4))):
            bad = dict(files)
            b = bytearray(bad[f])
            b[off + 3] ^= 1
            bad[f] = bytes(b)
            with self.assertRaises(SystemExit):
                mk.patch_files(bad, hook, sym)


if __name__ == "__main__":
    unittest.main()
