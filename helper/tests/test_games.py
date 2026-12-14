#!/usr/bin/env python3
"""The games list (switchboard discs read from a folder), PICK, and loading a disc through a mock MiSTer_cmd.
/usr/bin/python3 -m unittest -v test_games   (SBHELPER_UNDER_TEST runs them against another copy)"""

import importlib.util
import os
import shutil
import struct
import sys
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
sb.START_COUNT_S = 0          # a room's Start loads at once here; test_room_rules.Countdown runs the countdown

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
              track_mode="MODE1/2352", mailbox=None, image=None, save=None, default=None, default_len=None):
    """A Track 01 + cue shaped like mkdisc.py's output: ISO9660 with XBAND/XBAND.BIN = image + FDP2 payload."""
    os.makedirs(folder, exist_ok=True)
    image = image or b"\x00" * 100 + b"FDP2" + b"\x11" * 300     # the image's own "FDP2" string, as in main.c
    lib, ip, fld = b"L" * 1001, b"I" * 0x200, b"F" * 77
    pad4 = lambda b: b + b"\0" * (-len(b) % 4)
    blob = pad4(image)
    if payload:
        magic = b"FDP5" if default is not None else b"FDP4" if save else b"FDP3" if mailbox else b"FDP2"
        blob += struct.pack(PAYLOAD_FMT, magic, 0x10004, match_id, 7, 0, 0, title.encode()[:31],
                            b"#121#", b"#021#", b"", b"SATURN-IO", len(lib) + (8 if bad_size else 0), len(ip), len(fld))
        if mailbox:
            blob += struct.pack(">I", mailbox)
        if save:            # mkdisc.py save_tail: name, address, data bytes, the default's length, the default padded
            d = default or b""
            blob += save.ljust(12, b"\0") + struct.pack(">IHH", 0x06003A58, 0x574,
                                                        len(d) if default_len is None else default_len) + pad4(d)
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


def make_lobby_disc(folder, stem="SBLOBBY", product=b"SB-LOBBY  "):
    """A Track 01 + cue shaped like lobby/mkdisc.py's: IP.BIN with the lobby product number, an ISO with no XBAND."""
    os.makedirs(folder, exist_ok=True)
    ip = bytearray(2048)
    ip[0:16], ip[0x20:0x2A], ip[0x60:0x6D] = b"SEGA SEGASATURN ", product, b"SATURN ONLINE"
    pvd = bytearray(2048)
    pvd[0], pvd[1:6], pvd[6] = 1, b"CD001", 1
    pvd[156:156 + 34] = _rec("\0", 18, 2048, True)
    sectors = {0: bytes(ip), 16: bytes(pvd), 18: _rec("\0", 18, 2048, True) + _rec("\1", 18, 2048, True) +
               _rec("0.BIN;1", 20, 100, False)}
    with open(os.path.join(folder, stem + ".bin"), "wb") as f:
        for lba in range(22):
            f.write(b"\0" * 16 + sectors.get(lba, b"").ljust(2048, b"\0") + b"\0" * 288)
    with open(os.path.join(folder, stem + ".cue"), "w") as f:
        f.write('FILE "%s.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n' % stem)
    return os.path.join(folder, stem + ".cue")


