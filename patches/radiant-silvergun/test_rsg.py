#!/usr/bin/env python3
"""Radiant Silvergun's session save and unlocked fresh save, off the bench.

  /usr/bin/python3 -m unittest -v test_rsg                                  # host cc only
  RSG_CUE="Radiant Silvergun (Japan).cue" /usr/bin/python3 -m unittest -v test_rsg    # + the retail disc (a minute)

Logic: rsg_save.h (lssave.h with the data kept apart) built for the host and driven call by call, and BACK_CHK.BIN's
boot sequence modelled from NOTES.md. Patch: mkrsg.py's BACK_CHK.BIN code run on a small SH-2 interpreter. Source: the
addresses and sizes that hook.c, hook.ld, mkrsg.py, mkonline.py, the helper and the rig must agree on. Disc: the stock
bytes the patches assume, every BUP table literal in the game, and the patched disc mkrsg.py writes."""

import hashlib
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
SWB = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SWB))
import mkrsg  # noqa: E402

CUE = os.environ.get("RSG_CUE")
MAX = 0x74C
SAVE = 0x06041940                   # the game's save image (0BIOS bss)
WRITE, READ, STAT = 4, 5, 3
SATURN_LV33 = 14000000              # GAME.BIN 0x06075154[32]: Saturn mode's last level-up (checked on the disc)
SCORE_CAP = 99999999                # GAME.BIN 0x0600B740(sum, 0x05F5E0FF): a player's score from the three points


def src(name):
    return (HERE / name).read_text()


def host_exe(tmp, cc, srcdir=HERE):
    exe = os.path.join(tmp, "host_test")
    subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(srcdir.parent / "common"),
                           "-o", exe, str(srcdir / "host_test.c")])
    return exe


