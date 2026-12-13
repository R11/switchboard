#!/usr/bin/env python3
"""The hook's logic against the helper's own encoders and parser (helper/sbhelper.py), mk3dd.py, and the built disc
against the retail one.

  /usr/bin/python3 -m unittest -v test_tdd3       (from patches/three-dirty-dwarves; needs a host cc)
  TDD3_CUE="Three Dirty Dwarves (USA) (RE).cue" TDD3_DISC="OUT/online/SBTDD3/SBTDD3.cue"       /usr/bin/python3 -m unittest -v test_tdd3   (+ the retail and built discs)
  /usr/bin/python3 prove_fail.py                   (every mutation must fail its case)

host_test.c is built from tdd3_logic.h, tdd_logic.h and ../common/lsnet.h with the host cc and fed one script; every
case's lines must match. The wire itself is patches/common/tests/test_lsnet.py's."""

import hashlib
import importlib.util
import os
import random
import shutil
import struct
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


AETHER_KEEP = ((0x06000034, 0x06000080), (0x0600026C, 0x06000270), (0x060003C0, 0x06000400),
               (0x06002800, 0x06002D48))     # Aether's guard home, SYS_EXECDMP cell, guard, in-game-reset stub
SAVE_KEEP = (0x060FC000, 0x060FC040)          # the session's save (hook.c LS_SAVE_AT, 8 + 36 + LS_SAVE_MAX bytes)
MAILBOX_KEEP = (0x060FC0F0, 0x060FC100)       # the session seed 0x060FC0F8, START's seed 0x060FC0FC
BOOT_END = 0x0604B708                         # 0BOOT.DAT (243,464 bytes) at 0x06010000; the hook image after it


def boot_ok(image_end, sp):
    """hook_boot's zero pass: everything val12's stub zeroed and the image's transit, never 0BOOT, the hook, the save,
    the mailbox, anything below 0x06004000 (the IP, Aether's guard and stub) or the 1 KB under the stack pointer."""
    def ok(got):
        if not got or got == "-":
            return False
        try:
            rs = [tuple(int(x, 16) for x in p.split("-")) for p in got.split()]
        except ValueError:
            return False
        if any(len(r) != 2 or r[0] >= r[1] for r in rs):
            return False
        keep = [(0x06000000, 0x06004000), (0x06010000, BOOT_END), SAVE_KEEP, MAILBOX_KEEP,
                (0x060FC100, image_end)] + list(AETHER_KEEP)
        if any(lo < b and a < hi for lo, hi in rs for a, b in keep):
            return False
        cut = (sp - 0x400) & ~3
        if any(lo < sp and cut < hi for lo, hi in rs):
            return False
        must = [(0x00200000, 0x00300000), (0x06004000, 0x06010000), (BOOT_END, SAVE_KEEP[0]),
                (SAVE_KEEP[1], MAILBOX_KEEP[0]), (image_end, 0x06100000)]
        for a, b in must:
            for x in range(a, b, 0x10):
                if a <= sp <= b and x >= cut:
                    continue
                if not any(lo <= x < hi for lo, hi in rs):
                    return False
        return True
    ok.text = "zero ranges for image end %08X, sp %08X" % (image_end, sp)
    return ok


def case_boot():
    return [("bootzero 060FDC00 06001FF0", boot_ok(0x060FDC00, 0x06001FF0)),
            ("bootzero 060FDC00 002FF800", boot_ok(0x060FDC00, 0x002FF800)),   # a launch that left sp in LWRAM
            ("bootzero 060FE000 06008000", boot_ok(0x060FE000, 0x06008000)),   # or below 0BOOT
            ("bootzero 060FE000 060FFF00", boot_ok(0x060FE000, 0x060FFF00))]   # or at the top of HWRAM


def case_recfix():
    """The host's record as the online Read gives it: PLAYERS (rec[2] bits 7-6) is 1, as the game's defaults have it,
    so LOGO's decode clamps it against no console's own pad count; nothing else changes."""
    return [("recfix 9 f2 06 db 70", "f2 06 5b 70"), ("recfix 9 f2 06 1b 00", "f2 06 5b 00"),
            ("recfix 9 f2 06 9b 01", "f2 06 5b 01"), ("recfix 9 f2 06 5b 70", "f2 06 5b 70"),
            ("recfix 3 00 00 ff 00", "00 00 7f 00"), ("recfix 2 f2 06 db 70", "f2 06 db 70"),
            ("recfix 0 f2 06 db 70", "f2 06 db 70")]


