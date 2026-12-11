#!/usr/bin/env python3
"""The hook's four-console rules over lsnet.h (as hook.c configures it) against the helper's own encoders and parser
(helper/sbhelper.py), the hook's source rules, K11's GAME5 fix, and the built disc's layout.

  /usr/bin/python3 -m unittest -v test_k4p        (from patches/keriotosse; needs a host cc)
  KER4_CUE="K10A.cue" KER4_DISC="OUT/online/SBKER4/SBKER4.cue" /usr/bin/python3 -m unittest -v test_k4p    (+ disc)
  /usr/bin/python3 prove_fail.py                   (every mutation must fail its case)

host_test.c is built from ker4_logic.h and patches/common/lsnet.h with the host cc and fed one script; every case's
lines must match. The layout cases read build/ and the discs (skipped without KER4_CUE, the K10a cue, and KER4_DISC,
the disc mkonline.py made from it). The wire itself is patches/common/tests/test_lsnet.py's."""

import importlib.util
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("KER4_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

W = 2
SRC = {"host_test.c": HERE, "ker4_logic.h": HERE, "lsnet.h": REPO / "patches" / "common"}


def h(b):
    return bytes(b).hex()


def up(pad, leave, info=None, lead=True):
    """An expectation: the bytes are one up packet of this pad, LEAD 0x80 exactly when leaving (no LEAD byte before the
    rate), as the helper's LsUpParser reads them."""
    def ok(got):
        if not got or got == "-":
            return False
        p = sb.LsUpParser(W).feed(bytes.fromhex(got))
        if len(p) != 1 or p[0][1] != pad or (info is not None and p[0][2] != info):
            return False
        if not lead:
            return p[0][3] is None
        return p[0][3] is not None and bool(p[0][3] & sb.LS_LEAD_LEAVE) == leave and p[0][3] & sb.LS_LEAD_RESET
    ok.what = "pad %04x leave %d" % (pad, leave)
    return ok


def case_seats():
    out = [("seats %x" % sb.ls_start_seed(n, 2), str(n)) for n in (1, 2, 3, 4)]
    out += [("seats %x" % sb.ls_start_seed(5, 2), "0"), ("seats %x" % sb.ls_start_seed(4, 1), "0"),
            ("seats %x" % (0x12340402), "0"), ("seats 0", "0")]
    return out


def case_local():
    return [("local ff 0 ff 0", "0000"), ("local ff ffff 02 7fff", "8000"), ("local 02 fffe 02 0000", "0000"),
            ("local e0 0000 15 fbff", "0400")]


def case_padmap():
    """Console k's pad is seat k and player k; an absent seat at run 0 and seats past the session have no buttons."""
    A = "%x" % sb.LS_ABSENT[2]
    return [("present 4 0 8000 4000 2000 1000 0", "f"),
            ("buttons f 8000 4000 2000 1000", "8000 4000 2000 1000"),
            ("present 4 0 8000 %s 2000 1000 0" % A, "d"),
            ("present 4 1 8000 4000 2000 1000 d", "d"),          # later runs keep the run-0 mask
            ("buttons d 8000 4000 2000 1000", "8000 0000 2000 1000"),
            ("present 2 0 0400 0800 0 0 0", "3"),
            ("buttons 3 0400 0800 0100 0200", "0400 0800 0000 0000"),
            ("buttons f ffff 0 0 0", "0000 0000 0000 0000"),     # a sync mark is no buttons
            ("buttons f 0 0807 0 0", "0000 0800 0000 0000")]     # bits below L are never a button


def case_steppad():
    """A step's pad: every press since the last step, but never A+B+C+Start unless one field held all four."""
    return [("init 4", "4"), ("step 0800 0700", "0000 0"), ("step 0c00 8300", "8000 0"), ("step 0f08 0", "0008 0"),
            ("step 0400 0300", "0700 0"), ("step 0 0f00", "0f00 1"), ("step 0800 0700", "0f00 1"),
            ("step 0 0", "0000 1")]


def case_leave():
    """lsnet's leave is LEAD 0x80 on a packet whose pad is A+B+C+Start (the helper idles the pad and ends our part of
    the game, or all of it for its host). Through k4_field/k4_step_pad and lsnet's ls_offer, read back with the helper's
    parser: LEAD 0x80 exactly from a field that held all four, never from presses in different fields, a part of the
    four, or a keepalive."""
    rows, out = [sb.ls_row([0] * 4, W)], [("init 4", "4"), ("rx " + h(sb.ls_rate(0, 1)), "ok")]

    def step(acc, pad, sent, leave):
        f = len(rows) - 1
        rows.append(sb.ls_row([sent, 0, 0, 0], W))
        out.append(("rx " + h(sb.ls_down(f, rows[-2], rows[-1], W)), "ok"))
        out.append(("send %x %x" % (acc, pad), up(sent, leave)))

    step(0, 0x0800, 0x0800, False)
    step(0x0C00, 0x0300, 0, False)              # the four over two fields: no leave, the four never go up
    step(0, 0x0708, 0x0708, False)              # three of them
    step(0x0F08, 0, 0x0008, False)
    out += [("field 0 0700", "0700 0"), ("field 0700 0800", "0f00 0")]
    step(0, 0x8F08, 0x8F08, True)               # one field with all four
    step(0, 0, 0, False)                        # LEAD follows the pad: the helper acts on the first
    out.append(("keepalive 30", up(0, False, info=0)))
    out += [("init 2", "2"), ("send 0 0f00", up(0x0F00, False, lead=False))]       # before the rate: no LEAD byte
    return out


def helper_quiet(info):
    """What the helper's LsFeed makes of a keepalive with this info for the run it last had (the hook's run before a
    load went unsent): (go-backs, waits measured, input delay asked)."""
    t = [0.0]
    f = sb.LsFeed(0, 4, 4, clock=lambda: t[0], width=W)
    for r in range(11):
        t[0] = r / 60.0
        f.feed(sb.ls_up(r, 0x0400, sb.LS_VALID, W, v2=True))
    f.sent_at.update((r, r / 60.0) for r in range(16))
    f.sent, f.rtt, f.rtt_t, f.fps = 16, 0.05, t[0], 60.0
    need = f.need
    for k in range(4):
        t[0] = 0.7 + 0.5 * k
        f.feed(sb.ls_up(10, 0, info, W, v2=True))
    t[0] = 2.3
    f.feed(sb.ls_up(12, 0x0400, sb.LS_VALID, W, v2=True))
    return f.naks, f.waits, f.need - need


def keepalive_ok(got):
    """An old run with pad 0 and no leave, which the helper takes as a keepalive only: no go-back, no wait, no delay."""
    if not got or got == "-":
        return False
    p = sb.LsUpParser(W).feed(bytes.fromhex(got))
    return len(p) == 1 and p[0][1] == 0 and not (p[0][3] or 0) & sb.LS_LEAD_LEAVE and helper_quiet(p[0][2]) == (0, 0, 0)


keepalive_ok.what = "a keepalive the helper ignores"


def case_keepalive():
    """The VBL's keepalive after 30 quiet fields (v2): run - 2, pad 0. Its info is 0: with LS_STALL the helper, when that
    run is the last it had, takes it as a wait, goes back and measures the load as a round trip (input delay)."""
    rows, out = [sb.ls_row([0] * 4, W)], [("init 4", "4"), ("rx " + h(sb.ls_span(0, 0)), "ok")]
    for f in range(3):                          # v2: run 0 goes up, runs 1 and 2 (unchanged, bundle in) do not
        rows.append(sb.ls_row([0x0400, 0, 0, 0], W))
        out += [("rx " + h(sb.ls_down(f, rows[-2], rows[-1], W)), "ok"),
                ("send 0 0400", up(0x0400, False, lead=False) if f == 0 else "-")]
    out += [("keepalive 29", "-"), ("keepalive 1", keepalive_ok)]
    assert helper_quiet(0) == (0, 0, 0) and helper_quiet(sb.LS_STALL) != (0, 0, 0)    # the check can fail
    return out


CASES = {"seats": case_seats, "local": case_local, "padmap": case_padmap, "steppad": case_steppad,
         "leave": case_leave, "keepalive": case_keepalive}


def plan():
    """Every case's (name, command, expectation), in order."""
    return [(name, cmd, exp) for name, fn in CASES.items() for cmd, exp in fn()]


def run_host(script, edits=None):
    """Builds host_test.c (with edits: {file: (old, new)}, each old text found once) and feeds it the script; returns
    its output lines, or None when a mutated build failed. The unedited build is -Werror and raises if it fails."""
    tmp = Path(tempfile.mkdtemp(prefix="ker4-host-"))
    try:
        for f, d in SRC.items():
            text = (d / f).read_text().replace("\r\n", "\n")
            if edits and f in edits:
                old, new = edits[f]
                assert text.count(old) == 1, (f, old)
                text = text.replace(old, new)
            (tmp / f).write_text(text)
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
        shutil.rmtree(str(tmp), ignore_errors=True)


def failures(lines, cases):
    """Case names whose lines differ from the expected ones."""
    bad = {}
    lines = lines or []
    for (case, cmd, exp), got in zip(cases, lines + [None] * (len(cases) - len(lines))):
        if not (exp(got) if callable(exp) else got == exp):
            bad.setdefault(case, (cmd[:60], getattr(exp, "what", exp), got))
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


def body(src, head):
    """A function's body in hook.c, from its definition line to the first closing brace in column 0."""
    return src.split(head, 1)[1].split("\n}\n", 1)[0]


def hook_src():
    return (HERE / "hook.c").read_text().replace("\r\n", "\n")


class Source(unittest.TestCase):
    """hook.c's rules that the host build cannot run."""

    def test_config_is_the_host_builds(self):
        """The LS_ knobs host_test.c tests with are hook.c's (less the interrupt mask, which a host build has not)."""
        def knobs(text):
            return sorted(set(re.findall(r"^#define (LS_\w+)(?:[ \t]+([^/\n]*?))?\s*(?:/\*.*)?$", text, re.M)) -
                          {("LS_HOST", ""), ("LS_TX_MASKED", "")})
        host = (HERE / "host_test.c").read_text().replace("\r\n", "\n")
        self.assertEqual(knobs(hook_src()), knobs(host))
        self.assertIn("\n#define LS_TX_MASKED ", hook_src())
        self.assertIn(("LS_KEEPALIVE", ""), knobs(hook_src()))
        self.assertNotIn("LS_KEEPALIVE_INFO", [k for k, _ in knobs(hook_src())])
        self.assertIn(("LS_DROP_RESETS", ""), knobs(hook_src()))

    def test_vbl_leaves_the_uart_to_a_wait(self):
        """lsnet is not reentrant: the VBL does no UART work while the main context is in ls_wait, and the main context
        says so before it unmasks for the wait and until it masks again."""
        vbl, step = body(hook_src(), "u32 ker_vbl_core(void)"), body(hook_src(), "static void ker_step(void)")
        self.assertLess(vbl.index("if (k4_in_wait)\n        return 0;"), vbl.index("ls_rx();"))
        self.assertLess(vbl.index("if (k4_in_wait)"), vbl.index("ls_keepalive();"))
        seq = ["k4_in_wait = 1;", "ls_unmask_irq(sr);", "ls_wait();", "sr = ls_mask_irq();", "k4_in_wait = 0;"]
        at = [step.find(x, step.find("ls_offer();")) for x in seq]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)
        self.assertEqual(step.count("ls_wait();"), 1)

    def test_a_bundle_never_ends_the_step(self):
        """The leave is the helper's (LEAD 0x80): no bundle's pads end the game in the step."""
        step = body(hook_src(), "static void ker_step(void)")
        self.assertEqual([w for w in ("ker_end", "sysres", "quit") if w in step], [])

    def test_the_vbl_and_the_step_judge_each_field(self):
        src = hook_src()
        self.assertEqual(src.count("k4_field(&k4_leave, "), 1)          # ker_vbl_core
        self.assertEqual(src.count("k4_step_pad(&k4_leave, "), 1)       # ker_step


