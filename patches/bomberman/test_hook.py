#!/usr/bin/env python3
"""The hook in Beetle (harness.py, one process per run): ten seats reach a ten-player battle, no seat count freezes.

  HARNESS=1 ./build.sh && BOMB_CUE="Saturn Bomberman (USA) (1S).cue" /usr/bin/python3 -m unittest -v test_hook
(about 6 minutes; skipped without BOMB_CUE or the kit)"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "rig"))
from kit import kit  # noqa: E402

CUE = os.environ.get("BOMB_CUE")
PY = kit() / ".venv" / "bin" / "python"
SETUP = 0x060C1235          # setup screen, players 9-12 at 2 bits each (1: MAN); harness.py peeks it there
PAD_TYPES = "00" * 10 + "f0f0"
# work RAM high offsets: game clocks a round started at another run would move, and the RNG
CLOCKS = (("battle step count 0x060C0630", 0xC0630, 4), ("battle clock 0x060C1002", 0xC1002, 2),
          ("bombers' counts 0x060C06C4", 0xC06C4, 0x24), ("RNG 0x060BF4F4", 0xBF4F4, 224))


def harness(seats, prog=None, *extra, out=None):
    out = out or tempfile.mkdtemp(prefix="bomb-hook-")
    r = subprocess.run([str(PY), str(HERE / "harness.py"), CUE, out, "--seats", str(seats)] +
                       (["--prog", prog] if prog else []) + list(extra), capture_output=True, text=True, timeout=1200)
    lines = r.stdout.splitlines()
    peeks = dict((l.split()[0].lower(), l.split()[1]) for l in lines if l[:2] == "06")
    return json.loads(lines[-1]), peeks


@unittest.skipUnless(CUE and PY.exists() and (HERE / "build-harness" / "hook.bin").exists(), "needs BOMB_CUE and the kit")
class Hook(unittest.TestCase):
    def test_ten_seats_reach_a_ten_player_battle(self):
        st, peeks = harness(10)                             # the default program: title to a Wide-stage battle
        self.assertEqual(st["seats"], 10)
        self.assertEqual(st["types"], PAD_TYPES)            # two six-player taps, slots 11 and 12 empty, as SBL reads
        self.assertEqual(st["count"], 12)
        self.assertEqual(peeks["%08x" % SETUP], "55")       # players 9 and 10 MAN
        self.assertGreater(st["run"], 4400)                 # still stepping in the battle: no freeze
        self.assertEqual((st["rx_bad"], st["up_bad"]), (0, 0))
        self.assertTrue(st["v3"] and st["every"])           # took LS_RATE: A4, a packet every run, LEAD
        self.assertGreaterEqual(st["packets"], st["run"])
        self.assertIsNotNone(st["spare"])

    def test_no_seat_count_freezes_before_the_title(self):
        for seats in (1, 9):
            st, _ = harness(seats, "w:3000")
            self.assertEqual(st["seats"], seats)
            self.assertGreater(st["run"], 2400, "%d seats" % seats)

    def test_a_stall_in_the_pad_read_sends_the_sync_pad_and_no_hash(self):
        # a slower console at every sync point; a delay past the hook's unchanged-pad interval (helper LS_UPK)
        st, _ = harness(10, None, "--jitter", "0.3", "--slow", "60", "--delay", "8")
        self.assertGreater(st["ready_stalls"], 0)
        self.assertEqual(st["ready_bad"], 0)
        self.assertGreater(st["hashes"], 0)
        self.assertEqual(st["hash_split"], 0)               # a hash the helper takes is the one the step computes
        self.assertGreater(st["run"], 3500)                 # a 2-bundle window counts from the last run it sent

    def test_a_watcher_released_before_its_stream_is_ready_catches_up(self):
        """A player whose drive reads ahead (frozen often in the round start's stream wait) records its bundles; a
        watcher plays them without that help, so it is released while its own stream still loads. Its step holds until
        the stream is done, and at run 3500 of the battle its game clocks and RNG equal the player's."""
        a, b = tempfile.mkdtemp(prefix="bomb-hook-"), tempfile.mkdtemp(prefix="bomb-hook-")
        rec = os.path.join(a, "bundles.json")
        st, _ = harness(10, None, "--stall-wait", "240", "--stall-every", "16", "--snap", "3500", "--record", rec, out=a)
        wt, _ = harness(10, "run:3600", "--replay", rec, "--snap", "3500", out=b)
        self.assertIsNotNone(st["syncs"][0][1])            # the player was ready, then released
        self.assertIsNone(wt["syncs"][0][1])                # the watcher was released before it was ready
        ram = [Path(d, "snap-3500.bin").read_bytes() for d in (a, b)]
        for name, at, n in CLOCKS:
            self.assertEqual(ram[0][at:at + n].hex(), ram[1][at:at + n].hex(), name)
        self.assertGreater(wt["syncs"][0][2], 0)            # by holding its step

    def test_a_seat_empty_at_the_start_is_an_empty_connector(self):
        st, _ = harness(3, "w:1200", "--absent", "2")
        self.assertEqual((st["absent"], st["types"]), (0x2, "00f000" + "f0" * 9))


if __name__ == "__main__":
    unittest.main()
