#!/usr/bin/env python3
"""The room host ends a lockstep game with its remote pad's A+B+C+Start (`ctl menu`: PAD_ABCS for PAD_COMBO_FIELDS
runs on the host's seat; #20 session, 2026-12-10). Every console must stop at the SAME frame and then get the hook's
reset, host-decided (the control) and --sync edge alike. Simulated net and clock (test_rooms), consoles that play a
run only once its bundle has come.  /usr/bin/python3 -m unittest -v test_edge_end"""

import unittest

import test_rooms
from test_lockstep import pad_of

sb = test_rooms.sb
BM = test_rooms.BM
LEAD = sb.LS_LEAD_EVERY | sb.LS_LEAD_RESET


class Console:
    """A Saturn on its helper: it plays run r once bundle r is in, sends that run's pad (A4, LEAD: every run, takes
    RESET), and stops for good at the hook's RESET."""

    def __init__(self, helper, seat, seats):
        self.l, self.seat = helper, seat
        self.parser = sb.LsDownParser(seats)
        self.buf = bytearray()
        self.frames = []
        self.run = 0
        self.reset_at = None            # the run it was at when the RESET came
        self.quiet = False              # it went silent (reset by hand, power cut): it sends nothing more
        self.waited = 0                 # ticks spent waiting for the current run's bundle
        self.sent = 0                   # runs whose pad went up (a run's packet goes before its wait, as ls_next)
        helper.ls.deliver = lambda data: self.buf.extend(data) or True

    def tick(self, max_runs=2):
        if self.buf:
            data = bytes(self.buf)
            del self.buf[:]
            self.frames += [row for _, row in self.parser.feed(data)]
        if self.parser.resets and self.reset_at is None:
            self.reset_at = self.run
        if self.reset_at is not None or self.quiet or self.l.ls.feed is None:
            return
        if self.run == 10 and self.sent == 10:      # its hook's keepalive (an old run): it says it is alive
            self.l.ls.from_saturn(sb.ls_up(self.run - 2, 0, lead=LEAD))
        for _ in range(max_runs):
            if self.sent <= self.run:
                self.l.ls.from_saturn(sb.ls_up(self.run, pad_of(self.seat)(self.run), lead=LEAD))
                self.sent = self.run + 1
            if self.run >= len(self.frames):    # run r plays bundle r: wait for it, saying so every ~0.5 s (ls_wait)
                self.waited += 1
                if self.waited % 10 == 0:
                    self.l.ls.from_saturn(sb.ls_up(self.run, 0, sb.LS_STALL, lead=LEAD))
                return
            self.waited = 0
            self.run += 1


