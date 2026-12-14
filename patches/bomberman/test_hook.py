#!/usr/bin/env python3
"""The hook in Beetle (harness.py, one process per run): ten seats reach a ten-player battle, no seat count freezes.

  HARNESS=1 ./build.sh && BOMB_CUE="Saturn Bomberman (USA) (1S).cue" /usr/bin/python3 -m unittest -v test_hook
(a few minutes; skipped without BOMB_CUE or the kit)"""

import json
import os
import struct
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
STORY = ("skip w:300 p:start w:200 p:a w:200 p:a w:200 p:down w:30 p:a w:900 m:play run:2400 peek:%08X:4 peek:%08X:12"
         % (MODE, BUP_CFG))


SLOTS = 0x060C17A4         # Normal Game's save (BOMBERSO_01): three (world, stage) slots, their checks, the last stage
STAGE = 0x060C179A          # the stage being played: world, stage (0-based)
# START, GAME MODE, NORMAL GAME, LOAD GAME, slot 1, 1 PLAYER GAME; five bombs at our feet (the first lands while the
# start's invincibility lasts) to GAME OVER, SAVE GAME, slot 2 (empty: no overwrite question)
SAVE_PROG = ("skip w:300 p:start w:200 p:a w:200 p:a w:600 peek:%08X:12 p:down w:30 p:a w:300 p:down w:30 p:a w:300 p:a "
             "w:1500 peek:%08X:2 " % (SLOTS, STAGE) + "p:c w:900 " * 5 +
             "p:down w:30 p:a w:300 p:down w:30 p:down w:30 p:a w:700 peek:%08X:16" % (SLOTS - 4))
SAVE_RUN = 7300             # SAVE_PROG's run as it picks slot 2 (harness.py, 2 seats)
DEFAULT = "020003000400" "090700fa" "0400"     # hook.c's DEFAULT_DATA: slots at stages 3-1, 4-1 and 5-1


def saved(peeks):
    """SAVE_PROG's last read of the slots, after GAME OVER's save."""
    return bytes.fromhex(peeks["%08x" % (SLOTS - 4)][8:])


def bomb_save(slots, last):
    """BOMBERSO_01's 12 bytes as the game writes them (0x0604FC44's checks)."""
    d = b"".join(bytes(s) for s in slots)
    total, ors, xor = sum(d) & 0xFF, 0, 0xFF
    for b in d:
        ors, xor = ors | b, xor ^ b
    return d + bytes((total, ors, 0, xor)) + bytes(last)


def bup_image(files):
    """A formatted internal backup RAM (Beetle's own) holding files [(name, data)], one 64-byte block each."""
    img = bytearray(b"BackUpRam Format" * 4 + bytes(32768 - 64))
    for k, (name, data) in enumerate(files):
        f = (2 + k) * 64
        img[f:f + 36] = (b"\x80\0\0\0" + name.ljust(11, b"\0") + b"\1" + b"NORMAL".ljust(10, b"\0") +
                         struct.pack(">IIH", 0x0100F000, len(data), 0))
        img[f + 36:f + 36 + len(data)] = data
    return bytes(img)


def bupdir(name, n):
    return name.ljust(12, b"\0") + b"NORMAL".ljust(11, b"\0") + b"\1" + struct.pack(">IIHH", 0x0100F000, n, 1, 0)


HOST = bomb_save([(1, 2), (0xFF, 0), (0xFF, 0)], (1, 2))       # slot 1 at stage 2-3
GUEST = bomb_save([(0, 1), (0xFF, 0), (0xFF, 0)], (0, 1))      # slot 1 at stage 1-2


