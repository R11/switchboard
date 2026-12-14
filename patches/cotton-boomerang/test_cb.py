#!/usr/bin/env python3
"""The hook's rules (host_test.c over cb_logic.h), its source rules, mkcb.py and the built disc.

  /usr/bin/python3 -m unittest -v test_cb          (from patches/cotton-boomerang; needs a host cc)
  CB_CUE="Magical Night Dreams - Cotton Boomerang (Japan).cue" CB_DISC="OUT/AetherOnlineGames/.../x.cue" \
      /usr/bin/python3 -m unittest -v test_cb      (+ the retail files and the built disc)
  /usr/bin/python3 prove_fail.py                   (every mutation must fail its case)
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
REPO = Path(os.environ.get("CB_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

SRC = {"host_test.c": HERE, "cb_logic.h": HERE}
START, ABCS = 0x0800, 0x0F00
A00 = 0x06004000


def wire_of(idb, data):
    """The model: an SGL record (id, data active low) as this console's wire pad, active high: nothing for an empty
    port (FF) or a multitap (Ex); the low three bits never; Up and Down together keep Up."""
    if idb == 0xFF or idb & 0xF0 == 0xE0:
        return 0
    v = ~data & 0xFFF8
    if v & 0x3000 == 0x3000:
        v &= ~0x2000
    return v


def game_of(pad):
    """A bundle pad as the game's active-low word: the helper's markers are an idle pad; A+B+C+Start loses Start."""
    if pad in (0xFFFF, 0xFFFE):
        pad = 0
    if pad & ABCS == ABCS:
        pad &= ~START & 0xFFFF
    return (~pad | 7) & 0xFFFF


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
    recs = [(2, 0xFFFF), (2, 0xFBFF), (2, 0xF0FF), (2, 0x0FFF), (2, 0x0007), (2, 0xFFF8), (2, 0xCFFF), (2, 0xDFFF),
            (2, 0xEFFF), (2, 0x0000), (0xFF, 0x0000), (0xFF, 0xFFFF), (0xE1, 0x0000), (0x16, 0xFB7F), (0x16, 0x0FFF),
            (0, 0x7FFF), (2, 0xFF7F)]
    for r in recs:
        out.append(("wire", "wire %x %x" % r, "%04x" % wire_of(*r)))
    pads = [0, 0xFFFF, 0xFFFE, 0x0F00, 0x0F80, 0x0E00, 0x0B00, 0x0700, 0x0807, 0x0005, 0x8400, 0xFFF8, 0xFFFD,
            0x0F07, 0x4000, 0x0008, 0x0800]
    for p in pads:
        out.append(("game", "game %x" % p, "%04x" % game_of(p)))
    for seed, n in ((0x4C530202, 2), (0x4C530102, 1), (0x4C530302, 0), (0x4C530002, 0), (0x4C530201, 0),
                    (0x12340202, 0), (0, 0)):
        out.append(("seats", "seats %x" % seed, str(n)))
    return out


CASES = sorted({c for c, _, _ in plan()} | {"check"})
CHECKS = ("check 3 100 1234 ffffffff", "check 4 100 1234 ffffffff", "check 3 101 1234 ffffffff",
          "check 3 100 1235 ffffffff", "check 3 100 1234 fffffffe", "check 3 100 1234 ffffffff")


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
        self.assertIn("#define LS_LEAVE      0x0F00", (REPO / "patches" / "common" / "lsnet.h").read_text())
        self.assertEqual(ABCS, 0x0F00)


HOOK_SRC = None                     # prove_fail.py's mutated hook.c


def hook_src():
    return HOOK_SRC if HOOK_SRC is not None else (HERE / "hook.c").read_text().replace("\r\n", "\n")


def body(src, head):
    """The text of the function whose definition starts with head, to its closing brace."""
    i = src.index(head + "\n{")
    j = src.index("\n}\n", i)
    return src[i:j]


def define(src, name):
    return int(re.search(r"#define %s\s+(0x[0-9A-F]+)" % name, src).group(1), 16)


def lits(src, name):
    m = re.search(r"%s\[\w+\] = \{([^}]*)\}" % name, src)
    return [int(x, 16) for x in re.findall(r"0x[0-9A-F]+", m.group(1))]


class Source(unittest.TestCase):
    """hook.c's rules that the host build cannot run."""

    def test_offline_patches_nothing(self):
        """No START seed: hook_boot patches nothing and points no read at the session's records."""
        boot = body(hook_src(), "void hook_boot(void)")
        self.assertIn("if (S.seats && patch_game())\n        S.seats = 0;", boot)
        self.assertEqual(hook_src().count("patch_game()"), 1)
        at = [boot.find(x) for x in ("ls_take_seed(", "hook_per = SGL_PER;", "patch_game()", "if (S.seats) {",
                                     "hook_per = (unsigned long)&G.rec;", "LS_JMP(GAME_ENTRY)")]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)

    def test_patch_checks_every_word_before_writing(self):
        pg = body(hook_src(), "static unsigned long patch_game(void)")
        first_write = pg.index(") =")
        for x in ("!= cook_stock[i]", "!= PAD_AND", "!= SGL_PER", "!= 0x06000354UL", "!= 0x06000358UL"):
            self.assertLess(pg.index(x), first_write, x)

    def test_patch_table(self):
        src = hook_src()
        self.assertEqual(lits(src, "per_lits"), [0x060080A0, 0x060080E4, 0x06008110])
        self.assertEqual(lits(src, "tbl_lits"), [0x06023058, 0x060230A8, 0x06023104, 0x06023180, 0x060231DC,
                                                 0x06023234, 0x060232B0, 0x0602330C, 0x06023384, 0x060233B8])
        self.assertEqual(define(src, "BUP_INIT_LIT"), 0x06022E8C)
        self.assertIn("cook_stock[3] = { 0xD526, 0xD627, 0xD727 }", src)
        self.assertIn("cook_online[3] = { 0xD026, 0x400B, 0x0009 }", src)
        # mov.l @(0x26,pc),r0 at SYNC_COOK reads (SYNC_COOK & ~3) + 4 + 0x98: the word patch_game writes
        self.assertEqual((define(src, "SYNC_COOK") & ~3) + 4 + 0x26 * 4, define(src, "SYNC_LIT"))

    def test_step(self):
        st = body(hook_src(), "void hook_step(void)")
        at = [st.find(x) for x in ("ls_arm();", "S.local = local_pad();", "ls_next();", "G.rec[i].data = p;",
                                   "W(PAD_RAW + 2 * i) = p;", "W(PAD_AND + 2 * i) = p;", "W(PAD_OR + 2 * i) = p;",
                                   "G.frames++;", "S.run++;")]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)
        self.assertIn("cb_game_pad(S.seats ? ls_pad_of(i) : (i ? 0 : S.local))", st)
        self.assertIn("L(VBL_LIT) = (unsigned long)&G.frames;", st)

    def test_session_records(self):
        boot = body(hook_src(), "void hook_boot(void)")
        self.assertIn("G.rec[i].id = i < CB_SEATS ? 0x02 : 0xFF;", boot)
        self.assertIn("G.rec[0].data = G.rec[1].data = 0xFFFF;", boot)
        self.assertIn("struct cb_per rec[30];", hook_src())

    def test_fresh_save_is_the_games_unlock(self):
        """The game's own unlock-everything (TTL.BIN 0x0606BB5E): 2 at +0x764, 1 at +0x765, 0x7F at +0x767, every
        bit of +0x768."""
        f = body(hook_src(), "void hook_fresh(void)")
        self.assertTrue(f.index("FRESH_FN();") < f.index("B(GAME + 0x764) = 2;"))
        for x in ("B(GAME + 0x765) = 1;", "B(GAME + 0x767) = 0x7F;", "L(GAME + 0x768) = 0xFFFFFFFFUL;"):
            self.assertIn(x, f)

    def test_addresses(self):
        src = hook_src()
        want = {"GAME_ENTRY": 0x06004000, "SYNC_COOK": 0x06004A70, "SYNC_LIT": 0x06004B0C, "PAD_AND": 0x060472A8,
                "PAD_OR": 0x0604B134, "PAD_RAW": 0x06049E9C, "PAD_COOKED": 0x060473A8, "SGL_PER": 0x06037F84,
                "GAME": 0x0604E770, "VBL_LIT": 0x06073FA4, "VBL_COUNT": 0x06046EF0, "HOOK_END": 0x0605A000,
                "LS_SAVE_AT": 0x06059000}
        for k, v in want.items():
            self.assertEqual(define(src, k), v, k)
        e = src[src.index("_hook_step_entry:"):]
        self.assertEqual(re.findall(r"\.long\s+(0x[0-9A-F]+)", e), ["0x060472A8", "0x060473A8", "0x0604B134"])

    def test_save(self):
        src = hook_src()
        self.assertIn("#define LS_SAVE_MAX  0x658", src)
        self.assertIn("#define SAVE_STAGE ((struct ls_save *)0x002FC000)", src)
        boot = body(src, "void hook_boot(void)")
        self.assertLess(boot.index("ls_save_copy("), boot.index("zero((unsigned long *)0x00200000"))

    def test_lsnet_knobs(self):
        src = hook_src()
        self.assertIn("#define LS_DROP_RESETS", src)
        self.assertNotIn("LS_NO_GUARD", src)
        self.assertNotIn("LS_KEEPALIVE", src)

    def test_a_reset_returns_through_aethers_guard(self):
        """A+B+C+Start's leave (the helper's RESET) and a lost call take Aether's quick return, keeping the call."""
        self.assertNotIn("#define LS_NO_GUARD", hook_src())
        lst = HERE / "build" / "hook.lst"
        if not lst.exists():
            self.skipTest("no build/hook.lst (./build.sh)")
        self.assertIn("jmp", lst.read_text().split("<_ls_sysres>:")[1].split("\n\n")[0])

    def test_hook_home(self):
        ld = (HERE / "hook.ld").read_text()
        self.assertIn(". = 0x0604F750;", ld)
        self.assertIn("_bss_max = 0x06059000;", ld)
        self.assertEqual(A00 + 309072, 0x0604F750)
        self.assertLessEqual(0x06059000 + 8 + 36 + 0x658, 0x0605A000)

    def test_igr_ranges_covers_this_hook(self):
        self.assertIn('"cotton-boomerang"', (REPO / "patches" / "common" / "tests" / "test_igr_ranges.py").read_text())