CUE, DISC = os.environ.get("KER4_CUE"), os.environ.get("KER4_DISC")
BUILD = HERE / "build"


@unittest.skipUnless((BUILD / "hook.sym").exists(), "needs build/")
class Shipped(unittest.TestCase):
    def test_no_bench_code(self):
        """build/hook.bin is the shipping build: lsnet's DIAG dump is not in it (a DIAG=1 build is redone clean)."""
        sym = (BUILD / "hook.sym").read_text()
        self.assertNotIn("_ls_dump", sym)
        self.assertNotIn("_ls_put", sym)


def mkker4():
    sys.path.insert(0, str(HERE))
    import mkker4 as mk
    return mk


def k10a_like_keri0(mk):
    """A /KERI/0 with K10a's stub words and tables and its kernel hook words, zeros elsewhere."""
    gsrc, gsize = mk.K10A_COPY[mk.GLUE_ENTRY][1:]
    b = bytearray(gsrc - mk.LOAD + gsize)
    for off, v in mk.K10A_STUB.items():
        mk.put32(b, off, v)
    for i, (a, n) in enumerate(mk.K10A_ZERO):
        mk.put32(b, mk.STUB_ZERO + 8 * i, a)
        mk.put32(b, mk.STUB_ZERO + 8 * i + 4, n)
    for i, row in enumerate(mk.K10A_COPY):
        for j, v in enumerate(row):
            mk.put32(b, mk.STUB_COPY + 12 * i + 4 * j, v)
    kdst, ksrc, _ = mk.K10A_COPY[mk.KERNEL_ENTRY]
    for site, old, _ in mk.HOOKS:
        mk.put32(b, ksrc - mk.LOAD + site - kdst, old)
    return bytes(b)


