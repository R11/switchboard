#!/usr/bin/env python3
"""Room rules from Aether: Keriotosse 4P, the wait line and its rotation, leaving or dropping mid-game, the host
dropping mid-game, no rejoining a running game; and the round trips Aether's menu shows. python3 -m unittest -v
test_room_rules"""

import os
import struct
import unittest

import test_rooms

sb = test_rooms.sb
DH, BM = test_rooms.DH, test_rooms.BM


class Aether(test_rooms.Rooms):
    bm_room = test_rooms.StartFlow.bm_room
    on_disc = test_rooms.StartFlow.on_disc
    playing = test_rooms.Friction.playing
    helper = test_rooms.Saturn.helper
    do = test_rooms.Saturn.do

    def line(self, l):
        r = l.rooms.room()
        return [l.rooms.name_of(h, r) for h in r.line]

    def duel(self):
        """ANNA hosts a 2-seat game (Die Hard: P3 on sit out); BEN, CARL and DORA join in that order."""
        ls = self.group("ANNA", "BEN", "CARL", "DORA")
        a = ls[0]
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        for l in ls[1:]:
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 4, 5, "joined")
        return ls

    def round(self, a, natural=False):
        """A game is played and ends: by the host's end, or by itself."""
        self.assertEqual(a.rooms.start(), (0, 2))
        r = a.rooms.room()
        r.phase, r.playing = sb.PH_PLAYING, True
        if natural:
            self.advance(sb.ROOM_OVER_S + 1)
        else:
            self.assertEqual(a.rooms.end_game(), (0, 0))
        self.assertEqual(r.phase, sb.PH_IDLE)
        self.advance(1.0)


class Games(unittest.TestCase):
    def test_keriotosse_is_a_four_seat_lockstep_game_and_the_relay_disc_of_that_title_keeps_two(self):
        self.assertEqual(sb.game_seats("KERIOTOSSE", 0xC1D6678E), (4, sb.K_LOCKSTEP, 2, 6))
        self.assertEqual(sb.game_seats("KERIOTOSSE", 0x15899F14)[:2], (2, sb.K_RELAY))     # the XBAND relay disc

    def test_warcraft_ii_takes_a_transport_slot_and_the_relay_disc_keeps_the_default(self):
        self.assertEqual(sb.game_seats("WARCRAFT II", 0x0B92CDD7), (2, sb.K_LOCKSTEP, sb.LS_TRANSPORT, 6))
        self.assertEqual(sb.game_seats("WARCRAFT II XBAND")[:2], (2, sb.K_RELAY))

    def test_gungriffon_ii_2p_is_lockstep_on_two_byte_pads_and_the_relay_disc_is_not(self):
        self.assertEqual(sb.game_seats("GUNGRIFFON II 2P"), (2, sb.K_LOCKSTEP, 2, 6))
        self.assertEqual(sb.game_seats("GUNGRIFFON II")[:2], (2, sb.K_RELAY))

    def test_three_dirty_dwarves_is_a_three_seat_lockstep_game_and_the_relay_disc_keeps_two(self):
        self.assertEqual(sb.game_seats("THREE DIRTY DWARVES", 0x9CC23CB8), (3, sb.K_LOCKSTEP, 2, 6))
        self.assertEqual(sb.game_seats("THREE DIRTY DWARVES")[:2], (2, sb.K_RELAY))       # val12's relay disc


class Pack(unittest.TestCase):
    def test_the_line_travels_at_the_end_of_the_room_and_an_older_body_has_none(self):
        r = sb.Room(0x1234, b"H" * 8, 0.0)
        r.members = [b"H" * 8, b"W" * 8, b"X" * 8]
        r.line = [b"X" * 8, b"W" * 8]
        r.dmode = sb.DM_FIXED
        body = sb.room_pack(r, 0.0)
        u = sb.room_unpack(body, 0.0)
        self.assertEqual((u.line, u.dmode), ([b"X" * 8, b"W" * 8], sb.DM_FIXED))
        old = sb.room_unpack(body[:-17], 0.0)                   # an older helper's room: it ends at the mode
        self.assertEqual((old.line, old.dmode), ([], sb.DM_FIXED))


class Line(Aether):
    def test_a_watcher_waits_and_the_line_rotates_like_onroom(self):
        a, b, c, d = self.duel()
        self.assertEqual(self.seats(a)[:4], ["ANNA", "BEN", "CARL", "DORA"])    # CARL and DORA sit out
        self.assertEqual(b.rooms.wait(True), (0, 0))           # BEN plays: refused by the host
        self.assertEqual(c.rooms.wait(True), (0, 0))           # DORA just watches
        self.advance(1.0)
        self.assertEqual(self.line(a), ["CARL"])
        self.until(lambda: self.line(d) == ["CARL"], 5, "everyone sees the line")
        self.round(a)
        self.assertEqual(self.seats(a)[:4], ["CARL", "ANNA", None, "DORA"])     # longest waiting first; seat order
        self.assertEqual(self.line(a), ["BEN"])
        self.assertTrue(a.rooms.room().detached(b.hid))         # BEN watches, next in line
        self.assertEqual(a.rooms.room().host, a.hid)            # the host rotates too, and stays host
        self.until(lambda: self.line(d) == ["BEN"] and self.seats(d)[:2] == ["CARL", "ANNA"], 5, "they see it")
        self.round(a)
        self.assertEqual(self.seats(a)[:2], ["BEN", "CARL"])
        self.assertEqual(self.line(a), ["ANNA"])
        self.assertEqual(a.rooms.wait(False), (0, 0))           # the host stops waiting, keeps watching
        self.assertEqual(self.line(a), [])
        self.round(a)
        self.assertEqual(self.seats(a)[:2], ["BEN", "CARL"])    # nobody waiting: the same players stay

    def test_a_natural_end_rotates_too(self):
        a, b, c, d = self.duel()
        self.assertEqual(a.rooms.wait(True), (sb.E_SEAT, 0))   # the host plays: refused
        d.rooms.wait(True)
        self.advance(1.0)
        self.round(a, natural=True)
        self.assertEqual(self.seats(a)[:4], ["DORA", "ANNA", "CARL", None])
        self.assertEqual(self.line(a), ["BEN"])

    def test_nobody_waiting_keeps_the_seats_and_an_unwait_leaves_the_line(self):
        a, b, c, d = self.duel()
        c.rooms.wait(True)
        self.advance(1.0)
        c.rooms.wait(False)
        self.advance(1.0)
        self.assertEqual(self.line(a), [])
        self.round(a)
        self.assertEqual(self.seats(a)[:4], ["ANNA", "BEN", "CARL", "DORA"])

    def test_waiting_is_allowed_while_a_game_plays_and_a_seat_taken_leaves_the_line(self):
        a, b, c, d = self.duel()
        self.assertEqual(a.rooms.start(), (0, 2))
        r = a.rooms.room()
        r.phase, r.playing = sb.PH_PLAYING, True
        a.rooms._still_playing = lambda r: True                 # its relay game runs on
        d.rooms.wait(True)
        self.advance(1.0)
        self.assertEqual(self.line(a), ["DORA"])
        a.rooms.end_game()
        self.assertEqual(self.line(a), ["BEN"])
        self.assertEqual(self.seats(a)[:2], ["DORA", "ANNA"])
        self.assertEqual(b.rooms.wait(True), (0, 0))            # already in line: nothing changes
        self.advance(1.0)
        self.assertEqual(self.line(a), ["BEN"])
        a.rooms.seat(b.hid, 4)                                  # the host seats BEN in P5: sitting out, still waiting
        self.assertEqual(self.line(a), ["BEN"])
        a.rooms.seat(b.hid, 0)                                  # into a game seat: out of the line
        self.assertEqual(self.line(a), [])

    def test_the_saturn_waits_and_unwaits_with_ops_17_and_18(self):
        a, b, c, d = self.duel()
        hd, cd = self.helper(d)
        self.assertEqual((sb.RO_WAIT, sb.RO_UNWAIT), (17, 18))
        self.assertEqual(self.do(hd, cd, sb.RO_WAIT), (0, 0))
        self.advance(1.0)
        self.assertEqual(self.line(a), ["DORA"])
        self.assertEqual(self.do(hd, cd, sb.RO_UNWAIT), (0, 0))
        self.advance(1.0)
        self.assertEqual(self.line(a), [])
        self.assertEqual(a.rooms.view()["room"]["waiting"], [])

    def test_a_member_leaving_the_room_leaves_the_line(self):
        a, b, c, d = self.duel()
        c.rooms.wait(True)
        d.rooms.wait(True)
        self.advance(1.0)
        c.rooms.leave()
        self.advance(1.0)
        self.assertEqual(self.line(a), ["DORA"])
        self.assertEqual([w["name"] for w in a.rooms.view()["room"]["waiting"]], ["DORA"])


