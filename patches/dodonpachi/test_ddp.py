#!/usr/bin/env python3
"""The hook's logic against SGL's own record update and the helper's encoders (helper/sbhelper.py), hook.c's rules, the
stock executable's pool words, and the built discs.

  /usr/bin/python3 -m unittest -v test_ddp        (from patches/dodonpachi; needs a host cc)
  DDP_CUE="DoDonPachi (Japan).cue" ./build.sh && /usr/bin/python3 -m unittest -v test_ddp
                                                   (+ the stock executables and both discs mkddp.py makes; DDP_LIB:
                                                   Sega's XBAND files, else a stand-in lib for the layout)
  /usr/bin/python3 prove_fail.py                   (every mutation must fail its case)

host_test.c is built from ddp_logic.h and ../common/lsnet.h with the host cc and fed one script per case. The record
update below is SGL's 0x060084BA in 01AAAAAA.BIN, read from the disassembly (NOTES.md, Pad read)."""

import hashlib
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
CUE = os.environ.get("DDP_CUE")
LIB = os.environ.get("DDP_LIB")


def sgl_update(old, new):
    """SGL 0x060084BA: a record's data/push/pull from its last data and the new one (all active low)."""
    return new, ~(old & ~new) & 0xFFFF, ~(~old & new) & 0xFFFF


def stock_view(rec_id, data):
    """The buttons the game reads from a console's own record (data bits 3-15, active high), as the wire carries
    them: none unless a pad, U and D together read as U."""
    if rec_id == 0xFF or rec_id & 0xF0 == 0xE0:
        return 0
    v = ~data & 0xFFF8
    return v & ~0x2000 if v & 0x3000 == 0x3000 else v


SRC_DIR = HERE                      # where host_test.c and ddp_logic.h are built from (prove_fail.py's copies)


