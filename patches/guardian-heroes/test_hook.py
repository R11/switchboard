#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && GH_CUE="Guardian Heroes (USA).cue" /usr/bin/python3 -m unittest -v test_hook
(about 6 minutes; skipped without GH_CUE or the kit)"""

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

CUE = os.environ.get("GH_CUE")
RUNS = 1500
ROSTER = 0x0601D7D2                 # the save's versus roster, a byte a fighter (1: playable), 57 of them
IMAGE, SIZE = 0x0601D7BC, 0x488     # the game's save image
LOCKED = 30                         # a fighter the tests lock (0) in one save: which save the game read


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs GH_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("gh", CUE, tempfile.mkdtemp(prefix="gh-plain-"))

    def check(self, st):
        self.assertGreaterEqual(st["run"], RUNS)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], RUNS - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_holds_32(self):
        st = lsharness.run("gh", self.cue, "--runs", RUNS, "--delay", 20)    # a delay past 8 bundles
        self.check(st)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertGreaterEqual(st["packets"], RUNS - 150)  # the movie never waits: before the rate, changes only
        self.assertIsNotNone(st["spare"])                   # LEAD reported
        self.assertLess(st["aux"]["stalls"], 10)

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("gh", self.cue, "--runs", RUNS, "--rare")
        self.check(st)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], RUNS // 2)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("gh", self.cue, "--runs", RUNS, "--jitter", 0.2, "--window", 2, "--delay", 8)
        self.check(st)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)
        self.assertGreaterEqual(st["waits"], st["aux"]["stalls"] * 9 // 10)


    def test_two_consoles_play_alike_whatever_their_timing(self):
        """Story co-op from the title (lsharness.py gh_bits), one console on time and one with CPU cache emulation off,
        stalled 40% of fields: the game's state (GH_LOGIC) is equal at every run."""
        a = lsharness.run("gh", self.cue, "--runs", 6000, "--scripted", "--logic")
        b = lsharness.run("gh", self.cue, "--runs", 6000, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], 6000 - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_an_empty_seat_idles_and_resets_no_one(self):
        """Seat 2's pad is the helper's ABSENT (FFFE) from run 200: the game plays on; it must never reach the soft
        reset through SYS_EXECDMP (--trap: the stub keeps the caller's PR at 0x06002A10)."""
        st = lsharness.run("gh", self.cue, "--runs", 1500, "--abcs-at", 200, "--abcs-pad", "FFFE", "--trap",
                           "--peek", "06002A10:4")
        self.assertEqual(st["peek_06002a10"], "00000000")
        self.assertGreaterEqual(st["run"], 1500)

    def test_a_fresh_online_save_has_every_fighter(self):
        """A console with no GUARDIAN_ON, in a session and offline: the game's fresh save (0x06004B1C, mkgh.py
        FRESH_FILL) has the whole versus roster, where stock it has fighters 2-6."""
        d = tempfile.mkdtemp(prefix="gh-save-")
        Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([]))
        st = lsharness.run("gh", self.cue, "--runs", 300, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:57" % ROSTER, out=d)
        self.assertEqual(st["peek_%08x" % ROSTER], "01" * 57)
        st = lsharness.run("gh", self.cue, "--offline", 2400, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:57" % ROSTER, out=tempfile.mkdtemp(prefix="gh-save-"))
        self.assertEqual(st["peek_%08x" % ROSTER], "01" * 57)

    def test_a_fresh_online_save_has_every_stage_ending_and_the_option_tier(self):
        d = tempfile.mkdtemp(prefix="gh-save-")
        Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([]))
        st = lsharness.run("gh", self.cue, "--runs", 300, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "0601D80B:16", "--peek", "0601D81B:7", "--peek", "0601D7CE:1", out=d)
        self.assertEqual((st["peek_0601d80b"], st["peek_0601d81b"], st["peek_0601d7ce"]),
                         ("01" * 16, "01" * 7, "01"))

    def save(self, locked):
        """GUARDIAN_ON as a BupDir and data: the game's own fresh save, LOCKED's roster byte 0 if locked."""
        if not hasattr(Hook, "_fresh"):
            d = tempfile.mkdtemp(prefix="gh-save-")
            Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([]))
            st = lsharness.run("gh", self.cue, "--runs", 300, "--bup", Path(d, "bup-before.bin"),
                               "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
            Hook._fresh = bytes.fromhex(st["peek_%08x" % IMAGE])
        d = bytearray(Hook._fresh)
        d[ROSTER - IMAGE + LOCKED] = 0 if locked else 1
        return mkdisc.bup_dir("GUARDIAN_ON", "GUR_HER", bytes(d)) + bytes(d)

    def boot(self, host, mine, own):
        out = tempfile.mkdtemp(prefix="gh-save-")
        Path(out, "host.sav").write_bytes(lsharness.sav1(host, own))
        Path(out, "bup-before.bin").write_bytes(lsharness.bup_image([mine]))
        st = lsharness.run("gh", self.cue, "--runs", 300, "--idle", "--save", Path(out, "host.sav"),
                           "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:57" % ROSTER, out=out)
        return st, Path(out, "bup-before.bin").read_bytes(), Path(out, "bup-after.bin").read_bytes()

    def test_every_console_plays_the_hosts_save(self):
        """The host's save (LOCKED locked) is what BUP_CHK.BIN's Read gives the game on the host's console and on a
        guest's, whose own GUARDIAN_ON has every fighter."""
        for own in (True, False):
            st, _, _ = self.boot(self.save(True), self.save(False), own)
            self.assertEqual(st["peek_%08x" % ROSTER][2 * LOCKED:2 * LOCKED + 2], "00", own)

    def test_a_guests_backup_ram_is_never_written(self):
        _, before, after = self.boot(self.save(True), self.save(False), False)
        self.assertEqual(after, before)

    def test_offline_the_disc_reads_its_own_save(self):
        d = tempfile.mkdtemp(prefix="gh-save-")
        Path(d, "bup-before.bin").write_bytes(lsharness.bup_image([self.save(True)]))
        st = lsharness.run("gh", self.cue, "--offline", 2400, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:57" % ROSTER, out=d)
        self.assertEqual(st["peek_%08x" % ROSTER][2 * LOCKED:2 * LOCKED + 2], "00")


if __name__ == "__main__":
    unittest.main()