class LineC(Aether):
    """sbc.c (csbc_main.c) sends ROOM_DO 17 / 18 and reads each row's place in the line from ROOM."""
    setUpClass = classmethod(test_rooms.RoomsC.setUpClass.__func__)
    tearDownClass = classmethod(test_rooms.RoomsC.tearDownClass.__func__)
    client = test_rooms.RoomsC.client

    def places(self, c):
        self.assertEqual(c("poll")[0], "1")
        return dict(x.split(":") for x in c("line").split("|")[1:])

    def test_the_saturn_waits_unwaits_and_reads_the_line(self):
        a, b, c3, d = self.group("ANNA", "BEN", "CARL", "DORA")
        hc, c = self.client(c3)
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "BEN in")
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("do %d 1 0" % sb.RO_JOIN), "0")
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "CARL in")
        d.rooms.join(self.room_of(d, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 4, 5, "DORA in")
        self.advance(1.0)
        self.assertEqual(self.places(c), {"ANNA": "0", "BEN": "0", "CARL": "0", "DORA": "0"})
        self.assertEqual(c("dmode"), str(sb.DM_ADAPTIVE))      # no line: R11's layout, as before
        self.assertEqual(c("wait 1"), "0")                     # ROOM_DO 17
        self.assertIn((sb.T_ROOM_DO, bytes([17, 0, 0, 0, 0, 0])), c.sent)
        self.advance(1.0)
        d.rooms.wait(True)
        self.advance(1.0)
        self.assertEqual(self.line(a), ["CARL", "DORA"])
        self.assertEqual(self.places(c), {"ANNA": "0", "BEN": "0", "CARL": "1", "DORA": "2"})
        self.assertEqual(c("dmode"), str(sb.DM_ADAPTIVE))      # the places come after the mode
        self.assertEqual(c("wait 0"), "0")                     # ROOM_DO 18
        self.assertIn((sb.T_ROOM_DO, bytes([18, 0, 0, 0, 0, 0])), c.sent)
        self.advance(1.0)
        self.assertEqual(self.line(a), ["DORA"])
        self.assertEqual(self.places(c), {"ANNA": "0", "BEN": "0", "CARL": "0", "DORA": "1"})

    def test_an_older_reader_stops_before_the_places(self):
        a, b = self.group("ANNA", "BEN")
        hb, c = self.client(b)
        a.rooms.create()
        self.advance(2.5)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("do %d 1 0" % sb.RO_JOIN), "0")
        self.advance(1.0)
        a.rooms.seat(b.hid, None)
        a.rooms.set_delay_mode(sb.DM_BREAKS)
        b.rooms.wait(True)
        self.advance(1.0)
        tail = b.rooms.room_tail()
        self.assertEqual(tail[-3:], bytes([2, 0, 1]))           # after the mode: two rows, ANNA 0, BEN first
        self.assertEqual(tail[-4], sb.DM_BREAKS)
        self.assertEqual(len(tail), 2 + 2 + len(b.rooms.news_now(True)[1]) + 1 + 1 + 3)
        self.assertEqual(c("dmode"), str(sb.DM_BREAKS))


def tail_pings(tail):
    """A ROOM tail's pings: after the mode come the places (a count, one a row), then a count and a u16 a member."""
    news = tail[3]
    at = 2 + 2 + news + 2
    at += 1 + tail[at]
    n = tail[at]
    return list(struct.unpack(">%dH" % n, tail[at + 1:at + 1 + 2 * n]))


