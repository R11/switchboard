#!/usr/bin/env python3
"""testkit/mkkit.py: builds sbtest-card.zip (cardkit.py, README.txt, MANIFEST.json, payload/) from an Aether build and
the pinned disc folders, checked against testkit/kit.json. Until kit.json's PLACEHOLDERs are filled, the zip carries
them and cardkit refuses to install it.
python3 -m unittest -v test_mkkit"""

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import cardkit  # noqa: E402
import mkkit  # noqa: E402

TRACK1 = b"SBWH4P track 1"


def md5(b):
    return hashlib.md5(b).hexdigest()


class Kit(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.aether = os.path.join(self.t, "aether-build")
        self.put(self.aether, "autoboot.iso", b"iso")
        self.put(self.aether, "aether/LAUNCHER.BIN", b"launcher")
        self.put(self.aether, "aether/ONLINE.IDX", b"idx")
        self.disc = os.path.join(self.t, "SBWH4P")
        self.put(self.disc, "SBWH4P.cue", b"cue")
        self.put(self.disc, "SBWH4P SWITCHBOARD (Track 01).bin", TRACK1)
        self.put(self.disc, "Winter Heat (USA) (Track 02).bin", b"music")
        self.put(self.disc, "out.desc", b"desc")
        self.spec = {"switchboard_pin": "abc1234", "aether_pin": "def5678",
                     "discs": {"SBWH4P": {"match_id": "7DCCCA07", "track01_md5": md5(TRACK1)}}}
        self.out = os.path.join(self.t, "sbtest-card.zip")

    def put(self, root, rel, b):
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b)

    def build(self):
        spec = os.path.join(self.t, "kit.json")
        with open(spec, "w") as f:
            json.dump(self.spec, f)
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = mkkit.main([self.out, "--spec", spec, "--aether", self.aether, "--disc", self.disc])
        self.log = buf.getvalue()
        return rc

    def manifest(self):
        with zipfile.ZipFile(self.out) as z:
            return json.loads(z.read("sbtest-card/MANIFEST.json"))

    def test_the_zip_holds_the_tool_the_readme_and_every_file_with_its_md5(self):
        self.assertEqual(self.build(), 0, self.log)
        with zipfile.ZipFile(self.out) as z:
            names = set(z.namelist())
            m = json.loads(z.read("sbtest-card/MANIFEST.json"))
            for rel, f in m["files"].items():
                self.assertEqual(md5(z.read("sbtest-card/payload/" + rel)), f["md5"], rel)
        self.assertIn("sbtest-card/cardkit.py", names)
        self.assertIn("sbtest-card/README.txt", names)
        self.assertEqual(set(m["files"]), {"autoboot.iso", "aether/LAUNCHER.BIN", "aether/ONLINE.IDX",
                                           "aether/DEBUG.INI", "aether/SETTINGS.INI",
                                           "AetherOnlineGames/SBWH4P/SBWH4P.cue",
                                           "AetherOnlineGames/SBWH4P/SBWH4P SWITCHBOARD (Track 01).bin",
                                           "AetherOnlineGames/SBWH4P/Winter Heat (USA) (Track 02).bin",
                                           "AetherOnlineGames/SBWH4P/out.desc"})
        self.assertEqual(m["pins"], {"switchboard": "abc1234", "aether": "def5678"})
        self.assertEqual(m["discs"]["SBWH4P"]["match_id"], "7DCCCA07")

    def test_music_saves_and_aethers_own_state_files_stay_out_of_the_zip(self):
        for rel in ("aether/MUSIC/BGM.MUS", "aether/SAVES/X/A.BUP", "aether/SETTINGS.INI", "aether/LIBRARY.IDX",
                    "aether/trip/AETHER.TRP", "aether/LIBRARY.IDX.NEW"):
            self.put(self.aether, rel, b"x")
        self.assertEqual(self.build(), 0, self.log)
        files = self.manifest()["files"]
        self.assertFalse([r for r in files if "MUSIC" in r or "SAVES" in r or "trip/" in r], sorted(files))
        self.assertEqual(files["aether/SETTINGS.INI"]["md5"], md5(mkkit.SETTINGS))    # the kit's, not the build's
        self.assertNotIn("aether/LIBRARY.IDX", files)
        self.assertNotIn("aether/LIBRARY.IDX.NEW", files)
        self.assertIn("aether/LAUNCHER.BIN", files)

    def test_the_test_card_runs_with_per_game_saves_off(self):
        self.put(self.aether, "aether/SETTINGS.INI", b"saves=on\n")         # a build's own settings never ship
        self.assertEqual(self.build(), 0, self.log)
        with zipfile.ZipFile(self.out) as z:
            ini = z.read("sbtest-card/payload/aether/SETTINGS.INI").decode().splitlines()
        self.assertIn("saves=off", ini)
        self.assertIn("saves_first=share", ini)       # explicit: without it Aether reads saves as on (settings.c:162)

    def test_a_disc_whose_track_01_is_not_the_pinned_one_is_refused(self):
        self.put(self.disc, "SBWH4P SWITCHBOARD (Track 01).bin", b"another build")
        self.assertEqual(self.build(), 1)
        self.assertIn("Track 01", self.log)
        self.assertFalse(os.path.exists(self.out))

    def test_a_disc_kit_json_does_not_list_is_refused(self):
        self.spec["discs"] = {"SBBOMBP": {"match_id": "20EB4DDD", "track01_md5": "0" * 32}}
        self.assertEqual(self.build(), 1)
        self.assertIn("SBWH4P", self.log)

    def test_an_aether_build_with_a_menu_bin_is_refused(self):
        self.put(self.aether, "menu.bin", b"menu")
        self.assertEqual(self.build(), 1)
        self.assertIn("menu.bin", self.log)

    def test_placeholders_travel_into_the_zip_and_cardkit_refuses_it(self):
        self.spec["discs"]["SBWH4P"] = {"match_id": "PLACEHOLDER", "track01_md5": "PLACEHOLDER"}
        self.assertEqual(self.build(), 0, self.log)
        self.assertIn("PLACEHOLDER", self.log)
        kit = os.path.join(self.t, "unzipped")
        with zipfile.ZipFile(self.out) as z:
            z.extractall(kit)
        card = os.path.join(self.t, "card")
        os.makedirs(card)
        with mock.patch.object(cardkit, "is_volume_root", lambda c: True), redirect_stdout(io.StringIO()):
            self.assertEqual(cardkit.install(card, os.path.join(kit, "sbtest-card"), ask=lambda p: "X"), 4)

    def test_a_built_kit_installs_with_cardkit(self):
        self.assertEqual(self.build(), 0, self.log)
        kit = os.path.join(self.t, "unzipped")
        with zipfile.ZipFile(self.out) as z:
            z.extractall(kit)
        card = os.path.join(self.t, "card")
        os.makedirs(card)
        with mock.patch.object(cardkit, "is_volume_root", lambda c: True), \
                mock.patch.object(cardkit, "card_label", lambda c: "SAT"), redirect_stdout(io.StringIO()):
            self.assertEqual(cardkit.install(card, os.path.join(kit, "sbtest-card"), ask=lambda p: "SAT"), 0)
            self.assertEqual(cardkit.verify(card), 0)

    def test_the_committed_kit_json_names_the_two_probe_discs(self):
        with open(os.path.join(os.path.dirname(HERE), "kit.json")) as f:
            spec = json.load(f)
        self.assertEqual(set(spec["discs"]), {"SBWH4P", "SBBOMBP"})


if __name__ == "__main__":
    unittest.main()