class HostEndsWithCtlMenu(test_rooms.Rooms):
    def start(self, sync):
        a, b = self.group("A", "B")
        for l in (a, b):
            l.sync = sync
            l.debug_remote = True
            l._info_all()
            l.ls = sb.Lockstep(l)
            l.ls.deliver = lambda data: True
        self.advance(2.0)
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        for l in (a, b):
            l.set_local(game=BM, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        cons = []
        for seat, l in enumerate((a, b)):
            self.assertTrue(l.ls.go(BM), l.name)
            self.assertEqual(l.ls.edge is not None, sync == "edge", l.name)
            cons.append(Console(l, seat, 2))
        for _ in range(60):                     # play ~120 runs
            for c in cons:
                c.tick()
            self.advance(0.05, dt=0.05)
        self.assertGreater(min(c.run for c in cons), 60)
        return a, b, cons

    def play(self, sync):
        a, b, cons = self.start(sync)
        ans = a.ls.ctl_pad(sb.PAD_ABCS, sb.PAD_COMBO_FIELDS, "menu")      # `ctl menu` on the host's seat
        self.assertTrue(ans.startswith("ok"), ans)
        self.stops = {}                         # helper -> (its stop frame, its edge hold) as first seen
        for _ in range(400):                    # up to 20 s: the leave, its release, the stop, the end, the resets
            for c in cons:
                c.tick()
            self.advance(0.05, dt=0.05)
            for l in (a, b):
                if l.name not in self.stops and l.ls.sid is not None and l.ls.stop and l.ls.stop.get("frame"):
                    self.stops[l.name] = (l.ls.stop["frame"], l.ls.edge.cap if l.ls.edge is not None else None)
            if all(c.reset_at is not None for c in cons) and a.ls.sid is None and b.ls.sid is None:
                break
        return a, b, cons

    def check(self, sync):
        a, b, cons = self.play(sync)
        played = [len(c.frames) for c in cons]
        self.assertEqual([c.reset_at is not None for c in cons], [True, True], "both consoles reset (%s)" % sync)
        self.assertIsNone(a.ls.sid, "A's session ended (%s)" % sync)
        self.assertIsNone(b.ls.sid, "B's session ended (%s)" % sync)
        self.assertEqual(played[0], played[1], "both consoles got the same frames before the reset (%s): %s" %
                         (sync, played))
        self.assertEqual(cons[0].frames, cons[1].frames, "and the same bundles (%s)" % sync)
        # R11 (14:14Z): the seat learns the stop frame from the host's stop message, holds there, and no console
        # plays a bundle at or past it
        self.assertIn("B", self.stops, "B heard the stop frame (%s)" % sync)
        fa, fb = self.stops["A"][0], self.stops["B"][0]
        self.assertEqual(fa, fb, "one stop frame (%s)" % sync)
        self.assertGreater(fa, 60, "a real frame, not 0 (%s)" % sync)
        self.assertEqual(played, [fa, fa], "every console played up to the stop frame and no further (%s)" % sync)
        if sync == "edge":
            self.assertEqual((self.stops["A"][1], self.stops["B"][1]), (fa, fa), "both edge sessions hold there")

    def check_quiet(self, sync):
        """B's Saturn goes silent mid-game (reset by hand, power cut): its helper leaves the game within LS_QUIET_S,
        and A plays on, B's port idle: no console waits for good."""
        a, b, cons = self.start(sync)
        cons[1].quiet = True
        for _ in range(int((sb.LS_QUIET_S + sb.LS_LOST_S + 3) / 0.05)):
            for c in cons:
                c.tick()
            self.advance(0.05, dt=0.05)
        self.assertIsNone(b.ls.sid, "B's helper left the game (%s)" % sync)
        run = cons[0].run
        for _ in range(40):
            cons[0].tick()
            self.advance(0.05, dt=0.05)
        self.assertGreater(cons[0].run, run + 30, "A plays on (%s)" % sync)

    def check_host_dies(self, sync):
        """R11 (14:14Z): the HOST's helper dies mid-game: the seat goes solo or leaves (its console reset), but its
        console never waits for good (RT12 can't be power-cycled)."""
        a, b, cons = self.start(sync)
        moved = False
        for i in range(int(60 / 0.05)):
            cons[1].tick()
            self.advance(0.05, dt=0.05, skip=(a,))
            if i == int(55 / 0.05):
                run = cons[1].run
        moved = cons[1].run > run + 30
        self.assertTrue(cons[1].reset_at is not None or moved,
                        "B's console reset or plays on, not waiting (%s): run %d, reset %s, B session %s" % (
                            sync, cons[1].run, cons[1].reset_at, b.ls.sid))

    def check_companion_end(self, sync):
        """The host's companion `end` mid-game (R11: it hung both consoles): every console goes back to the room."""
        a, b, cons = self.start(sync)
        self.assertEqual(a.rooms.end_game(), (0, 0))
        for _ in range(int(20 / 0.05)):
            for c in cons:
                c.tick()
            self.advance(0.05, dt=0.05)
            if all(c.reset_at is not None for c in cons):
                break
        self.assertEqual([c.reset_at is not None for c in cons], [True, True], "both consoles back (%s)" % sync)
        self.assertEqual((a.ls.sid, b.ls.sid), (None, None))

    @unittest.expectedFailure       # PENDING R11: a room end with no stop frame leaves our console waiting ("press
                                    # Reset", by design today); wip/back-to-room changes it. RT12 can't be power-cycled
    def test_host_decided_the_companion_end_sends_every_console_back(self):
        self.check_companion_end("host")

    @unittest.expectedFailure       # PENDING R11: a room end with no stop frame leaves our console waiting ("press
                                    # Reset", by design today); wip/back-to-room changes it. RT12 can't be power-cycled
    def test_edge_decided_the_companion_end_sends_every_console_back(self):
        self.check_companion_end("edge")

    @unittest.expectedFailure       # PENDING R11: a room end with no stop frame leaves our console waiting ("press
                                    # Reset", by design today); wip/back-to-room changes it. RT12 can't be power-cycled
    def test_host_decided_the_hosts_helper_dying_leaves_no_seat_waiting(self):
        self.check_host_dies("host")

    @unittest.expectedFailure       # PENDING R11: a room end with no stop frame leaves our console waiting ("press
                                    # Reset", by design today); wip/back-to-room changes it. RT12 can't be power-cycled
    def test_edge_decided_the_hosts_helper_dying_leaves_no_seat_waiting(self):
        self.check_host_dies("edge")

    def test_host_decided_a_quiet_seat_leaves_and_the_host_plays_on(self):
        self.check_quiet("host")

    def test_edge_decided_a_quiet_seat_leaves_and_the_host_plays_on(self):
        self.check_quiet("edge")

    def test_host_decided_the_hosts_ctl_menu_stops_every_console_at_one_frame_then_resets_them(self):
        self.check("host")

    def test_edge_decided_the_hosts_ctl_menu_stops_every_console_at_one_frame_then_resets_them(self):
        self.check("edge")


if __name__ == "__main__":
    unittest.main()