def run_host(script):
    exe = Path(tempfile.mkdtemp(prefix="ddp-host-")) / "ht"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-I", str(HERE.parent / "common"), "-o", str(exe),
                    str(SRC_DIR / "host_test.c")], check=True, cwd=str(SRC_DIR))
    r = subprocess.run([str(exe)], input=script, capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def records_of(text):
    """'id data push pull id data push pull' -> [(id, data, push, pull)] * 2."""
    v = [int(x, 16) for x in text.split()]
    return [tuple(v[0:4]), tuple(v[4:8])]


def expect_records(seq):
    """The records SGL's update would hold for each step's pads (seat order, active high, markers as no buttons)."""
    old = [0xFFFF, 0xFFFF]
    out = []
    for pads in seq:
        recs = []
        for i, p in enumerate(pads):
            b = 0 if p in (0xFFFF, 0xFFFE) else p & 0xFFF8
            data, push, pull = sgl_update(old[i], ~b & 0xFFFF)
            old[i] = data
            recs.append((0x02, data, push, pull))
        out.append(recs)
    return out


def plan():
    """[(case, script, check(lines) -> None or a failure)]: every case runs in one host process, in order."""
    rng = random.Random(7)
    cases = []

    datas = list(range(0, 0x10000)) if os.environ.get("DDP_ALL") else \
        [rng.randrange(0x10000) for _ in range(3000)] + [0xFFFF, 0x0000, 0xFFF7, 0x0FFF, 0xCFFF]
    ids = [0x02, 0x02, 0x02, 0xFF, 0xE1, 0xE2, 0x16, 0x00]
    recs = [(ids[k % len(ids)], d) for k, d in enumerate(datas)]

    def pad_check(lines):
        for (i, d), w in zip(recs, lines):
            w = int(w, 16)
            if w in (0xFFFF, 0xFFFE) or w & 7:
                return "record %02x %04x goes up as %04x (a helper marker, or bits 0-2 set)" % (i, d, w)
            if w != stock_view(i, d):
                return "record %02x %04x: wire %04x, the game's view %04x" % (i, d, w, stock_view(i, d))
        return None if len(lines) == len(recs) else "%d answers for %d records" % (len(lines), len(recs))
    cases.append(("padmap", ["wire %x %x" % r for r in recs], pad_check))

    seq = []
    for k in range(400):
        pads = [rng.choice([0, 0xFFFF, 0xFFFE, rng.randrange(0x10000) & 0xFFF8, seq[-1][s] if seq else 0])
                for s in range(2)]
        seq.append(pads)

    def edge_check(lines):
        want = expect_records(seq)
        for k, (ln, w) in enumerate(zip(lines, want)):
            if records_of(ln) != w:
                return "step %d pads %s: records %s, SGL would hold %s" % (k, seq[k], ln, w)
        return None if len(lines) == len(want) else "%d steps answered of %d" % (len(lines), len(want))
    cases.append(("edges", ["fill %x %x" % tuple(p) for p in seq], edge_check))

    steps = [(0x02, rng.randrange(0x10000)) for _ in range(40)]

    def up_check(lines):
        it = iter(lines)
        if next(it) != "2":
            return "the seed did not give two seats"
        p = sb.LsUpParser(W)
        for k, (i, d) in enumerate(steps):
            got = p.feed(bytes.fromhex(next(it)))
            want = stock_view(i, d)
            if len(got) != 1 or got[0][0] != k & 0xFF or got[0][1] != want:
                return "step %d: up packets %r, want run %d pad %04x" % (k, got, k & 0xFF, want)
        return None
    cases.append(("wire", ["seats"] + ["step %x %x" % s for s in steps], up_check))

    rows, prev, data = [], bytes(4), b""
    for f in range(200):
        pads = [rng.choice([0, 0xFFFF, 0xFFFE, rng.randrange(0x10000) & 0xFFF8, rng.randrange(0xFFFE) | 1])
                for _ in range(2)]
        row = sb.ls_row(pads, W)
        data += sb.ls_down(f, prev, row, W) if row != prev or not f else sb.ls_span(f, 1)
        prev = row
        rows.append(pads)

    def down_check(lines):
        got = [t for ln in lines[1:] if ln != "ok" for t in ln.split(";") if t]
        if len(got) != len(rows):
            return "%d runs played, %d sent" % (len(got), len(rows))
        want = expect_records(rows)
        for f, (t, w) in enumerate(zip(got, want)):
            r, rest = t.split(" ", 1)
            if int(r) != f or records_of(rest) != w:
                return "run %d: %s, want %s" % (f, t, w)
        return None
    down = ["seats"] + sum((["rx " + data[k:k + 16].hex(), "take"] for k in range(0, len(data), 16)), [])
    cases.append(("bundle", down, down_check))

    checks = [(0x12, 0x3456, 0x9ABCDEF0), (0x13, 0x3456, 0x9ABCDEF0), (0x12, 0x3457, 0x9ABCDEF0),
              (0x12, 0x3456, 0x9ABCDEF8)]

    def check_check(lines):
        vals = [int(x, 16) for x in lines]
        if len(set(vals)) != len(vals):
            return "the check does not tell RNG, frame and sum apart: %s" % lines
        if vals[0] != 0x12 ^ 0x3456 << 8 ^ 0x9ABCDEF0:
            return "the check is %08x" % vals[0]
        return None
    cases.append(("check", ["check %x %x %x" % c for c in checks], check_check))
    return cases


def run_case(name, cmds, check):
    try:
        return check(run_host("".join(c + "\n" for c in cmds)))
    except subprocess.CalledProcessError as e:
        return "host_test does not build or run: %s" % e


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


def c_func(src, head):
    i = src.find(head)
    if i < 0:
        return ""
    j = src.find("\n}\n", i)
    return src[i:j + 3]


def define(text, name):
    m = re.search(r"#define %s\s+(?:\(\(void \(\*\)\(void\)\))?(0x[0-9A-Fa-f]+)" % name, text)
    return int(m.group(1), 16) if m else None


def in_order(body, order):
    at = [body.find(o) for o in order]
    return -1 not in at and at == sorted(at)


def loader_jump_failures(mk):
    """mkddp.py run: the lockstep layout's system IP reaches LOADER.BIN by its first read and by its own jmp."""
    ns = {"__name__": "mk_under_test", "__file__": str(HERE / "mkddp.py")}
    exec(compile(mk, "mkddp.py", "exec"), ns)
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
    mk = mk if mk is not None else (HERE / "mkddp.py").read_text()
    ld = ld if ld is not None else (HERE / "hook.ld").read_text()
    online = online if online is not None else (REPO / "mkonline.py").read_text()
    bad = []
    step = c_func(src, "void hook_step(void)")
    if not in_order(step, ["if (S.seats && !S.armed)\n        arm();", "S.local = local_pad();", "ls_next();",
                           "ddp_fill(&G.rec[i], ddp_seat_pad(ls_pad_of(i)), G.held[i]);", "S.run++;", "FRAME_FN();"]):
        bad.append(("step_order", "hook_step does not arm, send, wait, fill the records and count the run before the "
                    "state machine"))
    if not re.search(r"if \(!S\.seats\) \{\s*disarm\(\);\s*\} else \{", step):
        bad.append(("drop_disarms", "a lost call does not disarm"))
    if "S.local = local_pad();" not in step:
        bad.append(("step_pad", "the step does not send this console's pad"))
    arm, dis = c_func(src, "static void arm(void)"), c_func(src, "static void disarm(void)")
    if "hook_per = (unsigned long)G.rec;" not in arm or "hook_per = SGL_PER;" not in dis or \
            src.count("hook_per = SGL_PER;") != 3:
        bad.append(("per_redirect", "the game's record pointer is not the session's records in a session and SGL's "
                    "elsewhere (arm, disarm, hook_boot, hook_main)"))
    if "B(P2_INDEX) = 1;" not in arm:
        bad.append(("p2_index", "arming does not set P2's record index alike on every console"))
    for need, what in (("patch(1);", "the session patches"), ("ls_arm();", "ls_arm"), ("B(RNG) = ", "the RNG index"),
                       ("L(SGL_IDLE) = (unsigned long)hook_idle;", "the idle reads")):
        if need not in arm:
            bad.append(("arming", "arming does not set %s" % what))
    if "patch(0);" not in dis or "L(SGL_IDLE) = G.idle;" not in dis:
        bad.append(("arming", "disarming does not put the session patches and the idle callback back"))
    pt = c_func(src, "static void patch(int on)")
    sess = {int(a, 16): b for a, b in re.findall(r"\((0x[0-9A-F]{8}), bytes\.fromhex\(\"([0-9a-f]+)\"\)\)", mk)}
    if "W(RESET_BR) = on ? 0x0009 : 0x8B01;" not in pt or "W(EXE_SW) = on ? 0xEA00 : 0xEA01;" not in pt or \
            sess.get(define(src, "RESET_BR")) != "8b01" or sess.get(define(src, "EXE_SW")) != "ea01":
        bad.append(("session_patch", "patch() and mkddp.py SESSION_CODE do not agree on the reset branch and the exe "
                    "switch"))
    poll = c_func(src, "void hook_poll(void)")
    if not re.search(r"POLL_FN\(\);\s*while \(S\.armed && W\(READ_BUSY\)\) \{\s*ls_rx\(\);\s*POLL_FN\(\);", poll):
        bad.append(("poll_blocks", "hook_poll does not repeat the poll until the read is done in a session"))
    hm = c_func(src, "void hook_main(void)")
    if not re.search(r"if \(S\.seats\) \{\s*zero\(", hm) or "LS_JMP(GAME_MAIN);" not in hm:
        bad.append(("main_zero", "hook_main does not zero only in a session, then enter main"))
    lits = {name: int(stock, 16) for _, stock, name in re.findall(r"\((0x[0-9A-F]{8}), (0x[0-9A-F]{8}), \"(\w+)\"\)", mk)}
    if lits.get("_hook_main") != define(src, "GAME_MAIN") or lits.get("_hook_step") != define(src, "FRAME_FN") or \
            lits.get("_hook_poll") != define(src, "POLL_FN"):
        bad.append(("addresses", "mkddp.py LITS's stock targets are not hook.c's GAME_MAIN, FRAME_FN and POLL_FN"))
    if "_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e8,_bup_e0,_bup_e10" not in src:
        bad.append(("bup_table", "the fake BUP table does not give Verify (8) its own entry"))
    m = re.search(r"SAVE_ADDR, SAVE_MAX = (0x[0-9A-F]+), (0x[0-9A-F]+)", mk)
    st = re.search(r"^SAVE_STAGE = (0x[0-9A-F]+)", mk, re.M)
    ldmax = re.search(r"_bss_max = (0x[0-9A-F]+);", ld)
    if not m or (int(m.group(1), 16), int(m.group(2), 16)) != (define(src, "LS_SAVE_AT"), define(src, "LS_SAVE_MAX")):
        bad.append(("save_layout", "mkddp.py SAVE_ADDR/SAVE_MAX are not hook.c's LS_SAVE_AT/LS_SAVE_MAX"))
    elif not ldmax or int(ldmax.group(1), 16) != int(m.group(1), 16):
        bad.append(("save_layout", "hook.ld's bss limit is not the shared save's address"))
    sst = re.search(r"#define SAVE_STAGE \(\(struct ls_save \*\)(0x[0-9A-F]+)\)", src)
    spec = "DODONPAC_ON:%08X:%X" % (int(st.group(1), 16) if st else 0, define(src, "LS_SAVE_MAX") or 0)
    if not st or not sst or int(sst.group(1), 16) != int(st.group(1), 16) or spec not in online:
        bad.append(("save_layout", "the save's staging address differs between hook.c, mkddp.py and mkonline.py "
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

    def test_padmap_every_record_goes_up_as_the_buttons_the_game_reads(self):
        self.case("padmap")

    def test_edges_each_step_builds_the_records_sgls_own_update_would(self):
        self.case("edges")

    def test_wire_each_step_sends_its_pad_for_its_run(self):
        self.case("wire")

    def test_bundle_each_run_gives_both_records(self):
        self.case("bundle")

    def test_check_tells_rng_frame_and_sum_apart(self):
        self.case("check")


class Source(unittest.TestCase):
    def test_hook_c_rules(self):
        self.assertEqual(source_failures(HOOK_C.read_text()), [])


def track_starts(cue):
    """Each track's INDEX 01 as an absolute LBA, for a cue of one file per track."""
    starts, base = [], 0
    for f, lines in cue_files(cue):
        for ln in lines:
            m = re.match(r"\s*INDEX 01 (\d+):(\d+):(\d+)", ln)
            if m:
                mm, ss, ff = map(int, m.groups())
                starts.append(base + (mm * 60 + ss) * 75 + ff)
        base += (Path(cue).parent / f).stat().st_size // 2352
    return starts


def cue_files(cue):
    out, cur = [], None
    for ln in Path(cue).read_text().splitlines():
        if ln.strip().upper().startswith("FILE"):
            cur = (ln.split('"')[1], [])
            out.append(cur)
        elif cur:
            cur[1].append(ln)
    return out


def pool_words(img, base):
    """{pool word address: [addresses of the mov.l @(disp,pc) that load it]} over a whole image."""
    out = {}
    for o in range(0, len(img) - 1, 2):
        op = struct.unpack(">H", img[o:o + 2])[0]
        if op >> 12 == 0xD:
            a = ((base + o + 4) & ~3) + (op & 0xFF) * 4
            if a - base + 4 <= len(img):
                out.setdefault(a, []).append(base + o)
    return out


@unittest.skipUnless(CUE and (HERE / "build" / "hook.bin").exists(), "needs DDP_CUE and ./build.sh")
class Disc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import mkdisc
        import mkddp
        cls.mkdisc, cls.mk = mkdisc, mkddp
        cls.out = Path(tempfile.mkdtemp(prefix="ddp-disc-"))
        lib = LIB
        if not lib:
            lib = cls.out / "lib"
            lib.mkdir()
            r = random.Random(1)
            for f in ("LOADER.BIN", "FLD_KNL.BIN", "XBLIBUS.BIN", "XBAND.BIN", "DRAMDB.BIN", "XBAND.DAT"):
                (lib / f).write_bytes(bytes(r.randrange(256) for _ in range(9000)))
            (lib / "GAMEINFO.BIN").write_bytes(bytes(256))
            (lib / "XBMAP.BIN").write_bytes(b"XBMP" + bytes(64))
        saved = dict(mkddp.LIB_MD5)
        if not LIB:
            mkddp.LIB_MD5.clear()
        try:
            for name, extra in (("FULL", ["--lib", str(lib)]), ("PLAIN", ["--plain"])):
                mkddp.main([CUE, str(cls.out / name), "--name", name] + extra)
        finally:
            mkddp.LIB_MD5.update(saved)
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

    def file(self, t, root, name):
        return bytes(t.extent(*self.mkdisc.find(t, *root, name)[2:4]))

    def game_dir(self, t):
        return self.root(t) if t is self.plain else tuple(self.mkdisc.find(t, *self.root(t), "DD")[2:4])

    def stock_game(self):
        return self.file(self.src, self.root(self.src), self.mk.GAME_FILE)

    def test_every_game_read_of_sgls_records_is_redirected(self):
        g, base = self.stock_game(), self.mk.GAME_BASE
        pools = pool_words(g, base)
        sgl_end = 0x06010000        # SGL's own code (it writes the records through the pointer) ends below
        want = sorted(a for a, users in pools.items() if a >= sgl_end and
                      struct.unpack(">I", g[a - base:a - base + 4])[0] == self.mk.SGL_PER_PTR)
        self.assertEqual(want, sorted(self.mk.PER_LITS))
        sgl = [a for a, users in pools.items() if a < sgl_end and
               struct.unpack(">I", g[a - base:a - base + 4])[0] == self.mk.SGL_PER_PTR]
        self.assertEqual(sgl, [0x060052EC])

    def test_each_literal_is_the_pool_word_its_call_site_loads(self):
        pools = pool_words(self.stock_game(), self.mk.GAME_BASE)
        sites = {0x06004024: [0x06004000], 0x0601F4C4: [0x0601F3D6], 0x06024510: [0x0602440C],
                 0x060240D8: [0x060240B4], 0x060241B0: [0x06024162, 0x06024176],
                 0x060242E0: [0x06024204, 0x06024236, 0x06024254, 0x060242A2], 0x06024358: [0x06024306, 0x06024330]}
        for addr, _, name in self.mk.LITS:
            self.assertEqual(sorted(pools.get(addr, [])), sites[addr], name)

    def test_no_stock_literal_points_into_the_hook_homes(self):
        homes = ((0x06002100, 0x060024F0), (0x06003300, 0x06004000))
        for name in (self.mk.LOADER_FILE, self.mk.GAME_FILE, "01ABCDEF.BIN"):
            img = self.file(self.src, self.root(self.src), name)
            pools = pool_words(img, self.mk.GAME_BASE)
            words = {a: struct.unpack(">I", img[a - 0x06004000:a - 0x06004000 + 4])[0] & ~0x20000000 for a in pools}
            hits = [hex(a) for a, v in words.items() if any(lo <= v < hi for lo, hi in homes)]
            self.assertEqual(hits, [], name)

    def test_zbgm_records_point_at_the_same_audio_after_the_move(self):
        src_files = self.files(self.src, *self.root(self.src))
        out_files = self.files(self.full, *self.game_dir(self.full))
        s_starts, o_starts = track_starts(CUE), track_starts(self.out / "FULL" / "FULL.cue")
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
        self.assertEqual(moved, 12)
        self.assertEqual(len(self.full.data) // 2352 - old_end, o_starts[1] - s_starts[1])
        self.assertFalse(any(any(self.full.user(k)) for k in range(len(self.full.data) // 2352 - self.mk.POSTGAP,
                                                                   len(self.full.data) // 2352)))

    def test_the_game_directory_is_the_stock_tree_and_the_path_table_lists_it(self):
        root = self.root(self.full)
        names = [r[1] for r in self.mkdisc.records(self.full, *root)]
        self.assertEqual(names[:3], [".", "..", "0"])
        self.assertEqual(sorted(names[3:]), sorted(["DD", "DDINFO", "DDIP.BIN", "FLD_KNL.BIN", "XBAND", "XBMAP.BIN"]))
        dd = self.mkdisc.find(self.full, *root, "DD")
        self.assertEqual((dd[2], dd[3]), self.root(self.src))
        dots = list(self.mkdisc.records(self.full, dd[2], dd[3]))[:4]
        self.assertEqual((dots[1][2], dots[2][1], dots[3][1]), (root[0], "00AAAAAA.BIN", "01AAAAAA.BIN"))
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

    def test_only_the_patched_bytes_of_the_executables_differ_and_the_vertical_game_is_stock(self):
        stock = self.stock_game()
        base = self.mk.GAME_BASE
        for t in (self.full, self.plain):
            gd = self.game_dir(t)
            g = self.file(t, gd, self.mk.GAME_FILE)
            allowed = set()
            for addr, _, name in list(self.mk.LITS) + [(a, 0, "_hook_per") for a in self.mk.PER_LITS]:
                o = addr - base
                self.assertEqual(struct.unpack(">I", g[o:o + 4])[0], self.sym[name], hex(addr))
                allowed |= set(range(o, o + 4))
            o = self.mk.SAVE_NAME_AT - base
            self.assertEqual(g[o:o + 12], b"DODONPAC_ON\0")
            allowed |= set(range(o, o + 11))
            diff = {k for k in range(len(stock)) if stock[k] != g[k]}
            self.assertTrue(diff <= allowed, sorted(diff - allowed)[:8])
            ld, sl = self.file(t, gd, self.mk.LOADER_FILE), self.file(self.src, self.root(self.src), self.mk.LOADER_FILE)
            o = self.mk.LOADER_NAME_AT - base
            self.assertEqual(ld[o:o + 12], b"DODONPAC_ON\0")
            self.assertEqual([k for k in range(len(sl)) if sl[k] != ld[k]], [k for k in range(o, o + 11)
                                                                                if sl[k] != b"DODONPAC_ON"[k - o]])
            for name in ("01ABCDEF.BIN", "01ATLUS.CPK"):
                self.assertEqual(hashlib.md5(self.file(t, gd, name)).hexdigest(),
                                 hashlib.md5(self.file(self.src, self.root(self.src), name)).hexdigest(), name)

    def test_the_ip_grows_with_the_hook_and_its_jsr_goes_through_hook_boot(self):
        stock = b"".join(self.src.user(n) for n in range(4))
        hook = (HERE / "build" / "hook.bin").read_bytes()
        off = self.mk.HOOK_BASE - self.mk.IP_BASE
        for ip in (b"".join(self.plain.user(n) for n in range(4)), self.file(self.full, self.root(self.full),
                                                                               "DDIP.BIN")):
            self.assertEqual(len(ip), 0x2000)
            self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], 0x2000)
            self.assertEqual(struct.unpack(">I", ip[0xFB4:0xFB8])[0], self.sym["_hook_boot"])
            self.assertEqual(ip[off:off + len(hook)], hook)
            self.assertFalse(any(ip[0x127C:off]) or any(ip[off + len(hook):]))
            same = [k for k in range(0x127C) if k not in range(0xE0, 0xE4) and k not in range(0xFB4, 0xFB8)]
            self.assertTrue(all(ip[k] == stock[k] for k in same))
        sysip = b"".join(self.full.user(n) for n in range(4))
        self.assertEqual(struct.unpack(">I", sysip[0xF0:0xF4])[0], self.mk.LOADER_ADDR)

    def test_the_audio_tracks_are_the_source_tracks(self):
        for f, _ in cue_files(CUE)[1:]:
            a, b = Path(CUE).parent / f, self.out / "FULL" / f
            self.assertEqual(a.stat().st_size, b.stat().st_size, f)
            self.assertTrue(os.path.samefile(a, b) or a.read_bytes() == b.read_bytes(), f)


if __name__ == "__main__":
    unittest.main()
