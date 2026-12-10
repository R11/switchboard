#!/usr/bin/env python3
"""testkit/cardkit.py: puts the test kit on a Satiator SD card and takes it off again. A temporary folder stands in
for the card (its label and "is this a card" checks are replaced). What must hold: the card's label is confirmed
before anything changes; every payload file matches the manifest or nothing changes; nothing of the tester's is
deleted (replaced files are renamed beside them); menu.bin is never touched; restore gives back the card as it was,
except the kit's own folder sbtest/, and deletes only the kit's own unchanged files.
python3 -m unittest -v test_cardkit"""

import hashlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import cardkit  # noqa: E402

PAYLOAD = {
    "autoboot.iso": b"AETHER ISO",
    "aether/LAUNCHER.BIN": b"launcher",
    "aether/ONLINE.IDX": b"two discs",
    "aether/DEBUG.INI": b"",
    "AetherOnlineGames/SBWH4P/SBWH4P.cue": b"cue",
    "AetherOnlineGames/SBWH4P/SBWH4P SWITCHBOARD (Track 01).bin": b"track 1" * 100,
    "AetherOnlineGames/SBWH4P/Winter Heat (USA) (Track 02).bin": b"music",
    "AetherOnlineGames/SBWH4P/out.desc": b"desc",
}
LABEL = "SATIATOR"


def md5(b):
    return hashlib.md5(b).hexdigest()


def snapshot(root):
    """path -> (sha256, mtime) for every file, except the kit's own sbtest/ folder."""
    out = {}
    for d, dirs, files in os.walk(root):
        if os.path.relpath(d, root) == ".":
            dirs[:] = [x for x in dirs if x != "sbtest"]
        for f in files:
            p = os.path.join(d, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, root).replace(os.sep, "/")] = hashlib.sha256(fh.read()).hexdigest()
    return out


def dirs(root):
    return sorted(os.path.relpath(d, root).replace(os.sep, "/") for d, _, _ in os.walk(root)
                  if not os.path.relpath(d, root).replace(os.sep, "/").startswith("sbtest"))


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.kit, self.card = os.path.join(self.t, "kit"), os.path.join(self.t, "card")
        os.makedirs(self.card)
        files = {}
        for p, b in PAYLOAD.items():
            self.put(os.path.join(self.kit, "payload", p), b)
            files[p] = {"md5": md5(b), "size": len(b)}
        self.manifest = {"format": 1, "pins": {"switchboard": "abc1234", "aether": "def5678"}, "files": files,
                         "discs": {"SBWH4P": {"match_id": "1234ABCD"}}}
        self.write_manifest()
        self.put(os.path.join(self.card, "menu.bin"), b"satiator menu")
        for name, value in (("card_label", lambda card: LABEL), ("is_volume_root", lambda card: True),
                            ("free_bytes", lambda card: 1 << 40)):
            p = mock.patch.object(cardkit, name, value)
            p.start()
            self.addCleanup(p.stop)

    def put(self, p, b):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b)

    def read(self, rel):
        with open(os.path.join(self.card, rel), "rb") as f:
            return f.read()

    def write_manifest(self):
        with open(os.path.join(self.kit, "MANIFEST.json"), "w") as f:
            json.dump(self.manifest, f)

    def install(self, answer=LABEL, **kw):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            rc = cardkit.install(self.card, self.kit, ask=lambda prompt: answer, **kw)
        self.out = out.getvalue()
        return rc

    def restore(self):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            rc = cardkit.restore(self.card)
        self.out = out.getvalue()
        return rc

    def journal(self):
        with open(os.path.join(self.card, "sbtest", "JOURNAL.json")) as f:
            return json.load(f)