class Pings(Aether):
    """Each linked peer's round trip, measured by the helpers' INFO (a stamp, the echo of the other's, how long
    it was held), and each row's ping (ms, 0xFFFF unknown) appended to the Saturn's STATE rows and ROOM members when
    the Saturn is Aether's menu (HELLO title AETHER); any other program gets the layout without them."""

    def group(self, *names, **k):
        ls = super().group(*names, **k)
        for l in ls:
            l.pings_client = True
        return ls

    def test_info_measures_a_round_trip_to_each_linked_peer(self):
        a, b = self.group("ANNA", "BEN")
        self.advance(4.0)
        pb, pa = a.peers[b.hid], b.peers[a.hid]
        self.assertIsNotNone(pb.rtt)
        self.assertIsNotNone(pa.rtt)
        self.assertLess(a.ping_ms(pb), 0xFFFF)
        self.assertEqual(a.ping_ms(pb), min(0xFFFE, int(round(pb.rtt * 1000))))

    def test_an_older_helpers_info_has_no_stamp_and_its_ping_stays_unknown(self):
        a, b = self.group("ANNA", "BEN")
        sent = []
        real = b._send
        def cut(t, body, p, *x, **k):
            if t == sb.D_INFO:
                body = body[:-10]               # the INFO an older helper sends: it ends at its members
                sent.append(body)
            return real(t, body, p, *x, **k)
        b._send = cut
        self.advance(2.0)                       # what it sent before is in
        a.peers[b.hid].rtt = None
        self.advance(4.0)
        self.assertTrue(sent)
        self.assertIsNone(a.peers[b.hid].rtt)
        self.assertEqual(a.ping_ms(a.peers[b.hid]), 0xFFFF)

    def test_a_client_asks_for_pings_with_a_caps_bit_and_aethers_title_still_gets_them(self):
        a, b = self.group("ANNA", "BEN")
        pf = os.path.join(self.dir, "ANNA.txt")
        with open(pf, "w") as f:
            f.write("ANNA\n")
        h = sb.Helper(pf, links=a, clock=self.clock)
        for caps, title, want in ((0x35F | sb.CAP_PINGS, b"SATIATOR MENU", True), (0x35F, b"SATIATOR MENU", False),
                                  (0x35F, b"AETHER", True)):
            call = h.new_call()
            hello = bytes([5]) + struct.pack(">II", caps, 0) + bytes([len(title)]) + title
            self.assertEqual(sb.Decoder().feed(h.handle(call, sb.T_HELLO, 1, hello))[0][0], sb.T_WELCOME)
            self.assertEqual(a.pings_client, want, title)

    def test_another_program_gets_no_pings(self):
        a, b = self.group("ANNA", "BEN")
        a.rooms.create()
        self.advance(3.0)
        a.pings_client = False
        self.assertEqual(len(a.rooms.room_tail()), 2 + 2 + len(a.rooms.news_now(True)[1]) + 2)   # ends at the mode
        body = a.state_body(True, 0, sb.LOBBY_SATURN_VERSION, 0)
        self.assertEqual(len(body), 2 + 20 * body[1] + 13)

    def test_the_room_tail_carries_each_members_ping_and_ours_is_unknown(self):
        a, b = self.group("ANNA", "BEN")
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "BEN in")
        self.advance(3.0)
        self.assertEqual(tail_pings(a.rooms.room_tail()), [0xFFFF, a.ping_ms(a.peers[b.hid])])
        self.assertEqual(tail_pings(b.rooms.room_tail()), [b.ping_ms(b.peers[a.hid]), 0xFFFF])
        self.assertLess(a.ping_ms(a.peers[b.hid]), 0xFFFF)

    def test_each_state_page_ends_with_its_rows_pings(self):
        names = ["ANNA"] + ["P%d" % i for i in range(6)]
        ls = self.group(*names)
        a = ls[0]
        self.advance(4.0)
        everyone = a.shown()
        self.assertGreater(len(everyone), sb.STATE_PAGE)
        for start in (0, sb.STATE_PAGE):
            body = a.state_body(True, 0, sb.LOBBY_SATURN_VERSION, start)
            rows = body[1]
            self.assertLessEqual(len(body) + 2, sb.MAX_LEN)
            at = 2 + 20 * rows + 13
            self.assertEqual(body[at], rows)
            got = list(struct.unpack(">%dH" % rows, body[at + 1:at + 1 + 2 * rows]))
            self.assertEqual(got, [a.ping_ms(p) for p in everyone[start:start + rows]])


class FullRoom(Aether):
    """A full room (ROOM_MEMBERS, 12-letter names, a NEWS_MAX line, a wait line, invites still pending): every ROOM
    page fits MAX_LEN, the first one with a row, for Aether's menu and any other program."""

    def full(self):
        ls = self.group(*["PLAYERNAME%02d" % i for i in range(sb.MAX_PEERS)])
        a, rest = ls[0], ls[1:]
        a.rooms.create()
        self.advance(2.5)
        guests, invited = rest[:sb.ROOM_MEMBERS - 1], rest[sb.ROOM_MEMBERS - 1:]
        for l in invited:                                       # invited while there was room; never answered
            self.assertEqual(a.rooms.invite(l.hid), (0, 0))
        for l in guests:
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.3)
        self.until(lambda: len(a.rooms.room().members) == sb.ROOM_MEMBERS, 10, "full")
        r = a.rooms.room()
        self.assertEqual(r.invites, [l.hid for l in invited])
        r.line = [h for h in r.members if r.seat_of(h) is None]
        self.assertTrue(r.line)
        a.rooms._say(r, "N" * sb.NEWS_MAX)
        a.rooms._changed(r)
        self.advance(2.0)
        return ls, guests[0], len(invited)

    def pages(self, l):
        rows, start, first = 0, 0, None
        while True:
            body = l.rooms.room_body(start)
            self.assertLessEqual(len(body), sb.MAX_LEN - 2, (l.name, start))
            n = body[13]
            first = n if first is None else first
            rows += n
            start += n
            if n == 0 or start >= body[11]:
                return first, rows, body[11]

    def test_every_page_fits_for_aether_and_other_programs(self):
        ls, b, n_inv = self.full()
        a = ls[0]
        for l in (a, b):
            self.assertEqual(len(l.rooms.news_now(True)[1]), sb.NEWS_MAX, l.name)
        for aether in (True, False):
            for l in (a, b):
                l.pings_client = aether
                first, rows, total = self.pages(l)
                self.assertGreaterEqual(first, 1, (l.name, aether))
                self.assertEqual((rows, total), (sb.ROOM_MEMBERS + n_inv,) * 2, (l.name, aether))

    def test_more_invites_than_links_still_page_and_the_tail_counts_members_only(self):
        ls, b, n_inv = self.full()
        a = ls[0]
        r = a.rooms.room()
        r.invites += [bytes([0xEE, i]) * 4 for i in range(8)]  # past what MAX_PEERS links allow today
        for aether in (True, False):
            a.pings_client = aether
            first, rows, total = self.pages(a)
            self.assertGreaterEqual(first, 1, aether)
            self.assertEqual((rows, total), (sb.ROOM_MEMBERS + n_inv + 8,) * 2, aether)
        a.pings_client = True
        tail = a.rooms.room_tail()
        self.assertEqual(tail[2 + 2 + tail[3] + 2], sb.ROOM_MEMBERS)     # places: the member rows only
        self.assertEqual(len(tail_pings(tail)), sb.ROOM_PINGS)

    def test_a_full_room_takes_no_more_invites(self):
        ls, b, n_inv = self.full()
        a = ls[0]
        self.assertEqual(a.rooms.invite(ls[-1].hid), (0, 0))   # already invited: no change
        r = a.rooms.room()
        r.invites.remove(ls[-1].hid)
        self.assertEqual(a.rooms.invite(ls[-1].hid), (sb.E_FULL, 0))


