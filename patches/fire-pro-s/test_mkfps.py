#!/usr/bin/env python3
"""mkfps.py: the Fire Pro Wrestling S disc from the vanilla Redump image, with kactusken's English built in.

  python3 -m unittest -v test_mkfps                 (from patches/fire-pro-s)

With the vanilla Redump "Fire Prowrestling S - 6Men Scramble (Japan) (2M)" image (never committed):
  FPS_CUE="...(Japan) (2M).cue" SB_XBAND_LIB=lib python3 -m unittest -v test_mkfps
FPS_CUE is a Redump split cue, or one .bin for the whole disc (mkdisc.split_cue cuts it first, as mkonline does).
SB_IMAGE=build/switchboard.bin (default: the checkout's) also runs mkdisc.py on the result, as mkonline.py does.
With build/hook.bin (build.sh) the disc is built with the hook, as mkonline.py builds it."""

import hashlib
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
import mkfps  # noqa: E402
from mkdisc import Track, find, needs_split, parse_cue, records, split_cue  # noqa: E402

CUE = os.environ.get("FPS_CUE", "")
LIB = Path(os.environ.get("SB_XBAND_LIB", str(ROOT / "lib")))
IMAGE = Path(os.environ.get("SB_IMAGE", str(ROOT / "build" / "switchboard.bin")))
HOOK = HERE / "build" / "hook.bin"


class FakeIP:
    """A Track with only an IP: the game's first-read address and jmp literal, zero tail (game_ip reads sectors 0-3)."""

    def __init__(self, tail=b""):
        ip = bytearray(mkfps.IP_SIZE)
        for off in (mkfps.IP_FIRST_READ, mkfps.IP_JUMP_LIT):
            ip[off:off + 4] = struct.pack(">I", mkfps.GAME_BASE)
        ip[0xE40:0xE40 + len(tail)] = tail
        self.ip = bytes(ip)

    def user(self, n):
        return self.ip[n * 2048:(n + 1) * 2048]