def save_files(d, own):
    """This console's backup RAM (its own online save, and a retail save the online disc must never touch) and the
    host's save as the switchboard leaves it."""
    bup, sav = os.path.join(d, "bup-before.bin"), os.path.join(d, "host.sav")
    Path(bup).write_bytes(bup_image([(b"BOMBERSO_01", HOST if own else GUEST), (b"BOMBERSS_01", GUEST)]))
    Path(sav).write_bytes(bupdir(b"BOMBERSO_01", 12) + HOST)
    return bup, sav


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
    """A player whose drive reads ahead (frozen often in the round start's stream wait), seat 2 a console still in the
    intro movie 40 runs after it (a watcher sends no pads, so it must be out of the movie by the release): its run and
    bundles."""
    if not _player:
        a = tempfile.mkdtemp(prefix="bomb-hook-")
        rec = os.path.join(a, "bundles.json")
        st, _ = harness(10, None, "--stall-wait", "240", "--stall-every", "16", "--snap", "4000", "--record", rec,
                        "--movie-slow", "40", out=a)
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
        st, peeks = harness(10, None, "--save", "none")    # the default program: title to a Wide-stage battle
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
            st, _ = harness(seats, "skip w:3000")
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
        harness(2, STORY, "--stall-wait", "240", "--stall-every", "16", "--snap", "2300", "--record", rec,
                "--movie-slow", "40", out=a)
        wt, peeks = harness(2, "run:2400 peek:%08X:4" % MODE, "--replay", rec, "--snap", "2300", out=b)
        self.assertEqual(peeks["%08x" % MODE][2:6], "0201")
        ram = [Path(d, "snap-2300.bin").read_bytes() for d in (a, b)]
        for name, at, n in CLOCKS:
            self.assertEqual(ram[0][at:at + n].hex(), ram[1][at:at + n].hex(), name)
        self.assertEqual(relay_of(checks(a), checks(b)).desync, 0)      # the stream state may differ: a hint only

    def test_a_guest_plays_the_hosts_save_and_writes_nothing(self):
        """A guest whose own online save is at 1-2 loads the host's 2-3 from LOAD GAME, and when the game saves at
        GAME OVER its backup RAM is byte for byte what it was."""
        d = tempfile.mkdtemp(prefix="bomb-hook-")
        bup, sav = save_files(d, own=False)
        st, peeks = harness(2, SAVE_PROG, "--save", sav, "--bup", bup, out=d)
        self.assertEqual(peeks["%08x" % SLOTS], HOST.hex())             # the title read the host's save
        self.assertEqual(peeks["%08x" % STAGE], "0102")                 # its slot 1: stage 2-3's world
        self.assertEqual(saved(peeks)[:4], bytes((1, 2, 1, 2)))        # the game saved: slot 2 filled ...
        self.assertEqual(Path(d, "bup-after.bin").read_bytes(), Path(bup).read_bytes())    # ... and wrote nothing
        self.assertEqual((st["rx_bad"], st["up_bad"]), (0, 0))

    def test_the_host_writes_its_save_back_and_nothing_else(self):
        d = tempfile.mkdtemp(prefix="bomb-hook-")
        bup, sav = save_files(d, own=True)
        st, peeks = harness(2, SAVE_PROG, "--save", sav, "--own", "--bup", bup, out=d)
        self.assertEqual(peeks["%08x" % SLOTS], HOST.hex())
        new = saved(peeks)
        self.assertEqual(new[:4], bytes((1, 2, 1, 2)))                  # slot 2 now holds the stage played
        before, after = Path(bup).read_bytes(), Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(after[128 + 36:128 + 48], new)                 # BOMBERSO_01's block, by the BIOS
        self.assertEqual(after[192:256], before[192:256])               # the retail BOMBERSS_01 untouched
        self.assertEqual([i for i in range(0, 32768, 64) if after[i:i + 64] != before[i:i + 64]], [128])

    def test_the_hosts_write_does_not_split_a_guest(self):
        """The host plays to GAME OVER and saves, writing its backup RAM; a guest plays its bundles: past the save the
        two consoles' clocks and RNG agree, every check the helper took agrees, and the guest wrote nothing."""
        a, b = tempfile.mkdtemp(prefix="bomb-hook-"), tempfile.mkdtemp(prefix="bomb-hook-")
        bup_a, sav = save_files(a, own=True)
        bup_b, _ = save_files(b, own=False)
        rec = os.path.join(a, "bundles.json")
        snap = str(SAVE_RUN + 400)
        harness(2, SAVE_PROG, "--save", sav, "--own", "--bup", bup_a, "--record", rec, "--snap", snap, out=a)
        harness(2, "run:%d" % (SAVE_RUN + 450), "--save", sav, "--bup", bup_b, "--replay", rec, "--snap", snap, out=b)
        self.assertNotEqual(Path(a, "bup-after.bin").read_bytes(), Path(bup_a).read_bytes())  # the host wrote
        self.assertEqual(Path(b, "bup-after.bin").read_bytes(), Path(bup_b).read_bytes())
        ram = [Path(d, "snap-%s.bin" % snap).read_bytes() for d in (a, b)]
        self.assertEqual(ram[0][0xC17A4:0xC17A8], bytes((1, 2, 1, 2)))     # past the save
        for name, at, n in CLOCKS + (("Normal Game's save 0x060C17A4", 0xC17A4, 12),):
            self.assertEqual(ram[0][at:at + n].hex(), ram[1][at:at + n].hex(), name)
        self.assertEqual(relay_of(checks(a), checks(b)).desync, 0)

    def test_a_host_with_no_online_save_plays_the_default_and_keeps_it(self):
        """No BOMBERSO_01 on the host: every console starts from the built-in default (LOAD GAME at 3-1, 4-1 and
        5-1), and the host's console writes the file when the game saves."""
        d = tempfile.mkdtemp(prefix="bomb-hook-")
        bup = os.path.join(d, "bup-before.bin")
        Path(bup).write_bytes(bup_image([(b"BOMBERSS_01", GUEST)]))
        prog = SAVE_PROG.replace("p:a w:700", "p:a w:300 p:a w:700")    # slot 2 is full: YES, overwrite it
        st, peeks = harness(2, prog, "--save", "none", "--own", "--bup", bup, out=d)
        self.assertEqual(peeks["%08x" % SLOTS], DEFAULT)
        self.assertEqual(peeks["%08x" % STAGE], "0200")                 # slot 1 of the default: stage 3-1
        self.assertEqual(saved(peeks)[:6], bytes((2, 0, 2, 0, 4, 0)))  # slot 2 now at the stage played
        after = Path(d, "bup-after.bin").read_bytes()
        self.assertEqual(after[192 + 4:192 + 15], b"BOMBERSO_01")       # a new file in the first free block
        self.assertEqual(after[192 + 36:192 + 48], saved(peeks))
        self.assertEqual(after[128:192], Path(bup).read_bytes()[128:192])      # the retail save untouched

    def test_a_seat_empty_at_the_start_is_an_empty_connector(self):
        st, _ = harness(3, "w:1200", "--absent", "2")
        self.assertEqual((st["absent"], st["types"]), (0x2, "00f000" + "f0" * 9))


if __name__ == "__main__":
    unittest.main()