class PingsC(Aether):
    """sbc.c (csbc_main.c) reads the pings into its STATE peers and ROOM members."""
    setUpClass = classmethod(test_rooms.RoomsC.setUpClass.__func__)
    tearDownClass = classmethod(test_rooms.RoomsC.tearDownClass.__func__)

    def client(self, l):
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, shelf=sb.GameShelf(folders=[]), clock=self.clock)
        h.call = h.new_call()
        c = test_rooms.test_lobby.CClient(self.exe, h)
        self.addCleanup(c.close)
        self.assertEqual(c("hello 35F 4 0 AETHER")[:4], "ok " + l.name[0])    # Aether's menu (onglue.h)
        self.assertTrue(l.pings_client)
        return h, c

    def test_the_saturn_reads_the_pings_of_the_lobby_and_of_its_room(self):
        a, b, c3 = self.group("ANNA", "BEN", "CARL")
        hc, c = self.client(c3)
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "BEN in")
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("do %d 1 0" % sb.RO_JOIN), "0")
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "CARL in")
        self.advance(3.0)
        self.assertEqual(c("poll")[0], "1")
        want = {p.name: str(c3.ping_ms(p)) for p in c3.shown()}
        self.assertEqual(dict(x.split(":") for x in c("pings").split("|")[1:]), want)
        self.assertNotIn("65535", want.values())
        rp = dict(x.split(":") for x in c("rping").split("|")[1:])
        self.assertEqual(rp, {"ANNA": str(c3.ping_ms(c3.peers[a.hid])), "BEN": str(c3.ping_ms(c3.peers[b.hid])),
                              "CARL": "65535"})

    def test_the_saturn_reads_who_is_ready_and_says_it_is(self):
        a, b, c3 = self.group("ANNA", "BEN", "CARL")
        hc, c = self.client(c3)
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "BEN in")
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("do %d 1 0" % sb.RO_JOIN), "0")
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "CARL in")
        self.assertEqual(c("ready"), "3|ANNA:0|BEN:0|CARL:0")
        b.rooms.set_ready(True)
        self.advance(2.0)
        self.assertEqual(c("do %d 0 0" % sb.RO_READY), "0")
        self.advance(2.0)
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("ready"), "3|ANNA:0|BEN:1|CARL:1")
        room = c3.rooms.room_body
        c3.rooms.room_body = lambda start: room(start)[:-5]     # an older helper: no Ready mask and no ms
        self.assertEqual(c("ready"), "0|ANNA:0|BEN:0|CARL:0")

    def test_an_older_helpers_state_leaves_every_ping_unknown(self):
        a, b = self.group("ANNA", "BEN")
        hb, c = self.client(b)
        self.advance(3.0)
        self.assertEqual(c("poll")[0], "1")
        self.assertNotEqual(c("pings"), "1|ANNA:65535")
        state = b.state_body
        b.state_body = lambda *x, **k: state(*x, **k)[:-3]      # one row: its ping trailer cut off
        self.assertEqual(c("poll")[0], "1")
        self.assertEqual(c("pings"), "1|ANNA:65535")


