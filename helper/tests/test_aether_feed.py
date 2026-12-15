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
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location("mkaether", os.environ.get("MKAETHER_UNDER_TEST") or
                                               os.path.join(REPO, "mkaether.py"))
mk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mk)
sys.path.insert(0, REPO)
import mkdisc  # noqa: E402
import mkonline  # noqa: E402
from mkcue import mode1_sector  # noqa: E402


class Committed(unittest.TestCase):
    def test_the_committed_feed_is_in_step(self):
        self.assertEqual(mk.check(os.path.join(REPO, "aether", "games.json"), os.path.join(REPO, "aether", "patches"),
                                  mk.sb_games(os.path.join(REPO, "games.json")),
                                  mk.aether_compat(os.path.join(REPO, "helper", "sbhelper.py"))), [])

    def test_only_the_ready_list_is_ready(self):
        feed = mk.load_feed(os.path.join(REPO, "aether", "games.json"))["games"]
        self.assertEqual({e["disc"] for e in feed if e["aether_ready"] is not False}, set(mk.AETHER_READY))

    def test_only_the_lite_list_is_lite(self):
        feed = mk.load_feed(os.path.join(REPO, "aether", "games.json"))["games"]
        self.assertEqual({e["disc"] for e in feed if e.get("lite") is True}, set(mk.AETHER_LITE))
        self.assertTrue(all(isinstance(e.get("lite"), bool) for e in feed))


IP = b"SEGA SEGASATURN ".ljust(0x20) + b"T-99999G  ".ljust(0x20) + b"JU".ljust(16)


def sector(lba, rnd):
    user = bytes(rnd.getrandbits(8) for _ in range(2048))
    return bytes(16) + (IP + user[len(IP):] if lba == 0 else user) + bytes(288)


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
                                 "track01_md5": hashlib.md5(self.built1).hexdigest()}]}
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
                       feed=self.feed, patches=self.patches, compat=1, ready_set={"SBGAME"},
                       display_name=kw.pop("display_name", "Game (Aether)"), **kw)

    def check(self, compat=1, ready_set=frozenset({"SBGAME"}), lite_set=frozenset()):
        return mk.check(self.feed, self.patches, self.games, compat, ready_set, lite_set=lite_set)