class Install(Base):
    def test_an_empty_card_gets_every_payload_file(self):
        self.assertEqual(self.install(), 0, self.out)
        for p, b in PAYLOAD.items():
            self.assertEqual(self.read(p), b, p)
        self.assertEqual(self.journal()["state"], "installed")
        self.assertIn("restore", self.out)
        self.assertIn("this can take a while", self.out)       # the card-wide scan never looks like a hang

    def test_files_it_replaces_are_kept_beside_them_by_rename(self):
        self.put(os.path.join(self.card, "autoboot.iso"), b"RINGS")
        self.put(os.path.join(self.card, "aether", "LAUNCHER.BIN"), b"old aether")
        self.assertEqual(self.install(stamp="20261210-120000"), 0, self.out)
        self.assertEqual(self.read("autoboot.iso.sbtest-bak-20261210-120000"), b"RINGS")
        self.assertEqual(self.read("aether/LAUNCHER.BIN.sbtest-bak-20261210-120000"), b"old aether")
        self.assertEqual(self.read("autoboot.iso"), PAYLOAD["autoboot.iso"])

    def test_menu_bin_is_never_touched(self):
        p = os.path.join(self.card, "menu.bin")
        os.utime(p, (1000000000, 1000000000))
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(self.read("menu.bin"), b"satiator menu")
        self.assertEqual(os.stat(p).st_mtime, 1000000000)

    def test_a_manifest_that_names_menu_bin_is_refused(self):
        self.put(os.path.join(self.kit, "payload", "menu.bin"), b"x")
        self.manifest["files"]["menu.bin"] = {"md5": md5(b"x"), "size": 1}
        self.write_manifest()
        before = snapshot(self.card)
        self.assertEqual(self.install(), 4)
        self.assertEqual(snapshot(self.card), before)

    def test_the_wrong_label_changes_nothing(self):
        before = snapshot(self.card)
        self.assertEqual(self.install(answer="OTHER"), 3)
        self.assertEqual(snapshot(self.card), before)
        self.assertFalse(os.path.exists(os.path.join(self.card, "sbtest")))

    def test_a_payload_file_one_byte_off_changes_nothing(self):
        for rel in ("autoboot.iso", "AetherOnlineGames/SBWH4P/Winter Heat (USA) (Track 02).bin"):
            with self.subTest(rel=rel):
                p = os.path.join(self.kit, "payload", rel)
                with open(p, "rb") as f:
                    good = f.read()
                self.put(p, good[:-1] + bytes([good[-1] ^ 1]))
                before = snapshot(self.card)
                self.assertEqual(self.install(), 4)
                self.assertIn(rel, self.out)
                self.assertEqual(snapshot(self.card), before)
                self.put(p, good)

    def test_a_kit_with_placeholders_is_refused(self):
        self.manifest["discs"]["SBWH4P"]["match_id"] = "PLACEHOLDER"
        self.write_manifest()
        self.assertEqual(self.install(), 4)
        self.assertIn("PLACEHOLDER", self.out)

    def test_not_enough_space_changes_nothing(self):
        before = snapshot(self.card)
        with mock.patch.object(cardkit, "free_bytes", lambda card: 10):
            self.assertEqual(self.install(), 5)
        self.assertEqual(snapshot(self.card), before)

    def test_installing_twice_is_refused(self):
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.install(), 2)
        self.assertIn("restore", self.out)

    def test_a_folder_that_is_not_a_card_is_refused(self):
        with mock.patch.object(cardkit, "is_volume_root", lambda card: False):
            self.assertEqual(self.install(), 2)
        self.assertFalse(os.path.exists(os.path.join(self.card, "sbtest")))

    def test_a_rename_that_fails_mid_way_puts_the_card_back(self):
        self.put(os.path.join(self.card, "autoboot.iso"), b"RINGS")
        before, before_dirs = snapshot(self.card), dirs(self.card)
        real, n = cardkit._rename, [0]

        def flaky(a, b):
            n[0] += 1
            if n[0] == 4:
                raise OSError("card pulled")
            return real(a, b)
        with mock.patch.object(cardkit, "_rename", flaky):
            self.assertEqual(self.install(), 1)
        self.assertEqual(snapshot(self.card), before)
        self.assertEqual(dirs(self.card), before_dirs)

    def test_install_and_restore_delete_nothing(self):
        self.put(os.path.join(self.card, "autoboot.iso"), b"RINGS")
        before = snapshot(self.card)

        def no(*a, **k):
            raise AssertionError("deleted %r" % (a,))
        with mock.patch.object(os, "remove", no), mock.patch.object(os, "unlink", no), \
                mock.patch.object(os, "rmdir", no), mock.patch.object(shutil, "rmtree", no):
            self.assertEqual(self.install(), 0, self.out)
            self.put(os.path.join(self.card, "AetherOnlineGames", "SBWH4P", "out.desc"), b"rewritten by a launch")
            self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)


