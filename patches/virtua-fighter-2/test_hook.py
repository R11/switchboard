#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && VF2_CUE="Virtua Fighter 2 (USA) (RE).cue" /usr/bin/python3 -m unittest -v test_hook
(skipped without VF2_CUE or the kit). The saves: the game's image is BACKUP.BIN's first 0x2CA8 bytes at 0x0023C000,
read over by the save at boot; +0x2C68 is the first of the option bytes (02 in the fresh image)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
sys.path.insert(0, str(HERE.parent.parent))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402
import mkdisc  # noqa: E402

CUE = os.environ.get("VF2_CUE")
RUNS = 1500
ONLINE, RETAIL = b"VFIGHTER_ON", b"VFIGHTER2_X"
IMAGE, SIZE = 0x0023C000, 0x2CA8
OPTION = 0x2C68                    # an option byte: 02 fresh, 03 in the test's saves
SESSION_DATA = 0x060C8000          # hook.c VF2_DATA_AT


def disc_default(cue):
    """The disc's BACKUP.BIN, as much of it as the save holds (mkvf2.py leaves it as it is)."""
    t = mkdisc.Track(Path(cue).parent / mkdisc.parse_cue(Path(cue))[0])
    pvd = t.user(16)
    root = int.from_bytes(pvd[158:162], "little"), int.from_bytes(pvd[166:170], "little")
    return t.extent(*mkdisc.find(t, *root, "BACKUP.BIN")[2:4])[:SIZE]


def vf2_save(data, name=ONLINE, **at):
    d = bytearray(data)
    for off, v in at.values():
        d[off:off + len(v)] = v
    return mkdisc.bup_dir(name.decode(), "VF2 data", bytes(d)) + bytes(d)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs VF2_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("vf2", CUE, tempfile.mkdtemp(prefix="vf2-plain-"))

    def check(self, st):
        self.assertGreaterEqual(st["run"], RUNS)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], RUNS - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_holds_32(self):
        st = lsharness.run("vf2", self.cue, "--runs", RUNS, "--delay", 20, "--peek", "%08X:1" % (IMAGE + OPTION))
        self.check(st)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertGreaterEqual(st["packets"], RUNS)
        self.assertIsNotNone(st["spare"])                   # LEAD reported
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertEqual(st["peek_%08x" % (IMAGE + OPTION)], "02")       # no shared save: the disc's default

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("vf2", self.cue, "--runs", RUNS, "--rare")
        self.check(st)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], RUNS // 2)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("vf2", self.cue, "--runs", RUNS, "--jitter", 0.2, "--window", 2, "--delay", 8)
        self.check(st)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)

    def boot(self, save, bup, own, out, runs=300):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("vf2", self.cue, "--runs", runs, "--save", Path(out, "host.sav"),
                           "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE),
                           out=out)
        return st, bytes.fromhex(st["peek_%08x" % IMAGE]), Path(out, "bup-after.bin").read_bytes()

    def test_every_console_plays_the_hosts_save(self):
        """The host's VFIGHTER_ON (an option changed) is what every console's game reads, never its own; a guest's
        backup RAM is left as it was."""
        default = disc_default(self.cue)
        host = vf2_save(default, f=(OPTION, b"\x03"))
        mine = vf2_save(default)
        for own in (True, False):
            bup = lsharness.bup_image([mine])
            st, image, after = self.boot(host, bup, own, tempfile.mkdtemp(prefix="vf2-save-"))
            self.assertEqual(image[OPTION], 3, own)
            if not own:
                self.assertEqual(after, bup)

    def test_a_host_with_no_online_save_plays_the_fresh_one(self):
        """The host has only the retail save: every console starts from the disc's fresh image, the retail file
        unread; the fresh VFIGHTER_ON the boot writes lands on the host's console and nowhere on a guest's."""
        default = disc_default(self.cue)
        retail = vf2_save(default, RETAIL, f=(OPTION, b"\x03"))
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="vf2-save-")
            bup = lsharness.bup_image([retail])
            st, image, after = self.boot(b"", bup, own, d, runs=600)
            self.assertEqual(image[OPTION], 2, own)
            self.assertEqual(lsharness.bup_file(after, RETAIL), retail[36:])
            if own:
                self.assertIsNotNone(lsharness.bup_file(after, ONLINE))
            else:
                self.assertEqual(after, bup)

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session, only the retail save: the online disc boots the fresh image (the retail file unread) and leaves
        the retail file as it was."""
        default = disc_default(self.cue)
        retail = vf2_save(default, RETAIL, f=(OPTION, b"\x03"))
        d = tempfile.mkdtemp(prefix="vf2-save-")
        Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([retail]))
        st = lsharness.run("vf2", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        image = bytes.fromhex(st["peek_%08x" % IMAGE])
        self.assertEqual(image[OPTION], 2)
        self.assertEqual(lsharness.bup_file(Path(d, "bup-after.bin").read_bytes(), RETAIL), retail[36:])


if __name__ == "__main__":
    unittest.main()