def md5(path):
    h = hashlib.md5()
    with open(str(path), "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def run(*args):
    return subprocess.run([sys.executable, "-I"] + [str(a) for a in args], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, universal_newlines=True)


class Inputs(unittest.TestCase):
    def test_refuses_non_vanilla(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t1.bin"
            p.write_bytes(b"\0" * 2352 * 16)
            with self.assertRaises(mkfps.PatchError):
                mkfps.check_vanilla(p)

    def test_refuses_vanilla_size_wrong_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t1.bin"
            with open(str(p), "wb") as f:
                f.truncate(mkfps.VANILLA_SIZE)
            with self.assertRaises(mkfps.PatchError) as cm:
                mkfps.check_vanilla(p)
            self.assertIn(mkfps.VANILLA_MD5, str(cm.exception))

    def test_translation_is_the_pinned_one(self):
        self.assertEqual(hashlib.sha256(mkfps.XDELTA.read_bytes()).hexdigest(), mkfps.XDELTA_SHA256)

    def test_hook_goes_in_the_ip_tail(self):
        hook = bytes(range(1, 201))
        sym = {"_hook_start": 0x06002E40, "_hook_end": 0x06002E40 + 200, "_hook_boot": 0x06002E40}
        sysip, fpsip = mkfps.game_ip(FakeIP(), hook, sym)
        self.assertEqual(fpsip[0xE40:0xE40 + 200], hook)
        self.assertEqual(struct.unpack(">I", fpsip[0xE28:0xE2C])[0], 0x06002E40)
        self.assertEqual(struct.unpack(">I", fpsip[0xE0:0xE4])[0], mkfps.IP_SIZE)
        self.assertEqual(struct.unpack(">I", sysip[0xE28:0xE2C])[0], mkfps.GAME_BASE)
        self.assertEqual(fpsip[0x1FF8:], bytes(8), "the mailbox stays zero")
        for bad in (dict(sym, _hook_start=0x06003000), dict(sym, _hook_end=0x06003FFC), dict(sym, _hook_end=0x06002F00)):
            with self.assertRaises(mkfps.PatchError):
                mkfps.game_ip(FakeIP(), hook, bad)
        with self.assertRaises(mkfps.PatchError):              # the IP's tail holds something: refused
            mkfps.game_ip(FakeIP(b"\x01"), hook, sym)
        sysip, fpsip = mkfps.game_ip(FakeIP(b"\x20" * 16), None, None)   # its space padding is not data
        self.assertEqual(struct.unpack(">I", fpsip[0xE28:0xE2C])[0], mkfps.GAME_BASE)

    def test_sites(self):
        self.assertEqual([x[:2] for x in mkfps.HOOK_LITS], [(0x06005844, 0x0602DB24), (0x06024EB8, 0x0601A9B8)])
        self.assertEqual(mkfps.PATCH_2ND, ((0x0608A642, 0x4910, 0x0008), (0x0608A506, 0x0530, 0x0510),
                                           (0x0608A6B0, 0x0530, 0x0510)))


@unittest.skipUnless(CUE and Path(CUE).is_file(), "FPS_CUE (the vanilla Redump image's cue) not set")
class Built(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cue = Path(CUE)
        if needs_split(cue):
            cue = split_cue(cue, tmp / "split")
        cls.src = cue
        cls.src_files = parse_cue(cue)
        cls.en = mkfps.english_track1(cue.parent / cls.src_files[0], tmp / "en")
        cls.has_lib = all((LIB / f).is_file() for f in mkfps.LIB_FILES)
        if cls.has_lib:
            cls.hooked = HOOK.is_file()
            r = run(HERE / "mkfps.py", cue, tmp / "a", "--lib", LIB, *(["--hook", HOOK] if cls.hooked else []))
            if r.returncode:
                raise AssertionError(r.stdout)
            cls.out = r.stdout
            cls.cue = tmp / "a" / "SBFPS.cue"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def need_lib(self):
        if not self.has_lib:
            self.skipTest("Sega's XBAND files not in %s (SB_XBAND_LIB)" % LIB)

    def test_vanilla_accepted(self):
        mkfps.check_vanilla(self.src.parent / self.src_files[0])

    def test_english_track1_is_kactuskens_release(self):
        h, c = hashlib.md5(), 0
        with open(str(self.en), "rb") as f:
            for b in iter(lambda: f.read(1 << 22), b""):
                h.update(b)
                c = zlib.crc32(b, c)
        self.assertEqual("%08x" % (c & 0xFFFFFFFF), "99059042")
        self.assertEqual(h.hexdigest(), mkfps.ENGLISH_MD5)

    def test_layout(self):
        self.need_lib()
        en, t = Track(self.en), Track(self.cue.parent / parse_cue(self.cue)[0])
        p = t.user(16)
        root = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
        self.assertEqual(root[1], 2048, "the XBAND LOADER reads the root's first sector only")
        names = [r[1] for r in records(t, *root) if r[1] not in (".", "..")]
        self.assertEqual(names[0], "0")
        self.assertEqual(t.extent(*find(t, *root, "0")[2:4]), (LIB / "LOADER.BIN").read_bytes())
        for n in ("FLD_KNL.BIN", "FPSIP.BIN", "XBMAP.BIN", "FPS", "FPSINFO", "XBAND"):
            self.assertIn(n, names)
        ep = en.user(16)
        eroot = struct.unpack("<I", ep[158:162])[0], struct.unpack("<I", ep[166:170])[0]
        stock = [r for r in records(en, *eroot) if r[1] not in (".", "..")]
        game = find(t, *root, "FPS")
        in_game = [r for r in records(t, game[2], game[3]) if r[1] not in (".", "..")]
        self.assertEqual([r[1] for r in in_game], [r[1] for r in stock], "FPS/ holds the game's files in stock order")
        for r in stock:      # every game file at its retail LBA and size, by name in FPS/ and in the root
            self.assertEqual(find(t, game[2], game[3], r[1])[2:4], r[2:4], r[1])
            self.assertEqual(find(t, *root, r[1])[2:4], r[2:4], r[1])
        last = max(r[2] + -(-r[3] // 2048) for r in stock)
        changed = {}                                     # with the hook: 1ST.BIN's literals and 2ND.BIN's words
        if self.hooked:
            sym = mkfps.symbols(HOOK.with_suffix(".sym"))
            changed["1ST.BIN"] = {a - 0x06004000: struct.pack(">I", sym[s]) for a, _, s in mkfps.HOOK_LITS}
            changed["2ND.BIN"] = {a - 0x06080000: struct.pack(">H", v) for a, _, v in mkfps.PATCH_2ND}
        skip = set()
        for name, edits in changed.items():
            r = find(en, *eroot, name)
            skip.update(range(r[2], r[2] + -(-r[3] // 2048)))
            want = bytearray(en.extent(*r[2:4]))
            for off, b in edits.items():
                want[off:off + len(b)] = b
            self.assertEqual(t.extent(*find(t, game[2], game[3], name)[2:4]), bytes(want), name)
        for lba in range(eroot[0] + 1, last):            # every other game sector: the English track's, byte for byte
            if lba not in skip and t.data[lba * 2352:(lba + 1) * 2352] != en.data[lba * 2352:(lba + 1) * 2352]:
                self.fail("sector %d differs from the English track" % lba)
        self.assertEqual(find(t, *root, "FPS.STR")[2], mkfps.STR_LBA)
        ip = t.extent(*find(t, *root, "FPSIP.BIN")[2:4])
        self.assertEqual(len(ip), mkfps.IP_SIZE)
        eip = b"".join(en.user(k) for k in range(4))
        self.assertEqual(ip[:0xE0] + ip[0xE4:0xE28] + ip[0xE2C:0xE40], eip[:0xE0] + eip[0xE4:0xE28] + eip[0xE2C:0xE40])
        self.assertEqual(struct.unpack(">I", ip[0xE0:0xE4])[0], mkfps.IP_SIZE)
        if self.hooked:
            hook = HOOK.read_bytes()
            self.assertEqual(ip[0xE40:0xE40 + len(hook)], hook)
            self.assertEqual(ip[0xE40 + len(hook):], bytes(mkfps.IP_SIZE - 0xE40 - len(hook)))
            self.assertEqual(struct.unpack(">I", ip[0xE28:0xE2C])[0], sym["_hook_boot"])
        else:
            self.assertEqual(ip[0xE28:], eip[0xE28:mkfps.IP_SIZE])
        sysip = b"".join(t.user(k) for k in range(16))
        for off in (mkfps.IP_FIRST_READ, mkfps.IP_JUMP_LIT):
            self.assertEqual(struct.unpack(">I", sysip[off:off + 4])[0], mkfps.LOADER_ADDR)
        xbmap = t.extent(*find(t, *root, "XBMAP.BIN")[2:4])
        self.assertEqual([xbmap[4 + 16 * k:20 + 16 * k].rstrip(b"\0") for k in range(3)],
                         [b"FPS", b"FPSINFO", b"GAMEINFO.BIN"])
        info_dir = find(t, *root, "FPSINFO")
        info = t.extent(*find(t, info_dir[2], info_dir[3], "GAMEINFO.BIN")[2:4])
        self.assertEqual(struct.unpack(">I", info[0:4])[0], mkfps.GAME_ID)
        self.assertEqual(info[8:72].rstrip(b"\0"), mkfps.TITLE.encode())
        self.assertEqual(info[0xC8:0xD8].rstrip(b"\0"), b"FPSIP.BIN")

    def test_other_tracks_untouched(self):
        self.need_lib()
        files = parse_cue(self.cue)
        self.assertEqual(files[0], "SBFPS (Track 01).bin")
        self.assertEqual(files[1:], self.src_files[1:])
        for f in files[1:]:
            self.assertEqual(md5(self.cue.parent / f), md5(self.src.parent / f))
        self.assertNotIn(b"\r", self.cue.read_bytes())

    def test_deterministic(self):
        self.need_lib()
        with tempfile.TemporaryDirectory() as d:
            r = run(HERE / "mkfps.py", self.src, d, "--lib", LIB, *(["--hook", HOOK] if self.hooked else []))
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(md5(Path(d) / "SBFPS (Track 01).bin"), md5(self.cue.parent / "SBFPS (Track 01).bin"))

    def test_plain_is_the_english_track(self):
        with tempfile.TemporaryDirectory() as d:
            r = run(HERE / "mkfps.py", self.src, d, "--plain", "--name", "PLAIN")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(md5(Path(d) / "PLAIN (Track 01).bin"), mkfps.ENGLISH_MD5)

    def test_mkdisc_takes_it(self):
        self.need_lib()
        if not IMAGE.is_file():
            self.skipTest("no switchboard image %s (SB_IMAGE)" % IMAGE)
        with tempfile.TemporaryDirectory() as d:
            r = run(ROOT / "mkdisc.py", self.cue, d, "--image", IMAGE, "--dial", "#199#", "--wait", "#099#",
                    "--zero-unread")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("game     %s (id %08X), dir FPS" % (mkfps.TITLE, mkfps.GAME_ID), r.stdout)
            self.assertIn("first game file 1ST.BIN", r.stdout)
            self.assertIn("FPSIP.BIN %d B" % mkfps.IP_SIZE, r.stdout)


if __name__ == "__main__":
    unittest.main()