class Restore(Base):
    def test_install_then_restore_gives_the_card_back(self):
        self.put(os.path.join(self.card, "autoboot.iso"), b"RINGS")
        self.put(os.path.join(self.card, "aether", "SETTINGS.INI"), b"music=on\n")
        self.put(os.path.join(self.card, "Games", "Panzer", "game.cue"), b"cue")
        before, before_dirs = snapshot(self.card), dirs(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)
        self.assertEqual(dirs(self.card), before_dirs)
        self.assertEqual(self.journal()["state"], "restored")

    def test_what_aether_rewrote_during_the_test_is_put_back(self):
        self.put(os.path.join(self.card, "aether", "SETTINGS.INI"), b"music=on\n")
        self.put(os.path.join(self.card, "aether", "LIBRARY.IDX"), b"index v1")
        before = snapshot(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.put(os.path.join(self.card, "aether", "SETTINGS.INI"), b"music=off\n")
        self.put(os.path.join(self.card, "aether", "LIBRARY.IDX"), b"index v2, with the test discs")
        self.put(os.path.join(self.card, "aether", "ONLINE.INI"), b"ret=1")
        self.put(os.path.join(self.card, "aether", "LIBRARY.IDX.NEW"), b"cut write")
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)

    def test_a_card_without_aether_before_loses_the_whole_folder_but_keeps_its_saves_aside(self):
        before = snapshot(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.put(os.path.join(self.card, "aether", "SAVES", "WH", "G00001", "WINTER.BUP"), b"save")
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)
        self.assertFalse(os.path.exists(os.path.join(self.card, "aether")))
        kept = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(self.card, "sbtest")) for f in fs
                if f == "WINTER.BUP"]
        self.assertEqual(len(kept), 1)
        self.assertIn("SAVES", self.out)

    def test_saves_made_on_an_aether_card_stay_and_are_listed(self):
        self.put(os.path.join(self.card, "aether", "SETTINGS.INI"), b"x")
        self.assertEqual(self.install(), 0, self.out)
        self.put(os.path.join(self.card, "aether", "SAVES", "WH", "WINTER.BUP"), b"save")
        self.put(os.path.join(self.card, "Games", "Panzer", "out.desc"), b"desc")
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(self.read("aether/SAVES/WH/WINTER.BUP"), b"save")
        self.assertIn("WINTER.BUP", self.out)
        self.assertIn("out.desc", self.out)

    def test_restore_moves_the_kit_files_and_folders_into_sbtest(self):
        self.assertEqual(self.install(), 0, self.out)
        self.put(os.path.join(self.card, "AetherOnlineGames", "SBWH4P", "mine.txt"), b"the tester's")
        self.assertEqual(self.restore(), 0, self.out)
        self.assertFalse(os.path.exists(os.path.join(self.card, "AetherOnlineGames")))
        aside = [f for d, _, fs in os.walk(os.path.join(self.card, "sbtest")) for f in fs]
        for f in ("SBWH4P.cue", "out.desc", "mine.txt", "DEBUG.INI", "LAUNCHER.BIN"):
            self.assertIn(f, aside)

    def test_a_tester_folder_of_the_same_name_comes_back_intact(self):
        self.put(os.path.join(self.card, "AetherOnlineGames", "SBWH4P", "SBWH4P.cue"), b"their own cue")
        self.put(os.path.join(self.card, "AetherOnlineGames", "SBWH4P", "notes.txt"), b"notes")
        before = snapshot(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)

    def test_restore_twice_is_harmless_and_restore_without_install_says_so(self):
        self.assertEqual(self.restore(), 2)
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(self.restore(), 0, self.out)

    def test_an_install_cut_part_way_is_undone_by_restore(self):
        self.put(os.path.join(self.card, "autoboot.iso"), b"RINGS")
        before = snapshot(self.card)
        real, n = cardkit._rename, [0]

        def cut(a, b):
            n[0] += 1
            if n[0] == 5:
                raise KeyboardInterrupt        # the tester pulls the card or closes the window
            return real(a, b)
        with mock.patch.object(cardkit, "_rename", cut):
            with self.assertRaises(KeyboardInterrupt):
                self.install()
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)


