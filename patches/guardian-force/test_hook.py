#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && ./build.sh && GF_CUE="Guardian Force (Japan).cue" /usr/bin/python3 -m unittest -v test_hook
(skipped without GF_CUE or the kit). Not yet run: written while the bench was someone else's."""

import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE))
from kit import kit  # noqa: E402
import lsharness  # noqa: E402
import mkdisc  # noqa: E402
import mkgf  # noqa: E402

CUE = os.environ.get("GF_CUE")
RUNS = 6000                         # the title, both tanks in, the first stage under fire, a continue
ONLINE, RETAIL = b"GUARDF_ON", b"GUARD_FORCE"
BLOCK, BLOCK_N = 0x0600406C, 0x1C8  # the save's third part: five score tables and the options
MARK = 0                            # the first table's top score: a value the game only shows
SOFT_RESET = 0x06058380             # the vblank's A+B+C+Start result, ORed in
PAD_WORDS = 0x0605426C
HARNESS = HERE / "build-harness"


def sym():
    return {l.split()[2]: int(l.split()[0], 16) for l in (HARNESS / "hook.sym").read_text().splitlines()
            if len(l.split()) == 3}


def stock_kernel(cue):
    t = mkdisc.Track(Path(cue).parent / mkdisc.parse_cue(Path(cue))[0])
    p = t.user(16)
    root = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
    return t.extent(*mkdisc.find(t, *root, "KERNEL.BIN")[2:4])


def gf_save(block, mark, name=ONLINE):
    """block with the mark set, as the kernel's save (mkgf.save_image: sum, version, block) in a BupDir."""
    b = bytearray(block)
    b[MARK:MARK + 4] = mark
    data = mkgf.save_image(b)
    return mkdisc.bup_dir(name.decode(), "GUARDIAN", data) + data


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HARNESS / "hook.bin").exists(),
                     "needs GF_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("gf", CUE, tempfile.mkdtemp(prefix="gf-plain-"))
        cls.sym = sym()
        cls.fresh_block = mkgf.fresh_block(stock_kernel(CUE))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run(self):
        st = lsharness.run("gf", self.cue, "--runs", 1500, "--delay", 20, "--scripted", "--shots", 500)
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("gf", self.cue, "--runs", 1500, "--rare", "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        unchanged = st["pads_checked"] - st["changed"]
        self.assertLessEqual(st["packets"], st["changed"] + unchanged // lsharness.sb.LS_UPK + 16)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("gf", self.cue, "--runs", 1500, "--jitter", 0.2, "--window", 2, "--delay", 8, "--scripted")
        self.check(st, 1500)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py GF_LOGIC: the shared block, the kernel's data and bss, the overlay) is equal at
        every run. The stage's character stream and sound loads finish at each console's own CD time."""
        a = lsharness.run("gf", self.cue, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("gf", self.cue, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_a_session_reads_the_records_through_the_hook(self):
        """hook_per holds the session's records, and P1 and P2 are records 0 and 1 (0x06048A0C) once the title's
        scene init has assigned them."""
        st = lsharness.run("gf", self.cue, "--runs", 600, "--scripted", "--peek", "%08X:4" % self.sym["_hook_per"],
                           "--peek", "06048A0C:8")
        rec = int(st["peek_%08x" % self.sym["_hook_per"]], 16)
        self.assertTrue(self.sym["_G"] < rec < self.sym["_bss_end"])
        self.assertEqual(st["peek_06048a0c"], "0000000000000001")

    def test_the_hook_survives_play_in_the_ip(self):
        """After a stage, the image at 0x060032C0 is still the build's (no literal points there; the stage's loads
        do not reach it)."""
        img = (HARNESS / "hook.bin").read_bytes()
        st = lsharness.run("gf", self.cue, "--runs", RUNS, "--scripted", "--peek", "%08X:%d" % (mkgf.HOOK_BASE, len(img)))
        self.check(st)
        self.assertEqual(bytes.fromhex(st["peek_%08x" % mkgf.HOOK_BASE]), img)

    def test_abc_start_does_not_reset_in_a_session(self):
        """This console holds Start A B C for 30 runs (stock: the vblank sets the soft reset): no reset, the session
        plays on."""
        st = lsharness.run("gf", self.cue, "--runs", 2500, "--local-abcs-at", 2000, "--peek", "%08X:1" % SOFT_RESET)
        self.assertGreaterEqual(st["run"], 2500)
        self.assertEqual(st["peek_%08x" % SOFT_RESET], "00")

    def boot(self, save, bup, own, out):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("gf", self.cue, "--runs", 300, "--idle", "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (BLOCK, BLOCK_N), out=out)

    def test_a_host_with_no_online_save_starts_from_the_kernels_defaults(self):
        """A host with no GUARDF_ON (and a retail save the online disc must not read): every console's block is
        0x0602FB3C's, and the retail file is untouched."""
        d = tempfile.mkdtemp(prefix="gf-save-")
        retail = gf_save(self.fresh_block, b"RETL", RETAIL)
        bup = lsharness.bup_image([retail])
        st = self.boot(b"", bup, True, d)
        self.assertEqual(bytes.fromhex(st["peek_%08x" % BLOCK]), self.fresh_block)
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))

    def test_every_console_plays_the_hosts_save(self):
        """The host's 464 bytes reach the kernel's load, own or not."""
        host, mine = gf_save(self.fresh_block, b"HOST"), gf_save(self.fresh_block, b"MINE")
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="gf-save-")
            st = self.boot(host, lsharness.bup_image([mine]), own, d)
            self.assertEqual(bytes.fromhex(st["peek_%08x" % BLOCK])[MARK:MARK + 4], b"HOST", own)

    def test_only_the_host_writes_its_backup_ram(self):
        """A guest's backup RAM is byte for byte what it was; the host's holds only the session's save as GUARDF_ON
        if the game wrote; the retail file is never touched."""
        retail = gf_save(self.fresh_block, b"RETL", RETAIL)
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="gf-save-")
            bup = lsharness.bup_image([gf_save(self.fresh_block, b"MINE"), retail])
            self.boot(gf_save(self.fresh_block, b"HOST"), bup, own, d)
            after = Path(d, "bup-after.bin").read_bytes()
            if own:
                self.assertIn(lsharness.bup_file(after, ONLINE)[8 + MARK:8 + MARK + 4], (b"HOST", b"MINE"))
                self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
            else:
                self.assertEqual(after, bup)

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session: a console holding only the retail save boots the online disc, which neither reads it nor
        writes it."""
        retail = gf_save(self.fresh_block, b"RETL", RETAIL)
        bup = lsharness.bup_image([retail])
        d = tempfile.mkdtemp(prefix="gf-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("gf", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (BLOCK, BLOCK_N), "--peek", "%08X:4" % PAD_WORDS, out=d)
        self.assertNotEqual(bytes.fromhex(st["peek_%08x" % BLOCK])[MARK:MARK + 4], b"RETL")
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))


if __name__ == "__main__":
    unittest.main()
