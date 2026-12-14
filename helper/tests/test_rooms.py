#!/usr/bin/env python3
"""Rooms: a host, a game picked in the room, seats, invites, requests, watchers and the start.
Simulated internet (test_lobby's Net, fake clock) for the room rules; real helpers on loopback for the control channel
and a lockstep start with a watcher.  /usr/bin/python3 -m unittest -v test_rooms"""

import os
import socket
import struct
import threading
import time
import unittest

import test_e2e
import test_games
import test_lobby
from test_lockstep import LsSaturn, pad_of

sb = test_lobby.sb
DH = 0xA007FED9
BM = 0xAEE297A9
LB = 0x299ABC16
DHL = 0xFE60B651     # the 2P lockstep disc
WH4 = 0x5AD43FB7     # Winter Heat 4P, which plays at its own fixed delay
BM_DELAY = sb.game_seats("SATURN BOMBERMAN")[3]


def lists(l, games):
    """l lists these games in its online folder ({id: title}), as a Helper with a shelf would."""
    rows = sorted(games.items(), key=lambda kv: kv[1])
    l.games_source = lambda: (len(rows) + 1, rows, False)


class Rooms(test_lobby.Lobby):
    def group(self, *names, games=None, home=()):
        """home: the names that share one public address (a household, linked over the LAN)."""
        ls = [self.make(n, pub="203.0.113.5", lan="10.0.0.%d" % (60 + i), port=20011 + i) if n in home else
              self.make(n) for i, n in enumerate(names)]
        self.until(lambda: self.meshed(ls), 40, "linked")
        for l in ls:
            lists(l, games or {DH: "DIE HARD ARCADE", BM: "SATURN BOMBERMAN"})
            l.rooms_client = True
            l.set_local(game=0, title="SATURN ONLINE")     # the lobby disc
            l._info_all()
        for l in ls:                            # every helper fetches the others' lists (INFO gen -> GAMES?)
            for p in l.peers.values():
                p.games_asked = 0
        self.advance(sb.GAMES_ASK_S + 2)
        return ls

    def room_of(self, l, host):
        return next((r for r in l.rooms.rooms.values() if r.host == host.hid and not r.closed), None)

    def seats(self, l):
        r = l.rooms.room()
        return [l.rooms.name_of(s[0], r) if s else None for s in r.seats] if r else None

    def watching(self, l):
        r = l.rooms.room()
        return [l.rooms.name_of(h, r) for h in r.members if r.seat_of(h) is None]


class Basics(Rooms):
    def test_a_game_with_fewer_seats_puts_the_extras_next_up_and_keeps_watchers_watching(self):
        """Picking a game with fewer seats than are taken keeps everyone seated in
        order; the seats past the game's (used()) are the NEXT UP line, and a member watching by choice stays a watcher."""
        games = {BM: "SATURN BOMBERMAN", DHL: "DIE HARD ARCADE"}
        a, b, c, d = self.group("A", "B", "C", "D", games=games)
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        rid = self.room_of(b, a).rid
        for l in (b, c):
            l.rooms.join(rid)
            self.advance(1.0)
        d.rooms.join(rid, watch=True)
        self.until(lambda: len(a.rooms.room().members) == 4, 5, "all four in the room")
        self.assertEqual(self.seats(a)[:4], ["A", "B", "C", None])
        self.assertEqual(self.watching(a), ["D"])
        a.rooms.set_game(DHL)                                       # 2 seats
        self.advance(1.0)
        r = a.rooms.room()
        self.assertEqual(a.rooms.used(r), 2)
        self.assertEqual(self.seats(a)[:3], ["A", "B", "C"])       # C past used(): NEXT UP
        self.assertEqual(self.watching(a), ["D"])                    # D watches still

    def test_create_join_leave_and_the_lobby_lists_it(self):
        a, b, c = self.group("A", "B", "C")
        err, handle = a.rooms.create()
        self.assertEqual((err, handle > 0), (0, True))
        self.until(lambda: self.room_of(b, a) is not None, 5, "B lists A's room")
        v = c.rooms.view()
        self.assertEqual([(r["host"]["name"], r["private"], r["seats"], r["taken"]) for r in v["rooms"]],
                         [("A", False, sb.ROOM_SEATS_MAX, 1)])
        self.assertEqual(sorted(p["name"] for p in v["players"]), ["B"])     # A is in a room
        self.assertEqual(b.rooms.join(self.room_of(b, a).rid), (0, 0))
        self.until(lambda: b.rooms.room() is not None, 5, "B is in A's room")
        self.assertEqual(self.seats(a)[:3], ["A", "B", None])               # first come, first seated
        self.assertEqual(self.seats(b)[:2], ["A", "B"])
        self.assertEqual(b.rooms.leave(), (0, 0))
        self.until(lambda: self.seats(a)[:2] == ["A", None], 5, "B left")
        self.assertIsNone(b.rooms.room())
        a.rooms.leave()
        self.until(lambda: self.room_of(b, a) is None and self.room_of(c, a) is None, 5, "closed everywhere")

    def test_every_room_has_twelve_seats_and_a_two_player_game_leaves_the_third_out(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
        self.until(lambda: len(self.room_of(a, a).members) == 3, 5, "both joined")
        self.assertEqual(a.rooms.set_game(BM), (0, 0))
        self.assertEqual((len(self.seats(a)), self.seats(a)[:4]), (12, ["A", "B", "C", None]))
        self.assertEqual(a.rooms.set_game(DH), (0, 0))         # still twelve seats: P3 sits out of a 2-player game
        self.assertEqual((len(self.seats(a)), self.seats(a)[:3], self.watching(a)), (12, ["A", "B", "C"], []))
        self.until(lambda: self.room_of(c, a).game == DH, 5, "C sees the game")
        self.assertEqual(a.rooms.room_tail()[:2], bytes([sb.PH_IDLE, 2]))  # the Saturn: the game uses two seats
        self.assertEqual(a.rooms.start(), (0, 2))
        st = a.rooms.room().start
        self.assertEqual((st["plays"], st["watchers"]), ([a.hid, b.hid], []))
        self.advance(1.0)
        self.assertEqual((b.want, c.want), (DH, 0))

    def test_a_game_some_members_lack_warns_the_host_and_leaves_them_out(self):
        a, b, c = self.group("A", "B", "C")
        lists(c, {DH: "DIE HARD ARCADE"})                       # C has no Bomberman
        c._info_all()
        for p in a.peers.values():
            p.games_asked = 0
        self.advance(sb.GAMES_ASK_S + 2)
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
        self.until(lambda: len(self.room_of(a, a).members) == 3, 5, "both joined")
        self.assertEqual(a.rooms.set_game(BM), (0, 1))          # arg: one member does not have it
        r = a.rooms.room()
        self.assertTrue(r.mflags[c.hid] & sb.M_NO_GAME)
        self.assertFalse(r.mflags[b.hid] & sb.M_NO_GAME)
        self.until(lambda: c.rooms.room() and c.rooms.room().mflags.get(c.hid, 0) & sb.M_NO_GAME, 5, "C sees it")
        self.assertEqual(a.rooms.start(), (0, 2))               # A and B play; C is not in it
        st = a.rooms.room().start
        self.assertEqual(st["plays"], [a.hid, b.hid])           # C's pad (P3, past the last player) is not plugged in
        self.assertNotIn(c.hid, st["watchers"])
        self.advance(1.0)
        self.assertEqual((b.want, c.want), (BM, 0))


    def test_the_saturns_room_gen_moves_on_at_every_change(self):
        a, = self.group("A")
        a.rooms.create()
        for k in range(1, 400):                         # a hash of the page repeated across one of these
            gens = a.rooms.gens()
            a.set_local(name="P%d" % (k * 7919 % 100000))
            self.assertNotEqual(a.rooms.gens()[1], gens[1], "rename %d" % k)
        self.assertEqual(a.rooms.room_body(0)[0], a.rooms.gens()[1])     # the page carries the gen STATE named
        gens = a.rooms.gens()
        a.rooms.leave()
        self.assertNotEqual(a.rooms.gens(), gens)


class Private(Rooms):
    def test_private_rooms_need_an_invite_and_accept_joins(self):
        a, b, c = self.group("A", "B", "C")
        self.assertEqual(a.rooms.invite(b.hid), (0, 0))         # play-with-me: a private room and an invite
        self.until(lambda: self.room_of(b, a) is not None, 5, "B lists it")
        r = self.room_of(c, a)
        self.until(lambda: self.room_of(c, a) is not None, 5, "C lists it")
        r = self.room_of(c, a)
        self.assertTrue(r.private)
        self.assertEqual(c.rooms.join(r.rid), (sb.E_PRIVATE, 0))
        c.rooms._req(r, sb.RQ_JOIN)                             # a helper that asks anyway is refused by the host
        self.advance(1.0)
        self.assertEqual(c.rooms.note[0], sb.E_PRIVATE)
        self.assertEqual(len(a.rooms.room().members), 1)
        self.assertTrue(b.rooms.invited(self.room_of(b, a)))
        self.assertTrue(any(x["invited"] for x in b.rooms.view()["rooms"]))
        self.assertEqual(b.rooms.answer(self.room_of(b, a).rid, True), (0, 0))
        self.until(lambda: b.rooms.room() is not None, 5, "B accepted")
        self.assertEqual(self.seats(a)[:2], ["A", "B"])
        self.assertEqual(a.rooms.room().invites, [])

    def test_decline_drops_the_invite(self):
        a, b = self.group("A", "B")
        a.rooms.invite(b.hid)
        self.until(lambda: self.room_of(b, a) is not None and b.rooms.invited(self.room_of(b, a)), 5, "invited")
        self.assertEqual(b.rooms.answer(self.room_of(b, a).rid, False), (0, 0))
        self.until(lambda: a.rooms.room().invites == [], 5, "the host saw no")
        self.assertIsNone(b.rooms.room())
        self.assertFalse(b.rooms.invited(self.room_of(b, a)))

    def test_inviting_a_saturn_without_rooms_asks_it_to_play(self):
        a, b = self.group("A", "B")
        b.rooms_client = False                                  # a game disc's switchboard: no rooms on its screen
        b._info_all()
        self.advance(1.5)
        self.assertEqual(a.rooms.invite(b.hid), (0, 1))
        self.assertEqual(a.ask, b.hid)
        self.assertIsNone(a.rooms.room())



class DelayMode(Rooms):
    """The room's input delay mode: the host's, sent with the room, and only the lockstep host acts on it."""

    def test_the_host_sets_it_every_member_sees_it_and_the_lockstep_host_follows_it_live(self):
        a, b = self.group("A", "B")
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: b.rooms.room() is not None, 5, "B is in")
        self.assertEqual(b.rooms.room().dmode, sb.DM_ADAPTIVE)             # the default
        self.assertEqual(b.rooms.set_delay_mode(sb.DM_FIXED), (sb.E_NOT_HOST, 0))
        self.assertEqual(a.rooms.set_delay_mode(len(sb.DELAY_MODES)), (sb.E_BAD_BODY, 0))
        self.assertEqual(a.rooms.do("delay", mode=sb.DM_FIXED), (0, sb.DM_FIXED))
        self.until(lambda: b.rooms.room().dmode == sb.DM_FIXED, 5, "B sees Fixed")
        self.assertEqual(b.rooms.room_tail()[-1], sb.DM_FIXED)              # its Saturn's ROOM
        self.assertEqual(b.rooms.view()["room"]["delay_mode"], "fixed")
        b.rooms.do("seat", hid=b.hid, seat=None)                             # B watches: A plays alone ...
        a.rooms.seat(b.hid, 1)                                               # ... no: the host seats B in P2
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        for l in (a, b):
            self.assertEqual((l.ls.rcfg["dmode"], l.ls.delay_mode()), (sb.DM_FIXED, sb.DM_FIXED), l.name)
        a.rooms.set_delay_mode(sb.DM_BREAKS)                                 # while it plays: from now on
        self.until(lambda: b.ls.delay_mode() == sb.DM_BREAKS, 5, "B's copy follows")
        self.assertEqual(a.ls.delay_mode(), sb.DM_BREAKS)

    def started(self, game, title):
        """A two-console room on this game in Breaks mode, started and on the disc: (host, seat)."""
        a, b = self.group("A", "B", games={game: title})
        for l in (a, b):
            l.ls = sb.Lockstep(l)
            l.ls.deliver = lambda data: True
        a.rooms.create()
        a.rooms.set_game(game)
        a.rooms.set_delay_mode(sb.DM_BREAKS)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start(), (0, 2))
        for l in (a, b):
            l.set_local(game=game, where=sb.W_SWITCHBOARD, title=title)
        self.advance(2.0)
        self.assertTrue(a.ls.pending and b.ls.pending)
        a.ls._adapt_delay()
        return a, b

    def test_a_game_with_its_own_delay_starts_at_it_whatever_the_rooms_mode(self):
        a, b = self.started(WH4, "WINTER HEAT")
        d = sb.ROOM_FIXED_DELAY["WINTER HEAT"]          # the table, not a copy of it: 10 -> 8 -> 7 broke the copy
        self.assertEqual((a.ls.delay, b.ls.delay, a.ls.game_fixed, a.ls.relay.delay_now()), (d, d, d, d))
        self.assertEqual(a.ls.relay.breaks, 0)                              # Breaks is not acted on

    def test_a_game_without_its_own_delay_follows_the_rooms_mode(self):
        a, b = self.started(BM, "SATURN BOMBERMAN")
        self.assertEqual((a.ls.delay, b.ls.delay, a.ls.game_fixed), (BM_DELAY, BM_DELAY, None))
        self.assertEqual(a.ls.relay.breaks, sb.LS_BREAK_RUNS)

    def test_an_older_helpers_room_reads_adaptive_and_an_older_reader_stops_before_the_mode(self):
        a, = self.group("A")
        a.rooms.create()
        a.rooms.set_game(BM)
        a.rooms.set_delay_mode(sb.DM_BREAKS)
        r = a.rooms.room()
        body = sb.room_pack(r, self.clock())
        new = sb.room_unpack(body, self.clock())
        self.assertEqual(new.dmode, sb.DM_BREAKS)
        old = sb.room_unpack(body[:-1], self.clock())                        # what an older host sends
        self.assertEqual(old.dmode, sb.DM_ADAPTIVE)
        for k in ("rid", "ver", "host", "game", "title", "seats", "members", "news", "phase", "ended"):
            self.assertEqual(getattr(old, k), getattr(new, k), k)            # nothing before it moved
        tail = a.rooms.room_tail()
        self.assertEqual((tail[-1], len(tail)), (sb.DM_BREAKS, 2 + 2 + len(r.news[1]) + 1 + 1))

