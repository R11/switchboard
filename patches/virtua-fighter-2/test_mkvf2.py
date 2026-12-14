#!/usr/bin/env python3
"""hook.c, vf2save.h and mkvf2.py against each other and against the disc, on the host.

  /usr/bin/python3 -m unittest -v test_mkvf2      (from patches/virtua-fighter-2; needs a host cc)
  VF2_CUE="Virtua Fighter 2 (USA) (RE).cue" [SB_XBAND_LIB=DIR] /usr/bin/python3 -m unittest -v test_mkvf2
VF2_CUE adds the disc tests (mkvf2.py --plain, and the XBAND layout when Sega's XBAND files are in SB_XBAND_LIB or
lib/); the hook layout tests need ./build.sh. Neither writes to VF2_CUE's folder."""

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
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
import mkvf2  # noqa: E402
import mkdisc  # noqa: E402
from mkonline import GAMES, MATCH_IDS  # noqa: E402

CUE = os.environ.get("VF2_CUE")
LIB = Path(os.environ.get("SB_XBAND_LIB", str(REPO / "lib")))
SRC = (HERE / "hook.c").read_text()
SAVE_H = (HERE / "vf2save.h").read_text()


def define(name, src=SRC):
    return int(re.search(r"#define %s\s+\(?(?:\([^)]*\))?\(?(0x[0-9A-Fa-f]+)" % name, src).group(1), 16)