def case_alloc():
    """DUKSEGA's allocation guard (the user's fix round 2): a NULL from MEM_Malloc stops the console with D6013DD5
    (DETAIL size) or, for the LWRAM-fallback kind 2, D6013DD6 (DETAIL size << 8 | kind); a block passes."""
    return [("alloc 0 1a40 1", "d6013dd5 00001a40"), ("alloc 0 1a40 2", "d6013dd6 001a4002"),
            ("alloc 0 0 0", "d6013dd5 00000000"), ("alloc 060751a0 1a40 2", "00000000 00000000"),
            ("alloc 00200000 1a40 1", "00000000 00000000")]


CASES = {"seats": case_seats, "wire": case_wire, "local": case_local, "padmap": case_padmap, "apply": case_apply,
         "clock": case_clock, "uppad": case_uppad, "leave": case_leave, "boot": case_boot, "recfix": case_recfix,
         "alloc": case_alloc}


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

RETAIL_MD5 = "14aad12cee42a5d1119cf3c8560e7d3a"     # Redump Three Dirty Dwarves (USA) T-30401H V1.011, Track 01
VAL12_MD5 = "d90aadb743651196713b5780a5bb7639"      # the user's XBAND build val12 (only the source of this port's code)
REGION_MD5 = "80cea1ac7123e43360855da644276bf4"     # a region-patched copy of the retail disc (sectors 0-1 to Japan)
SAVE_NAME = "3DWARVES_ON"


def mk3dd():
    sys.path.insert(0, str(HERE))
    import mk3dd as mk
    return mk


def hook_src():
    return (HERE / "hook.c").read_text().replace("\r\n", "\n")


def syms():
    return mk3dd().symbols(BUILD / "hook.sym")


def fake_ip():
    """A retail-like IP: the header fields mk3dd reads, code to IP+0xE40, the USA and TAIWAN area blocks, the AIP
    (mov.l; nop; jmp @r1; nop) and its literal 0x06010000 at +0xE48, zeros after."""
    b = bytearray(0x8000)
    b[0:16] = b"SEGA SEGASATURN "
    b[0x40:0x50] = b"UT".ljust(16)
    struct.pack_into(">I", b, 0xE0, 0x1000)
    struct.pack_into(">I", b, 0xF0, 0x06010000)
    for o in range(0x100, 0xE00):
        b[o] = (o * 7 + 1) & 0xFF or 1
    b[0xE00:0xE20] = b"\xa0\x0e\x00\x09For USA and CANADA.".ljust(0x20, b" ")
    b[0xE20:0xE40] = b"\xa0\x0e\x00\x09For TAIWAN and PHILIPINES.".ljust(0x20, b" ")
    b[0xE40:0xE4C] = bytes.fromhex("d1010009412b000906010000")
    return bytes(b)


def fake_files(mk):
    """The 8 files mk3dd patches, zeros but every site's retail word and LOGO's save name."""
    out = {}
    for f in mk.FILES:
        n = max(mk.site_off(e[0], e[1]) for e in mk.SITES if e[0] == f) + 0x40
        if f == "0BOOT.DAT":
            n = mk.BOOT_SIZE
        elif f == "LOGO/LOGO.OVL":
            n = max(n, mk.SAVE_NAME_AT - mk.OVL + 0x40)
        out[f] = bytearray(n)
    for f, site, old, _ in mk.SITES:
        mk.put32(out[f], mk.site_off(f, site), old)
    o = mk.SAVE_NAME_AT - mk.OVL
    out["LOGO/LOGO.OVL"][o:o + 12] = b"THREE_DIRTY\x00"
    return {k: bytes(v) for k, v in out.items()}


def fake_sym(mk, tail_len=0x1800, text2_len=0x80):
    s = {e[3]: 0x060FC100 + 4 * i for i, e in enumerate(mk.SITES) if isinstance(e[3], str)}
    s.update({"_hook_start": 0x060FC100, "_image_end": 0x060FC100 + tail_len,
              "_hook_end": 0x060FC100 + tail_len + 0x400, "_text2": mk.TEXT2, "_text2_end": mk.TEXT2 + text2_len,
              "_hook_boot": mk.TEXT2})
    return s