def retail_root(cue):
    sys.path.insert(0, str(REPO))
    from mkdisc import Track, parse_cue, records
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    n = len(t1.data) // 2352
    return t1, {r[1]: t1.extent(r[2], r[3]) for r in records(t1, *root) if not r[4] and r[2] < n}


def u32(b, a):
    return struct.unpack(">I", b[a - A00:a - A00 + 4])[0]


def u16(b, a):
    return struct.unpack(">H", b[a - A00:a - A00 + 2])[0]


@unittest.skipUnless(os.environ.get("CB_CUE"), "needs CB_CUE (the Redump image)")
class Retail(unittest.TestCase):
    """The patch table against the retail A00.BIN."""

    @classmethod
    def setUpClass(cls):
        cls.t1, cls.files = retail_root(os.environ["CB_CUE"])
        cls.k = cls.files["A00.BIN"]

    def test_stock_words(self):
        src = hook_src()
        for at in lits(src, "per_lits"):
            self.assertEqual(u32(self.k, at), 0x06037F84, hex(at))
        for at in lits(src, "tbl_lits"):
            self.assertEqual(u32(self.k, at), 0x06000354, hex(at))
        self.assertEqual(u32(self.k, 0x06022E8C), 0x06000358)
        self.assertEqual([u16(self.k, 0x06004A70 + 2 * i) for i in range(3)], [0xD526, 0xD627, 0xD727])
        self.assertEqual(u32(self.k, 0x06004B0C), 0x060472A8)
        self.assertEqual(u32(self.k, 0x06004300), 0x06018A50)

    def test_each_word_has_one_reader(self):
        """SYNC_LIT is read only by SYNC_COOK; the BIOS BUP table and SGL's records are named nowhere else."""
        k = self.k
        refs = [A00 + o for o in range(0, len(k) - 1, 2) if u16(k, A00 + o) >> 12 == 0xD and
                ((A00 + o) & ~3) + 4 + (u16(k, A00 + o) & 0xFF) * 4 == 0x06004B0C]
        self.assertEqual(refs, [0x06004A70])
        src = hook_src()
        for v, want in ((0x06000354, lits(src, "tbl_lits")), (0x06000358, [0x06022E8C]),
                        (0x06037F84, lits(src, "per_lits") + [0x06037B58])):
            self.assertEqual([A00 + o for o in range(0, len(k) - 3, 4) if u32(k, A00 + o) == v], want, hex(v))

    def test_stage_vblank_parity(self):
        """Every stage overlay holds the same object code at VBL_LIT (loaded at 0x0605A000)."""
        for n in range(1, 8):
            st = self.files["ST%d.BIN" % n]
            o = 0x06073FA4 - 0x0605A000
            self.assertEqual(struct.unpack(">I", st[o:o + 4])[0], 0x06046EF0, n)
            self.assertEqual(st[o - 0x4A:o - 0x48] + st[o - 0x46:o - 0x44], bytes.fromhex("d112c901"), n)

    def test_save(self):
        k = self.k
        self.assertEqual(k[0x06018DD8 - A00:0x06018DD8 - A00 + 12], b"COTTONBMDAT\0")
        self.assertEqual(u16(k, 0x0601901A), 0x658)

    def test_ip(self):
        ip = b"".join(self.t1.user(n) for n in range(16))
        self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x1800)
        self.assertEqual(struct.unpack(">I", ip[0xFAC:0xFB0])[0], 0x06004000)
        self.assertEqual(ip[0x60:0x70], b"COTTON-BOOMERANG")