def table(name):
    body = re.search(r"%s\[[A-Z0-9_]*\] = \{(.*?)\};" % name, SRC, re.S).group(1)
    body = re.sub(r"/\*.*?\*/", "", body)
    return [int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", body)]


def patch_rows():
    body = re.search(r"patch_val\[2\]\[NPATCH\] = \{(.*?)\};", SRC, re.S).group(1)
    return [[int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", row)] for row in re.findall(r"\{([^}]*)\}", body)]


def function(name):
    return re.search(r"\n[a-z ]*\b%s\(void\)\n\{(.*?)\n\}" % name, SRC, re.S).group(1)


def bra_target(at, word):
    """Where a bra (Axxx) or bt/bf (89xx/8Bxx) at `at` goes."""
    if word >> 12 == 0xA:
        d = word & 0xFFF
        d -= 0x1000 if d & 0x800 else 0
    else:
        d = word & 0xFF
        d -= 0x100 if d & 0x80 else 0
    return at + 4 + 2 * d


def disc_file(track, name, sub=None):
    pvd = track.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    if sub:
        root = mkdisc.find(track, *root, sub)[2:4]
    return track.extent(*mkdisc.find(track, *root, name)[2:4])


class Tables(unittest.TestCase):
    """hook.c's session patch against mkvf2.py's list of stock values (which mkvf2.py checks on the disc)."""

    def test_the_session_words_are_mkvf2s_with_their_stock_values(self):
        at = table("patch_at")
        session, stock = patch_rows()
        self.assertEqual(list(zip(at, stock)), [tuple(w) for w in mkvf2.SESSION_WORDS])
        self.assertEqual(len(session), len(at))

    def test_each_session_word_does_what_it_is_for(self):
        session, stock = patch_rows()
        at = table("patch_at")
        s = dict(zip(at, session))
        self.assertEqual(bra_target(0x0602F18A, s[0x0602F18A]), bra_target(0x0602F18A, stock[at.index(0x0602F18A)]))
        self.assertEqual(s[0x0602F18A] >> 12, 0xA)                     # always, not only when the count is nonzero
        self.assertEqual(bra_target(0x06004344, s[0x06004344]), 0x060043CA)    # the check's "no reset" return
        self.assertEqual(s[0x06004346], 0xE000)                        # its delay slot: mov #0,r0
        self.assertEqual(s[0x0604D2C8], 0x0009)                        # slSynch's bsr slRandom: nop
        self.assertEqual(bra_target(0x0604D2C8, stock[at.index(0x0604D2C8)] & 0x0FFF | 0xA000), 0x0604D3A0)  # bsr
        self.assertEqual((s[0x06037830], s[0x06037832]), (0x000B, 0x0009))    # rts; nop
        # the draw's sts mach,r0 (each task's FRT time): mov #0,r0, as the hair/spark update skips on that time
        self.assertEqual((s[0x06004898], stock[at.index(0x06004898)]), (0xE000, 0x000A))
        self.assertLess(at.index(0x06004346), at.index(0x06004344))   # the slot before the branch
        self.assertLess(at.index(0x06037832), at.index(0x06037830))

    def test_the_session_literals_are_mkvf2s(self):
        lits = dict(mkvf2.SESSION_LITS)
        vl, pl, cl = table("vlit"), table("plit"), table("clit")
        self.assertEqual(len(set(vl)), len(vl))
        for n, t in (("NVLIT", vl), ("NPLIT", pl), ("NCLIT", cl)):
            self.assertEqual(len(t), int(re.search(r"#define %s (\d+)" % n, SRC).group(1)))
        self.assertEqual(sorted(a for a, v in lits.items() if v in (0x060FFC22, 0x060FFC23)), sorted(vl))
        self.assertEqual([a for a, v in lits.items() if v == 0x060FFC23], [0x0603DF48])
        self.assertIn("(vlit[i] == 0x0603DF48)", SRC)                 # the byte reader gets the low byte
        self.assertEqual(sorted(a for a, v in lits.items() if v == define("SGL_PER_VAR")), sorted(pl))
        self.assertEqual([lits[a] for a in cl], [define("SGL_PER_VAR") + 6, define("SGL_PER_VAR") + 7])
        self.assertEqual(len(lits), len(mkvf2.SESSION_LITS))

    def test_stock_words_flags_a_wrong_disc(self):
        game = bytearray(0x00060000)
        for at, v in mkvf2.SESSION_WORDS + mkvf2.SESSION_LITS:
            n = 2 if (at, v) in mkvf2.SESSION_WORDS else 4
            game[at - mkvf2.GAME_BASE:at - mkvf2.GAME_BASE + n] = v.to_bytes(n, "big")
        self.assertEqual(mkvf2.stock_words(game), [])
        game[0x0603DF48 - mkvf2.GAME_BASE + 3] ^= 1
        game[0x0604D2C8 - mkvf2.GAME_BASE + 1] ^= 1
        self.assertEqual(mkvf2.stock_words(game), [0x0604D2C8, 0x0603DF48])

    def test_lockstep_starts_from_one_state_on_every_console(self):
        body = function("hook_title_init")
        for want in ("patch(0)", "RNG_STATE = G.seed", "TBL_RNG[0] =", "TBL_RNG[1] =", "PAD_BLOCK[i] = PAD_BLOCK[12 + i] = 0",
                     "vf2_save_data = 0", "TASKS[i][4] = TASKS[i][5] = 0", "ls_arm()"):
            self.assertIn(want, body)
        self.assertEqual(define("TBL_RNG"), 0x06091D94)
        self.assertEqual(define("TASKS"), 0x060A96D0)
        self.assertEqual(define("PAD_BLOCK"), 0x060AE9B0)
        pad = function("hook_pad")
        self.assertIn("RNG_NEXT();", pad)
        self.assertIn("G.vblanks++;", pad)
        self.assertIn("COUNTDOWN = 1", pad)


class Save(unittest.TestCase):
    """One name, address and size for the session's save, everywhere it is written down."""

    def test_the_save_is_named_staged_and_sized_alike(self):
        args = GAMES["SBVF2"].args
        name, addr, size = args[args.index("--save") + 1].split(":")
        self.assertEqual(name.encode(), mkvf2.SAVE_NAME)
        self.assertEqual(re.search(r'#define VF2_SAVE_NAME "(\w+)"', SAVE_H).group(1).encode(), mkvf2.SAVE_NAME)
        self.assertEqual(int(addr, 16), mkvf2.SAVE_STAGE)
        self.assertEqual(int(addr, 16), define("SAVE_STAGE"))
        self.assertEqual(int(size, 16), mkvf2.SAVE_MAX)
        self.assertEqual(int(size, 16), define("LS_SAVE_MAX", SAVE_H))
        self.assertEqual(define("VF2_SAVE_BUF", SAVE_H), mkvf2.SAVE_BUF)
        self.assertEqual(int(args[args.index("--mailbox") + 1], 16), mkvf2.MAILBOX + 4)
        self.assertEqual(len(mkvf2.SAVE_NAME), len(mkvf2.RETAIL_SAVE))

    def test_the_stage_and_the_session_copy_sit_where_nothing_else_is(self):
        end = 8 + 36 + mkvf2.SAVE_MAX
        self.assertLessEqual(mkvf2.SAVE_STAGE + end, 0x00300000)              # low RAM, zeroed after the take
        at = define("VF2_DATA_AT")
        self.assertGreaterEqual(at, 0x060C6000 + 0x2000)                      # BUP_Init's work area (8 KB)
        self.assertLessEqual(at, 0x060C8000)                                  # the boot's probe Read buffer

    def test_mkonline_pins_the_match_id(self):
        self.assertEqual(MATCH_IDS["SBVF2"], "6D6A0788")
        self.assertIsNone(GAMES["SBVF2"].ref)
        self.assertTrue(GAMES["SBVF2"].retail)


class Vf2Save(unittest.TestCase):
    """vf2save.h over lssave.h, built for the host and driven call by call."""

    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.tmp, "vf2save")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(HERE), "-I",
                               str(HERE.parent / "common"), "-o", cls.exe, str(HERE / "vf2save_host.c")])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_(self, *cmds):
        out = subprocess.run([self.exe], input="\n".join(cmds) + "\n", stdout=subprocess.PIPE,
                             universal_newlines=True, timeout=10, check=True).stdout.split("\n")
        return [l for l in out if l]

    def test_the_boot_reads_the_hosts_save_then_the_data_goes(self):
        out = self.run_("stage 1 0 4 a1b2c3d4", "dump", "read VFIGHTER_ON probe", "read VFIGHTER_ON game", "dump",
                        "read VFIGHTER_ON game")
        self.assertEqual(out, ["T 0", "S 4 0 VFIGHTER_ON 1 a1b2c3d4", "= 0", "= 0 a1b2c3d4",
                               "S 4 0 VFIGHTER_ON 0 a1b2c3d4", "= 5 00000000"])

    def test_after_the_data_goes_a_write_keeps_the_header_and_only_the_host_writes(self):
        host = self.run_("stage 1 1 4 a1b2c3d4", "read VFIGHTER_ON game", "write VFIGHTER_ON 0102", "dump")
        guest = self.run_("stage 1 0 4 a1b2c3d4", "read VFIGHTER_ON game", "write VFIGHTER_ON 0102", "dump")
        self.assertEqual(host[2:], ["R 4", "= 0", "S 2 1 VFIGHTER_ON 0 a1b2c3d4"])
        self.assertEqual(guest[2:], ["= 0", "S 2 0 VFIGHTER_ON 0 a1b2c3d4"])

    def test_a_host_with_no_save_boots_the_fresh_one_it_writes(self):
        out = self.run_("stage 1 1 0 00", "read VFIGHTER_ON probe", "read VFIGHTER_ON game", "write VFIGHTER_ON c0ffee01",
                        "read VFIGHTER_ON game", "dump")
        self.assertEqual(out[1:], ["= 5", "= 5 00000000", "R 4", "= 0", "= 0 c0ffee01", "S 4 1 VFIGHTER_ON 0 c0ffee01"])

    def test_the_title_init_drop_ends_the_data_too(self):
        out = self.run_("stage 1 0 4 a1b2c3d4", "drop", "read VFIGHTER_ON probe", "dump")
        self.assertEqual(out[1:], ["= 5", "S 4 0 VFIGHTER_ON 0 a1b2c3d4"])

    def test_a_session_keeps_only_the_online_save(self):
        out = self.run_("stage 1 1 0 00", "write VF2_VWM__GZ 0a0b", "read VF2_VWM__GZ game", "write VFIGHTER_OM 01",
                        "write VFIGHTER_ON 0102", "dump")
        self.assertEqual([l for l in out if l[0] in "=R"], ["= 4", "= 5 00000000", "= 4", "R 4", "= 0"])
        self.assertEqual(out[-1], "S 2 1 VFIGHTER_ON 1 01020000")

    def test_no_session_or_a_bad_stage_takes_nothing(self):
        self.assertEqual(self.run_("stage 0 1 4 a1b2c3d4", "dump"), ["T 1", "S 9999 0  0 00000000"])
        self.assertEqual(self.run_("stage-bad", "dump"), ["S 9999 0  0 00000000"])

    def test_date_conversion_is_the_consoles_own_and_offline_every_call_is(self):
        self.assertEqual(self.run_("stage 1 0 0 00", "getdate"), ["T 0", "R 9", "= 119"])
        out = self.run_("stage 0 0 0 00", "write VFIGHTER2_X 0a", "read VFIGHTER2_X game", "stat")
        self.assertEqual(out, ["T 1", "R 4", "= 119", "R 5", "= 119 00000000", "R 3", "= 119"])


