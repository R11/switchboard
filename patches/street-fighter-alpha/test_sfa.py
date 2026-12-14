#!/usr/bin/env python3
"""The hook's rules (host_test.c over sfa_logic.h), its source rules, mksfa.py and the built disc.

  /usr/bin/python3 -m unittest -v test_sfa          (from patches/street-fighter-alpha; needs a host cc)
  SFA_CUE="Street Fighter Alpha - Warriors' Dreams (USA).cue" SFA_DISC="OUT/AetherOnlineGames/.../x.cue" \\
      /usr/bin/python3 -m unittest -v test_sfa      (+ the retail files and the built disc)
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
REPO = Path(os.environ.get("SFA_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

SRC = {"host_test.c": HERE, "sfa_logic.h": HERE}
START, ABCS = 0x0800, 0x0F00
EXE_BASE, BACKUP_BASE = 0x06008000, 0x06070000


def wire_of(typ, size, hi, lo):
    """The model: a peripheral entry as this console's wire pad, active high: nothing unless it is a pad the game's cook
    takes (type 0 size 2, type 0x10 size 5); the low three bits never; Up and Down together keep Up."""
    if not ((typ, size) in ((0, 2), (0x10, 5))):
        return 0
    v = ~(hi << 8 | lo) & 0xFFF8
    if v & 0x3000 == 0x3000:
        v &= ~0x2000
    return v


def game_of(pad):
    """A bundle pad as the game's held word: the helper's markers are an idle pad; A+B+C+Start loses Start."""
    if pad in (0xFFFF, 0xFFFE):
        return 0
    if pad & ABCS == ABCS:
        pad &= ~START & 0xFFFF
    return pad & 0xFFF8


def block_of(w, pad):
    """The cook's four words (0x0600F9FC): held, the step before, pressed, released."""
    return [pad, w[0], pad & ~w[0] & 0xFFFF, w[0] & ~pad & 0xFFFF]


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
    ents = [(0, 2, 0xFF, 0xFF), (0, 2, 0xFB, 0xFF), (0, 2, 0xF0, 0xFF), (0, 2, 0x0F, 0xFF), (0, 2, 0x00, 0x07),
            (0, 2, 0xFF, 0xF8), (0, 2, 0xCF, 0xFF), (0, 2, 0xDF, 0xFF), (0, 2, 0xEF, 0xFF), (0, 2, 0, 0),
            (0x10, 5, 0xFB, 0x7F), (0x10, 5, 0x0F, 0xFF), (0xF0, 0, 0, 0), (0, 0, 0, 0), (0x10, 2, 0, 0),
            (0, 5, 0, 0), (0xE1, 2, 0, 0), (0, 2, 0xFF, 0x7F)]
    for e in ents:
        out.append(("wire", "wire %x %x %x %x" % e, "%04x" % wire_of(*e)))
    pads = [0, 0xFFFF, 0xFFFE, 0x0F00, 0x0F80, 0x0E00, 0x0B00, 0x0700, 0x0807, 0x0005, 0x8400, 0xFFF8, 0xFFFD,
            0x0F07, 0x4000, 0x0008, 0x0800]
    for p in pads:
        out.append(("game", "game %x" % p, "%04x" % game_of(p)))
    for w, p in (([0, 0, 0, 0], 0x0400), ([0x0400, 0, 0x0400, 0], 0x0400), ([0x0400, 0x0400, 0, 0], 0x0600),
                 ([0x0600, 0x0400, 0x0200, 0], 0), ([0xF0F0, 0x1234, 0x5678, 0x9ABC], 0x0F0F),
                 ([0x8000, 0x8000, 0, 0], 0x8000)):
        out.append(("block", "block %x %x %x %x %x" % (tuple(w) + (p,)), " ".join("%04x" % x for x in block_of(w, p))))
    for seed, n in ((0x4C530202, 2), (0x4C530102, 1), (0x4C530302, 0), (0x4C530002, 0), (0x4C530201, 0),
                    (0x12340202, 0), (0, 0)):
        out.append(("seats", "seats %x" % seed, str(n)))
    return out