class Retail(unittest.TestCase):
    """mk3dd.py makes the disc from the vanilla Redump Track 01 only, never from val12 or a patched copy."""

    def test_only_the_redump_track01(self):
        mk = mk3dd()
        self.assertEqual(mk.RETAIL_MD5, RETAIL_MD5)
        mk.check_source(RETAIL_MD5)
        for other in (VAL12_MD5, REGION_MD5, "0" * 32):
            with self.assertRaises(SystemExit):
                mk.check_source(other)
        self.assertNotIn("--force", (HERE / "mk3dd.py").read_text())

    def test_every_site_and_the_save_name_and_nothing_else(self):
        mk = mk3dd()
        files, sym = fake_files(mk), fake_sym(mk)
        new = mk.patch_files(files, sym)
        self.assertEqual(sorted(new), sorted(files))
        written = 0
        for e in mk.SITES:
            f, site, old, what = e
            got = mk.u32(new[f], mk.site_off(f, site))
            want = sym[what] if isinstance(what, str) else old if what is None else what
            self.assertEqual(got, want, "%s %08X" % (f, site))
            written += got != old
        self.assertEqual(written, 39)       # 46 sites, 7 left at the retail word
        o = mk.SAVE_NAME_AT - mk.OVL
        self.assertEqual(new["LOGO/LOGO.OVL"][o:o + 12], SAVE_NAME.encode() + b"\x00")
        sites = {(e[0], mk.site_off(e[0], e[1])) for e in mk.SITES}
        for f in files:
            self.assertEqual(len(new[f]), len(files[f]))
            for i in range(len(files[f])):
                if files[f][i] != new[f][i]:
                    self.assertTrue((f, i & ~3) in sites or (f == "LOGO/LOGO.OVL" and o <= i < o + 11),
                                    "%s +%X changed" % (f, i))

    def test_a_file_that_is_not_retail_is_refused(self):
        mk = mk3dd()
        files, sym = fake_files(mk), fake_sym(mk)
        for f, off in (("0BOOT.DAT", mk.site_off("0BOOT.DAT", 0x0602E8F4)),
                       ("LOGO/LOGO.OVL", mk.site_off("LOGO/LOGO.OVL", 0x060601D4)),
                       ("DUKSEGA.BIN", mk.site_off("DUKSEGA.BIN", 0x06060A04)),       # a site left at retail too
                       ("LOGO/LOGO.OVL", mk.SAVE_NAME_AT - mk.OVL + 3)):
            bad = dict(files)
            b = bytearray(bad[f])
            b[off + 3 if off % 4 == 0 else off] ^= 1
            bad[f] = bytes(b)
            with self.assertRaises(SystemExit):
                mk.patch_files(bad, sym)
        bad = dict(files, **{"0BOOT.DAT": files["0BOOT.DAT"] + bytes(4)})
        with self.assertRaises(SystemExit):
            mk.patch_files(bad, sym)

    def test_0boot_carries_the_image_after_it(self):
        mk = mk3dd()
        sym = fake_sym(mk)
        b0 = bytes(mk.BOOT_SIZE)
        tail = bytes(range(1, 0xF1)) * 0x10                     # .data ends unaligned: padded to _image_end
        new = mk.boot_image(b0, tail, sym)
        self.assertEqual(new[:mk.BOOT_SIZE], b0)
        self.assertEqual(new[mk.BOOT_SIZE:], tail + bytes(0x1800 - len(tail)))
        self.assertEqual(mk.EXE + mk.BOOT_SIZE, mk.IMAGE_SRC)
        self.assertEqual(mk.IMAGE_SRC, 0x0604B708)
        with self.assertRaises(SystemExit):                     # another link address
            mk.boot_image(b0, tail, dict(sym, _hook_start=0x060FC000))
        with self.assertRaises(SystemExit):                     # past the top of HWRAM
            mk.boot_image(b0, tail, dict(sym, _hook_end=0x06100004))
        with self.assertRaises(SystemExit):                     # not 0BOOT's size
            mk.boot_image(b0 + bytes(4), tail, sym)

    def test_tddip_is_the_retail_ip_with_hook_boot(self):
        mk = mk3dd()
        ip = fake_ip()
        sym = fake_sym(mk)
        t2 = b"\x00\x09" * 0x40
        k = mk.tdd_ip(ip, t2, sym)
        self.assertEqual(len(k), 0x2000)
        self.assertEqual(mk.u32(k, 0xE48), sym["_hook_boot"])
        o = mk.TEXT2 - 0x06002000
        self.assertEqual(o, 0x1400)
        self.assertEqual(k[o:o + len(t2)], t2)
        diff = [i for i in range(0x2000) if k[i] != ip[i]]
        self.assertTrue(all(0xE48 <= i < 0xE4C or o <= i < o + len(t2) for i in diff), diff[:8])
        for at, v in ((0xE48, 0x06010004), (0xF0, 0x06004000), (0x800, 0x06010000)):    # the AIP, first read, a 2nd
            bad = bytearray(ip)
            struct.pack_into(">I", bad, at, v)
            with self.assertRaises(SystemExit):
                mk.tdd_ip(bytes(bad), t2, sym)
        bad = bytearray(ip)
        bad[0x1500] = 1                                         # the tail is not empty
        with self.assertRaises(SystemExit):
            mk.tdd_ip(bytes(bad), t2, sym)
        with self.assertRaises(SystemExit):                     # .text2 linked elsewhere
            mk.tdd_ip(ip, t2, dict(sym, _text2=mk.TEXT2 + 0x100))

    def test_system_ip_boots_every_region_into_the_loader(self):
        """The boot IP: the retail header with area JTUBKAEL, IP size 0x1000, first read 0x00280000 (the XBAND
        LOADER), the retail security code, Sega's eight area blocks, a jump to the LOADER."""
        mk = mk3dd()
        ip = fake_ip()
        s = mk.system_ip(ip)
        self.assertEqual(len(s), 0x8000)
        self.assertEqual(s[0x40:0x50], b"JTUBKAEL".ljust(16))
        self.assertEqual(mk.u32(s, 0xE0), 0x1000)
        self.assertEqual(mk.u32(s, 0xF0), 0x00280000)
        self.assertEqual(s[0x100:0xE00], ip[0x100:0xE00])
        areas = [s[0xE00 + 0x20 * k:0xE20 + 0x20 * k] for k in range(8)]
        self.assertTrue(all(a[:4] == b"\xa0\x0e\x00\x09" for a in areas))
        self.assertEqual([bytes(a[4:8]) for a in areas], [b"For "] * 8)
        self.assertEqual(areas[2], ip[0xE00:0xE20])             # U, as the retail disc has it
        self.assertEqual(areas[1], ip[0xE20:0xE40])             # T
        self.assertEqual(s[0xF00:0xF0C], bytes.fromhex("d001402b0009000900280000"))
        self.assertEqual(s[0xF0C:], bytes(0x8000 - 0xF0C))
        hdr = [i for i in range(0x100) if s[i] != ip[i]]
        self.assertTrue(all(0x40 <= i < 0x50 or 0xE0 <= i < 0xE4 or 0xF0 <= i < 0xF4 for i in hdr), hdr)
        bad = bytearray(ip)
        bad[0xE08:0xE0B] = b"JAP"
        with self.assertRaises(SystemExit):
            mk.system_ip(bytes(bad))

    def test_hook_split(self):
        mk = mk3dd()
        sym = fake_sym(mk, 0x100, 0x40)
        tail, t2 = mk.split_hook(bytes(0xF0) + b"\x01" * 0x40, sym)
        self.assertEqual((len(tail), t2), (0xF0, b"\x01" * 0x40))
        with self.assertRaises(SystemExit):
            mk.split_hook(bytes(0x200), sym)

    @unittest.skipUnless((BUILD / "hook.sym").exists(), "needs build/")
    def test_the_built_hook(self):
        mk = mk3dd()
        sym = syms()
        tail, t2 = mk.split_hook((BUILD / "hook.bin").read_bytes(), sym)
        mk.patch_files(fake_files(mk), sym)
        mk.boot_image(bytes(mk.BOOT_SIZE), tail, sym)
        mk.tdd_ip(fake_ip(), t2, sym)

    @unittest.skipUnless(CUE, "needs TDD3_CUE (the retail cue)")
    def test_the_retail_cue(self):
        mk = mk3dd()
        self.assertEqual(mk.track01_md5(CUE), RETAIL_MD5)
        f = mk.read_files(CUE, ["0BOOT.DAT"])["0BOOT.DAT"]
        self.assertEqual((len(f), hashlib.md5(f).hexdigest()), (mk.BOOT_SIZE, mk.BOOT_MD5))
        ip = mk.system_area(CUE)
        self.assertEqual(ip[0x40:0x42], b"UT")
        mk.tdd_ip(ip, b"\x00\x09" * 8, fake_sym(mk, 0x100, 0x10))
        mk.system_ip(ip)


