#!/usr/bin/env python3
"""The hook in Beetle against the helper's own feed and relay (rig/lsharness.py, one process per run).

  HARNESS=1 ./build.sh && DT_CUE="Duke Nukem 3D (USA).cue" /usr/bin/python3 -m unittest -v test_hook
(about 10 minutes; skipped without DT_CUE or the kit)."""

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

CUE = os.environ.get("DT_CUE")
RUNS = 3000                         # the title, PLAY GAME, seven joins, names, a battle with shots and hits
ONLINE, RETAIL = b"DEATHTNK_ON", b"_DEATHTANK_"
IMAGE, SIZE = 0x0603CC74, 0xC80     # the stats: 100 records of 32 bytes, a name at +20 (0: an empty record)
GAME_END_RUNS = 9000                # the script's seats self-destruct every third period: FINAL RESULTS by 7500
COPY = 0x060FE000 + 44              # hook.c LS_SAVE_AT's data: what the game's last Write gave ls_bup


def dt_save(name, data=bytes(SIZE)):
    """data with record 0 named name, as a BupDir and data."""
    d = bytearray(data)
    d[20:32] = name.ljust(12, b"\0")
    return mkdisc.bup_dir(ONLINE.decode(), "stats", bytes(d)) + bytes(d)


def retail(save):
    return RETAIL + save[11:]


@unittest.skipUnless(CUE and (kit() / ".venv/bin/python").exists() and (HERE / "build-harness/hook.bin").exists(),
                     "needs DT_CUE, the kit and HARNESS=1 ./build.sh")