CASES = sorted({c for c, _, _ in plan()} | {"check"})
CHECKS = ("check 100 1234 ffffffff", "check 101 1234 ffffffff", "check 100 1235 ffffffff",
          "check 100 1234 fffffffe", "check 100 1234 ffffffff")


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
    if len(c) != 5 or len(set(c[:4])) != 4 or c[0] != c[4]:
        bad["check"] = ("check", "four distinct words, the same twice", c)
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


class Source(unittest.TestCase):
    """hook.c's rules that the host build cannot run."""

    def test_offline_patches_nothing(self):
        """No START seed: hook_boot patches nothing, keeps no save and zeroes no game RAM."""
        boot = body(hook_src(), "void hook_boot(void)")
        self.assertIn("if (S.seats && patch_game())\n        S.seats = 0;", boot)
        self.assertEqual(hook_src().count("patch_game()"), 1)
        at = [boot.find(x) for x in ("ls_take_seed(", "hook_bup_tbl = BIOS_BUP_TBL;", "LS_SAVE->magic = 0;",
                                     "patch_game()", "if (S.seats) {", "ls_save_copy(", "LS_JMP(GAME_ENTRY)")]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)

    def test_patch_checks_every_word_before_writing(self):
        pg = body(hook_src(), "static unsigned long patch_game(void)")
        first_write = pg.index(") =")
        for x in ("!= FRAME_WAIT", "!= 0xB2D1"):
            self.assertLess(pg.index(x), first_write, x)
        self.assertIn("W(COOK_CALL) = 0x0009;", pg)
        self.assertIn("L(LOOP_LIT) = (unsigned long)hook_step;", pg)

    def test_step(self):
        st = body(hook_src(), "void hook_step(void)")
        at = [st.find(x) for x in ("((void (*)(void))FRAME_WAIT)();", "if (L(SCENE) != SCENE_RUN) {",
                                   "((void (*)(void))COOK)();", "L(FRAMES) = 0;", "W(RNG) = (unsigned short)G.seed;",
                                   "ls_arm();", "while (B(CDDA_BUSY))", "S.local = local_pad();", "ls_next();",
                                   "B(b + 2) = (unsigned char)i;",
                                   "sfa_block((sfa_u16 *)(b + 4), sfa_game_pad(ls_pad_of(i)));", "LS_SNAP();",
                                   "S.run++;")]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)

    def test_fresh_save_is_unlocked(self):
        """BACKUP.Z's no-save defaults end in hook_fresh: the four flags the save keeps at +76..+79 on, then the
        game's own tail call."""
        f = body(hook_src(), "void hook_fresh(long a)")
        self.assertIn("B(UNLOCK_MODE) = 1;", f)
        self.assertIn("B(UNLOCK_CHARS) = B(UNLOCK_CHARS + 1) = B(UNLOCK_CHARS + 2) = 1;", f)
        self.assertTrue(f.index("= 1;") < f.index("((void (*)(long))FRESH_NEXT)(a);"))

    def test_addresses(self):
        src = hook_src()
        want = {"GAME_ENTRY": 0x0600D000, "LOOP_LIT": 0x0600F2CC, "FRAME_WAIT": 0x0601026C, "COOK_CALL": 0x0600F15E,
                "COOK": 0x0600F704, "PER_DATA": 0x06039298, "PER_INFO": 0x0603929C, "BLOCK": 0x06039498,
                "FRAMES": 0x06036120, "SCENE": 0x06056630, "SCENE_RUN": 8, "RNG": 0x0603613C,
                "CDDA_BUSY": 0x06055E6C, "UNLOCK_MODE": 0x0600CC35, "UNLOCK_CHARS": 0x0600CC3C,
                "FRESH_NEXT": 0x0601507C, "LS_SAVE_AT": 0x06057800}
        for k, v in want.items():
            m = re.search(r"#define %s\s+(0x[0-9A-F]+|\d+)\b" % k, src)
            self.assertEqual(int(m.group(1), 0), v, k)

    def test_save(self):
        src = hook_src()
        self.assertIn("#define LS_SAVE_MAX  0x7D4", src)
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
        self.assertIn(". = 0x060567E0;", ld)
        self.assertIn("_bss_max = 0x06057600;", ld)
        self.assertEqual(EXE_BASE + 321499 + 5, 0x060567E0)
        self.assertEqual(0x06057800 + 8 + 36 + 0x7D4, 0x06058000)     # GMAIN.Z's base

    def test_igr_ranges_covers_this_hook(self):
        self.assertIn('"street-fighter-alpha"', (REPO / "patches" / "common" / "tests" / "test_igr_ranges.py")
                      .read_text())