class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()
        cls.exe = host_exe(cls.tmp, cc, Path(os.environ.get("RSG_SRC", HERE)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_(self, *cmds):
        out = subprocess.run([self.exe], input="\n".join(cmds) + "\n", stdout=subprocess.PIPE, universal_newlines=True,
                             timeout=10, check=True).stdout.split("\n")
        return [l for l in out if l]

    @staticmethod
    def staged_sum(n=MAX):
        s = 0
        for k in range(MAX):
            s = (s * 31 + ((k * 7 + 1) & 0xFF if k < n else 0xEE)) & 0xFFFFFFFF
        return "%08x" % s

    def test_a_valid_staged_block_keeps_its_header_and_its_data_in_place(self):
        self.assertEqual(self.run_("stage %d 0 1" % MAX), ["keep %d data 44" % (44 + MAX)])
        self.assertEqual(self.run_("stage 0 1 1"), ["keep %d data 44" % (44 + MAX)])      # a host with no save

    def test_a_block_is_taken_once(self):
        self.assertEqual(self.run_("stage %d 0 1" % MAX, "retake 1"), ["keep %d data 44" % (44 + MAX), "keep 0"])

    def test_a_block_that_is_not_the_sessions_is_not_taken(self):
        for cmd in ("stage %d 0 0" % MAX, "stage %d 0 1 53415632" % MAX, "stage %d 0 1" % (MAX + 1)):
            out = self.run_(cmd, "read 0 RADIANT_ON")
            self.assertEqual(out[0], "keep 0 data -1", cmd)
            self.assertTrue(out[1].startswith("R 5 0;"), cmd)     # the console's own backup RAM, as stock

    def test_the_boot_read_serves_the_hosts_data_then_lets_it_go(self):
        out = self.run_("stage %d 0 1" % MAX, "read 0 RADIANT_ON", "has", "read 0 RADIANT_ON")
        self.assertEqual(out[1:], ["= 0 %s" % self.staged_sum(), "data 0", "= 5 %s" % self.staged_sum(0)])

    def test_a_read_of_another_file_or_device_finds_nothing_and_still_lets_go(self):
        out = self.run_("stage %d 0 1" % MAX, "read 0 RADIANT_S_G", "has")
        self.assertEqual(out[1:], ["= 5 %s" % self.staged_sum(0), "data 0"])
        out = self.run_("stage %d 0 1" % MAX, "read 1 RADIANT_ON")
        self.assertEqual(out[1], "= 1 %s" % self.staged_sum(0))

    def test_only_the_hosts_console_writes_back_and_every_console_answers_alike(self):
        for own in (0, 1):
            out = self.run_("stage %d %d 1" % (MAX, own), "read 0 RADIANT_ON", "write 0 %d" % MAX, "verify 0")
            self.assertEqual(out[2].startswith("R 4 0;"), bool(own))
            self.assertEqual(out[2].split(";")[-1].split()[:3], ["=", "0", str(MAX)])
            self.assertEqual(out[3], "= 0")                     # Verify: no real call, a match everywhere

    def test_a_write_after_the_read_keeps_only_the_header(self):
        before = self.run_("stage %d 1 1" % MAX, "read 0 RADIANT_ON", "write 0 16")[2].split()[-1]
        unread = self.run_("stage %d 1 1" % MAX, "write 0 16")[1].split()[-1]
        self.assertNotEqual(before, unread)                    # before the Read the data is the block's
        out = self.run_("stage %d 1 1" % MAX, "read 0 RADIANT_ON", "write 0 16", "write 0 %d" % MAX)
        self.assertEqual(out[2].split()[-1], out[3].split()[-1])     # after it, the staged bytes stay as they were
        self.assertEqual(out[3].split()[-2], str(MAX))

    def test_the_date_is_the_hosts(self):
        self.assertEqual(self.run_("stage %d 0 1" % MAX, "setdate")[1], "= 12345678")

    def test_free_space_always_takes_the_games_file(self):
        for n in (0, MAX):
            tb = [int(x) for x in self.run_("stage %d 0 1" % n, "stat 0 %d" % MAX)[1].split()[2:]]
            self.assertGreater(tb[5], 0, n)                 # BACK_CHK state 6 needs tb[5] for a fresh save
        self.assertEqual(self.run_("stage %d 0 1" % MAX, "stat 1 %d" % MAX)[1].split()[1], "1")

    def backchk(self, length, own):
        """BACK_CHK.BIN 0x06043B88 from state 1 (NOTES.md Saves): Stat devices 0-1 (2: unformatted), Read devices 0-1
        until one answers 0 (state 10, then the validator) or 8 (broken); none: the fresh save, Stat for room, Write and
        Verify on the first device with room. Returns the end and every line the host build printed."""
        log = self.run_("stage %d %d 1" % (length, own), "stat 0 %d" % MAX, "stat 1 %d" % MAX, "read 0 RADIANT_ON",
                        "read 1 RADIANT_ON", "stat 0 %d" % MAX, "stat 1 %d" % MAX, "write 0 %d" % MAX, "verify 0")
        ans = [l.split(";")[-1].split() for l in log[1:]]
        if "2" in (ans[0][1], ans[1][1]):
            return "unformatted", log
        for dev in (0, 1):
            if ans[2 + dev][1] == "0":
                return ("read", dev), log
            if ans[2 + dev][1] == "8":
                return "broken", log
        for dev in (0, 1):
            if ans[4 + dev][1] == "0" and int(ans[4 + dev][7]):
                return ("fresh", dev, ans[6][1], ans[7][1]), log
        return "full", log

    def test_backchk_reads_the_hosts_save_from_the_internal_device(self):
        for own in (0, 1):
            end, log = self.backchk(MAX, own)
            self.assertEqual(end, ("read", 0))
            self.assertFalse(any(l.startswith("R 5") or l.startswith("R 3") for l in log))

    def test_backchk_with_no_host_save_makes_the_fresh_one_on_the_internal_device(self):
        for own in (0, 1):
            end, log = self.backchk(0, own)
            self.assertEqual(end, ("fresh", 0, "0", "0"))
            self.assertEqual([l.split(";")[0] for l in log if l.startswith("R ")], ["R 4 0"] if own else [])


class Sh2:
    """The few SH-2 instructions chk_patches() and the stock code it replaces use; big endian memory as a dict."""

    def __init__(self, code, base, regs):
        self.mem = {base + i: b for i, b in enumerate(code)}
        self.r = dict(regs)
        self.t = False

    def u32(self, a):
        return int.from_bytes(bytes(self.mem.get(a + i, 0) for i in range(4)), "big")

    def put(self, a, v, n):
        for i in range(n):
            self.mem[a + i] = (v >> 8 * (n - 1 - i)) & 0xFF

    def one(self, pc):
        op = self.mem[pc] << 8 | self.mem[pc + 1]
        n, m, i8 = op >> 8 & 15, op >> 4 & 15, op & 0xFF
        s8 = i8 - 256 if i8 & 0x80 else i8
        if op == 0x0009:
            return None
        if op >> 12 == 0xE:
            self.r[n] = s8 & 0xFFFFFFFF
        elif op & 0xF00F == 0x6003:
            self.r[n] = self.r[m]
        elif op >> 12 == 7:
            self.r[n] = (self.r[n] + s8) & 0xFFFFFFFF
        elif op & 0xF00F == 0x2002:
            self.put(self.r[n], self.r[m], 4)
        elif op & 0xF00F == 0x2000:
            self.put(self.r[n], self.r[m] & 0xFF, 1)
        elif op >> 12 == 1:
            self.put(self.r[n] + 4 * (op & 15), self.r[m], 4)
        elif op & 0xF00F == 0x0004:
            self.put(self.r[0] + self.r[n], self.r[m] & 0xFF, 1)
        elif op >> 12 == 0xD:
            self.r[n] = self.u32((pc & ~3) + 4 + 4 * i8)
        elif op & 0xF00F == 0x3007:
            sx = lambda v: v - (1 << 32) if v & 0x80000000 else v
            self.t = sx(self.r[n]) > sx(self.r[m])
        elif op >> 12 == 0xA:
            d = op & 0xFFF
            return pc + 4 + 2 * (d - 0x1000 if d & 0x800 else d)
        elif op >> 8 == 0x8F:
            return None if self.t else pc + 4 + 2 * s8
        else:
            raise ValueError("%08X: %04X not modelled" % (pc, op))
        return None

    def run(self, pc, end, limit=200):
        while pc != end and limit:
            limit -= 1
            to = self.one(pc)
            if to is not None:                  # a delayed branch: the slot first
                if self.one(pc + 2) is not None:
                    raise ValueError("branch in a delay slot")
                pc = to
            else:
                pc += 2
        if pc != end:
            raise ValueError("did not reach %08X" % end)
        return self


def run_patch(code, base, end):
    return Sh2(code, base, {k: 0xDEAD0000 + k for k in range(16)} | {2: SAVE, 10: SAVE, 3: 0}).run(base, end)


class Patch(unittest.TestCase):
    def unlock(self, which):
        at, stock, new = mkrsg.chk_patches()[0]
        return run_patch(new if which == "new" else stock, at, at + len(stock))

    def slots(self, which):
        at, stock, new = mkrsg.chk_patches()[1]
        return run_patch(new if which == "new" else stock, at, at + len(stock))

    def test_the_fresh_save_shows_all_five_special_options(self):
        self.assertEqual(self.unlock("stock").mem[SAVE + 50], 0)
        self.assertEqual(self.unlock("new").mem[SAVE + 50], 0x1F)

    def test_the_fresh_save_has_one_weapon_slot_at_the_last_level_and_two_empty(self):
        def longs(cpu):
            return [cpu.u32(SAVE + 88 + 4 * k) for k in range(9)]
        self.assertEqual(longs(self.slots("stock")), [0xFFFFFFFF] * 9)
        self.assertEqual(longs(self.slots("new")), [SATURN_LV33] * 3 + [0xFFFFFFFF] * 6)

    def test_the_patches_touch_only_their_own_bytes_and_scratch_registers(self):
        cpu = self.unlock("new")
        self.assertEqual(sorted(a for a in cpu.mem if a >= SAVE and a < SAVE + MAX), [SAVE + 50])
        changed = [k for k in range(16) if cpu.r[k] != ({2: SAVE, 10: SAVE, 3: 0}.get(k, 0xDEAD0000 + k))]
        self.assertEqual(changed, [0, 1])
        cpu = self.slots("new")
        self.assertEqual(sorted(a for a in cpu.mem if SAVE <= a < SAVE + MAX), list(range(SAVE + 88, SAVE + 124)))
        changed = [k for k in range(16) if cpu.r[k] != ({2: SAVE, 10: SAVE, 3: 0}.get(k, 0xDEAD0000 + k))]
        self.assertTrue(set(changed) <= {1, 2, 3, 5, 6, 7, 9}, changed)     # all set again at 0x0604361C on

    def test_the_slot_passes_the_games_own_checks(self):
        self.assertGreaterEqual(mkrsg.UNLOCK_MAX_POINTS, SATURN_LV33)
        self.assertLessEqual(3 * mkrsg.UNLOCK_MAX_POINTS, SCORE_CAP)        # the starting score is their sum
        self.assertLessEqual(mkrsg.UNLOCK_MAX_POINTS + 1, 100000000)       # BACK_CHK's validator keeps it


class Source(unittest.TestCase):
    def test_hook_boot_routes_0bios_bup_calls_in_and_out_of_a_session(self):
        boot = src("hook.c").split("hook_boot(void)")[1]
        lits = boot.index("L(BUP_INIT_LIT) = (unsigned long)&hook_bup_init_ptr;")
        self.assertIn("L(BUP_DATE_LIT) = L(BUP_SAVE_LIT) = (unsigned long)&hook_bup_tbl;", boot)
        self.assertLess(boot.index("*d++ = *s++;"), lits)              # after 0BIOS is in place
        self.assertLess(lits, boot.index("if (S.seats)"))              # whether or not a session runs
        defs = dict(re.findall(r"#define (BUP_\w+_LIT) (0x[0-9A-F]+)", src("hook.c")))
        self.assertEqual(defs, {"BUP_INIT_LIT": "0x0600AD9C", "BUP_DATE_LIT": "0x0600AE2C", "BUP_SAVE_LIT": "0x0600B4C4"})

    def test_hook_boot_keeps_the_staged_data_and_the_take_comes_first(self):
        boot = src("hook.c").split("hook_boot(void)")[1]
        self.assertLess(boot.index("keep = rsg_take(SAVE_STAGE, S.seats);"), boot.index("*d++ = *s++;"))
        self.assertIn("zero((unsigned long *)0x00200000, (unsigned long *)SAVE_STAGE, sp);", boot)
        self.assertIn("zero((unsigned long *)((unsigned long)SAVE_STAGE + keep), (unsigned long *)0x00300000, sp);", boot)
        self.assertNotIn("0x00300000, sp);\n    zero((unsigned long *)0x00200000", boot)

    def test_the_table_hands_each_bios_entry_its_own_op(self):
        m = re.search(r"_bup_fake: \.long ([^\\]+)\\n", src("hook.c"))
        entries = [e.strip() for e in m.group(1).split(",")]
        self.assertEqual(len(entries), 11)
        self.assertEqual([i for i, e in enumerate(entries) if e != "_bup_e0"], [3, 4, 5, 6, 7, 10])
        for i in (3, 4, 5, 6, 7, 10):
            self.assertEqual(entries[i], "_bup_e%d" % i)
            self.assertRegex(src("hook.c"), r"_bup_e%d: (bra 1f\\n )?mov #%d,r0" % (i, i))
        self.assertIn(".long _hook_bup", src("hook.c"))               # the entries reach the dropping wrapper

    def test_the_stage_name_and_size_agree_everywhere(self):
        entry = re.search(r'"SBRSG": Game\(.*?\n    "SB', (SWB / "mkonline.py").read_text(), re.S).group(0)
        save = re.search(r'"--save", "(\w+):([0-9A-F]+):([0-9A-F]+)"', entry)
        self.assertEqual(save.group(1).encode(), mkrsg.SAVE_NAME)
        self.assertEqual(int(save.group(2), 16), int(re.search(r"SAVE_STAGE \(\(struct ls_save \*\)(0x\w+)\)",
                                                              src("hook.c")).group(1), 16))
        self.assertEqual(int(save.group(3), 16), MAX)
        self.assertEqual(int(re.search(r"#define LS_SAVE_MAX\s+(0x\w+)", src("rsg_save.h")).group(1), 16), MAX)
        self.assertIn("save=0x002FC000", re.search(r'"rsg": dict\(.*?\),\n', (SWB / "rig/lsharness.py").read_text(), re.S).group(0))

    def test_the_block_fits_the_switchboard_and_the_helper(self):
        helper = sum(int(x, 0) for x in re.search(r"^SAVE_MAX = ([0-9xA-Fa-f +]+?)\s*#", (SWB / "helper/sbhelper.py").read_text(),
                                                  re.M).group(1).split("+"))
        main = int(re.search(r"g_save\[BUPRAW_DIR \+ (0x\w+)\]", (SWB / "main.c").read_text()).group(1), 16)
        self.assertLessEqual(36 + MAX, helper)
        self.assertLessEqual(MAX, main)

    def test_the_header_lives_in_the_hooks_bss(self):
        self.assertIn("static unsigned long save_head[11];", src("hook.c"))
        self.assertIn("#define LS_SAVE_AT   ((unsigned long)save_head)", src("hook.c"))
        self.assertIn('_bss_max = 0x06002800;', src("hook.ld"))

    def test_mkrsg_points_backchk_at_the_hooks_table(self):
        self.assertEqual(mkrsg.CHK_BUP_LITS, (0x06043D08, 0x06043E30, 0x06043F90))
        self.assertIn('struct.pack(">I", sym["_hook_bup_tbl"])', src("mkrsg.py"))


@unittest.skipUnless(CUE, "needs RSG_CUE (the retail disc)")
class Disc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from mkdisc import Track, find, parse_cue
        cue = Path(CUE).resolve()
        cls.t1 = Track(cue.parent / parse_cue(cue)[0])
        pvd = cls.t1.user(16)
        root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
        ss = find(cls.t1, *root, "SS")
        cls.files = {}
        for d, lba, size in (("", *root), ("SS/", ss[2], ss[3])):
            from mkdisc import records
            for r in records(cls.t1, lba, size):
                if not r[4] and r[1] not in (".", "..") and not r[1].endswith(".CDA"):
                    cls.files[d + r[1]] = (r[2], r[3])

    def file(self, name):
        return self.t1.extent(*self.files[name])

    @staticmethod
    def u32(blob, base, a):
        return struct.unpack(">I", blob[a - base:a - base + 4])[0]

    def test_the_hooks_0bios_targets_hold_the_bios_vectors(self):
        bios = self.file("0BIOS.BIN")
        self.assertEqual(hashlib.md5(bios).hexdigest(), mkrsg.BIOS_MD5)
        self.assertEqual(self.u32(bios, 0x06003000, 0x0600AD9C), 0x06000358)
        self.assertEqual(self.u32(bios, 0x06003000, 0x0600AE2C), 0x06000354)
        self.assertEqual(self.u32(bios, 0x06003000, 0x0600B4C4), 0x06000354)
        self.assertEqual(struct.unpack(">H", bios[0x0600B4B0 - 0x06003000:][:2])[0], MAX)     # the save's datasize
        chk = self.file("SS/BACK_CHK.BIN")
        for a in (0x06043CE8, 0x06043E1A, 0x06043F76):  # Stat's size in states 1 and 6, the fresh save's datasize
            self.assertEqual(struct.unpack(">H", chk[a - 0x06043000:][:2])[0], MAX)

    def test_every_bup_table_literal_in_the_game_is_routed(self):
        """Every aligned 0x06000354 / 0x06000358 in the disc's code: 0BIOS's three (hook_boot) and BACK_CHK's three
        (mkrsg.py). SEQ_M3.BIN (both copies) and ST1.CPK are a sound sequence and a movie: data, not loaded as code."""
        hits = []
        for name, (lba, size) in self.files.items():
            blob = self.t1.extent(lba, size)
            for i in range(0, len(blob) - 3, 4):
                if blob[i:i + 4] in (b"\x06\x00\x03\x54", b"\x06\x00\x03\x58"):
                    hits.append((name, i))
        code = [(n, i) for n, i in hits if n not in ("SS/SEQ_M3.BIN", "SS/ST1.CPK")]
        self.assertEqual(code, [("0BIOS.BIN", 0x0600AD9C - 0x06003000), ("0BIOS.BIN", 0x0600AE2C - 0x06003000),
                                ("0BIOS.BIN", 0x0600B4C4 - 0x06003000)] +
                         [("SS/BACK_CHK.BIN", a - 0x06043000) for a in mkrsg.CHK_BUP_LITS])

    def test_saturn_modes_level_table_and_the_option_names(self):
        game = self.file("SS/GAME.BIN")
        table = struct.unpack(">34I", game[0x06075154 - 0x06043000:][:136])
        self.assertEqual(table[32], SATURN_LV33)
        self.assertEqual(table, tuple(sorted(table)))
        opt = self.file("SS/OPTION.BIN")
        for a, s in ((0x0607CA50, b"Stage Select"), (0x0607CA60, b"Game Speed"), (0x0607CA6C, b"Look HitArea"),
                     (0x0607CA7C, b"Player Speed"), (0x0607CA8C, b"INVINCIBLE")):
            self.assertEqual(opt[a - 0x0607C000:][:len(s)], s)

    def test_mkrsg_writes_backchk_with_only_its_patches(self):
        from mkdisc import Track, find
        sym = HERE / "build" / "hook.sym"
        if not sym.exists():
            self.skipTest("needs ./build.sh")
        out = tempfile.mkdtemp(prefix="rsg-disc-")
        try:
            subprocess.check_call([sys.executable, "-I", str(HERE / "mkrsg.py"), CUE, out, "--plain"],
                                  stdout=subprocess.DEVNULL)
            t = Track(Path(out) / "SBRSG (Track 01).bin")
            pvd = t.user(16)
            root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
            ss = find(t, *root, "SS")
            new = t.extent(*find(t, ss[2], ss[3], "BACK_CHK.BIN")[2:4])
        finally:
            shutil.rmtree(out, ignore_errors=True)
        stock = self.file("SS/BACK_CHK.BIN")
        tbl = mkrsg.symbols(sym)["_hook_bup_tbl"]
        want = bytearray(stock)
        for a in mkrsg.CHK_BUP_LITS:
            want[a - 0x06043000:a - 0x06043000 + 4] = struct.pack(">I", tbl)
        for at, old, rep in mkrsg.chk_patches():
            self.assertEqual(stock[at - 0x06043000:][:len(old)], old)
            want[at - 0x06043000:at - 0x06043000 + len(rep)] = rep
        self.assertEqual(new, bytes(want))
        at, old, _ = mkrsg.chk_patches()[1]
        cpu = run_patch(new[at - 0x06043000:][:len(old)], at, at + len(old))
        self.assertEqual(cpu.u32(SAVE + 88), SATURN_LV33)


if __name__ == "__main__":
    unittest.main()
