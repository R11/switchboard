#!/usr/bin/env python3
"""The host switches (or restarts) the room's game for every console at once: a lockstep game stops every console at
one frame, then each leaves (its hook resets a console the helper cannot reload) and the next game starts; a relay
game ends first; a console that loads discs itself is told to load the next one when its switchboard comes back.
Simulated internet (test_rooms).  /usr/bin/python3 -m unittest -v test_switch"""

import json
import os
import struct
import unittest

import test_rooms
import test_web
from test_lockstep import pad_of

sb = test_rooms.sb
DH, BM = test_rooms.DH, test_rooms.BM
GH = 0x928528A2
GAMES = {DH: "DIE HARD ARCADE", BM: "SATURN BOMBERMAN", GH: "GUARDIAN HEROES"}
LEAD = sb.LS_LEAD_RESET | sb.LS_LEAD_NONE


class Switch(test_rooms.Rooms):
    def room3(self, names=("A", "B", "C"), game=BM, launcher=(), count=0.0):
        """A room playing a lockstep game; out[name] is what each helper sent its Saturn. launcher: names whose helper
        loads discs itself (a MiSTer): their hook is never told to reset."""
        ls = self.group(*names, games=GAMES)
        self.out = {}
        for l in ls:
            l.ls = sb.Lockstep(l)
            self.out[l.name] = bytearray()
            l.ls.deliver = (lambda buf: lambda data: buf.extend(data) or True)(self.out[l.name])
            l.hook_reset = (lambda mister: lambda g: not mister)(l.name in launcher)
        a = ls[0]
        a.rooms.create()
        a.rooms.set_game(game)
        self.advance(2.5)
        for l in ls[1:]:
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == len(ls), 5, "joined")
        self.assertEqual(a.rooms.start()[0], 0)
        self.advance(1.0 + count)
        for l in ls:
            l.set_local(game=game, where=sb.W_SWITCHBOARD, title=GAMES[game])
        self.advance(2.0)
        for l in ls:
            self.assertTrue(l.ls.go(game), l.name)
        self.runs = {l.name: 0 for l in ls}
        return ls

    def play(self, ls, n, lead=LEAD, upto=None):
        """n runs on every console (upto: a console never runs past the frame its bundles stop at)."""
        for _ in range(n):
            for i, l in enumerate(ls):
                r = self.runs[l.name]
                if upto is not None and r > upto:
                    continue
                stall = sb.LS_STALL if upto is not None and r == upto else 0
                l.ls.from_saturn(sb.ls_up(r, pad_of(i)(r), stall, v2=True, lead=lead))
                self.runs[l.name] = r + 1
            self.advance(0.05, dt=0.05)

    def bundles(self, name, seats=3):
        return [row for _, row in sb.LsDownParser(seats).feed(bytes(self.out[name]))]

    def test_a_lockstep_switch_stops_every_console_at_one_frame_and_starts_the_next_game(self):
        a, b, c = ls = self.room3(launcher=("A",))
        self.play(ls, 40)
        self.advance(0.5)
        sid = a.ls.sid
        t0 = self.clock()
        self.assertEqual(a.rooms.switch(GH), (0, 0))
        stop = a.ls.stop["frame"]
        self.assertGreater(stop, 20)
        self.until(lambda: b.ls.stop is not None and c.ls.stop is not None, 3, "every console hears the stop")
        self.assertEqual((b.ls.stop["frame"], c.ls.stop["frame"], b.ls.stop["game"]), (stop, stop, GH))
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)           # the old game until every console is there
        self.play(ls, 80, upto=stop)                                    # each runs on to the stop frame, then waits
        self.until(lambda: a.ls.sid is None, 3, "the host ends the session once every console is at the frame")
        self.assertLess(self.clock() - t0, sb.LS_STOP_S)                # not the timeout: every console reached it
        self.advance(1.0)
        for l in ls:
            self.assertNotEqual(l.ls.sid, sid, l.name)
            self.assertEqual(l.want, GH, l.name)                        # the next game's start is pending everywhere
        r = a.rooms.room()
        self.assertEqual((r.game, r.start["game"], r.phase), (GH, GH, sb.PH_LOADING))
        rows = {l.name: self.bundles(l.name) for l in ls}
        for name in "BC":                                               # one frame, the same bundles, everywhere
            self.assertEqual(rows[name], rows["A"][:len(rows[name])], name)
        self.assertEqual({n: len(v) for n, v in rows.items()}, {"A": stop, "B": stop, "C": stop})
        reset = sb.ls_reset()
        self.assertTrue(self.out["B"].endswith(reset) and self.out["C"].endswith(reset))
        self.assertNotIn(reset, bytes(self.out["A"]))                   # a MiSTer: its helper loads the disc instead
        self.assertIn("switches everyone to GUARDIAN HEROES", b.rooms.news_now()[1])

    def test_a_console_that_never_reaches_the_stop_frame_does_not_hold_the_switch(self):
        a, b, c = ls = self.room3()
        self.play(ls, 30)
        self.advance(0.5)
        a.rooms.switch(GH)
        stop = a.ls.stop["frame"]
        self.advance(1.0)
        self.play([a, b], 60, upto=stop)                                # C's console stalls short of it
        self.advance(sb.LS_STOP_S / 2)
        self.assertIsNotNone(a.ls.sid)                                  # still waiting for C
        self.advance(sb.LS_STOP_S)
        self.assertIsNone(b.ls.sid)
        self.assertEqual(a.rooms.room().start["game"], GH)
        self.assertTrue(self.out["C"].endswith(sb.ls_reset()))          # it leaves too: nobody stays in the old game

    def test_a_console_whose_game_never_started_is_not_waited_on_and_its_player_resets(self):
        a, b, c = ls = self.room3()
        self.play([a, b], 30)                                           # C's game sits at its boot prompt: no runs
        self.advance(1.0)
        t0 = self.clock()
        a.rooms.switch(GH)                                              # bundle 0 waits for C: nobody moved
        self.until(lambda: a.ls.sid is None, 3, "ended without waiting for C")
        self.assertLess(self.clock() - t0, sb.LS_STOP_S)
        self.advance(1.0)
        self.assertTrue(c.reset_needed)                                 # nothing can reset C: its player is told to
        self.assertFalse(b.reset_needed)

    def test_restart_starts_the_same_game_again(self):
        a, b, c = ls = self.room3()
        self.play(ls, 30)
        self.advance(0.5)
        sid, stamp = a.ls.sid, a.rooms.room().start["stamp"]
        self.assertEqual(a.rooms.switch(0), (0, 0))
        self.play(ls, 60, upto=a.ls.stop["frame"])
        self.until(lambda: a.rooms.room().start["stamp"] == stamp + 1, 3, "a new start")
        r = a.rooms.room()
        self.assertEqual((r.game, r.start["game"]), (BM, BM))
        self.assertNotEqual(r.start["sid"], sid)
        self.assertIn("restarts SATURN BOMBERMAN", c.rooms.news_now()[1])

    def test_an_old_hook_is_never_sent_a_reset(self):
        a, b, c = ls = self.room3()
        self.play(ls, 30, lead=sb.LS_LEAD_NONE)                         # LEAD without the reset bit: an older hook
        self.advance(0.5)
        a.rooms.switch(GH)
        self.play(ls, 60, lead=sb.LS_LEAD_NONE, upto=a.ls.stop["frame"])
        self.until(lambda: a.ls.sid is None, 3, "ended")
        self.advance(1.0)
        for n in "ABC":
            self.assertNotIn(sb.ls_reset(), bytes(self.out[n]), n)

    def test_a_switch_from_a_room_out_of_a_game_is_a_start(self):
        ls = self.group("A", "B", games=GAMES)
        a, b = ls
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.switch(GH), (0, 2))
        self.advance(1.0)
        self.assertEqual((a.rooms.room().game, a.want, b.want), (GH, GH, GH))
        self.assertEqual(b.rooms.switch(DH), (sb.E_NOT_HOST, 0))

    def test_a_relay_game_ends_for_everyone_then_the_next_starts(self):
        ls = self.group("A", "B", games=GAMES)
        a, b = ls
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        a.rooms.start()
        self.advance(1.0)
        r = a.rooms.room()
        old = r.start["stamp"]
        r.phase = sb.PH_PLAYING                                         # both seats are in the relay game
        ended = []
        b.rooms._end_here = (lambda f: lambda st, why: ended.append(st["game"]) or f(st, why))(b.rooms._end_here)
        self.assertEqual(a.rooms.switch(BM)[0], 0)
        # B hears only the room as it is now: ended = the old start, and already the next start
        b.rooms._on_room(b.peers[a.hid], sb.room_pack(a.rooms.room(), self.clock()))
        self.advance(1.0)
        r = a.rooms.room()
        self.assertEqual((r.ended, r.start["stamp"], r.start["game"]), (old, old + 1, BM))
        self.assertEqual(ended, [DH])                                   # B's relay game ended, not the new start
        self.assertEqual(b.want, BM)