class Interrupted(Base):
    """Restore must resolve every way an install or a restore can stop part-way, and a second restore must never act
    on what the first one already put back."""

    def setUp(self):
        super().setUp()
        self.mine()
        self.before, self.before_dirs = snapshot(self.card), dirs(self.card)

    def mine(self):
        self.put(os.path.join(self.card, "autoboot.iso"), b"RINGS")                 # backed up, then replaced
        self.put(os.path.join(self.card, "aether", "LAUNCHER.BIN"), b"launcher")    # the tester's: the kit's bytes

    def fresh(self, src=None):
        # a new folder each time: on Windows a folder just removed can still be "delete pending" and refuse reuse
        self.card = tempfile.mkdtemp(dir=self.t)
        os.rmdir(self.card)
        if src:
            shutil.copytree(src, self.card)
            return
        os.makedirs(self.card)
        self.put(os.path.join(self.card, "menu.bin"), b"satiator menu")
        self.mine()

    def count(self, fn):
        n, real = [0], cardkit._rename

        def counting(a, b):
            n[0] += 1
            return real(a, b)
        with mock.patch.object(cardkit, "_rename", counting):
            self.assertEqual(fn(), 0, self.out)
        return n[0]

    def cut_at(self, k, after):
        real, i = cardkit._rename, [0]

        def cut(a, b):
            i[0] += 1
            if after:
                real(a, b)
            if i[0] == k:
                raise KeyboardInterrupt                  # power lost, card pulled, window closed
            if not after:
                real(a, b)
        return mock.patch.object(cardkit, "_rename", cut)

    def assertBack(self, what):
        self.assertEqual(snapshot(self.card), self.before, what)
        self.assertEqual(dirs(self.card), self.before_dirs, what)

    def test_a_second_restore_after_an_incomplete_one_leaves_the_card_as_before(self):
        self.assertEqual(self.install(), 0, self.out)
        real = cardkit._rename

        def busy(a, b):
            if "DEBUG.INI" in a or "DEBUG.INI" in b:
                raise OSError("busy")
            return real(a, b)
        with mock.patch.object(cardkit, "_rename", busy):
            self.assertEqual(self.restore(), 1)
        self.assertEqual(self.read("autoboot.iso"), b"RINGS")
        self.assertEqual(self.restore(), 0, self.out)
        self.assertBack("second restore")
        self.assertEqual(self.restore(), 0, self.out)
        self.assertBack("third restore")

    def test_a_kit_file_that_cannot_move_once_never_costs_the_tester_the_original(self):
        # the review's repro D: place's undo fails once, backup's undo then succeeds; the rerun must leave the original
        for rel in ("autoboot.iso", "aether/LAUNCHER.BIN"):           # different bytes / the kit's own bytes
            with self.subTest(rel=rel):
                self.fresh()
                self.assertEqual(self.install(), 0, self.out)
                real, n = cardkit._aside, [0]

                def once(card, j, r, removed):
                    if r == rel and n[0] == 0:
                        n[0] += 1
                        raise OSError("busy once")
                    return real(card, j, r, removed)
                with mock.patch.object(cardkit, "_aside", once):
                    self.restore()
                self.assertEqual(self.restore(), 0, self.out)
                self.assertBack("place undo failed once on " + rel)

    def test_an_install_cut_before_or_after_any_rename_is_undone(self):
        n = self.count(self.install)
        self.assertGreaterEqual(n, len(PAYLOAD) + 2)
        for after in (False, True):
            for k in range(1, n + 1):
                with self.subTest(after=after, rename=k):
                    self.fresh()
                    with self.cut_at(k, after):
                        with self.assertRaises(KeyboardInterrupt):
                            self.install()
                    self.assertEqual(self.restore(), 0, self.out)
                    self.assertBack("install cut %s rename %d" % ("after" if after else "before", k))

    def test_a_restore_cut_before_or_after_any_rename_finishes_on_the_next_run(self):
        self.assertEqual(self.install(), 0, self.out)
        installed = os.path.join(self.t, "installed")
        shutil.copytree(self.card, installed)
        n = self.count(self.restore)
        for after in (False, True):
            for k in range(1, n + 1):
                with self.subTest(after=after, rename=k):
                    self.fresh(installed)
                    with self.cut_at(k, after):
                        with self.assertRaises(KeyboardInterrupt):
                            self.restore()
                    self.assertEqual(self.restore(), 0, self.out)
                    self.assertBack("restore cut %s rename %d" % ("after" if after else "before", k))