class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cue = lsharness.plain_disc("dt", CUE, tempfile.mkdtemp(prefix="dt-plain-"))

    def check(self, st, runs=RUNS):
        self.assertGreaterEqual(st["run"], runs)
        self.assertEqual((st["up_bad"], st["aux"]["rx_bad"], st["naks"]), (0, 0, 0))
        self.assertGreater(st["pads_checked"], runs - 10)
        self.assertGreater(st["changed"], 30)
        self.assertEqual(st["pad_bad"], 0, st["first_bad"])     # every run's pad as the helper rebuilt it

    def test_a_fast_line_sends_every_run_and_seven_seats_join(self):
        st = lsharness.run("dt", self.cue, "--seats", 7, "--runs", 1500, "--delay", 20, "--peek", "0603E988:1")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and st["every"])
        self.assertEqual(st["queue"], 32)
        self.assertLess(st["aux"]["stalls"], 10)
        self.assertEqual(st["peek_0603e988"], "07")             # the game's pad count: two taps, seats 1-7

    def test_a_slow_line_sends_rarely_and_loses_no_pad(self):
        st = lsharness.run("dt", self.cue, "--seats", 3, "--runs", 1500, "--rare")
        self.check(st, 1500)
        self.assertTrue(st["v3"] and not st["every"])
        self.assertLess(st["packets"], 1500 // 2)

    def test_two_consoles_play_alike_whatever_their_timing(self):
        """The same bundles, one console on time and one with CPU cache emulation off, stalled 40% of fields: the
        game's state (rig/lsharness.py DT_LOGIC) is equal at every run."""
        a = lsharness.run("dt", self.cue, "--seats", 7, "--runs", RUNS, "--scripted", "--logic")
        b = lsharness.run("dt", self.cue, "--seats", 7, "--runs", RUNS, "--scripted", "--logic", "--cache", "data_only",
                          "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertGreater(b["aux"]["stalls"], 200)
        self.assertEqual(a["logic_runs"], b["logic_runs"])
        self.assertGreaterEqual(a["logic_runs"], RUNS - 2)
        bad = [r for r, (x, y) in enumerate(zip(a["logic"], b["logic"])) if x != y]
        self.assertEqual(bad, [], "first differing runs %s" % bad[:5])

    def test_the_title_takes_start_at_the_same_run_whatever_the_cd(self):
        """Unheld runs (a hold spends a field per step, which lines CD time up differently): the console with fewer
        fields per step must still leave the title on the same run, so rand()'s index matches 1500 runs in."""
        a = lsharness.run("dt", self.cue, "--seats", 2, "--runs", 1500, "--scripted", "--peek", "06031F3C:4")
        b = lsharness.run("dt", self.cue, "--seats", 2, "--runs", 1500, "--scripted", "--peek", "06031F3C:4",
                          "--cache", "data_only", "--jitter", 0.4, "--window", 2, "--seed", 11)
        self.assertEqual(a["peek_06031f3c"], b["peek_06031f3c"])

    def boot(self, save, bup, own, out, runs=300, *extra):
        Path(out, "host.sav").write_bytes(lsharness.sav1(save, own))
        Path(out, "bup-before.bin").write_bytes(bup)
        return lsharness.run("dt", self.cue, "--seats", 2, "--runs", runs, "--save", Path(out, "host.sav"),
                             "--bup", Path(out, "bup-before.bin"), "--peek", "%08X:%d" % (IMAGE, SIZE),
                             "--peek", "%08X:%d" % (COPY, SIZE), *(extra or ("--idle",)), out=out)

    def image(self, st):
        return bytes.fromhex(st["peek_%08x" % IMAGE])

    def test_a_host_with_no_online_save_starts_fresh_and_only_the_host_keeps_it(self):
        """The boot finds no DEATHTNK_ON in the session and makes the empty stats, which the host's console writes;
        a guest's backup RAM is byte for byte what it was, and the retail file is never read or written."""
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="dt-save-")
            bup = lsharness.bup_image([retail(dt_save(b"RETL"))])
            st = self.boot(b"", bup, own, d)
            self.assertEqual(self.image(st), bytes(SIZE), own)
            after = Path(d, "bup-after.bin").read_bytes()
            if own:
                self.assertEqual(lsharness.bup_file(after, ONLINE), bytes(SIZE))
                self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
            else:
                self.assertEqual(after, bup)

    def test_every_console_plays_the_hosts_save(self):
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="dt-save-")
            st = self.boot(dt_save(b"HOST"), lsharness.bup_image([dt_save(b"MINE")]), own, d)
            self.assertEqual(self.image(st)[20:24], b"HOST", own)

    def test_only_the_host_writes_a_finished_games_stats(self):
        """A scripted game to its end: the stats change (a game was saved); the host's console writes them to its own
        DEATHTNK_ON; a guest's backup RAM is byte for byte what it was."""
        host = dt_save(b"HOST")
        for own in (True, False):
            d = tempfile.mkdtemp(prefix="dt-save-")
            bup = lsharness.bup_image([dt_save(b"MINE"), retail(dt_save(b"RETL"))])
            st = self.boot(host, bup, own, d, GAME_END_RUNS, "--scripted")
            image = self.image(st)
            self.assertNotEqual(image, host[36:])
            self.assertEqual(bytes.fromhex(st["peek_%08x" % COPY]), image, "no game saved in %d runs" % GAME_END_RUNS)
            after = Path(d, "bup-after.bin").read_bytes()
            if own:
                self.assertEqual(lsharness.bup_file(after, ONLINE), image)
                self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
            else:
                self.assertEqual(after, bup)

    def test_offline_the_disc_keeps_its_own_save_only(self):
        """No session: a console holding only the retail save boots the online disc, which neither reads it (the
        stats start empty) nor writes it (the empty stats go to DEATHTNK_ON)."""
        bup = lsharness.bup_image([retail(dt_save(b"RETL"))])
        d = tempfile.mkdtemp(prefix="dt-save-")
        Path(d, "bup-before.bin").write_bytes(bup)
        st = lsharness.run("dt", self.cue, "--offline", 1800, "--bup", Path(d, "bup-before.bin"),
                           "--peek", "%08X:%d" % (IMAGE, SIZE), out=d)
        self.assertEqual(self.image(st), bytes(SIZE))
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(lsharness.bup_file(after, RETAIL), lsharness.bup_file(bup, RETAIL))
        self.assertEqual(lsharness.bup_file(after, ONLINE), bytes(SIZE))


if __name__ == "__main__":
    unittest.main()
