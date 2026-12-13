#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && DDP_CUE="DoDonPachi (Japan).cue" /usr/bin/python3 -m unittest -v test_hook
(Hook is skipped without DDP_CUE or the kit; Script needs neither). Not yet run: written before the bench was free."""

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

CUE = os.environ.get("DDP_CUE")
RUNS = 6000                         # the title, both players in, the first stage under fire, a continue
ONLINE, RETAIL = b"DODONPAC_ON", b"DODONPACHIS"
IMAGE, SIZE = 0x060BE5B0, 0x1C0     # the game's save image: 10 options, two rank tables, the sum at +0x1BF
MARK = 0x0A                         # the first rank table's top score (BCD): a value the game only shows
COMMENT = bytes.fromhex("c4dec4dedccadfc1").decode("latin-1")     # the game's own, 0x06022FFC
FRAMES = 0x06015272                 # +1 per main loop pass


def ddp_save(data, mark, name=ONLINE):
    """data with the mark set and the game's check kept (0x06022DCE: +0x1BF is the byte sum of +0-+0x1BE, plus 8), as
    a BupDir and data."""
    d = bytearray(data)
    d[MARK:MARK + 4] = mark
    d[0x1BF] = (sum(d[:0x1BF]) + 8) & 0xFF
    return mkdisc.bup_dir(name.decode(), COMMENT, bytes(d)) + bytes(d)


def fresh_image():
    """The game's own fresh save (0x06022DEE): the option defaults and both rank tables from 0x06022D58."""
    lens = (0x14, 0x0A, 0x0F, 0x05, 0x05, 0x05, 0x00)
    opts = bytes.fromhex("01000202000000000400")
    table = bytes.fromhex("0059080600554433005327080044401500356276009600960096009500950e1203071a120e12120d00080e0a12"
                          "0101010101")
    assert len(table) == sum(lens)
    d = bytearray(SIZE)
    d[0:10] = opts
    d[10:10 + len(table)] = table
    d[10 + len(table):10 + 2 * len(table)] = table
    d[0x1BF] = (sum(d[:0x1BF]) + 8) & 0xFF
    return bytes(d)


class Script(unittest.TestCase):
    def test_the_rig_script_never_sends_a_helper_marker_or_low_bits(self):
        for run in range(4 * lsharness.DDP_PERIOD):
            for seat in (0, 1):
                v = lsharness.ddp_bits(run, seat)
                self.assertNotIn(v, (0xFFFF, 0xFFFE), run)
                self.assertFalse(v & 7, run)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs DDP_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("ddp", CUE, tempfile.mkdtemp(prefix="ddp-plain-"))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run(self):
        st = lsharness.run("ddp", self.cue, "--runs", 1500, "--delay", 20, "--scripted", "--shots", 500)
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("ddp", self.cue, "--runs", 1500, "--rare", "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        unchanged = st["pads_checked"] - st["changed"]
        self.assertLessEqual(st["packets"], st["changed"] + unchanged // lsharness.sb.LS_UPK + 16)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("ddp", self.cue, "--runs", 1500, "--jitter", 0.2, "--window", 2, "--delay", 8, "--scripted")
        self.check(st, 1500)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py DDP_LOGIC: 01AAAAAA.BIN's data variables and bss) is equal at every run, stage
        loads (the background read hook_poll finishes) included."""
        a = lsharness.run("ddp", self.cue, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("ddp", self.cue, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_abc_start_does_not_reset_in_a_session(self):
        """This console holds Start A B C for 30 runs (stock: back to the title, or the CD player from it): the main
        loop's count goes on by one a run and the session plays on."""
        a = lsharness.run("ddp", self.cue, "--runs", 1990, "--local-abcs-at", 2000, "--peek", "%08X:2" % FRAMES)
        b = lsharness.run("ddp", self.cue, "--runs", 2500, "--local-abcs-at", 2000, "--peek", "%08X:2" % FRAMES)
        self.assertGreaterEqual(b["run"], 2500)
        self.assertEqual(int(b["peek_%08x" % FRAMES], 16) - int(a["peek_%08x" % FRAMES], 16), b["run"] - a["run"])

    def boot(self, save, bup, own, out, runs=600):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("ddp", self.cue, "--runs", runs, "--idle", "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE), out=out)

    def test_a_host_with_no_online_save_plays_the_fresh_save_and_reads_no_retail_file(self):
        d = tempfile.mkdtemp(prefix="ddp-save-")
        retail = ddp_save(fresh_image(), b"\x09\x99\x99\x99", RETAIL)
        st = self.boot(b"", lsharness.bup_image([retail]), True, d)
        image, fresh = bytes.fromhex(st["peek_%08x" % IMAGE]), fresh_image()
        self.assertEqual(image[:9] + image[10:130], fresh[:9] + fresh[10:130])     # byte 9: the BIOS's stereo setting
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(Path(d, "bup-before.bin").read_bytes(),
                                                                                RETAIL))

    def test_every_console_plays_the_hosts_save(self):
        host, mine = ddp_save(fresh_image(), b"\x01\x23\x45\x67"), ddp_save(fresh_image(), b"\x07\x65\x43\x21")
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="ddp-save-")
            st = self.boot(host, lsharness.bup_image([mine]), own, d)
            self.assertEqual(bytes.fromhex(st["peek_%08x" % IMAGE])[MARK:MARK + 4], b"\x01\x23\x45\x67", own)

    def test_a_guests_backup_ram_is_untouched(self):
        """A guest's backup RAM is byte for byte what it was after a session (the host's gets the session's save as
        DODONPAC_ON only when the game writes: leaving OPTION or name entry, bench checklist 9)."""
        bup = lsharness.bup_image([ddp_save(fresh_image(), b"\x07\x65\x43\x21"),
                                   ddp_save(fresh_image(), b"\x09\x99\x99\x99", RETAIL)])
        d = tempfile.mkdtemp(prefix="ddp-save-")
        self.boot(ddp_save(fresh_image(), b"\x01\x23\x45\x67"), bup, False, d, runs=RUNS)
        self.assertEqual(Path(d, "bup-after.bin").read_bytes(), bup)

    def test_offline_the_disc_reads_its_own_save_only(self):
        """No session: a console holding only the retail save boots the online disc, which neither reads nor writes it."""
        bup = lsharness.bup_image([ddp_save(fresh_image(), b"\x09\x99\x99\x99", RETAIL)])
        d = tempfile.mkdtemp(prefix="ddp-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("ddp", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        self.assertNotEqual(bytes.fromhex(st["peek_%08x" % IMAGE])[MARK:MARK + 4], b"\x09\x99\x99\x99")
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))


if __name__ == "__main__":
    unittest.main()