class Boot(unittest.TestCase):
    """hook_boot: the retail AIP jumps to it in place of 0BOOT; it copies the hook out of 0BOOT's bss, zeroes (case
    boot) and enters 0BOOT. Nothing below 0x06004000 is written."""

    def test_order(self):
        b = body(hook_src(), "void T2 hook_boot(void)")
        at = [b.find(x) for x in ("*d++ = *s++;", "t3_zero_range(", "g_boot();")]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)
        self.assertIn("XB_CT(TDD_IMAGE_SRC)", b)
        self.assertIn("#define TDD_IMAGE_SRC    0x0604B708UL", hook_src())
        self.assertIn("#define T2 __attribute__((section(\".text2\")", hook_src())
        self.assertIn("static inline __attribute__((always_inline)) t3_u32 t3_zero_range(",
                      (HERE / "tdd3_logic.h").read_text())
        self.assertIn("TEXT2 = 1", (HERE / "Makefile").read_text())

    @unittest.skipUnless((BUILD / "hook.lst").exists(), "needs build/")
    def test_built(self):
        sym = syms()
        self.assertEqual(sym["_text2"], 0x06003400)
        self.assertLessEqual(sym["_text2_end"], 0x06004000)
        self.assertEqual(sym["_hook_boot"], sym["_text2"])
        self.assertEqual(sym["_hook_start"], 0x060FC100)
        self.assertLessEqual(sym["_image_end"], sym["_hook_end"])
        self.assertLessEqual(sym["_hook_end"], 0x06100000)
        lst = (BUILD / "hook.lst").read_text().split("<_hook_boot>:", 1)[1].split("\n\n", 1)[0]
        code = lst.split(".word", 1)[0].rsplit("\n", 1)[0]      # the literal pool follows the code
        ops = [ln.split("\t")[2].split()[0] for ln in code.splitlines() if ln.count("\t") >= 2]
        self.assertIn([o for o in ops if o in ("jsr", "jmp", "bsr", "bsrf", "braf", "trapa")], (["jsr"], ["jmp"]))
        self.assertIn("6010000", lst)
        self.assertIn("2604b708", lst.lower())