class Builder(unittest.TestCase):
    """mkcb.py and mkonline.py's entry, against hook.c."""

    def test_only_the_redump_track01(self):
        sys.path.insert(0, str(HERE))
        import mkcb
        mkcb.check_source("b84b0a35d3e4dec786862cb12e7a36bd")
        for md5 in ("b84b0a35" + "0" * 24, "0" * 32):
            with self.assertRaises(SystemExit):
                mkcb.check_source(md5)

    def test_builder_matches_the_hook(self):
        sys.path.insert(0, str(HERE))
        import mkcb
        src = hook_src()
        self.assertEqual(mkcb.SAVE_ADDR, define(src, "LS_SAVE_AT"))
        self.assertEqual(mkcb.SAVE_MAX, 0x658)
        self.assertEqual(mkcb.HOOK_BASE, 0x0604F750)
        self.assertEqual(mkcb.FRESH, 0x06018A50)
        self.assertIn("#define FRESH_FN   ((void (*)(void))0x06018A50)", src)

    def test_mkonline_entry(self):
        sys.path.insert(0, str(REPO))
        import mkonline
        g = mkonline.GAMES["SBCOTTON"]
        self.assertEqual(g.md5, "b84b0a35d3e4dec786862cb12e7a36bd")
        self.assertEqual(g.patch[0], "cotton-boomerang/mkcb.py")
        self.assertTrue(g.retail)
        self.assertEqual(g.name, "Cotton Boomerang (Aether)")
        args = dict(zip(g.args[::2], g.args[1::2]))
        self.assertEqual(args["--save"], "COTTONBM_ON:002FC000:658")
        m = re.search(r"#define MAILBOX\s+\(\(volatile unsigned long \*\)(0x[0-9A-F]+)\)", hook_src())
        self.assertEqual(int(args["--mailbox"], 16) - 4, int(m.group(1), 16))
        self.assertEqual(mkonline.TITLES["SBCOTTON"], "COTTON BOOMERANG")
        self.assertIn(("COTTON BOOMERANG", 2, sb.K_LOCKSTEP, 2, 6), sb.ROOM_GAMES)
        self.assertEqual(sb.ROOM_GAME_IDS[int(mkonline.MATCH_IDS["SBCOTTON"], 16)], "COTTON BOOMERANG")


