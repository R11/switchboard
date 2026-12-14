#!/usr/bin/env python3
"""Radiant Silvergun's session save in Beetle (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && RSG_CUE="Radiant Silvergun (Japan).cue" /usr/bin/python3 -m unittest -v test_hook
(skipped without RSG_CUE, the kit or the harness build)."""

import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
sys.path.insert(0, str(HERE.parent.parent))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402

CUE = os.environ.get("RSG_CUE")
ONLINE, RETAIL = b"RADIANT_ON", b"RADIANT_S_G"
COMMENT = bytes.fromhex("beb0ccdec3deb0c0")    # 0BIOS 0x06015C44, the game's own BupDir comment
IMAGE, SIZE = 0x06041940, 0x74C                 # the game's save image, filled by BACK_CHK's one Read
STATS = range(72, 88)                           # play time and its stamps: each console's own vblanks
DIFF, KEYS, LIVE_DIFF, LIVE_KEYS = 47, 53, 0x0601D530, 0x0603D5C0


def rsg_save(data, name=ONLINE, diff=None, keys=None):
    """A BupDir and data for the game's image data with option +47 and the 16 key config bytes +53 set."""
    d = bytearray(data)
    if diff is not None:
        d[DIFF] = diff
    if keys is not None:
        d[KEYS:KEYS + 16] = bytes(keys)
    head = name.ljust(12, b"\0") + COMMENT.ljust(11, b"\0") + struct.pack(">BIIHH", 0, 0, len(d), 0, 0)
    return head + bytes(d)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs RSG_CUE, the kit and HARNESS=1 ./build.sh")
