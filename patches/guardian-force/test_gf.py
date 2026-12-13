#!/usr/bin/env python3
"""The hook's logic against the kernel's own pad read and latch and the helper's encoders (helper/sbhelper.py), the
session save (lssave.h), hook.c's rules, and the built discs.

  /usr/bin/python3 -m unittest -v test_gf        (from patches/guardian-force; needs a host cc)
  GF_CUE="Guardian Force (Japan).cue" GF_LIB=<Sega's XBAND files> ./build.sh && /usr/bin/python3 -m unittest -v test_gf
                                                  (+ the stock executables and both discs mkgf.py makes)
  /usr/bin/python3 prove_fail.py                  (every mutation must fail its case)

host_test.c is built from gf_logic.h, ../common/lsnet.h and ../common/lssave.h with the host cc and fed one script per
case. The stock read and latch below are 0x0601E0A8's and 0x06016A20's, read from the disassembly (NOTES.md, Pad read);
the Disc case checks the latch's bytes are still those."""

import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "helper"))
sys.path.insert(0, str(HERE))
import sbhelper as sb  # noqa: E402

W = 2
CUE = os.environ.get("GF_CUE")
LIB = os.environ.get("GF_LIB")
SAVE = 0x1D0
LATCH_CODE = "d552d653d753e800e4026083025d036d7802017d223a213a221b622d6137212962272239212b0615d14b011d384707158feb0515"


def stock_word(rec_id, data):
    """0x0601E0A8 on a player's record: its data word if a digital pad (id 0x02), else 0xFFFF (no buttons)."""
    return data if rec_id == 0x02 else 0xFFFF


def stock_latch(down, up, last):
    """0x06016A2A-0x06016A46, instruction by instruction: r2 = down ^ last; r1 = up ^ last; r2 |= r1 (extu.w);
    r1 = ~last & r2; r2 = ~r2 & last; the frame's pad r1 | r2."""
    r2 = (down ^ last) | (up ^ last)
    r2 &= 0xFFFF
    r1 = ~last & r2
    r2 = ~r2 & last
    return (r1 | r2) & 0xFFFF


def hsum(b):
    s = 0
    for v in b:
        s = (s * 31 + v) & 0xFFFFFFFF
    return s


SRC_DIR = HERE                      # where host_test.c and gf_logic.h are built from (prove_fail.py's copies)


