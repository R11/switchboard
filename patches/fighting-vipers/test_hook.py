#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && FV_CUE="Fighting Vipers (USA) (6S).cue" /usr/bin/python3 -m unittest -v test_hook
(skipped without FV_CUE or the kit). The saves: the game's image is BACKUP.BIN's at 0x00200000 (FVIPER_MAST's 0xC10
bytes, then code), read over by the save at boot; +0x80 is the fighters' mask (mkfv.py UNLOCKS)."""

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

CUE = os.environ.get("FV_CUE")
RUNS = 1500
ONLINE, RETAIL = b"FVIPER_ON", b"FVIPER_MAST"
IMAGE, SIZE = 0x00200000, 0xC10
FIGHTERS = 0x80
SESSION_SAVE = 0x0609E000          # hook.c LS_SAVE_AT


def disc_default(cue):
    """The online disc's BACKUP.BIN (mkfv.py UNLOCKS), as much of it as the save holds."""
    t = mkdisc.Track(Path(cue).parent / mkdisc.parse_cue(Path(cue))[0])
    pvd = t.user(16)
    root = int.from_bytes(pvd[158:162], "little"), int.from_bytes(pvd[166:170], "little")
    return t.extent(*mkdisc.find(t, *root, "BACKUP.BIN")[2:4])[:SIZE]


def fv_save(data, name=ONLINE, **at):
    d = bytearray(data)
    for off, v in at.values():
        d[off:off + len(v)] = v
    return mkdisc.bup_dir(name.decode(), "FV data", bytes(d)) + bytes(d)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs FV_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("fv", CUE, tempfile.mkdtemp(prefix="fv-plain-"))

    def check(self, st):
        self.assertGreaterEqual(st["run"], RUNS)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], RUNS - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_holds_32(self):
        st = lsharness.run("fv", self.cue, "--runs", RUNS, "--delay", 20, "--peek", "%08X:2" % (IMAGE + FIGHTERS))
        self.check(st)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertGreaterEqual(st["packets"], RUNS)
        self.assertIsNotNone(st["spare"])                   # LEAD reported
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertEqual(st["peek_%08x" % (IMAGE + FIGHTERS)], "87ff")     # no shared save: the disc's default

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("fv", self.cue, "--runs", RUNS, "--rare")
        self.check(st)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], RUNS // 2)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("fv", self.cue, "--runs", RUNS, "--jitter", 0.2, "--window", 2, "--delay", 8)
        self.check(st)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)

    def boot(self, save, bup, own, out, runs=300):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("fv", self.cue, "--runs", runs, "--save", Path(out, "host.sav"),
                           "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE),
                           "--peek", "%08X:4" % SESSION_SAVE, out=out)
        return st, bytes.fromhex(st["peek_%08x" % IMAGE]), Path(out, "bup-after.bin").read_bytes()

    def test_every_console_plays_the_hosts_save(self):
        """The host's FVIPER_ON (fighters locked to the eight) is what every console's game reads, never its own."""
        default = disc_default(self.cue)
        host = fv_save(default, f=(FIGHTERS, bytes.fromhex("00FF")))
        mine = fv_save(default)
        for own in (True, False):
            st, image, after = self.boot(host, lsharness.bup_image([mine]), own, tempfile.mkdtemp(prefix="fv-save-"))
            self.assertEqual(image[FIGHTERS:FIGHTERS + 2], b"\x00\xff", own)
            self.assertEqual(st["peek_%08x" % SESSION_SAVE], "53415631", own)  # SAV1: moved out of low RAM

    def test_a_host_with_no_online_save_plays_every_fighter_unlocked(self):
        """The host has only the retail save: every console starts from the disc's unlocked default, the retail file
        unread; a write the game makes lands as FVIPER_ON on the host's console and nowhere on a guest's."""
        default = disc_default(self.cue)
        retail = fv_save(default, RETAIL, f=(FIGHTERS, bytes.fromhex("00FF")))
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="fv-save-")
            bup = lsharness.bup_image([retail])
            st, image, after = self.boot(b"", bup, own, d, runs=600)
            self.assertEqual(image[FIGHTERS:FIGHTERS + 2], b"\x87\xff", own)
            self.assertEqual(lsharness.bup_file(after, RETAIL), retail[36:])
            if not own:
                self.assertEqual(after, bup)

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session, only the retail save: the online disc boots unlocked (the retail file unread) and leaves the
        retail file as it was."""
        default = disc_default(self.cue)
        retail = fv_save(default, RETAIL, f=(FIGHTERS, bytes.fromhex("00FF")))
        d = tempfile.mkdtemp(prefix="fv-save-")
        Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([retail]))
        st = lsharness.run("fv", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        image = bytes.fromhex(st["peek_%08x" % IMAGE])
        self.assertEqual(image[FIGHTERS:FIGHTERS + 2], b"\x87\xff")
        self.assertEqual(lsharness.bup_file(Path(d, "bup-after.bin").read_bytes(), RETAIL), retail[36:])


if __name__ == "__main__":
    unittest.main()
