#!/usr/bin/env python3
"""The hook in Beetle (harness.py, one process per run): ten seats reach a ten-player battle, no seat count freezes.

  HARNESS=1 ./build.sh && BOMB_CUE="Saturn Bomberman (USA) (1S).cue" /usr/bin/python3 -m unittest -v test_hook
(a few minutes; skipped without BOMB_CUE or the kit)"""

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
sys.path.insert(0, str(HERE.parent.parent / "helper"))
import sbhelper as sb  # noqa: E402

CUE = os.environ.get("BOMB_CUE")
PY = kit() / ".venv" / "bin" / "python"
SETUP = 0x060C1235          # setup screen, players 9-12 at 2 bits each (1: MAN); harness.py peeks it there
PAD_TYPES = "00" * 10 + "f0f0"
# work RAM high offsets: game clocks a round started at another run would move, and the RNG
CLOCKS = (("battle step count 0x060C0630", 0xC0630, 4), ("battle clock 0x060C1002", 0xC1002, 2),
          ("bombers' counts 0x060C06C4", 0xC06C4, 0x24), ("RNG 0x060BF4F4", 0xBF4F4, 224))
MODE = 0x060C17DA           # story players at +1, game mode at +2 (1 Normal, 2 Battle)
BUP_CFG = 0x060C16A0        # BUP_Init's device list as the game keeps it (internal, cartridge, serial)
# START, GAME MODE, NORMAL GAME, 2 PLAYER GAME, then both players walk and bomb through stage 1-1
STORY = ("w:600 p:start w:200 p:a w:200 p:a w:200 p:down w:30 p:a w:900 m:play run:2400 peek:%08X:4 peek:%08X:12"
         % (MODE, BUP_CFG))


def checks(out):
    return dict(json.loads(Path(out, "checks.json").read_text()))


def relay_of(a, b):
    """The helper's own verdict on two consoles' checks (LsRelay.put_hash, the hooks checking in parts)."""
    r = sb.LsRelay(2, 4, clock=lambda: 0.0)
    r.parts = True
    for f in sorted(set(a) & set(b)):
        r.next = f + 1
        r.put_hash(0, f, a[f])
        r.put_hash(1, f, b[f])
    return r


_player = []


def player():
    """A player whose drive reads ahead (frozen often in the round start's stream wait): its run and bundles."""
    if not _player:
        a = tempfile.mkdtemp(prefix="bomb-hook-")
        rec = os.path.join(a, "bundles.json")
        st, _ = harness(10, None, "--stall-wait", "240", "--stall-every", "16", "--snap", "4000", "--record", rec,
                        out=a)
        _player.extend((st, a, rec))
    return _player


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
        """A watcher plays the player's bundles without its drive's help, so it is released while its own stream still
        loads. Its step holds until the stream is done; at run 4000 its game clocks and RNG equal the player's, and
        every check the helper took agrees."""
        st, a, rec = player()
        b = tempfile.mkdtemp(prefix="bomb-hook-")
        wt, _ = harness(10, "run:4100", "--replay", rec, "--snap", "4000", out=b)
        self.assertIsNotNone(st["syncs"][0][1])            # the player was ready, then released
        self.assertIsNone(wt["syncs"][0][1])                # the watcher was released before it was ready
        ram = [Path(d, "snap-4000.bin").read_bytes() for d in (a, b)]
        for name, at, n in CLOCKS:
            self.assertEqual(ram[0][at:at + n].hex(), ram[1][at:at + n].hex(), name)
        self.assertGreater(wt["syncs"][0][2], 0)            # by holding its step
        r = relay_of(checks(a), checks(b))
        self.assertEqual((r.desync, r.hints), (0, 0), r.parts_text())

    def test_a_watcher_out_of_step_fails_the_check(self):
        """The same watcher with its battle step count one ahead from run 3500: the helper's check says so, by the
        clock part, though the RNG part agrees."""
        _, a, rec = player()
        b = tempfile.mkdtemp(prefix="bomb-hook-")
        harness(10, "run:3500 add:060C0630:1 run:4100", "--replay", rec, out=b)
        r = relay_of(checks(a), checks(b))
        self.assertGreater(r.desync, 0)
        self.assertIn("fields", r.part_first)
        self.assertGreaterEqual(r.part_first["fields"][0], 3500)
        self.assertNotIn("state", r.part_first)

    def test_story_mode_is_two_player_co_op_and_reads_no_saves(self):
        st, peeks = harness(2, STORY)
        self.assertEqual(peeks["%08x" % MODE][2:6], "0201")            # Normal Game, two players: seat 2 is player 2
        self.assertEqual(peeks["%08x" % BUP_CFG], "00" * 12)            # no backup device: every console starts alike
        self.assertGreaterEqual(st["run"], 2400)
        self.assertEqual((st["rx_bad"], st["up_bad"]), (0, 0))

    def test_story_on_a_watcher_matches_the_player(self):
        """Story mode recorded by a console whose drive reads ahead, replayed by one that waits on its own: at run
        2300 the RNG, which story's enemies draw from, and the game's clocks are the same on both."""
        a, b = tempfile.mkdtemp(prefix="bomb-hook-"), tempfile.mkdtemp(prefix="bomb-hook-")
        rec = os.path.join(a, "bundles.json")
        harness(2, STORY, "--stall-wait", "240", "--stall-every", "16", "--snap", "2300", "--record", rec, out=a)
        wt, peeks = harness(2, "run:2400 peek:%08X:4" % MODE, "--replay", rec, "--snap", "2300", out=b)
        self.assertEqual(peeks["%08x" % MODE][2:6], "0201")
        ram = [Path(d, "snap-2300.bin").read_bytes() for d in (a, b)]
        for name, at, n in CLOCKS:
            self.assertEqual(ram[0][at:at + n].hex(), ram[1][at:at + n].hex(), name)
        self.assertEqual(relay_of(checks(a), checks(b)).desync, 0)      # the stream state may differ: a hint only

    def test_a_seat_empty_at_the_start_is_an_empty_connector(self):
        st, _ = harness(3, "w:1200", "--absent", "2")
        self.assertEqual((st["absent"], st["types"]), (0x2, "00f000" + "f0" * 9))


if __name__ == "__main__":
    unittest.main()
