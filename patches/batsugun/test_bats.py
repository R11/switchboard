#!/usr/bin/env python3
"""The hook's logic against the stock decode and the helper's own encoders (helper/sbhelper.py), hook.c's rules, and
the built discs.

  /usr/bin/python3 -m unittest -v test_bats       (from patches/batsugun; needs a host cc)
  BATS_CUE="Batsugun (Japan).cue" BATS_LIB=<Sega's XBAND files> ./build.sh && /usr/bin/python3 -m unittest -v test_bats
                                                   (+ both discs mkbats.py makes)
  /usr/bin/python3 prove_fail.py                   (every mutation must fail its case)

host_test.c is built from bats_logic.h and ../common/lsnet.h with the host cc and fed one script per case. The stock
decode below is 0x0602355C's, read from the disassembly (NOTES.md, Pad read); the wire itself is
patches/common/tests/test_lsnet.py's."""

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
CUE = os.environ.get("BATS_CUE")
LIB = os.environ.get("BATS_LIB")


def stock_game(rec_id, data):
    """0x0602355C on a record whose first long is id, ext, data: the 13-bit active-high pad, 0 unless id 0x02."""
    if rec_id != 0x02:
        return 0
    d = data
    v = (d >> 4 & 0xF0) | (d >> 12 & 0xF) | (d << 4 & 0xF00) | (d & 8) << 9
    return ~v & 0x1FFF


SRC_DIR = HERE                      # where host_test.c and bats_logic.h are built from (prove_fail.py's copies)