class Seats(Rooms):
    def joined(self, n=3, game=BM):
        ls = self.group(*"ABCD"[:n])
        a = ls[0]
        a.rooms.create()
        a.rooms.set_game(game)
        self.advance(2.5)
        for l in ls[1:]:
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == n, 5, "all joined")
        self.advance(1.0)
        return ls

    def test_the_host_swaps_seats(self):
        a, b, c = self.joined()
        self.assertEqual(a.rooms.seat(c.hid, 0), (0, 0))       # C to P1: A takes C's old seat
        self.assertEqual(self.seats(a)[:3], ["C", "B", "A"])
        self.assertEqual(a.rooms.seat(b.hid, 5), (0, 0))       # B to an open seat
        self.assertEqual(self.seats(a)[:6], ["C", None, "A", None, None, "B"])
        self.until(lambda: self.seats(b)[:6] == ["C", None, "A", None, None, "B"], 5, "members see it")
        self.assertEqual(b.rooms.seat(c.hid, 1), (sb.E_NOT_HOST, 0))     # not the host: only its own seat

    def test_a_member_detaches_takes_an_open_port_and_cannot_take_a_used_one(self):
        a, b, c = self.joined()
        self.assertEqual(b.rooms.seat(b.hid, None), (0, 0))    # detach: watch
        self.until(lambda: self.watching(a) == ["B"], 5, "B watches")
        self.assertEqual(self.seats(a)[:3], ["A", None, "C"])
        self.assertEqual(b.rooms.seat(b.hid, 0), (sb.E_SEAT, 0))         # P1 is A's
        self.assertEqual(b.rooms.seat(b.hid, 6), (0, 0))       # P7 is open
        self.until(lambda: self.seats(a)[6] == "B", 5, "B took P7")
        a.rooms.set_game(DH)                                    # a two-player game: still twelve seats; B sits out
        self.until(lambda: self.room_of(b, a).game == DH, 5, "B sees the game")
        self.assertEqual(self.seats(b)[:7], ["A", None, "C", None, None, None, "B"])

    def test_requests_reach_the_host_and_are_given_or_ignored(self):
        a, b, c = self.joined()
        self.assertEqual(c.rooms.request(0), (0, 0))           # C asks for P1
        self.until(lambda: a.rooms.room().requests.get(c.hid) == 0, 5, "request arrived")
        self.assertTrue(a.rooms.room().mflags[c.hid] & sb.M_WANTS)
        self.until(lambda: c.rooms.room().requests.get(c.hid) == 0, 5, "C sees its request")
        self.assertEqual(a.rooms.grant(c.hid, True), (0, 0))   # swap: C to P1, A to P3
        self.assertEqual(self.seats(a)[:3], ["C", "B", "A"])
        b.rooms.request(0)
        self.until(lambda: b.hid in a.rooms.room().requests, 5, "B's request")
        self.assertEqual(a.rooms.grant(b.hid, False), (0, 0))  # ignored
        self.assertEqual(self.seats(a)[:3], ["C", "B", "A"])
        self.assertEqual(a.rooms.room().requests, {})
        self.assertEqual(a.rooms.grant(b.hid, True), (sb.E_NO_PEER, 0))  # nothing to give now


