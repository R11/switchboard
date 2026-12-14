#!/usr/bin/env python3
"""The hook's rules (host_test.c over cho_logic.h), its source rules, mkcho.py and the built disc.

  /usr/bin/python3 -m unittest -v test_cho          (from patches/cho-aniki; needs a host cc)
  CHO_CUE="Chou Aniki - Kyuukyoku... Otoko no Gyakushuu (Japan).cue" CHO_DISC="OUT/AetherOnlineGames/.../x.cue" \
      /usr/bin/python3 -m unittest -v test_cho      (+ the retail files and the built disc)
  /usr/bin/python3 prove_fail.py                    (every mutation must fail its case)
"""

import hashlib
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
REPO = Path(os.environ.get("CHO_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

SRC = {"host_test.c": HERE, "cho_logic.h": HERE}
START, ABCS = 0x0800, 0x0F00


def wire_of(st, idb, hi, lo):
    """The model: the game's decode 0x06013B18 for a port record (status, id, data active low), as this console's
    wire pad: 0 for no pad (status 0xF0, a zero record, any other status), else the data active high with the bits
    the game uses as its absent marker (0-2) cleared."""
    if (st, idb, hi, lo) == (0, 0, 0, 0) or st != 0:
        return 0
    return ~(hi << 8 | lo) & 0xFFF8


def game_of(pad):
    if pad in (0xFFFF, 0xFFFE):
        return 0
    pad &= 0xFFF8
    if pad & ABCS == ABCS:
        pad &= ~START & 0xFFFF
    return pad


def movie_of(seat, pressed, held, b2, mine, cnt, a4, b4, a8):
    """The model: the game's movie pad reads 0x0604F8C0 (seat 0) / 0x0604F9F4 (seat 1) as disassembled, on the
    game's words: (stops the movie, a4, b4, a8)."""
    stop = False
    if held & 0x0F00 == 0x0F00:
        a4, pressed, stop, b4 = 99, 0, True, 1
    if mine == cnt + 1 and a8 == (1 if seat else 0x8001):
        return stop, a4, b4, a8
    if pressed & 0x0100 and b2 == 5:
        pressed, stop = 0, True
    if not pressed & 0x0800 or b2 == 18:
        return stop, a4, b4, a8
    b4 = 1
    if b2 == 5 and a8 in ((1 if seat else 0x8001), 2):
        a8 = 0x8001 if seat else 1
    return True, a4, b4, a8


def run_host(script, edits=None):
    tmp = Path(tempfile.mkdtemp())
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


def plan():
    """(case, command, expected line)."""
    out = []
    recs = [(0, 2, 0xFF, 0xFF), (0, 2, 0xFB, 0xFF), (0, 2, 0xF0, 0xFF), (0, 2, 0x0F, 0xFF), (0, 2, 0x00, 0x07),
            (0, 2, 0xFF, 0xF8), (0, 2, 0xFF, 0xFA), (0, 2, 0x00, 0x00), (0xF0, 0, 0xFF, 0xFF), (0xF0, 2, 0x00, 0x00),
            (0, 0, 0, 0), (1, 2, 0xFB, 0xFF), (0, 0x16, 0xFB, 0x7F), (0, 2, 0x7F, 0xFF), (0, 2, 0xFF, 0x7F)]
    for r in recs:
        out.append(("local", "local %x %x %x %x" % r, "%04x" % wire_of(*r)))
    pads = [0, 0xFFFF, 0xFFFE, 0x0F00, 0x0F80, 0x0E00, 0x0B00, 0x0700, 0x0807, 0x0005, 0x8400, 0xFFF8, 0xFFFD,
            0x0F07, 0x4000, 0x0008]
    for p in pads:
        out.append(("game", "game %x" % p, "%04x" % game_of(p)))
    for seat in (0, 1):
        for pressed, held in ((0x0800, 0x0800), (0x0100, 0x0100), (0, 0x0F00), (0x0800, 0x0F00), (0x8400, 0x8400),
                              (0, 0)):
            for b2 in (2, 5, 18):
                for mine, cnt in ((3, 2), (2, 2), (0, 0xFFFF)):
                    for a8 in (1, 2, 0x8001, 0):
                        a = (seat, pressed, held, b2, mine, cnt, 9, 0, a8)
                        stop, a4, b4, j = movie_of(*a)
                        out.append(("movie", "movie " + " ".join("%x" % x for x in a),
                                    "%d %04x %04x %04x" % (stop, a4, b4, j)))
    for seed, n in ((0x4C530202, 2), (0x4C530102, 1), (0x4C530302, 0), (0x4C530002, 0), (0x4C530201, 0),
                    (0x12340202, 0), (0, 0)):
        out.append(("seats", "seats %x" % seed, str(n)))
    return out


CASES = sorted({c for c, _, _ in plan()} | {"check"})


CHECKS = ("check 9 1 400 400", "check 9 2 400 400", "check 8 1 400 400", "check 9 1 0 400", "check 9 1 400 0",
          "check 9 1 400 400")


def logic_failures(edits=None):
    """{case: (command, expected, got)} for every case the host build gets wrong (a build that fails: all)."""
    cases = plan()
    got = run_host("".join(cmd + "\n" for _, cmd, _ in cases) + "".join(x + "\n" for x in CHECKS), edits)
    if got is None:
        return {c: ("build", "", None) for c in CASES}
    bad = {}
    for (case, cmd, exp), line in zip(cases, got + [None] * len(cases)):
        if line != exp:
            bad.setdefault(case, (cmd, exp, line))
    c = got[len(cases):]
    if len(c) != 6 or len(set(c[:5])) != 5 or c[0] != c[5]:
        bad["check"] = ("check", "five distinct words, the same twice", c)
    return bad


@unittest.skipUnless(shutil.which("cc"), "no host cc")
class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bad = logic_failures()

    def check(self, name):
        self.assertNotIn(name, self.bad, self.bad.get(name))


for _name in CASES:
    setattr(Logic, "test_" + _name, lambda self, n=_name: self.check(n))


class Wire(unittest.TestCase):
    """Our pad on the wire is what the helper reads."""

    def test_start_bit_is_the_helpers(self):
        self.assertEqual(sb.LS_START_BIT, START >> 8)

    def test_leave_is_the_helpers(self):
        text = (REPO / "patches" / "common" / "lsnet.h").read_text()
        self.assertIn("#define LS_LEAVE      0x0F00", text)
        self.assertEqual(ABCS, 0x0F00)


HOOK_SRC = None                     # prove_fail.py's mutated hook.c


def hook_src():
    return HOOK_SRC if HOOK_SRC is not None else (HERE / "hook.c").read_text().replace("\r\n", "\n")


def body(src, head):
    """The text of the function whose definition starts with head, to its closing brace."""
    i = src.index(head + "\n{")
    j = src.index("\n}\n", i)
    return src[i:j]


def patch_table(src):
    """hook.c's head[]: (address, stock, online), with DECODE / MOVIE_PAD1 / MOVIE_PAD2 resolved."""
    defs = {k: int(v, 16) for k, v in re.findall(r"#define (DECODE|MOVIE_PAD1|MOVIE_PAD2)\s+(0x[0-9A-F]+)", src)}
    out = []
    for at, stock, online in re.findall(r"\{ (\w+(?: \+ \d)?), (0x[0-9A-F]{4}), (0x[0-9A-F]{4}) \}", src):
        base, _, off = at.partition(" + ")
        out.append((defs[base] + int(off or 0), int(stock, 16), int(online, 16)))
    return out


class Source(unittest.TestCase):
    """hook.c's rules that the host build cannot run."""

    def test_offline_is_untouched(self):
        """No START seed: hook_boot patches nothing, so the game runs byte for byte stock (no hook_pad either)."""
        src = hook_src()
        boot = body(src, "void hook_boot(void)")
        self.assertIn("if (S.seats && patch_game())\n        S.seats = 0;", boot)
        self.assertEqual(src.count("patch_game()"), 1)
        self.assertLess(boot.index("ls_take_seed("), boot.index("patch_game()"))
        self.assertLess(boot.index("patch_game()"), boot.index("LS_JMP(GAME_ENTRY)"))

    def test_patch_checks_every_word_before_writing(self):
        pg = body(hook_src(), "static unsigned long patch_game(void)")
        first_write = pg.index(") =")
        self.assertLess(pg.index("!= head[i].stock"), first_write)
        self.assertLess(pg.index("!= 0x8800E405UL"), first_write)

    def test_patch_table(self):
        t = patch_table(hook_src())
        self.assertEqual([a for a, _, _ in t], [0x06013B18, 0x06013B1A, 0x06013B1C, 0x06013B1E, 0x0604FB10,
                                                0x0604FB12, 0x0604FB14, 0x0604FB16, 0x0604FB84])
        self.assertEqual([o for _, _, o in t], [0xD001, 0x402B, 0x0009, 0x0009] * 2 + [0x000B])
        # the movie reader's jump reads its literal at 0x0604FB18 the same way, and the movie's call is one pool word
        self.assertEqual(((0x0604FB10 + 4) & ~3) + 4, 0x0604FB18)
        self.assertIn("#define MOVIE_PAD1_LIT (MOVIE_PAD1 + 8)", hook_src())
        self.assertIn("L(MOVIE_LIT) != MOVIE_PROG", hook_src())
        # mov.l @(1,pc),r0 at DECODE reads ((DECODE + 4) & ~3) + 4: the literal hook_boot writes
        self.assertEqual(((0x06013B18 + 4) & ~3) + 4, 0x06013B20)
        self.assertIn("#define DECODE_LIT (DECODE + 8)", hook_src())

    def test_step(self):
        pad = body(hook_src(), "void hook_pad(void)")
        at = [pad.find(x) for x in ("ls_arm();", "S.local = cho_local(", "ls_next();", "W(PAD_P1) = p1;",
                                    "W(PAD_P2) = p2;", "S.run++;")]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)
        self.assertIn("p1 = cho_game_pad(ls_pad_of(0));", pad)
        self.assertIn("p2 = cho_game_pad(ls_pad_of(1));", pad)
        self.assertRegex(pad, r"if \(W\(MODE\) == 9 && W\(DEMO_SUB\) == 14\)\s*p1 = p2 = NO_PAD;")
        self.assertRegex(pad, r"if \(W\(MODE\) == 1\)\s*W\(TITLE_IDLE\) = 0;")

    def test_addresses(self):
        src = hook_src()
        want = {"DECODE": 0x06013B18, "PORT1": 0x0600BF40, "PAD_P1": 0x06013AA0, "PAD_P2": 0x06013AA2,
                "MODE": 0x060557A4, "DEMO_SUB": 0x060557AA, "TITLE_IDLE": 0x060557B0, "GAME_ENTRY": 0x06010000}
        for k, v in want.items():
            self.assertEqual(int(re.search(r"#define %s\s+(0x[0-9A-F]+)" % k, src).group(1), 16), v, k)

    def test_entry_keeps_the_callers_registers(self):
        src = hook_src()
        e = src[src.index("_hook_pad_entry:"):src.index("1:  .long   _hook_pad")]
        saves = re.findall(r"(sts\.l\s+(pr|mach|macl),@-r15|mov\.l\s+(r\d),@-r15)", e)
        loads = re.findall(r"(lds\.l\s+@r15\+,(pr|mach|macl)|mov\.l\s+@r15\+,(r\d))", e)

        def names(x):
            return [a[1] or a[2] for a in x]
        self.assertEqual(names(saves), ["pr", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "mach", "macl"])
        self.assertEqual(names(loads), list(reversed(names(saves))))

    def test_lsnet_knobs(self):
        src = hook_src()
        self.assertIn("#define LS_DROP_RESETS", src)
        self.assertNotIn("LS_NO_GUARD", src)
        self.assertNotIn("LS_KEEPALIVE", src)       # loads run seconds without a step: no quiet-reset check
        self.assertIn("#define LS_SENDS_SYNC", src)     # the movie's end: every console waits with LS_PAD_SYNC
        self.assertIn('#include "ls_vbl.h"', src)
        self.assertIn("ls_leave_watch(", body(src, "void ls_vbl_core(void)"))

    def test_compiled_object_has_no_multiply(self):
        lst = HERE / "build" / "hook.lst"
        if not lst.exists():
            self.skipTest("no build/hook.lst (./build.sh)")
        text = lst.read_text()
        pool = set()                                # literal pool words objdump also decodes as instructions
        for k, a in re.findall(r"\tmov\.([lw])\t([0-9a-f]+) <", text):
            pool.update({int(a, 16), int(a, 16) + 2} if k == "l" else {int(a, 16)})
        found = [m for at, m in re.findall(r"^ *([0-9a-f]+):\t.*?\t(mul\.l|mulu\.w|muls\.w|dmul[su]\.l|mac\.[lw])\t",
                                           text, re.M) if int(at, 16) not in pool]
        self.assertEqual(found, [])

    def test_hook_home(self):
        ld = (HERE / "hook.ld").read_text()
        self.assertIn(". = 0x06003200;", ld)
        self.assertIn(".bss 0x0600A000 (NOLOAD)", ld)
        self.assertIn("_hook_max = 0x06003FF8;", ld)
        for lo, hi in ((0x06003200, 0x06003FF8), (0x0600A000, 0x0600B000)):
            for a_lo, a_hi in ((0x06002000, 0x06002D48), (0x06000000, 0x06000400)):
                self.assertTrue(hi <= a_lo or lo >= a_hi)

    def test_igr_ranges_covers_this_hook(self):
        t = (REPO / "patches" / "common" / "tests" / "test_igr_ranges.py").read_text()
        self.assertIn('"cho-aniki"', t)


def retail_root(cue):
    sys.path.insert(0, str(REPO))
    from mkdisc import Track, parse_cue, records
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    return t1, {r[1]: t1.extent(r[2], r[3]) for r in records(t1, *root) if not r[4]}


@unittest.skipUnless(os.environ.get("CHO_CUE"), "needs CHO_CUE (the Redump image)")
class Retail(unittest.TestCase):
    """The patch table against the retail 0KRNL.BIN."""

    @classmethod
    def setUpClass(cls):
        cls.t1, cls.files = retail_root(os.environ["CHO_CUE"])
        cls.k = cls.files["0KRNL.BIN"]

    def w(self, a):
        return struct.unpack(">H", self.k[a - 0x06010000:a - 0x06010000 + 2])[0]

    def test_stock_words(self):
        for at, stock, _ in patch_table(hook_src()):
            self.assertEqual(self.w(at), stock, hex(at))
        self.assertEqual(struct.unpack(">I", self.k[0x3B20:0x3B24])[0], 0x8800E405)
        self.assertEqual(self.w(0x0604FB12), 0x7FF8)
        self.assertEqual(self.w(0x0604FB86), 0x7FF8)

    def test_decode_callers(self):
        """0x06013B18 is reached from one bsr and six pool words; nothing else names it."""
        k = self.k
        lits = [o for o in range(0, len(k) - 3, 4) if struct.unpack(">I", k[o:o + 4])[0] == 0x06013B18]
        self.assertEqual(len(lits), 6)
        bsr = []
        for o in range(0, len(k) - 1, 2):
            op = struct.unpack(">H", k[o:o + 2])[0]
            if op >> 12 == 0xB:
                d = op & 0xFFF
                d = d - 0x1000 if d & 0x800 else d
                if 0x06010000 + o + 4 + 2 * d == 0x06013B18:
                    bsr.append(0x06010000 + o)
        self.assertEqual(bsr, [0x06014462])

    def test_no_save(self):
        k = self.k
        for v in (0x06000354, 0x06000358):
            self.assertEqual([o for o in range(0, len(k) - 3, 4) if struct.unpack(">I", k[o:o + 4])[0] == v], [])

    def test_ip(self):
        ip = b"".join(self.t1.user(n) for n in range(16))
        self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x1190)
        self.assertEqual(struct.unpack(">I", ip[0xF64:0xF68])[0], 0x06010000)
        self.assertEqual(ip[0x60:0x69], b"CHO ANIKI")