@unittest.skipUnless((HERE / "build" / "hook.sym").exists(), "needs ./build.sh")
class Layout(unittest.TestCase):
    """The release build's regions against what the game and the switchboard use."""

    def setUp(self):
        self.sym = mkvf2.symbols(HERE / "build" / "hook.sym")

    def test_a_reset_returns_through_aethers_guard(self):
        """A+B+C+Start's leave (the helper's RESET) takes Aether's quick return, keeping the call, not SYSRES."""
        self.assertNotIn("#define LS_NO_GUARD", SRC)
        lst = (HERE / "build" / "hook.lst").read_text().split("<_ls_sysres>:")[1].split("\n\n")[0]
        self.assertIn("jmp", lst)

    def test_the_hook_sits_in_the_ip_tail_below_the_mailbox(self):
        self.assertEqual(self.sym["_hook_pad"], mkvf2.HOOK_BASE)
        self.assertLessEqual(self.sym["_hook_end"], mkvf2.MAILBOX)

    def test_bss_clears_the_fake_records_and_aethers_stub(self):
        per, port2 = define("FAKE_PER"), define("PORT2")
        self.assertGreaterEqual(per, 0x06002100)                              # past the IP header GFS reads
        self.assertGreaterEqual(self.sym["_bss_start"], per + port2 + 6)
        self.assertLessEqual(self.sym["_bss_end"], 0x06002800)
        self.assertEqual(self.sym["_save_head"] % 4, 0)                       # lssave.h reads its date as a long