class Loads(test_rooms.Rooms):
    """A Satiator console's switchboard (HELLO caps 100) back from a reset is told to load the room's next game."""

    def helper(self, l, launcher=None):
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        return sb.Helper(pf, links=l, clock=self.clock, launcher=launcher)

    def hello(self, h, call, game, caps):
        body = bytes([5]) + struct.pack(">I", caps) + struct.pack(">I", game) + bytes([2]) + b"SB"
        return sb.Decoder().feed(h.handle(call, sb.T_HELLO, 1, body))[0][0]

    def poll(self, h, call):
        return sb.Decoder().feed(h.handle(call, sb.T_POLL, 2, bytes([0, 0])))[0]

    def test_a_disc_switchboard_that_loads_discs_gets_load_for_the_pending_start(self):
        (a,) = self.group("A", games=GAMES)
        h = self.helper(a)
        h.client_games = dict(GAMES)
        a.want, a.want_t = GH, 7
        a.rooms.cur = (1, 1, GH, 5)
        call = h.new_call()
        self.assertEqual(self.hello(h, call, BM, 0x5F | sb.CAP_ROOMS | sb.CAP_LOADS_DISCS), sb.T_WELCOME)
        t, _, body = self.poll(h, call)
        self.assertEqual((t, struct.unpack(">I", body[:4])[0]), (sb.T_LOAD, GH))
        h.handle(call, sb.T_LOADING, 3, struct.pack(">IB", GH, 0))
        call = h.new_call()                                             # the boot failed: the old disc is back
        self.hello(h, call, BM, 0x5F | sb.CAP_ROOMS | sb.CAP_LOADS_DISCS)
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)             # not sent round again
        call = h.new_call()
        self.hello(h, call, BM, 0x5F | sb.CAP_ROOMS)                    # a console that cannot load: "Put in"
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        self.assertEqual(h.manual_step(), "Put in GUARDIAN HEROES")

    def test_a_mister_reloads_and_another_console_is_reset_by_its_hook(self):
        (a,) = self.group("A", games=GAMES)

        class Shelf:
            busy, lobby = False, None

            def find(self, game):
                return {"cue": "/x.cue", "title": "X"} if game in (BM, GH) else None

            def refresh(self):
                pass

        class Launcher:
            def available(self):
                return True
        h = self.helper(a, launcher=Launcher())
        h.shelf = Shelf()
        self.assertFalse(a.hook_reset(GH))
        self.assertTrue(a.hook_reset(DH))                               # not on this MiSTer: its console goes back
        h.launcher = None
        self.assertTrue(a.hook_reset(GH))
        h.game, a.want, a.local["where"] = BM, BM, sb.W_PLAYING
        h.client_games = dict(GAMES)
        self.assertEqual(h.manual_step(), "Press Reset on your Saturn to restart SATURN BOMBERMAN")