class Link(unittest.TestCase):
    """mkker4.py takes a hook linked at the glue's copy address, whatever its first symbol (the stub copies the image
    there; the kernel words and the VBL chain address the hook by symbol)."""

    def sym(self, start, first):
        s = {name: 0x060F7000 + 4 * i for i, (_, _, name) in enumerate(mkker4().HOOKS)}
        s.update({"_hook_start": start, "_hook_end": start + 0x100, first: start, "_ker_vbl_isr": start + 0x58})
        return s

    def test_any_first_symbol_at_the_glue_address(self):
        mk = mkker4()
        gdst = mk.K10A_COPY[mk.GLUE_ENTRY][0]
        new = mk.patch_keri0(k10a_like_keri0(mk), b"\x09\x00" * 8, self.sym(gdst, "_ls_vbl_isr"))
        o = mk.K10A_COPY[mk.GLUE_ENTRY][1] - mk.LOAD
        self.assertEqual(new[o:o + 16], b"\x09\x00" * 8)

    def test_another_link_address_refused(self):
        mk = mkker4()
        gdst = mk.K10A_COPY[mk.GLUE_ENTRY][0]
        with self.assertRaises(SystemExit):
            mk.patch_keri0(k10a_like_keri0(mk), b"\x09\x00" * 8, self.sym(gdst + 0x58, "_ker_vbl_isr"))

    @unittest.skipUnless((BUILD / "hook.sym").exists(), "needs build/")
    def test_the_built_hook(self):
        mk = mkker4()
        mk.patch_keri0(k10a_like_keri0(mk), (BUILD / "hook.bin").read_bytes(), mk.symbols(BUILD / "hook.sym"))


