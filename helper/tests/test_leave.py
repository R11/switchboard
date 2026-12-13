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
SLOW_LOAD_S = 75.0                                          # a slow but healthy boot to the game's first run
MENU = 0x5F | sb.CAP_ROOMS | sb.CAP_LOADS_DISCS            # Aether and the Satiator menu: HELLO game 0
DISC = 0x5F | sb.CAP_ROOMS | sb.CAP_MENU_RETURN             # a game disc's switchboard from this branch on


class Leave(test_rooms.Rooms):
    play, bundles = test_switch.Switch.play, test_switch.Switch.bundles

    def room3(self, names=("A", "B", "C"), game=BM, launcher=(), count=0.0):
        ls = test_switch.Switch.room3(self, names, game, launcher, count)
        self.lobby_loads = []
        for l in ls:
            l.leave_to_room = (lambda l: lambda: l.name in launcher and not self.lobby_loads.append(l.name))(l)
        return ls

    def send(self, l, pad, lead, stall=0):
        """l's hook's packet for its next run."""
        r = self.runs[l.name]
        l.ls.from_saturn(sb.ls_up(r, pad, stall, v2=True, lead=lead))
        self.runs[l.name] = r + 1

    def press(self, l, lead=LEAVE):
        """l's player presses A+B+C+Start and lets go: its next two runs (Bomberman's pad: St A C B low)."""
        self.send(l, 0x0F, lead)
        self.send(l, 0, LEAD)

    def hold(self, ls, held, secs, upto=None):
        """secs of play, each field one run on every console, held's pad A+B+C+Start (upto: as Switch.play)."""
        for _ in range(int(secs * 20)):
            for i, l in enumerate(ls):
                r = self.runs[l.name]
                if upto is not None and r > upto:
                    continue
                stall = sb.LS_STALL if upto is not None and r == upto else 0
                self.send(l, *((0x0F, LEAVE) if l is held else (pad_of(i)(r), LEAD)), stall=stall)
            self.advance(0.05, dt=0.05)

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

    def test_a_held_leave_resets_the_console_only_once_released(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.hold(ls, b, 2.0)                                           # a reset now: the BIOS CD player
        self.assertIsNotNone(b.ls.sid)
        self.assertNotIn(sb.ls_reset(), bytes(self.out["B"]))
        self.assertEqual({row[1] for row in self.bundles("A")[-20:]}, {0})     # its pad idle meanwhile
        self.send(b, 0, LEAD)
        self.assertIsNone(b.ls.sid)
        self.assertTrue(self.out["B"].endswith(sb.ls_reset()))

    def test_the_hosts_held_leave_stops_the_game_once_released(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.hold(ls, a, 2.0)
        self.assertEqual((a.ls.sid is not None, a.ls.stop), (True, None))
        self.assertFalse(any(sb.ls_reset() in bytes(v) for v in self.out.values()))
        self.send(a, 0, LEAD)
        stop = a.ls.stop["frame"]
        self.play(ls, 80, upto=stop)
        self.until(lambda: a.ls.sid is None, 3, "the host ends the session once every console is at the frame")
        self.assertTrue(all(self.out[n].endswith(sb.ls_reset()) for n in "ABC"))

    def test_a_leave_never_released_acts_after_ls_leave_hold_s(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        t0 = self.clock()
        self.hold(ls, b, sb.LS_LEAVE_HOLD_S - 0.5)                      # a console in a wait resends one run's pad
        self.assertIsNotNone(b.ls.sid)
        self.until(lambda: b.ls.sid is None, 1.0, "the leave acts at the cap")
        self.assertGreaterEqual(self.clock() - t0, sb.LS_LEAVE_HOLD_S)
        self.assertTrue(self.out["B"].endswith(sb.ls_reset()))

    def test_the_hosts_end_waits_for_a_seat_still_holding_its_leave(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        t0 = self.clock()
        self.send(b, 0x0F, LEAVE)
        self.press(a)                                                   # the host ends the game while B holds
        stop = a.ls.stop["frame"]
        self.until(lambda: b.ls.stop is not None and c.ls.stop is not None, 3, "every console hears the stop")
        self.hold(ls, b, 1.5, upto=stop)
        self.until(lambda: c.ls.sid is None, 3, "the host's end reaches C")
        self.assertIsNotNone(b.ls.sid)
        self.assertNotIn(sb.ls_reset(), bytes(self.out["B"]))
        self.until(lambda: b.ls.sid is None, sb.LS_LEAVE_HOLD_S, "B ends at the cap")
        self.assertGreaterEqual(self.clock() - t0, sb.LS_LEAVE_HOLD_S)
        self.assertTrue(self.out["B"].endswith(sb.ls_reset()))

    def test_a_switch_waits_for_the_hosts_own_held_leave(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        t0 = self.clock()
        self.send(a, 0x0F, LEAVE)
        self.assertEqual(a.rooms.switch(GH), (0, 0))                    # the panel switches while A's player holds
        stop = a.ls.stop["frame"]
        self.until(lambda: b.ls.stop is not None and c.ls.stop is not None, 3, "every console hears the stop")
        self.hold(ls, a, 2.0, upto=stop)
        self.assertIsNotNone(a.ls.sid)
        self.assertFalse(any(sb.ls_reset() in bytes(v) for v in self.out.values()))
        self.until(lambda: a.ls.sid is None, sb.LS_LEAVE_HOLD_S, "the switch goes on at the cap")
        self.assertGreaterEqual(self.clock() - t0, sb.LS_LEAVE_HOLD_S)
        self.assertTrue(self.out["A"].endswith(sb.ls_reset()))

    def test_the_hosts_end_of_the_game_waits_for_a_held_leave(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.send(b, 0x0F, LEAVE)
        self.assertEqual(a.rooms.end_game(), (0, 0))
        self.hold(ls, b, 1.0)
        self.assertEqual((a.ls.sid, c.ls.sid), (None, None))
        self.assertIsNotNone(b.ls.sid)                                  # its MiSTer's lobby reload waits too
        self.send(b, 0, LEAD)
        self.assertIsNone(b.ls.sid)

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
        c.ls.end("its call ended")                                      # C says BYE and goes: the 120 s rule
        c.saturn_bye = True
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
        b._send = (lambda send: lambda t, body, q: send(t, body[:-3] if t == sb.D_INFO else body, q))(b._send)
        b._info_all()
        self.advance(1.0)
        self.assertEqual(p.xflags, 0)
        self.assertTrue(p.lflags & sb.L_LOADING)                        # what an older helper holds a seat for


class Ctl(test_rooms.Rooms):
    """--debug-remote in a lockstep game (unattended runs): ctl pad ORs its buttons into our own seat's pad at the runs
    it names, before the pad leaves our helper, so every console's bundles carry it; ctl menu holds A+B+C+Start, our
    player's leave."""
    play, bundles, room3, send = test_switch.Switch.play, test_switch.Switch.bundles, Leave.room3, Leave.send

    def ctl(self, l, pad, fields, remote=True):
        l.debug_remote = remote
        return l.ls.ctl_pad(pad, fields, "pad %s %d" % (sb.pad_names(pad), fields))

    def test_a_ctl_pad_is_in_every_bundle_at_its_runs_on_our_seat_only(self):
        a, b, c = ls = self.room3()
        self.play(ls, 30)
        self.advance(0.5)
        got = self.ctl(b, sb.PAD_BITS["A"], 10)
        first = self.runs["B"]
        self.assertTrue(got.startswith("ok"), got)
        self.assertIn("runs %d-%d" % (first, first + 9), got)
        self.play(ls, 60)
        self.advance(1.0)
        rows = {l.name: self.bundles(l.name) for l in ls}
        n = min(len(v) for v in rows.values())
        d = a.ls.delay
        self.assertGreater(n, first + 10 + d)
        self.assertEqual(rows["B"][:n], rows["A"][:n])
        self.assertEqual(rows["C"][:n], rows["A"][:n])
        for i, l in enumerate(ls):
            s = l.ls.seat
            for r in range(n - d):
                held = l is b and first <= r < first + 10
                self.assertEqual(rows["A"][r + d][s], sb.ls_pad(pad_of(i)(r) | (0x04 if held else 0)), (l.name, r))

    def test_ctl_menu_is_our_players_leave_acted_on_once_released(self):
        a, b, c = ls = self.room3()
        self.play(ls, 40)
        self.advance(0.5)
        sid = a.ls.sid
        got = self.ctl(b, sb.PAD_ABCS, sb.PAD_COMBO_FIELDS)
        self.assertTrue(got.startswith("ok"), got)
        self.play(ls, sb.PAD_COMBO_FIELDS - 2)
        self.assertIsNotNone(b.ls.sid)                                  # held: a reset now boots the CD player
        self.assertNotIn(sb.ls_reset(), bytes(self.out["B"]))
        self.play(ls, 3)
        self.assertIsNone(b.ls.sid)
        self.assertTrue(self.out["B"].endswith(sb.ls_reset()))          # the hook's reset, as for the player's own
        self.assertEqual((a.returning, b.returning, c.returning), (False, True, False))
        self.advance(1.0)
        before = len(self.bundles("A"))
        self.play([a, c], 40)
        self.advance(1.0)
        rows = self.bundles("A")
        self.assertEqual(a.ls.sid, sid)
        self.assertGreater(len(rows), before + 30)
        self.assertEqual({row[1] for row in rows[before:]}, {0})        # B's port: an idle pad

    def test_without_debug_remote_nothing_is_held(self):
        a, b, c = ls = self.room3()
        self.play(ls, 30)
        self.advance(0.5)
        got = self.ctl(b, sb.PAD_BITS["A"], 10, remote=False)
        self.assertTrue(got.startswith("error"), got)
        self.assertIsNone(b.ls.ctl)
        got = self.ctl(b, sb.PAD_ABCS, sb.PAD_COMBO_FIELDS, remote=False)
        self.assertTrue(got.startswith("error"), got)
        self.play(ls, 60)
        self.advance(1.0)
        self.assertIsNotNone(b.ls.sid)
        rows = self.bundles("A")
        d = a.ls.delay
        for r in range(len(rows) - d):
            self.assertEqual(rows[r + d][b.ls.seat], sb.ls_pad(pad_of(1)(r)), r)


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


class NoShow(test_rooms.Rooms):
    """A console whose game never boots after GO: its helper loads the disc again once, and the host plays on
    without it."""
    room3, bundles = Leave.room3, Leave.bundles

    def helper(self, l, launcher=None, shelf=None):
        h = test_switch.Loads.helper(self, l, launcher)
        if shelf is not None:
            h.shelf = shelf
        return h

    def hello_game(self, h, call, game, caps):
        return Method.hello_game(self, h, call, game, caps)

    def poll(self, h, call):
        return Method.poll(self, h, call)

    def run_runs(self, ls, n, hashes=None):
        """n runs on each console, hashes: {name: value} sent on every 4th run."""
        for _ in range(n):
            for l in ls:
                r = self.runs[l.name]
                info = sb.LS_VALID | hashes[l.name] if hashes and r % 4 == 0 else 0
                l.ls.from_saturn(sb.ls_up(r, pad_of("ABC".index(l.name))(r), info, l.ls.width, v2=True, lead=LEAD))
                self.runs[l.name] = r + 1
            self.advance(0.05, dt=0.05)

    def wait(self, secs, *hs):
        end = self.clock.t + secs
        while self.clock.t < end:
            self.step(0.25)
            for h in hs:
                h.tick()

    def mister(self):
        class Shelf:
            busy, lobby = False, None

            def find(self, game):
                return {"cue": "/online/BM/BM.cue", "title": "SATURN BOMBERMAN"} if game == BM else None

            def mgl_path(self, cue):
                return cue

            def refresh(self):
                pass

            def listing(self):
                return [(BM, "SATURN BOMBERMAN")]

            def plain(self):
                return False

        class Launcher:
            mgl, cmd = "/tmp/x.mgl", "/dev/MiSTer_cmd"

            def __init__(self):
                self.written, self.loads = [], 0

            def available(self):
                return True

            def loading(self):
                return False

            def write_mgl(self, path):
                self.written.append(path)

            def load(self):
                self.loads += 1
        return Launcher(), Shelf()

    def test_the_host_plays_on_without_a_seat_whose_game_never_sent_a_run(self):
        a, b, c = ls = self.room3()
        self.run_runs([a, b], 20)                                       # C's game never boots
        self.advance(SLOW_LOAD_S)
        self.assertEqual(self.bundles("A"), [])                         # a slow load is still waited for
        self.advance(sb.LS_NO_SHOW_S + 5 - SLOW_LOAD_S)
        self.run_runs([a, b], 60)
        rows = self.bundles("A")
        self.assertGreater(len(rows), 40)
        self.assertEqual({row[2] for row in rows}, {0})                 # C's port: an idle pad
        self.assertEqual(self.bundles("B"), rows[:len(self.bundles("B"))])
        self.assertIn(2, a.ls.relay.dead)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        self.assertIn("C didn't load - playing on without them", a.rooms.news[1])
        self.assertIn("C didn't load: playing on", b.rooms.news_now()[1])

    def test_the_no_show_clock_starts_with_the_session_not_the_countdown(self):
        self.addCleanup(setattr, sb, "START_COUNT_S", sb.START_COUNT_S)
        sb.START_COUNT_S = 30.0
        a, b, c = ls = self.room3(count=sb.START_COUNT_S)
        self.run_runs([a, b], 20)
        self.advance(sb.LS_NO_SHOW_S - 15)
        self.run_runs([a, b], 20)
        self.assertEqual(a.ls.relay.dead, set())                        # Start pressed + 90 s: still waited for
        self.advance(15)
        self.run_runs([a, b], 20)
        self.assertIn(2, a.ls.relay.dead)
        self.assertIn("C didn't load - playing on without them", a.rooms.news[1])

    def test_a_slow_load_and_a_later_stall_are_never_given_up_on(self):
        a, b, c = ls = self.room3()
        self.run_runs([a, b], 20)
        self.advance(SLOW_LOAD_S)
        self.run_runs([c], 20)                                          # C's run 0 at last: every console lines up
        self.run_runs(ls, 20)
        self.run_runs([a, b], int((sb.LS_NO_SHOW_S + 10) * 20))        # then C loads, silent, mid-game
        self.run_runs(ls, 40)
        rows = self.bundles("A")
        self.assertGreater(len(rows), 40)
        self.assertNotEqual({row[2] for row in rows}, {0})              # C's pads play
        self.assertEqual(a.ls.relay.dead, set())

    def test_the_hosts_own_console_is_left_to_its_boot_retry(self):
        a, b, c = ls = self.room3()
        self.run_runs([b, c], 20)
        self.advance(sb.LS_NO_SHOW_S + 10)
        self.assertEqual(a.ls.relay.dead, set())

    def test_nobody_is_given_up_on_while_no_game_has_run(self):
        a, b, c = ls = self.room3()
        self.advance(sb.LS_NO_SHOW_S + 10)
        self.assertEqual(a.ls.relay.dead, set())
        self.run_runs(ls, 40)
        self.assertNotEqual({row[2] for row in self.bundles("A")}, {0})

    def test_a_late_game_after_the_give_up_stays_an_idle_pad(self):
        a, b, c = ls = self.room3()
        self.run_runs([a, b], 30, hashes={"A": 1, "B": 1})
        self.advance(sb.LS_NO_SHOW_S + 5)
        self.run_runs([a, b], 30, hashes={"A": 1, "B": 1})
        self.assertIn(2, a.ls.relay.dead)
        self.run_runs([c], 40, hashes={"C": 2})                         # its game boots after all, out of step
        self.run_runs([a, b], 20, hashes={"A": 1, "B": 1})
        self.assertEqual({row[2] for row in self.bundles("A")}, {0})
        self.assertEqual(a.ls.relay.desync, 0)
        self.assertEqual(self.bundles("C"), [])                         # no bundles: it never joins mid-game

    def test_a_mister_loads_the_disc_again_once_and_the_seat_plays(self):
        a, b, c = ls = self.room3()
        launcher, shelf = self.mister()
        h = self.helper(c, launcher, shelf)
        h.game = BM                                                     # its switchboard said GO (room3)
        self.run_runs([a, b], 10)
        self.wait(sb.LS_BOOT_RETRY_S - 5, h)
        self.assertEqual(launcher.loads, 0)
        self.wait(10, h)
        self.assertEqual((launcher.loads, launcher.written), (1, ["/online/BM/BM.cue"]))
        call = h.new_call()                                             # the disc's switchboard is back
        self.assertEqual(self.hello_game(h, call, BM, DISC), sb.T_WELCOME)
        sid = c.ls.sid
        t, _, body = self.poll(h, call)
        self.assertEqual((t, c.ls.sid, body), (sb.T_START, sid, c.ls.start_body))
        h.handle(call, sb.T_GO, 4, bytes([0]) + struct.pack(">I", BM))
        self.assertTrue(c.ls.active)
        self.run_runs([c], 10)
        self.run_runs(ls, 40)
        rows = self.bundles("A")
        self.assertGreater(len(rows), 30)
        self.assertNotEqual({row[2] for row in rows}, {0})              # C plays
        self.assertEqual(a.ls.relay.dead, set())
        self.wait(sb.LS_BOOT_RETRY_S * 2, h)
        self.assertEqual(launcher.loads, 1)

    def test_the_discs_hello_pair_after_the_retry_still_gets_start(self):
        a, b, c = ls = self.room3()
        launcher, shelf = self.mister()
        h = self.helper(c, launcher, shelf)
        h.game = BM
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        self.assertEqual(launcher.loads, 1)
        sid = c.ls.sid
        call = h.new_call()
        self.assertEqual(self.hello_game(h, call, BM, DISC), sb.T_WELCOME)
        self.assertEqual(self.hello_game(h, call, BM, DISC | sb.CAP_LOADS_DISCS), sb.T_WELCOME)   # the probe's HELLO
        t, _, body = self.poll(h, call)
        self.assertEqual((t, c.ls.sid, body), (sb.T_START, sid, c.ls.start_body))

    def test_a_satiator_is_sent_load_again_once_its_switchboard_calls_back(self):
        a, b, c = ls = self.room3()
        h = self.helper(c)
        call = h.new_call()
        call["hello"], h.game, h.saturn_caps = True, BM, DISC | sb.CAP_LOADS_DISCS     # its switchboard said GO
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        sid = c.ls.sid
        h.call_ended(call)                                              # its player resets the console
        self.assertEqual(c.ls.sid, sid)                                 # the session waits for it
        call = h.new_call()
        self.hello_game(h, call, 0, MENU)                               # the Satiator menu calls back
        t, _, body = self.poll(h, call)
        self.assertEqual((t, struct.unpack(">I", body[:4])[0]), (sb.T_LOAD, BM))
        h.handle(call, sb.T_LOADING, 5, struct.pack(">IB", BM, 0))
        call = h.new_call()
        self.hello_game(h, call, 0, MENU)                               # the load failed: not sent round again
        self.assertEqual(self.poll(h, call)[0], sb.T_STATE)
        call = h.new_call()
        self.hello_game(h, call, BM, DISC | sb.CAP_LOADS_DISCS)
        self.assertEqual(self.poll(h, call)[0], sb.T_START)

    def mister_back_after(self, back):
        a, b, c = ls = self.room3()
        launcher, shelf = self.mister()
        h = self.helper(c, launcher, shelf)
        call = h.new_call()
        call["hello"], h.game = True, BM
        self.run_runs([a, b], 10)
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        self.assertEqual(launcher.loads, 1)
        sid = c.ls.sid
        h.call_ended(call)                                              # load_core drops the call
        self.wait(back, h)                                              # core + disc boot + dial
        self.assertEqual(c.ls.sid, sid)
        call = h.new_call()
        self.hello_game(h, call, BM, DISC)
        t, _, body = self.poll(h, call)
        self.assertEqual((t, body), (sb.T_START, c.ls.start_body))

    def test_a_mister_whose_call_drops_on_the_retry_gets_start_25s_later(self):
        self.mister_back_after(25)

    def test_a_mister_whose_call_drops_on_the_retry_gets_start_40s_later(self):
        self.mister_back_after(40)

    def satiator_back_after(self, back):
        a, b, c = ls = self.room3()
        h = self.helper(c)
        call = h.new_call()
        call["hello"], h.game, h.saturn_caps = True, BM, DISC | sb.CAP_LOADS_DISCS
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        sid = c.ls.sid
        h.call_ended(call)                                              # its player resets the console
        self.wait(back, h)                                              # menu boot + Online + dial
        self.assertEqual(c.ls.sid, sid)
        call = h.new_call()
        self.hello_game(h, call, 0, MENU)
        t, _, body = self.poll(h, call)
        self.assertEqual((t, struct.unpack(">I", body[:4])[0]), (sb.T_LOAD, BM))

    def test_a_satiator_reset_slowly_after_the_retry_gets_load_25s_later(self):
        self.satiator_back_after(25)

    def test_a_satiator_reset_slowly_after_the_retry_gets_load_40s_later(self):
        self.satiator_back_after(40)

    def test_a_retried_seat_that_never_comes_back_is_still_let_go(self):
        a, b, c = ls = self.room3()
        launcher, shelf = self.mister()
        h = self.helper(c, launcher, shelf)
        call = h.new_call()
        call["hello"], h.game = True, BM
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        h.call_ended(call)
        self.wait(50, h)
        call = h.new_call()                                             # back, then gone again before its GO
        self.hello_game(h, call, BM, DISC)
        h.call_ended(call)
        self.wait(sb.LS_NO_SHOW_S - 60, h)
        self.assertIsNotNone(c.ls.sid)
        self.wait(15, h)                                                # the wait counts from the retry
        self.assertIsNone(c.ls.sid)

    def test_a_console_back_without_the_retry_leaves_as_before(self):
        a, b, c = ls = self.room3()
        launcher, shelf = self.mister()
        h = self.helper(c, launcher, shelf)
        h.game = BM
        self.run_runs([c], 5)
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        self.assertEqual(launcher.loads, 0)                             # its game ran: no retry
        self.hello_game(h, h.new_call(), BM, DISC)
        self.assertIsNone(c.ls.sid)

    # Guardian Heroes plays its ~2 minute intro movie unless its player presses Start: its first run comes later than
    # LS_NO_SHOW_S, so the game has its own wait (ROOM_NO_SHOW_S)
    GH_FIRST_RUN_S = 120.0

    def test_a_guardian_heroes_seat_still_in_its_intro_movie_is_waited_for(self):
        a, b, c = ls = self.room3(game=GH)
        self.run_runs([a, b], 20)                                       # A and B skipped the movie
        self.advance(self.GH_FIRST_RUN_S - 1)
        self.run_runs([a, b], 20)
        self.assertEqual(a.ls.relay.dead, set())                        # past 90 s: still waited for
        self.run_runs([c], 20)                                          # C's first run at ~120 s
        self.run_runs(ls, 40)
        self.assertEqual(a.ls.relay.dead, set())
        rows = [row for _, row in sb.LsDownParser(3, a.ls.width).feed(bytes(self.out["A"]))]
        self.assertGreater(len(rows), 20)
        self.assertNotEqual({row[4:6] for row in rows}, {bytes(2)})        # C's pads play (two bytes a seat)

    def test_a_guardian_heroes_seat_is_given_up_on_at_its_own_wait(self):
        a, b, c = ls = self.room3(game=GH)
        self.run_runs([a, b], 20)
        with self.assertLogs(sb.log, "INFO") as logs:
            self.advance(185 - 1)
            self.run_runs([a, b], 20)
        self.assertIn(2, a.ls.relay.dead)
        self.assertTrue(any("no sign of its console in 180 s" in m for m in logs.output))
        self.assertIn("C didn't load - playing on without them", a.rooms.news[1])

    def test_another_game_is_still_given_up_on_at_ls_no_show_s(self):
        a, b, c = ls = self.room3()                                     # Bomberman
        self.run_runs([a, b], 20)
        with self.assertLogs(sb.log, "INFO") as logs:
            self.advance(sb.LS_NO_SHOW_S + 5)
            self.run_runs([a, b], 20)
        self.assertIn(2, a.ls.relay.dead)
        self.assertTrue(any("no sign of its console in 90 s" in m for m in logs.output))

    def test_a_guardian_heroes_seat_after_its_boot_retry_waits_its_games_wait(self):
        a, b, c = ls = self.room3(game=GH)
        h = self.helper(c)
        call = h.new_call()
        call["hello"], h.game, h.saturn_caps = True, GH, DISC | sb.CAP_LOADS_DISCS
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        sid = c.ls.sid
        h.call_ended(call)                                              # its player resets the console
        self.wait(self.GH_FIRST_RUN_S, h)                               # menu boot + Online + dial + the movie
        self.assertEqual(c.ls.sid, sid)
        self.wait(185 - self.GH_FIRST_RUN_S, h)
        self.assertIsNone(c.ls.sid)

    def edge2(self, game):
        """A and B in a --sync edge room playing game; both said GO."""
        a, b = self.group("A", "B", games=GAMES)
        for l in (a, b):
            l.sync = "edge"
            l._info_all()
            l.ls = sb.Lockstep(l)
            l.ls.deliver = lambda data: True
        self.advance(2.0)
        a.rooms.create()
        a.rooms.set_game(game)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start()[0], 0)
        self.advance(1.0)
        for l in (a, b):
            l.set_local(game=game, where=sb.W_SWITCHBOARD, title=GAMES[game])
        self.advance(2.0)
        for l in (a, b):
            self.assertTrue(l.ls.go(game), l.name)
            self.assertIsNotNone(l.ls.edge, l.name)
        return a, b

    def edge_unheard(self, game, secs):
        """--sync edge: B's helper never heard by the host (A) for secs while A plays; is B's seat dropped?"""
        a, b = self.edge2(game)
        for run in range(int(secs / 0.05)):
            a.ls.edge.heard.pop(1, None)
            a.ls.from_saturn(sb.ls_up(run, pad_of(0)(run), width=a.ls.width, v2=True, lead=LEAD))
            self.advance(0.05, dt=0.05)
        return a.ls.edge.gone(1)

    def test_with_sync_edge_a_guardian_heroes_seat_never_heard_is_waited_for_its_games_wait(self):
        self.assertFalse(self.edge_unheard(GH, self.GH_FIRST_RUN_S))

    def test_with_sync_edge_another_games_seat_never_heard_is_dropped_after_ls_no_show_s(self):
        self.assertTrue(self.edge_unheard(BM, sb.LS_NO_SHOW_S + sb.LS_LOST_S + 2))

    # The no-show clock runs from the last sign of life of the seat's console (its GO, a reload, any byte from it), as
    # its helper reports it in LS_IN, not from the session's start
    def booting(self, c, secs, every=10, others=()):
        """secs (whole) with no first run from c, its Saturn sending a byte every `every` s (None: nothing) while the
        others run. Returns when its last byte went."""
        last = None
        for i in range(int(secs)):
            if every is not None and i % every == 0:
                c.ls.from_saturn(b"\0")
                last = self.clock()
            self.run_runs(list(others), 1)
            self.advance(0.95)
        return last

    def test_a_seat_booting_150_s_while_its_console_shows_life_is_waited_for(self):
        a, b, c = ls = self.room3()                                     # Bomberman: LS_NO_SHOW_S
        with self.assertLogs(sb.log, "INFO") as logs:
            self.booting(c, 150, others=(a, b))
        self.assertEqual(a.ls.relay.dead, set())
        said = [m for m in logs.output if "still booting" in m]
        self.assertEqual(len(said), 1, said)                            # once, when the old rule would have dropped it
        self.assertIn("C has no first run 9", said[0])
        self.run_runs([c], 20)
        self.run_runs(ls, 40)
        self.assertEqual(a.ls.relay.dead, set())
        self.assertNotEqual({row[2] for row in self.bundles("A")}, {0})  # C's pads play

    def test_a_seat_whose_console_goes_silent_is_given_up_on_the_bound_after_its_last_sign(self):
        a, b, c = ls = self.room3()
        last = self.booting(c, 61, others=(a, b))                       # its last byte 60 s in
        self.booting(c, last + sb.LS_NO_SHOW_S - 3 - self.clock(), every=None, others=(a, b))
        self.assertEqual(a.ls.relay.dead, set())
        with self.assertLogs(sb.log, "INFO") as logs:
            self.booting(c, 6, every=None, others=(a, b))
        self.assertIn(2, a.ls.relay.dead)
        self.assertTrue(any("no sign of its console in 90 s" in m for m in logs.output))
        self.assertIn("C didn't load - playing on without them", a.rooms.news[1])

    def test_an_older_seat_helper_is_judged_from_the_session_start_as_before(self):
        a, b, c = ls = self.room3()
        send = c._send

        def old(dtype, body, p):                                        # LS_IN without the life trailer (flags 08)
            if dtype == sb.D_LS_IN:
                body = bytearray(body[:-2])
                body[-16] &= ~8
            return send(dtype, bytes(body), p)
        c._send = old
        self.booting(c, sb.LS_NO_SHOW_S + 5, others=(a, b))
        self.assertIn(2, a.ls.relay.dead)

    def test_an_old_hook_silent_until_its_first_run_is_waited_for_the_bound_from_its_go(self):
        a, b, c = ls = self.room3()
        self.booting(c, sb.LS_NO_SHOW_S - 10, every=None, others=(a, b))
        self.run_runs([c], 20)                                          # its first run, nothing before it
        self.run_runs(ls, 40)
        self.assertEqual(a.ls.relay.dead, set())
        self.assertNotEqual({row[2] for row in self.bundles("A")}, {0})

    def test_a_reloaded_seats_boot_is_waited_for_from_its_new_go(self):
        a, b, c = ls = self.room3()
        launcher, shelf = self.mister()
        h = self.helper(c, launcher, shelf)
        call = h.new_call()
        call["hello"], h.game = True, BM
        self.run_runs([a, b], 10)
        self.wait(sb.LS_BOOT_RETRY_S + 1, h)
        self.assertEqual(launcher.loads, 1)
        h.call_ended(call)                                              # load_core drops the call
        self.wait(65, h)                                                # back past its first GO + LS_NO_SHOW_S
        call = h.new_call()
        self.hello_game(h, call, BM, DISC)
        self.assertEqual(self.poll(h, call)[0], sb.T_START)
        h.handle(call, sb.T_GO, 4, bytes([0]) + struct.pack(">I", BM))
        self.assertTrue(c.ls.active)
        for _ in range(6):                                              # its game boots 60 s from its new GO
            self.run_runs([a, b], 10)
            self.wait(9.5, h)
        self.assertEqual(a.ls.relay.dead, set())                        # ~160 s into the session
        self.run_runs([c], 10)
        self.run_runs(ls, 40)
        self.assertEqual(a.ls.relay.dead, set())
        self.assertNotEqual({row[2] for row in self.bundles("A")}, {0})

    def satiator_silent_after_go(self):
        a, b, c = ls = self.room3()
        h = self.helper(c)
        call = h.new_call()
        call["hello"], h.game, h.saturn_caps = True, BM, DISC | sb.CAP_LOADS_DISCS     # its switchboard said GO
        for _ in range(3):
            self.run_runs([a, b], 10)
            self.wait(sb.LS_BOOT_RETRY_S / 3 + 0.5, h)
        self.assertIsNotNone(c.ls.boot_retry)                           # retried: LOAD waits for its call back
        return a, b, c, h, call

    def test_a_silent_satiator_is_let_go_from_its_last_sign_not_its_deferred_retry(self):
        a, b, c, h, call = self.satiator_silent_after_go()
        for _ in range(10):                                             # hung in the CD player, its call still up
            self.run_runs([a, b], 10)
            self.wait(5, h)
        self.assertNotIn(2, a.ls.relay.dead)                            # ~88 s after the session's start
        for _ in range(4):
            self.run_runs([a, b], 10)
            self.wait(5, h)
        self.assertIn(2, a.ls.relay.dead)                               # by ~110 s, not the retry + 90 s

    def test_a_satiator_menu_calling_back_after_the_retry_is_life(self):
        a, b, c, h, call = self.satiator_silent_after_go()
        h.call_ended(call)
        self.wait(40, h)                                                # its player resets: the menu boots
        call = h.new_call()
        self.hello_game(h, call, 0, MENU)                               # ~72 s in: its menu calls back
        self.assertEqual(self.poll(h, call)[0], sb.T_LOAD)
        h.handle(call, sb.T_LOADING, 5, struct.pack(">IB", BM, 0))
        h.call_ended(call)
        for _ in range(7):                                              # the disc boots slowly
            self.run_runs([a, b], 10)
            self.wait(4.5, h)
        self.assertNotIn(2, a.ls.relay.dead)                            # ~110 s in, 35 s after the call back
        call = h.new_call()
        self.hello_game(h, call, BM, DISC | sb.CAP_LOADS_DISCS)
        self.assertEqual(self.poll(h, call)[0], sb.T_START)

    def test_a_console_sending_bytes_is_not_loaded_again_until_it_goes_silent(self):
        a, b, c = ls = self.room3()
        launcher, shelf = self.mister()
        h = self.helper(c, launcher, shelf)
        h.game = BM
        for _ in range(6):
            c.ls.from_saturn(b"\0")
            self.wait(10, h)
        self.assertEqual(launcher.loads, 0)
        self.wait(sb.LS_BOOT_RETRY_S - 5, h)
        self.assertEqual(launcher.loads, 1)

    def test_the_no_show_wait_by_game(self):
        self.assertEqual(sb.game_no_show_s("GUARDIAN HEROES"), 180.0)
        self.assertEqual(sb.game_no_show_s("", 0xE7558C56), 180.0)      # the lockstep disc by its match id
        self.assertEqual(sb.game_no_show_s("SATURN BOMBERMAN"), sb.LS_NO_SHOW_S)
        self.assertEqual(sb.game_no_show_s("SOME RELAY GAME"), sb.LS_NO_SHOW_S)


class CancelledStart(test_rooms.Rooms):
    """A Satiator disc booted for a room start that was cancelled goes back to the menu (LOADING of LOBBY_PICK); the
    reason waits for the menu's first ROOM? instead of lapsing while the console resets and redials."""
    bm_room, on_disc = test_rooms.StartFlow.bm_room, test_rooms.StartFlow.on_disc
    helper = test_rooms.Saturn.helper

    def news_on(self, h, call, text=b"A cancelled the start"):
        t, _, body = sb.Decoder().feed(h.handle(call, sb.T_ROOM_Q, 40, b"\0"))[0]
        self.assertEqual(t, sb.T_ROOM)
        return text in body

    def cancelled(self, back, during=None):
        a, b = self.bm_room("A", "B")
        hb, cb = self.helper(b)
        a.rooms.start()
        self.on_disc(a, b)
        self.advance(1.0)
        self.assertEqual(a.rooms.decide(sb.DEC_CANCEL), (0, 0))
        self.advance(1.0)
        self.assertTrue(self.news_on(hb, cb))                       # what B's disc reads before it leaves
        if back:
            hb.handle(cb, sb.T_LOADING, 41, struct.pack(">IB", sb.LOBBY_PICK, 0))
        hb.call_ended(cb)
        self.advance(10.0, dt=1.0)                                  # SYSRES, Aether boots and redials
        if during:
            during(a)
        self.advance(30.0, dt=1.0)
        call = hb.new_call()
        hello = bytes([5]) + struct.pack(">II", MENU, 0) + bytes([2]) + b"AE"
        self.assertEqual(sb.Decoder().feed(hb.handle(call, sb.T_HELLO, 42, hello))[0][0], sb.T_WELCOME)
        return hb, call

    def test_the_reason_reaches_the_menu_the_disc_went_back_to(self):
        hb, call = self.cancelled(back=True)
        self.assertTrue(self.news_on(hb, call))
        self.assertTrue(self.news_on(hb, call))                     # read twice: still there
        self.advance(sb.NEWS_S + 1, dt=1.0)
        self.assertFalse(self.news_on(hb, call))                    # then it lapses as any news does

    def test_news_told_while_the_console_returns_waits_too(self):
        # the host's no-show line (Lockstep.seat_left) told after B's LOADING of the menu
        hb, call = self.cancelled(back=True, during=lambda a: a.rooms.game_news(
            "C didn't load - playing on without them", "C didn't load: playing on"))
        self.assertTrue(self.news_on(hb, call, b"C didn't load"))
        self.advance(sb.NEWS_S + 1, dt=1.0)
        self.assertFalse(self.news_on(hb, call, b"C didn't load"))

    def test_without_the_return_the_news_lapses_as_before(self):
        hb, call = self.cancelled(back=False)
        self.assertFalse(self.news_on(hb, call))


class Feed(unittest.TestCase):
    def test_the_leave_pad_never_goes_on_and_the_rest_are_idle(self):
        f = sb.LsFeed(0, 2, 4)
        got = f.feed(b"".join(sb.ls_up(r, pad_of(0)(r), 0, v2=True, lead=LEAD) for r in range(3)))
        self.assertEqual(got, [(r + 4, pad_of(0)(r)) for r in range(3)])
        got = f.feed(sb.ls_up(3, 0x0F, 0, v2=True, lead=LEAVE) + sb.ls_up(5, 0x3B, 0, v2=True, lead=LEAD))
        self.assertEqual(got, [(7, 0), (8, 0), (9, 0)])
        self.assertTrue(f.leaving)

    def test_only_a_current_runs_packet_releases_the_leave(self):
        t = [0.0]
        f = sb.LsFeed(0, 2, 4, clock=lambda: t[0])
        f.feed(sb.ls_up(0, 0, 0, v2=True, lead=LEAD) + sb.ls_up(1, 0x0F, 0, v2=True, lead=LEAVE))
        self.assertTrue(f.leave_held(t[0]))
        f.feed(sb.ls_up(0, 0, 0, v2=True, lead=LEAD))                  # a keepalive's old run: pad 0
        self.assertTrue(f.leave_held(t[0]))
        f.feed(sb.ls_up(2, 0x0F, sb.LS_STALL, v2=True, lead=LEAVE))
        t[0] = sb.LS_LEAVE_HOLD_S
        self.assertFalse(f.leave_held(t[0]))
        t[0] = 0.0
        f.feed(sb.ls_up(3, 0, 0, v2=True, lead=LEAD))
        self.assertFalse(f.leave_held(t[0]))
        self.assertTrue(f.leaving)


if __name__ == "__main__":
    unittest.main()
