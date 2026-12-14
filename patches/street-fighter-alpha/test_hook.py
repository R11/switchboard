#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && SFA_CUE="Street Fighter Alpha - Warriors' Dreams (USA).cue" \\
      /usr/bin/python3 -m unittest -v test_hook
(Hook is skipped without SFA_CUE or the kit; Script needs neither)."""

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

CUE = os.environ.get("SFA_CUE")
RUNS = 9000                         # the intro, title, VERSUS MODE, a match with its K.O.s, the next match begun
ONLINE, RETAIL = b"SF_ALPHA_ON", b"SF_ALPHA_00"
SIZE = 0x7D4
UNLOCKS = 76                        # the save's +76..+79: M. Bison, Akuma, Dan, the mode select's TEAM MODE
FLAGS = "0600CC30:16"               # in RAM: TEAM MODE at +5, the three characters at +0xC..+0xE


def sfa_save(data, unlocks, name=ONLINE):
    """data with its unlock bytes set and the game's two sums kept (BACKUP.Z 0x0607081E, 0x06070832), as a BupDir and
    data."""
    d = bytearray(data[:SIZE])
    d[UNLOCKS:UNLOCKS + 4] = bytes(unlocks)
    d[0x7D0] = sum(d[:0x7D0]) & 0xFF
    d[0x7D1] = ~d[0x7D0] & 0xFF
    d[0x7D3] = (sum(d[0:0x7D1:2]) + 2 * sum(d[1:0x7D1:2])) & 0xFF
    d[0x7D2] = ~d[0x7D3] & 0xFF
    return mkdisc.bup_dir(name.decode(), "ALPHA data", bytes(d)) + bytes(d)


def flags(st):
    b = bytes.fromhex(st["peek_0600cc30"])
    return [b[5], b[0xC], b[0xD], b[0xE]]


class Script(unittest.TestCase):
    def test_the_rig_script_never_sends_a_helper_marker_or_low_bits(self):
        for script in (lsharness.SFA_MENU, lsharness.SFA_BACKUP):
            lsharness.SFA_SCRIPT = script
            for run in range(12000):
                for seat in (0, 1):
                    v = lsharness.sfa_bits(run, seat)
                    self.assertNotIn(v, (0xFFFF, 0xFFFE), run)
                    self.assertFalse(v & 7, run)
                    self.assertNotEqual(v & 0x0F00, 0x0F00, run)
        lsharness.SFA_SCRIPT = lsharness.SFA_MENU


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs SFA_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("sfa", CUE, tempfile.mkdtemp(prefix="sfa-plain-"))
        d = tempfile.mkdtemp(prefix="sfa-save-")
        lsharness.run("sfa", cls.cue, "--runs", 800, "--scripted", "--sfa-backup", out=d)
        cls.real = lsharness.bup_file(Path(d, "bup-after.bin").read_bytes(), ONLINE)

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run(self):
        st = lsharness.run("sfa", self.cue, "--runs", 1500, "--delay", 20, "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertLess(st["aux"]["stalls"], 10)

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("sfa", self.cue, "--runs", 1500, "--rare", "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        unchanged = st["pads_checked"] - st["changed"]
        self.assertLessEqual(st["packets"], st["changed"] + unchanged // lsharness.sb.LS_UPK + 16)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("sfa", self.cue, "--runs", 1500, "--jitter", 0.2, "--window", 2, "--delay", 8,
                           "--scripted")
        self.check(st, 1500)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py SFA_LOGIC) is equal at every run, through the intro, the menus, a match's
        K.O.s and the next match."""
        a = lsharness.run("sfa", self.cue, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("sfa", self.cue, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_the_hook_is_whole_after_play(self):
        """The hook's code past 1STREAD.PRG (0x060567E0-) is the build's after a match."""
        hook = (HERE / "build-harness" / "hook.bin").read_bytes()
        st = lsharness.run("sfa", self.cue, "--runs", 6000, "--scripted", "--peek", "060567E0:%d" % len(hook))
        self.assertEqual(bytes.fromhex(st["peek_060567e0"]), hook)

    def boot(self, save, bup, own, out, *extra, runs=450):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("sfa", self.cue, "--runs", runs, "--scripted", "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", FLAGS, *extra, out=out)

    def test_the_rig_save_is_the_games(self):
        """setUpClass's save is the one the game wrote from BACKUP: its size, sums and every unlock on."""
        self.assertEqual(len(self.real), SIZE)
        self.assertEqual(sfa_save(self.real, self.real[UNLOCKS:UNLOCKS + 4])[36:], self.real)
        self.assertEqual(list(self.real[UNLOCKS:UNLOCKS + 4]), [1, 1, 1, 1])

    def test_a_host_with_no_online_save_plays_everything_unlocked(self):
        st = self.boot(b"", lsharness.bup_image([]), True, tempfile.mkdtemp(prefix="sfa-save-"))
        self.assertEqual(flags(st), [1, 1, 1, 1])

    def test_every_console_plays_the_hosts_save(self):
        host, mine = sfa_save(self.real, (0, 1, 0, 1)), sfa_save(self.real, (1, 1, 1, 1))
        for own in (True, False):
            st = self.boot(host, lsharness.bup_image([mine]), own, tempfile.mkdtemp(prefix="sfa-save-"))
            self.assertEqual(flags(st), [1, 0, 1, 0], own)      # TEAM MODE +79, Bison +76, Akuma +77, Dan +78

    def test_a_guests_backup_ram_is_untouched(self):
        bup = lsharness.bup_image([sfa_save(self.real, (1, 1, 1, 1)), sfa_save(self.real, (0, 0, 0, 0), RETAIL)])
        d = tempfile.mkdtemp(prefix="sfa-save-")
        self.boot(sfa_save(self.real, (0, 1, 0, 1)), bup, False, d, "--sfa-backup", runs=800)
        self.assertEqual(Path(d, "bup-after.bin").read_bytes(), bup)

    def test_the_hosts_write_reaches_its_own_backup_ram(self):
        d = tempfile.mkdtemp(prefix="sfa-save-")
        self.boot(sfa_save(self.real, (0, 1, 0, 1)), lsharness.bup_image([sfa_save(self.real, (1, 1, 1, 1))]), True,
                  d, "--sfa-backup", runs=800)
        own = lsharness.bup_file(Path(d, "bup-after.bin").read_bytes(), ONLINE)
        self.assertEqual(list(own[UNLOCKS:UNLOCKS + 4]), [0, 1, 0, 1])

    def test_offline_the_disc_reads_its_own_save_only(self):
        """No session: a console holding only the retail save (every unlock off) boots the online disc, which reads
        none and starts from its unlocked defaults; the retail save is untouched."""
        bup = lsharness.bup_image([sfa_save(self.real, (0, 0, 0, 0), RETAIL)])
        d = tempfile.mkdtemp(prefix="sfa-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("sfa", self.cue, "--offline", 2400, "--bup", Path(d, "bup-before.bin"), "--peek", FLAGS,
                           out=d)
        self.assertEqual(flags(st), [1, 1, 1, 1])
        self.assertEqual(Path(d, "bup-after.bin").read_bytes(), bup)


if __name__ == "__main__":
    unittest.main()