class Make(Discs):
    def test_the_entry_has_the_agreed_fields(self):
        e = self.make(hardware="proven", notes="probe build")
        self.assertEqual(e["disc"], "SBGAME")
        self.assertEqual((e["match_id"], e["seats"], e["min_players"], e["players_per_saturn"]), ("12345678", 2, 2, 1))
        self.assertEqual((e["aether_ready"], e["aether_compat"], e["hardware"], e["notes"]), (True, 1, "proven", "probe build"))
        self.assertEqual(e["source"]["release"], "Game (USA)")          # the retail disc the user brings
        self.assertEqual((e["source"]["product"], e["source"]["region"]), ("T-99999G", "JU"))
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

    def test_a_new_entry_is_v0_1_initial_release_and_check_wants_both_fields(self):
        e = self.make()
        self.assertEqual((e["version"], e["changes"]), ("v0.1", "Initial Release"))
        doc = mk.load_feed(self.feed)
        del doc["games"][0]["changes"]
        mk.save_feed(doc, self.feed)
        self.assertTrue(any("changes" in b for b in self.check()), self.check())
        doc["games"][0]["changes"], doc["games"][0]["version"] = "x", "1.0"          # not vN.N
        mk.save_feed(doc, self.feed)
        self.assertTrue(any("version" in b for b in self.check()), self.check())

    def test_check_wants_a_plain_display_name(self):
        e = self.make()
        self.assertEqual(e["display_name"], "Game (Aether)")
        for bad in ("Game", "Game 4P (Aether)", "Game (4P) (Aether)", "Game (Aether) 2P", "", None, "(Aether)"):
            doc = mk.load_feed(self.feed)
            if bad is None:
                del doc["games"][0]["display_name"]
            else:
                doc["games"][0]["display_name"] = bad
            mk.save_feed(doc, self.feed)
            self.assertTrue(any("display_name" in b for b in self.check()), (bad, self.check()))
        with self.assertRaises(mk.PatchError):
            self.make(display_name="Game 2P (Aether)")
        with self.assertRaises(mk.PatchError):
            mk.make("SBGAME", self.retail, self.built, "untested", games=self.games, feed=self.feed,
                    patches=self.patches, compat=1, ready_set={"SBGAME"})                # no name anywhere

    def test_a_names_only_change_needs_no_version_bump(self):
        self.make()
        before = mk.load_feed(self.feed)
        mk.set_names(self.feed, {"SBGAME": "Other (Aether)"})
        self.assertEqual(mk.load_feed(self.feed)["games"][0]["display_name"], "Other (Aether)")
        self.assertEqual(mk.check(self.feed, self.patches, self.games, 1, {"SBGAME"}, before=before), [])

    def test_the_committed_names_are_the_table(self):
        feed = mk.load_feed(os.path.join(REPO, "aether", "games.json"))["games"]
        names = {e["disc"]: e["display_name"] for e in feed}
        self.assertEqual(names, {d: mk.DISPLAY_NAMES[d] for d in names})
        release = {d for d, g in mkonline.GAMES.items() if g.retail}
        self.assertEqual(set(mk.DISPLAY_NAMES), release | set(mkonline.UTILITY))   # and the discs with no game

    def rebuild(self):
        """A new build of the disc: another target md5 for the same game."""
        built = bytearray(self.built1)
        built[2352 * 4 + 200:2352 * 4 + 210] = b"NEW BUILD!"
        self.built1 = bytes(built)
        with open(self.built.replace(".cue", " (Track 01).bin"), "wb") as f:
            f.write(self.built1)
        self.games["discs"][0]["track01_md5"] = hashlib.md5(self.built1).hexdigest()

    def test_a_changed_disc_needs_a_higher_version_and_its_changes(self):
        self.make()
        self.rebuild()
        with self.assertRaises(mk.PatchError) as x:                                   # not a TTY: the flags are needed
            self.make(ask=None)
        self.assertIn("--version", str(x.exception))
        with self.assertRaises(mk.PatchError):
            self.make(version="v0.1", changes="Same version")                          # not higher
        e = self.make(version="v0.2", changes="Faster start")
        self.assertEqual((e["version"], e["changes"]), ("v0.2", "Faster start"))
        e = self.make()                                                                # unchanged since: kept
        self.assertEqual((e["version"], e["changes"]), ("v0.2", "Faster start"))

    def test_on_a_tty_make_asks_for_the_version_and_changes(self):
        self.make()
        self.rebuild()
        answers = iter(["v0.1", "v0.3", "A fix"])                                      # a lower one is asked again
        e = self.make(ask=lambda prompt: next(answers))
        self.assertEqual((e["version"], e["changes"]), ("v0.3", "A fix"))

    def test_check_catches_a_changed_md5_without_a_version_bump(self):
        self.make()
        before = mk.load_feed(self.feed)
        self.rebuild()
        self.make(version="v0.2", changes="Faster start")
        self.assertEqual(mk.check(self.feed, self.patches, self.games, 1, {"SBGAME"}, before=before), [])
        doc = mk.load_feed(self.feed)
        doc["games"][0]["version"] = "v0.1"                                            # changed, not bumped
        mk.save_feed(doc, self.feed)
        self.assertTrue(any("bump" in b for b in mk.check(self.feed, self.patches, self.games, 1, {"SBGAME"}, before=before)))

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
        self.games["discs"][0]["track01_md5"] = "1" * 32       # the disc was rebuilt, the patch was not
        self.assertTrue(any("stale" in b for b in self.check()), self.check())
        self.games["discs"][0]["track01_md5"] = hashlib.md5(self.built1).hexdigest()
        self.assertEqual(self.check(compat=2)[0], "SBGAME: aether_compat 1 is not sbhelper's 2")
        with open(os.path.join(self.patches, "SBGAME.bps"), "r+b") as f:
            f.seek(10)
            f.write(b"\xff")
        self.assertTrue(any("sha256" in b for b in self.check()), self.check())

    def test_check_catches_a_source_that_is_not_the_published_retail_disc(self):
        self.make()
        self.games["discs"][0]["source"]["track01_md5"] = "2" * 32
        self.assertTrue(any("source Track 01" in b for b in self.check()), self.check())

    def test_an_unready_disc_marked_ready_fails_check(self):
        self.make()
        self.assertEqual(self.check(ready_set=frozenset()),
                         ["SBGAME: aether_ready True, but it is not in AETHER_READY"])
        self.make(ready=False)
        self.assertEqual(self.check(), ["SBGAME: aether_ready False, but it is in AETHER_READY"])
        mk.set_ready(self.feed, {"SBGAME"})
        self.assertEqual(self.check(), [])

    def test_a_lite_flag_off_the_lite_list_fails_check(self):
        self.make()
        self.assertEqual(self.check(lite_set=frozenset({"SBGAME"})), ["SBGAME: lite False, but it is in AETHER_LITE"])
        mk.set_ready(self.feed, {"SBGAME"}, lite_set={"SBGAME"})
        self.assertEqual(self.check(lite_set=frozenset({"SBGAME"})), [])
        self.assertEqual(self.check(), ["SBGAME: lite True, but it is not in AETHER_LITE"])

    def test_source_fields_come_from_the_entry_s_own_retail_disc(self):
        self.make()
        doc = mk.load_feed(self.feed)
        del doc["games"][0]["source"]["product"]
        mk.save_feed(doc, self.feed)
        self.assertTrue(any("source product" in b for b in self.check()), self.check())
        with self.assertRaises(mk.PatchError):
            mk.set_source("SBGAME", self.built, self.feed)              # not the entry's source Track 01
        e = mk.set_source("SBGAME", self.retail, self.feed)
        self.assertEqual(list(e["source"]), ["release", "product", "region", "tracks"])
        self.assertEqual(self.check(), [])

    def test_a_track_without_ip_bin_is_refused(self):
        with self.assertRaises(mk.PatchError):
            mk.ip_bin(bytes(2352))

    def test_a_probe_build_is_in_step_when_games_json_lists_it(self):
        self.games["discs"][0]["track01_md5"] = "3" * 32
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
    user[0][:len(IP)] = IP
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
    return b"".join(mode1_sector(i, bytes(u)) for i, u in enumerate(user))