class Host(Rooms):
    def test_the_host_leaving_makes_the_next_player_host(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        rid = a.rooms.mine
        a.rooms.leave()
        self.until(lambda: b.rooms.hosting() and c.rooms.room() and c.rooms.room().host == b.hid, 5, "B hosts")
        self.assertEqual(b.rooms.mine, rid)
        self.assertEqual(self.seats(c)[:3], [None, "B", "C"])
        self.assertEqual(b.rooms.set_game(DH), (0, 0))         # it has full control
        self.until(lambda: self.room_of(c, b) and self.room_of(c, b).game == DH, 5, "C sees B's change")

    def test_a_host_that_goes_silent_is_replaced(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        self.net.down.add(a.sock)                               # A's helper dies: no BYE
        self.until(lambda: b.rooms.hosting(), sb.LOSS_S + sb.ROOM_LOST_S + 5, "B takes over", dt=0.5)
        self.until(lambda: c.rooms.room() and c.rooms.room().host == b.hid and
                   a.hid not in c.rooms.room().members, 10, "C follows B")
        self.assertEqual(self.seats(c)[:3], [None, "B", "C"])

    def test_leaving_the_lobby_leaves_the_room(self):
        a, b = self.group("A", "B")
        a.rooms.create()
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        b.set_online(False)
        self.until(lambda: len(a.rooms.room().members) == 1, 5, "B gone from the room")
        self.assertIsNone(b.rooms.room())


class Grace(Rooms):
    """A Saturn whose call drops unexpectedly (power cycle, reset, line loss) keeps its room and seat LOAD_HOLD_S;
    a deliberate leave (B Leave, the host's end, a BYE) does not."""

    def room3(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        return a, b, c

    @staticmethod
    def off(l):
        """l's Saturn is switched off: its call ends with no BYE (what call_ended and the server's presence do)."""
        l.set_local(where=sb.W_AWAY, partner=sb.NO_HID)
        l.set_present(False)

    @staticmethod
    def on(l):
        l.set_local(where=sb.W_SWITCHBOARD)
        l.set_present(True)

    def test_the_hosts_saturn_going_off_keeps_the_room_and_the_others_hear_it_is_reconnecting(self):
        a, b, c = self.room3()
        rid = a.rooms.mine
        self.off(a)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(b.rooms.news_now()[1], "A is reconnecting...")
        self.assertEqual(b._row_where(b.peers[a.hid], True, True), (sb.W_RECONNECTING, 0))
        self.assertEqual(self.row(b, "A")[0][0], sb.W_RETURNING)             # a Saturn knows "Returning"
        self.advance(sb.GONE_LEAVE_S + 10)                                     # past the old two minutes
        self.assertTrue(a.in_lobby)
        self.assertEqual((a.rooms.mine, a.rooms.hosting()), (rid, True))
        self.assertEqual(self.room_of(b, a).rid, rid)
        self.assertEqual(self.seats(c)[:3], ["A", "B", "C"])
        self.on(a)
        self.advance(1.0)
        self.assertEqual(b.rooms.news_now()[1], "A is back")
        self.assertNotEqual(b._row_where(b.peers[a.hid], True, True)[0], sb.W_RECONNECTING)
        self.advance(sb.LOAD_HOLD_S)
        self.assertEqual((a.rooms.mine, a.rooms.hosting(), self.seats(c)[:3]), (rid, True, ["A", "B", "C"]))

    def test_past_the_grace_the_next_member_hosts(self):
        a, b, c = self.room3()
        rid = a.rooms.mine
        self.off(a)
        self.advance(sb.LOAD_HOLD_S - 5)
        self.assertTrue(a.rooms.hosting())
        self.advance(10)
        self.until(lambda: b.rooms.hosting() and c.rooms.room() and c.rooms.room().host == b.hid, 5, "B hosts")
        self.assertEqual((b.rooms.mine, a.rooms.mine, a.lobby_state()), (rid, None, sb.LB_GONE_LEFT))
        self.assertEqual(self.seats(c)[:3], [None, "B", "C"])

    def test_a_members_saturn_going_off_keeps_its_seat_and_the_host_hears_it(self):
        a, b, c = self.room3()
        self.off(b)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual((a.rooms.news_now()[1], c.rooms.news_now()[1]), ("B is reconnecting...", "B is reconnecting..."))
        self.advance(sb.GONE_LEAVE_S + 10)
        self.assertEqual(self.seats(a)[:3], ["A", "B", "C"])
        self.on(b)
        self.advance(1.0)
        self.assertEqual(c.rooms.news_now()[1], "B is back")
        self.assertEqual(b.rooms.mine, a.rooms.mine)

    def test_a_saturn_that_says_bye_gets_no_grace(self):
        a, b, c = self.room3()
        ha, ca = Saturn.helper(self, a)
        ha.handle(ca, sb.T_BYE, 9, b"\0")
        ha.call_ended(ca)
        a.set_present(False)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertNotIn("reconnecting", b.rooms.news_now()[1])
        self.assertFalse(b.peers[a.hid].xflags & sb.X_RECONNECTING)
        self.advance(sb.GONE_LEAVE_S + 5)
        self.until(lambda: b.rooms.hosting(), 5, "B hosts at the old two minutes")

    def test_a_bye_counts_for_its_call_only(self):
        a, b, c = self.room3()
        ha, ca = Saturn.helper(self, a)
        ha.handle(ca, sb.T_BYE, 9, b"\0")
        ha.call_ended(ca)
        a.set_present(False)
        self.advance(5.0)
        ha, ca = Saturn.helper(self, a)                                         # it calls back, then its power goes
        self.advance(1.0)
        ha.call_ended(ca)
        a.set_present(False)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(b.rooms.news_now()[1], "A is reconnecting...")

    def test_a_member_kicked_while_reconnecting_is_held_no_longer(self):
        a, b, c = self.room3()
        self.off(b)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(a.rooms.kick(b.hid), (0, 0))
        self.until(lambda: b.rooms.mine is None, 5, "B out of the room")
        self.advance(sb.GONE_LEAVE_S + 5)
        self.assertFalse(b.in_lobby)                                            # the lobby's own two minutes

    def test_the_host_leaving_on_purpose_hands_over_at_once_and_gets_no_grace_after(self):
        a, b, c = self.room3()
        a.rooms.leave()                                                         # B Leave on the host's Saturn
        self.until(lambda: b.rooms.hosting(), 5, "B hosts at once")
        self.off(a)
        self.advance(1.0)
        self.assertFalse(a.held_away())
        self.assertNotIn("reconnecting", b.rooms.news_now()[1])

    def test_a_saturn_calling_back_in_the_grace_is_told_its_room(self):
        a, b, c = self.room3()
        hb, cb = Saturn.helper(self, b)
        self.off(b)
        hb.call_ended(cb)
        self.advance(30.0)
        hb, cb = Saturn.helper(self, b)                                         # the redial: HELLO, then ROOM?
        self.advance(1.0)
        t, _, body = sb.Decoder().feed(hb.handle(cb, sb.T_ROOM_Q, 4, b"\0"))[0]
        head = struct.unpack(">BBIBBBB", body[1:11])
        self.assertEqual((t, head[0] != 0, head[1] & sb.RF_MINE), (sb.T_ROOM, True, sb.RF_MINE))   # Aether: Rejoin?
        self.assertFalse(b.held_away())
        self.assertEqual(c.rooms.news_now()[1], "B is back")

    def test_a_short_silence_is_not_told_as_reconnecting(self):
        a, b, c = self.room3()
        self.off(b)
        self.advance(sb.RECONNECT_SAY_S - 2)                                   # past PRESENT_S, inside the margin
        self.assertTrue(b.held_away())
        self.assertFalse(a.peers[b.hid].xflags & sb.X_RECONNECTING)
        self.assertNotIn("B is", c.rooms.news_now()[1])
        self.on(b)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertNotIn("B is", c.rooms.news_now()[1])                         # nor "back" from what was never said
        self.off(b)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(c.rooms.news_now()[1], "B is reconnecting...")

    def test_two_members_dropping_together_are_both_in_the_news(self):
        a, b, c = self.room3()
        self.off(b)
        self.off(c)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(a.rooms.news_now()[1], "B and C are reconnecting...")
        self.on(b)
        self.on(c)
        self.advance(2.0)
        self.assertEqual(a.rooms.news_now()[1], "B and C are back")

    def test_long_names_dropping_together_are_counted_not_cut_off(self):
        a, b, c = self.room3()
        for l, n in ((b, "BBBBBBBBBBBB"), (c, "CCCCCCCCCCCC")):
            l.set_local(name=n)
            l._info_all()
        self.advance(2.0)
        self.off(b)
        self.off(c)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(a.rooms.news_now()[1], "2 players are reconnecting...")

    def test_a_new_host_is_never_a_saturn_that_is_off(self):
        a, b, c = self.room3()
        rid = a.rooms.mine
        self.off(b)
        self.advance(130.0)
        a.rooms.leave()                                                         # host A presses Leave
        self.until(lambda: c.rooms.hosting(), 5, "C hosts")
        r = c.rooms.room()
        self.assertEqual((r.rid, r.host, b.rooms.mine), (rid, c.hid, rid))
        self.assertIn(b.hid, r.members)                                         # B's seat waits for it
        self.assertEqual(c.rooms.room().news[1], "A left - C is host now")

    def test_the_hosts_grace_ending_passes_over_a_next_member_that_is_off(self):
        a, b, c = self.room3()
        rid = a.rooms.mine
        self.off(a)
        self.advance(20.0)
        self.off(b)
        self.advance(sb.LOAD_HOLD_S - 25)
        self.assertTrue(a.rooms.hosting())
        self.until(lambda: c.rooms.hosting(), 15, "C hosts when A's grace ends")
        self.assertTrue(b.held_away())                                          # B's own grace still runs
        self.assertEqual((c.rooms.mine, b.rooms.mine), (rid, rid))

    def test_a_silent_host_is_followed_by_a_member_whose_saturn_is_on(self):
        a, b, c = self.room3()
        rid = a.rooms.mine
        self.off(b)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.net.down.add(a.sock)                                              # A's helper vanishes, no handover
        self.until(lambda: c.rooms.hosting(), sb.LOSS_S + sb.ROOM_LOST_S + 5, "C hosts", dt=0.5)
        self.assertEqual((c.rooms.mine, c.rooms.news_now()[1]), (rid, "A is gone - you are the host now"))
        self.assertEqual(b.rooms.room().host, c.hid)

    def test_a_saturn_that_is_off_still_hosts_when_nobody_else_is_left(self):
        a, b, c = self.room3()
        self.off(b)
        self.off(c)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(a.rooms.next_host(a.rooms.room()), b.hid)
        a.rooms.leave()
        self.until(lambda: b.rooms.hosting(), 5, "B hosts")

    def test_a_bomberman_start_leaves_out_a_seat_that_is_off_and_keeps_it(self):
        a, b, c = self.room3()
        self.off(c)
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(a.rooms.start(), (0, 2))
        r = a.rooms.room()
        self.assertEqual((r.start["plays"], r.start["watchers"]), ([a.hid, b.hid], []))
        self.assertNotIn(c.hid, a.rooms.missing(r))
        self.assertEqual(self.seats(a)[:3], ["A", "B", "C"])                  # its seat stays for the next game

    def test_a_lockstep_start_never_waits_for_a_watcher_that_is_off(self):
        a, b, c = self.group("A", "B", "C", games={DHL: "DIE HARD ARCADE"})
        a.rooms.create()
        a.rooms.set_game(DHL)
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        self.off(c)                                                             # C, past the 2 ports, watches
        self.advance(sb.RECONNECT_SAY_S + 1)
        self.assertEqual(a.rooms.start(), (0, 2))
        r = a.rooms.room()
        self.assertEqual((r.start["plays"], r.start["watchers"]), ([a.hid, b.hid], []))
        for l in (a, b):
            l.set_local(game=DHL, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        self.assertEqual(a.rooms.missing(r), [])                                # A and B loaded: nothing waits
        self.assertIn(c.hid, r.members)


class Start(Rooms):
    def test_a_relay_room_starts_both_seats_through_the_relay(self):
        a, b, c = self.group("A", "B", "C")
        loads = {l.name: [] for l in (a, b, c)}
        for l in (a, b, c):
            l.rooms.on_start = loads[l.name].append
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        self.assertEqual(loads, {"A": [DH], "B": [DH], "C": []})   # C watches: a relay game has no watchers
        self.assertIs(a.partner_peer(), a.peers[b.hid])
        self.assertIs(b.partner_peer(), b.peers[a.hid])
        for l in (a, b):                                        # both discs' switchboards come up
            l.set_local(game=DH, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        self.assertTrue(a.patch and b.patch)
        sa, sb_ = a.start_body(), b.start_body()
        self.assertEqual((sa[6:10], sa[5] + sb_[5]), (sb_[6:10], 1))
        self.assertTrue(a.go(a.patch.idx, DH) and b.go(b.patch.idx, DH))
        self.assertEqual(c.rooms.join(self.room_of(c, a).rid), (0, 0))     # already a member: nothing changes
        d = self.make("D")
        self.until(lambda: self.room_of(d, a) is not None, 30, "D lists the room")
        self.until(lambda: self.room_of(d, a).playing, 5, "D sees it playing")
        self.assertEqual(d.rooms.join(self.room_of(d, a).rid), (0, 0))   # joins mid-game, watching
        self.until(lambda: d.hid in a.rooms.room().members, 5, "D is in")
        self.assertTrue(a.rooms.room().detached(d.hid))
        self.assertNotIn(d.hid, a.rooms.room().start["plays"])

    def test_a_lockstep_room_starts_every_seat_and_watcher_and_the_watcher_never_holds_a_frame(self):
        a, b, c, d = self.group("A", "B", "C", "D")
        out = {}
        for l in (a, b, c, d):
            l.ls = sb.Lockstep(l)
            out[l.name] = bytearray()
            l.ls.deliver = (lambda buf: lambda data: buf.extend(data) or True)(out[l.name])
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        for l in (b, c, d):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 4, 5, "joined")
        d.rooms.seat(d.hid, None)                               # D watches
        self.until(lambda: self.watching(a) == ["D"], 5, "D watches")
        self.assertEqual(a.rooms.start(), (0, 3))
        self.advance(1.0)
        for l in (a, b, c, d):
            self.assertEqual(l.want, BM, l.name)
            self.assertEqual(l.ls.pending_start(BM), (BM, "3 PLAYERS"), l.name)
        for l in (a, b, c, d):                                  # each disc's switchboard comes up
            l.set_local(game=BM, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        for l in (a, b, c, d):
            self.assertTrue(l.ls.pending, l.name)
            self.assertEqual(struct.unpack(">I", l.ls.pending[6:10])[0], sb.ls_start_seed(3, 1), l.name)
            self.assertTrue(l.ls.go(BM), l.name)
        self.assertEqual(a.ls.recv, {b.hid: 1, c.hid: 2, d.hid: 3})   # the watcher is a source, in no port
        self.assertEqual(a.ls.relay.dead, set())
        frames = {}
        for run in range(40):                                   # A, B and C play; D's Saturn sends nothing at all
            for l, seat in ((a, 0), (b, 1), (c, 2)):
                l.ls.from_saturn(sb.ls_up(run, pad_of(seat)(run)))
            self.advance(0.05, dt=0.05)
        self.assertGreaterEqual(a.ls.relay.next, 40)            # never waited for the watcher
        d.ls.from_saturn(sb.ls_up(0, 0x84))                     # the watcher's game runs; its pad is never played
        for run in range(1, 40):
            d.ls.from_saturn(sb.ls_up(run, 0x84))
            self.advance(0.05, dt=0.05)
        for name in "ABCD":
            p = sb.LsDownParser(3)
            frames[name] = [r for _, r in p.feed(bytes(out[name]))]
        self.assertGreaterEqual(len(frames["D"]), 30)
        n = min(len(v) for v in frames.values())
        for name in "BCD":
            self.assertEqual(frames[name][:n], frames["A"][:n], name)
        for f in range(BM_DELAY, n):
            want = [sb.ls_pad(pad_of(s)(f - BM_DELAY)) for s in range(3)]
            self.assertEqual(list(frames["A"][f]), want, "frame %d" % f)
        self.assertEqual((a.want, d.want), (0, 0))              # the start is used up
        self.assertTrue(a.rooms.room().playing)

    def test_with_sync_edge_a_lockstep_room_plays_edge_decided_and_its_watcher_gets_every_frame(self):
        """#20 C2: every member's helper takes --sync edge, so the room's lockstep host starts it edge-decided: each
        player's helper decides its own seat's pads and sends them to every other helper, the watcher's included;
        every console gets the same frames and none waits for the watcher."""
        a, b, c, d = self.group("A", "B", "C", "D")
        out = {}
        for l in (a, b, c, d):
            l.sync = "edge"
            l._info_all()
            l.ls = sb.Lockstep(l)
            out[l.name] = bytearray()
            l.ls.deliver = (lambda buf: lambda data: buf.extend(data) or True)(out[l.name])
        self.advance(2.0)
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        for l in (b, c, d):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 4, 5, "joined")
        d.rooms.seat(d.hid, None)                               # D watches
        self.until(lambda: self.watching(a) == ["D"], 5, "D watches")
        self.assertEqual(a.rooms.start(), (0, 3))
        self.advance(1.0)
        for l in (a, b, c, d):
            l.set_local(game=BM, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        for l in (a, b, c, d):
            self.assertTrue(l.ls.go(BM), l.name)
            self.assertIsNotNone(l.ls.edge, l.name)
        for run in range(80):                                   # A, B and C play; D only watches
            for l, seat in ((a, 0), (b, 1), (c, 2)):
                l.ls.from_saturn(sb.ls_up(run, pad_of(seat)(run)))
            d.ls.from_saturn(sb.ls_up(run, 0x84))
            self.advance(0.05, dt=0.05)
        frames = {}
        for name in "ABCD":
            p = sb.LsDownParser(3)
            frames[name] = [r for _, r in p.feed(bytes(out[name]))]
        self.assertGreaterEqual(min(len(v) for v in frames.values()), 60)
        n = min(len(v) for v in frames.values())
        for name in "BCD":
            self.assertEqual(frames[name][:n], frames["A"][:n], name)
        for f in range(BM_DELAY, n):
            want = [sb.ls_pad(pad_of(s)(f - BM_DELAY)) for s in range(3)]
            self.assertEqual(list(frames["A"][f]), want, "frame %d" % f)

    def test_with_sync_edge_every_helper_logs_the_10_s_report(self):
        """Every helper in an edge game logs the 10 s report line (frames/s, the Saturn link's bytes, the summary with its
        stalls), host and seats alike."""
        a, b = self.group("A", "B")
        for l in (a, b):
            l.sync = "edge"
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
        for l in (a, b):
            self.assertTrue(l.ls.go(BM), l.name)
            self.assertIsNotNone(l.ls.edge, l.name)
        with self.assertLogs(sb.log, "INFO") as logs:
            for run in range(260):                              # 13 s of play
                for l, seat in ((a, 0), (b, 1)):
                    l.ls.from_saturn(sb.ls_up(run, pad_of(seat)(run)))
                self.advance(0.05, dt=0.05)
        reports = [m for m in logs.output if "frames/s, Saturn link" in m]
        self.assertGreaterEqual(len(reports), 2, logs.output[-5:])     # one per helper at least
        self.assertTrue(any(" 0 frames/s" not in m for m in reports), reports)

    def test_with_sync_edge_a_room_that_falls_back_to_host_says_why(self):
        """When --sync edge falls back to host-decided (a seat's helper without edge, an empty seat, a console not on the
        disc), the host names the reason."""
        a, b = self.group("A", "B")
        for l in (a, b):
            l.sync = "edge" if l is a else None                 # B's helper does not take --sync edge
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
        with self.assertLogs(sb.log, "INFO") as logs:
            for l in (a, b):
                l.set_local(game=BM, where=sb.W_SWITCHBOARD)
            self.advance(2.0)
        self.assertTrue(a.ls.go(BM))
        self.assertIsNone(a.ls.edge)
        off = [m for m in logs.output if "--sync edge off" in m]
        self.assertEqual(len(off), 1, logs.output)
        self.assertIn("B", off[0].split("--sync edge off", 1)[1])     # names the helper without edge

    def test_a_second_start_press_is_harmless_and_seats_wait_for_the_game(self):
        a, b = self.group("A", "B")
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start(), (0, 2))
        stamp = a.rooms.room().start["stamp"]
        self.assertEqual(a.rooms.start(), (0, 2))               # pressed again: the same start, no error
        self.assertEqual(a.rooms.room().start["stamp"], stamp)
        self.assertEqual(a.rooms.room().phase, sb.PH_LOADING)
        self.assertEqual(a.rooms.seat(b.hid, 0), (sb.E_STARTING, 0))
        self.advance(1.0)
        self.assertEqual(b.rooms.room().phase, sb.PH_LOADING)

    def test_a_game_discs_panel_is_back_in_the_lobby_an_old_switchboard_is_still_in_the_game(self):
        a, b = self.group("A", "B")
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start(), (0, 2))
        for l in (a, b):
            l.set_local(where=sb.W_SWITCHBOARD, game=DH, title="DIE HARD ARCADE")
        self.advance(2.0)
        self.assertTrue(a.patch and b.patch)
        self.assertTrue(a.go(a.patch.idx, DH) and b.go(b.patch.idx, DH))
        self.advance(2.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        for l in (a, b):                                    # both reset into DH's switchboard
            l.end_patch("re-attach")
            l.rooms_client = False
            l.set_local(where=sb.W_SWITCHBOARD, game=DH, title="DIE HARD ARCADE", partner=sb.NO_HID)
            l._info_all()
        self.advance(5, dt=0.5)
        self.assertTrue(a.rooms.room().playing)             # an old switchboard: still the game's
        for l in (a, b):                                    # the panel switchboard: the lobby
            l.rooms_client = True
            l._info_all()
        self.advance(5, dt=0.5)
        self.assertFalse(a.rooms.room().playing)

    def test_start_needs_a_game_and_a_relay_game_two_players(self):
        a, b = self.group("A", "B")
        a.rooms.create()
        self.assertEqual(a.rooms.start(), (sb.E_NO_GAME, 0))
        a.rooms.set_game(DH)
        self.assertEqual(a.rooms.start(), (sb.E_NOBODY, 0))     # alone in a two-player game
        self.assertEqual(b.rooms.start(), (sb.E_NO_ROOM, 0))

    def test_a_host_alone_waits_until_someone_is_in(self):
        a, b = self.group("A", "B")
        a.rooms.create()
        a.rooms.set_game(BM)                                    # lockstep: one player would do, but not alone
        self.assertEqual(a.rooms.start(), (sb.E_NOBODY, 0))
        self.until(lambda: self.room_of(b, a) is not None, 5, "B lists A's room")
        b.rooms.join(self.room_of(b, a).rid, watch=True)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "B watches")
        self.assertEqual(a.rooms.start(), (0, 1))               # someone's in: A plays, B watches

    def started_kind(self, game, title):
        a, b = self.group("A", "B", games={game: title})
        for l in (a, b):
            l.ls = sb.Lockstep(l)
            l.ls.deliver = lambda data: True
        a.rooms.create()
        a.rooms.set_game(game, title)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start(), (0, 2))
        return a.rooms.room().start["kind"]

    def test_aethers_display_title_starts_the_lockstep_disc_by_its_match_id(self):
        self.assertEqual(self.started_kind(DHL, "DIE HARD ARCADE"), sb.K_LOCKSTEP)

    def test_the_same_title_on_the_xband_disc_still_relays(self):
        self.assertEqual(self.started_kind(DH, "DIE HARD ARCADE"), sb.K_RELAY)


class StartFlow(Rooms):
    """A lockstep room's start: who has loaded, what the host decides, and nothing left over to fire later."""

    def bm_room(self, *names):
        ls = self.group(*names)
        for l in ls:
            l.ls = sb.Lockstep(l)
            l.ls.deliver = lambda data: True
        a = ls[0]
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        for l in ls[1:]:
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == len(ls), 5, "joined")
        return ls

    def on_disc(self, *ls):
        for l in ls:
            l.set_local(game=BM, where=sb.W_SWITCHBOARD, title="SATURN BOMBERMAN")

    def test_consoles_that_never_load_hold_the_start_and_the_host_is_asked(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.assertEqual(a.rooms.start(), (0, 3))
        self.on_disc(a, b)                                      # C never loads
        self.advance(2.0)
        r = a.rooms.room()
        self.assertEqual(r.phase, sb.PH_LOADING)
        self.assertTrue(r.mflags[a.hid] & sb.M_LOADED and r.mflags[b.hid] & sb.M_LOADED)
        self.assertTrue(r.mflags[c.hid] & sb.M_LOADING)
        self.until(lambda: b.rooms.room().mflags.get(c.hid, 0) & sb.M_LOADING, 5, "B sees C loading")
        self.assertLessEqual(a.rooms.countdown(), sb.START_LOAD_S)
        self.assertEqual(a.state_body(True, 0, 5, 0)[-1], a.rooms.countdown())     # the Saturn's countdown
        self.advance(sb.START_LOAD_S + 2, dt=1.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_WAITING)   # not quietly started without C
        self.assertIsNone(a.ls.sid)
        self.until(lambda: b.rooms.room().phase == sb.PH_WAITING, 5, "B sees the host deciding")
        self.assertEqual(a.rooms.room_tail()[:2], bytes([sb.PH_WAITING, 10]))    # Bomberman: P11-P12 sit out
        self.assertEqual(a.rooms.decide(sb.DEC_WAIT), (0, 1))  # wait: loading again, a new minute
        self.assertEqual(a.rooms.room().phase, sb.PH_LOADING)
        self.advance(10, dt=1.0)
        self.assertIsNone(a.ls.sid)
        self.assertEqual(a.rooms.decide(sb.DEC_GO), (0, 1))    # start without C
        self.advance(2.0)
        self.assertTrue(a.ls.pending and b.ls.pending)
        self.assertEqual(a.ls.relay.dead, {2})                  # C's pad is not plugged in: no idle bomber
        self.assertEqual(a.ls.relay.absent, {2})
        self.assertTrue(a.ls.go(BM) and b.ls.go(BM))
        self.advance(1.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)

    def test_idle_members_waiting_in_a_room_stay_in_its_start(self):
        a, b = self.bm_room("A", "B")
        self.on_disc(a, b)
        a.touch()
        b.touch()
        self.advance(sb.IDLE_LEAVE_S + 60, dt=1.0)              # nobody presses anything for eleven minutes
        self.assertEqual((a.lobby_state(), b.lobby_state()), (sb.LB_IN, sb.LB_IN))
        self.assertEqual(self.row(a, "B")[0][0], sb.W_IDLE)     # still shown idle
        self.assertEqual(sorted(self.seats(a)[:2]), ["A", "B"])
        self.assertEqual(a.rooms.start(), (0, 2))               # the host starts from the page: both play
        self.assertEqual(a.rooms.room().start["plays"], [a.hid, b.hid])
        self.advance(2.0)
        self.assertEqual(a.rooms.missing(a.rooms.room()), [])
        self.assertTrue(a.ls.pending and b.ls.pending)
        b.rooms.leave()                                         # out of the room, ten idle minutes have passed
        self.advance(3.0, dt=1.0)
        self.assertEqual(b.lobby_state(), sb.LB_IDLE_LEFT)

    def test_an_empty_seat_between_players_is_an_unplugged_pad(self):
        a, b = self.bm_room("A", "B")
        self.assertEqual(a.rooms.seat(b.hid, 2), (0, 0))       # B in P3: P2 has nobody
        self.assertEqual(a.rooms.start(), (0, 2))
        self.assertEqual(a.rooms.room().start["plays"], [a.hid, None, b.hid])
        self.on_disc(a, b)
        self.advance(2.0)
        self.assertTrue(a.ls.pending and b.ls.pending)
        self.assertEqual((a.ls.relay.dead, a.ls.relay.absent), ({1}, {1}))
        self.assertTrue(a.ls.go(BM) and b.ls.go(BM))
        a.ls.relay.lined_up = True
        a.ls.relay.emit()
        self.assertEqual(a.ls.relay.bundles[0], bytes([0, sb.LS_ABSENT[1], 0]))

    def test_cancel_ends_the_start_everywhere_and_a_late_console_gets_no_start(self):
        a, b, c = self.bm_room("A", "B", "C")
        a.rooms.start()
        self.on_disc(a, b)
        self.advance(1.0)
        self.assertEqual((b.want, c.want), (BM, BM))
        self.assertEqual(a.rooms.decide(sb.DEC_CANCEL), (0, 1))
        self.advance(1.0)
        for l in (a, b, c):
            self.assertEqual((l.rooms.room().phase, l.want, l.ls.rcfg, l.ls.pending), (sb.PH_IDLE, 0, None, None),
                             l.name)
        self.on_disc(c)                                         # C arrives after all
        self.advance(sb.START_LOAD_S, dt=1.0)
        for l in (a, b, c):
            self.assertEqual((l.ls.sid, l.ls.pending), (None, None), l.name)
        self.assertEqual(a.rooms.start(), (0, 3))               # the next start works on the first press
        self.advance(2.0)
        for l in (a, b, c):
            self.assertTrue(l.ls.pending, l.name)

    def test_a_start_nobody_decides_lapses_everywhere(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        self.on_disc(a)
        self.advance(sb.START_EXPIRE_S + 3, dt=1.0)
        for l in (a, b):
            self.assertEqual((l.rooms.room().phase, l.want, l.ls.rcfg, l.ls.sid), (sb.PH_IDLE, 0, None, None), l.name)
        self.on_disc(b)
        self.advance(5.0)
        self.assertEqual((a.ls.pending, b.ls.pending), (None, None))

    def test_leaving_a_starting_room_for_a_new_one_never_fires_the_old_start(self):
        a, b, c = self.bm_room("A", "B", "C")
        old = a.rooms.mine
        self.assertEqual(a.rooms.start(), (0, 3))
        self.advance(1.0)
        old_sid = a.rooms.room().start["sid"]
        self.assertEqual(a.rooms.leave(), (0, 0))               # the host leaves; B hosts the old room
        self.assertEqual((a.want, a.ls.rcfg), (0, None))
        self.until(lambda: b.rooms.hosting(), 5, "B hosts the old room")
        self.until(lambda: b.rooms.room().phase == sb.PH_IDLE and c.rooms.room().phase == sb.PH_IDLE, 5,
                   "the old start is cancelled")
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        for l in (b, c):                                        # both follow A to its new room and load the disc
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined the new room")
        self.on_disc(a, b, c)
        self.advance(sb.START_LOAD_S + 5, dt=1.0)
        for l in (a, b, c):                                     # the user's "game started by itself"
            self.assertIsNone(l.ls.pending, l.name)
            self.assertNotEqual(l.ls.sid, old_sid, l.name)
        self.assertNotEqual(a.rooms.mine, old)

    def test_a_member_leaving_a_start_is_dropped_from_it_and_the_rest_go(self):
        a, b, c = self.bm_room("A", "B", "C")
        a.rooms.start()
        self.on_disc(a, b)
        self.advance(1.0)
        self.assertEqual(c.rooms.leave(), (0, 0))
        self.assertEqual((c.want, c.ls.rcfg), (0, None))        # at once, whatever the host's answer
        self.until(lambda: c.hid not in a.rooms.room().start["plays"], 5, "C dropped from the start")
        self.advance(1.5)
        self.assertTrue(a.ls.pending and b.ls.pending)         # nobody left to wait for

    def test_the_host_resetting_mid_game_ends_it_for_everyone_and_the_room_starts_again(self):
        a, b, c = self.bm_room("A", "B", "C")
        a.rooms.start()
        self.on_disc(a, b, c)
        self.advance(2.0)
        for l in (a, b, c):
            self.assertTrue(l.ls.go(BM), l.name)
        for run in range(10):
            for l in (a, b, c):
                l.ls.from_saturn(sb.ls_up(run, 0))
            self.advance(0.05, dt=0.05)
        self.advance(1.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        over = {l.name: [] for l in (a, b, c)}
        for l in (a, b, c):
            l.on_game_over = (lambda box: lambda game, why: box.append(why))(over[l.name])
        a.ls.end("our Saturn re-attached")                      # the host's reset: its panel says HELLO
        a.set_local(where=sb.W_SWITCHBOARD)
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)      # clean at once, not "playing"
        self.advance(1.0)
        for l in (b, c):
            self.assertIsNone(l.ls.sid, l.name)                 # ended, not playing on alone
            self.assertFalse(l.ls.solo, l.name)
            self.assertTrue(l.returning, l.name)                 # sent back to the room (R11 14:49Z: never "press Reset")
            self.assertEqual(l.rooms.room().phase, sb.PH_IDLE, l.name)
        for l in (b, c):                                        # back in the room on the game's panel
            l.set_local(where=sb.W_SWITCHBOARD)
        self.assertEqual(a.rooms.start(), (0, 3))               # the first press
        self.advance(2.0)
        for l in (a, b, c):
            self.assertTrue(l.ls.pending, l.name)

    def test_the_room_hosts_end_of_its_game_ends_a_seat_that_never_hears_of_the_room(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        self.on_disc(a, b)
        self.advance(2.0)
        self.assertTrue(a.ls.go(BM) and b.ls.go(BM))
        sid = b.ls.sid
        b.ls.on_datagram(sb.D_LS_END, b.peers[a.hid], struct.pack(">IB", sid, 0))      # only the LS_END arrives
        self.assertEqual((b.ls.sid, b.ls.solo), (None, False))

    def test_a_start_our_saturn_never_takes_lapses(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        self.on_disc(a, b)
        self.advance(2.0)
        self.assertTrue(a.ls.pending)
        self.advance(sb.LS_PENDING_S + 1, dt=0.5)               # nobody polled
        self.assertEqual((a.ls.sid, a.ls.pending), (None, None))
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)

    def test_a_console_still_in_the_last_game_is_sent_to_the_new_one(self):
        a, b = self.bm_room("A", "B")
        loads = []
        b.rooms.on_start = loads.append
        a.rooms.start()
        self.on_disc(a, b)
        self.advance(2.0)
        self.assertTrue(a.ls.go(BM) and b.ls.go(BM))
        self.advance(1.0)
        a.ls.end("our Saturn re-attached")
        a.set_local(where=sb.W_SWITCHBOARD)
        b.ls.sid = None                                         # B missed the end: it still runs the old game
        b.set_local(where=sb.W_PLAYING)
        self.advance(1.0)
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        self.assertEqual(loads[-1], BM)                         # told to load the game again (a MiSTer reloads)
        self.assertEqual(a.rooms.room().mflags[b.hid] & sb.M_LOADING, sb.M_LOADING)


class Saturn(Rooms):
    """The control channel: ROOMS?, ROOM?, ROOM_DO through Helper.handle, peer idx on the wire."""

    def helper(self, l):
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, clock=self.clock)
        h.client_games = {DH: "DIE HARD ARCADE", BM: "SATURN BOMBERMAN"}
        call = h.new_call()
        hello = bytes([5]) + struct.pack(">I", 0x5F | sb.CAP_ROOMS) + struct.pack(">I", 0) + bytes([2]) + b"SO"
        self.assertEqual(sb.Decoder().feed(h.handle(call, sb.T_HELLO, 1, hello))[0][0], sb.T_WELCOME)
        return h, call

    def do(self, h, call, op, a=0, b=0, again=False):
        self.seq = getattr(self, "seq", 0) + (0 if again else 1)
        t, _, body = sb.Decoder().feed(h.handle(call, sb.T_ROOM_DO, self.seq, bytes([op, a]) + struct.pack(">I", b)))[0]
        return (0, body[1]) if t == sb.T_OK else (body[0], None)

    def test_the_saturn_sets_the_delay_mode_and_a_guests_is_refused(self):
        a, b = self.group("A", "B")
        ha, ca = self.helper(a)
        hb, cb = self.helper(b)
        self.do(ha, ca, sb.RO_CREATE, 0)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: b.rooms.room() is not None, 5, "B is in")
        self.assertEqual(self.do(ha, ca, sb.RO_DELAY, sb.DM_FIXED), (0, sb.DM_FIXED))
        self.assertEqual(self.do(hb, cb, sb.RO_DELAY, sb.DM_ADAPTIVE), (sb.E_NOT_HOST, None))
        self.assertEqual(self.do(ha, ca, sb.RO_DELAY, 9), (sb.E_BAD_BODY, None))
        self.advance(1.0)
        t, _, body = sb.Decoder().feed(hb.handle(cb, sb.T_ROOM_Q, 9, b"\0"))[0]
        self.assertEqual((t, body[-1]), (sb.T_ROOM, sb.DM_FIXED))           # the first page's last byte

    def test_the_saturn_lists_rooms_and_its_room_and_drives_them(self):
        a, b = self.group("A", "B")
        ha, ca = self.helper(a)
        hb, cb = self.helper(b)
        self.assertTrue(a.rooms_client)
        err, handle = self.do(ha, ca, sb.RO_CREATE, 0)
        self.assertEqual(err, 0)
        rid = a.rooms.mine
        self.assertEqual(self.do(ha, ca, sb.RO_CREATE, 0, again=True), (0, handle))     # a resend
        self.assertEqual(a.rooms.mine, rid)
        self.do(ha, ca, sb.RO_GAME, 0, BM)
        self.advance(2.5)
        t, _, body = sb.Decoder().feed(hb.handle(cb, sb.T_ROOMS_Q, 3, b"\0"))[0]
        self.assertEqual((t, body[1], body[2], body[3]), (sb.T_ROOMS, 1, 0, 1))
        hnd, fl, game, seats, taken, nmem, host, k = struct.unpack(">BBIBBBBB", body[4:15])
        a_idx = b.peers[a.hid].idx
        self.assertEqual((fl, game, seats, taken, nmem, host, k, body[15]), (0, BM, 12, 1, 1, a_idx, 1, a_idx))
        self.assertEqual(body[16:18], b"\x01A")
        self.assertEqual(self.do(hb, cb, sb.RO_JOIN, hnd), (0, 0))
        self.advance(1.0)
        t, _, body = sb.Decoder().feed(hb.handle(cb, sb.T_ROOM_Q, 4, b"\0"))[0]
        head = struct.unpack(">BBIBBBB", body[1:11])
        self.assertEqual((t, head[1] & (sb.RF_MINE | sb.RF_HOST), head[2:6]), (sb.T_ROOM, sb.RF_MINE, (BM, 12, 1, a_idx)))
        total, start, n = body[11:14]
        rows = body[14:]
        self.assertEqual((total, n), (2, 2))
        self.assertEqual(rows[:4], bytes([a_idx, 0, sb.M_HOST, sb.SEAT_NONE]))
        self.assertEqual(rows[6:10], bytes([0, 1, 0, sb.SEAT_NONE]))      # us: idx 0, P2
        state = hb.handle(cb, sb.T_POLL, 5, b"\0\0")
        sbody = sb.Decoder().feed(state)[0][2]
        gens = sbody[-3:-1]
        self.assertEqual(tuple(gens), b.rooms.gens())
        b_idx = a.peers[b.hid].idx
        self.assertEqual(self.do(ha, ca, sb.RO_SEAT, 4, b_idx), (0, 0))   # the host moves B to P5
        self.advance(1.0)
        self.assertEqual(self.seats(b)[4], "B")
        self.assertNotEqual(sb.Decoder().feed(hb.handle(cb, sb.T_POLL, 6, b"\0\0"))[0][2][-3:-1], gens)
        self.assertEqual(self.do(hb, cb, sb.RO_START), (sb.E_NOT_HOST, None))
        self.assertEqual(self.do(hb, cb, sb.RO_REQUEST, 0), (0, 0))
        self.advance(1.0)
        self.assertEqual(self.do(ha, ca, sb.RO_GRANT, b_idx, 1), (0, 0))
        self.assertEqual(self.seats(a)[:2], ["B", None])
        self.assertEqual(self.seats(a)[4], "A")

    def test_a_room_start_loads_the_game_like_a_partners_pick(self):
        a, b = self.group("A", "B")
        ha, ca = self.helper(a)
        hb, cb = self.helper(b)
        launched = []
        ha._partner_pick = lambda g, what="": launched.append(("A", g, what))
        a.rooms.on_start = lambda g: ha._partner_pick(g, "the room's start")
        cb["caps"] = hb.saturn_caps = 0x5F | sb.CAP_LOADS_DISCS | sb.CAP_ROOMS     # B is a Satiator menu
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        a.rooms.start()
        self.advance(1.0)
        self.assertEqual(launched, [("A", DH, "the room's start")])
        t, _, body = sb.Decoder().feed(hb.handle(cb, sb.T_POLL, 7, b"\0\0"))[0]
        self.assertEqual((t, struct.unpack(">IB", body[:5])), (sb.T_LOAD, (DH, sb.LOAD_PARTNER)))
        self.assertIn(b"\x01A", body)                           # the partner's name: the other seat


class SlowCallBack(Rooms):
    """A Satiator Saturn told to load a room's start: LOADING, its call ends, and the disc's first call to the helper
    is not answered, so it calls back in minutes later (real hardware, DreamPi, 2026-12-01)."""

    def satiator(self, l):
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, shelf=sb.GameShelf(folders=[]), clock=self.clock)
        h.call = h.new_call()
        hello = bytes([5]) + struct.pack(">II", 0x5F | sb.CAP_LOADS_DISCS | sb.CAP_ROOMS, 0) + b"\x0dSATIATOR MENU"
        self.assertEqual(sb.Decoder().feed(h.handle(h.call, sb.T_HELLO, 1, hello))[0][0], sb.T_WELCOME)
        return h

    def run_for(self, h, secs, dt=0.5):
        end = self.clock.t + secs
        while self.clock.t < end:
            self.step(dt)
            h.tick()

    def started_and_away(self):
        a, b = self.group("A", "B")
        ha = self.satiator(a)
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start()[0], 0)
        self.advance(1.0)
        t, _, body = sb.Decoder().feed(ha.handle(ha.call, sb.T_POLL, 2, b"\0\0"))[0]
        self.assertEqual((t, body[:4]), (sb.T_LOAD, struct.pack(">I", DH)))
        t, _, _ = sb.Decoder().feed(ha.handle(ha.call, sb.T_LOADING, 3, struct.pack(">IB", DH, 0)))[0]
        self.assertEqual(t, sb.T_OK)
        self.run_for(ha, sb.LOADING_DROP_S)
        ha.call_ended(ha.call)                              # the image boot: the helper ends the call
        ha.set_presence(False)
        return a, b, ha

    def test_the_room_and_start_wait_past_two_minutes_for_a_saturn_calling_back_in(self):
        a, b, ha = self.started_and_away()
        sid = a.rooms.room().start["sid"]
        self.run_for(ha, sb.START_LOAD_S + 5)
        self.until(lambda: "A still loading - seat held" in b.rooms.news[1], 5, "B told why A is not there")
        self.run_for(ha, sb.GONE_LEAVE_S + 30 - sb.START_LOAD_S)       # past the old two minutes
        r = a.rooms.room()
        self.assertEqual((a.lobby_state(), r is not None and r.host == a.hid), (sb.LB_IN, True))
        self.assertEqual((r.start["sid"], r.phase in (sb.PH_LOADING, sb.PH_WAITING)), (sid, True))
        self.assertEqual(self.room_of(b, a).rid, r.rid)
        self.assertTrue(b.rooms.room() is not None and b.rooms.room().rid == r.rid)
        self.assertTrue(a.loading and b.peers[a.hid].lflags & sb.L_LOADING)
        ha.call = ha.new_call()                             # the disc's switchboard gets through at last
        hello = bytes([5]) + struct.pack(">II", 0x5F | sb.CAP_LOADS_DISCS | sb.CAP_ROOMS, DH) + b"\x0fDIE HARD ARCADE"
        self.assertEqual(sb.Decoder().feed(ha.handle(ha.call, sb.T_HELLO, 1, hello))[0][0], sb.T_WELCOME)
        self.run_for(ha, 2.0)
        self.assertFalse(a.loading)
        self.assertEqual((a.rooms.room().start["sid"], a.rooms._ready(a.hid, a.rooms.room().start)), (sid, True))

    def test_the_discs_two_hellos_after_the_countdown_keep_the_room_start(self):
        self.addCleanup(setattr, sb, "START_COUNT_S", sb.START_COUNT_S)
        sb.START_COUNT_S = 5.0
        a, b = self.group("A", "B", games={DHL: "DIE HARD ARCADE"})
        hs = [self.satiator(a), self.satiator(b)]
        def run(secs):
            for _ in range(int(secs / 0.5)):
                self.step(0.5)
                for h in hs:
                    h.tick()
        a.rooms.create()
        a.rooms.set_game(DHL)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.assertEqual(a.rooms.start()[0], 0)
        run(2.0)
        self.assertIsNone(a.rooms.room().start)                 # still counting down
        run(sb.START_COUNT_S)
        sid = a.rooms.room().start["sid"]
        for h, l in zip(hs, (a, b)):
            t, _, body = sb.Decoder().feed(h.handle(h.call, sb.T_POLL, 2, b"\0\0"))[0]
            self.assertEqual((t, body[:4]), (sb.T_LOAD, struct.pack(">I", DHL)))
            h.handle(h.call, sb.T_LOADING, 3, struct.pack(">IB", DHL, 0))
            h.call_ended(h.call)
            h.call = h.new_call()
        hello = lambda caps: bytes([5]) + struct.pack(">II", caps, DHL) + b"\x0fDIE HARD ARCADE"
        for h in hs:
            h.handle(h.call, sb.T_HELLO, 1, hello(0x225F))
        run(1.0)
        for h in hs:
            h.handle(h.call, sb.T_HELLO, 2, hello(0x235F))      # the Satiator probe found one
        run(2.0)
        for l in (a, b):
            r = l.rooms.room()
            self.assertEqual((r.start["sid"], l.ls.sid, l.want), (sid, sid, DHL), l.name)
            self.assertTrue(r.phase in (sb.PH_LOADING, sb.PH_WAITING) and l.rooms._ready(l.hid, r.start), l.name)

    def test_a_saturn_that_never_calls_back_still_leaves_in_the_end(self):
        a, b, ha = self.started_and_away()
        self.run_for(ha, sb.LOAD_HOLD_S - 10)
        self.assertEqual(a.lobby_state(), sb.LB_IN)
        self.run_for(ha, 15)
        self.assertEqual((a.lobby_state(), a.rooms.room(), a.loading), (sb.LB_GONE_LEFT, None, False))
        self.until(lambda: b.rooms.room() is None or b.rooms.room().host == b.hid, 15, "B's room goes on without A")

    def test_the_lobby_bounds_a_load_by_itself(self):
        a, b = self.group("A", "B")
        a.loading = True                                    # no Helper here to lapse it
        a.set_present(False)
        self.advance(sb.LOAD_HOLD_S - 5, dt=1.0)
        self.assertEqual(a.lobby_state(), sb.LB_IN)
        self.advance(10, dt=1.0)
        self.assertEqual(a.lobby_state(), sb.LB_GONE_LEFT)