class MidGame(Aether):
    def over(self, *ls):
        box = {l.name: [] for l in ls}
        for l in ls:
            l.on_game_over = (lambda b: lambda game, why: b.append(why))(box[l.name])
        return box

    def test_a_player_leaving_leaves_the_rest_playing_down_to_the_last(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.playing(a, b, c)
        over = self.over(a, b, c)
        b.ls.end("our Saturn went quiet", over=False)          # B drops: A and C play on, B's pad idle
        self.advance(1.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        self.assertIsNotNone(a.ls.sid)
        self.assertIn(1, a.ls.relay.dead)
        self.assertEqual(a.rooms.room().seat_of(b.hid), 1)      # B keeps its seat, idle
        self.assertEqual(a.rooms.news_now(True)[1], "B left: an idle pad now")
        c.rooms.leave()                                         # C leaves: A plays on with two idle pads
        self.advance(1.0)
        self.assertIsNotNone(a.ls.sid)
        self.assertEqual(a.ls.relay.dead, {1, 2})
        self.assertFalse(over["A"])
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        frame = a.ls.relay.next
        for run in range(10, 20):
            a.ls.from_saturn(sb.ls_up(run, 0))
            self.advance(0.05, dt=0.05)
        self.assertGreater(a.ls.relay.next, frame)              # its frames still go out

    def test_a_watcher_leaving_never_ends_the_game(self):
        a, b, c = self.bm_room("A", "B", "C")
        a.rooms.seat(c.hid, None)                               # C watches
        self.playing(a, b, c)
        c.ls.end("our Saturn went quiet", over=False)
        self.advance(1.0)
        self.assertIsNotNone(a.ls.sid)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)

    def test_the_host_dropping_mid_game_ends_it_cleanly_and_the_next_member_hosts(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.playing(a, b, c)
        over = self.over(b, c)
        self.net.down.add(a.sock)                               # A's helper dies mid-game
        self.until(lambda: b.rooms.hosting(), sb.LOSS_S + sb.ROOM_LOST_S + 5, "B takes over", dt=0.5)
        self.advance(1.0)
        for l in (b, c):
            self.assertIsNone(l.ls.sid, l.name)                 # ended, not playing on alone
            self.assertFalse(l.ls.solo, l.name)
            self.assertTrue(l.returning, l.name)                 # sent back to the room (R11 14:49Z)
            self.assertEqual(l.rooms.room().phase, sb.PH_IDLE, l.name)
            self.assertEqual(l.rooms.room().host, b.hid, l.name)
        self.assertIsNone(b.rooms.cur)
        self.assertIsNone(c.rooms.cur)
        r = b.rooms.room()
        self.assertEqual(r.ended, r.start["stamp"])             # the members' copies end that start

    def test_the_host_dropping_while_it_watches_a_relay_game_leaves_that_game_playing(self):
        a, b, c = self.group("A", "B", "C")
        a.rooms.create()
        a.rooms.set_game(DH)
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
            self.advance(0.5)
        self.until(lambda: len(a.rooms.room().members) == 3, 5, "joined")
        a.rooms.seat(a.hid, None)                               # A watches; B and C play
        a.rooms.seat(c.hid, 0)
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        for l in (b, c):
            l.set_local(game=DH, where=sb.W_SWITCHBOARD)
        self.advance(2.0)
        self.assertTrue(b.go(b.patch.idx, DH) and c.go(c.patch.idx, DH))
        self.advance(3.0)
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        over = self.over(b, c)
        self.net.down.add(a.sock)                               # A's helper dies mid-game
        self.until(lambda: b.rooms.hosting(), sb.LOSS_S + sb.ROOM_LOST_S + 5, "B takes over", dt=0.5)
        self.advance(3.0)
        for l in (b, c):
            self.assertTrue(l.patch and l.patch.active, l.name)
            self.assertFalse(over[l.name], l.name)
            self.assertEqual(l.rooms.room().phase, sb.PH_PLAYING, l.name)
            self.assertEqual(l.rooms.room().host, b.hid, l.name)

    def late(self):
        """A and B play Bomberman in A's room; C, in the lobby, has not joined."""
        a, b, c = self.group("A", "B", "C")
        for l in (a, b, c):
            l.ls = sb.Lockstep(l)
            l.ls.deliver = lambda data: True
        a.rooms.create()
        a.rooms.set_game(BM)
        self.advance(2.5)
        b.rooms.join(self.room_of(b, a).rid)
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "B joined")
        self.playing(a, b)
        return a, b, c

    def test_joining_a_running_game_watches_and_the_line_seats_it_next(self):
        a, b, c = self.late()
        hc, cc = self.helper(c)
        self.assertEqual(self.do(hc, cc, sb.RO_JOIN, c.rooms.handle(self.room_of(c, a).rid)), (0, 0))   # op 2
        self.until(lambda: c.hid in a.rooms.room().members, 5, "C is in")
        r = a.rooms.room()
        self.assertIsNone(r.seat_of(c.hid))                     # watching: no seat
        self.assertTrue(r.detached(c.hid))
        self.assertNotIn(c.hid, r.start["plays"] + r.start["watchers"])     # not in the running game
        self.assertNotIn(c.hid, a.ls.recv)
        self.advance(2.0)
        self.assertEqual((c.want, c.ls.rcfg, c.ls.sid, c.rooms.cur), (0, None, None, None))
        self.assertEqual(c.rooms.seat(c.hid, 3), (sb.E_PLAYING, 0))         # no seat mid-game
        self.assertEqual(c.rooms.wait(True), (0, 0))
        self.advance(1.0)
        self.assertEqual(self.line(a), ["C"])
        self.assertEqual(a.rooms.end_game(), (0, 0))
        self.assertEqual(r.seat_of(c.hid), 0)                   # waited longest: P1
        self.assertEqual(self.seats(a)[:3], ["C", "A", "B"])

    def test_joining_a_running_game_then_taking_a_free_seat_after_it(self):
        a, b, c = self.late()
        self.assertEqual(c.rooms.join(self.room_of(c, a).rid), (0, 0))
        self.until(lambda: c.rooms.room() is not None, 5, "C is in")
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)  # the game runs on
        a.rooms.end_game()
        self.advance(1.0)
        self.assertEqual(c.rooms.seat(c.hid, 3), (0, 0))
        self.until(lambda: self.seats(a)[3] == "C", 5, "C takes P4")
        for l in (a, b, c):
            l.set_local(where=sb.W_SWITCHBOARD)
        self.assertEqual(a.rooms.start(), (0, 3))               # C plays the next game

    def test_no_joining_while_a_start_loads(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.assertEqual(a.rooms.start(), (0, 3))
        self.advance(1.0)
        self.until(lambda: c.rooms.room().phase == sb.PH_LOADING, 5, "C sees the start loading")
        rid = c.rooms.room().rid
        c.rooms.leave()
        self.advance(1.0)
        self.assertEqual(c.rooms.join(rid), (sb.E_STARTING, 0))         # back in only when it plays or is idle

    def test_no_rejoining_a_running_game(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.playing(a, b, c)
        b.ls.end("our Saturn went quiet", over=False)          # B drops
        self.advance(1.0)
        self.on_disc(b)                                         # B's Saturn is back on the disc
        self.advance(3.0)
        self.assertIsNone(b.ls.sid)                             # no session for it mid-game
        self.assertIn(1, a.ls.relay.dead)
        self.assertEqual(b.rooms.seat(b.hid, 5), (sb.E_PLAYING, 0))         # no seat of its own
        self.assertEqual(a.rooms.seat(b.hid, 2), (sb.E_NOT_IN_GAME, 0))     # nor from the host
        self.assertIn(b.hid, a.rooms.room().members)            # it waits in the room
        self.assertEqual(a.rooms.end_game(), (0, 0))
        self.advance(1.0)
        for l in (a, b, c):
            l.set_local(where=sb.W_SWITCHBOARD)
        self.assertEqual(a.rooms.start(), (0, 3))               # back in for the next game
        self.assertIn(b.hid, a.rooms.room().start["plays"])


class HostQuiet(Aether):
    """The lockstep host's Saturn going quiet (reset, switched off) ends the room's game for everyone, back to the
    room as the host's own leave does: the seats would otherwise wait for bundles that never come."""

    def test_the_hosts_saturn_going_quiet_sends_every_seat_back_to_the_room(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.playing(a, b, c)
        sent = {}
        for l in (a, b, c):
            sent[l.name] = []
            l.ls.deliver = sent[l.name].append
            l.ls.from_saturn(sb.ls_up(10, 0, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))
            self.assertTrue(l.ls.feed.can_reset, l.name)
        a.ls.from_saturn(sb.ls_up(5, 0, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))   # a keepalive: an old run
        self.assertTrue(a.ls.feed.keepalive)
        for _ in range(int(sb.LS_QUIET_S / 0.25) + 4):         # B and C go on sending; A says nothing
            for l in (b, c):
                l.ls.from_saturn(sb.ls_up(11, 0, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))
            self.advance(0.25, dt=0.25)
        self.advance(1.0)
        self.assertEqual([sent[n].count(sb.ls_reset()) for n in "BC"], [3, 3])
        for l in (a, b, c):
            self.assertIsNone(l.ls.sid, l.name)
        self.assertTrue(b.returning and c.returning)
        r = a.rooms.room()
        self.assertEqual((r.phase, sorted(r.members)), (sb.PH_IDLE, sorted([a.hid, b.hid, c.hid])))


def resetting(self, *ls):
    """Each Saturn's hook says (LEAD) it takes LS_RESET; what each helper sends its Saturn from here on."""
    sent = {}
    for l in ls:
        sent[l.name] = []
        l.ls.deliver = sent[l.name].append
        l.ls.from_saturn(sb.ls_up(10, 0, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))
        self.assertTrue(l.ls.feed.can_reset, l.name)
    return sent


class Drain(Aether):
    """Bytes our Saturn sent that this process has not read yet (it was held up) are read before its silence is
    called: a seat's and the host's own."""
    resetting = resetting

    def test_the_server_reads_what_waits_on_the_call(self):
        import socket
        import time
        import types
        x, y = socket.socketpair()
        self.addCleanup(x.close)
        self.addCleanup(y.close)
        reads = []
        srv = types.SimpleNamespace(conn={"mode": "lockstep", "sock": x}, _read=lambda: reads.append(x.recv(64)))
        sb.Server._drain_saturn(srv)
        self.assertEqual(reads, [])
        y.sendall(b"xyz")
        time.sleep(0.05)
        sb.Server._drain_saturn(srv)
        self.assertEqual(reads, [b"xyz"])

    def quiet_but_pending(self, l):
        l.ls.from_saturn(sb.ls_up(5, 0, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))   # a keepalive: an old run
        reads = []
        l.drain_saturn = lambda: (reads.append(1), l.ls.from_saturn(sb.ls_up(11, 0, lead=sb.LS_LEAD_NONE)))
        return reads

    def test_a_seat_reads_what_is_waiting_before_it_calls_its_saturn_quiet(self):
        a, b = self.bm_room("A", "B")
        self.playing(a, b)
        self.resetting(a, b)
        reads = self.quiet_but_pending(b)
        self.advance(sb.LS_QUIET_S + 0.5, dt=0.25)
        self.assertTrue(reads)
        self.assertIsNotNone(b.ls.sid)

    def test_the_host_reads_what_is_waiting_before_it_calls_its_saturn_quiet(self):
        a, b = self.bm_room("A", "B")
        self.playing(a, b)
        self.resetting(a, b)
        reads = self.quiet_but_pending(a)
        for _ in range(int(sb.LS_QUIET_S / 0.25) + 2):
            b.ls.from_saturn(sb.ls_up(11, 0, lead=sb.LS_LEAD_NONE))
            self.advance(0.25, dt=0.25)
        self.assertTrue(reads)
        self.assertIsNotNone(a.ls.sid)

class HeldUp(Aether):
    """A helper held up (its process stopped for seconds: a loaded machine) counts no silence over that time, neither
    its own Saturn's nor the seats' helpers'."""
    resetting = resetting

    def test_a_held_up_host_ends_nothing_and_gives_no_seat_up(self):
        a, b = self.bm_room("A", "B")
        self.playing(a, b)
        self.resetting(a, b)
        a.ls.from_saturn(sb.ls_up(5, 0, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))   # a keepalive: an old run
        self.clock.t += 8.0                                     # A's helper held up 8 s: nothing ran
        a.ls.tick()
        self.assertIsNotNone(a.ls.sid)
        self.assertEqual(a.ls.relay.dead, set())
        a.ls.from_saturn(sb.ls_up(11, 0, lead=sb.LS_LEAD_NONE))   # what it sent meanwhile arrives
        b.ls.from_saturn(sb.ls_up(11, 0, lead=sb.LS_LEAD_NONE))
        self.advance(0.5, dt=0.25)
        self.assertIsNotNone(a.ls.sid)

    def test_silence_after_the_hold_still_counts(self):
        a, b = self.bm_room("A", "B")
        self.playing(a, b)
        self.resetting(a, b)
        a.ls.from_saturn(sb.ls_up(5, 0, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))
        self.clock.t += 8.0
        a.ls.tick()
        for _ in range(int(sb.LS_QUIET_WAIT_S / 0.25) + 4):     # B goes on; A's Saturn says nothing
            b.ls.from_saturn(sb.ls_up(11, 0, lead=sb.LS_LEAD_NONE))
            self.advance(0.25, dt=0.25)
        self.assertIsNone(a.ls.sid)

class Flush(unittest.TestCase):
    """The line is never dropped right after a RESET went to our Saturn: the DreamPi must pass the bytes on first."""

    def test_a_reset_holds_the_drop_for_the_quiet_time(self):
        c = {"last_rx": 0.0}
        self.assertTrue(sb.Server.drop_due(c, sb.LS_QUIET_S + 0.1))
        c["reset_t"] = sb.LS_QUIET_S
        self.assertFalse(sb.Server.drop_due(c, sb.LS_QUIET_S + 0.1))
        self.assertTrue(sb.Server.drop_due(c, 2 * sb.LS_QUIET_S + 0.1))

    def test_a_reset_sent_to_our_saturn_is_stamped(self):
        import types
        out = []
        srv = types.SimpleNamespace(conn={"mode": "lockstep", "last_rx": 0.0}, clock=lambda: 7.0,
                                    _send=lambda c, d: out.append(d) or True)
        self.assertTrue(sb.Server._ls_to_saturn(srv, sb.ls_up(1, 0)))
        self.assertNotIn("reset_t", srv.conn)
        self.assertTrue(sb.Server._ls_to_saturn(srv, sb.ls_reset()))
        self.assertEqual((srv.conn["reset_t"], out[-1]), (7.0, sb.ls_reset()))

    def test_the_hosts_quiet_drop_waits_for_the_reset_it_sent(self):
        import types
        closed, now = [], [10.0]
        srv = types.SimpleNamespace(conn={"n": 1, "mode": "lockstep", "last_rx": 0.0, "reset_t": 10.0},
                                    helper=types.SimpleNamespace(launcher=None), clock=lambda: now[0],
                                    drop_due=sb.Server.drop_due, _close=closed.append)
        sb.Server._drop_line(srv, "reset")              # the host's quiet: the RESET went out just now
        self.assertEqual(closed, [])
        now[0] = 10.0 + sb.LS_QUIET_S + 0.1
        sb.Server._drop_line(srv, "reset")
        self.assertEqual(closed, ["reset"])

    def test_the_wait_for_the_reset_is_in_the_step_timeout(self):
        c = {"last_rx": 0.0, "reset_t": 10.0}
        self.assertEqual(sb.Server.quiet_from(c), 10.0)
        self.assertEqual(sb.Server.quiet_from({"last_rx": 12.0, "reset_t": 10.0}), 12.0)
        self.assertEqual(sb.Server.quiet_from({"last_rx": 3.0}), 3.0)


def room_ready(body):
    """{row name: ready} from a T_ROOM body's first page: the rows, then the tail's Ready mask."""
    total, start, n = body[11:14]
    off, names = 14, []
    for _ in range(n):
        k = body[off + 4]
        names.append(body[off + 5:off + 5 + k].decode())
        off += 5 + k
    off += 2                                                    # phase, seats used
    off += 1 + 1 + body[off + 1]                                # news seq, news
    off += 2                                                    # next host, delay mode
    off += 1 + body[off]                                        # places in the wait line
    off += 1 + 2 * body[off]                                    # pings
    k, mask = body[off], struct.unpack(">H", body[off + 1:off + 3])[0]
    return dict((nm, bool(mask >> i & 1)) for i, nm in enumerate(names[:k]))


def room_count(body):
    """The ms left on the host's Start countdown from a T_ROOM body's first page: the u16 after the Ready mask."""
    total, start, n = body[11:14]
    off = 14
    for _ in range(n):
        off += 5 + body[off + 4]
    off += 2
    off += 1 + 1 + body[off + 1]
    off += 2
    off += 1 + body[off]
    off += 1 + 2 * body[off]
    off += 1 + 2                                                # the Ready mask
    assert off + 2 == len(body), (off, len(body))               # the last field of the tail
    return struct.unpack(">H", body[off:off + 2])[0]


class Ready(Aether):
    """A member says Ready (ROOM_DO 19) or not (20); every member's Saturn reads it in its ROOM (after the pings: the
    member rows' count and a 16-bit mask). It only shows: the host's Start does not wait for it. A start clears it;
    so does leaving; it is refused while a start loads or the game plays."""

    def helper(self, l):
        """Aether's menu on l's helper (HELLO title AETHER): its ROOM carries the pings and the Ready mask."""
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, clock=self.clock)
        call = h.new_call()
        hello = bytes([5]) + struct.pack(">II", 0x35F, 0) + bytes([6]) + b"AETHER"
        self.assertEqual(sb.Decoder().feed(h.handle(call, sb.T_HELLO, 1, hello))[0][0], sb.T_WELCOME)
        return h, call

    def room(self, h, call, seq=40):
        t, _, body = sb.Decoder().feed(h.handle(call, sb.T_ROOM_Q, seq, b"\0"))[0]
        self.assertEqual(t, sb.T_ROOM)
        self.assertLessEqual(len(body), sb.MAX_LEN)
        return room_ready(body)

    def test_ready_travels_to_every_member_and_a_start_clears_it(self):
        self.assertEqual((sb.RO_READY, sb.RO_UNREADY), (19, 20))
        a, b, c = self.bm_room("A", "B", "C")
        ha, ca = self.helper(a)
        hb, cb = self.helper(b)
        self.assertEqual(self.room(ha, ca), {"A": False, "B": False, "C": False})
        self.assertEqual(self.do(hb, cb, sb.RO_READY), (0, 0))  # a guest: through the host
        self.assertEqual(self.do(ha, ca, sb.RO_READY), (0, 0))  # the host itself
        self.advance(1.0)
        for h, call in ((ha, ca), (hb, cb)):
            self.assertEqual(self.room(h, call), {"A": True, "B": True, "C": False})
        self.until(lambda: sorted(c.rooms.room().ready) == sorted([a.hid, b.hid]), 5, "C's copy has it")
        self.assertEqual(self.do(hb, cb, sb.RO_UNREADY), (0, 0))
        self.advance(1.0)
        self.assertEqual(self.room(ha, ca), {"A": True, "B": False, "C": False})
        self.assertEqual(a.rooms.start()[0], 0)                 # C was not ready: the start does not wait for it
        self.advance(sb.START_COUNT_S + 1.0)                    # (a pings client's host: after its countdown)
        self.assertEqual(a.rooms.room().ready, [])
        self.assertEqual(a.rooms.set_ready(True), (sb.E_STARTING, 0))     # refused while it starts
        self.do(hb, cb, sb.RO_READY)                            # a guest's: the host refuses it
        self.advance(1.0)
        self.assertEqual(a.rooms.room().ready, [])
        self.assertEqual(self.room(hb, cb), {"A": False, "B": False, "C": False})

    def test_leaving_drops_the_mark(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.assertEqual(b.rooms.set_ready(True), (0, 0))
        self.advance(1.0)
        self.assertEqual(a.rooms.room().ready, [b.hid])
        b.rooms.leave()
        self.advance(1.0)
        self.assertEqual(a.rooms.room().ready, [])

    def test_the_mark_travels_between_helpers_and_an_older_reader_stops_before_it(self):
        r = sb.Room(0x1234, b"H" * 8, 0.0)
        r.members = [b"H" * 8, b"W" * 8]
        r.ready = [b"W" * 8]
        body = sb.room_pack(r, 0.0)
        self.assertEqual((sb.room_unpack(body, 0.0).ready, sb.room_unpack(body, 0.0).line), ([b"W" * 8], []))
        r.line = [b"H" * 8]
        body = sb.room_pack(r, 0.0)
        u = sb.room_unpack(body, 0.0)
        self.assertEqual((u.ready, u.line), ([b"W" * 8], [b"H" * 8]))
        old = sb.room_unpack(body[:-9], 0.0)                    # an older helper's body: it ends at the line
        self.assertEqual((old.ready, old.line), ([], [b"H" * 8]))


class Countdown(Aether):
    """Every room's Start counts down START_COUNT_S (5 s) before its start (the load) begins, whoever hosts. Every
    member's STATE seconds byte (and the page's secs) shows it; a pings client's ROOM also carries the ms left after
    the Ready mask (u16, 0: none runs), so every menu shows the same number; the host's cancel (ROOM_DO DECIDE,
    DEC_CANCEL) clears it and nothing loads."""

    helper = Ready.helper                                       # Aether's menu: its ROOM carries the ms

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, sb, "START_COUNT_S", sb.START_COUNT_S)
        sb.START_COUNT_S = 5.0                                  # the helper's own (the other suites load at once)

    def count(self, h, call):
        t, _, body = sb.Decoder().feed(h.handle(call, sb.T_ROOM_Q, 41, b"\0"))[0]
        self.assertEqual(t, sb.T_ROOM)
        self.assertLessEqual(len(body), sb.MAX_LEN)
        return room_count(body)

    def test_start_counts_down_on_every_console_then_loads(self):
        self.assertEqual(sb.START_COUNT_S, 5.0)
        a, b, c = self.bm_room("A", "B", "C")
        ha, ca = self.helper(a)
        hb, cb = self.helper(b)
        self.assertEqual((self.count(ha, ca), self.count(hb, cb)), (0, 0))
        self.assertEqual(self.do(ha, ca, sb.RO_START), (0, 3))
        self.assertEqual(self.count(ha, ca), 5000)
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)      # nothing loads yet
        self.advance(1.0)
        na, nb = self.count(ha, ca), self.count(hb, cb)
        self.assertTrue(3900 <= na <= 4000, na)
        self.assertLessEqual(abs(na - nb), 250)                 # the guest's is the host's, one test tick later
        self.assertEqual(self.do(ha, ca, sb.RO_START), (0, 3))  # pressed again: the countdown stands
        self.assertTrue(3900 <= self.count(ha, ca) <= 4000)
        self.assertIsNone(a.rooms.room().start)
        self.advance(sb.START_COUNT_S - 1.0 + 0.5)
        r = a.rooms.room()
        self.assertEqual((r.phase, r.count_end), (sb.PH_LOADING, None))
        self.assertIsNotNone(r.start)
        self.advance(1.0)
        self.assertEqual((self.count(ha, ca), self.count(hb, cb)), (0, 0))
        self.assertEqual(b.rooms.room().phase, sb.PH_LOADING)

    def test_the_hosts_cancel_clears_it_and_nothing_loads(self):
        a, b = self.bm_room("A", "B")
        ha, ca = self.helper(a)
        hb, cb = self.helper(b)
        self.assertEqual(self.do(ha, ca, sb.RO_START), (0, 2))
        self.advance(1.0)
        self.assertGreater(self.count(hb, cb), 0)
        self.assertEqual(self.do(hb, cb, sb.RO_DECIDE, sb.DEC_CANCEL)[0], sb.E_NOT_HOST)    # a guest cannot
        self.assertEqual(self.do(ha, ca, sb.RO_DECIDE, sb.DEC_CANCEL), (0, 0))
        self.advance(1.0)
        self.assertEqual((self.count(ha, ca), self.count(hb, cb)), (0, 0))
        self.advance(sb.START_COUNT_S + 1.0)
        r = a.rooms.room()
        self.assertEqual((r.phase, r.start, r.playing), (sb.PH_IDLE, None, False))

    def test_another_game_or_a_new_host_clears_it(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.assertEqual(a.rooms.start(), (0, 3))
        a.rooms.set_game(DH)
        self.assertIsNone(a.rooms.room().count_end)
        self.assertEqual(a.rooms.start()[0], 0)
        self.advance(1.0)
        self.assertIsNotNone(b.rooms.room().count_end)
        a.rooms.leave()                                         # B hosts now: A's countdown is not B's
        self.until(lambda: b.rooms.room().host == b.hid, 10, "B hosts")
        self.assertIsNone(b.rooms.room().count_end)
        self.advance(sb.START_COUNT_S + 1.0)
        self.assertEqual(b.rooms.room().phase, sb.PH_IDLE)

    def test_when_nobody_is_left_at_its_end_it_just_stops(self):
        a, b = self.bm_room("A", "B")
        self.assertEqual(a.rooms.start(), (0, 2))
        b.rooms.leave()
        self.advance(sb.START_COUNT_S + 1.0)
        r = a.rooms.room()
        self.assertEqual((r.phase, r.count_end, r.start), (sb.PH_IDLE, None, None))
        self.assertEqual(a.rooms.news_now()[1], "The start stopped: nobody to play")   # said, not just gone

    def test_its_start_is_news_on_every_console_for_a_disc_that_shows_no_seconds(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.assertEqual(a.rooms.start(), (0, 3))
        self.advance(1.0)
        for l in (a, b, c):
            self.assertEqual(l.rooms.news_now()[1], "Starting in 5 s", l.name)

    def test_the_hosts_end_game_cancels_it_for_a_disc_without_decide(self):
        a, b = self.bm_room("A", "B")
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        self.assertEqual(a.rooms.end_game(), (0, 0))            # ROOM_DO 13 in the idle room
        self.assertIsNone(a.rooms.room().count_end)
        self.advance(1.0)
        self.assertEqual((b.rooms.room().count_end, b.rooms.news_now()[1]), (None, "A cancelled the start"))
        self.advance(sb.START_COUNT_S + 1.0)
        r = a.rooms.room()
        self.assertEqual((r.phase, r.start), (sb.PH_IDLE, None))

    def test_any_host_counts_down_and_every_consoles_state_shows_the_seconds(self):
        a, b, c = self.bm_room("A", "B", "C")
        self.assertFalse(a.pings_client or b.pings_client)     # a switchboard host and guests: no pings
        self.assertEqual(a.state_body(True, 0, 5, 0)[-1], 0xFF)
        self.assertEqual(a.rooms.start(), (0, 3))
        self.assertEqual(a.rooms.start(), (0, 3))               # pressed again: it stands, the same answer
        self.assertEqual((a.rooms.room().phase, a.rooms.room().start), (sb.PH_IDLE, None))
        self.assertEqual(a.rooms.countdown(), 5)
        self.advance(1.5)                                       # (a guest's copy: one room's trip behind)
        for l in (a, b, c):                                     # STATE's seconds byte, the panel's and the menus'
            self.assertIn(l.rooms.countdown(), (3, 4), l.name)
            self.assertEqual(l.state_body(True, 0, 5, 0)[-1], l.rooms.countdown())
        self.advance(sb.START_COUNT_S)
        self.assertEqual(a.rooms.room().phase, sb.PH_LOADING)
        self.assertLessEqual(a.rooms.countdown(), sb.START_LOAD_S)     # on to the load's own seconds

    def test_a_guest_that_takes_over_from_a_gone_host_drops_its_countdown(self):
        a, b, c = self.bm_room("A", "B", "C")
        sb.START_COUNT_S = 60.0                                 # still running when B notices A is gone
        self.assertEqual(a.rooms.start(), (0, 3))
        self.advance(1.0)
        self.assertIsNotNone(b.rooms.room().count_end)
        self.net.down.add(a.sock)
        self.until(lambda: b.rooms.room() is not None and b.rooms.room().host == b.hid,
                   sb.LOSS_S + sb.ROOM_LOST_S + 5, "B hosts", dt=0.5)
        self.assertIsNone(b.rooms.room().count_end)
        self.assertIsNone(b.rooms.countdown())
        self.until(lambda: c.rooms.room().host == b.hid and c.rooms.room().count_end is None, 5, "C hears B's room")
        self.advance(sb.START_COUNT_S + 1.0, dt=0.5)
        r = b.rooms.room()
        self.assertEqual((r.phase, r.start), (sb.PH_IDLE, None))

    def test_it_travels_between_helpers_and_an_older_reader_stops_before_it(self):
        r = sb.Room(0x1234, b"H" * 8, 0.0)
        r.members = [b"H" * 8, b"W" * 8]
        r.count_end = 10.0
        body = sb.room_pack(r, 7.5)
        self.assertEqual(body[-2:], b"\x09\xc4")               # 2500 ms
        u = sb.room_unpack(body, 100.0)
        self.assertAlmostEqual(u.count_end, 102.5)
        self.assertEqual((u.line, u.ready), ([], []))
        self.assertIsNone(sb.room_unpack(body[:-2], 100.0).count_end)   # an older helper's body ends at the Ready list
        r.count_end = None
        self.assertIsNone(sb.room_unpack(sb.room_pack(r, 7.5), 100.0).count_end)
        r.count_end = 7.0                                       # due, not fired yet: 1 ms, still running
        self.assertEqual(sb.count_ms(r, 7.5), 1)


class GameNews(Aether):
    """The room's news on a cancelled countdown and for a member without the room's game, and the seat a member
    past the game's seats reads on Aether's menu (it has no seats past them)."""

    def lacking(self, game):
        """A hosts game; B and C join; C's card does not have it (A knows C's list)."""
        a, b, c = self.group("A", "B", "C")
        test_rooms.lists(c, {DH: "DIE HARD ARCADE"} if game == BM else {BM: "SATURN BOMBERMAN"})
        c._info_all()
        for p in a.peers.values():
            p.games_asked = 0
        self.advance(sb.GAMES_ASK_S + 2)
        a.rooms.create()
        self.advance(2.5)
        for l in (b, c):
            l.rooms.join(self.room_of(l, a).rid)
        self.until(lambda: len(self.room_of(a, a).members) == 3, 5, "both joined")
        self.assertEqual(a.rooms.set_game(game), (0, 1))
        self.advance(1.0)
        return a, b, c

    def test_the_hosts_countdown_cancel_is_news_on_its_own_console_too(self):
        self.addCleanup(setattr, sb, "START_COUNT_S", sb.START_COUNT_S)
        sb.START_COUNT_S = 5.0
        a, b = self.bm_room("A", "B")
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        self.assertEqual(a.rooms.news_now()[1], "Starting in 5 s")
        self.assertEqual(a.rooms.decide(sb.DEC_CANCEL), (0, 0))
        self.assertEqual(a.rooms.news_now()[1], "Start cancelled")   # not "Starting in 5 s" until it lapses
        self.advance(1.0)
        self.assertEqual(b.rooms.news_now()[1], "A cancelled the start")

    def test_a_member_past_the_games_seats_reads_as_watching_on_aether(self):
        a, b, c = self.lacking(DH)                              # two seats: C, without it, sits in P3
        self.assertEqual(a.rooms.room().seat_of(c.hid), 2)
        self.assertTrue(c.rooms.room().mflags[c.hid] & sb.M_NO_GAME)
        c.pings_client = True                                   # Aether's menu
        head, rows = c.rooms.room_head(), c.rooms.room_rows()
        self.assertEqual(head[7], sb.SEAT_NONE)                 # not "YOU P3" of a 2-seat game
        seats = dict((bytes(x[5:5 + x[4]]).decode(), x[1]) for x in rows)
        self.assertEqual(seats, {"A": 0, "B": 1, "C": sb.SEAT_NONE})
        self.assertTrue(all(x[1] < c.rooms.used(c.rooms.room()) or x[1] == sb.SEAT_NONE for x in rows))
        c.pings_client = False                                  # the lobby disc's panel shows it sitting out
        self.assertEqual(c.rooms.room_head()[7], 2)

    def test_a_start_tells_a_member_without_the_game_and_the_room(self):
        a, b, c = self.lacking(BM)
        title = a.rooms.room().title
        self.assertTrue(title)
        self.assertEqual(a.rooms.start(), (0, 2))
        self.advance(1.0)
        self.assertEqual(c.rooms.news_now()[1], "You don't have %s" % title)
        for l in (a, b):
            self.assertEqual(l.rooms.news_now()[1], "C doesn't have %s" % title, l.name)


if __name__ == "__main__":
    unittest.main()
