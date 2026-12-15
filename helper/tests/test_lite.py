#!/usr/bin/env python3
"""Aether Online Lite (#20): a game disc booted from anything but Aether (a CD-R, an ODE, a Satiator on another menu)
is its own online client. It shows its game's rooms; leaving the game reboots the same disc, whose switchboard calls
back into the same room. Its HELLO has no menu to go back to (no CAP_MENU_RETURN, no CAP_LOADS_DISCS).
Simulated internet (test_rooms).  /usr/bin/python3 -m unittest -v test_lite"""

import struct
import unittest

import test_leave
import test_rooms
import test_switch

sb = test_rooms.sb
BM, GH, GAMES = test_switch.BM, test_switch.GH, test_switch.GAMES
SB_CAPS = 0x03 | sb.CAP_PEERS | sb.CAP_PLAY | sb.CAP_GAMES | sb.CAP_LOBBY | sb.CAP_ROSTER | sb.CAP_DEBUG
LITE = SB_CAPS | sb.CAP_ROOMS | sb.CAP_SAVE | sb.CAP_PINGS
REBOOT_S = 30.0                     # SYSRES, the BIOS's disc boot, the switchboard's dial: generous


def plain(l):
    """l's helper sees no discs (a DreamPi): every game counts as its player's."""
    l.games_source = lambda: (1, [], True)


