#!/usr/bin/env python3
"""Disc ids (backlog 16): the switchboard's two CRC-32s of XBAND.BIN in HELLO, the same read from a disc file, D_DISC
between helpers, and DiscCheck's per-seat lines and WARNING at a room start.
/usr/bin/python3 -m unittest -v test_disc_ids"""

import os
import random
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

import test_games
import test_lobby
import test_rooms

sb = test_lobby.sb
HERE, REPO = test_lobby.HERE, test_lobby.REPO
BM = test_rooms.BM
IDS, FRONT, OTHER = (0x11112222, 0x33334444), (0x11112222, 0x55556666), (0x77778888, 0x9999AAAA)


class FromTheFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def test_the_files_id_starts_at_the_payload_and_the_build_id_covers_all_of_xband_bin(self):
        cue = test_games.make_disc(self.dir, "GH", 0x6EEC79CC, "GUARDIAN HEROES", mailbox=0x060033FC)
        blob = sb.xband_blob(cue)
        at = blob.index(b"FDP3")
        got = sb.read_disc_ids(cue)
        self.assertEqual(got, (0x6EEC79CC, "GUARDIAN HEROES", zlib.crc32(blob[at:]), zlib.crc32(blob)))
        self.assertEqual(sb.read_disc(cue), got[:2])

    def test_a_payload_with_a_save_default_is_read_to_its_end(self):
        cue = test_games.make_disc(self.dir, "FM", 0x99C1ECA1, "FIGHTERS MEGAMIX", mailbox=0x06003FFC,
                                   save=b"FIGHTERS_ON", default=b"D" * 41)
        blob = sb.xband_blob(cue)
        at = blob.index(b"FDP5")
        self.assertEqual(sb.read_disc_ids(cue), (0x99C1ECA1, "FIGHTERS MEGAMIX", zlib.crc32(blob[at:]), zlib.crc32(blob)))

    def test_another_image_moves_only_the_build_id_and_another_ip_moves_both(self):
        a = sb.read_disc_ids(test_games.make_disc(os.path.join(self.dir, "a"), "X", 0x1234))
        b = sb.read_disc_ids(test_games.make_disc(os.path.join(self.dir, "b"), "X", 0x1234, image=b"FDP2" + b"\x22" * 400))
        self.assertEqual((a[2] == b[2], a[3] == b[3]), (True, False))

    def test_zero_is_never_an_id(self):
        self.assertEqual(sb.disc_id(b""), 1)                    # zlib.crc32(b"") is 0
        self.assertEqual(sb.disc_id(b"abc"), zlib.crc32(b"abc"))

    def test_the_shelf_keeps_each_discs_ids(self):
        test_games.make_disc(os.path.join(self.dir, "online", "GH"), "GH", 0x6EEC79CC, "GUARDIAN HEROES")
        shelf = sb.GameShelf(folders=[os.path.join(self.dir, "online")])
        shelf.scan()
        g = shelf.find(0x6EEC79CC)
        self.assertEqual(tuple(g["disc"]), sb.read_disc_ids(g["cue"])[2:])


class FromTheSaturn(test_lobby.Lobby):
    """sbc.c built for the host: sbc_disc_id is zlib's CRC-32, HELLO carries the ids after the title, and a Helper
    takes them (and a HELLO without them) into its links."""

    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.bin = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.bin, "csbc")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Werror", "-D_POSIX_C_SOURCE=200809L",
                               "-I", os.path.join(HERE, "stub"), "-I", REPO, "-o", cls.exe,
                               os.path.join(HERE, "csbc_main.c"),
                               os.environ.get("SBC_UNDER_TEST") or os.path.join(REPO, "sbc.c"),
                               os.path.join(REPO, "sbframe.c")])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.bin)

    def client(self, links, shelf=None):
        with open(os.path.join(self.dir, "a.txt"), "w") as f:
            f.write("A\n")
        h = sb.Helper(os.path.join(self.dir, "a.txt"), links=links, shelf=shelf or sb.GameShelf(folders=[]),
                      clock=self.clock)
        h.call = h.new_call()
        c = test_lobby.CClient(self.exe, h)
        self.addCleanup(c.close)
        return h, c

    def test_sbc_disc_id_is_the_helpers(self):
        a = self.make("A")
        h, c = self.client(a)
        rnd = random.Random(16)
        for n in (0, 1, 3, 255, 500):
            data = bytes(rnd.randrange(256) for _ in range(n))
            self.assertEqual(c("discid " + data.hex()), "%08X" % sb.disc_id(data), n)

    def test_hello_carries_both_ids_after_the_title_and_the_helper_sends_them_on(self):
        a, b = self.make("A"), self.make("B")
        self.until(lambda: self.meshed([a, b]), 40, "linked")
        h, c = self.client(a)
        with self.assertLogs("sbhelper", "INFO") as logs:
            self.assertEqual(c("hello_disc 4F 4 %X %X %X GUARDIAN HEROES" % ((BM,) + IDS))[:4], "ok A")
        self.assertEqual(c.sent[-1], (sb.T_HELLO, bytes([5]) + struct.pack(">II", 0x4F, BM) + b"\x0fGUARDIAN HEROES" +
                                      struct.pack(">II", *IDS)))
        self.assertIn("disc 11112222 build 33334444", "\n".join(logs.output))
        self.assertEqual(a.disc, (BM, IDS, (0, 0)))
        self.advance(1.0)
        self.assertEqual(b.peers[a.hid].disc, (BM, IDS, (0, 0)))

    def test_a_hello_without_ids_is_an_older_disc(self):
        a = self.make("A")
        h, c = self.client(a)
        self.assertEqual(c("hello 4F 4 %X GUARDIAN HEROES" % BM)[:4], "ok A")
        self.assertEqual(a.disc, (BM, (0, 0), (0, 0)))

    def test_a_mister_adds_the_disc_files_ids_and_says_when_the_saturns_differ(self):
        test_games.make_disc(os.path.join(self.dir, "online", "BM"), "BM", BM, "SATURN BOMBERMAN")
        shelf = sb.GameShelf(folders=[os.path.join(self.dir, "online")])
        shelf.scan()
        here = tuple(shelf.find(BM)["disc"])
        a = self.make("A")
        h, c = self.client(a, shelf)
        c("hello 4F 4 %X SATURN BOMBERMAN" % BM)                # an older disc: the file's ids stand in
        self.assertEqual(a.disc, (BM, (0, 0), here))
        with self.assertLogs("sbhelper", "INFO") as logs:
            c("hello_disc 4F 4 %X %X %X SATURN BOMBERMAN" % ((BM,) + IDS))
        self.assertIn("is not the disc file's here", "\n".join(logs.output))
        self.assertEqual(a.disc, (BM, IDS, here))


