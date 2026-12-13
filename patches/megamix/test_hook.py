#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && FM_CUE="Fighters Megamix (USA) (RE).cue" [FM_SAV=vf.sav] \
      /usr/bin/python3 -m unittest -v test_hook
(about 2 minutes; skipped without FM_CUE or the kit). FM_SAV: a shared save in the hook's layout (SAV1, length, BupDir,
data) whose GAME TYPE is VIRTUA FIGHTER, e.g. a console's FIGHTERS_ON as the switchboard reads it (bupraw.c)."""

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

CUE = os.environ.get("FM_CUE")
RUNS = 1500
SAV1_VF = (Path(os.environ["FM_SAV"]).read_bytes() if os.environ.get("FM_SAV") else None)
ONLINE, RETAIL = b"FIGHTERS_ON", b"FIGHTERS_MM"
IMAGE, SIZE = 0x0609FA00, 0x574     # the game's save image: BUP_DATA.DAT's at boot, then the save read over it
FIGHTERS, OPTIONS, CLEARED, GAME_TYPE = 0xA8, 0x102, 0x104, 0x15C


def disc_default(cue):
    """The online disc's BUP_DATA.DAT (mkfm.py UNLOCKS), as much of it as the save holds."""
    t = mkdisc.Track(Path(cue).parent / mkdisc.parse_cue(Path(cue))[0])
    pvd = t.user(16)
    root = int.from_bytes(pvd[158:162], "little"), int.from_bytes(pvd[166:170], "little")
    return t.extent(*mkdisc.find(t, *root, "BUP_DATA.DAT")[2:4]).ljust(SIZE, b"\0")[:SIZE]


def fm_save(data, name=ONLINE, **at):
    d = bytearray(data)
    for off, v in at.values():
        d[off:off + len(v)] = v
    return mkdisc.bup_dir(name.decode(), "FI.MEGAMIX", bytes(d)) + bytes(d)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs FM_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("mega", CUE, tempfile.mkdtemp(prefix="fm-plain-"))

    def check(self, st):
        self.assertGreaterEqual(st["run"], RUNS)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], RUNS - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_holds_32(self):
        st = lsharness.run("mega", self.cue, "--runs", RUNS, "--delay", 20, "--peek", "0609FB5C:1")  # a delay past 8
        self.check(st)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertGreaterEqual(st["packets"], RUNS)
        self.assertIsNotNone(st["spare"])                   # LEAD reported
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertEqual(st["peek_0609fb5c"], "00")         # no shared save: GAME TYPE as on a fresh save

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("mega", self.cue, "--runs", RUNS, "--rare")
        self.check(st)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], RUNS // 2)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("mega", self.cue, "--runs", RUNS, "--jitter", 0.2, "--window", 2, "--delay", 8)
        self.check(st)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)
        self.assertGreaterEqual(st["waits"], st["aux"]["stalls"] * 9 // 10)

    @unittest.skipUnless(SAV1_VF, "needs FM_SAV")
    def test_the_shared_save_is_what_the_game_reads(self):
        sav = Path(tempfile.mkdtemp(prefix="fm-sav-")) / "vf.sav"
        sav.write_bytes(SAV1_VF)
        st = lsharness.run("mega", self.cue, "--runs", 300, "--save", sav, "--peek", "0609FB5C:1")
        self.assertEqual(st["peek_0609fb5c"], "01")         # the save's GAME TYPE (VIRTUA FIGHTER) in the game's RAM


    def boot(self, save, bup, own, out, runs=300):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("mega", self.cue, "--runs", runs, "--save", Path(out, "host.sav"),
                           "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE), out=out)
        return st, bytes.fromhex(st["peek_%08x" % IMAGE]), Path(out, "bup-after.bin").read_bytes()

    def test_a_host_with_no_online_save_plays_every_fighter_unlocked(self):
        """The host has only the retail save: every console starts from the disc's unlocked default (all fighters,
        all courses, the four extras), the retail file unread; the game makes its file at boot, which the host's
        console writes as FIGHTERS_ON and a guest's nowhere."""
        default = disc_default(self.cue)
        retail = fm_save(default, RETAIL, f=(FIGHTERS, bytes.fromhex("07FF85FF")), t=(GAME_TYPE, b"\1"))
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="fm-save-")
            bup = lsharness.bup_image([retail])
            st, image, after = self.boot(b"", bup, own, d, runs=600)
            self.assertEqual(image[FIGHTERS:FIGHTERS + 4], b"\xff" * 4, own)
            self.assertEqual(image[OPTIONS:OPTIONS + 2], b"\xff" * 2, own)
            self.assertEqual(image[CLEARED:CLEARED + 2], b"\x01\xff", own)     # courses E-I in the list
            self.assertEqual(image[0x185:0x189], b"\1" * 4, own)
            self.assertEqual(image[GAME_TYPE], 0, own)                  # not the retail file's VIRTUA FIGHTER
            if own:
                self.assertEqual(lsharness.bup_file(after, RETAIL), retail[36:])
                self.assertEqual(lsharness.bup_file(after, ONLINE)[FIGHTERS:FIGHTERS + 4], b"\xff" * 4)
            else:
                self.assertEqual(after, bup)

    def test_every_console_plays_the_hosts_save(self):
        """The host's FIGHTERS_ON (GAME TYPE VIRTUA FIGHTER: its options kept) is what every console's game reads,
        never its own."""
        default = disc_default(self.cue)
        host = fm_save(default, t=(GAME_TYPE, b"\1"))
        mine = fm_save(default, t=(GAME_TYPE, b"\0"), f=(FIGHTERS, bytes.fromhex("07FF85FF")))
        for own in (True, False):
            st, image, after = self.boot(host, lsharness.bup_image([mine]), own, tempfile.mkdtemp(prefix="fm-save-"))
            self.assertEqual((image[GAME_TYPE], image[FIGHTERS:FIGHTERS + 4]), (1, b"\xff" * 4), own)

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session, only the retail save: the online disc boots unlocked (the retail file unread) and leaves the
        retail file as it was."""
        default = disc_default(self.cue)
        retail = fm_save(default, RETAIL, f=(FIGHTERS, bytes.fromhex("07FF85FF")), t=(GAME_TYPE, b"\1"))
        d = tempfile.mkdtemp(prefix="fm-save-")
        Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([retail]))
        st = lsharness.run("mega", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        image = bytes.fromhex(st["peek_%08x" % IMAGE])
        self.assertEqual((image[GAME_TYPE], image[FIGHTERS:FIGHTERS + 4]), (0, b"\xff" * 4))
        self.assertEqual(image[CLEARED:CLEARED + 2], b"\x01\xff")
        self.assertEqual(lsharness.bup_file(Path(d, "bup-after.bin").read_bytes(), RETAIL), retail[36:])

if __name__ == "__main__":
    unittest.main()