class RoomsC(Rooms):
    """sbc.c's room calls (csbc_main.c) against a real Helper: every page, and the STATE gens."""
    @classmethod
    def setUpClass(cls):
        test_lobby.MenuClientC.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        test_lobby.MenuClientC.tearDownClass.__func__(cls)

    def client(self, l):
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, shelf=sb.GameShelf(folders=[]), clock=self.clock)
        h.client_games = {DH: "DIE HARD ARCADE", BM: "SATURN BOMBERMAN"}
        h.call = h.new_call()
        c = test_lobby.CClient(self.exe, h)
        self.addCleanup(c.close)
        self.assertEqual(c("hello 25F 4 0 SATURN ONLINE")[:4], "ok " + l.name[0])
        return h, c

    def test_rooms_and_a_long_room_come_in_every_page(self):
        a, b = self.group("A", "B")
        hb, c = self.client(b)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("gens"), "%d %d" % b.rooms.gens())
        self.assertEqual(c("rooms"), "0")
        self.assertTrue(b.rooms_client)
        a.rooms.create()
        a.rooms.set_game(BM)
        r = a.rooms.room()
        for i in range(11):                     # members only the host knows: no peer idx (FF) on B's side
            h = bytes([0xEE, i]) + bytes(6)
            r.members.append(h)
            r.names[h] = "M%02d" % i
            r.mflags[h] = 0
        a.rooms._fill(r)
        r.invites = [bytes([0xDD, 1]) + bytes(6)]
        r.names[r.invites[0]] = "ASKED"
        a.rooms.tick = lambda now: None         # the host would drop members it has no link to
        a.rooms._changed(r)
        self.advance(1.0)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("gens"), "%d %d" % b.rooms.gens())
        a_idx = b.peers[a.hid].idx
        self.assertEqual(c("rooms"), "1|1 0 %08X 12 12 12 %d %d A" % (BM, a_idx, a_idx))
        self.assertTrue(c("do %d 1 0" % sb.RO_JOIN).startswith("0"))
        self.advance(1.0)
        self.assertEqual(c("poll")[0], "1")
        rows = c("room").split("|")
        head = rows[0].split()
        self.assertEqual(head, ["1", str(sb.RF_MINE), "%08X" % BM, "12", str(sb.SEAT_NONE), str(a_idx), "0", "14"])
        self.assertEqual(rows[1], "%d 0 %d 255 A" % (a_idx, sb.M_HOST))
        unknown = sb.M_NO_GAME | sb.M_LOST | sb.M_OLD      # a helper we know nothing of
        self.assertEqual(rows[8], "255 7 %d 255 M08" % unknown)   # no game: past the game's 10 first
        self.assertEqual(rows[12], "255 11 %d 255 M01" % unknown)      # P12: twelve seats
        self.assertEqual(rows[13], "0 255 0 255 B")                   # us, watching: the seats are full
        self.assertEqual(rows[14], "255 254 0 255 PLAYER")             # invites carry no name: a peer we are not linked to
        self.assertEqual(c("do %d 0 0" % sb.RO_START), "-1")         # not the host

        self.assertIn((sb.T_ROOM_DO, bytes([sb.RO_START, 0, 0, 0, 0, 0])), c.sent)

    def test_the_saturn_reads_the_delay_mode_and_an_older_helpers_room_has_none(self):
        a, b = self.group("A", "B")
        hb, c = self.client(b)
        a.rooms.create()
        self.advance(2.5)
        self.assertEqual(c("poll")[0], "1")
        self.assertTrue(c("do %d 1 0" % sb.RO_JOIN).startswith("0"))
        self.advance(1.0)
        self.assertEqual(c("dmode"), str(sb.DM_ADAPTIVE))
        a.rooms.set_delay_mode(sb.DM_BREAKS)
        self.advance(1.0)
        self.assertEqual(c("dmode"), str(sb.DM_BREAKS))
        self.assertEqual(c("do %d %d 0" % (sb.RO_DELAY, sb.DM_FIXED)), "-1")     # not the host
        tail = b.rooms.room_tail
        b.rooms.room_tail = lambda: tail()[:-1]                                  # an older helper's ROOM
        b.rooms.gen = sb.Generations()
        self.assertEqual(c("dmode"), "255")

    def test_the_saturn_reads_the_starts_phase_seats_and_countdown(self):
        a, b = self.group("A", "B")
        hb, c = self.client(b)
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        self.assertEqual(c("poll")[0], "1")
        self.assertTrue(c("do %d 1 0" % sb.RO_JOIN).startswith("0"))
        self.advance(1.0)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("start").split()[:3], ["0", "2", "255"])   # idle; Die Hard uses two of the twelve
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        self.assertEqual(c("poll")[0], "1")
        phase, used, secs = map(int, c("start").split()[:3])
        self.assertEqual((phase, used), (sb.PH_LOADING, 2))
        self.assertTrue(0 < secs <= sb.START_LOAD_S, secs)

    def test_the_saturn_reads_the_next_host(self):
        a, b, c3 = self.group("A", "B", "C")
        hb, c = self.client(b)
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        self.assertEqual(c("poll")[0], "1")
        self.assertTrue(c("do %d 1 0" % sb.RO_JOIN).startswith("0"))
        self.advance(1.0)
        c3.rooms.join(self.room_of(c3, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "both in")
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("tail"), "0")                    # B joined first: B (us, idx 0) is next
        a.rooms.leave()
        self.until(lambda: b.rooms.room() is not None and b.rooms.room().host == b.hid, 5, "B hosts")
        self.advance(1.0)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("tail"), str(b.peers[c3.hid].idx))

    def test_the_saturn_is_told_what_happened(self):
        a, b, c3 = self.group("A", "B", "C")
        hb, c = self.client(b)
        a.rooms.create()
        self.advance(2.5)
        self.assertEqual(c("poll")[0], "1")
        self.assertTrue(c("do %d 1 0" % sb.RO_JOIN).startswith("0"))
        c3.rooms.join(self.room_of(c3, a).rid)
        self.advance(1.0)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "both in")
        self.assertEqual(c("poll")[0], "1")
        self.assertNotEqual(c("start").split()[3], "0")              # C joined: the room says so
        self.advance(sb.NEWS_S + 1)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("start").split()[3], "0")                 # and it passes
        a.rooms.leave()
        self.until(lambda: b.rooms.room() is not None and b.rooms.room().host == b.hid, 5, "B hosts")
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("start").split(None, 4)[3:], ["2", "A left - B is host now"])
        self.assertEqual(c("do %d %d 0" % (sb.RO_KICK, b.peers[c3.hid].idx)), "0")
        self.until(lambda: c3.rooms.room() is None, 5, "C is out")
        self.assertEqual(c3.rooms.news_now()[1], "B removed C from the room")
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("start").split(None, 4)[3:], ["3", "B removed C from the room"])
        self.advance(sb.NEWS_S + 1)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("start").split()[3], "0")                 # news lasts NEWS_S