def retail_root(cue):
    sys.path.insert(0, str(REPO))
    from mkdisc import Track, parse_cue, records
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    return t1, {r[1]: t1.extent(r[2], r[3]) for r in records(t1, *root) if not r[4]}


def u32(b, base, a):
    return struct.unpack(">I", b[a - base:a - base + 4])[0]


def u16(b, base, a):
    return struct.unpack(">H", b[a - base:a - base + 2])[0]


def pc_readers(b, base, lit):
    """Every mov.l @(disp,pc) in b that reads the word at lit."""
    return [base + o for o in range(0, len(b) - 1, 2) if b[o] >> 4 == 0xD and
            ((base + o) & ~3) + 4 + b[o + 1] * 4 == lit]


@unittest.skipUnless(os.environ.get("SFA_CUE"), "needs SFA_CUE (the Redump image)")
class Retail(unittest.TestCase):
    """The patch table against the retail files."""

    @classmethod
    def setUpClass(cls):
        cls.t1, cls.files = retail_root(os.environ["SFA_CUE"])
        cls.k = cls.files["1STREAD.PRG"]
        cls.b = cls.files["BACKUP.Z"]

    def test_stock_words(self):
        k = self.k
        self.assertEqual(u32(k, EXE_BASE, 0x0600F2CC), 0x0601026C)
        self.assertEqual(u16(k, EXE_BASE, 0x0600F15E), 0xB2D1)              # bsr 0x0600F704
        self.assertEqual(0x0600F15E + 4 + 0x2D1 * 2, 0x0600F704)
        self.assertEqual(u16(k, EXE_BASE, 0x0600D000), 0xD002)              # the entry's mov.l (stack 0x06008800)
        self.assertEqual(u16(k, EXE_BASE, 0x06017B8E), 0x856A)              # the RNG reads its word at +0x14 ...
        self.assertEqual(u32(k, EXE_BASE, 0x06017BBC), 0x06036128)          # ... of 0x06036128

    def test_each_word_has_one_reader(self):
        """LOOP_LIT is read only by the main loop's call; the scene's table is the boot task's."""
        self.assertEqual(pc_readers(self.k, EXE_BASE, 0x0600F2CC), [0x0600F158])
        self.assertEqual(pc_readers(self.b, BACKUP_BASE, 0x060702CC), [0x060702B6])

    def test_backup(self):
        b = self.b
        self.assertEqual(b[0x060720C8 - BACKUP_BASE:0x060720C8 - BACKUP_BASE + 12], b"SF_ALPHA_00\0")
        self.assertEqual(u32(b, BACKUP_BASE, 0x060702CC), 0x0601507C)
        for a in (0x060700A8, 0x060705E0, 0x060707D8, 0x06070A3C, 0x06071BA8):
            self.assertEqual(u32(b, BACKUP_BASE, a), 0x06000354, hex(a))
        for a in (0x060700C8, 0x06070A2C, 0x06071B98):
            self.assertEqual(u32(b, BACKUP_BASE, a), 0x06000358, hex(a))

    def test_ip(self):
        ip = b"".join(self.t1.user(n) for n in range(16))
        self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x1800)
        self.assertEqual(struct.unpack(">I", ip[0xF0:0xF4])[0], 0x06008000)
        self.assertEqual(struct.unpack(">I", ip[0xF64:0xF68])[0], 0x0600D000)
        self.assertEqual(ip[0x60:0x70], b"STREET FIGHTER  ")