@unittest.skipUnless(DISC and (BUILD / "hook.sym").exists(),
                     "needs KER4_DISC (the SBKER4 cue mkonline.py made) and build/")
class Layout(unittest.TestCase):
    """The built disc: /KERI/0 carries the hook where the K10a stub copies its glue, the kernel calls it, the stub
    leaves the mailbox alone, and GAMEINFO names the 4P rules."""

    @classmethod
    def setUpClass(cls):
        cls.mk = mkker4()
        cls.f = cls.mk.read_files(DISC, ["KERI/0", "GAMEINFO/GAMEINFO.BIN"])
        cls.sym = cls.mk.symbols(BUILD / "hook.sym")

    def test_hook_image_and_kernel_words(self):
        k0, mk = self.f["KERI/0"], self.mk
        hook = (BUILD / "hook.bin").read_bytes()
        o = 0x06027298 - mk.LOAD
        self.assertEqual(k0[o:o + len(hook)], hook)
        self.assertEqual(k0[o + len(hook):o + 0x5790], bytes(0x5790 - len(hook)))   # bss ships as zeros
        for site, _, name in mk.HOOKS:
            self.assertEqual(mk.u32(k0, 0x1000 + site - 0x06004000), self.sym[name])

    def test_stub_keeps_the_mailbox_and_names_no_buffer(self):
        k0, mk = self.f["KERI/0"], self.mk
        self.assertEqual(mk.u32(k0, mk.STUB_REBASE), 0)
        for i in range(mk.u32(k0, mk.STUB_ZERO_N)):
            a, n = mk.u32(k0, mk.STUB_ZERO + 8 * i), mk.u32(k0, mk.STUB_ZERO + 8 * i + 4)
            self.assertFalse(a < mk.MAILBOX + 4 and mk.MAILBOX - 4 < a + n,
                             "zero range %08X+%X hits the mailbox" % (a, n))
        for i in range(mk.u32(k0, mk.STUB_COPY_N)):
            d, _, n = (mk.u32(k0, mk.STUB_COPY + 12 * i + 4 * j) for j in range(3))
            self.assertFalse(d < mk.MAILBOX + 4 and mk.MAILBOX - 4 < d + n, "copy %08X+%X hits the mailbox" % (d, n))
        self.assertLessEqual(self.sym["_hook_end"], 0x060FB790)

    def test_title_names_the_4p_rules(self):
        self.assertEqual(self.f["GAMEINFO/GAMEINFO.BIN"][8:8 + 14], b"KERIOTOSSE 4P" + bytes(1))


