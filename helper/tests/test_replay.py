#!/usr/bin/env python3
"""Recorded inputs (notes/design.md, *Recorded inputs*): a host's bundles to an lsrec file, and every seat fed them again in
lockstep, through LsRelay's own bundle path. /usr/bin/python3 -m unittest -v test_replay"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_e2e  # noqa: E402
import test_lockstep  # noqa: E402

sb = test_e2e.sb
BOMBERMAN = test_lockstep.BOMBERMAN


def pads(seat, salt=0):
    return lambda r: ((r // 7 + seat * 3 + salt) * 0x11) & 0x3F


def drive(relay, frames, consoles, pad):
    """Every console's pad for each pad frame in turn; the bundles in the order emitted."""
    out = []
    for f in range(frames):
        for s in consoles:
            relay.put(s, f, pad(s)(f))
        out += relay.emit()
    return [relay.bundles[f] for f in out]


class File(unittest.TestCase):
    def test_a_recording_holds_each_row_until_it_changes(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.lsrec")
            rec = sb.LsRecorder(path, 2, 2)
            rows = [bytes(4)] * 5 + [b"\x00\x01\x00\x00"] * 3 + [bytes(4)] * 2
            for f, r in enumerate(rows):
                rec.add(f, r)
            rec.add(99, b"\xFF" * 4)                    # out of order: not a bundle the session sent next
            rec.close()
            with open(path) as f:
                text = f.read().split("\n")
            self.assertEqual(text[:5], ["lsrec 1 seats 2 width 2", "0 00000000", "5 00010000", "8 00000000", "end 10"])
            self.assertEqual(sb.ls_rec_load(path), (2, 2, rows))

    def test_a_recording_names_the_session_seed_it_was_played_with(self):
        """Rehearsal 3: Winter Heat seeds slRandom with the session seed (START's, ls_session_seed of the session id)
        and its state hash folds slRandom in, so each replay under a new session id was another game: the bundles the
        same, the state hashes equal on 1-2% of the runs (chance, for 6 bits). A recording keeps the seed it played
        with ("# seed", a comment an older reader skips) so a replay can play with it again."""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.lsrec")
            rec = sb.LsRecorder(path, 2, 2, seed=0x1234ABCD)
            rec.add(0, bytes(4))
            rec.close()
            with open(path) as f:
                self.assertEqual(f.read().split("\n")[:2], ["lsrec 1 seats 2 width 2", "# seed 1234ABCD"])
            self.assertEqual(sb.ls_rec_load(path), (2, 2, [bytes(4)]))
            self.assertEqual(sb.ls_rec_seed(path), 0x1234ABCD)
            old = os.path.join(d, "old.lsrec")
            write = sb.LsRecorder(old, 1, 1)
            write.close()
            self.assertIsNone(sb.ls_rec_seed(old))

    def test_a_file_its_helper_never_closed_holds_the_frames_to_its_last_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cut.lsrec")
            rec = sb.LsRecorder(path, 1, 1)
            for f in range(1300):
                rec.add(f, b"\x05")
            rec.f.flush()                                # killed here: no end line
            self.assertEqual(sb.ls_rec_load(path), (1, 1, [b"\x05"] * 1200))

    def test_each_state_hash_is_logged_with_its_run(self):
        import io
        f = sb.LsFeed(0, 1, 2, width=1)
        f.hash_log = io.StringIO()
        ups = b"".join(sb.ls_up(r, 0, sb.LS_VALID | (r * 7 & 0x3F) if r % 4 == 0 else 0) for r in range(40))
        ups += sb.ls_up(36, 0, sb.LS_VALID | 1)          # a run again: its first packet's hash stands
        for i in range(0, len(ups), 9):
            f.feed(ups[i:i + 9])
        self.assertEqual(f.hash_log.getvalue().split("\n")[:-1], ["%d %02x" % (r, r * 7 & 0x3F) for r in range(0, 40, 4)])

    def test_a_bad_file_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            for body in ("lsrec 2 seats 2 width 1\n", "lsrec 1 seats 2 width 1\n0 0011\n0 0000\n",
                         "lsrec 1 seats 2 width 1\n3 0011\n", "lsrec 1 seats 2 width 1\n0 001122\n"):
                path = os.path.join(d, "bad.lsrec")
                with open(path, "w") as f:
                    f.write(body)
                with self.assertRaises(ValueError, msg=body):
                    sb.ls_rec_load(path)


class Relay(unittest.TestCase):
    def test_a_replay_sends_the_recorded_bundles_whatever_the_consoles_send(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.lsrec")
            a = sb.LsRelay(3, 4, clock=lambda: 0.0)
            a.record = sb.LsRecorder(path, 3, 1)
            got = drive(a, 60, range(3), pads)
            a.add_delay(2)                              # the delay moved mid-session: in the recording too
            got += drive_from(a, 60, 120, range(3), pads)
            a.add_delay(-1)
            got += drive_from(a, 120, 200, range(3), pads)
            a.record.close()
            seats, width, rows = sb.ls_rec_load(path)
            self.assertEqual(rows, got)
            self.assertGreater(len(set(rows)), 10)
            b = sb.LsRelay(3, 4, clock=lambda: 0.0)
            b.replay = rows
            b.add_delay(5)                              # a replay carries its own delay: this is not acted on
            again = drive(b, len(rows) + 50, range(3), lambda s: pads(s, salt=9))
            self.assertEqual(again, rows)
            self.assertEqual(b.hold, len(rows))         # every console stops at the recording's last run

    def test_a_replay_is_paced_by_the_slowest_console(self):
        rows = [bytes([f & 0x3F, 0]) for f in range(40)]
        r = sb.LsRelay(2, 2, clock=lambda: 0.0)
        r.replay = rows
        for f in range(10):
            r.put(0, f, 1)
        self.assertEqual(r.emit(), [])                   # console 1 has not reached its first run
        for f in range(10):
            r.put(1, f, 1)
        self.assertEqual(r.emit(), list(range(10)))      # as live: a bundle per pad frame every console is past


def drive_from(relay, start, end, consoles, pad):
    out = []
    for f in range(start, end):
        for s in consoles:
            relay.put(s, f, pad(s)(f))
        out += relay.emit()
    return [relay.bundles[f] for f in out]


class Session(test_lockstep.SessionBase):
    """Two helpers and their consoles: a session recorded, then a second one replaying it."""

    def session(self, names, extra):
        path = os.path.join(self.dir, "session-%s.json" % "-".join(sorted(extra)))
        with open(path, "w") as f:
            json.dump(dict({"game": "%08X" % BOMBERMAN, "seats": names, "delay": 3}, **extra), f)
        out = []
        for i, nm in enumerate(names):
            h = test_e2e.HelperProc("%s%d" % ("".join(sorted(extra)), i), self.dir, self.mm, self.stun, nm,
                                    ["--session", path] + self.lan, udp=self.ports[i] + 10 * len(self.helpers))
            self.helpers.append(h)
            s = test_lockstep.LsSaturn(h)
            self.saturns.append(s)
            out.append((h, s))
        return out

    def test_every_seat_replays_a_recorded_session_identically(self):
        names = ["HOST", "SEAT2"]
        rec = os.path.join(self.dir, "match-%08X.lsrec")
        out = self.session(names, {"record": rec})
        self.start_all(out)
        self.play(out, 150, [pads(0), pads(1)])
        played = out[0][1].session_seed
        self.assertIsNotNone(played)
        self.assertEqual(out[1][1].session_seed, played)
        first = out[0][1].bundles[:150]
        self.assertEqual(out[1][1].bundles[:150], first)
        for h, s in out:
            h.stop()
        made = [f for f in os.listdir(self.dir) if f.endswith(".lsrec")]
        self.assertEqual(len(made), 1)
        path = os.path.join(self.dir, made[0])
        _, _, rows = sb.ls_rec_load(path)
        self.assertEqual(rows[:150], first)
        rows = rows[:150]
        self.assertEqual(sb.ls_rec_seed(path), played)              # the recording names the seed it played with
        cut = os.path.join(self.dir, "cut.lsrec")
        w = sb.LsRecorder(cut, 2, 1, seed=played)
        for f, r in enumerate(rows):
            w.add(f, r)
        w.close()
        out = self.session(names, {"replay": cut})
        self.start_all(out)
        self.play(out, 150, [pads(0, salt=5), pads(1, salt=7)])
        for _, s in out:
            self.assertEqual(s.bundles[:150], rows)
            self.assertEqual(s.session_seed, played)     # another session, the recording's seed: the same game
        self.assertIn("every seat replays", out[0][0].log())


if __name__ == "__main__":
    unittest.main()
