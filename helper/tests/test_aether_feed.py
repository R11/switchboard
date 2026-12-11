#!/usr/bin/env python3
"""The Aether Card Manager's game feed (mkaether.py: aether/games.json, aether/patches/<DISC>.bps; #20 patch feed).
The committed feed is checked in step with games.json and sbhelper (a stale patch fails here); make is checked on
synthetic discs (no game data in the repository). /usr/bin/python3 -m unittest -v test_aether_feed"""
import hashlib
import importlib.util
import json
import os
import random
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location("mkaether", os.environ.get("MKAETHER_UNDER_TEST") or
                                               os.path.join(REPO, "mkaether.py"))
mk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mk)


class Committed(unittest.TestCase):
    def test_the_committed_feed_is_in_step(self):
        self.assertEqual(mk.check(os.path.join(REPO, "aether", "games.json"), os.path.join(REPO, "aether", "patches"),
                                  mk.sb_games(os.path.join(REPO, "games.json")),
                                  mk.aether_compat(os.path.join(REPO, "helper", "sbhelper.py"))), [])


def sector(lba, rnd):
    return bytes(16) + bytes(rnd.getrandbits(8) for _ in range(2048)) + bytes(288)


class Discs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        rnd = random.Random(7)
        self.t1 = b"".join(sector(i, rnd) for i in range(40))
        self.t2 = bytes(rnd.getrandbits(8) for _ in range(2352 * 30))
        built = bytearray(self.t1)
        built[2352 * 3 + 100:2352 * 3 + 140] = b"S" * 40              # the hook's bytes in two sectors
        built[2352 * 20 + 16:2352 * 20 + 16 + 2048] = self.t1[2352 * 5 + 16:2352 * 5 + 16 + 2048]
        self.built1 = bytes(built)
        self.retail = self.disc("retail", "Game (USA)", self.t1, self.t2)
        self.built = self.disc("built", "SBGAME", self.built1, self.t2)
        self.games = {"discs": [{"disc": "SBGAME", "match_id": "12345678", "name": "Game 2P (USA)",
                                 "disc_title": "GAME 2P", "method": "lockstep", "seats": 2, "min_players": 2,
                                 "players_per_saturn": 1, "source": {"image": "Game (USA), Redump",
                                                                     "track01_md5": hashlib.md5(self.t1).hexdigest()},
                                 "track01_md5": "0" * 32, "track01_md5_aether": hashlib.md5(self.built1).hexdigest()}]}
        self.feed = os.path.join(self.d, "aether", "games.json")
        self.patches = os.path.join(self.d, "aether", "patches")
        os.makedirs(self.patches)

    def disc(self, sub, stem, t1, t2):
        d = os.path.join(self.d, sub)
        os.makedirs(d)
        for n, b in ((1, t1), (2, t2)):
            with open(os.path.join(d, "%s (Track %02d).bin" % (stem, n)), "wb") as f:
                f.write(b)
        cue = os.path.join(d, stem + ".cue")
        with open(cue, "w") as f:
            f.write('FILE "%s (Track 01).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n' % stem +
                    'FILE "%s (Track 02).bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n'
                    '    INDEX 01 00:02:00\n' % stem)
        return cue

    def make(self, **kw):
        return mk.make("SBGAME", self.retail, self.built, kw.pop("hardware", "untested"), games=self.games,
                       feed=self.feed, patches=self.patches, compat=1, **kw)

    def check(self, compat=1):
        return mk.check(self.feed, self.patches, self.games, compat)