class Settings(Base):
    """The user's decision: the test card runs with per-game saves off, and the tester's own settings come back."""

    def setUp(self):
        super().setUp()
        b = b"saves=off\nsaves_first=share\n"
        self.put(os.path.join(self.kit, "payload", "aether", "SETTINGS.INI"), b)
        self.manifest["files"]["aether/SETTINGS.INI"] = {"md5": md5(b), "size": len(b)}
        self.write_manifest()

    def test_the_test_card_has_saves_off_and_restore_gives_back_the_testers_settings(self):
        self.put(os.path.join(self.card, "aether", "SETTINGS.INI"), b"music=on\nsaves=on\n")
        before = snapshot(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.assertIn(b"saves=off", self.read("aether/SETTINGS.INI"))
        self.put(os.path.join(self.card, "aether", "SETTINGS.INI"), b"saves=off\nsaves_first=share\nmusic=off\n")
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(self.read("aether/SETTINGS.INI"), b"music=on\nsaves=on\n")
        self.assertEqual(snapshot(self.card), before)

    def test_a_card_without_settings_gets_none_back(self):
        before = snapshot(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)


class OnlineIni(Base):
    """A friend's card goes online through Aether's own "Go online at start"; the tester's own Online settings come
    back at restore, like SETTINGS.INI."""

    def setUp(self):
        super().setUp()
        b = b"at_start=1\npop_all=0\n"
        self.put(os.path.join(self.kit, "payload", "aether", "ONLINE.INI"), b)
        self.manifest["files"]["aether/ONLINE.INI"] = {"md5": md5(b), "size": len(b)}
        del self.manifest["files"]["aether/DEBUG.INI"]
        os.remove(os.path.join(self.kit, "payload", "aether", "DEBUG.INI"))
        self.write_manifest()

    def test_the_testers_online_settings_come_back(self):
        self.put(os.path.join(self.card, "aether", "ONLINE.INI"), b"at_start=0\npop_all=1\n")
        before = snapshot(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.read("aether/ONLINE.INI"), b"at_start=1\npop_all=0\n")
        self.assertFalse(os.path.exists(os.path.join(self.card, "aether", "DEBUG.INI")))
        self.put(os.path.join(self.card, "aether", "ONLINE.INI"), b"at_start=1\npop_all=0\nret=1\n")  # a room's game
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(self.read("aether/ONLINE.INI"), b"at_start=0\npop_all=1\n")
        self.assertEqual(snapshot(self.card), before)


class Index(Base):
    """A tester's card gets LIBRARY.IDX and a v2 GAMES.DB built for it on the PC (the menu cannot scan a big card:
    Saturn 2's FATAL "card too big to scan"), journalled and restorable like every kit file."""

    BUILT = {"aether/LIBRARY.IDX": b"OMSATLIB built for this card", "aether/GAMES.DB": b"OMSATGDB v2 for this card"}

    def setUp(self):
        super().setUp()
        self.manifest["index"] = {"tools": "tools", "gamesdb": "tools/GAMES.DB"}
        self.write_manifest()
        self.calls = []

        def fake(card, kit, man):
            self.calls.append(os.path.isdir(os.path.join(card, "AetherOnlineGames", "SBWH4P")))
            return dict(self.BUILT)
        p = mock.patch.object(cardkit, "build_index", fake)
        p.start()
        self.addCleanup(p.stop)

    def test_the_card_gets_an_index_built_after_the_kit_is_on_it(self):
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.calls, [True])             # built over the card as it will boot: the discs included
        for rel, b in self.BUILT.items():
            self.assertEqual(self.read(rel), b)
        self.assertEqual(cardkit.verify(self.card), 0)

    def test_the_testers_own_index_and_db_come_back(self):
        self.put(os.path.join(self.card, "aether", "LIBRARY.IDX"), b"theirs")
        self.put(os.path.join(self.card, "aether", "GAMES.DB"), b"their db")
        before = snapshot(self.card)
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.restore(), 0, self.out)
        self.assertEqual(snapshot(self.card), before)

    def test_a_build_that_fails_leaves_the_card_as_it_was(self):
        self.put(os.path.join(self.card, "autoboot.iso"), b"RINGS")
        before, before_dirs = snapshot(self.card), dirs(self.card)

        def broken(card, kit, man):
            raise ValueError("scan failed")
        with mock.patch.object(cardkit, "build_index", broken):
            self.assertEqual(self.install(), 1)
        self.assertIn("scan failed", self.out)
        self.assertEqual(snapshot(self.card), before)
        self.assertEqual(dirs(self.card), before_dirs)

    def test_a_kit_without_the_builder_builds_nothing(self):
        del self.manifest["index"]
        self.write_manifest()
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(self.calls, [])

    def fresh_card(self):
        self.card = tempfile.mkdtemp(dir=self.t)
        self.put(os.path.join(self.card, "menu.bin"), b"satiator menu")
        self.put(os.path.join(self.card, "aether", "LIBRARY.IDX"), b"theirs")

    def test_an_install_cut_after_any_rename_including_the_index_is_undone(self):
        self.fresh_card()
        before = snapshot(self.card)
        n, real = [0], cardkit._rename

        def count(a, b):
            n[0] += 1
            return real(a, b)
        with mock.patch.object(cardkit, "_rename", count):
            self.assertEqual(self.install(), 0, self.out)
        self.assertGreaterEqual(n[0], len(PAYLOAD) + 3)       # the payload, plus the index's own renames
        for k in range(1, n[0] + 1):
            with self.subTest(after_rename=k):
                self.fresh_card()
                i = [0]

                def cut(a, b):
                    real(a, b)
                    i[0] += 1
                    if i[0] == k:
                        raise KeyboardInterrupt
                with mock.patch.object(cardkit, "_rename", cut):
                    with self.assertRaises(KeyboardInterrupt):
                        self.install()
                self.assertEqual(self.restore(), 0, self.out)
                self.assertEqual(snapshot(self.card), before, "cut after rename %d" % k)


