#!/usr/bin/env python3
"""games.json against mkonline.py's GAMES and the helper's ROOM_GAMES, and mkmanifest.py on discs.
/usr/bin/python3 -m unittest -v test_manifest   (SB_ONLINE_DISCS=<built online folder> also rebuilds the file)"""

import collections
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

import test_games

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
import mkmanifest  # noqa: E402
from mkonline import GAMES  # noqa: E402

sb = test_games.sb
FILE = os.path.join(REPO, "games.json")
MD5 = re.compile(r"^[0-9a-f]{32}$")


def committed():
    with open(FILE, encoding="utf-8") as f:
        return json.load(f)


class Schema(unittest.TestCase):
    def test_shape(self):
        m = committed()
        self.assertEqual(sorted(m), ["discs", "schema", "switchboard"])
        self.assertEqual(m["schema"], mkmanifest.SCHEMA)
        self.assertRegex(m["switchboard"]["version"], r"^(\d{6}|dev)$")
        self.assertRegex(m["switchboard"]["commit"], r"^[0-9a-f]{7,40}$")
        keys = ["disc", "match_id", "name", "disc_title", "method", "seats", "min_players", "players_per_saturn",
                "source", "track01_md5"]
        for d in m["discs"]:
            self.assertEqual(list(d), keys, d["disc"])
            self.assertRegex(d["track01_md5"], MD5)
            self.assertTrue(d["name"])
            if d["method"] == "none":
                continue
            self.assertIn(d["method"], ("lockstep", "relay"))
            self.assertRegex(d["match_id"], r"^[0-9A-F]{8}$")
            self.assertGreaterEqual(d["seats"], d["min_players"])
            self.assertGreaterEqual(d["min_players"], 2)
            self.assertEqual(sorted(d["source"]), ["image", "track01_md5"])
            self.assertRegex(d["source"]["track01_md5"], MD5)
        ids = [d["match_id"] for d in m["discs"] if d["match_id"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_mkonline_game_exactly_once(self):
        got = collections.Counter(d["disc"] for d in committed()["discs"])
        self.assertEqual(got, collections.Counter(list(GAMES) + list(mkmanifest.NO_GAME)))

    def test_agrees_with_mkonline_and_the_helper(self):
        for d in committed()["discs"]:
            if d["disc"] not in GAMES:
                continue
            g = GAMES[d["disc"]]
            self.assertEqual((d["name"], d["source"]), (g.name, {"image": g.source, "track01_md5": g.md5}))
            seats, kind = sb.game_seats(d["disc_title"])[:2]
            self.assertEqual((d["seats"], d["method"]), (seats, "lockstep" if kind == sb.K_LOCKSTEP else "relay"),
                             d["disc"])

    def test_the_helpers_lockstep_ids_are_the_manifests(self):
        ids = {int(d["match_id"], 16): d["disc_title"] for d in committed()["discs"] if d["method"] == "lockstep"}
        self.assertEqual(sorted(sb.ROOM_GAME_IDS), sorted(ids))
        for game, title in ids.items():
            self.assertEqual(sb.game_seats("", game), sb.game_seats(title), title)


class Generator(unittest.TestCase):
    """mkmanifest.py on discs shaped like the committed ones (no retail image needed)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.m = committed()
        self.version = self.m["switchboard"]["version"]
        for d in self.m["discs"]:
            self.disc(d)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def disc(self, d, version=None, title=None):
        folder = os.path.join(self.dir, d["disc"])
        shutil.rmtree(folder, ignore_errors=True)
        if d["match_id"] is None:
            return test_games.make_lobby_disc(folder, d["disc"])
        image = b"\0" * 100 + b"\0v" + (version or self.version).encode() + b"\0" + b"\x11" * 300
        return test_games.make_disc(folder, d["disc"], int(d["match_id"], 16), title or d["disc_title"], image=image)

    def test_rebuilds_the_committed_file(self):
        got = mkmanifest.manifest(self.dir, self.m["switchboard"]["commit"])
        for a, b in zip(got["discs"], self.m["discs"]):
            b["track01_md5"] = a["track01_md5"]       # the synthetic discs' bytes are not the release's
        self.assertEqual(mkmanifest.dumps(got), mkmanifest.dumps(self.m))

    def test_two_builds_refused(self):
        self.disc(self.m["discs"][0], version="991231")
        with self.assertRaises(SystemExit):
            mkmanifest.manifest(self.dir, "abc1234")
        self.assertEqual(mkmanifest.manifest(self.dir, "abc1234", "991231")["switchboard"]["version"], "991231")

    def test_missing_disc_refused(self):
        shutil.rmtree(os.path.join(self.dir, "SBWH4"))
        with self.assertRaises(SystemExit):
            mkmanifest.manifest(self.dir, "abc1234")

    def test_title_the_helper_does_not_lockstep_refused(self):
        wh = next(d for d in self.m["discs"] if d["disc"] == "SBWH4")
        self.disc(wh, title="WINTER HEAT")      # the helper's rooms would give it two relay seats
        with self.assertRaises(SystemExit):
            mkmanifest.manifest(self.dir, "abc1234")


@unittest.skipUnless(os.environ.get("SB_ONLINE_DISCS"), "SB_ONLINE_DISCS: the release's built online folder")
class Release(unittest.TestCase):
    def test_committed_file_is_what_the_discs_give(self):
        m = committed()
        got = mkmanifest.dumps(mkmanifest.manifest(os.environ["SB_ONLINE_DISCS"], m["switchboard"]["commit"]))
        with open(FILE, encoding="utf-8") as f:
            self.assertEqual(got, f.read())


if __name__ == "__main__":
    unittest.main()