class Save(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("rsg", CUE, tempfile.mkdtemp(prefix="rsg-plain-"))

    def boot(self, save, bup, own, out, runs=300):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("rsg", self.cue, "--seats", 2, "--runs", runs, "--idle", "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE),
                             "--peek", "%08X:1" % LIVE_DIFF, "--peek", "%08X:32" % LIVE_KEYS, out=out)

    @staticmethod
    def image(st):
        return bytes.fromhex(st["peek_%08x" % IMAGE])

    def fresh(self):
        """A host with no online save, holding a retail one the online disc must not read: every console builds the
        unlocked fresh save, and the host's console writes it as RADIANT_ON at boot."""
        if not hasattr(Save, "_fresh"):
            d = tempfile.mkdtemp(prefix="rsg-save-")
            retail = lsharness.bup_image([rsg_save(bytes(SIZE), RETAIL, diff=4)])
            st = self.boot(b"", retail, True, d)
            Save._fresh = st, Path(d, "bup-before.bin").read_bytes(), Path(d, "bup-after.bin").read_bytes()
        return Save._fresh

    def test_a_host_with_no_online_save_starts_unlocked(self):
        st, before, after = self.fresh()
        img = self.image(st)
        self.assertEqual(img[50], 0x1F)                                 # all five special options
        self.assertEqual(struct.unpack(">9i", img[88:124]), (14000000,) * 3 + (-1,) * 6)
        self.assertNotEqual(img[DIFF], 4)                               # not the retail file's
        wrote = lsharness.bup_file(after, ONLINE)
        self.assertIsNotNone(wrote)
        self.assertEqual([b for k, b in enumerate(wrote) if k not in STATS], [b for k, b in enumerate(img) if k not in STATS])
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(before, RETAIL))

    def test_every_console_plays_the_hosts_save_and_options(self):
        """The host's save (option +47 = 4, the key config reversed) against this console's own RADIANT_ON (0, stock
        keys): host or guest, the image and the live option and key table are the host's."""
        fresh = self.image(self.fresh()[0])
        host = rsg_save(fresh, diff=4, keys=range(15, -1, -1))
        mine = rsg_save(fresh, diff=0)
        seen = []
        for own in (True, False):
            st = self.boot(host, lsharness.bup_image([mine]), own, tempfile.mkdtemp(prefix="rsg-save-"))
            self.assertEqual(self.image(st)[DIFF], 4, own)
            self.assertEqual(self.image(st)[KEYS:KEYS + 16], bytes(range(15, -1, -1)), own)
            self.assertEqual(st["peek_%08x" % LIVE_DIFF], "04", own)
            seen.append(st["peek_%08x" % LIVE_KEYS])
        self.assertEqual(seen[0], seen[1])
        st = self.boot(mine, lsharness.bup_image([mine]), True, tempfile.mkdtemp(prefix="rsg-save-"))
        self.assertNotEqual(st["peek_%08x" % LIVE_KEYS], seen[0])       # the key table follows the save

    def test_a_guests_backup_ram_is_unchanged(self):
        """The fresh save is written at boot: the host's console writes RADIANT_ON; a guest's backup RAM (its own
        RADIANT_ON and a retail file) is byte for byte what it was."""
        fresh = self.image(self.fresh()[0])
        bup = lsharness.bup_image([rsg_save(fresh, diff=0), rsg_save(fresh, RETAIL, diff=1)])
        for save in (b"", rsg_save(fresh, diff=4)):
            d = tempfile.mkdtemp(prefix="rsg-save-")
            self.boot(save, bup, False, d)
            self.assertEqual(Path(d, "bup-after.bin").read_bytes(), bup, len(save))

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session: a console holding only the retail save boots the online disc, which neither reads it (the
        unlocked fresh save) nor writes it (that goes to RADIANT_ON)."""
        bup = lsharness.bup_image([rsg_save(bytes(SIZE), RETAIL, diff=4)])
        d = tempfile.mkdtemp(prefix="rsg-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("rsg", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        img = self.image(st)
        self.assertEqual((img[50], img[DIFF] != 4), (0x1F, True))
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
        self.assertIsNotNone(lsharness.bup_file(after, ONLINE))

    def ab(self, runs, *extra):
        """The same bundles from the host's save (VERY HARD, keys reversed): the host's console (an empty backup RAM)
        against a guest's (its own RADIANT_ON) with CPU cache emulation off and stalled; the runs whose state differs."""
        fresh = self.image(self.fresh()[0])
        host = rsg_save(fresh, diff=4, keys=range(15, -1, -1))
        a_dir, b_dir = tempfile.mkdtemp(prefix="rsg-ab-"), tempfile.mkdtemp(prefix="rsg-ab-")
        Path(a_dir, "host.sav").write_bytes(lsharness.sav1(host, True))
        Path(b_dir, "host.sav").write_bytes(lsharness.sav1(host, False))
        Path(a_dir, "bup.bin").write_bytes(lsharness.bup_image([]))
        Path(b_dir, "bup.bin").write_bytes(lsharness.bup_image([rsg_save(fresh, diff=0)]))
        a = lsharness.run("rsg", self.cue, "--seats", 2, "--runs", runs, "--scripted", "--logic",
                          "--save", Path(a_dir, "host.sav"), "--bup", Path(a_dir, "bup.bin"), *extra, out=a_dir)
        b = lsharness.run("rsg", self.cue, "--seats", 2, "--runs", runs, "--scripted", "--logic",
                          "--save", Path(b_dir, "host.sav"), "--bup", Path(b_dir, "bup.bin"), "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11, *extra, out=b_dir)
        a, b = (dict(zip(x["logic_at"], x["logic"])) for x in (a, b))       # by run: the first held run is each one's own
        movie = set(range(1, runs)) - set(a) - set(b)       # a movie's passes are not hashed (hook.c)
        self.assertGreaterEqual(len(set(a) & set(b)), runs - 2 - len(movie))
        self.assertEqual(Path(b_dir, "bup-after.bin").read_bytes(), Path(b_dir, "bup.bin").read_bytes())
        return [r for r in sorted(set(a) & set(b)) if a[r] != b[r]]

    def test_game_over_and_continue_play_alike(self):
        """No lives held: both ships die (CONTINUE), seat 2 continues with START at run 4950, plays to game over, the
        weapon save screen (only the host writes), the ranking, the title and the attract's gameplay demo."""
        bad = self.ab(9000, "--mortal", "--abcs-at", 4950, "--abcs-pad", "0800")
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_arcade_mode_plays_alike(self):
        """GAME CONFIG's Game Mode to ARCADE (STV/'s stages, the same GAME.BIN), a coin (L) and START; seat 2 a coin and
        START; both play Stage 3's first sections."""
        bad = self.ab(12000, "--rsg-arcade")
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_stage_5_plays_alike(self):
        """OPTION+'s Stage Select to Stage 5 (RIGHT four times), GAME START: both ships through its first sections."""
        bad = self.ab(12000, "--rsg-stage", 4)
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_host_and_guest_play_alike_from_the_hosts_save(self):
        """The same bundles from the host's save, one console the host (own, an empty backup RAM) and one a guest
        with its own RADIANT_ON, CPU cache emulation off and stalled: the game's state is equal at every run
        through the title, GAME START and Stage 3 (rig/lsharness.py rsg_bits)."""
        bad = self.ab(4000)
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])


if __name__ == "__main__":
    unittest.main()