class Lite(test_rooms.Rooms):
    room3, bundles, play, press = test_leave.Leave.room3, test_leave.Leave.bundles, test_leave.Leave.play, \
        test_leave.Leave.press
    send = test_leave.Leave.send
    helper, poll, hello_game = test_switch.Loads.helper, test_leave.Method.poll, test_leave.Method.hello_game

    def lite(self, l):
        """l's helper, with l's switchboard on the call and in its game (it said GO)."""
        h = self.helper(l)
        call = h.new_call()
        call["hello"], h.game, h.saturn_caps = True, BM, LITE
        return h, call

    def gone(self, h, call):
        """Its line drops: the call ends and its Saturn is away (as Server.step finds it)."""
        h.call_ended(call)
        h.links.set_present(False)

    def reboot(self, h, call):
        """The hook's one SYSRES: the line drops, the disc boots, its switchboard dials and says HELLO."""
        self.gone(h, call)
        self.advance(REBOOT_S)
        call = h.new_call()
        self.assertEqual(self.hello_game(h, call, BM, LITE), sb.T_WELCOME)
        return call

    def test_two_lite_consoles_on_plain_helpers_create_seat_and_start(self):
        a, b = self.group("A", "B", games=GAMES)
        for l in (a, b):
            plain(l)
            l._info_all()
        self.assertEqual(a.rooms.create()[0], 0)
        self.assertEqual(a.rooms.set_game(BM), (0, 0))                 # nobody lacks it
        self.advance(2.5)
        self.assertEqual(b.rooms.join(self.room_of(b, a).rid), (0, 0))
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "B joined")
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        self.assertEqual((a.want, b.want), (BM, BM))

    def test_a_lite_console_reset_mid_game_is_back_in_its_room_and_never_restarted(self):
        a, b, c = ls = self.room3()
        h, call = self.lite(b)
        self.play(ls, 40)
        sid = a.ls.sid
        call = self.reboot(h, call)                                     # its player's A+B+C+Start: no leave bit
        self.play([a, c], 40)
        for _ in range(5):
            self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
            self.advance(1.0)
        self.assertEqual(a.ls.sid, sid)                                 # the others play on
        self.assertIn(b.hid, a.rooms.room().members)
        self.assertIsNotNone(b.rooms.room())
        self.assertEqual(h.load, None)

    def test_after_the_hosts_end_a_lite_console_returns_to_the_room_and_plays_again(self):
        a, b, c = ls = self.room3()
        h, call = self.lite(b)
        self.play(ls, 40)
        self.advance(0.5)
        self.press(a)                                                   # the host ends it for everyone
        stop = a.ls.stop["frame"]
        self.until(lambda: b.ls.stop is not None and c.ls.stop is not None, 3, "every console hears the stop")
        self.play(ls, 80, upto=stop)
        self.until(lambda: a.ls.sid is None, 3, "the session ends")
        self.assertTrue(self.out["B"].endswith(sb.ls_reset()))         # B's hook reboots its disc
        call = self.reboot(h, call)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertFalse(b.returning)
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)
        self.assertIn(b.hid, a.rooms.room().members)
        self.assertEqual(b.rooms.room().seat_of(b.hid), 1)              # its seat kept
        self.assertEqual(a.rooms.start()[0], 0)                         # play again
        self.advance(1.0)
        for l in (a, c):                                                # their consoles are back in the game too
            l.set_local(game=BM, where=sb.W_SWITCHBOARD, title=GAMES[BM])
        self.advance(2.0)
        got = None
        for _ in range(8):
            got = self.poll(h, call)
            if got[0] == sb.T_START:
                break
            self.advance(0.5)
        self.assertEqual(got[0], sb.T_START)

    def test_a_lite_reboot_slower_than_gone_leave_s_keeps_its_seat(self):
        a, b, c = ls = self.room3()
        h, call = self.lite(b)
        self.play(ls, 40)
        self.press(b)                                                   # its player's leave: B's hook reboots its disc
        self.assertTrue(self.out["B"].endswith(sb.ls_reset()))
        self.gone(h, call)
        self.play([a, c], 40)
        self.advance(sb.GONE_LEAVE_S + 30)                              # a slow drive, or a disc swap and back
        self.assertIn(b.hid, a.rooms.room().members)
        call = h.new_call()
        self.assertEqual(self.hello_game(h, call, BM, LITE), sb.T_WELCOME)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertFalse(b.returning)
        self.assertEqual(b.rooms.room().seat_of(b.hid), 1)

    def test_a_lite_console_that_swaps_discs_keeps_its_seat_and_is_asked_for_the_rooms_disc(self):
        a, b, c = ls = self.room3()
        h, call = self.lite(b)
        self.play(ls, 40)
        self.advance(0.5)
        self.press(a)                                                   # the host ends it for everyone
        stop = a.ls.stop["frame"]
        self.play(ls, 80, upto=stop)
        self.until(lambda: a.ls.sid is None, 3, "the session ends")
        self.gone(h, call)
        self.advance(60.0)
        call = h.new_call()                                             # its player put in another game's disc
        self.assertEqual(self.hello_game(h, call, GH, LITE), sb.T_WELCOME)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertEqual(b.rooms.room().seat_of(b.hid), 1)
        self.assertEqual(a.rooms.start()[0], 0)
        self.advance(1.0)
        for l in (a, c):
            l.set_local(game=BM, where=sb.W_SWITCHBOARD, title=GAMES[BM])
        for _ in range(4):
            self.assertEqual(self.poll(h, call)[0], sb.T_STATE)        # never START or LOAD of a disc not in
            self.advance(0.5)
        self.assertEqual(h.manual_step(), "Put in SATURN BOMBERMAN")
        self.gone(h, call)
        self.advance(20.0)
        call = h.new_call()                                             # Bomberman back in: the start reaches it
        self.assertEqual(self.hello_game(h, call, BM, LITE), sb.T_WELCOME)
        got = None
        for _ in range(8):
            got = self.poll(h, call)
            if got[0] == sb.T_START:
                break
            self.advance(0.5)
        self.assertEqual(got[0], sb.T_START)

    def test_a_lite_switchboard_is_never_sent_to_a_menu(self):
        (a,) = self.group("A", games=GAMES)
        h = self.helper(a)
        h.game, a.local["game"] = BM, BM
        a.set_returning(True)
        self.assertFalse(h._leave_to_room())
        call = h.new_call()
        self.hello_game(h, call, BM, LITE)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertFalse(a.returning)


if __name__ == "__main__":
    unittest.main()