class Page(test_web.Page):
    def test_the_host_switches_and_restarts_from_the_page_guests_cannot(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        self.assertEqual(self.do(wa, op="create")[0], 200)
        self.assertEqual(self.do(wa, op="game", game="%08x" % BM)[0], 200)
        self.advance(2.5)
        self.assertEqual(self.do(wb, op="join", room=self.get(wb)["rooms"][0]["id"])[0], 200)
        self.advance(1.0)
        self.assertEqual(self.do(wb, op="restart")[0], 403)
        self.assertEqual(self.do(wb, op="switch", game="%08x" % DH)[0], 403)
        self.assertEqual(self.do(wa, op="switch", game="%08x" % DH), (200, {"ok": True, "arg": 2}))
        self.advance(1.0)
        room = self.get(wa)["room"]
        self.assertEqual((room["title"], room["phase"]), ("DIE HARD ARCADE", "loading"))
        self.assertEqual(self.do(wa, op="restart")[0], 200)
        self.assertIn("renderSwitch", wa.handle("GET", "/", "", test_web.LAN_HOST, b"", "192.168.1.30")[2].decode())
        self.assertEqual(json.loads(json.dumps(self.get(wb)["todo"])), "Put in DIE HARD ARCADE")


if __name__ == "__main__":
    unittest.main()