class Save(unittest.TestCase):
    """Online saves are the host's record (notes/design.md, Online saves; as SBBOMB, SBKER4): the disc's own save
    3DWARVES_ON (offline too), the switchboard's block at 0x060FC000, every console plays it, the host writes it."""

    def test_switchboard_save_block(self):
        src = hook_src()
        self.assertRegex(src, r"#define LS_SAVE_AT\s+0x060FC000\n")
        self.assertRegex(src, r"#define LS_SAVE_MAX\s+0x10\n")
        self.assertIn('"--save", "%s:060FC000:10"' % SAVE_NAME, (REPO / "mkonline.py").read_text())
        mk = mk3dd()
        self.assertEqual((mk.SAVE_ADDR, mk.SAVE_MAX, mk.SAVE_NAME), (0x060FC000, 0x10, SAVE_NAME.encode()))
        self.assertEqual(SAVE_KEEP, (mk.SAVE_ADDR, mk.SAVE_ADDR + 8 + 36 + mk.SAVE_MAX + 4))  # 60 B, kept to 64
        self.assertLessEqual(SAVE_KEEP[1], MAILBOX_KEEP[0])
        self.assertGreaterEqual(mk.SAVE_ADDR, 0x060FC000)       # past every heap's end (the carve, SITES)
        carve = [e[3] for e in mk.SITES if isinstance(e[3], int)]
        self.assertEqual(sorted(carve), [0x060FBFFC, 0x060FBFFC, 0x060FC000])

    def test_a_session_plays_the_shared_save(self):
        src = hook_src()
        self.assertIn("#define LS_SAVE_ON() (t_seats && LS_SAVE->magic == LS_SAVE_MAGIC && "
                      "LS_SAVE->len <= LS_SAVE_MAX)", src)
        self.assertIn('#include "lssave.h"', src)
        for name, op in (("stat", "LS_B_STAT"), ("write", "LS_B_WRITE"), ("read", "LS_B_READ")):
            b = body(src, "u32 tdd_bup_%s_c(u32 a, u32 b, u32 c, u32 d)" % name)
            self.assertIn("ls_bup((long)a, (long)b, (long)c, (long)d, %s)" % op, b)
            self.assertNotIn("t_seats ?", b)

    def test_the_read_never_meets_a_consoles_own_pad_count(self):
        """LOGO(1) decodes the record before any frame hook; its PLAYERS item clamps against this console's own pad
        count (0x0605872E), the user's val6 hardware desync H3. Online the read's PLAYERS is the defaults' 1."""
        b = body(hook_src(), "u32 tdd_bup_read_c(u32 a, u32 b, u32 c, u32 d)")
        self.assertIn("if (!r && LS_SAVE_ON())\n        t3_rec_online((t3_u8 *)c, LS_SAVE->len);", b)
        self.assertLess(b.index("ls_bup("), b.index("t3_rec_online("))

    def test_the_users_session_start_note(self):
        self.assertNotIn("Backup RAM was never touched online", hook_src())