@unittest.skipUnless(os.environ.get("CB_CUE") and os.environ.get("CB_DISC"),
                     "needs CB_CUE (the Redump image) and CB_DISC (mkonline.py's SBCOTTON)")
class Disc(unittest.TestCase):
    """The built disc against the retail one and this hook build."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(REPO))
        from mkdisc import Track, find, parse_cue, records
        cls.records, cls.find = staticmethod(records), staticmethod(find)
        cue = Path(os.environ["CB_DISC"]).resolve()
        cls.cue = cue
        cls.files = parse_cue(cue)
        cls.t = Track(cue.parent / cls.files[0])
        p = cls.t.user(16)
        cls.root = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
        cls.sym = dict((w[2], int(w[0], 16)) for w in (ln.split() for ln in (HERE / "build" / "hook.sym")
                                                        .read_text().splitlines()) if len(w) == 3)
        cls.rt1, cls.retail = retail_root(os.environ["CB_CUE"])

    def file(self, name, d=None):
        return self.t.extent(*self.find(self.t, *(d or self.root), name)[2:4])

    def test_cbip_is_the_retail_ip_grown(self):
        ip = self.file("CBIP.BIN")
        retail = b"".join(self.rt1.user(n) for n in range(16))
        self.assertEqual(len(ip), 0x2000)
        self.assertFalse(any(ip[0x1800:]))
        self.assertEqual(struct.unpack(">I", ip[0xFAC:0xFB0])[0], self.sym["_hook_boot"])
        self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x2000)
        diff = [o for o in range(0x1800) if ip[o] != retail[o]]
        self.assertEqual(diff, [o for o in list(range(0xE0, 0xE4)) + list(range(0xFAC, 0xFB0)) if ip[o] != retail[o]])

    def test_a00_is_the_retail_one_with_the_hook(self):
        a = self.file("A00.BIN")
        k = self.retail["A00.BIN"]
        hook = (HERE / "build" / "hook.bin").read_bytes()
        self.assertEqual(a[len(k):], hook)
        diff = [o for o in range(len(k)) if a[o] != k[o]]
        name = list(range(0x14DD8 + 8, 0x14DD8 + 11))          # COTTONBM "DAT" -> "_ON"
        fresh = [o for o in range(0x300, 0x304) if a[o] != k[o]]
        self.assertEqual(diff, sorted([o for o in name if a[o] != k[o]] + fresh))
        self.assertEqual(a[0x14DD8:0x14DE4], b"COTTONBM_ON\0")
        self.assertEqual(struct.unpack(">I", a[0x300:0x304])[0], self.sym["_hook_fresh"])

    def test_boot_ip_is_the_loaders(self):
        sysip = b"".join(self.t.user(n) for n in range(16))
        self.assertEqual(sysip[0x40:0x48], b"JTUBKAEL")
        self.assertEqual(struct.unpack(">I", sysip[0xF0:0xF4])[0], 0x00280000)

    def test_game_files_are_stock(self):
        gd = self.find(self.t, *self.root, "COTTON")[2:4]
        for d in (self.root, gd):
            for name, data in self.retail.items():
                if name != "A00.BIN":
                    self.assertEqual(self.file(name, d), data, name)
            self.assertEqual(self.file("A00.BIN", d), self.file("A00.BIN"))
        self.assertEqual(next(r for r in self.records(self.t, *gd) if r[1] not in (".", ".."))[1], "A00.BIN")
        names = [r[1] for r in self.records(self.t, *self.root)]
        self.assertEqual(names[2], "0")
        self.assertLessEqual(len(names), 240)            # the game's GFS directory table

    def test_sega_wrn_keeps_its_place_in_the_audio_track(self):
        n_old = len(self.rt1.data) // 2352
        n_new = len(self.t.data) // 2352
        old = self.find(self.rt1, *retail_root_dir(self.rt1), "SEGA_WRN.DA")
        for d in (self.root, self.find(self.t, *self.root, "COTTON")[2:4]):
            new = self.find(self.t, *d, "SEGA_WRN.DA")
            self.assertEqual((new[2] - n_new, new[3]), (old[2] - n_old, old[3]))

    def test_audio_tracks_untouched(self):
        src = Path(os.environ["CB_CUE"]).resolve()
        from mkdisc import parse_cue
        srcf = parse_cue(src)
        self.assertEqual(len(srcf), len(self.files))
        for a, b in zip(srcf[1:], self.files[1:]):
            self.assertEqual(hashlib.md5((src.parent / a).read_bytes()).hexdigest(),
                             hashlib.md5((self.cue.parent / b).read_bytes()).hexdigest())

    def test_the_helper_takes_it(self):
        r = sb.read_disc(str(self.cue))
        self.assertEqual(r[1], "COTTON BOOMERANG")
        self.assertEqual(sb.game_seats(r[1], r[0])[:3], (2, sb.K_LOCKSTEP, 2))


def retail_root_dir(t1):
    pvd = t1.user(16)
    return struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]


if __name__ == "__main__":
    unittest.main()
