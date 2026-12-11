#!/usr/bin/env python3
"""testkit/mkkit.py builds sbtest-card.zip from an Aether build and the pinned discs, checked against testkit/kit.json."""

import hashlib
import io
import json
import os
import shutil
import struct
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


def gdb(version):
    """A GAMES.DB header: OMSATGDB, then the format version (big-endian u16)."""
    return b"OMSATGDB" + struct.pack(">H", version) + bytes(54)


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

    def build(self, *extra, discs=None):
        spec = os.path.join(self.t, "kit.json")
        with open(spec, "w") as f:
            json.dump(self.spec, f)
        buf = io.StringIO()
        args = [self.out, "--spec", spec, "--aether", self.aether]
        for d in (discs or [self.disc]):
            args += ["--disc", d]
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = mkkit.main(args + list(extra))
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
                                           "aether/ONLINE.INI", "aether/SETTINGS.INI",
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

    def test_a_friends_card_goes_online_by_aethers_own_setting_without_debug_ini(self):
        self.put(self.aether, "aether/ONLINE.INI", b"at_start=0\npop_all=1\n")   # a build's own never ships
        self.assertEqual(self.build(), 0, self.log)
        with zipfile.ZipFile(self.out) as z:
            names = z.namelist()
            ini = z.read("sbtest-card/payload/aether/ONLINE.INI")
        self.assertNotIn("sbtest-card/payload/aether/DEBUG.INI", names)
        self.assertEqual(ini, b"at_start=1\npop_all=0\n")      # "Go online at start" (onnet.c prefs_save layout)
        self.assertFalse(self.manifest().get("debug"))

    def test_our_own_consoles_kit_adds_debug_ini_for_the_remote_pad(self):
        self.assertEqual(self.build("--debug"), 0, self.log)
        files = self.manifest()["files"]
        self.assertIn("aether/DEBUG.INI", files)
        self.assertIn("aether/ONLINE.INI", files)
        self.assertTrue(self.manifest()["debug"])

    def test_a_v1_games_db_never_goes_into_the_zip(self):
        self.put(self.aether, "aether/GAMES.DB", gdb(1))
        self.assertEqual(self.build(), 1)
        self.assertIn("version 1", self.log)
        self.assertFalse(os.path.exists(self.out))

    def tools(self):
        t = os.path.join(self.t, "tools")
        self.put(t, "omsat/__init__.py", b"")
        self.put(t, "omsat/cardscan.py", b"# scan")
        self.put(t, "omsat/__pycache__/cardscan.cpython-310.pyc", b"x")
        for n in ("loader_compat.json", "controller_compat.json", "save_tools.json"):
            self.put(t, "data/compat/" + n, b"{}")
        self.put(self.t, "src/GAMES.DB", gdb(2))
        return t

    def test_the_index_builder_rides_in_the_zip(self):
        t = self.tools()
        self.assertEqual(self.build("--omsat", t, "--index-gamesdb", os.path.join(self.t, "src", "GAMES.DB")), 0,
                         self.log)
        with zipfile.ZipFile(self.out) as z:
            names = set(z.namelist())
            self.assertEqual(z.read("sbtest-card/tools/GAMES.DB"), gdb(2))
        for n in ("tools/omsat/__init__.py", "tools/omsat/cardscan.py", "tools/data/compat/loader_compat.json"):
            self.assertIn("sbtest-card/" + n, names)
        self.assertFalse([n for n in names if "__pycache__" in n])
        self.assertEqual(self.manifest()["index"], {"tools": "tools", "gamesdb": "tools/GAMES.DB"})
        self.assertNotIn("aether/GAMES.DB", self.manifest()["files"])

    def test_a_v1_index_source_is_refused(self):
        t = self.tools()
        self.put(self.t, "src/GAMES.DB", gdb(1))
        self.assertEqual(self.build("--omsat", t, "--index-gamesdb", os.path.join(self.t, "src", "GAMES.DB")), 1)
        self.assertIn("version 1", self.log)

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

    def test_the_committed_kit_json_names_the_probe_discs_and_has_no_placeholders(self):
        with open(os.path.join(os.path.dirname(HERE), "kit.json")) as f:
            spec = json.load(f)
        self.assertTrue({"SBWH4P", "SBBOMBP"} <= set(spec["discs"]))
        self.assertNotIn("PLACEHOLDER", json.dumps(spec))
        self.assertEqual((spec["discs"]["SBWH4P"]["match_id"], spec["discs"]["SBBOMBP"]["match_id"]),
                         ("286AC700", "2E52ADD3"))

    def test_the_kits_retail_online_discs_are_the_ones_games_json_publishes(self):
        """Each retail-made online disc in the kit (by match id) is the FRONT=aether disc games.json lists now."""
        root = os.path.dirname(os.path.dirname(HERE))
        with open(os.path.join(os.path.dirname(HERE), "kit.json")) as f:
            spec = json.load(f)
        with open(os.path.join(root, "games.json")) as f:
            pub = {d["match_id"]: d for d in json.load(f)["discs"] if d.get("match_id")}
        for name, d in spec["discs"].items():
            if d["match_id"] in pub and d["match_id"] not in ("4C4E4B54",):
                self.assertEqual(d["track01_md5"], pub[d["match_id"]].get("track01_md5_aether"), name)

    def test_a_single_file_discs_bin_is_its_track_01(self):
        link = os.path.join(self.t, "SBLINK")
        self.put(link, "SBLINK.cue", b"cue")
        self.put(link, "SBLINK.bin", b"link test")
        self.spec["discs"]["SBLINK"] = {"match_id": "4C4E4B54", "track01_md5": md5(b"link test")}
        self.assertEqual(self.build(discs=[self.disc, link]), 0, self.log)
        self.assertIn("AetherOnlineGames/SBLINK/SBLINK.bin", self.manifest()["files"])
        self.spec["discs"]["SBLINK"]["track01_md5"] = md5(b"another")
        self.assertEqual(self.build(discs=[self.disc, link]), 1)

    def test_a_disc_folder_can_be_named_for_the_card(self):
        self.spec["discs"] = {"Winter Heat 4P (USA)": dict(self.spec["discs"]["SBWH4P"])}
        self.assertEqual(self.build(discs=[self.disc + "=Winter Heat 4P (USA)"]), 0, self.log)
        self.assertIn("AetherOnlineGames/Winter Heat 4P (USA)/SBWH4P.cue", self.manifest()["files"])

    def test_generic_aether_data_comes_from_a_data_folder(self):
        data = os.path.join(self.t, "data")
        for n in ("GAMES.DB", "VRTILES.BIN", "LOADBG.BIN", "TERMS.TXT", "BGM.MUS", "ART.PAK"):
            self.put(data, n, n.encode())
        self.assertEqual(self.build("--data", data), 0, self.log)
        files = self.manifest()["files"]
        for n in ("VRTILES.BIN", "LOADBG.BIN", "TERMS.TXT"):
            self.assertIn("aether/" + n, files)
        self.assertNotIn("aether/GAMES.DB", files)        # the card's own is built by cardkit (v2, for that card)
        self.assertNotIn("aether/BGM.MUS", files)          # 1 GB of music: never in a kit
        self.assertNotIn("aether/ART.PAK", files)          # a card's own covers: never in a kit

    def test_online_idx_lists_exactly_the_kits_discs(self):
        idx = os.path.join(self.t, "lines.txt")
        with open(idx, "wb") as f:
            f.write(b"286AC700 4 2 1 AetherOnlineGames/SBWH4P/\tWINTER HEAT 4P\n"
                    b"2E52ADD3 10 2 2 AetherOnlineGames/SBBOMBP/\tSATURN BOMBERMAN\n")
        self.assertEqual(self.build("--online-idx", idx), 0, self.log)
        with zipfile.ZipFile(self.out) as z:
            self.assertEqual(z.read("sbtest-card/payload/aether/ONLINE.IDX"),
                             b"286AC700 4 2 1 AetherOnlineGames/SBWH4P/\tWINTER HEAT 4P\n")

    def test_a_disc_without_an_online_idx_line_is_refused(self):
        idx = os.path.join(self.t, "lines.txt")
        with open(idx, "wb") as f:
            f.write(b"2E52ADD3 10 2 2 AetherOnlineGames/SBBOMBP/\tSATURN BOMBERMAN\n")
        self.assertEqual(self.build("--online-idx", idx), 1)
        self.assertIn("SBWH4P", self.log)

    def test_the_readme_names_the_room_and_the_pinned_script(self):
        self.spec.update(room="97", sbtest_url="https://example/sbtest.sh")
        self.assertEqual(self.build(), 0, self.log)
        with zipfile.ZipFile(self.out) as z:
            readme = z.read("sbtest-card/README.txt").decode()
        self.assertIn("room 97", readme)
        self.assertIn("sbtest.sh start 4 97", readme)
        self.assertIn("https://example/sbtest.sh", readme)
        self.assertNotIn("<ROOM>", readme)


if __name__ == "__main__":
    unittest.main()