@unittest.skipUnless(CUE, "needs VF2_CUE")
class Disc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vf2-test-")
        cls.src = mkdisc.Track(Path(CUE).parent / mkdisc.parse_cue(Path(CUE))[0])
        cls.game = disc_file(cls.src, "AAAVF2.BIN")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def build(self, *extra):
        out = Path(tempfile.mkdtemp(dir=self.tmp))
        for f in mkdisc.parse_cue(Path(CUE))[1:]:
            (out / f).touch()                   # the audio tracks: mkvf2.py links them, these tests never read them
        subprocess.run(["/usr/bin/python3", "-I", str(HERE / "mkvf2.py"), CUE, str(out), "--hook",
                        str(HERE / "build" / "hook.bin")] + list(extra), check=True, stdout=subprocess.DEVNULL)
        return mkdisc.Track(out / "SBVF2 (Track 01).bin")

    def test_the_source_holds_every_stock_value_the_session_restores(self):
        self.assertEqual(mkvf2.stock_words(self.game), [])
        g = lambda a: int.from_bytes(self.game[a - mkvf2.GAME_BASE:a - mkvf2.GAME_BASE + 2], "big")  # noqa: E731
        self.assertEqual(g(0x060043CA), 0x4F26)                               # lds.l @r15+,pr: the check's exit
        self.assertEqual(g(0x0604D2C8 + 2), 0x0009)                           # the bsr's own delay slot
        name = mkvf2.SAVE_NAME_AT - mkvf2.GAME_BASE
        self.assertEqual(self.game[name:name + 12], mkvf2.RETAIL_SAVE + b"\0")

    def check_game(self, t):
        sym = mkvf2.symbols(HERE / "build" / "hook.sym")
        game = disc_file(t, "AAAVF2.BIN")
        changed = [i for i in range(len(game)) if game[i] != self.game[i]]
        for lit, old, name in mkvf2.LITS:
            off = lit - mkvf2.GAME_BASE
            self.assertEqual(int.from_bytes(game[off:off + 4], "big"), sym[name], hex(lit))
        name_at = mkvf2.SAVE_NAME_AT - mkvf2.GAME_BASE
        self.assertEqual(game[name_at:name_at + 12], b"VFIGHTER_ON\0")
        allowed = set(range(name_at, name_at + 11))
        for lit, _, _ in mkvf2.LITS:
            allowed |= set(range(lit - mkvf2.GAME_BASE, lit - mkvf2.GAME_BASE + 4))
        self.assertTrue(set(changed) <= allowed)
        self.assertEqual(disc_file(t, "BACKUP.BIN"), disc_file(self.src, "BACKUP.BIN"))   # nothing to unlock

    def test_plain_boots_the_stock_ip_with_the_hook_in_its_tail(self):
        t = self.build("--plain")
        ip = b"".join(t.user(n) for n in range(4))
        self.assertEqual(int.from_bytes(ip[mkvf2.IP_JUMP_LIT:mkvf2.IP_JUMP_LIT + 4], "big"),
                         mkvf2.symbols(HERE / "build" / "hook.sym")["_hook_boot"])
        self.check_game(t)

    @unittest.skipUnless((LIB / "FLD_KNL.BIN").exists(), "needs Sega's XBAND files (SB_XBAND_LIB or lib/)")
    def test_the_h2h_layout_lists_the_library_files_first_and_the_game_twice(self):
        t = self.build("--lib", str(LIB))
        pvd = t.user(16)
        root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
        names = [r[1] for r in mkdisc.records(t, *root) if r[1] not in (".", "..")]
        stock_pvd = self.src.user(16)
        sroot = struct.unpack("<I", stock_pvd[158:162])[0], struct.unpack("<I", stock_pvd[166:170])[0]
        stock = [r[1] for r in mkdisc.records(self.src, *sroot) if r[1] not in (".", "..")]
        self.assertEqual(names, ["0", "FLD_KNL.BIN", "VF", "VF2IP.BIN", "VFINFO", "XBAND", "XBMAP.BIN"] + stock)
        self.assertLessEqual(len(names) + 2, mkvf2.GFS_DIR_MAX)              # the game's directory table
        vf = mkdisc.find(t, *root, "VF")
        self.assertEqual(vf[0], 4)                                            # FLD_KNL's game directory fid
        self.assertEqual([r[1] for r in mkdisc.records(t, vf[2], vf[3]) if r[1] not in (".", "..")], stock)
        self.assertEqual(disc_file(t, "AAAVF2.BIN", "VF"), disc_file(t, "AAAVF2.BIN"))
        self.check_game(t)


if __name__ == "__main__":
    unittest.main()