class LibraryData(Discs):
    """A disc laid out from retail gets Sega's XBAND/XBAND.DAT from lib/; mkdisc.py --zero-unread zeroes it, so the
    built disc games.json publishes is the one the patch makes, and a disc still carrying it is refused."""

    def setUp(self):
        super().setUp()
        rnd = random.Random(9)
        self.t1 = iso_track(bytes(4096))
        self.retail = self.disc("retail2", "Game (USA)", self.t1, self.t2)
        self.games["discs"][0]["source"]["track01_md5"] = hashlib.md5(self.t1).hexdigest()
        self.carrying = iso_track(bytes(rnd.getrandbits(8) for _ in range(4096)))

    def built_as(self, t1):
        self.built = self.disc("built-%d" % len(os.listdir(self.d)), "SBGAME", t1, self.t2)
        self.games["discs"][0]["track01_md5"] = hashlib.md5(t1).hexdigest()

    def test_the_unread_sectors_are_the_library_data(self):
        self.assertEqual(mkdisc.unread_sectors(self.carrying), {22: "XBAND/XBAND.DAT", 23: "XBAND/XBAND.DAT"})

    def test_a_built_disc_carrying_library_data_is_refused(self):
        self.built_as(self.carrying)
        with self.assertRaises(mk.PatchError):
            self.make()

    def test_the_zeroed_disc_is_the_target(self):
        zeroed = bytearray(self.carrying)
        for lba in mkdisc.unread_sectors(self.carrying):
            zeroed[lba * 2352:(lba + 1) * 2352] = mode1_sector(lba, bytes(2048))
        self.built_as(bytes(zeroed))
        e = self.make(hardware="proven")
        with open(os.path.join(self.patches, "SBGAME.bps"), "rb") as f:
            self.assertEqual(mk.apply(self.t1, f.read()), bytes(zeroed))
        self.assertEqual(e["target"]["track01_md5"], hashlib.md5(zeroed).hexdigest())
        self.assertEqual(self.check(), [])


if __name__ == "__main__":
    unittest.main()
