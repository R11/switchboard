#!/usr/bin/env python3
"""hook.c, fvsave.h and mkfv.py against each other and against the disc, on the host.

  /usr/bin/python3 -m unittest -v test_mkfv      (from patches/fighting-vipers; needs a host cc)
  FV_CUE="Fighting Vipers (USA) (6S).cue" [SB_XBAND_LIB=DIR] /usr/bin/python3 -m unittest -v test_mkfv
FV_CUE adds the disc tests (mkfv.py --plain, and the XBAND layout when Sega's XBAND files are in SB_XBAND_LIB or lib/);
the hook layout tests need ./build.sh. Neither writes to FV_CUE's folder."""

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
import mkfv  # noqa: E402
import mkdisc  # noqa: E402
from mkonline import GAMES, MATCH_IDS  # noqa: E402

CUE = os.environ.get("FV_CUE")
LIB = Path(os.environ.get("SB_XBAND_LIB", str(REPO / "lib")))
SRC = (HERE / "hook.c").read_text()
SAVE_H = (HERE / "fvsave.h").read_text()


def define(name, src=SRC):
    return int(re.search(r"#define %s\s+\(?(?:\([^)]*\))?\(?(0x[0-9A-Fa-f]+)" % name, src).group(1), 16)


def table(name):
    body = re.search(r"%s\[[A-Z0-9_]*\] = \{(.*?)\};" % name, SRC, re.S).group(1)
    return [int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", body)]


def patch_rows():
    body = re.search(r"patch_val\[2\]\[NPATCH\] = \{(.*?)\};", SRC, re.S).group(1)
    return [[int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", row)] for row in re.findall(r"\{([^}]*)\}", body)]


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
    """hook.c's session patch against mkfv.py's list of stock values (which mkfv.py checks on the disc)."""

    def test_the_session_words_are_mkfvs_with_their_stock_values(self):
        at = table("patch_at")
        session, stock = patch_rows()
        self.assertEqual(list(zip(at, stock)), [tuple(w) for w in mkfv.SESSION_WORDS])
        self.assertEqual(len(session), len(at))

    def test_each_session_branch_goes_where_the_stock_one_did(self):
        session, stock = patch_rows()
        at = table("patch_at")
        title = at.index(0x06029112)
        self.assertEqual(bra_target(at[title], session[title]), bra_target(at[title], stock[title]))
        self.assertEqual(bra_target(0x060228F0, session[at.index(0x060228F0)]), 0x06022970)  # the "no reset" return
        self.assertEqual(session[at.index(0x060228F2)], 0xE000)     # its delay slot: mov #0,r0
        self.assertEqual((session[at.index(0x0603109C)], session[at.index(0x0603109E)]), (0x000B, 0x0009))  # rts; nop

    def test_the_session_literals_are_mkfvs(self):
        lits = dict(mkfv.SESSION_LITS)
        vl, pl = table("vlit"), table("plit")
        self.assertEqual(len(set(vl)), len(vl))
        self.assertEqual(sorted(a for a, v in lits.items() if v == define("VBLANKS")), sorted(vl))
        self.assertEqual(sorted(a for a, v in lits.items() if v == define("SGL_PER_VAR")), sorted(pl))
        self.assertEqual(sorted(a for a, v in lits.items() if v == define("EDSR_VAR")),
                         sorted((define("EDSR_STORE"), define("EDSR_GET"))))
        self.assertEqual(len(lits), len(mkfv.SESSION_LITS))

    def test_stock_words_flags_a_wrong_disc(self):
        game = bytearray(0x00060000)
        sele = bytearray(0x7000)
        for at, v in mkfv.SESSION_WORDS + mkfv.SESSION_LITS:
            blob, base = (sele, mkfv.SELEPROG_BASE) if at < mkfv.GAME_BASE else (game, mkfv.GAME_BASE)
            n = 2 if (at, v) in mkfv.SESSION_WORDS else 4
            blob[at - base:at - base + n] = v.to_bytes(n, "big")
        self.assertEqual(mkfv.stock_words(game, sele), [])
        sele[0x05C79888 - mkfv.SELEPROG_BASE] ^= 1
        game[0x06057C38 - mkfv.GAME_BASE + 1] ^= 1
        self.assertEqual(mkfv.stock_words(game, sele), [0x06057C38, 0x05C79888])


class Save(unittest.TestCase):
    """One name, address and size for the session's save, everywhere it is written down."""

    def test_the_save_is_named_staged_and_sized_alike(self):
        args = GAMES["SBFV"].args
        name, addr, size = args[args.index("--save") + 1].split(":")
        self.assertEqual(name.encode(), mkfv.SAVE_NAME)
        self.assertEqual(re.search(r'#define FV_SAVE_NAME "(\w+)"', SAVE_H).group(1).encode(), mkfv.SAVE_NAME)
        self.assertEqual(int(addr, 16), mkfv.SAVE_STAGE)
        self.assertEqual(int(addr, 16), define("SAVE_STAGE"))
        self.assertEqual(int(size, 16), mkfv.SAVE_MAX)
        self.assertEqual(int(size, 16), define("LS_SAVE_MAX"))
        self.assertEqual(int(args[args.index("--mailbox") + 1], 16), mkfv.MAILBOX + 4)
        self.assertLessEqual(len(mkfv.SAVE_NAME), len(mkfv.RETAIL_SAVE))

    def test_the_stage_and_the_session_copy_sit_where_nothing_else_is(self):
        end = 8 + 36 + mkfv.SAVE_MAX
        self.assertLessEqual(mkfv.SAVE_STAGE + end, 0x00300000)              # low RAM, zeroed after the move
        at = define("LS_SAVE_AT")
        self.assertGreaterEqual(at, 0x0609D7E4)                               # the game's bss ends here
        self.assertLessEqual(at + end, 0x060A4000)                            # its first buffer (the staff roll)

    def test_mkonline_pins_the_match_id(self):
        self.assertEqual(MATCH_IDS["SBFV"], "0C542E8C")
        self.assertIsNone(GAMES["SBFV"].ref)
        self.assertTrue(GAMES["SBFV"].retail)


class FvSave(unittest.TestCase):
    """fvsave.h over lssave.h, built for the host and driven call by call."""

    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.tmp, "fvsave")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(HERE), "-o", cls.exe,
                               str(HERE / "fvsave_host.c")])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_(self, *cmds):
        out = subprocess.run([self.exe], input="\n".join(cmds) + "\n", stdout=subprocess.PIPE,
                             universal_newlines=True, timeout=10, check=True).stdout.split("\n")
        return [l for l in out if l]

    def test_a_session_keeps_only_the_online_save(self):
        out = self.run_("session 1", "own 1", "none", "write FVIPER_ON 0102", "write FVIPER_RP1 0a0b0c",
                        "write FVIPER_ONX 01", "read FVIPER_RP1", "dump")
        self.assertEqual([l for l in out if l[0] in "=R"], ["R 4", "= 0", "= 4", "= 4", "= 5"])
        self.assertEqual(out[-1], "S 2 1 FVIPER_ON")

    def test_a_guest_refuses_a_replay_as_the_host_does(self):
        out = self.run_("session 1", "own 0", "none", "write FVIPER_SB2 0a", "dump")
        self.assertEqual(out, ["= 4", "S 0 0 "])

    def test_date_conversion_is_the_consoles_own_in_a_session_too(self):
        self.assertEqual(self.run_("session 1", "none", "getdate"), ["R 9", "= 119"])
        self.assertEqual(self.run_("session 0", "getdate"), ["R 9", "= 119"])

    def test_outside_a_session_every_call_is_the_consoles_own(self):
        out = self.run_("session 0", "write FVIPER_RP1 0a", "read FVIPER_MAST", "stat")
        self.assertEqual(out, ["R 4", "= 119", "R 5", "= 119", "R 3", "= 119"])


