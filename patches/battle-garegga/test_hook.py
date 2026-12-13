#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && ./build.sh && BGG_CUE="Battle Garegga (Japan).cue" /usr/bin/python3 -m unittest -v test_hook
(skipped without BGG_CUE or the kit). Not yet run: written before the bench was free."""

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
import mkbgg  # noqa: E402

CUE = os.environ.get("BGG_CUE")
RUNS = 6000                         # the title, both planes in, the first stage under fire, a continue
ONLINE, RETAIL = b"GAREGGA_ON", b"B_GAREGGA__"
IMAGE, SIZE = 0x060C6000, 0x14D0    # the game's save image: counter, sum, "GAREGGA", score tables, options
MARK = 0x10                         # the first table's top score: a value the game only shows
RESET = 0x0601A860                  # the A+B+C+Start request (0x0601CA14)
BODY = 0x002FE000
HARNESS = HERE / "build-harness"


def sym():
    return {l.split()[2]: int(l.split()[0], 16) for l in (HARNESS / "hook.sym").read_text().splitlines()
            if len(l.split()) == 3}


def bgg_save(data, mark, name=ONLINE):
    """data with the mark set and the game's checks kept (0x0601C330: a 16-bit sum of the signed bytes +0x10-0x14BF at
    +2 and +0x14CC; the counter at +0 and +0x14CE), as a BupDir and data."""
    d = bytearray(data)
    d[MARK:MARK + 4] = mark
    s = sum(b - 256 if b & 0x80 else b for b in d[0x10:0x14C0]) & 0xFFFF
    d[2:4] = d[0x14CC:0x14CE] = s.to_bytes(2, "big")
    d[0x14CE:0x14D0] = d[0:2]
    return mkdisc.bup_dir(name.decode(), "GAREGGA", bytes(d)) + bytes(d)


def patched_game(cue):
    """00GR.BIN as the plain disc carries it (mkbgg.py patched)."""
    t = mkdisc.Track(Path(cue).parent / mkdisc.parse_cue(Path(cue))[0])
    p = t.user(16)
    root = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
    return t.extent(*mkdisc.find(t, *root, "00GR.BIN")[2:4])


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HARNESS / "hook.bin").exists(),
                     "needs BGG_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("bgg", CUE, tempfile.mkdtemp(prefix="bgg-plain-"))
        cls.sym = sym()

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run(self):
        st = lsharness.run("bgg", self.cue, "--runs", 1500, "--delay", 20, "--scripted", "--shots", 500)
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("bgg", self.cue, "--runs", 1500, "--rare", "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        unchanged = st["pads_checked"] - st["changed"]
        self.assertLessEqual(st["packets"], st["changed"] + unchanged // lsharness.sb.LS_UPK + 16)

    def test_a_wait_ends_with_a_packet_for_its_run(self):
        st = lsharness.run("bgg", self.cue, "--runs", 1500, "--jitter", 0.2, "--window", 2, "--delay", 8, "--scripted")
        self.check(st, 1500)
        self.assertGreater(st["aux"]["stalls"], 100)
        self.assertGreaterEqual(st["wait_ends"], st["aux"]["stalls"] * 9 // 10)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py BGG_LOGIC: 68000 registers, arcade work RAM, the shell's variables with the
        random pool) is equal at every run. The pool is the case: stock, the vblank wait stirs it with CPU timing."""
        a = lsharness.run("bgg", self.cue, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("bgg", self.cue, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_a_session_patches_the_stir_the_burner_and_the_reset_check(self):
        st = lsharness.run("bgg", self.cue, "--runs", 600, "--scripted", "--peek", "0601BAF4:2", "--peek", "0602A100:4",
                           "--peek", "0601C6E4:4")
        self.assertEqual(st["peek_0601baf4"], "0009")
        self.assertEqual(int(st["peek_0602a100"], 16), self.sym["_hook_one"])
        self.assertEqual(int(st["peek_0601c6e4"], 16), self.sym["_hook_nop"])

    def test_the_body_survives_play_in_low_ram(self):
        """After a stage (the layer copy writes 0x06003000-0x06003FFF in NORMAL A), the body at 0x002FE000 is still
        the build's."""
        body = (HARNESS / "hook.bin").read_bytes()[self.sym["_body_lma"] - mkbgg.HOOK_BASE:]
        st = lsharness.run("bgg", self.cue, "--runs", RUNS, "--scripted", "--peek", "%08X:%d" % (BODY, len(body)))
        self.check(st)
        self.assertEqual(bytes.fromhex(st["peek_%08x" % BODY]), body)

    def test_abc_start_does_not_reset_in_a_session(self):
        """This console holds Start A B C for 30 runs (stock: the request, back to the title): no request, the session
        plays on."""
        st = lsharness.run("bgg", self.cue, "--runs", 2500, "--local-abcs-at", 2000, "--peek", "%08X:2" % RESET)
        self.assertGreaterEqual(st["run"], 2500)
        self.assertEqual(st["peek_%08x" % RESET], "0000")

    def boot(self, save, bup, own, out):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("bgg", self.cue, "--runs", 300, "--idle", "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE), out=out)

    def fresh(self):
        """A host with no online save (and a retail one the online disc must not read): every console builds the
        game's own fresh save, unlocked by the disc, which the host's console writes as GAREGGA_ON at boot."""
        if not hasattr(Hook, "_fresh"):
            d = tempfile.mkdtemp(prefix="bgg-save-")
            image = bytearray(SIZE)
            image[4:11] = b"GAREGGA"
            retail = bgg_save(image, b"RETL", RETAIL)
            st = self.boot(b"", lsharness.bup_image([retail]), True, d)
            Hook._fresh = st, Path(d, "bup-before.bin").read_bytes(), Path(d, "bup-after.bin").read_bytes()
        return Hook._fresh

    def test_a_host_with_no_online_save_starts_fresh_unlocked_and_keeps_it(self):
        st, before, after = self.fresh()
        image = bytes.fromhex(st["peek_%08x" % IMAGE])
        self.assertEqual(image, mkbgg.fresh_image(patched_game(self.cue)))     # the game built mkbgg.py's image
        opts = struct.unpack(">93I", image[0x1330:0x1330 + 372])
        self.assertEqual([opts[i] for i, _, _ in mkbgg.UNLOCKS], [new for _, _, new in mkbgg.UNLOCKS])
        self.assertEqual(lsharness.bup_file(after, ONLINE), image)     # the host's console wrote it, as GAREGGA_ON
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(before, RETAIL))

    def test_every_console_plays_the_hosts_save(self):
        """The host's 5,328 bytes reach the game's one Read from where they were staged, own or not."""
        fresh = bytes.fromhex(self.fresh()[0]["peek_%08x" % IMAGE])
        host, mine = bgg_save(fresh, b"HOST"), bgg_save(fresh, b"MINE")
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="bgg-save-")
            st = self.boot(host, lsharness.bup_image([mine]), own, d)
            self.assertEqual(bytes.fromhex(st["peek_%08x" % IMAGE])[MARK:MARK + 4], b"HOST", own)

    def test_only_the_host_writes_its_backup_ram(self):
        """A guest's backup RAM is byte for byte what it was; the host's gets the session's save as GAREGGA_ON when
        the game writes; the retail file is never touched."""
        fresh = bytes.fromhex(self.fresh()[0]["peek_%08x" % IMAGE])
        retail = bgg_save(fresh, b"RETL", RETAIL)
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="bgg-save-")
            bup = lsharness.bup_image([bgg_save(fresh, b"MINE"), retail])
            self.boot(bgg_save(fresh, b"HOST"), bup, own, d)
            after = Path(d, "bup-after.bin").read_bytes()
            if own:
                self.assertIn(lsharness.bup_file(after, ONLINE)[MARK:MARK + 4], (b"HOST", b"MINE"))
                self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
            else:
                self.assertEqual(after, bup)

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session: a console holding only the retail save boots the online disc, which neither reads it nor
        writes it (its fresh, unlocked save goes to GAREGGA_ON)."""
        fresh = bytes.fromhex(self.fresh()[0]["peek_%08x" % IMAGE])
        retail = bgg_save(fresh, b"RETL", RETAIL)
        bup = lsharness.bup_image([retail])
        d = tempfile.mkdtemp(prefix="bgg-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("bgg", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        self.assertNotEqual(bytes.fromhex(st["peek_%08x" % IMAGE])[MARK:MARK + 4], b"RETL")
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
        self.assertIsNotNone(lsharness.bup_file(after, ONLINE))


if __name__ == "__main__":
    unittest.main()