class Friction(Rooms):
    """Round 3: owners are seated, guests are told what happened, the host ends a game or removes a player."""

    bm_room = StartFlow.bm_room
    on_disc = StartFlow.on_disc

    def playing(self, *ls):
        ls[0].rooms.start()
        self.on_disc(*ls)
        self.advance(2.0)
        for l in ls:
            self.assertTrue(l.ls.go(BM), l.name)
        for run in range(10):
            for l in ls:
                l.ls.from_saturn(sb.ls_up(run, 0))
            self.advance(0.05, dt=0.05)
        self.advance(1.0)
        self.assertEqual(ls[0].rooms.room().phase, sb.PH_PLAYING)

    def test_the_games_owners_are_seated_in_its_seats(self):
        a, b, c = self.group("A", "B", "C")
        lists(b, {BM: "SATURN BOMBERMAN"})                      # B has no Die Hard
        b._info_all()
        for p in a.peers.values():
            p.games_asked = 0
        self.advance(sb.GAMES_ASK_S + 2)
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        self.assertEqual(self.seats(a)[:3], ["A", "B", "C"])
        self.assertEqual(a.rooms.set_game(DH), (0, 1))
        self.assertEqual(self.seats(a)[:3], ["A", "C", "B"])    # C has it: P2; B sits out in P3
        self.assertEqual(a.rooms.news_now()[1], "C to P2: has the game")
        self.until(lambda: c.rooms.news_now()[1] == "C to P2: has the game", 5, "C is told")
        self.assertEqual(a.rooms.start(), (0, 2))
        self.assertEqual(a.rooms.room().start["plays"], [a.hid, c.hid])

    def test_a_member_without_the_game_takes_a_seat_past_it(self):
        a, b, c = self.group("A", "B", "C")
        lists(b, {BM: "SATURN BOMBERMAN"})
        b._info_all()
        for p in a.peers.values():
            p.games_asked = 0
        self.advance(sb.GAMES_ASK_S + 2)
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        self.assertEqual(self.seats(a)[:3], ["A", "C", "B"])

    def test_too_many_owners_for_the_seats_are_left_to_the_host(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        a.rooms.seat(a.hid, 5)                                  # the host sat itself out of a 2-player game
        self.assertEqual(a.rooms.set_game(DH), (0, 0))
        self.assertEqual(self.seats(a)[:6], [None, "B", "C", None, None, "A"])   # 1 seat, 2 owners out: no guess
        a.rooms.seat(c.hid, None)                               # C watches by choice: only A is out
        a.rooms.set_game(BM)
        a.rooms.set_game(DH)
        self.assertEqual(self.seats(a)[:2], ["A", "B"])

    def test_guests_are_told_the_host_left_and_who_hosts_now(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        a.rooms.leave()
        self.until(lambda: c.rooms.news_now()[1] == "A left - B is host now", 5, "C is told")
        self.assertEqual(b.rooms.news_now()[1], "A left - B is host now")
        self.assertNotIn("left", a.rooms.news_now()[1])        # the one who left is not told it

    def test_guests_are_told_a_silent_host_is_gone(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        self.net.down.add(a.sock)
        self.until(lambda: c.rooms.room() is not None and c.rooms.room().host == b.hid,
                   sb.LOSS_S + sb.ROOM_LOST_S + 5, "B hosts", dt=0.5)
        self.assertEqual(c.rooms.news_now()[1], "A is gone - B is the host now")
        self.until(lambda: b.rooms.news_now()[1] == "A is gone - you are the host now", 5, "B is told")

    def test_guests_are_told_the_host_ended_the_game(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.playing(a, b, c)
        a.ls.end("our Saturn re-attached")                      # the host's reset
        self.advance(1.0)
        for l in (b, c):
            self.assertEqual(l.rooms.news_now()[1], "A ended the game - back to the room", l.name)

    def test_the_host_ends_the_game_for_everyone(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.playing(a, b, c)
        over = {l.name: [] for l in (a, b, c)}
        for l in (a, b, c):
            l.on_game_over = (lambda box: lambda game, why: box.append(why))(over[l.name])
        self.assertEqual(b.rooms.end_game(), (sb.E_NOT_HOST, 0))
        self.assertEqual(a.rooms.end_game(), (0, 0))
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)
        self.assertIsNone(a.ls.sid)
        self.advance(1.0)
        for l in (a, b, c):
            self.assertIsNone(l.ls.sid, l.name)                 # every session over
            self.assertTrue(l.returning, l.name)                 # sent back to the room (R11 14:49Z: never "press Reset")
            self.assertEqual(l.rooms.room().phase, sb.PH_IDLE, l.name)
        self.assertEqual(c.rooms.news_now()[1], "A ended the game - back to the room")
        for l in (a, b, c):
            l.set_local(where=sb.W_SWITCHBOARD)
        self.assertEqual(a.rooms.start(), (0, 3))               # and the room starts again

    def test_end_while_it_starts_cancels_the_start(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        self.advance(1.0)
        self.assertEqual(a.rooms.end_game(), (0, 0))
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)
        self.until(lambda: b.rooms.news_now()[1] == "A cancelled the start", 5, "B is told")
        self.assertEqual(b.want, 0)

    def test_the_host_removes_a_player(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        self.assertEqual(b.rooms.kick(c.hid), (sb.E_NOT_HOST, 0))
        self.assertEqual(a.rooms.kick(a.hid), (sb.E_SEAT, 0))
        self.assertEqual(a.rooms.kick(c.hid), (0, 0))
        self.assertNotIn(c.hid, a.rooms.room().members)
        self.until(lambda: c.rooms.room() is None, 5, "C is out")
        self.assertEqual(c.rooms.news_now()[1], "A removed C from the room")
        self.assertEqual(c.rooms.join(self.room_of(c, a).rid), (0, 0))      # it may come back
        self.until(lambda: c.hid in a.rooms.room().members, 5, "C is back")

    def test_a_host_that_watches_ends_the_players_game(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        a.rooms.seat(a.hid, None)                               # the host watches; B and C play
        a.rooms.seat(c.hid, 0)
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        for l in (b, c):
            l.set_local(game=DH, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        self.assertTrue(b.go(b.patch.idx, DH) and c.go(c.patch.idx, DH))
        self.advance(3.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        self.assertEqual(a.rooms.end_game(), (0, 0))
        self.advance(1.0)
        self.assertIsNone(b.patch)
        self.assertIsNone(c.patch)

    def test_a_relay_host_that_reset_says_how_long_it_waits(self):
        a, b = self.group("A", "B")
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        a.rooms.start()
        self.advance(1.0)
        for l in (a, b):
            l.set_local(game=DH, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        self.assertTrue(a.go(a.patch.idx, DH) and b.go(b.patch.idx, DH))
        self.advance(3.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        self.assertIsNone(a.rooms.countdown())
        a.hold_patch("our Saturn's call dropped")
        self.advance(10.0)
        self.assertEqual(a.rooms.countdown(), int(sb.HELD_S) - 10)
        a.resume_patch()
        over = []
        b.on_game_over = lambda game, why: over.append(why)
        self.assertEqual(a.rooms.end_game(), (0, 0))         # ends a relay game too, on both seats
        self.assertIsNone(a.patch)
        self.advance(1.0)
        self.assertIsNone(b.patch)
        self.assertTrue(over)


class StartWindow(Rooms):
    """A lockstep room's start on a disc that shares a save, over a 14,400-baud modem (Virtua Fighter 2, #20,
    2026-12-14): an 11,468-byte save took 24 s to go up in 100-byte SAVE_PUT pieces and about 20 s to come down in
    SAVE pieces, so LS_PENDING_S, counted from the session's open, closed before the Saturn's GO."""
    SAVE = bytes(range(256)) * 44 + bytes(204)          # 11,468 bytes, as VF2's
    PIECE_S = 24.0 / 115                                # measured: 115 pieces of 100 bytes in 24 s
    CAPS = 0x5F | sb.CAP_LOADS_DISCS | sb.CAP_ROOMS | sb.CAP_SAVE | sb.CAP_MENU_RETURN     # a disc on a Satiator

    bm_room = StartFlow.bm_room

    def disc(self, l):
        """Our Saturn on the room's game disc: its switchboard's HELLO (Helper.handle, as on the wire)."""
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, shelf=sb.GameShelf(folders=[]), clock=self.clock)
        self.hello(h)
        return h

    def hello(self, h):
        h.call, h.seq = h.new_call(), 0
        body = bytes([5]) + struct.pack(">II", self.CAPS, BM) + b"\x10SATURN BOMBERMAN"
        self.assertEqual(self.ask(h, sb.T_HELLO, body)[0], sb.T_WELCOME)

    def ask(self, h, ftype, body=b""):
        h.seq = (h.seq + 1) & 0xFF
        return sb.Decoder().feed(h.handle(h.call, ftype, h.seq, body))[0][0::2]

    def puts(self, h, save, off):
        """One SAVE_PUT piece (sbc_save_put: 100 bytes); the next offset, or None when it is all up."""
        piece = save[off:off + 100]
        self.assertEqual(self.ask(h, sb.T_SAVE_PUT, struct.pack(">HH", len(save), off) + piece)[0], sb.T_OK)
        off += len(piece)
        return off if off < len(save) else None

    def gets(self, h, off, out, ask=None):
        """One SAVE? as sbc_save_get makes it (it advances by what came, up to its reply buffer); the next offset, or
        None when done or there is no shared save. ask: the piece the Saturn asks for in a third byte (None: a disc on
        a card today, a 2-byte SAVE? and a 105-byte buffer)."""
        t, b = self.ask(h, sb.T_SAVE_Q, struct.pack(">H", off) + (bytes([ask]) if ask else b""))
        self.assertEqual(t, sb.T_SAVE)
        if not b[0]:
            return None
        total, at = struct.unpack(">HH", b[1:5])
        self.assertEqual(at, off)
        piece = b[5:5 + (ask or 100)]
        out[off:off + len(piece)] = piece
        off += len(piece)
        return off if off < total else None

    def upload_all(self, pairs):
        """Every (helper, save) sends its save at the modem's pace, side by side."""
        offs = [0] * len(pairs)
        while any(o is not None for o in offs):
            for i, (h, save) in enumerate(pairs):
                if offs[i] is not None:
                    offs[i] = self.puts(h, save, offs[i])
            self.step(self.PIECE_S)

    def take_start(self, hs, outs):
        """Every Saturn POLLs and takes its START, then downloads the shared save at the modem's pace (main.c
        helper_start: SAVE? after START, before GO)."""
        for h in hs:
            self.assertEqual(self.ask(h, sb.T_POLL, b"\0\0")[0], sb.T_START, h.links.name)
        offs = [0] * len(hs)
        while any(o is not None for o in offs):
            for i, h in enumerate(hs):
                if offs[i] is not None:
                    offs[i] = self.gets(h, offs[i], outs[i])
            self.step(self.PIECE_S)

    def go(self, h):
        return self.ask(h, sb.T_GO, b"\0" + struct.pack(">I", BM))

    def opened(self, *ls):
        self.until(lambda: all(l.ls.pending for l in ls), 10, "the session opens")
        self.until(lambda: not any(l.ls.save_wait for l in ls), 10, "the host's save reaches every helper")

    def test_an_11_kb_save_at_modem_pace_still_takes_its_start(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, self.SAVE), (hb, b"GUEST'S OWN" * 40)])
        self.opened(a, b)
        t0 = a.ls.t0
        outs = [bytearray(len(self.SAVE)), bytearray(len(self.SAVE))]
        self.take_start([ha, hb], outs)
        self.assertGreater(self.clock.t - t0, sb.LS_PENDING_S)         # the download alone outlasts the window
        self.assertEqual([bytes(o) for o in outs], [self.SAVE, self.SAVE])
        self.assertEqual([self.go(h)[0] for h in (ha, hb)], [sb.T_GO_ACK, sb.T_GO_ACK])
        self.assertTrue(a.ls.active and b.ls.active)

    def test_a_guest_still_uploading_when_the_session_opens_still_takes_its_start(self):
        """RT12, start 2: the host had no save, so its session opened while the guest's 11 KB was still going up."""
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.assertIsNone(self.puts(ha, b"", 0))
        off = 0
        while off is not None:
            off = self.puts(hb, self.SAVE, off)
            self.step(self.PIECE_S)
            if a.ls.pending:                            # the host's Saturn takes its START at once
                self.take_start([ha], [bytearray()])
                self.assertEqual(self.go(ha)[0], sb.T_GO_ACK)
        self.assertTrue(a.ls.active and b.ls.pending)
        self.assertGreater(self.clock.t - b.ls.t0, sb.LS_PENDING_S)     # it opened early in the upload
        self.take_start([hb], [bytearray()])
        self.assertEqual(self.go(hb)[0], sb.T_GO_ACK)
        self.assertTrue(b.ls.active)

    def test_a_saturn_that_stops_mid_download_is_ended_by_the_window(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, self.SAVE), (hb, b"")])
        self.opened(a, b)
        self.assertEqual(self.ask(ha, sb.T_POLL, b"\0\0")[0], sb.T_START)
        out, off = bytearray(len(self.SAVE)), 0
        for _ in range(30):
            off = self.gets(ha, off, out)
            self.step(self.PIECE_S)
        self.advance(sb.LS_PENDING_S - 2, dt=0.5)
        self.assertTrue(a.ls.pending)                   # the window counts from its last SAVE
        self.advance(3, dt=0.5)
        self.assertIsNone(a.ls.sid)

    def test_a_saturn_that_never_finishes_its_download_is_ended_by_the_outer_bound(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, self.SAVE), (hb, b"")])
        self.opened(a, b)
        t0 = a.ls.t0
        self.assertEqual(self.ask(ha, sb.T_POLL, b"\0\0")[0], sb.T_START)
        out = bytearray(len(self.SAVE))
        while a.ls.sid is not None and self.clock.t - t0 < sb.LS_SAVE_START_S + 5:
            self.gets(ha, 0, out)                       # the same piece, again and again
            self.step(1.0)
        self.assertIsNone(a.ls.sid)
        self.assertGreaterEqual(self.clock.t - t0, sb.LS_SAVE_START_S)
        self.assertLess(self.clock.t - t0, sb.LS_SAVE_START_S + 2)

    def test_the_outer_bound_covers_the_largest_save_both_ways_at_the_measured_rate_twice_over(self):
        per_byte = 24.0 / 11468                          # FARKUS's upload, 2026-12-14
        self.assertGreaterEqual(sb.LS_SAVE_START_S, 2 * (2 * sb.SAVE_MAX * per_byte + sb.LS_PENDING_S))

    def test_a_saturn_that_asks_for_bigger_pieces_gets_them_and_reassembles_the_save(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, self.SAVE), (hb, b"")])
        self.opened(a, b)
        self.assertEqual(self.ask(ha, sb.T_POLL, b"\0\0")[0], sb.T_START)
        out, off, n = bytearray(len(self.SAVE)), 0, 0
        while off is not None:
            t, body = self.ask(ha, sb.T_SAVE_Q, struct.pack(">HB", off, 255))     # more than a frame holds
            self.assertLessEqual(len(body), 126)                                # sbframe.h SB_MAX_BODY
            self.assertEqual(len(body) - 5, min(sb.SAVE_PIECE_MAX, len(self.SAVE) - off))
            off = self.gets(ha, off, out, ask=sb.SAVE_PIECE_MAX)
            n += 1
        self.assertEqual(bytes(out), self.SAVE)
        self.assertEqual(n, -(-len(self.SAVE) // sb.SAVE_PIECE_MAX))
        self.assertEqual(sb.SAVE_PIECE_MAX, 126 - 5)

    def test_a_disc_on_a_card_still_gets_100_byte_pieces(self):
        """sbc.c's sbc_save_get: a 2-byte SAVE? and a 105-byte reply buffer. A bigger piece would cost it modem time
        for bytes it drops."""
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, self.SAVE), (hb, b"")])
        self.opened(a, b)
        self.assertEqual(self.ask(ha, sb.T_POLL, b"\0\0")[0], sb.T_START)
        t, body = self.ask(ha, sb.T_SAVE_Q, struct.pack(">H", 0))
        self.assertEqual(len(body) - 5, 100)
        t, body = self.ask(ha, sb.T_SAVE_Q, struct.pack(">HB", 0, 40))   # a smaller ask is kept to
        self.assertEqual(len(body) - 5, 40)

    def back_in_room(self, h):
        t, body = self.ask(h, sb.T_POLL, b"\0\0")
        self.assertEqual((t, struct.unpack(">IB", body[:5])), (sb.T_LOAD, (sb.LOBBY_PICK, sb.LOAD_RETURN)))

    def test_a_start_cancelled_mid_download_sends_a_late_go_back_to_the_room(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, self.SAVE), (hb, b"")])
        self.opened(a, b)
        for h in (ha, hb):
            self.assertEqual(self.ask(h, sb.T_POLL, b"\0\0")[0], sb.T_START)
        out, off = bytearray(len(self.SAVE)), 0
        for _ in range(40):                             # B partway down
            off = self.gets(hb, off, out)
            self.step(self.PIECE_S)
        self.assertEqual(a.rooms.end_game(), (0, 0))   # the host cancels the start
        self.advance(1.0)
        self.assertIsNone(b.ls.sid)
        self.assertIsNone(self.gets(hb, off, out))      # SAVE "none": sbc_save_get gives up and the Saturn says GO
        t, body = self.go(hb)
        self.assertEqual((t, body[0]), (sb.T_ERROR, sb.E_NO_MATCH))    # "Could not start: it was cancelled"
        self.hello(hb)                                  # helper_start calls the helper again
        self.assertIsNone(self.puts(hb, b"", 0))
        self.back_in_room(hb)                           # LOAD of the menu: pn_back_to_menu
        self.assertTrue(b.returning)

    def test_a_cancelled_start_sends_every_polling_saturn_back_to_the_room(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, b""), (hb, b"")])
        self.opened(a, b)
        self.assertEqual(a.rooms.end_game(), (0, 0))
        self.advance(1.0)
        self.assertIsNone(b.ls.sid)
        for h in (ha, hb):                              # the host's own Saturn too
            self.back_in_room(h)

    def test_a_start_whose_window_lapses_sends_every_loaded_saturn_back_to_the_room(self):
        a, b = self.bm_room("A", "B")
        a.rooms.start()
        ha, hb = self.disc(a), self.disc(b)
        self.upload_all([(ha, b""), (hb, b"")])
        self.opened(a, b)
        self.advance(sb.LS_PENDING_S + 1, dt=0.5)       # nobody polled
        self.assertEqual((a.ls.sid, b.ls.sid), (None, None))
        for h in (ha, hb):
            self.back_in_room(h)