class AtTheStart(test_rooms.Rooms):
    """Every helper in a room start logs each seat's ids once, and warns when two seats' game files differ."""

    def start(self, n=3, old=()):
        ls = self.group(*"ABCD"[:n])
        for l in ls:
            if l.name in old:                                   # a helper before disc ids: never sends D_DISC
                l._send_disc = lambda p, now: None
                l._on_disc = lambda p, body: None
        a = ls[0]
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        for l in ls[1:]:
            l.rooms.join(self.room_of(l, a).rid)
        self.until(lambda: len(a.rooms.room().members) == n, 5, "all in")
        self.assertEqual(a.rooms.start()[0], 0)
        self.advance(1.0)
        return ls

    def saturns(self, ls, ids, here=(0, 0)):
        with self.assertLogs("sbhelper", "INFO") as logs:
            for l, d in zip(ls, ids):
                l.set_disc(BM, d, here)
            self.advance(2.0)
        return [m for m in logs.output if "room " in m and ("disc" in m.lower() or "builds differ" in m)]

    def test_matching_discs_give_one_line_per_seat_on_every_helper_and_no_warning(self):
        ls = self.start()
        out = self.saturns(ls, [IDS] * 3)
        self.assertFalse([m for m in out if m.startswith("WARNING")])
        for seat, name in ((1, "A"), (2, "B"), (3, "C")):
            line = ": P%d %s: disc 11112222 build 33334444 (its Saturn's)" % (seat, name)
            self.assertEqual(sum(1 for m in out if m.endswith(line)), 3, line)     # once on each of the three helpers

    def test_different_game_files_warn_on_every_helper(self):
        ls = self.start()
        out = self.saturns(ls, [IDS, IDS, OTHER])
        warn = [m for m in out if m.startswith("WARNING")]
        self.assertEqual(len(warn), 3, out)
        self.assertIn("DISCS DIFFER", warn[0])
        self.assertIn("P3 C disc 77778888 build 9999AAAA", warn[0])
        for l in ls:
            self.assertIsNotNone(l.rooms.cur)                   # play goes on

    def test_another_front_is_said_but_is_no_warning(self):
        ls = self.start(2)
        out = self.saturns(ls, [IDS, FRONT])
        self.assertFalse([m for m in out if m.startswith("WARNING")])
        self.assertEqual(sum(1 for m in out if "same game files, switchboard builds differ" in m), 2)

    def test_an_older_helper_is_logged_as_not_reported_and_the_rest_still_compare(self):
        ls = self.start(old="C")
        out = self.saturns(ls[:2], [IDS, OTHER])
        self.assertEqual(sum(1 for m in out if m.startswith("WARNING") and "DISCS DIFFER" in m), 2)   # not on C
        self.assertFalse([m for m in out if "P3 C" in m and "disc 7" in m])
        with self.assertLogs("sbhelper", "INFO") as logs:
            self.advance(sb.DISC_WAIT_S)
        late = [m for m in logs.output if "P3 C: disc not reported in %.0f s (its helper predates disc ids)" % sb.DISC_WAIT_S in m]
        self.assertEqual(len(late), 2, logs.output)             # A's and B's (C itself is the older helper here)

    def test_an_older_disc_is_unknown_and_never_a_mismatch(self):
        ls = self.start(2)
        out = self.saturns(ls, [IDS, (0, 0)])
        self.assertFalse([m for m in out if m.startswith("WARNING")])
        self.assertEqual(sum(1 for m in out if m.endswith("P2 B: disc unknown (its disc predates disc ids)")), 2)

    def test_the_disc_files_ids_stand_in_for_an_older_disc_on_a_mister(self):
        ls = self.start(2)
        ls[0].set_disc(BM, IDS, (0, 0))
        out = self.saturns(ls[1:], [(0, 0)], here=OTHER)
        self.assertTrue([m for m in out if m.startswith("WARNING") and "DISCS DIFFER" in m])
        self.assertTrue([m for m in out if "P2 B: disc 77778888 build 9999AAAA (the disc file's" in m])


if __name__ == "__main__":
    unittest.main()