class Customisations(unittest.TestCase):
    """The user's 3DD XBAND port's rules (val10-val12), on the retail files."""

    def test_the_sites(self):
        mk = mk3dd()
        names = {e[3] for e in mk.SITES if isinstance(e[3], str)}
        for n in ("_tdd_frame", "_tdd_vbl", "_tdd_parse", "_tdd_fsinit", "_tdd_load", "_tdd_logo_load",
                  "_tdd_duk_load", "_tdd_post_video", "_tdd_pause_tick", "_tdd_continue", "_tdd_exitreq",
                  "_tdd_nwexec_c", "_tdd_strstop_c", "_tdd_fchg", "_tdd_fstep", "_tdd_ldexec", "_tdd_padreset",
                  "_tdd_softreset_vec", "_tdd_bup_vec", "_tdd_duk_vbl", "_tdd_duk_malloc", "_tdd_duk_calloc"):
            self.assertIn(n, names)
        self.assertEqual(len(mk.SITES), 46)
        t = {(e[0], e[1]): e[2:] for e in mk.SITES}
        self.assertEqual(t[("DUKSEGA.BIN", 0x06061858)], (0x06041F84, "_tdd_duk_malloc"))
        self.assertEqual(t[("DUKSEGA.BIN", 0x060618A0)], (0x06041F84, "_tdd_duk_calloc"))
        self.assertEqual(t[("0BOOT.DAT", 0x06029F24)], (0x060FFFFC, 0x060FBFFC))        # the heap carve, 16 KB
        self.assertEqual(t[("LOGO/LOGO.OVL", 0x06061648)], (0x060FFFFC, 0x060FBFFC))
        self.assertEqual(t[("DUKSEGA.BIN", 0x060600C8)], (0x06100000, 0x060FC000))

    def test_alloc_guard(self):
        src = hook_src()
        for name, kind in (("u32 tdd_duk_malloc_c(u32 size, u32 kind)", "kind"),
                           ("u32 tdd_duk_calloc_c(u32 size, u32 a1, u32 kind)", "kind")):
            b = body(src, name)
            self.assertIn("code = t3_alloc_fault(r, size, %s, &detail);" % kind, b)
            self.assertIn("if (code)\n        fatal(code, detail);", b)
        self.assertIn("TDD_THUNK(tdd_duk_malloc, tdd_duk_malloc_c);", src)
        self.assertIn("TDD_THUNK(tdd_duk_calloc, tdd_duk_calloc_c);", src)

    @unittest.skipUnless(CUE, "needs TDD3_CUE (the retail cue)")
    def test_every_site_reads_its_orig_on_retail(self):
        mk = mk3dd()
        files = mk.read_files(CUE, mk.FILES)
        for f, site, old, _ in mk.SITES:
            self.assertEqual(mk.u32(files[f], mk.site_off(f, site)), old, "%s %08X" % (f, site))
        o = mk.SAVE_NAME_AT - mk.OVL
        self.assertEqual(files["LOGO/LOGO.OVL"][o:o + 12], b"THREE_DIRTY\x00")
        mk.patch_files(files, fake_sym(mk))