@unittest.skipUnless(CUE and (BUILD / "hook.sym").exists(), "needs KER4_CUE (the K10a cue) and build/")
class Patcher(unittest.TestCase):
    def test_patches_k10a_and_refuses_anything_else(self):
        mk = mkker4()
        k0 = mk.read_files(CUE, ["KERI/0"])["KERI/0"]
        hook = (BUILD / "hook.bin").read_bytes()
        sym = mk.symbols(BUILD / "hook.sym")
        new = mk.patch_keri0(k0, hook, sym)
        diff = [i for i in range(len(k0)) if k0[i] != new[i]]
        self.assertTrue(all(i in range(0x248, 0x2C0) or i in range(0x1000, 0x1000 + 0x130E8) or
                            i in range(0x1E298, 0x1E298 + 0x5790) for i in diff))
        for off in (mk.STUB_ZERO + 8 * 3 + 4, 0x1000 + 0xA4):          # another zero table; another kernel
            bad = bytearray(k0)
            bad[off] ^= 1
            with self.assertRaises(SystemExit):
                mk.patch_keri0(bytes(bad), hook, sym)


R1_POOLS = {0x0602260C: 0x060225C0, 0x060226D0: 0x06022670}    # GAME5 VBL hook's slRandom pool word -> its sole loader