class ReadDisc(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_payload_read_past_the_image_string(self):
        cue = make_disc(self.dir, "SBLB", LAST_BRONX, "LAST BRONX USA")
        self.assertEqual(sb.read_disc(cue), (LAST_BRONX, "LAST BRONX USA"))
        gh = make_disc(os.path.join(self.dir, "gh"), "GH", 0x6EEC79CC, "GUARDIAN HEROES", mailbox=0x060033FC)
        self.assertEqual(sb.read_disc(gh), (0x6EEC79CC, "GUARDIAN HEROES"))    # FDP3: a mailbox after the sizes

    def test_payload_with_a_save_and_its_default(self):
        fm = make_disc(os.path.join(self.dir, "fm"), "FM", OTHER, "FIGHTERS MEGAMIX", mailbox=0x06003FFC,
                       save=b"FIGHTERS_ON")
        self.assertEqual(sb.read_disc(fm), (OTHER, "FIGHTERS MEGAMIX"))       # FDP4: then the save
        for n in (37, 38, 39, 40, 36 + 0x574):                                  # FDP5: then its default, padded
            cue = make_disc(os.path.join(self.dir, "d%d" % n), "D", OTHER, "DEFAULT %d" % n, mailbox=0x06003FFC,
                            save=b"FIGHTERS_ON", default=(bytes(range(256)) * 6)[:n])
            self.assertEqual(sb.read_disc(cue), (OTHER, "DEFAULT %d" % n))
        bad = make_disc(os.path.join(self.dir, "bad"), "B", OTHER, "BAD", mailbox=0x06003FFC, save=b"FIGHTERS_ON",
                        default=b"d" * 40, default_len=44)
        self.assertIsNone(sb.read_disc(bad))                                    # a default length that is not its own

    def test_mkdisc_writes_the_tail_both_readers_measure(self):
        sys.path.insert(0, REPO)
        import mkdisc
        size = struct.calcsize(PAYLOAD_FMT)
        for n in (None, 36, 37, 39, 36 + 0x574):
            d = None if n is None else mkdisc.bup_dir("FIGHTERS_ON", "FI.MEGAMIX", bytes(n - 36)) + bytes(n - 36)
            tail = mkdisc.save_tail("FIGHTERS_ON:06003A58:574", d)
            head = struct.pack(PAYLOAD_FMT, b"FDP5" if d else b"FDP4", 0, 1, 0, 0, 0, b"", b"", b"", b"", b"", 0, 0, 0)
            blob = head + struct.pack(">I", 0x06003FFC) + tail
            self.assertEqual(len(tail) % 4, 0)
            self.assertEqual(sb.payload_extra(blob, size), 4 + len(tail), n)
            self.assertEqual(mkdisc.payload_extra(blob, size), 4 + len(tail), n)
        with self.assertRaises(SystemExit):
            mkdisc.save_tail("FIGHTERS_ON:06003A58:574", mkdisc.bup_dir("FIGHTERS_MM", "", b"x") + b"x")
        with self.assertRaises(SystemExit):
            mkdisc.save_tail("FIGHTERS_ON:06003A58:4", mkdisc.bup_dir("FIGHTERS_ON", "", b"12345") + b"12345")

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
        self.assertEqual(got, [(DIE_HARD, "DIE HARD XBAND H7"), (LAST_BRONX, "LAST BRONX USA"), (OTHER, "MY TEST GAME")])
        self.assertEqual(shelf.mgl_path(shelf.find(LAST_BRONX)["cue"]), "Online/SBLB/SBLB.cue")
        self.assertEqual(shelf.mgl_path(shelf.find(DIE_HARD)["cue"]), "ONLINE/SBDH/SBDH.cue")
        self.assertIsNone(shelf.find(0x0BADF00D))
        self.assertIsNone(shelf.find(0x0BADF00E))

    def test_the_aether_online_games_folder_is_read_as_online(self):
        make_disc(os.path.join(self.root, "AetherOnlineGames", "Last Bronx (Aether)"), "LB", LAST_BRONX, "LAST BRONX")
        make_disc(os.path.join(self.root, "online", "SBDH"), "SBDH", DIE_HARD, "DIE HARD XBAND H7")
        shelf = sb.GameShelf(roots=[self.root])
        self.assertEqual(sorted(g["id"] for g in shelf.scan()), sorted([LAST_BRONX, DIE_HARD]))
        self.assertEqual(shelf.mgl_path(shelf.find(LAST_BRONX)["cue"]), "AetherOnlineGames/Last Bronx (Aether)/LB.cue")

    def test_the_lobby_disc_is_found_and_not_listed(self):
        make_disc(os.path.join(self.root, "online", "SBDH"), "SBDH", DIE_HARD)
        make_lobby_disc(os.path.join(self.root, "online", "SBOTHER"), "SBOTHER", product=b"T-99901G  ")
        cue = make_lobby_disc(os.path.join(self.root, "online", "SBLOBBY"))
        shelf = sb.GameShelf(roots=[self.root])
        shelf.scan()
        self.assertEqual(shelf.listing(), [(DIE_HARD, "DIE HARD ARCADE")])
        self.assertEqual(shelf.lobby, cue)
        self.assertEqual(shelf.mgl_path(shelf.lobby), "online/SBLOBBY/SBLOBBY.cue")
        shelf.scan()                                    # from the scan cache
        self.assertEqual(shelf.lobby, cue)

    def test_a_disc_in_a_folder_named_for_the_game_is_found_and_loaded_by_that_path(self):
        sys.path.insert(0, REPO)
        import mkonline
        name = "Saturn Bomberman (Aether)"
        folder = os.path.join(self.root, "online", name)
        made = make_disc(folder, "SBBOMB", DIE_HARD)
        open(os.path.join(folder, "SBBOMB (Track 02).bin"), "wb").close()
        cue = str(mkonline.rename_disc(made, name))
        self.assertEqual(sorted(os.listdir(folder)), [name + " (Track 1).bin", name + " (Track 2).bin", name + ".cue"])
        shelf = sb.GameShelf(roots=[self.root])
        shelf.scan()
        self.assertEqual((shelf.listing(), shelf.find(DIE_HARD)["cue"]), ([(DIE_HARD, "DIE HARD ARCADE")], cue))
        self.assertEqual(shelf.mgl_path(cue), "online/%s/%s.cue" % (name, name))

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
        make_disc(os.path.join(self.root, "online", "SBLB"), "SBLB", LAST_BRONX, "LAST BRONX")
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
        with open(os.path.join(self.mgl_dir, sb.MGL_NAME)) as f:
            mgl = f.read()
        self.assertIn("<rbf>_Console/SaturnNetLink</rbf>", mgl)
        self.assertIn('path="online/SBLB/SBLB.cue"', mgl)
        self.assertEqual(self.cmd_text(), "")              # not before the Saturn has its answer
        self.run_for(0.3)
        self.assertEqual(self.cmd_text(), "")
        self.run_for(0.4)
        self.assertEqual(self.cmd_text(), "load_core %s\n" % os.path.join(self.mgl_dir, sb.MGL_NAME))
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
        self.assertEqual(self.cmd_text(), "load_core %s\n" % os.path.join(self.mgl_dir, sb.MGL_NAME))

    def test_a_core_that_never_restarts_holds_a_load_only_so_long(self):
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(1)
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(sb.LOAD_SETTLE_S - 2)
        self.assertEqual(self.cmd_text().count("load_core"), 1)
        self.run_for(2)
        self.assertEqual(self.cmd_text().count("load_core"), 2)


# The menu-client wire values (notes/design.md 4), written out so a changed constant fails here.
MY_GAMES, LOADING, LOAD, POLL = 0x19, 0x1A, 0x38, 0x12
HELPER_MENU, LOADS_DISCS = 0x80, 0x100


def my_games(gen, total, start, rows, flags=0):
    return bytes([gen, flags, total, start, len(rows)]) + b"".join(
        struct.pack(">I", g) + bytes([len(t)]) + t for g, t in rows)


def games_rows(body):
    """[(id, flags, title)] from a GAMES body."""
    out, off = [], 5
    for _ in range(body[4]):
        g, fl = struct.unpack(">IB", body[off:off + 5])
        out.append((g, fl, body[off + 6:off + 6 + body[off + 5]].decode()))
        off += 6 + body[off + 5]
    return out


class MenuClient(PickBase):
    """A Satiator menu on a helper that can also load discs (a MiSTer): its own list and its own loading win."""

    MENU_LIST = [(LAST_BRONX, b"LAST BRONX"), (0x5001, b"TOUGE KING"), (0x5002, b"winter heat"), (DIE_HARD, b"DIE HARD"),
                 (0x5003, b"KERIOTOSSE"), (0x5004, b"HERC'S ADVENTURES")]

    def menu(self, caps=0x5F | LOADS_DISCS):
        self.call = self.h.new_call()
        t, _, body = self.ask(sb.T_HELLO, bytes([5]) + struct.pack(">II", caps, 0) + b"\x0dSATIATOR MENU")
        self.assertEqual(t, sb.T_WELCOME)
        return struct.unpack(">I", body[1:5])[0]

    def send_list(self, gen=1):
        rows, before = self.MENU_LIST, self.h.client_games
        self.assertEqual(self.ask(MY_GAMES, my_games(gen, 6, 0, rows[:4]))[::2], (sb.T_OK, b"\x00\x04"))
        self.assertEqual(self.h.client_games, before)            # not until every entry is in
        self.assertEqual(self.ask(MY_GAMES, my_games(gen, 6, 4, rows[4:]))[::2], (sb.T_OK, b"\x00\x06"))

    def poll(self):
        return self.ask(POLL, b"\x00\x00")

    def test_caps(self):
        self.assertTrue(self.menu() & HELPER_MENU)

    def test_four_full_entries_fit_one_frame(self):
        rows = [(0x6000 + i, b"X" * 24) for i in range(4)]
        self.assertLessEqual(len(sb.encode(MY_GAMES, 1, my_games(1, 4, 0, rows))), 1 + 2 * (128 + 3))
        self.menu()
        self.assertEqual(self.ask(MY_GAMES, my_games(1, 4, 0, rows))[::2], (sb.T_OK, b"\x00\x04"))

    def test_the_list_replaces_the_folders_and_is_upper_cased(self):
        self.menu()
        self.send_list()
        gen, listing, plain = self.h.games_source()
        self.assertFalse(plain)
        self.assertEqual(len(listing), 6)
        t, _, body = self.ask(sb.T_GAMES_Q, b"\0")
        self.assertEqual((t, body[1], body[2]), (sb.T_GAMES, 0, 6))
        rows = games_rows(body)
        self.assertEqual([r[2] for r in rows], ["DIE HARD", "HERC'S ADVENTURES", "KERIOTOSSE", "LAST BRONX",
                                                "TOUGE KING", "WINTER HEAT"])
        self.assertTrue(all(r[1] == sb.GAME_HERE for r in rows))          # no links: the folder-list shape
        self.assertEqual(games_rows(self.ask(sb.T_GAMES_Q, b"\x05")[2]), [(0x5002, 1, "WINTER HEAT")])
        self.send_list(gen=2)                                    # the same list again: peers need not ask
        self.assertEqual(self.h.games_source()[0], gen)
        self.ask(MY_GAMES, my_games(3, 1, 0, [(DIE_HARD, b"DIE HARD")]))
        self.assertNotEqual(self.h.games_source()[0], gen)
        self.assertEqual(self.h.games_source()[1], [(DIE_HARD, "DIE HARD")])

    def test_an_empty_list_has_nothing_and_clear_goes_back_to_the_folders(self):
        self.menu()
        self.assertEqual(self.ask(MY_GAMES, my_games(1, 0, 0, []))[::2], (sb.T_OK, b"\x00\x00"))
        self.assertEqual(self.h.games_source()[1:], ([], False))
        self.assertEqual(self.ask(MY_GAMES, my_games(2, 0, 0, [], flags=1))[0], sb.T_OK)
        self.assertEqual(len(self.h.games_source()[1]), 2)        # the online folder's two discs

    def test_bad_lists(self):
        self.menu()
        for body in (b"\x01\x00\x02", my_games(1, 1, 0, [(1, b"A"), (2, b"B")]),
                     my_games(1, 2, 0, [(1, b"A")])[:-1], my_games(1, 1, 0, [(1, b"X" * 25)])):
            self.assertEqual(self.ask(MY_GAMES, body)[2][0], sb.E_BAD_BODY)
        self.assertIsNone(self.h.client_games)

    def test_a_new_generation_restarts_the_pages(self):
        self.menu()
        self.ask(MY_GAMES, my_games(1, 6, 0, self.MENU_LIST[:4]))
        self.assertEqual(self.ask(MY_GAMES, my_games(2, 6, 4, self.MENU_LIST[4:]))[2], b"\x00\x02")
        self.assertIsNone(self.h.client_games)

    def test_own_pick_is_loaded_by_the_client_not_the_mister(self):
        self.menu()
        self.send_list()
        t, _, body = self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.assertEqual((t, body), (sb.T_OK, b"\x00\x03"))
        for _ in range(2):                                       # every POLL until the client says LOADING
            t, _, body = self.poll()
            self.assertEqual((t, body), (LOAD, struct.pack(">IB", LAST_BRONX, 1) + b"\x0aLAST BRONX\x00"))
        self.run_for(2)
        self.assertEqual((self.cmd_text(), os.listdir(self.mgl_dir)), ("", []))
        self.assertEqual(self.ask(LOADING, struct.pack(">IB", LAST_BRONX, 0))[0], sb.T_OK)
        self.assertEqual(self.poll()[0], sb.T_STATE)
        self.assertEqual(self.h.pick, LAST_BRONX)
        self.assertIsNotNone(self.h.loading_until)
        self.run_for(sb.LOAD_HOLD_S - 1)
        self.assertEqual((self.h.pick, self.h.links.loading if self.h.links else True), (LAST_BRONX, True))
        self.run_for(2)
        self.assertIsNone(self.h.loading_until)                  # no HELLO from the disc: LOADING lapses

    def test_the_new_disc_hello_ends_the_load(self):
        self.menu()
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.ask(LOADING, struct.pack(">IB", LAST_BRONX, 0))
        self.assertEqual(self.ask(sb.T_HELLO, hello(5, LAST_BRONX, b"LAST BRONX"))[0], sb.T_WELCOME)
        self.assertEqual((self.h.pick, self.h.loading_until, self.h.load), (0, None, None))
        self.assertEqual(self.poll()[0], sb.T_STATE)

    def test_a_failed_load_clears_the_pick(self):
        self.menu()
        self.ask(sb.T_PICK, struct.pack(">I", OTHER))
        self.assertEqual(self.ask(LOADING, struct.pack(">IB", OTHER, 1))[0], sb.T_OK)
        self.assertEqual((self.h.pick, self.h.loading_until), (0, None))
        self.assertEqual(self.poll()[0], sb.T_STATE)

    def test_load_is_withdrawn_when_the_pick_lapses(self):
        self.menu()
        self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))
        self.run_for(sb.PICK_S + 1)
        self.assertEqual(self.poll()[0], sb.T_STATE)

    def test_short_loading(self):
        self.menu()
        self.assertEqual(self.ask(LOADING, b"\x00\x00\x00")[2][0], sb.E_BAD_BODY)

    def test_list_kept_while_the_saturn_is_away_and_dropped_by_a_disc_not_in_it(self):
        """A real Satiator's Reset boots the image again, not the menu: a player back on the game they booted from the
        list, however long after the session, still has the list."""
        self.menu()
        self.send_list()
        self.h.call_ended(self.call)
        self.h.set_presence(False)
        self.run_for(3 * sb.GONE_LEAVE_S)
        self.disc_hello()
        self.h.set_presence(True)
        self.assertEqual(len(self.h.client_games), 6)            # the disc's switchboard does not resend it
        self.assertFalse(self.h.games_source()[2])
        self.call = self.h.new_call()
        self.assertEqual(self.ask(sb.T_HELLO, hello(5, OTHER, b"ELSEWHERE"))[0], sb.T_WELCOME)
        self.assertIsNone(self.h.client_games)                   # another Saturn or a CD: the folders again

    def disc_hello(self):
        self.call = self.h.new_call()
        self.assertEqual(self.ask(sb.T_HELLO, hello(5, LAST_BRONX, b"LAST BRONX"))[0], sb.T_WELCOME)

    def test_a_switchboard_without_the_cap_is_never_told_to_load(self):
        self.menu(caps=0x5F)
        self.send_list()                                          # a list alone does not make a client load
        t, _, body = self.ask(sb.T_PICK, struct.pack(">I", OTHER))
        self.assertEqual((t, body), (sb.T_OK, b"\x00\x00"))
        self.assertEqual(self.poll()[0], sb.T_STATE)

    def test_old_switchboard_pick_unchanged(self):
        self.call = self.h.new_call()
        self.ask(sb.T_HELLO, hello())                             # version 4, caps 3F
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x01"))
        self.assertEqual(self.ask(POLL)[0], sb.T_STATE)
        self.run_for(1)
        self.assertIn("load_core", self.cmd_text())