@unittest.skipUnless(os.environ.get("OMSAT_TOOLS") and os.environ.get("OMSAT_GAMESDB"),
                     "OMSAT_TOOLS (an Aether tools folder) and OMSAT_GAMESDB (a v2 GAMES.DB) run the real index build")
class RealIndex(unittest.TestCase):
    def test_the_real_builder_makes_a_v2_db_and_a_library_for_a_card(self):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        kit, card = os.path.join(t, "kit"), os.path.join(t, "card")
        shutil.copytree(os.path.join(os.environ["OMSAT_TOOLS"], "omsat"), os.path.join(kit, "tools", "omsat"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(os.path.join(os.environ["OMSAT_TOOLS"], "data", "compat"),
                        os.path.join(kit, "tools", "data", "compat"))
        shutil.copy(os.environ["OMSAT_GAMESDB"], os.path.join(kit, "tools", "GAMES.DB"))
        os.makedirs(os.path.join(card, "Games", "Empty"))
        built = cardkit.build_index(card, kit, {"index": {"tools": "tools", "gamesdb": "tools/GAMES.DB"}})
        self.assertEqual(built["aether/LIBRARY.IDX"][:8], b"OMSATLIB")
        self.assertEqual(built["aether/GAMES.DB"][:8], b"OMSATGDB")
        self.assertEqual(struct.unpack(">H", built["aether/GAMES.DB"][8:10])[0], 2)


class Verify(Base):
    def test_verify_says_whether_the_kit_is_intact(self):
        self.assertEqual(cardkit.verify(self.card), 2)
        self.assertEqual(self.install(), 0, self.out)
        self.assertEqual(cardkit.verify(self.card), 0)
        self.put(os.path.join(self.card, "aether", "LAUNCHER.BIN"), b"changed")
        self.assertEqual(cardkit.verify(self.card), 1)


class Paths(unittest.TestCase):
    def test_a_windows_drive_letter_alone_means_its_root(self):
        self.assertEqual(cardkit.card_root("E:", nt=True), "E:\\")
        self.assertEqual(cardkit.card_root("e:\\", nt=True), "E:\\")
        self.assertEqual(cardkit.card_root("/Volumes/SATIATOR/", nt=False), "/Volumes/SATIATOR")

    def test_only_a_card_top_folder_counts(self):
        self.assertTrue(cardkit.root_shape("E:\\", nt=True, system_drive="C:"))
        self.assertFalse(cardkit.root_shape("C:\\", nt=True, system_drive="C:"))
        self.assertFalse(cardkit.root_shape("E:\\games", nt=True, system_drive="C:"))
        self.assertTrue(cardkit.root_shape("/Volumes/SATIATOR", nt=False))
        self.assertFalse(cardkit.root_shape("/Volumes/SATIATOR/aether", nt=False))
        self.assertFalse(cardkit.root_shape("/Users/me", nt=False))
        self.assertFalse(cardkit.root_shape("E:", nt=True, system_drive="C:"))
        self.assertEqual(cardkit.card_root("E:\\aether\\..", nt=True), "E:\\")


if __name__ == "__main__":
    unittest.main()