def game5_table():
    """ker_game5_online's KER_R1_FIX entries: {addr: (orig, value)}."""
    t = (HERE / "ker_patches.h").read_text().split("/* @table ker_game5_online ", 1)[1].split("/* @end */", 1)[0]
    r1 = t.split("#ifdef KER_R1_FIX", 1)[1].split("#endif", 1)[0] if "#ifdef KER_R1_FIX" in t else ""
    out = {}
    for line in r1.splitlines():
        if line.strip().startswith("KP("):
            a, w, o, v = (x.strip() for x in line.split("KP(", 1)[1].split(")", 1)[0].split(","))
            out[int(a, 16)] = (int(w), int(o, 16), v)
    return out


class R1Fix(unittest.TestCase):
    """K11's GAME5 fix: GAME5's per-VBL lightning hook draws a private LCG online, never the lockstep RNG (0x060FFF3C,
    the check word)."""

    def test_game5_table_redirects_both_vbl_draws(self):
        self.assertEqual(game5_table(), {a: (4, 0x06012270, "KV_G5RAND") for a in R1_POOLS})
        self.assertIn("#define KV_G5RAND  ((u32)ker_g5_rand)", (HERE / "ker_patches.h").read_text())

    def test_built_with_the_fix(self):
        mk = (HERE / "Makefile").read_text()
        self.assertEqual(mk.count("-DKER_R1_FIX"), 2, "HOOK_CFLAGS and HOOK_ASFLAGS (ker_asm.o)")

    @unittest.skipUnless((BUILD / "hook.lst").exists(), "needs build/")
    def test_g5_rand_no_call_macl_kept_private_state(self):
        lst = (BUILD / "hook.lst").read_text().split("<_ker_g5_rand>:", 1)[1].split(chr(10) * 2, 1)[0]
        ins = [" ".join(ln.split(chr(9))[2:]).strip() for ln in lst.splitlines() if ln.count(chr(9)) >= 2]
        body_ = ins[:ins.index("rts") + 2]
        ops = [x.split()[0] for x in body_]
        for op in ("jsr", "bsr", "jmp", "braf", "bsrf", "trapa"):
            self.assertNotIn(op, ops)
        self.assertFalse([x for x in body_ if "mach" in x or "gbr" in x], body_)
        self.assertEqual([x for x in body_ if "macl" in x], ["sts macl,r3", "sts macl,r0", "lds r3,macl"])
        self.assertIn("<_ker_g5_seed>", lst)
        self.assertNotIn("60fff3c", lst.lower())
        sym = {ln.split()[2]: int(ln.split()[0], 16) for ln in (BUILD / "hook.sym").read_text().splitlines()
               if len(ln.split()) == 3}
        self.assertEqual(sym["_ker_g5_seed"] & 3, 0)

    @unittest.skipUnless(CUE, "needs KER4_CUE (the K10a cue)")
    def test_orig_on_the_k10a_disc_and_sole_loaders(self):
        g5 = mkker4().read_files(CUE, ["KERI/GAME5.BIN"])["KERI/GAME5.BIN"]
        base = 0x0601D000
        for a in R1_POOLS:
            self.assertEqual(struct.unpack_from(">I", g5, a - base)[0], 0x06012270)
        loads = {a: [] for a in R1_POOLS}
        for o in range(0, len(g5) - 1, 2):
            op = (g5[o] << 8) | g5[o + 1]
            if op >> 12 == 0xD:
                t = ((base + o + 4) & ~3) + (op & 0xFF) * 4
                if t in loads:
                    loads[t].append(base + o)
        self.assertEqual(loads, {a: [ld] for a, ld in R1_POOLS.items()})


if __name__ == "__main__":
    unittest.main()