def pool_loads(img, base, windows):
    """[(pc, value, next op)] of every mov.l @(disp,PC) in img whose literal (or its cache-through alias) is in a
    window."""
    out = []
    for o in range(0, len(img) - 1, 2):
        op = img[o] << 8 | img[o + 1]
        if op >> 12 == 0xD:
            t = ((base + o + 4) & ~3) + (op & 0xFF) * 4
            if base <= t < base + len(img) - 3:
                v = struct.unpack_from(">I", img, t - base)[0]
                if any(a <= (v & 0xDFFFFFFF) < b for a, b in windows):
                    out.append((base + o, v, (op >> 8) & 15, img[o + 2] << 8 | img[o + 3]))
    return out


class Guard(unittest.TestCase):
    """The return goes through Aether's guard (lsnet.h ls_sysres), and nothing here writes its cells."""

    def test_no_bypass(self):
        self.assertNotIn("LS_NO_GUARD", hook_src())
        self.assertIn("ls_sysres();", body(hook_src(), "static void __attribute__((noreturn)) t_end(void)"))

    def test_igr_ranges_covers_this_hook(self):
        t = (REPO / "patches" / "common" / "tests" / "test_igr_ranges.py").read_text()
        self.assertIn('"three-dirty-dwarves"', t.split("GAMES = ", 1)[1].split(")", 1)[0])

    @unittest.skipUnless((BUILD / "hook.lst").exists(), "needs build/")
    def test_built(self):
        lst = (BUILD / "hook.lst").read_text().split("<_ls_sysres>:", 1)[1].split("\n\n", 1)[0]
        self.assertIn("60003c0", lst)

    @unittest.skipUnless(CUE, "needs TDD3_CUE (the retail cue)")
    def test_the_game_names_aethers_cells_only_to_read_sys_execdmp(self):
        """Over the 18 code images (0BOOT, DUKSEGA, LOGO, STAGE1-15), the only pool literals in Aether's guard home,
        SYS_EXECDMP cell, guard and stub windows are 29 of 0x0600026C, each read (mov.l @Rn,Rm) by the next op."""
        mk = mk3dd()
        imgs = ["0BOOT.DAT", "DUKSEGA.BIN", "LOGO/LOGO.OVL"] + ["STAGE%d/STAGE%d.OVL" % (i, i) for i in range(1, 16)]
        files = mk.read_files(CUE, imgs)
        hits = [h for n in imgs for h in pool_loads(files[n], mk.EXE if n == "0BOOT.DAT" else mk.OVL, AETHER_KEEP)]
        self.assertEqual(len(hits), 29)
        for pc, v, r, nxt in hits:
            self.assertEqual(v, 0x0600026C, hex(pc))
            self.assertEqual((nxt >> 12, nxt & 15, (nxt >> 4) & 15), (6, 2, r), "%08X: %04X" % (pc, nxt))


class Online(unittest.TestCase):
    def test_mkonline_entry(self):
        src = (REPO / "mkonline.py").read_text()
        e = src.split('"SBTDD3": Game(', 1)[1].split("\n    #", 1)[0].split('\n    "', 1)[0]
        self.assertTrue(e.startswith(('"Three Dirty Dwarves (Aether)",', 'DISPLAY_NAMES["SBTDD3"],')), e[:40])
        self.assertIn('"%s"' % RETAIL_MD5, e)
        self.assertIn('("three-dirty-dwarves/mk3dd.py", "tdd3", ["--lib", "{lib}"])', e)
        self.assertIn('"--mailbox", "060FC0FC"', e)
        self.assertNotIn("val12", e)
        self.assertNotIn("XBAND build", e)
        self.assertIn("None, False)", e)        # out of the release until R11 adds it to games.json at merge