@unittest.skipUnless((HERE / "build" / "hook.sym").exists(), "needs ./build.sh")
class Layout(unittest.TestCase):
    """The release build's regions against what the game and the switchboard use."""

    def setUp(self):
        self.sym = mkfv.symbols(HERE / "build" / "hook.sym")

    def test_a_reset_returns_through_aethers_guard(self):
        """A+B+C+Start's leave (the helper's RESET) takes Aether's quick return, keeping the call, not SYSRES."""
        self.assertNotIn("#define LS_NO_GUARD", SRC)
        lst = (HERE / "build" / "hook.lst").read_text().split("<_ls_sysres>:")[1].split("\n\n")[0]
        self.assertIn("jmp", lst)

    def test_the_hook_sits_in_the_ip_tail_below_the_mailbox(self):
        self.assertEqual(self.sym["_hook_pad"], mkfv.HOOK_BASE)
        self.assertLessEqual(self.sym["_hook_end"], mkfv.MAILBOX)

    def test_bss_clears_the_fake_records_and_aethers_stub(self):
        per, port2 = define("FAKE_PER"), define("PORT2")
        self.assertGreaterEqual(per, 0x06002100)                              # past the IP header GFS reads
        self.assertGreaterEqual(self.sym["_bss_start"], per + port2 + 6)
        self.assertLessEqual(self.sym["_bss_end"], 0x06002800)