class LobbyReturn(PickBase):
    """A game over on a MiSTer loads the lobby disc, only for the game this Saturn is on, while it is on the call."""

    def setUp(self):
        super().setUp()
        make_lobby_disc(os.path.join(self.root, "online", "SBLOBBY"))
        self.shelf.scan()
        self.helper(sb.Launcher(self.cmd, self.mgl_dir, clock=self.clock))

    def helper(self, launcher, lobby_return=True):
        self.h = sb.Helper(os.path.join(self.dir, "p.txt"), shelf=self.shelf, launcher=launcher, clock=self.clock,
                           lobby_return=lobby_return)
        self.call = self.h.new_call()
        t, _, body = self.ask(sb.T_HELLO, hello())
        self.assertEqual(t, sb.T_WELCOME)
        self.h.set_presence(True)
        return struct.unpack(">I", body[1:5])[0]

    def mgl(self):
        with open(os.path.join(self.mgl_dir, sb.MGL_NAME)) as f:
            return f.read()

    def test_a_game_over_loads_the_lobby_disc_after_its_delay(self):
        self.h._game_over(DIE_HARD, "test")
        self.assertIn('path="online/SBLOBBY/SBLOBBY.cue"', self.mgl())
        self.run_for(sb.LOBBY_RETURN_S - 0.2)
        self.assertEqual(self.cmd_text(), "")
        self.run_for(0.4)
        self.assertEqual(self.cmd_text(), "load_core %s\n" % os.path.join(self.mgl_dir, sb.MGL_NAME))
        self.assertEqual(self.h.launch_lobby, 0)

    def test_the_lobby_reload_says_loading_from_its_load_to_the_lobby_discs_hello(self):
        self.h._game_over(DIE_HARD, "test")
        self.assertFalse(self.h.lobby_loading)
        self.run_for(sb.LOBBY_RETURN_S + 0.4)
        self.assertIn("load_core", self.cmd_text())
        self.assertTrue(self.h.lobby_loading)
        self.assertEqual(self.ask(sb.T_HELLO, hello())[0], sb.T_WELCOME)
        self.assertFalse(self.h.lobby_loading)

    def test_not_for_another_game_nor_while_away_nor_when_off(self):
        self.h._game_over(LAST_BRONX, "another disc's game")
        self.h.set_presence(False)
        self.h._game_over(DIE_HARD, "the Saturn is not on the call")
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text(), "")
        self.helper(sb.Launcher(self.cmd, self.mgl_dir, clock=self.clock), lobby_return=False)
        self.h._game_over(DIE_HARD, "lobby return off")
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text(), "")

    def test_no_lobby_disc_no_launcher(self):
        shutil.rmtree(os.path.join(self.root, "online", "SBLOBBY"))
        self.shelf.scan()
        self.h._game_over(DIE_HARD, "no lobby disc")
        self.helper(sb.Launcher(os.path.join(self.dir, "absent"), self.mgl_dir, clock=self.clock))
        self.h._game_over(DIE_HARD, "no MiSTer")
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text(), "")

    def fake_links(self, where):
        import types
        self.h.links = types.SimpleNamespace(local={"where": where}, present=where != sb.W_AWAY, want_launch=False,
                                             loading=False, _info_all=lambda: None)

    def test_a_room_start_for_this_disc_keeps_it_no_lobby_reload(self):
        self.fake_links(sb.W_SWITCHBOARD)
        self.h._game_over(DIE_HARD, "the room's game is over")
        self.h._partner_pick(DIE_HARD, "the room's start")    # the room started again before the reload
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text(), "")

    def test_a_room_start_while_still_in_that_game_reloads_its_disc(self):
        self.fake_links(sb.W_PLAYING)                        # the Saturn is in the last session's game
        self.h._partner_pick(DIE_HARD, "the room's start")
        self.assertIn('path="online/SBDH/SBDH.cue"', self.mgl())
        self.run_for(1.0)
        self.assertEqual(self.cmd_text().count("load_core"), 1)

    def test_a_room_start_between_calls_loads_its_disc(self):
        self.fake_links(sb.W_AWAY)                           # the call ended: the lobby reload is on its way
        self.h._partner_pick(DIE_HARD, "the room's start")
        self.assertIn('path="online/SBDH/SBDH.cue"', self.mgl())

    def test_a_start_that_ends_before_its_load_goes_loads_nothing(self):
        self.fake_links(sb.W_SWITCHBOARD)
        self.h._partner_pick(LAST_BRONX, "the room's start")
        self.h._unstart(LAST_BRONX)                         # the host cancelled within the launch delay
        self.run_for(1.0)
        self.assertEqual(self.cmd_text(), "")

    def test_the_same_disc_coming_back_keeps_it_another_disc_cancels_it(self):
        self.h._game_over(DIE_HARD, "its partner left")
        self.run_for(1.0)
        self.ask(sb.T_HELLO, hello())                    # the game dropped to its switchboard first
        self.run_for(sb.LOBBY_RETURN_S + 0.5)
        self.assertEqual(self.cmd_text().count("load_core"), 1)
        open(self.cmd, "w").close()
        self.h._game_over(DIE_HARD, "again")
        self.ask(sb.T_HELLO, hello(game=LAST_BRONX, title=b"LAST BRONX"))      # the player loaded another disc
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text(), "")

    def panel_hello(self, game=DIE_HARD):
        return bytes([5]) + struct.pack(">II", 0x5F | sb.CAP_ROOMS, game) + bytes([15]) + b"DIE HARD ARCADE"

    def test_a_reset_into_a_panel_switchboard_is_the_lobby_no_reload(self):
        self.h._game_over(DIE_HARD, "its partner left")         # the lockstep/relay end, then the OSD reset
        self.run_for(1.0)
        self.assertEqual(self.ask(sb.T_HELLO, self.panel_hello())[0], sb.T_WELCOME)
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text(), "")                   # one restart: the reset itself
        self.h.in_hello = True                                  # a game over raised inside that HELLO
        self.h._game_over(DIE_HARD, "our Saturn re-attached")
        self.h.in_hello = False
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text(), "")

    def test_back_to_the_lobby_loads_the_lobby_disc(self):
        caps = struct.unpack(">I", self.ask(sb.T_HELLO, self.panel_hello())[2][1:5])[0]
        self.assertTrue(caps & sb.CAP_LOBBY_DISC)
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", sb.LOBBY_PICK))[::2], (sb.T_OK, bytes([0, 1])))
        self.assertIn('path="online/SBLOBBY/SBLOBBY.cue"', self.mgl())
        self.run_for(1.0)
        self.assertEqual(self.cmd_text(), "load_core %s\n" % os.path.join(self.mgl_dir, sb.MGL_NAME))
        self.assertEqual(self.h.pick, 0)
        shutil.rmtree(os.path.join(self.root, "online", "SBLOBBY"))
        self.shelf.scan()
        caps = struct.unpack(">I", self.ask(sb.T_HELLO, self.panel_hello())[2][1:5])[0]
        self.assertFalse(caps & sb.CAP_LOBBY_DISC)
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", sb.LOBBY_PICK))[::2], (sb.T_ERROR, bytes([sb.E_LAUNCH, 0])))

    def test_the_mgl_is_a_hidden_file_in_console(self):
        self.assertEqual(sb.Launcher().mgl, "/media/fat/_Console/.sbhelper.mgl")
        self.assertEqual(sb.Launcher(mgl_dir="/tmp").mgl, "/tmp/.sbhelper.mgl")

    def test_a_pick_replaces_it(self):
        self.h._game_over(DIE_HARD, "test")
        self.assertEqual(self.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x01"))
        self.assertIn('path="online/SBLB/SBLB.cue"', self.mgl())
        self.run_for(sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.cmd_text().count("load_core"), 1)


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
        self.assertEqual(self.read(), "load_core %s\n" % os.path.join(self.mgl_dir, sb.MGL_NAME))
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