class E2E(test_e2e.LobbyE2E):
    """Real helpers on loopback: a public room driven by four scripted Saturns over the control channel."""

    distinct = False

    def room_do(self, s, op, a=0, b=0):
        t, _, body = s.ask(sb.T_ROOM_DO, bytes([op, a]) + struct.pack(">I", b))
        return (0, body[1]) if t == sb.T_OK else (body[0], None)

    def rooms(self, s):
        t, _, body = s.ask(sb.T_ROOMS_Q, b"\0")
        out, off = [], 4
        for _ in range(body[3]):
            hnd, fl, game, seats, taken, nmem, host, k = struct.unpack(">BBIBBBBB", body[off:off + 11])
            off += 11 + k
            name = body[off + 1:off + 1 + body[off]].decode()
            off += 1 + body[off]
            out.append(dict(handle=hnd, flags=fl, game=game, seats=seats, taken=taken, host=name))
        return out

    def seat_rows(self, s):
        t, _, body = s.ask(sb.T_ROOM_Q, b"\0")
        rows, off = [], 14
        for _ in range(body[13]):
            idx, seat, fl, req = body[off:off + 4]
            name = body[off + 5:off + 5 + body[off + 4]].decode()
            off += 5 + body[off + 4]
            rows.append((name, seat))
        return rows

    def wait(self, cond, secs, what, helper):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            got = cond()
            if got:
                return got
            time.sleep(0.3)
        raise AssertionError("%s: not within %.0fs\n%s" % (what, secs, helper.log()[-3000:]))

    def test_a_public_room_starts_three_seats_and_a_watcher_in_one_lockstep_game(self):
        names = ["HOST", "SEAT2", "SEAT3", "WATCH"]
        games = os.path.join(self.dir, "online")
        test_games.make_disc(os.path.join(games, "SBBM"), "SBBM", BM, "SATURN BOMBERMAN")
        hs, ss = [], []
        for i, nm in enumerate(names):
            h = test_e2e.HelperProc("r%d" % i, self.dir, self.mm, self.stun, nm, self.lan + ["--games", games],
                                    udp=self.ports[i])
            self.helpers.append(h)
            s = test_e2e.LobbySaturn(h, 0, b"SATURN ONLINE", keep=True)
            self.saturns.append(s)
            hs.append(h)
            ss.append(s)
        for s in ss:                                            # the lobby disc reads rooms: an invite reaches it
            self.rooms(s)
        self.wait(lambda: all(len(s.state()[0]) == 3 for s in ss), 60, "all linked", hs[0])
        self.assertEqual(self.room_do(ss[0], sb.RO_CREATE, 0)[0], 0)
        self.assertEqual(self.room_do(ss[0], sb.RO_GAME, 0, BM)[0], 0)
        for s in ss[1:]:
            room = self.wait(lambda: self.rooms(s), 10, "the room is listed", hs[0])[0]
            self.assertEqual((room["host"], room["seats"], room["flags"] & sb.RF_PRIVATE), ("HOST", 12, 0))
            self.assertEqual(self.room_do(s, sb.RO_JOIN, room["handle"], int(s is ss[3]))[0], 0)  # WATCH just watches
        self.wait(lambda: sorted(self.seat_rows(ss[0])) == [("HOST", 0), ("SEAT2", 1), ("SEAT3", 2),
                                                            ("WATCH", sb.SEAT_NONE)], 10, "seated", hs[0])
        self.assertEqual(self.room_do(ss[0], sb.RO_START), (0, 3))
        self.wait(lambda: all(s.state()[1]["want"] == BM for s in ss), 10, "every console told to load BM", hs[0])
        for s in ss:                                            # each puts in the disc: its switchboard says HELLO
            s.stop_polling()
        ls = []
        for i, h in enumerate(hs):
            ss[i].close()
            x = LsSaturn(h)
            self.saturns.append(x)
            ls.append(x)
            self.assertEqual(x.pending(), (BM, "3 PLAYERS"))
        seats = []
        threads = [threading.Thread(target=lambda x=x: seats.append(x.start())) for x in ls]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(seats, [3] * 4)            # P4-P12 are empty: no pads past P3
        errs = []

        def play(x, pad, n):
            try:
                x.run(n, pad)
            except AssertionError as e:
                errs.append(e)
        threads = [threading.Thread(target=play, args=(x, pad_of(i), 60)) for i, x in enumerate(ls[:3])]
        threads.append(threading.Thread(target=play, args=(ls[3], lambda r: 0x84, 30)))
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if errs:
            raise errs[0]
        for x in ls[1:]:
            n = min(len(x.bundles), 60)
            self.assertEqual(x.bundles[:n], ls[0].bundles[:n])
        for r in range(BM_DELAY, 60):
            want = bytes([sb.ls_pad(pad_of(i)(r - BM_DELAY)) for i in range(3)])
            self.assertEqual(ls[0].bundles[r], want, "frame %d" % r)
        self.assertIn("room session", hs[0].log())


if __name__ == "__main__":
    unittest.main()
