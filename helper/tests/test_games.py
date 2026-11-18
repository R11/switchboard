#!/usr/bin/env python3
"""The games list (switchboard discs read from a folder), PICK, and loading a disc through a mock MiSTer_cmd.
/usr/bin/python3 -m unittest -v test_games   (SBHELPER_UNDER_TEST runs them against another copy)"""

import importlib.util
import os
import shutil
import struct
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SUT = os.environ.get("SBHELPER_UNDER_TEST") or os.path.join(REPO, "helper", "sbhelper.py")
_spec = importlib.util.spec_from_file_location("sbhelper", SUT)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

DIE_HARD, LAST_BRONX, OTHER = 0xA007FED9, 0x299ABC16, 0x12345678
PAYLOAD_FMT = ">4sIIHBB32s24s24s96s12sIII"      # mkdisc.py's own, kept here so a drift in the helper's shows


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


def make_disc(folder, stem, match_id=None, title="DIE HARD ARCADE", payload=True, xband_dir=True, bad_size=False,
              track_mode="MODE1/2352"):
    """A Track 01 + cue shaped like mkdisc.py's output: ISO9660 with XBAND/XBAND.BIN = image + FDP2 payload."""
    os.makedirs(folder, exist_ok=True)
    image = b"\x00" * 100 + b"FDP2" + b"\x11" * 300          # the image's own "FDP2" string, as in main.c
    lib, ip, fld = b"L" * 1001, b"I" * 0x200, b"F" * 77
    pad4 = lambda b: b + b"\0" * (-len(b) % 4)
    blob = pad4(image)
    if payload:
        blob += struct.pack(PAYLOAD_FMT, b"FDP2", 0x10004, match_id, 7, 0, 0, title.encode()[:31], b"#121#", b"#021#",
                            b"", b"SATURN-IO", len(lib) + (8 if bad_size else 0), len(ip), len(fld))
    blob += pad4(lib) + pad4(ip) + pad4(fld)
    sectors = {}
    data_lba = 20
    root = _rec("\0", 18, 2048, True) + _rec("\1", 18, 2048, True)
    if xband_dir:
        root += _rec("XBAND", 19, 2048, True)
    root += _rec("FLD_KNL.BIN;1", data_lba, 77, False)
    xdir = _rec("\0", 19, 2048, True) + _rec("\1", 18, 2048, True) + _rec("XBAND.BIN;1", data_lba, len(blob), False)
    pvd = bytearray(2048)
    pvd[0], pvd[1:6], pvd[6] = 1, b"CD001", 1
    pvd[156:156 + 34] = _rec("\0", 18, 2048, True)
    sectors[16], sectors[18], sectors[19] = bytes(pvd), root, xdir
    for k in range(0, len(blob), 2048):
        sectors[data_lba + k // 2048] = blob[k:k + 2048]
    n = max(sectors) + 2
    with open(os.path.join(folder, stem + " SWITCHBOARD (Track 01).bin"), "wb") as f:
        for lba in range(n):
            f.write(b"\0" * 16 + sectors.get(lba, b"").ljust(2048, b"\0") + b"\0" * 288)
    with open(os.path.join(folder, stem + ".cue"), "w") as f:
        f.write('FILE "%s SWITCHBOARD (Track 01).bin" BINARY\r\n  TRACK 01 %s\r\n    INDEX 01 00:00:00\r\n'
                'FILE "%s (Track 02).bin" BINARY\r\n  TRACK 02 AUDIO\r\n' % (stem, track_mode, stem))
    return os.path.join(folder, stem + ".cue")


class ReadDisc(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_payload_read_past_the_image_string(self):
        cue = make_disc(self.dir, "SBLB", LAST_BRONX, "LAST BRONX USA")
        self.assertEqual(sb.read_disc(cue), (LAST_BRONX, "LAST BRONX USA"))

    def test_not_a_switchboard_disc(self):
        self.assertIsNone(sb.read_disc(make_disc(os.path.join(self.dir, "a"), "X", payload=False)))
        self.assertIsNone(sb.read_disc(make_disc(os.path.join(self.dir, "b"), "X", OTHER, xband_dir=False)))
        self.assertIsNone(sb.read_disc(make_disc(os.path.join(self.dir, "c"), "X", OTHER, bad_size=True)))
        self.assertIsNone(sb.read_disc(make_disc(os.path.join(self.dir, "d"), "X", OTHER, track_mode="AUDIO")))
        self.assertIsNone(sb.read_disc(os.path.join(self.dir, "missing.cue")))
        with open(os.path.join(self.dir, "e.cue"), "w") as f:
            f.write('FILE "e.bin" BINARY\n  TRACK 01 MODE1/2352\n')
        with open(os.path.join(self.dir, "e.bin"), "wb") as f:
            f.write(os.urandom(2352 * 20))
        self.assertIsNone(sb.read_disc(os.path.join(self.dir, "e.cue")))


class Shelf(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.root = os.path.join(self.dir, "Saturn")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_only_the_online_folder_of_each_location_any_case(self):
        usb = os.path.join(self.dir, "usb0", "games", "Saturn")
        make_disc(os.path.join(self.root, "Online", "SBLB"), "SBLB", LAST_BRONX, "LAST BRONX USA")
        make_disc(os.path.join(usb, "ONLINE", "SBDH"), "SBDH", DIE_HARD, "DIE HARD XBAND H7")
        make_disc(os.path.join(self.root, "Online", "7_XBAND", "Mine"), "MINE", OTHER, "my test game")
        make_disc(os.path.join(self.root, "Online", "Stock"), "STOCK", payload=False)
        make_disc(os.path.join(self.root, "Online", ".hidden", "SBX"), "SBX", 0x0BADF00D, "HIDDEN")
        make_disc(os.path.join(self.root, "netlink-tests", "SBX"), "SBX", 0x0BADF00E, "NOT ONLINE")
        shelf = sb.GameShelf(roots=[os.path.join(self.dir, "games", "Saturn"), self.root, usb])
        self.assertTrue(shelf.plain())                          # nothing read yet
        got = [(g["id"], g["title"]) for g in shelf.scan()]
        self.assertEqual(shelf.searched(), [os.path.join(self.root, "Online"), os.path.join(usb, "ONLINE")])
        self.assertFalse(shelf.plain())
        self.assertEqual(got, [(DIE_HARD, "DIE HARD ARCADE"), (LAST_BRONX, "LAST BRONX"), (OTHER, "MY TEST GAME")])
        self.assertEqual(shelf.mgl_path(shelf.find(LAST_BRONX)["cue"]), "Online/SBLB/SBLB.cue")
        self.assertEqual(shelf.mgl_path(shelf.find(DIE_HARD)["cue"]), "ONLINE/SBDH/SBDH.cue")
        self.assertIsNone(shelf.find(0x0BADF00D))
        self.assertIsNone(shelf.find(0x0BADF00E))

    def test_no_online_folder_is_a_plain_saturn(self):
        make_disc(os.path.join(self.root, "SBLB"), "SBLB", LAST_BRONX)
        shelf = sb.GameShelf(roots=[self.root])
        self.assertEqual(shelf.scan(), [])
        self.assertTrue(shelf.plain())
        self.assertTrue(sb.GameShelf(folders=[]).plain())

    def test_configured_folder_and_absolute_path_outside_the_roots(self):
        mine = os.path.join(self.dir, "elsewhere")
        make_disc(os.path.join(mine, "SBLB"), "SBLB", LAST_BRONX)
        make_disc(os.path.join(self.root, "SBDH"), "SBDH", DIE_HARD)
        shelf = sb.GameShelf(folders=[mine], roots=[self.root])
        self.assertEqual([g["id"] for g in shelf.scan()], [LAST_BRONX])
        self.assertEqual(shelf.mgl_path(shelf.find(LAST_BRONX)["cue"]), os.path.join(mine, "SBLB", "SBLB.cue"))

    def test_newest_build_of_a_disc_wins_and_depth_is_bounded(self):
        old = make_disc(os.path.join(self.root, "online", "a"), "OLD", LAST_BRONX)
        new = make_disc(os.path.join(self.root, "online", "b"), "NEW", LAST_BRONX)
        t = time.time()
        os.utime(old.replace(".cue", " SWITCHBOARD (Track 01).bin"), (t - 100, t - 100))
        os.utime(new.replace(".cue", " SWITCHBOARD (Track 01).bin"), (t, t))
        make_disc(os.path.join(self.root, "online", "1", "2", "3", "4", "5"), "DEEP", OTHER)
        shelf = sb.GameShelf(roots=[self.root])
        self.assertEqual([(g["id"], g["cue"]) for g in shelf.scan()], [(LAST_BRONX, new)])

    def test_cached_list_serves_until_the_scan_ends(self):
        cache = os.path.join(self.dir, "games.json")
        make_disc(os.path.join(self.root, "online", "SBLB"), "SBLB", LAST_BRONX)
        gone = make_disc(os.path.join(self.root, "online", "SBDH"), "SBDH", DIE_HARD)
        sb.GameShelf(roots=[self.root], cache=cache).scan()
        os.remove(gone)
        later = sb.GameShelf(roots=[self.root], cache=cache)
        self.assertEqual([g["id"] for g in later.games], [LAST_BRONX])     # before any scan, minus the vanished cue
        self.assertEqual(later.mgl_path(later.find(LAST_BRONX)["cue"]), "online/SBLB/SBLB.cue")

    def test_pages_fit_a_frame_and_cover_the_list(self):
        for i in range(12):
            make_disc(os.path.join(self.root, "online", "d%02d" % i), "D", 0x1000 + i, "A LONG TITLE FOR GAME %02d XX" % i)
        shelf = sb.GameShelf(roots=[self.root])
        shelf.scan()
        seen, start = [], 0
        while True:
            body = shelf.page(start)
            self.assertLessEqual(len(body), sb.MAX_LEN - 2)
            sb.encode(sb.T_GAMES, 1, body)
            gen, flags, total, at, n = body[:5]
            self.assertEqual((total, at, flags), (12, start, 0))
            off = 5
            for _ in range(n):
                gid, fl = struct.unpack(">IB", body[off:off + 5])
                seen.append(gid)
                self.assertEqual(fl, sb.GAME_HERE)
                off += 6 + body[off + 5]
            self.assertEqual(off, len(body))
            if n == 0 or start + n >= total:
                break
            start += n
        self.assertEqual(seen, [0x1000 + i for i in range(12)])


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def hello(ver=4, game=DIE_HARD, title=b"DIE HARD ARCADE"):
    return bytes([ver]) + struct.pack(">II", 0x3F, game) + bytes([len(title)]) + title


class PickBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.root = os.path.join(self.dir, "Saturn")
        make_disc(os.path.join(self.root, "online", "SBLB"), "SBLB", LAST_BRONX)
        make_disc(os.path.join(self.root, "online", "SBDH"), "SBDH", DIE_HARD)
        self.shelf = sb.GameShelf(roots=[self.root])
        self.shelf.scan()
        self.cmd = os.path.join(self.dir, "MiSTer_cmd")
        open(self.cmd, "w").close()
        self.mgl_dir = os.path.join(self.dir, "mgl")
        os.mkdir(self.mgl_dir)
        self.clock = Clock()
        self.helper(sb.Launcher(self.cmd, self.mgl_dir, clock=self.clock))

    def tearDown(self):
        shutil.rmtree(self.dir)

    def helper(self, launcher):
        self.h = sb.Helper(os.path.join(self.dir, "p.txt"), shelf=self.shelf, launcher=launcher, clock=self.clock)
        self.call = self.h.new_call()
        t, _, body = self.ask(sb.T_HELLO, hello())
        self.assertEqual(t, sb.T_WELCOME)
        return struct.unpack(">I", body[1:5])[0]

    def ask(self, t, body=b""):
        out = sb.Decoder().feed(self.h.handle(self.call, t, 7, body))
        self.assertEqual(len(out), 1)
        return out[0]

    def cmd_text(self):
        with open(self.cmd) as f:
            return f.read()

    def run_for(self, secs):
        end = self.clock.t + secs
        while self.clock.t < end:
            self.clock.t += 0.05
            self.h.tick()


class Pick(PickBase):
    def test_games_list_and_caps(self):
        caps = self.helper(sb.Launcher(self.cmd, self.mgl_dir))
        self.assertTrue(caps & sb.CAP_GAMES and caps & sb.CAP_LAUNCH)
        t, _, body = self.ask(sb.T_GAMES_Q, b"\0")
        self.assertEqual(t, sb.T_GAMES)
        self.assertEqual(body[2:5], bytes([2, 0, 2]))
        self.assertEqual(body[5:9], struct.pack(">I", DIE_HARD))

    def test_pick_writes_the_mgl_then_loads_it_after_the_answer(self):
        t, _, body = self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.assertEqual((t, body), (sb.T_OK, b"\x00\x01"))
        with open(os.path.join(self.mgl_dir, "sbhelper.mgl")) as f:
            mgl = f.read()
        self.assertIn("<rbf>_Console/SaturnNetLink</rbf>", mgl)
        self.assertIn('path="online/SBLB/SBLB.cue"', mgl)
        self.assertEqual(self.cmd_text(), "")              # not before the Saturn has its answer
        self.run_for(0.3)
        self.assertEqual(self.cmd_text(), "")
        self.run_for(0.4)
        self.assertEqual(self.cmd_text(), "load_core %s\n" % os.path.join(self.mgl_dir, "sbhelper.mgl"))
        self.run_for(5)
        self.assertEqual(self.cmd_text().count("load_core"), 1)
        self.assertEqual(self.h.pick, LAST_BRONX)

    def test_no_mister_cmd_announces_only(self):
        caps = self.helper(sb.Launcher(os.path.join(self.dir, "absent"), self.mgl_dir))
        self.assertFalse(caps & sb.CAP_LAUNCH)
        t, _, body = self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.assertEqual((t, body), (sb.T_OK, b"\x00\x00"))
        self.run_for(2)
        self.assertEqual(os.listdir(self.mgl_dir), [])
        self.assertEqual(self.cmd_text(), "")
        self.assertEqual(self.h.pick, LAST_BRONX)

    def test_dreampi_without_a_launcher(self):
        caps = self.helper(None)
        self.assertFalse(caps & sb.CAP_LAUNCH)
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[2], b"\x00\x00")

    def test_disc_not_in_the_folder_is_not_loaded(self):
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", OTHER))[2], b"\x00\x00")
        self.run_for(2)
        self.assertEqual(self.cmd_text(), "")
        self.assertEqual(self.h.pick, OTHER)

    def test_own_disc_is_not_reloaded(self):
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", DIE_HARD))[:2], (sb.T_OK, 7))
        self.run_for(2)
        self.assertEqual((self.cmd_text(), self.h.pick), ("", 0))

    def test_mgl_not_written_is_an_error_and_nothing_loads(self):
        shutil.rmtree(self.mgl_dir)
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[:3],
                         (sb.T_ERROR, 7, bytes([sb.E_LAUNCH, 0])))
        self.run_for(2)
        self.assertEqual(self.cmd_text(), "")

    def test_hello_from_the_new_disc_ends_the_pick(self):
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.assertEqual(self.ask(sb.T_HELLO, hello(game=LAST_BRONX, title=b"LAST BRONX"))[0], sb.T_WELCOME)
        self.assertEqual(self.h.pick, 0)
        self.run_for(2)
        self.assertEqual(self.cmd_text(), "")              # a HELLO first: the load is no longer wanted

    def test_pick_expires(self):
        self.ask(sb.T_PICK, struct.pack(">I", OTHER))
        self.run_for(sb.PICK_S - 1)
        self.assertEqual(self.h.pick, OTHER)
        self.run_for(2)
        self.assertEqual(self.h.pick, 0)

    def test_short_pick(self):
        self.assertEqual(self.ask(sb.T_PICK, b"\x29\x9a")[2][0], sb.E_BAD_BODY)

    def replace_cmd(self):
        """What MiSTer Main does when it restarts for a core: a new MiSTer_cmd at the same path."""
        with open(self.cmd + ".new", "w"):
            pass
        os.replace(self.cmd + ".new", self.cmd)

    def test_no_load_while_main_restarts_for_the_last_one(self):
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(1)
        self.assertEqual(self.cmd_text().count("load_core"), 1)
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(3)
        self.assertEqual(self.cmd_text().count("load_core"), 1)     # still the old MiSTer_cmd: Main is not back
        self.replace_cmd()
        self.run_for(1)
        self.assertEqual(self.cmd_text(), "load_core %s\n" % os.path.join(self.mgl_dir, "sbhelper.mgl"))

    def test_a_core_that_never_restarts_holds_a_load_only_so_long(self):
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(1)
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(sb.LOAD_SETTLE_S - 2)
        self.assertEqual(self.cmd_text().count("load_core"), 1)
        self.run_for(2)
        self.assertEqual(self.cmd_text().count("load_core"), 2)


@unittest.skipUnless(hasattr(os, "mkfifo"), "needs a FIFO")
class FifoPick(PickBase):
    """PICK against a FIFO with no reader yet: Main is between cores."""

    def setUp(self):
        super().setUp()
        os.remove(self.cmd)
        os.mkfifo(self.cmd)
        self.helper(sb.Launcher(self.cmd, self.mgl_dir, clock=self.clock))
        self.reader = None

    def tearDown(self):
        if self.reader is not None:
            os.close(self.reader)
        super().tearDown()

    def read(self):
        try:
            return os.read(self.reader, 4096).decode()
        except BlockingIOError:
            return ""

    def test_no_reader_is_retried_until_main_is_back(self):
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(3)
        self.reader = os.open(self.cmd, os.O_RDONLY | os.O_NONBLOCK)
        self.run_for(1)
        self.assertEqual(self.read(), "load_core %s\n" % os.path.join(self.mgl_dir, "sbhelper.mgl"))
        self.run_for(2)
        self.assertEqual(self.read(), "")

    def test_no_reader_for_too_long_gives_up(self):
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(sb.LAUNCH_WAIT_S + 1)
        self.reader = os.open(self.cmd, os.O_RDONLY | os.O_NONBLOCK)
        self.run_for(2)
        self.assertEqual(self.read(), "")
        self.assertIsNone(self.h.launch_at)


@unittest.skipUnless(hasattr(os, "mkfifo"), "needs a FIFO")
class Fifo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cmd = os.path.join(self.dir, "MiSTer_cmd")
        os.mkfifo(self.cmd)
        self.l = sb.Launcher(self.cmd, self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_no_reader_fails_without_blocking(self):
        got = []

        def run():
            try:
                self.l.load()
                got.append("wrote")
            except OSError as e:
                got.append(e)
        t = threading.Thread(target=run, daemon=True)     # a blocking open would never return
        t.start()
        t.join(1.0)
        self.assertEqual(len(got), 1, "load() blocked on a FIFO nobody reads")
        self.assertIsInstance(got[0], OSError)

    def test_reader_gets_one_line(self):
        got = []
        fd = os.open(self.cmd, os.O_RDONLY | os.O_NONBLOCK)
        try:
            self.l.load()
            time.sleep(0.1)
            got.append(os.read(fd, 4096))
        finally:
            os.close(fd)
        self.assertEqual(got, [("load_core %s\n" % self.l.mgl).encode()])


if __name__ == "__main__":
    unittest.main()