class Builder(unittest.TestCase):
    """mksfa.py and mkonline.py's entry, against hook.c."""

    def test_only_the_redump_track01(self):
        sys.path.insert(0, str(HERE))
        import mksfa
        mksfa.check_source("bdc3ac318f0b249b07399d7a7c4eeea4")
        for md5 in ("bdc3ac31" + "0" * 24, "0" * 32):
            with self.assertRaises(SystemExit):
                mksfa.check_source(md5)

    def test_builder_matches_the_hook(self):
        sys.path.insert(0, str(HERE))
        import mksfa
        src = hook_src()
        self.assertEqual(mksfa.SAVE_ADDR, define(src, "LS_SAVE_AT"))
        self.assertEqual(mksfa.SAVE_MAX, 0x7D4)
        self.assertEqual(mksfa.HOOK_BASE, 0x060567E0)
        self.assertEqual(mksfa.FRESH_NEXT, define(src, "FRESH_NEXT"))
        self.assertEqual(mksfa.GAME_ENTRY, define(src, "GAME_ENTRY"))

    def test_mkonline_entry(self):
        sys.path.insert(0, str(REPO))
        import mkonline
        g = mkonline.GAMES["SBSFA"]
        self.assertEqual(g.md5, "bdc3ac318f0b249b07399d7a7c4eeea4")
        self.assertEqual(g.patch[0], "street-fighter-alpha/mksfa.py")
        self.assertTrue(g.retail)
        self.assertEqual(g.name, "Street Fighter Alpha (Aether)")
        args = dict(zip(g.args[::2], g.args[1::2]))
        self.assertEqual(args["--save"], "SF_ALPHA_ON:002FC000:7D4")
        m = re.search(r"#define MAILBOX\s+\(\(volatile unsigned long \*\)(0x[0-9A-F]+)\)", hook_src())
        self.assertEqual(int(args["--mailbox"], 16) - 4, int(m.group(1), 16))
        self.assertEqual(mkonline.TITLES["SBSFA"], "STREET FIGHTER ALPHA")
        self.assertIn(("STREET FIGHTER ALPHA", 2, sb.K_LOCKSTEP, 2, 6), sb.ROOM_GAMES)
        self.assertEqual(sb.ROOM_GAME_IDS[int(mkonline.MATCH_IDS["SBSFA"], 16)], "STREET FIGHTER ALPHA")
        self.assertIn("STREET FIGHTER ALPHA", sb.TITLE_START)


@unittest.skipUnless(os.environ.get("SFA_CUE") and os.environ.get("SFA_DISC"),
                     "needs SFA_CUE (the Redump image) and SFA_DISC (mkonline.py's SBSFA)")