class Builder(unittest.TestCase):
    """mkcho.py and mkonline.py's entry, against hook.c."""

    def test_only_the_redump_track01(self):
        sys.path.insert(0, str(HERE))
        import mkcho
        mkcho.check_source("4cfc765d24e06db5872f599c05d7d7bd")
        for md5 in ("4cfc765d" + "0" * 24, "0" * 32):
            with self.assertRaises(SystemExit):
                mkcho.check_source(md5)

    def test_mkonline_entry(self):
        sys.path.insert(0, str(REPO))
        import mkonline
        g = mkonline.GAMES["SBCHO"]
        self.assertEqual(g.md5, "4cfc765d24e06db5872f599c05d7d7bd")
        self.assertEqual(g.patch[0], "cho-aniki/mkcho.py")
        self.assertTrue(g.retail)
        self.assertEqual(g.name, "Cho Aniki (Aether)")
        args = dict(zip(g.args[::2], g.args[1::2]))
        self.assertNotIn("--save", args)                # the game keeps no save
        m = re.search(r"#define MAILBOX\s+\(\(volatile unsigned long \*\)(0x[0-9A-F]+)\)", hook_src())
        self.assertEqual(int(args["--mailbox"], 16) - 4, int(m.group(1), 16))
        self.assertEqual(mkonline.TITLES["SBCHO"], "CHO ANIKI")
        self.assertEqual(mkonline.MATCH_IDS["SBCHO"], "11659EE9")
        self.assertIn(("CHO ANIKI", 2, sb.K_LOCKSTEP, 2, 6), sb.ROOM_GAMES)