class Make(Discs):
    def test_the_entry_has_the_agreed_fields(self):
        e = self.make(hardware="proven", notes="probe build")
        self.assertEqual(e["disc"], "SBGAME")
        self.assertEqual((e["match_id"], e["seats"], e["min_players"], e["players_per_saturn"]), ("12345678", 2, 2, 1))
        self.assertEqual((e["aether_ready"], e["aether_compat"], e["hardware"], e["notes"]), (True, 1, "proven", "probe build"))
        self.assertEqual(e["source"]["release"], "Game (USA)")          # the retail disc the user brings
        self.assertEqual([(t["track"], t["md5"], t["size"]) for t in e["source"]["tracks"]],
                         [(1, hashlib.md5(self.t1).hexdigest(), len(self.t1)), (2, hashlib.md5(self.t2).hexdigest(), len(self.t2))])
        self.assertEqual(e["target"]["track01_md5"], hashlib.md5(self.built1).hexdigest())
        self.assertEqual(e["target"]["bps"], "patches/SBGAME.bps")
        with open(os.path.join(self.patches, "SBGAME.bps"), "rb") as f:
            p = f.read()
        self.assertEqual(e["target"]["bps_sha256"], hashlib.sha256(p).hexdigest())
        self.assertEqual(mk.apply(self.t1, p), self.built1)          # the vanilla Track 01 -> the built one
        self.assertLess(len(p), len(self.built1) // 4)               # a patch, not the disc
        with open(self.feed, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["games"], [e])
        self.assertEqual(self.check(), [])

    def test_source_bytes_moved_off_their_sector_are_copied_not_carried(self):
        built = bytearray(self.t1)
        built[2352 * 30 + 19:2352 * 30 + 19 + 1500] = self.t1[2352 * 5 + 116:2352 * 5 + 116 + 1500]
        p = mk.encode(self.t1, bytes(built))
        self.assertEqual(mk.apply(self.t1, p), bytes(built))
        self.assertNotIn(self.t1[2352 * 5 + 300:2352 * 5 + 364], p)

    def test_deterministic_and_replaced_not_duplicated(self):
        self.make()
        with open(self.feed, "rb") as f:
            a = f.read()
        self.make()
        with open(self.feed, "rb") as f:
            self.assertEqual(f.read(), a)
        self.assertEqual(len(mk.load_feed(self.feed)["games"]), 1)

    def test_another_track_that_differs_is_refused(self):
        with open(self.built.replace(".cue", " (Track 02).bin"), "r+b") as f:
            f.write(b"\x01")
        with self.assertRaises(mk.PatchError):
            self.make()

    def test_check_catches_a_stale_patch_a_changed_file_and_a_compat_bump(self):
        self.make()
        self.games["discs"][0]["track01_md5_aether"] = "1" * 32       # the disc was rebuilt, the patch was not
        self.assertTrue(any("stale" in b for b in self.check()), self.check())
        self.games["discs"][0]["track01_md5_aether"] = hashlib.md5(self.built1).hexdigest()
        self.assertEqual(self.check(compat=2)[0], "SBGAME: aether_compat 1 is not sbhelper's 2")
        with open(os.path.join(self.patches, "SBGAME.bps"), "r+b") as f:
            f.seek(10)
            f.write(b"\xff")
        self.assertTrue(any("sha256" in b for b in self.check()), self.check())

    def test_check_catches_a_source_that_is_not_the_published_retail_disc(self):
        self.make()
        self.games["discs"][0]["source"]["track01_md5"] = "2" * 32
        self.assertTrue(any("source Track 01" in b for b in self.check()), self.check())

    def test_a_probe_build_is_in_step_when_games_json_lists_it(self):
        self.games["discs"][0]["track01_md5_aether"] = "3" * 32
        self.make()
        self.assertTrue(self.check())
        self.games["discs"][0]["track01_md5_probe"] = hashlib.md5(self.built1).hexdigest()
        self.assertEqual(self.check(), [])


def _rec(name, lba, size, is_dir):
    n = 33 + len(name)
    n += n & 1
    r = bytearray(n)
    r[0] = n
    r[2:6] = lba.to_bytes(4, "little"); r[6:10] = lba.to_bytes(4, "big")
    r[10:14] = size.to_bytes(4, "little"); r[14:18] = size.to_bytes(4, "big")
    r[25] = 2 if is_dir else 0
    r[32] = len(name)
    r[33:33 + len(name)] = name
    return bytes(r)


def iso_track(xband_dat, n=40):
    """A Track 01 with ISO 9660: root (LBA 20) -> XBAND/ (21) -> XBAND.DAT (LBA 22, 2 sectors), GAME.BIN (24)."""
    user = [bytearray(2048) for _ in range(n)]
    pvd = user[16]
    pvd[0], pvd[1:6], pvd[6] = 1, b"CD001", 1
    pvd[156:156 + 34] = _rec(b"\x00", 20, 2048, True)
    user[17][0], user[17][1:6] = 255, b"CD001"
    user[20][:] = (_rec(b"\x00", 20, 2048, True) + _rec(b"\x01", 20, 2048, True) + _rec(b"XBAND", 21, 2048, True) +
                   _rec(b"GAME.BIN;1", 24, 2048, False)).ljust(2048, b"\x00")
    user[21][:] = (_rec(b"\x00", 21, 2048, True) + _rec(b"\x01", 20, 2048, True) +
                   _rec(b"XBAND.DAT;1", 22, 4096, False)).ljust(2048, b"\x00")
    user[22][:] = xband_dat[:2048]
    user[23][:] = xband_dat[2048:4096]
    user[24][:] = b"G" * 2048
    return b"".join(mk.mode1_sector(i, bytes(u)) for i, u in enumerate(user))


class XbandFiles(Discs):
    """Sega's XBAND OS files (XBAND/XBAND.DAT, DRAMDB.BIN, THEME) are never carried by a patch: the target's interface
    sectors the retail disc does not have are zeroed (switchboard replaces XBAND OS), so the feed's target is that
    disc, and built_track01_md5 is the disc mkonline.py made (what games.json publishes)."""

    def setUp(self):
        super().setUp()
        rnd = random.Random(9)
        self.t1 = iso_track(bytes(4096))
        self.built1 = iso_track(bytes(rnd.getrandbits(8) for _ in range(4096)))   # Sega's XBAND.DAT
        self.retail = self.disc("retail2", "Game (USA)", self.t1, self.t2)
        self.built = self.disc("built2", "SBGAME", self.built1, self.t2)
        self.games["discs"][0]["source"]["track01_md5"] = hashlib.md5(self.t1).hexdigest()
        self.games["discs"][0]["track01_md5_aether"] = hashlib.md5(self.built1).hexdigest()

    def test_the_xband_files_are_not_in_the_patch(self):
        e = self.make()
        with open(os.path.join(self.patches, "SBGAME.bps"), "rb") as f:
            made = mk.apply(self.t1, f.read())
        self.assertEqual(made, iso_track(bytes(4096)))                 # XBAND.DAT zeroed, the rest the built disc's
        self.assertEqual(e["target"]["track01_md5"], hashlib.md5(made).hexdigest())
        self.assertEqual(e["target"]["built_track01_md5"], hashlib.md5(self.built1).hexdigest())
        self.assertEqual(self.check(), [])

    def test_proven_on_another_disc_than_the_patch_makes_is_refused(self):
        """WH's probe disc ran on hardware as mkonline built it (XBAND OS files in); the patch makes the zeroed one. A
        proven label names the md5 that ran, and check refuses it on a target that differs."""
        e = self.make(hardware="proven")
        self.assertEqual(e["hardware_md5"], hashlib.md5(self.built1).hexdigest())
        self.assertNotEqual(e["target"]["track01_md5"], e["hardware_md5"])
        self.assertTrue(any("proven on" in b for b in self.check()), self.check())
        self.assertEqual(self.make(hardware="untested")["hardware"], "untested")
        self.assertEqual(self.check(), [])


if __name__ == "__main__":
    unittest.main()