class Disc(unittest.TestCase):
    """The built disc against the retail one and this hook build."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(REPO))
        from mkdisc import Track, find, parse_cue, records
        cls.records, cls.find = staticmethod(records), staticmethod(find)
        cue = Path(os.environ["SFA_DISC"]).resolve()
        cls.cue = cue
        cls.files = parse_cue(cue)
        cls.t = Track(cue.parent / cls.files[0])
        p = cls.t.user(16)
        cls.root = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
        cls.sym = dict((w[2], int(w[0], 16)) for w in (ln.split() for ln in (HERE / "build" / "hook.sym")
                                                        .read_text().splitlines()) if len(w) == 3)
        cls.rt1, cls.retail = retail_root(os.environ["SFA_CUE"])

    def file(self, name, d=None):
        return self.t.extent(*self.find(self.t, *(d or self.root), name)[2:4])

    def test_sfaip_is_the_retail_ip_grown(self):
        ip = self.file("SFAIP.BIN")
        retail = b"".join(self.rt1.user(n) for n in range(16))
        self.assertEqual(len(ip), 0x2000)
        self.assertFalse(any(ip[0x1800:]))
        self.assertEqual(struct.unpack(">I", ip[0xF64:0xF68])[0], self.sym["_hook_boot"])
        self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x2000)
        diff = [o for o in range(0x1800) if ip[o] != retail[o]]
        self.assertEqual(diff, [o for o in list(range(0xE0, 0xE4)) + list(range(0xF64, 0xF68)) if ip[o] != retail[o]])

    def test_1stread_is_the_retail_one_with_the_hook(self):
        a = self.file("1STREAD.PRG")
        k = self.retail["1STREAD.PRG"]
        hook = (HERE / "build" / "hook.bin").read_bytes()
        self.assertEqual(a[:len(k)], k)
        self.assertEqual(a[len(k):], bytes(5) + hook)

    def test_backup_is_the_retail_one_with_its_words(self):
        a, k = self.file("BACKUP.Z"), self.retail["BACKUP.Z"]
        self.assertEqual(len(a), len(k))
        name = 0x060720C8 - BACKUP_BASE
        self.assertEqual(a[name:name + 12], b"SF_ALPHA_ON\0")
        want = {o - BACKUP_BASE: self.sym["_hook_bup_tbl"] for o in (0x060700A8, 0x060705E0, 0x060707D8, 0x06070A3C,
                                                                     0x06071BA8)}
        want.update({o - BACKUP_BASE: self.sym["_hook_bup_init_ptr"] for o in (0x060700C8, 0x06070A2C, 0x06071B98)})
        want[0x060702CC - BACKUP_BASE] = self.sym["_hook_fresh"]
        for o, v in want.items():
            self.assertEqual(struct.unpack(">I", a[o:o + 4])[0], v, hex(o))
        words = set(o + i for o in want for i in range(4))
        diff = [o for o in range(len(k)) if a[o] != k[o]]
        self.assertEqual([o for o in diff if o not in words], [o for o in range(name + 8, name + 11) if a[o] != k[o]])

    def test_boot_ip_is_the_loaders(self):
        sysip = b"".join(self.t.user(n) for n in range(16))
        self.assertEqual(sysip[0x40:0x48], b"JTUBKAEL")
        self.assertEqual(struct.unpack(">I", sysip[0xF0:0xF4])[0], 0x00280000)

    def test_game_files_are_stock(self):
        gd = self.find(self.t, *self.root, "SFA")[2:4]
        for d in (self.root, gd):
            for name, data in self.retail.items():
                if name not in ("1STREAD.PRG", "BACKUP.Z"):
                    self.assertEqual(self.file(name, d), data, name)
            self.assertEqual(self.file("1STREAD.PRG", d), self.file("1STREAD.PRG"))
            ending = self.find(self.t, *d, "ENDING")
            self.assertTrue(ending[4])
        self.assertEqual(next(r for r in self.records(self.t, *gd) if r[1] not in (".", ".."))[1], "1STREAD.PRG")
        names = [r[1] for r in self.records(self.t, *self.root)]
        self.assertEqual(names[2:4], ["0", "SFA"])
        self.assertLessEqual(len(names), 255)            # the game's GFS directory table

    def test_ending_keeps_its_files(self):
        e = self.find(self.t, *self.root, "ENDING")
        re_ = self.find(self.rt1, *retail_root_dir(self.rt1), "ENDING")
        self.assertEqual(e[2:4], re_[2:4])
        for r in self.records(self.rt1, *re_[2:4]):
            if r[1] not in (".", ".."):
                self.assertEqual(self.t.extent(*self.find(self.t, *e[2:4], r[1])[2:4]),
                                 self.rt1.extent(r[2], r[3]), r[1])

    def test_audio_tracks_untouched(self):
        src = Path(os.environ["SFA_CUE"]).resolve()
        from mkdisc import parse_cue
        srcf = parse_cue(src)
        self.assertEqual(len(srcf), len(self.files))
        for a, b in zip(srcf[1:], self.files[1:]):
            self.assertEqual(hashlib.md5((src.parent / a).read_bytes()).hexdigest(),
                             hashlib.md5((self.cue.parent / b).read_bytes()).hexdigest())

    def test_the_helper_takes_it(self):
        r = sb.read_disc(str(self.cue))
        self.assertEqual(r[1], "STREET FIGHTER ALPHA")
        self.assertEqual(sb.game_seats(r[1], r[0])[:3], (2, sb.K_LOCKSTEP, 2))


def retail_root_dir(t1):
    pvd = t1.user(16)
    return struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]


if __name__ == "__main__":
    unittest.main()
