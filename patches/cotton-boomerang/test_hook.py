#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && CB_CUE="Magical Night Dreams - Cotton Boomerang (Japan).cue" \
      /usr/bin/python3 -m unittest -v test_hook
(Hook is skipped without CB_CUE or the kit; Script needs neither)."""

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
import mkdisc  # noqa: E402

CUE = os.environ.get("CB_CUE")
RUNS = 9000                         # the title, both players in, stage 1 and its boss, a game over and a continue
ONLINE, RETAIL = b"COTTONBM_ON", b"COTTONBMDAT"
IMAGE, SIZE = 0x0604E884, 0x658     # the game's save image: a sum at +0, options, 20 score rows, the unlocks
UNLOCKS = 0x650                     # +0x650 both clear marks, +0x652 the credits, +0x654 the gallery's bits
COMMENT = "COTTONBM"                # the game reads its save by name; mkdisc.bup_dir takes ASCII comments


def cb_save(data, mark, name=ONLINE):
    """data with the first score row's score set to mark and the game's sum kept (0x06019228: +0 is the sum of the
    bytes +4..+0x657), as a BupDir and data."""
    d = bytearray(data)
    d[0x10:0x14] = mark
    d[0:4] = struct.pack(">I", sum(d[4:SIZE]))
    return mkdisc.bup_dir(name.decode(), COMMENT, bytes(d)) + bytes(d)


def image(st):
    return bytes.fromhex(st["peek_%08x" % IMAGE])


class Script(unittest.TestCase):
    def test_the_rig_script_never_sends_a_helper_marker_or_low_bits(self):
        for run in range(12000):
            for seat in (0, 1):
                v = lsharness.cb_bits(run, seat)
                self.assertNotIn(v, (0xFFFF, 0xFFFE), run)
                self.assertFalse(v & 7, run)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs CB_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("cb", CUE, tempfile.mkdtemp(prefix="cb-plain-"))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run(self):
        st = lsharness.run("cb", self.cue, "--runs", 1500, "--delay", 20, "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertLess(st["aux"]["stalls"], 10)

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("cb", self.cue, "--runs", 1500, "--rare", "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        unchanged = st["pads_checked"] - st["changed"]
        self.assertLessEqual(st["packets"], st["changed"] + unchanged // lsharness.sb.LS_UPK + 16)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("cb", self.cue, "--runs", 1500, "--jitter", 0.2, "--window", 2, "--delay", 8, "--scripted")
        self.check(st, 1500)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py CB_LOGIC: A00.BIN's data and bss, the overlay and its bss) is equal at every
        run, through stage 1, its boss, a death and a continue."""
        a = lsharness.run("cb", self.cue, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("cb", self.cue, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_the_hook_is_whole_after_play(self):
        """The hook's code below the overlays (0x0604F750-) is the build's after stage 1 and its boss."""
        hook = (HERE / "build-harness" / "hook.bin").read_bytes()
        st = lsharness.run("cb", self.cue, "--runs", 6000, "--scripted", "--peek", "0604F750:%d" % len(hook))
        self.assertEqual(bytes.fromhex(st["peek_0604f750"]), hook)

    def boot(self, save, bup, own, out, runs=600):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("cb", self.cue, "--runs", runs, "--idle", "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE), out=out)

    def test_a_host_with_no_online_save_plays_the_unlocked_fresh_save(self):
        d = tempfile.mkdtemp(prefix="cb-save-")
        img = image(self.boot(b"", lsharness.bup_image([]), True, d))
        self.assertEqual(img[UNLOCKS:UNLOCKS + 2] + img[UNLOCKS + 3:SIZE], bytes.fromhex("0201" "7f" "ffffffff"))
        self.assertEqual(struct.unpack(">I", img[0:4])[0], sum(img[4:SIZE]))

    def test_every_console_plays_the_hosts_save(self):
        d0 = tempfile.mkdtemp(prefix="cb-save-")
        fresh = image(self.boot(b"", lsharness.bup_image([]), True, d0))
        host, mine = cb_save(fresh, b"\x01\x23\x45\x67"), cb_save(fresh, b"\x07\x65\x43\x21")
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="cb-save-")
            st = self.boot(host, lsharness.bup_image([mine]), own, d)
            self.assertEqual(image(st)[0x10:0x14], b"\x01\x23\x45\x67", own)

    def test_a_guests_backup_ram_is_untouched(self):
        d0 = tempfile.mkdtemp(prefix="cb-save-")
        fresh = image(self.boot(b"", lsharness.bup_image([]), True, d0))
        bup = lsharness.bup_image([cb_save(fresh, b"\x07\x65\x43\x21"), cb_save(fresh, b"\x09\x99\x99\x99", RETAIL)])
        d = tempfile.mkdtemp(prefix="cb-save-")
        self.boot(cb_save(fresh, b"\x01\x23\x45\x67"), bup, False, d, runs=3000)
        self.assertEqual(Path(d, "bup-after.bin").read_bytes(), bup)

    def test_offline_the_disc_reads_its_own_save_only(self):
        """No session: a console holding only the retail save boots the online disc, which neither reads nor writes it,
        and writes its own unlocked fresh save as COTTONBM_ON."""
        d0 = tempfile.mkdtemp(prefix="cb-save-")
        fresh = image(self.boot(b"", lsharness.bup_image([]), True, d0))
        bup = lsharness.bup_image([cb_save(fresh, b"\x09\x99\x99\x99", RETAIL)])
        d = tempfile.mkdtemp(prefix="cb-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("cb", self.cue, "--offline", 2400, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        self.assertNotEqual(image(st)[0x10:0x14], b"\x09\x99\x99\x99")
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
        own = lsharness.bup_file(after, ONLINE)
        self.assertIsNotNone(own)
        self.assertEqual(own[UNLOCKS:UNLOCKS + 2] + own[UNLOCKS + 3:SIZE], bytes.fromhex("0201" "7f" "ffffffff"))


if __name__ == "__main__":
    unittest.main()