def run_host(script):
    exe = Path(tempfile.mkdtemp(prefix="bats-host-")) / "ht"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-I", str(HERE.parent / "common"), "-o", str(exe),
                    str(SRC_DIR / "host_test.c")], check=True, cwd=str(SRC_DIR))
    r = subprocess.run([str(exe)], input=script, capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def plan():
    """[(case, script, check(lines) -> None or a failure)]: every case runs in one host process, in order."""
    rng = random.Random(7)
    cases = []

    datas = list(range(0, 0x10000, 1)) if os.environ.get("BATS_ALL") else \
        [rng.randrange(0x10000) for _ in range(3000)] + [0xFFFF, 0x0000, 0xFFF7, 0x0FFF]
    ids = [0x02, 0x02, 0x02, 0xFF, 0xE1, 0x00, 0x16]
    recs = [(ids[k % len(ids)], d) for k, d in enumerate(datas)] + [(2, 0x0000), (2, 0x0001), (2, 0x0007), (2, 0xFFFF)]
    cmds = ["rec %x %x %x" % (i, d >> 8, d & 0xFF) for i, d in recs]

    def pad_check(lines):
        it = iter(lines)
        for i, d in recs:
            w = int(next(it), 16)
            g = int(next(it), 16)
            if w in (0xFFFF, 0xFFFE) or w & 7:
                return "record %02x %04x goes up as %04x (a helper marker, or bits 0-2 set)" % (i, d, w)
            if g != stock_game(i, d):
                return "record %02x %04x: hook %04x, stock %04x" % (i, d, g, stock_game(i, d))
        return None
    cases.append(("padmap", cmds, pad_check))

    steps = [(0x02, rng.randrange(0x10000)) for _ in range(40)]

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
    up = ["seats"] + ["step %x %x %x" % (i, d >> 8, d & 0xFF) for i, d in steps]
    cases.append(("wire", up, up_check))

    rows, prev, data = [], bytes(4), b""
    for f in range(200):
        pads = [rng.choice([0, 0xFFFF, 0xFFFE, rng.randrange(0x10000) & 0xFFF8]) for _ in range(2)]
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
            want = [0 if p in (0xFFFF, 0xFFFE) else stock_game(2, ~p & 0xFFFF) for p in pads]
            if (int(r), int(a, 16), int(b, 16)) != (f, want[0], want[1]):
                return "run %d: %s, want %04x %04x" % (f, t, want[0], want[1])
        return None
    down = ["seats"] + sum((["rx " + data[k:k + 16].hex(), "take"] for k in range(0, len(data), 16)), [])
    cases.append(("bundle", down, down_check))

    checks = [(0x1234, 0x0005, 0x9ABCDEF0), (0x1235, 0x0005, 0x9ABCDEF0), (0x1234, 0x0006, 0x9ABCDEF0),
              (0x1234, 0x0005, 0x9AACDEF0)]

    def check_check(lines):
        vals = [int(x, 16) for x in lines]
        if len(set(vals)) != len(vals):
            return "the check does not tell frame, scene and sum apart: %s" % lines
        if vals[0] != 0x1234 ^ 0x0005 << 16 ^ 0x9ABCDEF0:
            return "the check is %08x" % vals[0]
        return None
    cases.append(("check", ["check %x %x %x" % c for c in checks], check_check))
    return cases


def run_case(name, cmds, check):
    try:
        return _run_case(name, cmds, check)
    except subprocess.CalledProcessError as e:
        return "host_test does not build or run: %s" % e


def _run_case(name, cmds, check):
    lines = []
    if name == "padmap":            # each record's wire pad goes back in for its game layout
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


def asm_block(src, label):
    m = re.search(r'"%s:\\n"(.*?)(?="\.global|"\.align 2\\n"\s*\n\s*"\.global|\Z)' % re.escape(label), src, re.S)
    return re.sub(r'"\s*\n\s*"', "", m.group(1)) if m else ""


def c_func(src, head):
    i = src.find(head)
    if i < 0:
        return ""
    j = src.find("\n}\n", i)
    return src[i:j + 3]


def loader_jump_failures(mk):
    """mkbats.py run: the lockstep layout's system IP reaches LOADER.BIN by its first read and by its own jmp."""
    ns = {"__name__": "mk_under_test", "__file__": str(HERE / "mkbats.py")}
    exec(compile(mk, "mkbats.py", "exec"), ns)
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
    mk = mk if mk is not None else (HERE / "mkbats.py").read_text()
    ld = ld if ld is not None else (HERE / "hook.ld").read_text()
    online = online if online is not None else (REPO / "mkonline.py").read_text()
    bad = []
    pe = asm_block(src, "_hook_pad_entry")
    for need in ("mov.l   r7,@-r15", "sts.l   mach,@-r15", "sts.l   macl,@-r15", "mov.l   @r15+,r7",
                 "lds.l   @r15+,mach", "lds.l   @r15+,macl"):
        if need not in pe:
            bad.append(("entry_keeps", "hook_pad_entry does not keep %r" % need))
    if not re.search(r"lds\.l   @r15\+,pr\\n    rts\\n    lds\.l   @r15\+,pr", pe):
        bad.append(("entry_returns", "hook_pad_entry does not return as the shell's callee (rts; lds.l @r15+,pr)"))
    ae = asm_block(src, "_hook_arcade_entry")
    if "mov.l   r7,@-r15" not in ae or "mov.l   @r15+,r7" not in ae or not re.search(r"jmp     @r0", ae) or \
            ".long   0x06073820" not in src:
        bad.append(("arcade_tail", "hook_arcade_entry does not keep r7 and tail-jump to 0x06073820"))
    rec = asm_block(src, "_hook_rec")
    if "add     #1,r0" not in rec or "mov.b   r0,@(1,r2)" not in rec or ".long   0x0602355C" not in src:
        bad.append(("rec_order", "hook_rec does not answer the run's pads in turn, or does not fall back to 0x0602355C"))
    pad = c_func(src, "void hook_pad(void)")
    order = ["ls_next();", "hook_rec_pad[i] =", "hook_rec_flags[1] = 0;", "hook_rec_flags[0] = 1;",
             "priv_call(PAD_READ);\n    hook_rec_flags[0] = 0;", "S.run++;"]
    at = [pad.find(o) for o in order]
    if -1 in at or at != sorted(at):
        bad.append(("step_order", "hook_pad's step is out of order: %r" % list(zip(order, at))))
    if not re.search(r"if \(!S\.seats\) \{\s*disarm\(\);\s*priv_call\(PAD_READ\);\s*return;", pad):
        bad.append(("drop_disarms", "a lost call does not disarm and fall back to the stock read"))
    if "S.local = local_pad();" not in pad:
        bad.append(("step_pad", "the step does not send this console's pad"))
    arc = c_func(src, "void hook_arcade(void)")
    if not re.search(r"if \(S\.seats && !S\.armed\) \{\s*patch\(0\);", arc) or "ls_arm();" not in arc:
        bad.append(("arming", "the arcade entry does not patch and arm once"))
    if "L(SPIN) = 0;" not in arc or "L(WAITS) = 0;" not in arc:
        bad.append(("arming", "arming does not start the spin and wait counts alike on every console"))
    pt = c_func(src, "static void patch(int stock)")
    if "stock ? RESET_CHK : (unsigned long)hook_nop" not in pt or "stock ? 0x2342 : 0x0009" not in pt:
        bad.append(("session_patch", "patch() does not switch the reset check and the spin store"))

    def define(text, name):
        m = re.search(r"#define %s\s+(0x[0-9A-Fa-f]+)" % name, text)
        return int(m.group(1), 16) if m else None

    sess = re.findall(r"\((0x[0-9A-F]{8}), bytes\.fromhex\(\"([0-9a-f]+)\"\)\)", mk)
    sess = {int(a, 16): b for a, b in sess}
    if sess.get(define(src, "RESET_LIT")) != "%08x" % (define(src, "RESET_CHK") or 0) or \
            sess.get(define(src, "SPIN_STORE")) != "2342":
        bad.append(("session_patch", "mkbats.py SESSION_CODE is not hook.c's reset literal and spin store"))
    m = re.search(r"SAVE_ADDR, SAVE_MAX = (0x[0-9A-F]+), (0x[0-9A-F]+)", mk)
    st = re.search(r"^SAVE_STAGE = (0x[0-9A-F]+)", mk, re.M)
    ldmax = re.search(r"_bss_max = (0x[0-9A-F]+);", ld)
    if not m or (int(m.group(1), 16), int(m.group(2), 16)) != (define(src, "LS_SAVE_AT"), define(src, "LS_SAVE_MAX")):
        bad.append(("save_layout", "mkbats.py SAVE_ADDR/SAVE_MAX are not hook.c's LS_SAVE_AT/LS_SAVE_MAX"))
    elif not ldmax or int(ldmax.group(1), 16) != int(m.group(1), 16):
        bad.append(("save_layout", "hook.ld's bss limit is not the shared save's address"))
    sst = re.search(r"#define SAVE_STAGE \(\(struct ls_save \*\)(0x[0-9A-F]+)\)", src)
    spec = "BATSUGUN_ON:%08X:%X" % (int(st.group(1), 16) if st else 0, define(src, "LS_SAVE_MAX") or 0)
    if not st or not sst or int(sst.group(1), 16) != int(st.group(1), 16) or spec not in online:
        bad.append(("save_layout", "the save's staging address differs between hook.c, mkbats.py and mkonline.py "
                    "(%s)" % spec))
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

    def test_padmap_every_record_reaches_the_game_as_the_stock_read_makes_it(self):
        self.case("padmap")

    def test_wire_each_step_sends_its_pad_for_its_run(self):
        self.case("wire")

    def test_bundle_each_run_gives_both_players_in_the_games_layout(self):
        self.case("bundle")

    def test_check_tells_frame_scene_and_sum_apart(self):
        self.case("check")


class Source(unittest.TestCase):
    def test_hook_c_rules(self):
        self.assertEqual(source_failures(HOOK_C.read_text()), [])


def track_starts(cue):
    """Each track's INDEX 01 as an absolute LBA, for a cue of one file per track."""
    starts, base = [], 0
    files = sb_files(cue)
    for f, lines in files:
        for ln in lines:
            m = re.match(r"\s*INDEX 01 (\d+):(\d+):(\d+)", ln)
            if m:
                mm, ss, ff = map(int, m.groups())
                starts.append(base + (mm * 60 + ss) * 75 + ff)
        base += (Path(cue).parent / f).stat().st_size // 2352
    return starts


def sb_files(cue):
    out, cur = [], None
    for ln in Path(cue).read_text().splitlines():
        if ln.strip().upper().startswith("FILE"):
            cur = (ln.split('"')[1], [])
            out.append(cur)
        elif cur:
            cur[1].append(ln)
    return out


@unittest.skipUnless(CUE and LIB and (HERE / "build" / "hook.bin").exists(), "needs BATS_CUE, BATS_LIB and ./build.sh")
class Disc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import mkdisc
        cls.mkdisc = mkdisc
        cls.out = Path(tempfile.mkdtemp(prefix="bats-disc-"))
        for name, extra in (("FULL", ["--lib", LIB]), ("PLAIN", ["--plain"])):
            subprocess.run(["/usr/bin/python3", "-I", str(HERE / "mkbats.py"), CUE, str(cls.out / name), "--name", name]
                           + extra, check=True, stdout=subprocess.DEVNULL)
        cls.src = mkdisc.Track(Path(CUE).parent / mkdisc.parse_cue(Path(CUE))[0])
        cls.full = mkdisc.Track(cls.out / "FULL" / "FULL (Track 01).bin")
        cls.plain = mkdisc.Track(cls.out / "PLAIN" / "PLAIN (Track 01).bin")
        cls.sym = {l.split()[2]: int(l.split()[0], 16) for l in (HERE / "build" / "hook.sym").read_text().splitlines()
                   if len(l.split()) == 3}

    def root(self, t):
        p = t.user(16)
        return struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]

    def tree(self, t, lba, size, path=""):
        out = [(path, lba, size)]
        for r in self.mkdisc.records(t, lba, size):
            if r[4] and r[1] not in (".", ".."):
                out += self.tree(t, r[2], r[3], path + "/" + r[1])
        return out

    def files(self, t, lba, size):
        out = {}
        for p, dl, ds in self.tree(t, lba, size):
            for r in self.mkdisc.records(t, dl, ds):
                if not r[4]:
                    out[p + "/" + r[1]] = (r[2], r[3])
        return out

    def game(self, t, root):
        return bytearray(t.extent(*self.mkdisc.find(t, *root, "00BT.BIN")[2:4]))

    def test_bgm_records_point_at_the_same_audio_after_the_move(self):
        import mkbats
        src_files = self.files(self.src, *self.root(self.src))
        bt = self.mkdisc.find(self.full, *self.root(self.full), "BT")
        out_files = self.files(self.full, bt[2], bt[3])
        s_starts = track_starts(CUE)
        o_starts = track_starts(self.out / "FULL" / "FULL.cue")
        old_end = len(self.src.data) // 2352
        moved = 0
        for name, (lba, size) in src_files.items():
            nl, ns = out_files[name]
            self.assertEqual(ns, size, name)
            if lba < old_end:
                self.assertEqual(nl, lba, name)
                continue
            moved += 1
            k = max(i for i, s in enumerate(s_starts) if s <= lba)
            self.assertEqual(nl - o_starts[k], lba - s_starts[k], name)
        self.assertEqual(moved, 33)
        self.assertEqual(len(self.full.data) // 2352 - old_end, o_starts[1] - s_starts[1])
        self.assertFalse(any(any(self.full.user(k)) for k in range(len(self.full.data) // 2352 - mkbats.POSTGAP,
                                                                   len(self.full.data) // 2352)))

    def test_the_game_directory_is_the_stock_tree_and_the_path_table_lists_it(self):
        root = self.root(self.full)
        names = [r[1] for r in self.mkdisc.records(self.full, *root)]
        self.assertEqual(names[:3], [".", "..", "0"])
        self.assertEqual(sorted(names[3:]), sorted(["BT", "BTINFO", "BTIP.BIN", "FLD_KNL.BIN", "XBAND", "XBMAP.BIN"]))
        bt = self.mkdisc.find(self.full, *root, "BT")
        self.assertEqual((bt[2], bt[3]), self.root(self.src))
        dots = list(self.mkdisc.records(self.full, bt[2], bt[3]))[:3]
        self.assertEqual((dots[1][2], dots[2][1]), (root[0], "00BT.BIN"))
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
        dirs = self.tree(self.full, *root)
        self.assertEqual(sorted(lbas), sorted(d[1] for d in dirs))
        self.assertEqual(lbas[0], root[0])

    def test_only_the_patched_bytes_of_00bt_differ(self):
        import mkbats
        stock = self.game(self.src, self.root(self.src))
        for t in (self.full, self.plain):
            r = self.root(t) if t is self.plain else self.mkdisc.find(t, *self.root(t), "BT")[2:4]
            g = self.game(t, r)
            diff = [k for k in range(len(stock)) if stock[k] != g[k]]
            allowed = set()
            for addr, old, name in mkbats.LITS:
                o = addr - mkbats.GAME_BASE
                self.assertEqual(struct.unpack(">I", g[o:o + 4])[0], self.sym[name], name)
                allowed |= set(range(o, o + 4))
            o = mkbats.SAVE_NAME_AT - mkbats.GAME_BASE
            self.assertEqual(bytes(g[o:o + 12]), b"BATSUGUN_ON\0")
            allowed |= set(range(o, o + 11))
            self.assertTrue(set(diff) <= allowed, sorted(set(diff) - allowed)[:8])

    def test_the_ip_grows_with_the_hook_and_its_jmp_goes_through_hook_boot(self):
        import mkbats
        stock = b"".join(self.src.user(n) for n in range(4))
        hook = (HERE / "build" / "hook.bin").read_bytes()
        bt = self.mkdisc.find(self.full, *self.root(self.full), "BTIP.BIN")
        for ip in (b"".join(self.plain.user(n) for n in range(4)), self.full.extent(bt[2], bt[3])):
            self.assertEqual(len(ip), 0x2000)
            self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x2000)
            self.assertEqual(struct.unpack(">I", ip[0xF64:0xF68])[0], self.sym["_hook_boot"])
            self.assertEqual(ip[0x1200:0x1200 + len(hook)], hook)
            self.assertFalse(any(ip[0x1200 + len(hook):]))
            same = [k for k in range(0x1190) if k not in range(0xE0, 0xE4) and k not in range(0xF64, 0xF68)]
            self.assertTrue(all(ip[k] == stock[k] for k in same))
        sysip = b"".join(self.full.user(n) for n in range(4))
        self.assertEqual(struct.unpack(">I", sysip[0xF0:0xF4])[0], mkbats.LOADER_ADDR)

    def test_the_audio_tracks_are_the_source_tracks(self):
        for f, _ in sb_files(CUE)[1:]:
            a, b = Path(CUE).parent / f, self.out / "FULL" / f
            self.assertEqual(a.stat().st_size, b.stat().st_size, f)
            self.assertTrue(os.path.samefile(a, b) or a.read_bytes() == b.read_bytes(), f)


if __name__ == "__main__":
    unittest.main()