@unittest.skipUnless(DISC and CUE and (BUILD / "hook.sym").exists(),
                     "needs TDD3_CUE (the retail cue), TDD3_DISC (the SBTDD3 cue mkonline.py made) and build/")
class Layout(unittest.TestCase):
    """The built disc against the retail one."""

    @classmethod
    def setUpClass(cls):
        cls.mk = mk3dd()
        cls.sym = syms()
        cls.retail = cls.mk.listing(CUE)
        cls.built = cls.mk.listing(DISC)

    def test_every_retail_file_in_tdd_at_its_lba(self):
        r, b = self.retail, self.built
        self.assertEqual(len(r), 278)                           # 259 files, 19 directories
        self.assertEqual(sum(1 for n in r if "/" not in n and "." not in n), 19)
        self.assertEqual(sorted(n for n in b if n.startswith("TDD/")), sorted("TDD/" + n for n in r))
        for n in r:
            if n != "0BOOT.DAT":
                self.assertEqual(b["TDD/" + n][:2], r[n][:2], n)
        self.assertEqual(self.built["TDD/0BOOT.DAT"][2], 2)     # the game directory's first file (after . and ..)

    def test_files_patched_in_place_and_untouched(self):
        mk = self.mk
        names = [n for n, v in self.retail.items() if not n.endswith("/") and n not in mk.FILES and
                 n.count("/") <= 1 and v[1] < 400000]
        r = mk.read_files(CUE, mk.FILES + names[:40])
        b = mk.read_files(DISC, ["TDD/" + n for n in mk.FILES + names[:40]])
        new = mk.patch_files({n: r[n] for n in mk.FILES}, self.sym)
        tail, _ = mk.split_hook((BUILD / "hook.bin").read_bytes(), self.sym)
        for n in mk.FILES:
            want = mk.boot_image(new[n], tail, self.sym) if n == "0BOOT.DAT" else new[n]
            self.assertEqual(b["TDD/" + n], want, n)
        for n in names[:40]:
            self.assertEqual(b["TDD/" + n], r[n], n)

    def test_ip_boot_ip_and_gameinfo(self):
        mk = self.mk
        f = mk.read_files(DISC, ["TDDIP.BIN", "GAMEINFO/GAMEINFO.BIN", "0", "XBMAP.BIN"])
        _, t2 = mk.split_hook((BUILD / "hook.bin").read_bytes(), self.sym)
        ip = mk.system_area(CUE)
        self.assertEqual(f["TDDIP.BIN"], mk.tdd_ip(ip, t2, self.sym))
        self.assertEqual(mk.system_area(DISC), mk.system_ip(ip))
        g = f["GAMEINFO/GAMEINFO.BIN"]
        self.assertEqual(g[8:8 + 23], b"THREE DIRTY DWARVES 3P" + bytes(1))
        self.assertEqual(g[0:4], b"\x00\x01\x00\x04")
        self.assertEqual(g[0x48:0xC8], bytes(0x80))
        self.assertEqual(g[0xC8:0xD2], b"TDDIP.BIN\x00")
        self.assertEqual(f["XBMAP.BIN"][4:8], b"TDD\x00")
        self.assertEqual(hashlib.md5(f["0"]).hexdigest(), "24302e3f9f63a0dcf94ac76704d980e5")    # XBAND LOADER.BIN
        root = [n for n in self.built if "/" not in n]
        self.assertEqual(sorted(root), sorted(["0", "FLD_KNL.BIN", "TDDIP.BIN", "XBMAP.BIN", "GAMEINFO", "XBAND",
                                               "TDD"]))
        self.assertEqual(self.built["0"][2], 2)

    def test_audio_tracks_untouched(self):
        mk = self.mk
        r, b = mk.parse_cue(CUE), mk.parse_cue(DISC)
        self.assertEqual(len(r), len(b))
        for x, y in zip(r[1:], b[1:]):
            self.assertEqual(hashlib.md5(Path(CUE).parent.joinpath(x).read_bytes()).digest(),
                             hashlib.md5(Path(DISC).parent.joinpath(y).read_bytes()).digest())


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



if __name__ == "__main__":
    unittest.main()