@unittest.skipUnless(CUE, "needs FV_CUE")
class Disc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="fv-test-")
        cls.src = mkdisc.Track(Path(CUE).parent / mkdisc.parse_cue(Path(CUE))[0])
        cls.game, cls.sele = disc_file(cls.src, "AAFV.BIN"), disc_file(cls.src, "SELEPROG.BIN")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def build(self, *extra):
        out = Path(tempfile.mkdtemp(dir=self.tmp))
        for f in mkdisc.parse_cue(Path(CUE))[1:]:
            (out / f).touch()                   # the audio tracks: mkfv.py links them, these tests never read them
        subprocess.run(["/usr/bin/python3", "-I", str(HERE / "mkfv.py"), CUE, str(out), "--hook",
                        str(HERE / "build" / "hook.bin")] + list(extra), check=True, stdout=subprocess.DEVNULL)
        return mkdisc.Track(out / "SBFV (Track 01).bin")

    def test_the_source_holds_every_stock_value_the_session_restores(self):
        self.assertEqual(mkfv.stock_words(self.game, self.sele), [])
        g = lambda a: int.from_bytes(self.game[a - mkfv.GAME_BASE:a - mkfv.GAME_BASE + 2], "big")  # noqa: E731
        self.assertEqual(bra_target(0x06022938, g(0x06022938)), 0x06022970)  # the check's own "no reset" exit

    def check_game(self, t):
        sym = mkfv.symbols(HERE / "build" / "hook.sym")
        game = disc_file(t, "AAFV.BIN")
        changed = [i for i in range(len(game)) if game[i] != self.game[i]]
        for lit, old, name in mkfv.LITS:
            off = lit - mkfv.GAME_BASE
            self.assertEqual(int.from_bytes(game[off:off + 4], "big"), sym[name], hex(lit))
        name_at = mkfv.SAVE_NAME_AT - mkfv.GAME_BASE
        self.assertEqual(game[name_at:name_at + 12], b"FVIPER_ON\0\0\0")
        allowed = set(range(name_at, name_at + 11))
        for lit, _, _ in mkfv.LITS:
            allowed |= set(range(lit - mkfv.GAME_BASE, lit - mkfv.GAME_BASE + 4))
        self.assertTrue(set(changed) <= allowed)
        bup = disc_file(t, "BACKUP.BIN")
        stock = disc_file(self.src, "BACKUP.BIN")
        self.assertEqual(bup[0x80:0x82], b"\x87\xff")                         # Mahler, bit 9, Kumachan, B.M.
        self.assertEqual(int.from_bytes(bup[0x48:0x4C], "big"), 200)
        self.assertEqual(int.from_bytes(bup[0xAF0:0xAF2], "big"), 300)
        self.assertEqual(sum(a != b for a, b in zip(bup, stock)), 4)          # 00FF->87FF, 00->C8, 0000->012C
        self.assertEqual(disc_file(t, "SELEPROG.BIN"), self.sele)             # patched in RAM only, in a session

    def test_plain_boots_the_stock_ip_with_the_hook_in_its_tail(self):
        t = self.build("--plain")
        ip = b"".join(t.user(n) for n in range(4))
        self.assertEqual(int.from_bytes(ip[mkfv.IP_JUMP_LIT:mkfv.IP_JUMP_LIT + 4], "big"),
                         mkfv.symbols(HERE / "build" / "hook.sym")["_hook_boot"])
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
        self.assertEqual(names, ["0", "FLD_KNL.BIN", "FV", "FVINFO", "FVIP.BIN", "XBAND", "XBMAP.BIN"] + stock)
        self.assertLessEqual(len(names) + 2, 256)                             # the game's GFS_Init table
        fv = mkdisc.find(t, *root, "FV")
        self.assertEqual([r[1] for r in mkdisc.records(t, fv[2], fv[3]) if r[1] not in (".", "..")], stock)
        self.assertEqual(disc_file(t, "AAFV.BIN", "FV"), disc_file(t, "AAFV.BIN"))
        self.check_game(t)


if __name__ == "__main__":
    unittest.main()
