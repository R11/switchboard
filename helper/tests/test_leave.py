#!/usr/bin/env python3
"""A player's own A+B+C+Start in a lockstep game (the hook's LEAD bit 80): the room's host ends the game for everyone
at one frame and every console goes back to the room; anyone else leaves alone and its port plays on as an idle pad.
Each leaving console is held as returning for LOAD_HOLD_S, and its last step depends on what its helper knows: a
MiSTer loads the lobby disc, a Satiator's switchboard is sent back to the menu, any other console is reset.
Simulated internet (test_rooms).  /usr/bin/python3 -m unittest -v test_leave"""

import os
import struct
import unittest

import test_rooms
import test_switch
from test_lockstep import pad_of

sb = test_switch.sb
BM, GH, GAMES, LEAD = test_switch.BM, test_switch.GH, test_switch.GAMES, test_switch.LEAD
LEAVE = LEAD | sb.LS_LEAD_LEAVE
MENU = 0x5F | sb.CAP_ROOMS | sb.CAP_LOADS_DISCS            # Aether and the Satiator menu: HELLO game 0
DISC = 0x5F | sb.CAP_ROOMS | sb.CAP_MENU_RETURN             # a game disc's switchboard from this branch on


class Leave(test_rooms.Rooms):
    play, bundles = test_switch.Switch.play, test_switch.Switch.bundles

    def room3(self, names=("A", "B", "C"), game=BM, launcher=()):
        ls = test_switch.Switch.room3(self, names, game, launcher)
        self.lobby_loads = []
        for l in ls:
            l.leave_to_room = (lambda l: lambda: l.name in launcher and not self.lobby_loads.append(l.name))(l)
        return ls

    def press(self, l, lead=LEAVE):
        """l's player presses A+B+C+Start: the hook's packet for its next run (Bomberman's pad: St A C B low)."""
        r = self.runs[l.name]
        l.ls.from_saturn(sb.ls_up(r, 0x0F, 0, v2=True, lead=lead))
        self.runs[l.name] = r + 1

    def test_the_hosts_leave_stops_every_console_at_one_frame_and_all_go_back_to_the_room(self):
        a, b, c = ls = self.room3(launcher=("A",))
        self.play(ls, 40)
        self.advance(0.5)
        sid, start = a.ls.sid, a.rooms.room().start["stamp"]
        t0 = self.clock()
        self.press(a)
        stop = a.ls.stop["frame"]
        self.assertEqual(a.ls.stop["game"], sb.LOBBY_PICK)
        self.until(lambda: b.ls.stop is not None and c.ls.stop is not None, 3, "every console hears the stop")
        self.assertEqual((b.ls.stop["frame"], c.ls.stop["frame"]), (stop, stop))
        self.play(ls, 80, upto=stop)
        self.until(lambda: a.ls.sid is None, 3, "the host ends the session once every console is at the frame")
        self.assertLess(self.clock() - t0, sb.LS_STOP_S)
        self.advance(1.0)
        r = a.rooms.room()
        self.assertEqual((r.phase, r.start["stamp"]), (sb.PH_IDLE, start))      # back in the room: no next start
        for l in ls:
            self.assertNotEqual(l.ls.sid, sid, l.name)
            self.assertEqual(l.want, 0, l.name)
            self.assertTrue(l.returning, l.name)
        rows = {l.name: self.bundles(l.name) for l in ls}
        self.assertEqual({n: len(v) for n, v in rows.items()}, {"A": stop, "B": stop, "C": stop})
        reset = sb.ls_reset()
        self.assertTrue(self.out["B"].endswith(reset) and self.out["C"].endswith(reset))
        self.assertNotIn(reset, bytes(self.out["A"]))                   # a MiSTer: its helper loads the lobby disc
        self.assertEqual(self.lobby_loads, ["A"])
        self.assertIn("A ended the game - back to the room", b.rooms.news_now()[1])

    def test_anyone_elses_leave_takes_only_that_console_out(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.advance(0.5)
        sid = a.ls.sid
        self.press(b)
        self.assertIsNone(b.ls.sid)
        self.assertTrue(self.out["B"].endswith(sb.ls_reset()))
        self.assertEqual((a.returning, b.returning, c.returning), (False, True, False))
        self.advance(1.0)
        before = len(self.bundles("A"))
        self.play([a, c], 40)
        self.advance(1.0)
        rows = self.bundles("A")
        self.assertGreater(len(rows), before + 30)                      # the others play on
        self.assertEqual(a.ls.sid, sid)
        self.assertEqual({row[1] for row in rows[before:]}, {0})        # B's port: an idle pad
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        self.assertIn("B left", c.rooms.news_now()[1])
        self.assertNotIn(sb.ls_reset(), bytes(self.out["A"]) + bytes(self.out["C"]))

    def test_without_the_leave_bit_nothing_leaves(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.press(b, lead=LEAD)                                        # an older hook: the pad alone says nothing
        self.press(a, lead=LEAD)
        self.advance(1.0)
        self.assertTrue(all(l.ls.sid is not None and l.ls.stop is None and not l.returning for l in ls))

    def test_a_leaving_console_is_held_240_s_and_others_see_it_returning(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.press(b)
        b.set_present(False)                                            # reset: its switchboard is not back yet
        c.ls.end("its call ended")                                      # C just goes away: the 120 s rule
        c.set_present(False)
        self.advance(1.0)
        self.assertEqual(self.row(a, "B")[0][0], sb.W_RETURNING)
        self.assertEqual(a._row_where(a.peers[b.hid], True, True), (sb.W_RETURNING, 0))
        self.advance(sb.GONE_LEAVE_S + 10)
        self.assertTrue(b.in_lobby)
        self.assertFalse(c.in_lobby)
        self.assertIn(b.hid, a.rooms.room().members)
        self.assertEqual(self.row(a, "B")[0][0], sb.W_RETURNING)
        self.advance(sb.LOAD_HOLD_S - sb.GONE_LEAVE_S)
        self.assertFalse(b.in_lobby)                                    # 240 s and not back: the away rule again
        self.assertFalse(b.returning)

    def test_an_older_helper_without_the_returning_byte_reads_as_not_returning(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.press(b)
        self.advance(1.0)
        p = a.peers[b.hid]
        self.assertTrue(p.xflags & sb.X_RETURNING)
        b._send = (lambda send: lambda t, body, q: send(t, body[:-1] if t == sb.D_INFO else body, q))(b._send)
        b._info_all()
        self.advance(1.0)
        self.assertEqual(p.xflags, 0)
        self.assertTrue(p.lflags & sb.L_LOADING)                        # what an older helper holds a seat for


class Method(test_rooms.Rooms):
    """The last step after a leave, from what the helper knows: no probing of the CD block."""
    helper = test_switch.Loads.helper

    def leave(self, h, l):
        h.game, l.local["game"] = BM, BM
        l.set_returning(True)
        self.assertFalse(h._leave_to_room())

    def poll(self, h, call):
        return sb.Decoder().feed(h.handle(call, sb.T_POLL, 2, bytes([0, 0])))[0]

    def hello_game(self, h, call, game, caps):
        body = bytes([5]) + struct.pack(">I", caps) + struct.pack(">I", game) + bytes([2]) + b"SB"
        return sb.Decoder().feed(h.handle(call, sb.T_HELLO, 1, body))[0][0]

    def test_a_satiator_menu_launch_sends_the_disc_back_to_the_menu(self):
        (a,) = self.group("A", games=GAMES)
        h = self.helper(a)
        self.hello_game(h, h.new_call(), 0, MENU)                       # Aether (title AETHER) or our satiator-menu
        self.leave(h, a)
        call = h.new_call()                                             # the reset console's switchboard
        self.hello_game(h, call, BM, DISC)
        t, _, body = self.poll(h, call)
        self.assertEqual((t, struct.unpack(">IB", body[:5])), (sb.T_LOAD, (sb.LOBBY_PICK, sb.LOAD_RETURN)))
        h.handle(call, sb.T_LOADING, 3, struct.pack(">IB", sb.LOBBY_PICK, 0))
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertTrue(a.returning)                                    # held until the menu calls back
        self.assertEqual(h.pick, 0)
        call = h.new_call()                                             # the menu did not load: the disc calls again
        self.hello_game(h, call, BM, DISC)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)             # not sent round again
        self.assertFalse(a.returning)

    def test_the_menu_calling_back_ends_the_return(self):
        (a,) = self.group("A", games=GAMES)
        h = self.helper(a)
        self.hello_game(h, h.new_call(), 0, MENU)
        self.leave(h, a)
        call = h.new_call()
        self.hello_game(h, call, BM, DISC)
        self.poll(h, call)
        h.handle(call, sb.T_LOADING, 3, struct.pack(">IB", sb.LOBBY_PICK, 0))
        call = h.new_call()
        self.hello_game(h, call, 0, MENU)                               # Aether is back
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertFalse(a.returning)

    def test_a_switchboard_that_found_its_satiator_goes_back_too(self):
        (a,) = self.group("A", games=GAMES)
        h = self.helper(a)
        self.leave(h, a)
        call = h.new_call()
        self.hello_game(h, call, BM, DISC | sb.CAP_LOADS_DISCS)
        self.assertEqual(self.poll(h, call)[0], sb.T_LOAD)

    def test_a_cd_console_is_back_in_the_room_on_its_first_poll(self):
        (a,) = self.group("A", games=GAMES)
        h = self.helper(a)
        self.hello_game(h, h.new_call(), 0, 0x5F | sb.CAP_ROOMS)       # the lobby disc: not a Satiator
        self.leave(h, a)
        call = h.new_call()
        self.hello_game(h, call, BM, DISC)
        self.assertTrue(a.returning)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertFalse(a.returning)

    def test_an_older_switchboard_is_never_sent_the_return(self):
        (a,) = self.group("A", games=GAMES)
        h = self.helper(a)
        self.hello_game(h, h.new_call(), 0, MENU)
        self.leave(h, a)
        call = h.new_call()
        self.hello_game(h, call, BM, DISC & ~sb.CAP_MENU_RETURN)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)

    def test_a_mister_with_the_lobby_disc_loads_it(self):
        (a,) = self.group("A", games=GAMES)

        class Shelf:
            busy, lobby = False, "/online/SBLOBBY/SBLOBBY.cue"

            def mgl_path(self, cue):
                return cue

            def refresh(self):
                pass

        class Launcher:
            mgl = "/tmp/x.mgl"

            def __init__(self):
                self.written = []

            def available(self):
                return True

            def write_mgl(self, path):
                self.written.append(path)
        h = self.helper(a, launcher=Launcher())
        h.shelf = Shelf()
        self.assertTrue(a.leave_to_room())
        self.assertEqual((h.launcher.written, h.launch_lobby != 0), (["/online/SBLOBBY/SBLOBBY.cue"], True))
        h.client_games = dict(GAMES)                                    # serving a Satiator menu: never a MiSTer load
        self.assertFalse(a.leave_to_room())


class Feed(unittest.TestCase):
    def test_the_leave_pad_never_goes_on_and_the_rest_are_idle(self):
        f = sb.LsFeed(0, 2, 4)
        got = f.feed(b"".join(sb.ls_up(r, pad_of(0)(r), 0, v2=True, lead=LEAD) for r in range(3)))
        self.assertEqual(got, [(r + 4, pad_of(0)(r)) for r in range(3)])
        got = f.feed(sb.ls_up(3, 0x0F, 0, v2=True, lead=LEAVE) + sb.ls_up(5, 0x3B, 0, v2=True, lead=LEAD))
        self.assertEqual(got, [(7, 0), (8, 0), (9, 0)])
        self.assertTrue(f.leaving)


if __name__ == "__main__":
    unittest.main()