def run_host(script):
    exe = Path(tempfile.mkdtemp(prefix="gf-host-")) / "ht"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-I", str(HERE.parent / "common"), "-o", str(exe),
                    str(SRC_DIR / "host_test.c")], check=True, cwd=str(SRC_DIR))
    r = subprocess.run([str(exe)], input=script, capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def plan():
    """[(case, script, check(lines) -> None or a failure)]."""
    rng = random.Random(7)
    cases = []

    datas = list(range(0x10000)) if os.environ.get("GF_ALL") else \
        [rng.randrange(0x10000) for _ in range(3000)] + [0xFFFF, 0x0000, 0xFFF7, 0x0FFF]
    ids = [0x02, 0x02, 0x16, 0xFF, 0xE1, 0x00, 0x16, 0x02]
    recs = [(ids[k % len(ids)], d) for k, d in enumerate(datas)] + [(2, 0x0000), (0x16, 0x0001), (2, 0x0007),
                                                                     (0x16, 0xFFFF)]
    cmds = ["rec %x %x" % r for r in recs]

    def pad_check(lines):
        it = iter(lines)
        for i, d in recs:
            w = int(next(it), 16)
            g = int(next(it), 16)
            if w in (0xFFFF, 0xFFFE) or w & 7:
                return "record %02x %04x goes up as %04x (a helper marker, or bits 0-2 set)" % (i, d, w)
            want = stock_word(2 if i == 0x16 else i, d)        # a 3D pad's buttons go up too: the stock read drops it
            if g != want | 7:
                return "record %02x %04x: hook %04x, stock %04x" % (i, d, g, want)
        return None
    cases.append(("padmap", cmds, pad_check))

    trip = [(rng.randrange(0x10000), rng.randrange(0x10000), rng.randrange(0x10000)) for _ in range(1500)]
    trip += [(c, c, rng.randrange(0x10000)) for c in (rng.randrange(0x10000) for _ in range(500))]

    def latch_check(lines):
        for (d, u, s), got in zip(trip, lines):
            if int(got, 16) != stock_latch(d, u, s):
                return "latch %04x %04x %04x: model %04x, stock %04x" % (d, u, s, int(got, 16), stock_latch(d, u, s))
            if d == u and int(got, 16) != d:
                return "with all three words %04x the latch gives %s (last %04x)" % (d, got, s)
        return None if len(lines) == len(trip) else "%d answers" % len(lines)
    cases.append(("latch", ["latch %x %x %x" % t for t in trip], latch_check))

    steps = [(rng.choice((0x02, 0x16)), rng.randrange(0x10000)) for _ in range(40)]

    def up_check(lines):
        it = iter(lines)
        if next(it) != "2":
            return "the seed did not give two seats"
        p = sb.LsUpParser(W)
        for k, (i, d) in enumerate(steps):
            got = p.feed(bytes.fromhex(next(it)))
            want = (~d & 0xFFF8)
            if len(got) != 1 or got[0][0] != k & 0xFF or got[0][1] != want:
                return "step %d: up packets %r, want run %d pad %04x" % (k, got, k & 0xFF, want)
        return None
    cases.append(("wire", ["seats"] + ["step %x %x" % s for s in steps], up_check))

    rows, prev, data = [], bytes(4), b""
    for f in range(200):
        pads = [rng.choice([0, 0xFFFF, 0xFFFE, rng.randrange(0x10000) & 0xFFF8, rng.randrange(0x10000)])
                for _ in range(2)]
        row = sb.ls_row(pads, W)
        data += sb.ls_down(f, prev, row, W) if row != prev or not f else sb.ls_span(f, 1)
        prev = row
        rows.append(pads)

    def down_check(lines):
        got = [t for ln in lines[1:] if ln != "ok" for t in ln.split(";") if t]
        if len(got) != len(rows):
            return "%d runs played, %d sent" % (len(got), len(rows))
        for f, (t, pads) in enumerate(zip(got, rows)):
            r, a, b = t.split()
            want = [0xFFFF if p in (0xFFFF, 0xFFFE) else (~p & 0xFFFF) | 7 for p in pads]
            if (int(r), int(a, 16), int(b, 16)) != (f, want[0], want[1]):
                return "run %d: %s, want %04x %04x" % (f, t, want[0], want[1])
        return None
    down = ["seats"] + sum((["rx " + data[k:k + 16].hex(), "take"] for k in range(0, len(data), 16)), [])
    cases.append(("bundle", down, down_check))

    def recs_check(lines):
        w = lines[0].split()
        if w[0] != "24":
            return "a record is %s bytes, SBL's is 0x18" % w[0]
        want = ["02:ffff", "02:ffff"] + ["ff:ffff"] * 28
        return None if w[1:] == want else "a session's records are %s" % w[1:]
    cases.append(("recs", ["recs"], recs_check))

    def cfg_check(lines):
        return None if lines == ["0001 0001 0000 0000 0000 0000"] else "a session's BUP config is %s" % lines
    cases.append(("cfg", ["cfg"], cfg_check))

    checks = [(0x0012, 0x1234, 0x9ABCDEF0), (0x0013, 0x1234, 0x9ABCDEF0), (0x0012, 0x1235, 0x9ABCDEF0),
              (0x0012, 0x1234, 0x9AACDEF0)]

    def check_check(lines):
        vals = [int(x, 16) for x in lines]
        if len(set(vals)) != len(vals):
            return "the check does not tell the index, frames and sum apart: %s" % lines
        if vals[0] != (0x12 << 24 ^ 0x1234 << 8 ^ 0x9ABCDEF0):
            return "the check is %08x" % vals[0]
        return None
    cases.append(("check", ["check %x %x %x" % c for c in checks], check_check))

    staged = bytes((k * 7 + 1) & 0xFF for k in range(SAVE))
    fill = bytes([0x5A]) * SAVE
    save_cmds = ["stage %d 1" % SAVE, "read", "write %d" % SAVE, "read",
                 "stage %d 0" % SAVE, "write %d" % SAVE, "read",
                 "stage 0 1", "read", "stat 0", "stat 1", "stat 2", "write %d" % (SAVE + 1)]

    def save_check(lines):
        want = ["ok", "= 0 %08x" % hsum(staged), "R 4 0;= 0 %d %08x" % (SAVE, hsum(fill)), "= 0 %08x" % hsum(fill),
                "ok", "= 0 %d %08x" % (SAVE, hsum(fill)), "= 0 %08x" % hsum(fill),
                "ok", "= 5 00000000", "= 0 510", "= 1 0", "= 1 0", "= 4 0 00000000"]
        for k, (g, w) in enumerate(zip(lines, want)):
            if g != w:
                return "save step %d (%s): %r, want %r" % (k, save_cmds[k], g, w)
        return None if len(lines) == len(want) else "%d answers, want %d" % (len(lines), len(want))
    cases.append(("save", save_cmds, save_check))
    return cases


def run_case(name, cmds, check):
    try:
        return _run_case(name, cmds, check)
    except subprocess.CalledProcessError as e:
        return "host_test does not build or run: %s" % e


def _run_case(name, cmds, check):
    lines = []
    if name == "padmap":            # each record's wire pad goes back in for its pad word
        wires = run_host("".join(c + "\n" for c in cmds))
        games = run_host("".join("game %s\n" % w for w in wires))
        for w, g in zip(wires, games):
            lines += [w, g]
    else:
        lines = run_host("".join(c + "\n" for c in cmds))
    return check(lines)


def failures(only=None):
    out = []
    for name, cmds, check in plan():
        if only and name not in only:
            continue
        f = run_case(name, cmds, check)
        if f:
            out.append((name, f))
    return out


HOOK_C = HERE / "hook.c"
GAME_TAIL_END = 0x06003308         # a plain boot's 0.BIN writes the IP tail to 0x06003307 (rig, --offline 7200)


def c_func(src, head):
    i = src.find(head)
    if i < 0:
        return ""
    j = src.find("\n}\n", i)
    return src[i:j + 3]


def define(text, name):
    m = re.search(r"^#define %s\s+[^\n]*?(0x[0-9A-Fa-f]+)" % name, text, re.M)
    return int(m.group(1), 16) if m else None


def loader_jump_failures(mk):
    """mkgf.py run: the lockstep layout's system IP reaches LOADER.BIN by its first read and by its own jmp."""
    ns = {"__name__": "mk_under_test", "__file__": str(HERE / "mkgf.py")}
    exec(compile(mk, "mkgf.py", "exec"), ns)
    ip = bytearray(0x1000)
    for off in (ns["IP_FIRST_READ"], ns["IP_JUMP_LIT"]):
        ip[off:off + 4] = struct.pack(">I", ns["GAME_BASE"])
    if "loader_ip" in ns:
        ns["loader_ip"](ip)
    got = [struct.unpack(">I", ip[off:off + 4])[0] for off in (ns["IP_FIRST_READ"], ns["IP_JUMP_LIT"])]
    if got != [ns["LOADER_ADDR"]] * 2:
        return [("loader_jump", "the system IP's first read / jmp go to %08X / %08X, not LOADER.BIN" % tuple(got))]
    if not re.search(r"    if a\.plain:\n        sysip\[:IP_SIZE\] = \w+\n    else:\n        loader_ip\(sysip\)\n", mk):
        return [("loader_jump", "the lockstep layout does not put its system IP through loader_ip")]
    return []


def source_failures(src, mk=None, ld=None, online=None):
    """hook.c's rules that no host run can see: [(rule, what is wrong)]."""
    mk = mk if mk is not None else (HERE / "mkgf.py").read_text()
    ld = ld if ld is not None else (HERE / "hook.ld").read_text()
    online = online if online is not None else (REPO / "mkonline.py").read_text()
    bad = []
    step = c_func(src, "void hook_step(void)")
    order = ["SYNCH();", "arm();", "BOOKKEEP();", "S.local = local_pad();", "ls_next();",
             "g = gf_game_pad(gf_seat_pad(ls_pad_of(i)));", "W(PAD_CUR + 2 * i) = g;", "S.run++;"]
    at = [step.find(o) for o in order]
    if -1 in at or at != sorted(at):
        bad.append(("step_order", "hook_step is out of order: %r" % list(zip(order, at))))
    for need in ("G.rec[i].data = g;", "W(PAD_CUR + 2 * i) = g;", "W(PAD_DOWN + 2 * i) = g;", "W(PAD_UP + 2 * i) = g;"):
        if need not in step:
            bad.append(("step_words", "hook_step does not write %r: the latch would mix in the last frame" % need))
    if not re.search(r"if \(!S\.seats\) \{\s*disarm\(\);\s*return;", step):
        bad.append(("drop_disarms", "a lost call does not disarm"))
    if not re.search(r"if \(S\.seats && !S\.armed\)\s*arm\(\);\s*if \(!S\.armed\)\s*return;", step):
        bad.append(("arming", "the step does not arm once, at the first frame of a session"))
    arm = c_func(src, "static void arm(void)")
    for need in ("gf_recs_init(G.rec);", "hook_per = (unsigned long)G.rec;", "G.idle = L(SGL_IDLE);",
                 "L(SGL_IDLE) = (unsigned long)hook_idle;", "ls_arm();"):
        if need not in arm:
            bad.append(("arming", "arm() does not %r" % need))
    dis = c_func(src, "static void disarm(void)")
    for need in ("L(SGL_IDLE) = G.idle;", "hook_per = L(SBL_PER);", "S.armed = 0;", "S.seats = 0;"):
        if need not in dis:
            bad.append(("disarm", "disarm() does not %r" % need))
    idle = c_func(src, "void hook_idle(void)")
    if not re.search(r"\(\(void \(\*\)\(void\)\)G\.idle\)\(\);\s*ls_rx\(\);", idle):
        bad.append(("idle", "hook_idle does not run SGL's callback and then read the FIFO"))
    for head, pat in (("void hook_vbl_pad(void)", r"if \(!S\.armed\)\s*PAD_READ\(\);"),
                      ("void hook_vbl_book(void)", r"if \(!S\.armed\)\s*BOOKKEEP\(\);"),
                      ("long hook_vbl_reset(void)", r"return S\.armed \? 0 : RESET_CHK\(\);")):
        if not re.search(pat, c_func(src, head)):
            bad.append(("vbl_gated", "%s does not run the stock call only outside a session" % head))
    bi = c_func(src, "static void hook_bup_init(long lib, long work, long cfg)")
    if not re.search(r"if \(LS_SAVE_ON\(\)\)\s*gf_bup_config\(\(volatile gf_u16 \*\)cfg\);", bi):
        bad.append(("bup_config", "hook_bup_init does not give the kernel one internal device in a session"))
    boot = c_func(src, "void hook_boot(void)")
    order = ["zero(bss_start, bss_end, sp);", "ls_take_seed(MAILBOX[1]);", "hook_per = SBL_RECS;",
             "ls_save_copy(", "SAVE_STAGE->magic = 0;", "zero((unsigned long *)GAME_END, (unsigned long *)0x06100000, sp);",
             "zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);", "LS_JMP(GAME_ENTRY);"]
    at = [boot.find(o) for o in order]
    if -1 in at or at != sorted(at):
        bad.append(("boot_order", "hook_boot does not take the save, clear its marker, then zero RAM: %r"
                    % list(zip(order, at))))

    lits = {n: int(s, 16) for _, s, n in re.findall(r"\((0x[0-9A-F]{8}), (0x[0-9A-F]{8}), \"(_\w+)\"\)", mk)}
    for sym, name in (("_hook_step", "SYNCH"), ("_hook_vbl_pad", "PAD_READ"), ("_hook_vbl_book", "BOOKKEEP"),
                      ("_hook_vbl_reset", "RESET_CHK")):
        if lits.get(sym) != define(src, name):
            bad.append(("lits_agree", "mkgf.py's literal for %s does not hold hook.c's %s" % (sym, name)))
    for mkname, cname in (("SBL_RECS", "SBL_RECS"), ("SBL_PER", "SBL_PER"), ("GAME_BASE", "GAME_ENTRY")):
        m = re.search(r"^%s = (0x[0-9A-F]+)" % mkname, mk, re.M)
        if not m or int(m.group(1), 16) != define(src, cname):
            bad.append(("lits_agree", "mkgf.py %s is not hook.c's %s" % (mkname, cname)))

    m = re.search(r"SAVE_ADDR, SAVE_MAX = (0x[0-9A-F]+), (0x[0-9A-F]+)", mk)
    st = re.search(r"^SAVE_STAGE = (0x[0-9A-F]+)", mk, re.M)
    ldmax = re.search(r"_bss_max = (0x[0-9A-F]+);", ld)
    if not m or (int(m.group(1), 16), int(m.group(2), 16)) != (define(src, "LS_SAVE_AT"), define(src, "LS_SAVE_MAX")):
        bad.append(("save_layout", "mkgf.py SAVE_ADDR/SAVE_MAX are not hook.c's LS_SAVE_AT/LS_SAVE_MAX"))
    elif not ldmax or int(ldmax.group(1), 16) != int(m.group(1), 16):
        bad.append(("save_layout", "hook.ld's bss limit is not the shared save"))
    elif int(m.group(1), 16) + 44 + int(m.group(2), 16) > 0x06002800:
        bad.append(("save_layout", "the shared save runs into Aether's stub"))
    sst = re.search(r"#define SAVE_STAGE \(\(struct ls_save \*\)(0x[0-9A-F]+)\)", src)
    spec = "GUARDF_ON:%08X:%X" % (int(st.group(1), 16) if st else 0, define(src, "LS_SAVE_MAX") or 0)
    if not st or not sst or int(sst.group(1), 16) != int(st.group(1), 16) or spec not in online:
        bad.append(("save_layout", "the save's staging address differs between hook.c, mkgf.py and mkonline.py "
                    "(%s)" % spec))
    org = re.search(r"\. = (0x[0-9A-F]+);\s*_hook_start", ld)
    hb = re.search(r"^HOOK_BASE = (0x[0-9A-F]+)", mk, re.M)
    we = re.search(r"^IP_WORK_END = (0x[0-9A-F]+)", mk, re.M)
    if not org or not hb or int(org.group(1), 16) != int(hb.group(1), 16) or \
            not we or int(org.group(1), 16) < max(int(we.group(1), 16), GAME_TAIL_END):
        bad.append(("hook_home", "hook.ld's origin is not mkgf.py's HOOK_BASE, or it is inside the IP's work RAM"))
    bad += loader_jump_failures(mk)
    return bad


class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("cc"):
            raise unittest.SkipTest("no host cc")
        cls.cases = {n: (c, k) for n, c, k in plan()}

    def case(self, name):
        cmds, check = self.cases[name]
        self.assertIsNone(run_case(name, cmds, check))

    def test_padmap_every_record_reaches_the_pad_word_as_the_stock_read_makes_it(self):
        self.case("padmap")

    def test_latch_is_the_kernels_and_three_equal_words_give_that_pad(self):
        self.case("latch")

    def test_wire_each_step_sends_its_pad_for_its_run(self):
        self.case("wire")

    def test_bundle_each_run_gives_both_players_pad_words(self):
        self.case("bundle")

    def test_recs_a_session_shows_two_pads_and_nothing_else(self):
        self.case("recs")

    def test_cfg_a_session_has_one_internal_device(self):
        self.case("cfg")

    def test_check_tells_index_frames_and_sum_apart(self):
        self.case("check")

    def test_save_serves_the_hosts_and_only_the_host_writes(self):
        self.case("save")


class Source(unittest.TestCase):
    def test_hook_c_rules(self):
        self.assertEqual(source_failures(HOOK_C.read_text()), [])


EXES = ("0.BIN", "KERNEL.BIN", "TTL.BIN", "STP.BIN", "STA.BIN", "STB.BIN", "STC.BIN", "STD.BIN", "STE.BIN", "STF.BIN",
        "STG.BIN", "RNK.BIN", "END.BIN", "BAD.BIN")
BASES = {"0.BIN": 0x06005000, "KERNEL.BIN": 0x06016000}


def words(blob, base, want):
    return [base + o for o in range(0, len(blob) - 3, 4) if struct.unpack(">I", blob[o:o + 4])[0] in want]


@unittest.skipUnless(CUE and (HERE / "build" / "hook.bin").exists(), "needs GF_CUE and ./build.sh (GF_LIB: the full disc)")
class Disc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import mkdisc
        import mkgf
        cls.mkdisc, cls.mkgf = mkdisc, mkgf
        cls.out = Path(tempfile.mkdtemp(prefix="gf-disc-"))
        builds = [("PLAIN", ["--plain"])] + ([("FULL", ["--lib", LIB])] if LIB else [])
        for name, extra in builds:
            subprocess.run(["/usr/bin/python3", "-I", str(HERE / "mkgf.py"), CUE, str(cls.out / name), "--name", name]
                           + extra, check=True, stdout=subprocess.DEVNULL)
        cls.src = mkdisc.Track(Path(CUE).parent / mkdisc.parse_cue(Path(CUE))[0])
        cls.plain = mkdisc.Track(cls.out / "PLAIN" / "PLAIN (Track 01).bin")
        cls.full = mkdisc.Track(cls.out / "FULL" / "FULL (Track 01).bin") if LIB else None
        cls.sym = {l.split()[2]: int(l.split()[0], 16) for l in (HERE / "build" / "hook.sym").read_text().splitlines()
                   if len(l.split()) == 3}
        r = cls.root(cls.src)
        cls.stock = {n: bytes(cls.src.extent(*mkdisc.find(cls.src, *r, n)[2:4])) for n in EXES}

    @staticmethod
    def root(t):
        p = t.user(16)
        return struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]

    def tree(self, t, lba, size, path=""):
        out = [(path, lba, size)]
        for r in self.mkdisc.records(t, lba, size):
            if r[4] and r[1] not in (".", ".."):
                out += self.tree(t, r[2], r[3], path + "/" + r[1])
        return out

    def game_dir(self, t):
        return self.root(t) if t is self.plain else self.mkdisc.find(t, *self.root(t), "GF")[2:4]

    def test_the_latch_and_the_pad_read_are_the_code_the_model_came_from(self):
        k = self.stock["KERNEL.BIN"]
        self.assertEqual(k[0x06016A20 - 0x06016000:0x06016A54 - 0x06016000].hex(), LATCH_CODE)
        o = 0x0601E0EE - 0x06016000
        self.assertEqual(k[o:o + 2].hex(), "8802")        # cmp/eq #2: the read takes digital records only

    def test_the_save_is_the_parts_the_kernel_lists_and_its_checks_are_the_code_the_model_came_from(self):
        mk = self.mkgf
        k = self.stock["KERNEL.BIN"]
        o = 0x060489D8 - mk.KERNEL_BASE
        self.assertEqual([struct.unpack(">II", k[o + 8 * i:o + 8 * i + 8]) for i in range(3)], list(mk.SAVE_PARTS))
        self.assertEqual(sum(n for _, n in mk.SAVE_PARTS), mk.SAVE_MAX)
        self.assertEqual(k[0x0601C878 - mk.KERNEL_BASE:0x0601C890 - mk.KERNEL_BASE].hex(),
                         "e00030538d06e200614472013253611c8ffa301c000b0009")     # the byte sum
        self.assertEqual(k[0x0602FB42 - mk.KERNEL_BASE:0x0602FB4A - mk.KERNEL_BASE].hex(), "d816e000ea09d915")
        img = mk.save_image(mk.fresh_block(k))
        self.assertEqual((len(img), struct.unpack(">I", img[4:8])[0]), (mk.SAVE_MAX, 1))
        self.assertEqual(struct.unpack(">I", img[0:4])[0], sum(img[8:]))
        self.assertEqual(mk.fresh_block(k)[0x1B8:0x1C8].hex(), "0203000000070a0809070a0809000000")

    def test_every_kernel_read_of_the_record_pointer_and_the_bup_table_goes_to_the_hook(self):
        mk = self.mkgf
        k = self.stock["KERNEL.BIN"]
        self.assertEqual(words(k, 0x06016000, {mk.SBL_PER}), sorted(mk.PER_LITS))
        bup = [a for a, s, _ in mk.LITS if s in (0x06000354, 0x06000358)]
        self.assertEqual(words(k, 0x06016000, {0x06000354, 0x06000358}), sorted(bup))
        self.assertEqual(words(k, 0x06016000, {0x0601E0A8}), [0x06016930, 0x0601DFE8])   # the vblank's; scene init's
        self.assertEqual(words(k, 0x06016000, {0x060108E6}), [0x06016B68, 0x0601FD30, 0x0602AA44])
        for n in EXES:
            if n != "KERNEL.BIN":
                self.assertEqual(words(self.stock[n], BASES.get(n, 0x06064000),
                                       {mk.SBL_PER, 0x06000354, 0x06000358}), [] if n != "0.BIN" else
                                 words(self.stock[n], 0x06005000, {mk.SBL_PER}), n)

    def test_no_executable_points_into_the_hook_homes(self):
        for n in EXES:
            b, base = self.stock[n], BASES.get(n, 0x06064000)
            hits = [(base + o, struct.unpack(">I", b[o:o + 4])[0]) for o in range(0, len(b) - 3, 4)
                    if 0x06002100 <= struct.unpack(">I", b[o:o + 4])[0] < 0x06004000]
            self.assertTrue(all(v == 0x060038E3 for _, v in hits), (n, ["%08X->%08X" % h for h in hits][:6]))

    def test_only_the_literals_and_the_save_name_of_kernel_differ(self):
        mk = self.mkgf
        stock = self.stock["KERNEL.BIN"]
        for t in [self.plain] + ([self.full] if self.full else []):
            g = t.extent(*self.mkdisc.find(t, *self.game_dir(t), "KERNEL.BIN")[2:4])
            allowed = set()
            for addr, _, name in mk.LITS:
                o = addr - mk.KERNEL_BASE
                self.assertEqual(struct.unpack(">I", g[o:o + 4])[0], self.sym[name], name)
                allowed |= set(range(o, o + 4))
            for addr in mk.PER_LITS:
                o = addr - mk.KERNEL_BASE
                self.assertEqual(struct.unpack(">I", g[o:o + 4])[0], self.sym["_hook_per"])
                allowed |= set(range(o, o + 4))
            o = mk.SAVE_NAME_AT - mk.KERNEL_BASE
            self.assertEqual(bytes(g[o:o + 12]), b"GUARDF_ON\0\0\0")
            allowed |= set(range(o, o + 11))
            diff = {k for k in range(len(stock)) if stock[k] != g[k]}
            self.assertTrue(diff <= allowed, sorted(diff - allowed)[:8])
            for n in EXES:
                if n != "KERNEL.BIN":
                    self.assertEqual(t.extent(*self.mkdisc.find(t, *self.game_dir(t), n)[2:4]), self.stock[n], n)

    def test_the_ip_grows_with_the_hook_and_its_jsr_goes_through_hook_boot(self):
        mk = self.mkgf
        stock = b"".join(self.src.user(n) for n in range(4))
        hook = (HERE / "build" / "hook.bin").read_bytes()
        ips = [b"".join(self.plain.user(n) for n in range(4))]
        if self.full:
            f = self.mkdisc.find(self.full, *self.root(self.full), "GFIP.BIN")
            ips.append(self.full.extent(f[2], f[3]))
        h = mk.HOOK_BASE - mk.IP_BASE
        for ip in ips:
            self.assertEqual(len(ip), 0x2000)
            self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x2000)
            self.assertEqual(struct.unpack(">I", ip[0xFB4:0xFB8])[0], self.sym["_hook_boot"])
            self.assertEqual(ip[h:h + len(hook)], hook)
            self.assertFalse(any(ip[h + len(hook):]))
            same = [k for k in range(0x1800) if k not in range(0xE0, 0xE4) and k not in range(0xFB4, 0xFB8)
                    and k not in range(h, h + len(hook))]
            self.assertTrue(all(ip[k] == stock[k] for k in same))
        if self.full:
            sysip = b"".join(self.full.user(n) for n in range(4))
            self.assertEqual(struct.unpack(">I", sysip[0xF0:0xF4])[0], mk.LOADER_ADDR)

    @unittest.skipUnless(LIB, "GF_LIB")
    def test_the_game_directory_is_the_stock_tree_and_the_path_table_lists_it(self):
        root = self.root(self.full)
        names = [r[1] for r in self.mkdisc.records(self.full, *root)]
        self.assertEqual(names[:3], [".", "..", "0"])
        self.assertEqual(sorted(names[3:]), sorted(["GF", "GFINFO", "GFIP.BIN", "FLD_KNL.BIN", "XBAND", "XBMAP.BIN"]))
        gf = self.mkdisc.find(self.full, *root, "GF")
        self.assertEqual((gf[2], gf[3]), self.root(self.src))
        dots = list(self.mkdisc.records(self.full, gf[2], gf[3]))[:3]
        self.assertEqual((dots[1][2], dots[2][1]), (root[0], "0.BIN"))
        p = self.full.user(16)
        n = struct.unpack("<I", p[132:136])[0]
        ptl = self.full.user(struct.unpack("<I", p[140:144])[0])[:n]
        ptm = self.full.user(struct.unpack(">I", p[148:152])[0])[:n]
        lbas, i = [], 0
        while i < n:
            ln = ptl[i]
            lbas.append(struct.unpack("<I", ptl[i + 2:i + 6])[0])
            self.assertEqual(struct.unpack(">I", ptm[i + 2:i + 6])[0], lbas[-1])
            i += 8 + ln + (ln & 1)
        self.assertEqual(sorted(lbas), sorted(d[1] for d in self.tree(self.full, *root)))
        self.assertEqual(lbas[0], root[0])
        src_files = {r[1]: (r[2], r[3]) for r in self.mkdisc.records(self.src, *self.root(self.src)) if not r[4]}
        out_files = {r[1]: (r[2], r[3]) for r in self.mkdisc.records(self.full, gf[2], gf[3]) if not r[4]}
        self.assertEqual(out_files, src_files)

    @unittest.skipUnless(LIB, "GF_LIB")
    def test_the_audio_track_is_the_source_track(self):
        for d in ("FULL", "PLAIN"):
            f = self.mkdisc.parse_cue(Path(CUE))[1]
            a, b = Path(CUE).parent / f, self.out / d / f
            self.assertTrue(os.path.samefile(a, b) or a.read_bytes() == b.read_bytes(), f)


if __name__ == "__main__":
    unittest.main()