@unittest.skipUnless(os.environ.get("CHO_CUE") and os.environ.get("CHO_DISC"),
                     "needs CHO_CUE (the Redump image) and CHO_DISC (mkonline.py's SBCHO)")
class Disc(unittest.TestCase):
    """The built disc against the retail one and this hook build."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(REPO))
        from mkdisc import Track, find, parse_cue, records
        cls.records, cls.find = staticmethod(records), staticmethod(find)
        cue = Path(os.environ["CHO_DISC"]).resolve()
        cls.cue = cue
        cls.files = parse_cue(cue)
        cls.t = Track(cue.parent / cls.files[0])
        p = cls.t.user(16)
        cls.root = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
        cls.sym = dict((w[2], int(w[0], 16)) for w in (ln.split() for ln in (HERE / "build" / "hook.sym")
                                                        .read_text().splitlines()) if len(w) == 3)
        cls.rt1, cls.retail = retail_root(os.environ["CHO_CUE"])

    def file(self, name, d=None):
        return self.t.extent(*self.find(self.t, *(d or self.root), name)[2:4])

    def test_choip_is_the_retail_ip_with_the_hook(self):
        ip = self.file("CHOIP.BIN")
        hook = (HERE / "build" / "hook.bin").read_bytes()
        retail = b"".join(self.rt1.user(n) for n in range(16))
        self.assertEqual(len(ip), 0x2000)
        self.assertEqual(ip[0x1200:0x1200 + len(hook)], hook)
        self.assertFalse(any(ip[0x1190:0x1200]) or any(ip[0x1200 + len(hook):]))
        self.assertEqual(struct.unpack(">I", ip[0xF64:0xF68])[0], self.sym["_hook_boot"])
        self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x2000)
        diff = [o for o in range(0x1190) if ip[o] != retail[o]]
        self.assertEqual(diff, [o for o in range(0xE0, 0xE4) if ip[o] != retail[o]] +
                         [o for o in range(0xF64, 0xF68) if ip[o] != retail[o]])

    def test_boot_ip_is_the_loaders(self):
        sysip = b"".join(self.t.user(n) for n in range(16))
        self.assertEqual(sysip[0x40:0x48], b"JTUBKAEL")
        self.assertEqual(struct.unpack(">I", sysip[0xF0:0xF4])[0], 0x00280000)
        self.assertEqual(struct.unpack(">I", sysip[0xE0:0xE4])[0], 0x1000)

    def test_game_files_are_stock(self):
        gd = self.find(self.t, *self.root, "CHOANIKI")[2:4]
        for d in (self.root, gd):
            for name, data in self.retail.items():
                self.assertEqual(self.file(name, d), data, name)
        self.assertEqual(next(r for r in self.records(self.t, *gd) if r[1] not in (".", ".."))[1], "0KRNL.BIN")
        names = [r[1] for r in self.records(self.t, *self.root)]
        self.assertEqual(names[2], "0")
        self.assertLessEqual(len(names), 96)            # the game's GFS directory table

    def test_audio_tracks_untouched(self):
        src = Path(os.environ["CHO_CUE"]).resolve()
        from mkdisc import parse_cue
        srcf = parse_cue(src)
        self.assertEqual(len(srcf), len(self.files))
        for a, b in zip(srcf[1:], self.files[1:]):
            self.assertEqual(hashlib.md5((src.parent / a).read_bytes()).hexdigest(),
                             hashlib.md5((self.cue.parent / b).read_bytes()).hexdigest())

    def test_the_helper_takes_it(self):
        r = sb.read_disc(str(self.cue))
        self.assertEqual(r[1], "CHO ANIKI")
        self.assertEqual(sb.game_seats(r[1], r[0])[:3], (2, sb.K_LOCKSTEP, 2))


if __name__ == "__main__":
    unittest.main()
