#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && WH_CUE="Winter Heat (USA).cue" /usr/bin/python3 -m unittest -v test_hook
(about 25 minutes; skipped without WH_CUE or the kit)."""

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

CUE = os.environ.get("WH_CUE")
RUNS = 6000                         # title, 11 EVENT HEAT, four joins, speed skiing's two heats, ski jumping
ONLINE, RETAIL = b"WINTERHT_ON", b"WINTER_HEAT"
IMAGE = 0x06060230                  # the game's save image, 0x8C8 bytes: CRC, size, "W_HT0.3", options, records
MARK = 0x2D0                        # the first event's first record: a mark the game only shows


def wh_save(data, mark):
    """data with the record mark set and the game's CRC (0x0602637A: CRC-16 0x8408 reflected over +0x10-0x8A7, then
    complemented) fixed, as a BupDir and data."""
    d = bytearray(data)
    d[MARK:MARK + 4] = mark
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = c >> 1 ^ 0x8408 if c & 1 else c >> 1
        table.append(c)
    crc = 0xFFFF
    for b in d[0x10:0x8A8]:
        crc = crc >> 8 ^ table[(crc ^ b) & 0xFF]
    d[0:2] = (~crc & 0xFFFF).to_bytes(2, "big")
    return mkdisc.bup_dir(ONLINE.decode(), "SegaSports", bytes(d)) + bytes(d)


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs WH_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("wh", CUE, tempfile.mkdtemp(prefix="wh-plain-"))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_four_seats_join(self):
        st = lsharness.run("wh", self.cue, "--seats", 4, "--runs", 1500, "--delay", 20, "--scripted",
                           "--peek", "060631A8:4")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertLessEqual(st["ring_max"], 3 * lsharness.sb.LS_FIFO)     # nothing streamed ahead into a load (#38)
        self.assertEqual(st["peek_060631a8"], "00010203")       # players 1-4 on the tap's connectors 1-4

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("wh", self.cue, "--seats", 3, "--runs", 1500, "--rare", "--scripted")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        unchanged = st["pads_checked"] - st["changed"]      # a rare line saves only these: a changed pad always goes
        self.assertLessEqual(st["packets"], st["changed"] + unchanged // lsharness.sb.LS_UPK + 16)    # #38, as in #39

    def test_the_title_waits_for_start(self):
        """No pad pressed for 3000 runs (stock: the attract demo when the countdown reaches 0x100000, which restarts
        it): the countdown runs past it and the title is still up."""
        st = lsharness.run("wh", self.cue, "--seats", 2, "--runs", 3000, "--idle", "--peek", "06061DC8:4",
                           "--peek", "060601B6:2")
        self.assertGreater(int(st["peek_06061dc8"], 16), 0x100000)
        self.assertEqual(st["peek_060601b6"], "0001")

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py WH_LOGIC) is equal at every run."""
        a = lsharness.run("wh", self.cue, "--seats", 4, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("wh", self.cue, "--seats", 4, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])


    def boot(self, save, bup, own, out):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("wh", self.cue, "--seats", 2, "--runs", 300, "--idle", "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, 0x8C8), out=out)

    def fresh(self):
        """A host with no online save (and a retail one the online disc must not read): every console plays the
        game's own fresh save, and the host's console writes it as WINTERHT_ON at boot."""
        if not hasattr(Hook, "_fresh"):
            d = tempfile.mkdtemp(prefix="wh-save-")
            retail = wh_save(bytes(0x8C8), b"RETL")
            st = self.boot(b"", lsharness.bup_image([retail[:12].replace(ONLINE, RETAIL) + retail[12:]]), True, d)
            Hook._fresh = st, Path(d, "bup-before.bin").read_bytes(), Path(d, "bup-after.bin").read_bytes()
        return Hook._fresh

    def test_a_host_with_no_online_save_starts_fresh_and_keeps_it(self):
        st, before, after = self.fresh()
        image = bytes.fromhex(st["peek_%08x" % IMAGE])
        self.assertEqual(image[2:12], b"\x08\xc8W_HT0.3\0")       # the game's own fresh save, made in RAM
        self.assertNotEqual(image[MARK:MARK + 4], b"RETL")         # not the retail file's
        self.assertEqual(lsharness.bup_file(after, ONLINE), image) # the host's console wrote it, as WINTERHT_ON
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(before, RETAIL))

    def test_every_console_plays_the_hosts_save(self):
        fresh = bytes.fromhex(self.fresh()[0]["peek_%08x" % IMAGE])
        host, mine = wh_save(fresh, b"HOST"), wh_save(fresh, b"MINE")
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="wh-save-")
            st = self.boot(host, lsharness.bup_image([mine]), own, d)
            self.assertEqual(bytes.fromhex(st["peek_%08x" % IMAGE])[MARK:MARK + 4], b"HOST", own)

    def test_only_the_host_writes_its_backup_ram(self):
        """The game writes its save at every boot: the host's console writes it to its own WINTERHT_ON; a guest's
        backup RAM is byte for byte what it was; the retail file is never touched."""
        fresh = bytes.fromhex(self.fresh()[0]["peek_%08x" % IMAGE])
        retail = wh_save(fresh, b"RETL")
        retail = retail[:12].replace(ONLINE, RETAIL) + retail[12:]
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="wh-save-")
            bup = lsharness.bup_image([wh_save(fresh, b"MINE"), retail])
            self.boot(wh_save(fresh, b"HOST"), bup, own, d)
            after = Path(d, "bup-after.bin").read_bytes()
            if own:
                self.assertEqual(lsharness.bup_file(after, ONLINE)[MARK:MARK + 4], b"HOST")
                self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
            else:
                self.assertEqual(after, bup)

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session: a console holding only the retail save boots the online disc, which neither reads it (the
        game makes its fresh save) nor writes it (the fresh save goes to WINTERHT_ON)."""
        fresh = bytes.fromhex(self.fresh()[0]["peek_%08x" % IMAGE])
        retail = wh_save(fresh, b"RETL")
        bup = lsharness.bup_image([retail[:12].replace(ONLINE, RETAIL) + retail[12:]])
        d = tempfile.mkdtemp(prefix="wh-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("wh", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, 0x8C8), out=d)
        self.assertNotEqual(bytes.fromhex(st["peek_%08x" % IMAGE])[MARK:MARK + 4], b"RETL")
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
        self.assertIsNotNone(lsharness.bup_file(after, ONLINE))


if __name__ == "__main__":
    unittest.main()
