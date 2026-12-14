#!/usr/bin/env python3
"""mkonline.py on a single-FILE cue (one .bin holding every track, INDEX offsets per track) against the same disc as
a Redump set (one .bin per track): the same Track 01 md5 and the same built disc.
/usr/bin/python3 -m unittest -v test_mkonline"""

import contextlib
import hashlib
import io
import os
import random
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
import mkdisc  # noqa: E402
import mkonline  # noqa: E402
from mkcue import mode1_sector  # noqa: E402

SECTOR = 2352


def _rec(name, lba, size, is_dir):
    n = name.encode()
    r = bytearray(33 + len(n) + (len(n) + 1) % 2)
    r[0] = len(r)
    r[2:6], r[6:10] = struct.pack("<I", lba), struct.pack(">I", lba)
    r[10:14], r[14:18] = struct.pack("<I", size), struct.pack(">I", size)
    r[25] = 2 if is_dir else 0
    r[32] = len(n)
    r[33:33 + len(n)] = n
    return bytes(r)


def xband_track01():
    """A stock XBAND disc's Track 01 as mkdisc.py reads it: XBMAP.BIN, XBINFO/GAMEINFO.BIN + XBLIB.BIN, XBIP.BIN,
    FLD_KNL.BIN, GAME/0.BIN and XBAND/XBAND.BIN, every sector MODE1 with EDC/ECC."""
    files = {}
    xbmap = bytearray(64)
    for k, s in enumerate((b"GAME", b"XBINFO", b"GAMEINFO.BIN")):
        xbmap[4 + 16 * k:4 + 16 * k + len(s)] = s
    xbmap[52] = 1
    info = bytearray(288)
    info[0:4] = struct.pack(">I", 0x10004)
    info[8:8 + 9] = b"TEST GAME"
    info[0xC8:0xC8 + 8], info[0xD8:0xD8 + 9] = b"XBIP.BIN", b"XBLIB.BIN"
    sizes = {"XBMAP.BIN": bytes(xbmap), "GAMEINFO.BIN": bytes(info), "XBLIB.BIN": b"L" * 3000,
             "XBIP.BIN": b"I" * 0x200, "FLD_KNL.BIN": b"F" * 77, "0.BIN": b"G" * 2100,
             "XBAND.BIN": b"#121#\x00".ljust(8 * 2048, b"X")}
    lba = 24
    for n, b in sizes.items():
        files[n] = (lba, b)
        lba += -(-len(b) // 2048)
    root = (_rec("\0", 18, 2048, True) + _rec("\1", 18, 2048, True) + _rec("FLD_KNL.BIN;1", files["FLD_KNL.BIN"][0], 77, False)
            + _rec("GAME", 20, 2048, True) + _rec("XBAND", 21, 2048, True) + _rec("XBINFO", 19, 2048, True)
            + _rec("XBIP.BIN;1", files["XBIP.BIN"][0], 0x200, False)
            + _rec("XBMAP.BIN;1", files["XBMAP.BIN"][0], 64, False))
    sub = lambda me, names: (_rec("\0", me, 2048, True) + _rec("\1", 18, 2048, True) +
                             b"".join(_rec(n + ";1", files[n][0], len(files[n][1]), False) for n in names))
    sectors = {18: root, 19: sub(19, ("GAMEINFO.BIN", "XBLIB.BIN")), 20: sub(20, ("0.BIN",)), 21: sub(21, ("XBAND.BIN",))}
    pvd = bytearray(2048)
    pvd[0], pvd[1:6], pvd[6] = 1, b"CD001", 1
    pvd[156:156 + 34] = _rec("\0", 18, 2048, True)
    sectors[16] = bytes(pvd)
    for n, (at, b) in files.items():
        for k in range(0, len(b), 2048):
            sectors[at + k // 2048] = b[k:k + 2048]
    return b"".join(bytes(mode1_sector(n, sectors.get(n, b"").ljust(2048, b"\0"))) for n in range(lba + 2))


# The disc: Track 01 data, then audio tracks given as (pregap sectors or None for no INDEX 00, sectors after INDEX 01).
AUDIO = [(2, 5), (3, 4), (None, 6), (2, 3)]


def msf(n):
    return "%02d:%02d:%02d" % (n // 4500, n // 75 % 60, n % 75)


def make_sets(root, stem="Test Game (USA)"):
    """The same disc twice: root/single (one .bin) and root/redump (one .bin per track, Redump's names and cue)."""
    rnd = random.Random(14)
    t1 = xband_track01()
    tracks = [t1] + [bytes(rnd.getrandbits(8) for _ in range(((pre or 0) + n) * SECTOR)) for pre, n in AUDIO]
    single, redump = Path(root, "single"), Path(root, "redump")
    single.mkdir(parents=True)
    redump.mkdir(parents=True)
    (single / (stem + ".bin")).write_bytes(b"".join(tracks))
    s = ['FILE "%s.bin" BINARY' % stem, "  TRACK 01 MODE1/2352", "    INDEX 01 00:00:00"]
    r = ['FILE "%s (Track 1).bin" BINARY' % stem, "  TRACK 01 MODE1/2352", "    INDEX 01 00:00:00"]
    (redump / ("%s (Track 1).bin" % stem)).write_bytes(t1)
    at = len(t1) // SECTOR
    for k, (pre, n) in enumerate(AUDIO):
        no = k + 2
        (redump / ("%s (Track %d).bin" % (stem, no))).write_bytes(tracks[no - 1])
        s.append("  TRACK %02d AUDIO" % no)
        r += ['FILE "%s (Track %d).bin" BINARY' % (stem, no), "  TRACK %02d AUDIO" % no]
        if pre is not None:
            s.append("    INDEX 00 %s" % msf(at))
            r.append("    INDEX 00 00:00:00")
        s.append("    INDEX 01 %s" % msf(at + (pre or 0)))
        r.append("    INDEX 01 %s" % msf(pre or 0))
        at += (pre or 0) + n
    (single / (stem + ".cue")).write_bytes(("\r\n".join(s) + "\r\n").encode())
    (redump / (stem + ".cue")).write_bytes(("\r\n".join(r) + "\r\n").encode())
    return single / (stem + ".cue"), redump / (stem + ".cue"), hashlib.md5(t1).hexdigest()


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(Path(folder).rglob("*")) if p.is_file()}


class SingleFileCue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sb-mkonline-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.single, self.redump, self.t1_md5 = make_sets(self.tmp)
        image = Path(self.tmp, "switchboard.bin")
        image.write_bytes(b"SWITCHBOARD IMAGE".ljust(1024, b"\x5a"))
        game = mkonline.Game("Test Game (USA)", "Test Game (USA), test", self.t1_md5, None,
                             ["--dial", "#121#", "--wait", "#021#"], None)
        for name, value in (("IMAGE", image), ("GAMES", {"SBTEST": game})):
            old = getattr(mkonline, name)
            setattr(mkonline, name, value)
            self.addCleanup(setattr, mkonline, name, old)

    def make(self, cue, out):
        out.mkdir()                 # main() makes OUTDIR
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(mkonline.make("SBTEST", str(cue), str(out)))
        return mkonline.disc_dir(Path(out, "AetherOnlineGames"), "SBTEST")

    def test_track01_md5_is_track_01s_bytes_in_both(self):
        self.assertEqual(mkonline.track01_md5(self.redump), self.t1_md5)
        self.assertEqual(mkonline.track01_md5(self.single), self.t1_md5)

    def test_split_gives_the_redump_set(self):
        out = Path(self.tmp, "split")
        cue = mkdisc.split_cue(self.single, out)
        self.assertEqual(cue.name, self.redump.name)
        self.assertEqual(tree(out), tree(self.redump.parent))

    def test_a_redump_set_is_not_split(self):
        self.assertFalse(mkdisc.needs_split(self.redump))
        self.assertTrue(mkdisc.needs_split(self.single))

    def test_built_disc_is_the_same(self):
        a = self.make(self.redump, Path(self.tmp, "out-redump"))
        b = self.make(self.single, Path(self.tmp, "out-single"))
        ta, tb = tree(a), tree(b)
        self.assertEqual(sorted(ta), sorted(tb))
        self.assertEqual(ta, tb)
        self.assertIn("out.desc", ta)
        self.assertEqual(len([n for n in ta if n.endswith(".bin")]), 1 + len(AUDIO))
        self.assertEqual(os.listdir(Path(self.tmp, "out-single")), ["AetherOnlineGames"])      # no temp folder left behind
        self.assertEqual(tree(self.single.parent), tree(make_sets(Path(self.tmp, "again"))[0].parent))  # SOURCE untouched

    def test_all_finds_a_single_file_image(self):
        out = Path(self.tmp, "out-all")
        argv = sys.argv
        sys.argv = ["mkonline.py", "all", str(self.single.parent), str(out)]
        try:
            with contextlib.redirect_stdout(io.StringIO()) as log, self.assertRaises(SystemExit) as e:
                mkonline.main()
        finally:
            sys.argv = argv
        self.assertEqual(e.exception.code, 0, log.getvalue())
        self.assertTrue(mkonline.disc_cue(out / "AetherOnlineGames", "SBTEST").is_file())

    def test_a_cue_with_a_gap_before_track_01_is_refused(self):
        text = self.single.read_bytes().replace(b"INDEX 01 00:00:00", b"INDEX 01 00:00:01", 1)
        self.single.write_bytes(text)
        with self.assertRaises(SystemExit):
            mkdisc.split_cue(self.single, Path(self.tmp, "bad"))


class DisplayNames(SingleFileCue):
    """A release disc's folder, cue and tracks carry its display name (mkaether.py DISPLAY_NAMES), never its code."""

    def setUp(self):
        super().setUp()
        old = mkonline.DISPLAY_NAMES
        mkonline.DISPLAY_NAMES = {"SBTEST": "Test Game (Aether)"}
        self.addCleanup(setattr, mkonline, "DISPLAY_NAMES", old)

    def test_the_folder_cue_and_every_track_are_named_for_the_game(self):
        out = Path(self.tmp, "out")
        out.mkdir()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(mkonline.make("SBTEST", str(self.redump), str(out)))
        d = out / "AetherOnlineGames" / "Test Game (Aether)"
        names = ["Test Game (Aether) (Track %d).bin" % n for n in range(1, 2 + len(AUDIO))]
        self.assertEqual(sorted(os.listdir(str(out / "AetherOnlineGames"))), ["Test Game (Aether)"])
        self.assertEqual(sorted(os.listdir(str(d))), sorted(names + ["Test Game (Aether).cue", "out.desc"]))
        cue = d / "Test Game (Aether).cue"
        self.assertEqual(mkonline.disc_cue(out / "AetherOnlineGames", "SBTEST"), cue)
        self.assertEqual([f["name"] for f in mkdisc.cue_sheet(cue)[1]], names)
        self.assertEqual((d / "out.desc").read_bytes(), mkonline.desc(cue))
        for k, (pre, n) in enumerate(AUDIO):          # the audio tracks are the source's bytes
            self.assertEqual((d / names[k + 1]).read_bytes(),
                             (self.redump.parent / ("Test Game (USA) (Track %d).bin" % (k + 2))).read_bytes())
        self.assertNotIn("SBTEST", cue.read_text())

    def test_an_older_build_in_a_codes_folder_is_still_found(self):
        old = self.make_old()
        self.assertEqual(mkonline.disc_cue(old.parent.parent, "SBTEST"), old)

    def make_old(self):
        mkonline.DISPLAY_NAMES = {}
        out = Path(self.tmp, "old")
        d = self.make(self.redump, out)
        self.assertEqual(d.name, "SBTEST")
        return d / "SBTEST.cue"


class UtilityDiscs(unittest.TestCase):
    def test_the_lobby_and_link_test_discs_are_copied_under_their_display_names(self):
        tmp = Path(tempfile.mkdtemp(prefix="sb-utility-"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        for code in mkonline.UTILITY:
            (tmp / "build" / code).mkdir(parents=True)
            (tmp / "build" / code / (code + ".bin")).write_bytes(code.encode() * 100)
            (tmp / "build" / code / (code + ".cue")).write_text('FILE "%s.bin" BINARY\n  TRACK 01 MODE1/2352\n'
                                                                '    INDEX 01 00:00:00\n' % code)
        for name, value in (("HERE", tmp), ("KIT", False)):
            old = getattr(mkonline, name)
            setattr(mkonline, name, value)
            self.addCleanup(setattr, mkonline, name, old)
        (tmp / "out").mkdir()
        self.assertEqual(mkonline.utility_discs(tmp / "out"), list(mkonline.UTILITY))
        for code, name in (("SBLOBBY", "Switchboard Lobby (Aether)"), ("SBLINK", "Link Test (Aether)")):
            d = tmp / "out" / "AetherOnlineGames" / name
            self.assertEqual(sorted(os.listdir(str(d))), [name + " (Track 1).bin", name + ".cue"])
            self.assertEqual((d / (name + " (Track 1).bin")).read_bytes(), code.encode() * 100)
            self.assertEqual(mkonline.disc_cue(tmp / "out" / "AetherOnlineGames", code), d / (name + ".cue"))


class ReleaseNames(unittest.TestCase):
    def test_every_release_disc_has_a_plain_title_that_fits(self):
        import re
        release = {d for d, g in mkonline.GAMES.items() if g.retail}
        self.assertEqual(set(mkonline.TITLES), release)
        for disc, t in mkonline.TITLES.items():
            self.assertTrue(0 < len(t) <= 24 and t == t.upper() and t.isascii(), t)
            self.assertIsNone(re.search(r"\b\d+P\b|XBAND", t), t)

    def test_every_discs_save_fits_the_switchboard_and_the_helper(self):
        import re
        from test_games import sb as sbhelper     # SBHELPER_UNDER_TEST's copy when set
        m = re.search(r"g_save\[BUPRAW_DIR \+ (0x[0-9A-Fa-f]+)\]", Path(REPO, "main.c").read_text())
        buf = int(m.group(1), 16)
        self.assertEqual(sbhelper.SAVE_MAX, 36 + buf)
        for disc, g in mkonline.GAMES.items():
            if "--save" in g.args:
                size = int(g.args[g.args.index("--save") + 1].split(":")[2], 16)
                self.assertLessEqual(size, buf, disc)

    def test_every_release_disc_has_a_name_the_satiator_path_can_hold(self):
        h = Path(REPO, "satlaunch.h").read_text()
        dir_max = int(h.split("#define SAT_DIR_MAX", 1)[1].split()[0])
        for disc, g in mkonline.GAMES.items():
            if not g.retail:
                continue
            name = mkonline.disc_name(disc)
            self.assertNotEqual(name, disc, "%s: no DISPLAY_NAMES entry" % disc)
            self.assertLess(len(name), dir_max - 8, name)                     # satlaunch.c sat_find's names[]
            self.assertLess(len(name + " (Track 01).bin"), 63, name)          # folder_match's bin[64]
            self.assertLessEqual(len(name.encode("ascii")), len(name))


if __name__ == "__main__":
    unittest.main()
