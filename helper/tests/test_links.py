#!/usr/bin/env python3
"""sbhelper peer links on localhost sockets with a fake clock.  /usr/bin/python3 -m unittest -v test_links"""

import importlib.util
import os
import random
import shutil
import socket
import struct
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SUT = os.environ.get("SBHELPER_UNDER_TEST") or os.path.join(REPO, "helper", "sbhelper.py")
_spec = importlib.util.spec_from_file_location("sbhelper", SUT)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

GAME_A, GAME_B = 0xA007FED9, 0x299ABC16


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def rows(links):
    """STATE as {name: (idx, where, game)} plus the flags."""
    body = links.state_body()
    out = {}
    for i in range(body[1]):
        r = body[2 + 20 * i:2 + 20 * (i + 1)]
        out[r[8:20].rstrip(b"\0").decode()] = (r[0], r[1], struct.unpack(">I", r[2:6])[0])
    return body[0], out


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.all = []

    def tearDown(self):
        for l in self.all:
            l.close()

    def make(self, name, game=GAME_A, host="127.0.0.1"):
        l = sb.Links(port=0, host=host, clock=self.clock, broadcast_ports=())
        l.set_local(name=name, game=game, title="T " + name, where=sb.W_SWITCHBOARD)
        self.all.append(l)
        return l

    def finding(self, l):
        """A find in progress, with no matchmaker thread."""
        l.gen += 1
        l.find = sb.Find("79", sb.ROLE_WAIT, l.gen)
        l.flags |= sb.F_FINDING

    def addr(self, l):
        return ("127.0.0.1", l.port)

    def pump(self, *links, rounds=6, skip=()):
        links = links or self.all
        for _ in range(rounds):
            time.sleep(0.01)
            for l in links:
                if l in skip:
                    try:
                        while l.udp.recvfrom(2048):
                            pass
                    except OSError:
                        pass
                else:
                    l.on_readable(l.udp)
                l.tick()

    def link(self, a, b):
        a.start_find(None, sb.ROLE_DIRECT, self.addr(b))
        b.start_find(None, sb.ROLE_DIRECT, self.addr(a))
        self.pump()

    def advance(self, secs, *links, skip=()):
        """Move the clock in 0.5 s steps, pumping, so keepalives flow as they would in real time."""
        end = self.clock.t + secs
        while self.clock.t < end:
            self.clock.t = min(end, self.clock.t + 0.5)
            self.pump(*links, rounds=1, skip=skip)


class Links(LinkTest):
    def test_link_shows_name_game_where(self):
        a, b = self.make("ALICE"), self.make("BOB", GAME_B)
        self.link(a, b)
        fa, ra = rows(a)
        fb, rb = rows(b)
        self.assertEqual(ra["BOB"][1:], (sb.W_SWITCHBOARD, GAME_B))
        self.assertEqual(rb["ALICE"][1:], (sb.W_SWITCHBOARD, GAME_A))
        self.assertEqual(fa & (sb.F_FINDING | sb.F_FIND_FOUND), sb.F_FIND_FOUND)
        self.assertEqual(a.title_for(GAME_B), "T BOB")

    def test_change_is_sent_at_once(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        a.set_local(name="ALICE2", game=GAME_B)
        self.pump(rounds=2)
        self.assertEqual(rows(b)[1]["ALICE2"][2], GAME_B)
        a.set_local(where=sb.W_AWAY)
        self.pump(rounds=2)
        self.assertEqual(rows(b)[1]["ALICE2"][1], sb.W_AWAY)

    def test_a_menu_with_no_disc_is_logged_as_a_menu(self):
        a, b = self.make("ALICE"), self.make("MENU", 0)
        with self.assertLogs("sbhelper", "INFO") as got:
            self.link(a, b)
        self.assertTrue(any("MENU in a menu 00000000 'T MENU'" in m for m in got.output), got.output)
        self.assertTrue(any("ALICE in the switchboard A007FED9" in m for m in got.output), got.output)
        self.assertEqual(rows(a)[1]["MENU"][1:], (sb.W_SWITCHBOARD, 0))

    def test_hello_ignored_unless_finding(self):
        a, b = self.make("ALICE"), self.make("BOB")
        a.start_find(None, sb.ROLE_DIRECT, self.addr(b))
        self.advance(sb.CANDIDATE_S + 1)
        self.assertEqual(rows(b)[1], {})
        flags, ra = rows(a)
        self.assertEqual(ra, {})
        self.assertEqual(flags & (sb.F_FINDING | sb.F_FIND_NONE), sb.F_FIND_NONE)

    def test_keepalive_holds_link_past_loss_time(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        self.advance(3 * sb.LOSS_S)
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_SWITCHBOARD)
        self.assertEqual(rows(b)[1]["ALICE"][1], sb.W_SWITCHBOARD)

    def test_loss_at_fifteen_seconds_then_back_without_a_new_link(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        idx = rows(a)[1]["BOB"][0]
        a.recent.clear()                                     # no relink HELLOs: its INFO alone must bring it back
        b.recent.clear()
        self.advance(sb.LOSS_S - 0.5, skip=(a,))           # a hears nothing from b
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_SWITCHBOARD)
        self.advance(1.0, skip=(a,))
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_LOST)
        self.advance(2.0)                                    # b's keepalives get through again
        self.assertEqual(rows(a)[1]["BOB"], (idx, sb.W_SWITCHBOARD, GAME_A))

    def test_lost_peer_forgotten(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        b.close()
        self.all.remove(b)
        self.advance(sb.LOSS_S + 1, a)
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_LOST)
        self.advance(sb.LOST_KEEP_S + 1, a)
        self.assertEqual(rows(a)[1], {})

    def test_hang_up_sends_bye(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        self.assertTrue(a.drop(rows(a)[1]["BOB"][0]))
        self.pump(rounds=2)
        self.assertEqual(rows(a)[1], {})
        self.assertEqual(rows(b)[1]["ALICE"][1], sb.W_GONE)
        self.advance(sb.GONE_KEEP_S + 1)
        self.assertEqual(rows(b)[1], {})
        self.assertFalse(a.drop(77))

    def test_shutdown_bye_keeps_the_peer_to_relink(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        a.shutdown()
        self.pump(b, rounds=2)
        self.assertEqual(rows(b)[1]["ALICE"][1], sb.W_LOST)

    def test_several_peers_and_no_second_link_to_a_known_one(self):
        a = self.make("ALICE")
        others = [self.make(n) for n in ("BOB", "CAROL", "DAVE")]
        for o in others:
            self.link(a, o)
        ra = rows(a)[1]
        self.assertEqual(sorted(ra), ["BOB", "CAROL", "DAVE"])
        self.assertEqual(len({r[0] for r in ra.values()}), 3)
        self.link(a, others[0])                              # find again: reaches BOB, already linked
        flags, ra2 = rows(a)
        self.assertEqual(ra2, ra)
        self.assertEqual(flags & sb.F_RESULTS, sb.F_FIND_KNOWN)
        self.assertEqual(len(a.peers), 3)

    def test_peer_cap(self):
        a = self.make("ALICE")
        for i in range(sb.MAX_PEERS):
            if i and i % sb.DH_IP_MAX == 0:
                self.advance(sb.DH_WINDOW_S)        # every helper here is on 127.0.0.1: DH_IP_MAX first contacts each
            self.link(a, self.make("P%d" % i))
        self.assertEqual(len(a.peers), sb.MAX_PEERS)
        extra = self.make("EXTRA")
        self.assertFalse(a.start_find(None, sb.ROLE_DIRECT, self.addr(extra)))
        extra.start_find(None, sb.ROLE_DIRECT, self.addr(a))
        self.pump()
        self.assertEqual((len(a.peers), a.state_body()[1]), (sb.MAX_PEERS, sb.OLD_STATE_ROWS))
        pages = [a.state_body(ver=sb.LOBBY_SATURN_VERSION, start=s) for s in range(0, sb.MAX_PEERS, sb.STATE_PAGE)]
        self.assertEqual({b[2 + 20 * b[1]] for b in pages}, {sb.MAX_PEERS})      # the trailer's total
        names = [b[2 + 20 * i + 8:2 + 20 * i + 20].rstrip(b"\0").decode() for b in pages for i in range(b[1])]
        self.assertEqual(sorted(names), sorted("P%d" % i for i in range(sb.MAX_PEERS)))
        self.assertNotIn("EXTRA", names)
        self.assertEqual(rows(extra)[1], {})

    def test_hello_from_a_known_peer_is_not_a_new_link(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        before = rows(a)[1]
        self.finding(a)                                      # e.g. reached again through the matchmaker
        a.cands.append(sb.Candidate(self.addr(b), self.clock()))
        b._hello(self.addr(a), b"\x01" * 8, first=True)
        self.pump(rounds=3)
        flags, after = rows(a)
        self.assertEqual((after, len(a.peers)), (before, 1))
        self.assertEqual(flags & sb.F_RESULTS, sb.F_FIND_KNOWN)

    def test_same_nat_link_by_broadcast(self):
        a, b = self.make("ALICE", host="0.0.0.0"), self.make("BOB", host="0.0.0.0")
        a.ext, b.ext = ("203.0.113.7", 40001), ("203.0.113.7", b.port)
        dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        dead.bind(("127.0.0.1", 0))                          # the public address that does not hairpin
        self.finding(a)
        self.finding(b)
        a._add_candidate(dead.getsockname(), lan_target=b.port)
        b._add_candidate(dead.getsockname(), lan_target=a.ext[1])
        self.pump(rounds=10)
        dead.close()
        self.assertIn("BOB", rows(a)[1])
        self.assertIn("ALICE", rows(b)[1])

    def test_broadcast_for_another_helper_ignored(self):
        a, b = self.make("ALICE"), self.make("BOB")
        b.ext = ("203.0.113.7", b.port)
        self.finding(a)
        self.finding(b)
        a.ext = ("203.0.113.7", 40001)
        b._add_candidate(("203.0.113.7", 40001), lan_target=40001)
        a.cands.append(sb.Candidate(self.addr(b), self.clock()))
        n = a.cands[0].n
        a._hello(self.addr(b), n, first=True, target=b.port + 1)
        time.sleep(0.02)
        b.on_readable(b.udp)
        self.assertEqual((rows(b)[1], a.hid in b.hs), ({}, False))
        a._hello(self.addr(b), n, first=True, target=b.port)
        self.pump(rounds=3)
        self.assertIn("ALICE", rows(b)[1])


def flags_of(links, name):
    """(i_ready, they_ready) from STATE for the named peer."""
    body = links.state_body()
    for i in range(body[1]):
        r = body[2 + 20 * i:2 + 20 * (i + 1)]
        if r[8:20].rstrip(b"\0").decode() == name:
            return r[6], r[7]
    return None


class Play(LinkTest):
    """READY, the match latch, START/GO and the DATA relay between two or three Links."""

    def idx(self, l, name):
        return rows(l)[1][name][0]

    def pair(self, game_b=GAME_A):
        a, b = self.make("ALICE"), self.make("BOB", game_b)
        self.link(a, b)
        return a, b

    def test_match_needs_both_sides(self):
        a, b = self.pair()
        self.assertEqual(a.ready(self.idx(a, "BOB"), GAME_A), 0)
        self.advance(2.0)
        self.assertIsNone(a.patch)
        self.assertIsNone(b.patch)
        self.assertEqual(flags_of(b, "ALICE"), (0, 1))
        self.assertEqual(flags_of(a, "BOB"), (1, 0))
        self.assertEqual(b.ready(self.idx(b, "ALICE"), GAME_A), 0)
        self.pump()
        self.assertTrue(a.patch and b.patch)
        self.advance(5.0)
        self.assertLess(a.stats["go_tx"] + b.stats["go_tx"], 8)    # agreed: no GO traffic after the match
        self.assertNotEqual(a.patch.master, b.patch.master)
        self.assertEqual((a.patch.seed, a.patch.pid, a.patch.game), (b.patch.seed, b.patch.pid, b.patch.game))
        self.assertEqual(a.patch.seed, max(a.go_sent[1] if a.go_sent else 0, a.patch.seed))
        sa, sb_ = a.start_body(), b.start_body()
        self.assertEqual((sa[0], struct.unpack(">I", sa[1:5])[0]), (self.idx(a, "BOB"), GAME_A))
        self.assertEqual(sa[5] + sb_[5], 1)
        self.assertEqual(sa[6:10], sb_[6:10])
        self.assertEqual((sa[10:22], sb_[10:22]), (b"BOB" + bytes(9), b"ALICE" + bytes(7)))

    def test_ready_for_another_game_refused(self):
        a, b = self.pair()
        self.assertEqual(a.ready(self.idx(a, "BOB"), GAME_B), sb.E_OTHER_GAME)
        self.assertEqual(a.ready(99, GAME_A), sb.E_NO_PEER)

    def test_mismatched_games_never_start(self):
        a, b = self.pair(GAME_B)
        a.ready(self.idx(a, "BOB"), GAME_A)
        b.ready(self.idx(b, "ALICE"), GAME_B)
        self.advance(3.0)
        self.assertIsNone(a.patch)
        self.assertIsNone(b.patch)
        self.assertEqual((a.stats["go_tx"], b.stats["go_tx"]), (0, 0))
        b.clear_ready("MY_GAME", forget=True)            # B swaps to A's disc: its ready is gone
        b.set_local(game=GAME_A)
        self.advance(3.0)
        self.assertIsNone(a.patch)
        self.assertEqual(flags_of(a, "BOB"), (1, 0))
        b.ready(self.idx(b, "ALICE"), GAME_A)
        self.pump()
        self.assertTrue(a.patch and b.patch)

    def test_unready_cancels(self):
        a, b = self.pair()
        a.ready(self.idx(a, "BOB"), GAME_A)
        self.pump()
        self.assertEqual(flags_of(b, "ALICE"), (0, 1))
        self.assertEqual(a.unready(), 0)
        self.pump()
        self.assertEqual(flags_of(b, "ALICE"), (0, 0))
        b.ready(self.idx(b, "ALICE"), GAME_A)
        self.advance(3.0)
        self.assertIsNone(a.patch)
        self.assertIsNone(b.patch)

    def test_go_naming_a_stale_epoch_is_refused(self):
        a, b = self.pair()
        sent = []
        real = b._send
        b._send = lambda t, body, addr: (sent.append(body) if t == sb.D_GO else None, real(t, body, addr))
        drop = [True]
        b._send = lambda t, body, p: (sent.append(body) if t == sb.D_GO else None,
                                      None if t == sb.D_GO and drop[0] else real(t, body, p))
        a.ready(self.idx(a, "BOB"), GAME_A)
        self.pump()
        b.ready(self.idx(b, "ALICE"), GAME_A)
        self.pump()                                      # B's GO never reaches A
        self.assertTrue(sent)
        old = sent[-1]
        self.assertIsNone(a.patch)
        a.unready()
        a.ready(self.idx(a, "BOB"), GAME_A)              # a new round on A
        a._on_go(a.peers[b.hid], old)
        self.assertIsNone(a.patch)
        drop[0] = False
        self.advance(1.5)
        self.assertTrue(a.patch and b.patch)
        self.assertEqual(a.patch.pid, b.patch.pid)

    def test_a_lost_commit_go_is_repeated_once_asked(self):
        a, b = self.pair()
        real = a._send
        a._send = lambda t, body, addr: None if t == sb.D_GO and body[-1] == 0 else real(t, body, addr)
        a.ready(self.idx(a, "BOB"), GAME_A)
        b.ready(self.idx(b, "ALICE"), GAME_A)
        self.advance(2.0)                                # only A's replies to B's repeated GO get through
        self.assertTrue(a.patch and b.patch)
        self.assertEqual(a.patch.pid, b.patch.pid)

    def test_ready_is_for_one_player_and_the_game_goes_to_one(self):
        a, b, c = self.make("ALICE"), self.make("BOB"), self.make("CAROL")
        self.link(a, b)
        self.link(a, c)
        a.ready(self.idx(a, "BOB"), GAME_A)
        a.ready(self.idx(a, "CAROL"), GAME_A)
        self.pump()
        self.assertEqual((flags_of(b, "ALICE"), flags_of(c, "ALICE")), ((0, 0), (0, 1)))
        a.ready(self.idx(a, "BOB"), GAME_A)
        c.ready(self.idx(c, "ALICE"), GAME_A)
        b.ready(self.idx(b, "ALICE"), GAME_A)
        self.advance(2.0)
        self.assertEqual(a.patch.hid, b.hid)
        self.assertTrue(b.patch)
        self.assertIsNone(c.patch)
        self.assertTrue(a.go(self.idx(a, "BOB"), GAME_A))
        self.pump()
        self.assertEqual(rows(c)[1]["ALICE"][1], sb.W_WITH_OTHER)
        self.assertEqual(rows(b)[1]["ALICE"][1], sb.W_WITH_ME)

    def started(self, drop_every=0):
        a, b = self.pair()
        got = {a: bytearray(), b: bytearray()}
        a.deliver = lambda d: (got[a].extend(d), True)[1]
        b.deliver = lambda d: (got[b].extend(d), True)[1]
        a.ready(self.idx(a, "BOB"), GAME_A)
        b.ready(self.idx(b, "ALICE"), GAME_A)
        self.pump()
        return a, b, got

    def test_relay_delivers_each_byte_once_in_order_through_loss(self):
        a, b, got = self.started()
        self.assertFalse(a.go(self.idx(a, "BOB"), GAME_B))
        self.assertTrue(a.go(self.idx(a, "BOB"), GAME_A))
        sent = bytes(random.Random(5).randrange(256) for _ in range(6000))
        a.relay_out(sent[:700])                          # before B's Saturn has said GO: held for it
        self.pump()
        self.assertEqual(got[b], b"")
        self.assertTrue(b.go(self.idx(b, "ALICE"), GAME_A))
        b.flush_early()
        self.assertEqual(bytes(got[b]), sent[:700])
        n, real = [0], a._send

        def lossy(t, body, addr):                       # both copies of every third datagram lost
            if t == sb.D_DATA:
                n[0] += 1
                if (n[0] - 1) // 2 % 3 == 2:
                    return
            real(t, body, addr)
        a._send = lossy
        for i in range(700, len(sent), 97):
            a.relay_out(sent[i:i + 97])
            self.pump(rounds=1)
        self.pump()
        self.assertEqual(bytes(got[b]), sent)
        self.assertEqual((a.patch.tx_bytes, b.patch.rx_bytes), (len(sent), len(sent)))
        b.relay_out(b"back")
        self.pump()
        self.assertEqual(bytes(got[a]), b"back")

    def test_data_from_another_peer_or_old_relay_dropped(self):
        a, b, got = self.started()
        c = self.make("CAROL")
        self.link(a, c)
        a.go(self.idx(a, "BOB"), GAME_A)
        b.go(self.idx(b, "ALICE"), GAME_A)
        pid = a.patch.pid
        c._send(sb.D_DATA, struct.pack(">I", pid) + struct.pack(">IH", 0, 3) + b"bad", c.peers[a.hid])
        self.pump()
        self.assertEqual(got[a], b"")
        b.end_patch("test")
        a.end_patch("test")
        b._send(sb.D_DATA, struct.pack(">I", pid) + struct.pack(">IH", 5, 4) + b"late", b.peers[a.hid])
        self.pump()
        self.assertEqual(got[a], b"")
        self.assertEqual(a.done[pid].late, 4)

    def playing(self):
        a, b, got = self.started()
        hung = {a: 0, b: 0}
        a.hangup = lambda: hung.__setitem__(a, hung[a] + 1)
        b.hangup = lambda: hung.__setitem__(b, hung[b] + 1)
        a.go(self.idx(a, "BOB"), GAME_A)
        b.go(self.idx(b, "ALICE"), GAME_A)
        self.pump()
        return a, b, got, hung

    def test_a_dropped_call_holds_the_relay_and_the_peer_drops_its_own(self):
        a, b, got, hung = self.playing()
        a.hold_patch("local call ended")                 # A's Saturn lost carrier: its game will redial
        self.pump()
        self.assertIsNotNone(a.patch.held_since)
        self.assertIsNotNone(b.patch.held_since)
        self.assertEqual((hung[a], hung[b]), (0, 1))     # B's call dropped for it, as one phone call would
        self.assertEqual(a.resume_patch(), GAME_A)       # each game's redial reaches its own helper
        self.assertEqual(b.resume_patch(), GAME_A)
        a.relay_out(b"after the redial")
        b.relay_out(b"me too")
        self.pump()
        self.assertEqual((bytes(got[b]), bytes(got[a])), (b"after the redial", b"me too"))
        a._send_hangup(a.patch)                          # a stale repeat of the same drop
        self.pump()
        self.assertEqual(hung[b], 1)
        a.hold_patch("local call ended")                 # a second drop is a new event
        self.pump()
        self.assertEqual(hung[b], 2)
        self.assertEqual(rows(b)[1]["ALICE"][1], sb.W_WITH_ME)

    def test_peer_lost_mid_game_drops_our_call_and_keeps_the_relay(self):
        a, b, got, hung = self.playing()
        self.advance(sb.LOSS_S + 1, skip=(a,))           # A hears nothing from B; B still hears A
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_LOST)
        self.assertIsNotNone(a.patch.held_since)
        self.assertEqual(hung[a], 1)
        self.assertEqual(hung[b], 1)                     # A's drop notice reached B
        a.resume_patch()
        b.resume_patch()
        self.advance(3.0)
        self.assertEqual((hung[a], hung[b]), (1, 1))     # the link coming back drops nobody again
        a.relay_out(b"rejoined")
        self.pump()
        self.assertEqual(bytes(got[b]), b"rejoined")

    def test_a_lost_drop_notice_is_repeated_when_the_peer_returns(self):
        a, b, got, hung = self.playing()
        real, lose = a._send, [True]
        a._send = lambda t, body, addr: None if lose[0] and t == sb.D_HANGUP else real(t, body, addr)
        self.advance(sb.LOSS_S + 1, skip=(a,))           # A hears nothing from B, and all three notices are lost
        self.assertEqual((hung[a], hung[b]), (1, 0))
        lose[0] = False
        self.advance(2.0)
        self.assertEqual(hung[b], 1)
        self.assertIsNotNone(b.patch.held_since)

    def test_held_relay_ends_if_the_game_never_calls_back(self):
        a, b, got, hung = self.playing()
        a.hold_patch("local call ended")
        self.advance(sb.HELD_S - 2)
        self.assertTrue(a.patch)
        self.advance(3.0)
        self.assertIsNone(a.patch)
        self.assertEqual(a.local["where"], sb.W_AWAY)
        a.relay_out(b"nobody")
        self.assertEqual(a.stats["relay_dropped"], 6)

    def test_held_relay_ends_when_the_peer_leaves_the_game(self):
        a, b, got, hung = self.playing()
        a.hold_patch("local call ended")
        self.pump()
        b.end_patch("re-attach")                         # B's player reset to the switchboard
        b.set_local(where=sb.W_SWITCHBOARD, partner=sb.NO_HID)
        self.pump()
        self.assertIsNone(a.patch)
        self.assertEqual(a.local["where"], sb.W_AWAY)

    def test_pending_start_dropped_when_ready_cleared(self):
        a, b, got = self.started()
        self.assertTrue(a.start_body())
        a.clear_ready("HELLO")
        self.assertIsNone(a.start_body())
        self.assertFalse(a.go(self.idx(a, "BOB"), GAME_A))


class Restart(LinkTest):
    """The helper id and recent peers survive a restart; links come back without a find."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.dir)

    def make_s(self, name, tag, port=0):
        l = sb.Links(port=port, host="127.0.0.1", clock=self.clock, broadcast_ports=(),
                     state_file=os.path.join(self.dir, tag + ".json"))
        l.set_local(name=name, game=GAME_A, title="T", where=sb.W_SWITCHBOARD)
        self.all.append(l)
        return l

    def test_id_persists(self):
        a = self.make_s("ALICE", "a")
        hid = a.hid
        a.close()
        self.all.remove(a)
        self.assertEqual(self.make_s("ALICE", "a").hid, hid)
        self.assertNotEqual(self.make_s("BOB", "b").hid, hid)

    def restart(self, l, name, tag, how="stop"):
        if how == "stop":
            l.shutdown()
        l.close()
        self.all.remove(l)
        return self.make_s(name, tag)

    def test_restart_relinks_without_a_find(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        self.advance(1.0)
        idx = rows(a)[1]["BOB"][0]
        b2 = self.restart(b, "BOB", "b")
        self.pump(a)
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_LOST)
        self.advance(3.0)
        self.assertEqual(rows(a)[1]["BOB"], (idx, sb.W_SWITCHBOARD, GAME_A))   # the same row: a new session, not a new peer
        self.assertEqual(rows(b2)[1]["ALICE"][1], sb.W_SWITCHBOARD)
        self.assertEqual((len(a.peers), b2.find, a.find), (1, None, None))

    def test_survivor_relinks_a_peer_it_already_forgot(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        b.close()                                        # killed: no BYE
        self.all.remove(b)
        self.advance(sb.LOSS_S + sb.LOST_KEEP_S + 2, a)
        self.assertEqual(rows(a)[1], {})
        b2 = self.make_s("BOB", "b")
        self.advance(sb.RELINK_SLOW_S + 1)
        self.assertIn("BOB", rows(a)[1])
        self.assertIn("ALICE", rows(b2)[1])

    def test_a_hang_up_is_final_even_if_its_bye_is_lost(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        a.drop(self.idx(a, "BOB"))
        self.pump(skip=(b,))                             # B never hears the BYE and keeps calling A
        self.advance(sb.LOSS_S + sb.RELINK_FAST_S * 3)
        self.assertEqual(rows(a)[1], {})
        self.assertEqual(rows(b)[1]["ALICE"][1], sb.W_LOST)

    def test_no_relink_after_a_hang_up_or_without_the_state(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        a.drop(self.idx(a, "BOB"))
        self.pump()
        b2 = self.restart(b, "BOB", "b")
        self.advance(5.0)
        self.assertEqual((rows(a)[1], rows(b2)[1]), ({}, {}))
        c, d = self.make_s("CAROL", "c"), self.make_s("DAVE", "d")
        self.link(c, d)
        port = d.port
        d.close()
        self.all.remove(d)
        os.remove(os.path.join(self.dir, "d.json"))
        d2 = self.make_s("DAVE", "d", port)              # same address, new identity: C's HELLOs are not for it
        self.advance(sb.LOSS_S + 1)
        self.assertEqual(rows(c)[1]["DAVE"][1], sb.W_LOST)
        self.assertEqual(rows(d2)[1], {})

    def test_a_new_identity_at_a_known_address_is_never_called_with_the_old_one(self):
        c, d = self.make_s("CAROL", "c"), self.make_s("DAVE", "d")
        self.link(c, d)
        port = d.port
        d.close()
        self.all.remove(d)
        os.remove(os.path.join(self.dir, "d.json"))
        self.advance(sb.LOSS_S + sb.LOST_KEEP_S + 2, c)  # C forgets the link, not the recent peer
        d2 = self.make_s("DAVE", "d", port)              # a fresh helper state at the same address
        self.link(c, d2)
        self.assertIn(d2.hid, c.peers)
        self.advance(sb.RELINK_SLOW_S * 3)
        self.assertEqual(d2.stats["refused"], 0)         # C's relinks to the old DAVE reached the new one
        self.assertNotIn(d.hid, c.recent)

    def idx(self, l, name):
        return rows(l)[1][name][0]


def as_v5(l):
    """Make l speak like a version 5 helper: INFO without the lobby fields, no mesh, no game lists."""
    def v5(body):
        off = 13
        off += 1 + body[off]
        off += 1 + body[off]
        off += 1 + 8 * body[off]
        return body[:off + 12]
    real_send, real_info, real_hello = l._send, l._on_info, l._hello

    def send(t, body, p):
        if t in (sb.D_DECLINE, sb.D_GAMES_Q, sb.D_GAMES):
            return
        real_send(t, v5(body) if t == sb.D_INFO else body, p)

    def hello(*a, **k):
        old, sb.VERSION = sb.VERSION, 5
        try:
            real_hello(*a, **k)
        finally:
            sb.VERSION = old
    l._send, l._hello = send, hello
    l._on_info = lambda p, body: real_info(p, v5(body))
    l._mesh = lambda now: None
    return l


class Intro(LinkTest):
    """Every two linked helpers are introduced by one they share (a mesh); links need a token issued at first
    contact or vouched for. A version 5 helper keeps the played-with rule."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.dir)

    def make_s(self, name, tag, game=GAME_A):
        l = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=(),
                     state_file=os.path.join(self.dir, tag + ".json"))
        l.set_local(name=name, game=game, title="T", where=sb.W_SWITCHBOARD)
        self.all.append(l)
        return l

    def names(self, l):
        return sorted(n for n, r in rows(l)[1].items() if r[1] not in (sb.W_LOST, sb.W_GONE))

    def play(self, a, b):
        """One game between a and b: both choose, both GO, the relay runs; then both back in the switchboard."""
        a.ready(rows(a)[1][b.local["name"]][0], a.local["game"])
        b.ready(rows(b)[1][a.local["name"]][0], b.local["game"])
        self.pump()
        self.assertTrue(a.patch and b.patch)
        a.go(a.patch.idx, a.patch.game)
        b.go(b.patch.idx, b.patch.game)
        self.advance(1.5)
        for l in (a, b):
            l.end_patch("re-attach")
            l.clear_ready("HELLO", forget=True)
            l.set_local(where=sb.W_SWITCHBOARD, partner=sb.NO_HID)
        self.advance(1.5)

    def test_every_member_is_introduced_to_every_other(self):
        a, b, l = self.make_s("ALICE", "a"), self.make_s("BOB", "b"), self.make_s("LINKED", "l")
        self.link(a, b)
        self.link(a, l)
        self.advance(3.0)
        self.assertEqual((self.names(b), self.names(l)), (["ALICE", "LINKED"], ["ALICE", "BOB"]))
        n = self.make_s("NEWCOMER", "n")
        self.link(b, n)                                          # the newcomer reached B; A and L never looked
        self.advance(3.0)
        everyone = {"ALICE", "BOB", "LINKED", "NEWCOMER"}
        for x in (a, b, l, n):
            self.assertEqual(set(self.names(x)), everyone - {x.local["name"]}, x.local["name"])
        self.assertEqual((a.find, l.find), (None, None))
        self.assertEqual(n.peers[a.hid].token, a.peers[n.hid].token)
        self.assertEqual(sum(x.stats["intro_tx"] for x in (a, b, l, n)), 2 * 3)  # 3 pairs, each side told once
        self.advance(sb.MESH_RETRY_S + 2)
        self.assertEqual(sum(x.stats["intro_tx"] for x in (a, b, l, n)), 2 * 3)

    def test_the_hub_leaving_changes_nothing_for_the_rest(self):
        a = self.make_s("HUB", "a")
        rest = [self.make_s("P%d" % i, "p%d" % i) for i in range(5)]
        for x in rest:
            self.link(a, x)
        self.advance(3.0)
        self.assertTrue(a.drop(0xFF))                            # the hub hangs up on everyone
        self.advance(sb.LOSS_S + 2)
        for x in rest:
            self.assertEqual(set(self.names(x)), {y.local["name"] for y in rest} - {x.local["name"]})

    def test_a_version_5_helper_is_introduced_only_by_the_played_with_rule(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        old = as_v5(self.make_s("OLD", "o"))
        self.link(a, b)
        self.link(a, old)
        self.advance(3.0)
        self.assertEqual((self.names(b), self.names(old)), (["ALICE"], ["ALICE"]))
        self.assertIsNone(a.peers[old.hid].members)
        self.play(a, old)
        n = self.make_s("NEWCOMER", "n")
        old.start_find(None, sb.ROLE_DIRECT, self.addr(n))      # the old helper's find reaches a newcomer
        n.start_find(None, sb.ROLE_DIRECT, self.addr(old))
        self.advance(3.0)
        self.assertIn("ALICE", self.names(n))                    # it passes on the player it played with

    def test_a_start_that_never_ran_is_not_played(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        a.ready(rows(a)[1]["BOB"][0], GAME_A)
        b.ready(rows(b)[1]["ALICE"][0], GAME_A)
        self.pump()
        a.go(a.patch.idx, a.patch.game)                          # B's Saturn never says GO
        self.advance(2.0)
        self.assertEqual((a.peers[b.hid].played, b.peers[a.hid].played), (False, False))
        b.go(b.patch.idx, b.patch.game)
        self.advance(1.0)
        self.assertEqual((a.peers[b.hid].played, b.peers[a.hid].played), (True, True))

    def test_played_with_survives_a_restart(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        self.play(a, b)
        a.shutdown()
        a.close()
        self.all.remove(a)
        a = self.make_s("ALICE", "a")
        self.advance(3.0)
        self.assertTrue(a.peers[b.hid].played)

    def test_an_impostor_with_a_played_peers_id_gets_no_played_mark(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        self.play(a, b)
        b.close()                                                # B gone and forgotten; A still holds its token
        self.all.remove(b)
        self.advance(sb.LOSS_S + sb.LOST_KEEP_S + 2)
        imp = self.make_s("BOB", "imp")
        imp.hid = b.hid                                          # knows B's id (it was in INFO), not B's token
        self.link(a, imp)
        self.assertIn(b.hid, a.peers)
        self.assertFalse(a.peers[b.hid].played)

    def test_introduced_link_relinks_after_a_restart_and_hangs_up(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        self.link(a, b)
        n = self.make_s("NEWCOMER", "n")
        self.link(a, n)
        self.advance(3.0)
        self.assertEqual(self.names(n), ["ALICE", "BOB"])
        n.close()                                                # killed: B sees it lost, then it comes back
        self.all.remove(n)
        self.advance(sb.LOSS_S + 1, a, b)
        self.assertEqual(rows(b)[1]["NEWCOMER"][1], sb.W_LOST)
        n = self.make_s("NEWCOMER", "n")
        self.advance(sb.RELINK_FAST_S * 2)
        self.assertEqual(self.names(n), ["ALICE", "BOB"])
        self.assertEqual(rows(b)[1]["NEWCOMER"][1], sb.W_SWITCHBOARD)
        self.assertTrue(b.drop(rows(b)[1]["NEWCOMER"][0]))
        self.pump()
        self.assertEqual(rows(n)[1]["BOB"][1], sb.W_GONE)
        self.advance(sb.RELINK_SLOW_S + 1)
        self.assertNotIn("NEWCOMER", rows(b)[1])

    def test_a_hung_up_peer_is_refused_even_if_introduced(self):
        a, b, n = self.make_s("ALICE", "a"), self.make_s("BOB", "b"), self.make_s("NEWCOMER", "n")
        self.link(a, b)
        self.link(a, n)
        self.advance(4.0)
        self.assertEqual(self.names(b), ["ALICE", "NEWCOMER"])
        self.assertTrue(b.drop(rows(b)[1]["NEWCOMER"][0]))
        self.advance(1.0)
        token = os.urandom(sb.TOKEN_LEN)                         # an introducer that ignores B's list
        a._send_intro(a.peers[b.hid], a.peers[n.hid], token)
        a._send_intro(a.peers[n.hid], a.peers[b.hid], token)
        self.advance(4.0)
        self.assertNotIn("NEWCOMER", rows(b)[1])
        self.assertGreater(b.stats["refused"], 0)

    def test_introductions_only_over_a_link_from_a_lobby_helper_or_one_played_with(self):
        a, x = self.make_s("ALICE", "a"), self.make_s("X", "x")
        old = as_v5(self.make_s("OLD", "o"))
        self.link(a, old)
        self.link(a, x)
        self.advance(sb.INTRO_WINDOW_S + 1)                     # past the window after our own find reached it
        token = os.urandom(sb.TOKEN_LEN)
        sb.Links._send_intro(old, old.peers[a.hid], old.peers[a.hid], token)    # never played with A: ignored
        self.pump()
        self.assertEqual(a.stats["intro_rx"], 0)
        x._send_intro(x.peers[a.hid], x.peers[a.hid], os.urandom(sb.TOKEN_LEN))  # a lobby helper: accepted
        self.pump()
        self.assertEqual(a.stats["intro_rx"], 1)


class Security(LinkTest):
    """Forged and replayed HELLOs and datagrams change nothing."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.evil = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.evil.bind(("127.0.0.1", 0))
        self.evil.setblocking(False)

    def tearDown(self):
        super().tearDown()
        self.evil.close()
        shutil.rmtree(self.dir)

    def make_s(self, name, tag, port=0):
        l = sb.Links(port=port, host="127.0.0.1", clock=self.clock, broadcast_ports=(),
                     state_file=os.path.join(self.dir, tag + ".json"))
        l.set_local(name=name, game=GAME_A, title="T", where=sb.W_SWITCHBOARD)
        self.all.append(l)
        return l

    def answers(self):
        n = 0
        try:
            while self.evil.recvfrom(4096):
                n += 1
        except OSError:
            pass
        return n

    def hello(self, hid, flags=0, n=b"\x07" * 8, echo=sb.NO_NONCE, extra=b"", mac=None):
        head = struct.pack(">BBHH", sb.VERSION, flags, 0, 0) + n + echo + extra
        return sb.DGRAM + bytes([sb.D_HELLO]) + hid + head + (mac if mac is not None else os.urandom(sb.HELLO_MAC))

    def test_forged_hellos_are_ignored(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        pub = pow(2, 12345, sb.DH_P).to_bytes(sb.DH_LEN, "big")
        forged = [self.hello(os.urandom(8)),                                  # a stranger, no token
                  self.hello(b.hid),                                          # BOB's id, not BOB's token
                  self.hello(os.urandom(8), sb.HELLO_FIRST, extra=pub, mac=bytes(sb.HELLO_MAC))]   # not finding
        for d in forged:
            self.evil.sendto(d, self.addr(a))
        self.finding(a)                                                       # finding, but not reaching us
        a.cands.append(sb.Candidate(self.addr(b), self.clock()))
        self.evil.sendto(forged[2], self.addr(a))
        self.pump(a)
        self.assertEqual((sorted(rows(a)[1]), self.answers()), (["BOB"], 0))
        self.assertEqual(a.peers[b.hid].addr, self.addr(b))
        self.assertEqual(a.stats["refused"], 4)

    def test_replayed_handshake_is_rejected(self):
        a, b = self.make_s("ALICE", "a"), self.make_s("BOB", "b")
        heard = []
        real = b._sendto
        b._sendto = lambda data, addr: (heard.append(data) if addr == self.addr(a) else None, real(data, addr))
        self.link(a, b)
        self.advance(2.0)
        b._sendto = real
        port = b.port
        b.close()                                                             # B's helper dies; A keeps its token
        self.all.remove(b)
        self.advance(sb.LOSS_S + 1, a)
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_LOST)
        for src in (self.evil, None):
            if src is None:                                                   # the same address B used
                src = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                src.bind(("127.0.0.1", port))
            for d in heard:
                src.sendto(d, self.addr(a))
            self.pump(a)
            if src is not self.evil:
                src.close()
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_LOST)
        self.assertEqual(a.peers[b.hid].addr, ("127.0.0.1", port))
        b2 = self.make_s("BOB", "b")                                          # B comes back: a new session
        self.advance(sb.RELINK_FAST_S * 2)
        self.assertEqual((rows(a)[1]["BOB"][1], a.peers[b.hid].addr), (sb.W_SWITCHBOARD, self.addr(b2)))
        for d in heard:                                                       # the old session's HELLOs again
            self.evil.sendto(d, self.addr(a))
        self.pump(a)
        self.assertEqual(a.peers[b.hid].addr, self.addr(b2))
        b2.set_local(name="BOB2")
        self.pump()
        self.assertIn("BOB2", rows(a)[1])

    def test_replayed_and_forged_datagrams_on_a_live_link(self):
        a, b = self.make("ALICE"), self.make("BOB")
        heard = []
        self.link(a, b)
        real = b._sendto
        b._sendto = lambda data, addr: (heard.append(data), real(data, addr))
        b.set_local(name="BOBBY")
        b.drop(rows(b)[1]["ALICE"][0])                                         # INFO, then BYE x3
        self.pump(skip=(a,))                                                  # A never hears them
        b._sendto = real
        self.assertEqual(rows(a)[1]["BOB"][1], sb.W_SWITCHBOARD)
        bye = [d for d in heard if d[4] == sb.D_BYE]
        forged = bytearray(bye[0])
        forged[-1] ^= 1                                                       # a BYE with a bad tag
        self.evil.sendto(bytes(forged), self.addr(a))
        self.pump(a, rounds=2)
        self.assertEqual((rows(a)[1]["BOB"][1], a.stats["bad_tag"]), (sb.W_SWITCHBOARD, 1))
        info = [d for d in heard if d[4] == sb.D_INFO][0]
        self.evil.sendto(info, self.addr(a))
        self.pump(a, rounds=2)
        self.assertIn("BOBBY", rows(a)[1])                                    # the genuine copy, once
        self.assertEqual(a.peers[b.hid].addr, self.evil.getsockname())
        self.evil.sendto(info, self.addr(a))
        self.evil.sendto(bye[0], self.addr(a))
        self.pump(a, rounds=2)
        self.assertEqual(rows(a)[1]["BOBBY"][1], sb.W_GONE)
        self.assertEqual(a.stats["replayed"], 1)


class FirstContactGuard(Security):
    """Strikes, the Diffie-Hellman cap and fuzzing: only packets from addresses without a link are ever judged."""

    EVIL2 = ("203.0.113.9", 40000)

    def first(self, hid=None, pub=None, n=None):
        pub = pub if pub is not None else pow(2, random.getrandbits(64) | 2, sb.DH_P).to_bytes(sb.DH_LEN, "big")
        return self.hello(hid or os.urandom(8), sb.HELLO_FIRST, n=n or os.urandom(8), extra=pub,
                          mac=bytes(sb.HELLO_MAC))

    def dh_counter(self, l):
        calls = []
        real = l._pair_key
        l._pair_key = lambda pub, hid: (calls.append(pub), real(pub, hid))[1]
        return calls

    def test_strikes_ignore_an_address_then_forgive_it(self):
        a = self.make("ALICE")
        for _ in range(sb.STRIKES_MAX):                                       # forged HELLOs: no token, a bad MAC
            a._datagram(self.hello(os.urandom(8)), self.EVIL2)
        refused = a.stats["refused"]
        self.assertEqual(refused, sb.STRIKES_MAX)
        a._datagram(self.hello(os.urandom(8)), self.EVIL2)                    # now ignored outright
        a._datagram(sb.DGRAM + bytes(3), self.EVIL2)
        self.assertEqual((a.stats["refused"], a.stats["blocked"]), (refused, 2))
        self.clock.t += sb.STRIKE_BLOCK_S + 1                                 # not for ever
        a._datagram(self.hello(os.urandom(8)), self.EVIL2)
        self.assertEqual(a.stats["refused"], refused + 1)

    def test_malformed_packets_are_strikes(self):
        a = self.make("ALICE")
        bad = [sb.DGRAM + bytes(4),                                           # too short for a header
               sb.DGRAM + bytes([sb.D_HELLO]) + os.urandom(8) + bytes(5),     # a HELLO too short to parse
               self.hello(os.urandom(8), n=sb.NO_NONCE),                      # a HELLO with no nonce
               self.hello(os.urandom(8), extra=b"x"),                         # a HELLO of the wrong length
               self.hello(os.urandom(8))]                                     # no token: an HMAC failure
        for d in bad:
            a._datagram(d, self.EVIL2)
        self.assertTrue(a._blocked(self.EVIL2, self.clock()))

    def test_a_late_or_lan_hello_is_not_a_strike(self):
        """First contact from a helper our find is not reaching (a late answer, a LAN neighbour) is refused, never
        held against its address; nor is a LAN broadcast meant for another helper."""
        a = self.make("ALICE")
        for _ in range(sb.STRIKES_MAX * 4):
            a._datagram(self.first(), self.EVIL2)
        self.assertFalse(a._blocked(self.EVIL2, self.clock()))
        self.assertEqual(a.stats["blocked"], 0)

    def test_an_established_link_cannot_be_blocked(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        p = a.peers[b.hid]
        for _ in range(sb.STRIKES_MAX * 4):                                   # forged as BOB, from BOB's address
            d = bytearray(sb.DGRAM + bytes([sb.D_INFO]) + b.hid + os.urandom(4 + 20 + sb.TAG_LEN))
            a._datagram(bytes(d), p.addr)
            a._datagram(self.hello(b.hid), p.addr)
            a._datagram(sb.DGRAM + bytes(2), p.addr)
        self.assertFalse(a._blocked(p.addr, self.clock()))
        b.set_local(name="BOB2")
        self.pump(rounds=2)
        self.assertIn("BOB2", rows(a)[1])

    def test_a_blocked_address_still_carries_an_established_peer(self):
        """The per-packet path of a link never looks at the strikes: BOB's genuine datagrams from an address
        that is blocked still land (it moved there)."""
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        evil = self.evil.getsockname()
        for _ in range(sb.STRIKES_MAX):
            a._datagram(self.hello(os.urandom(8)), evil)
        self.assertTrue(a._blocked(evil, self.clock()))
        heard = []
        real = b._sendto
        b._sendto = lambda data, addr: (heard.append(data), real(data, addr))
        b.set_local(name="BOBBY")
        b._sendto = real
        a._datagram([d for d in heard if d[4] == sb.D_INFO][-1], evil)
        self.assertIn("BOBBY", rows(a)[1])
        self.assertEqual(a.peers[b.hid].addr, evil)

    def test_a_find_reaches_an_address_once_blocked(self):
        a, c = self.make("ALICE"), self.make("CAROL")
        for _ in range(sb.STRIKES_MAX):
            a._datagram(self.hello(os.urandom(8)), self.addr(c))
        self.assertTrue(a._blocked(self.addr(c), self.clock()))
        self.link(a, c)
        self.assertIn("CAROL", rows(a)[1])

    def lan_first(self, hid=None):
        pub = pow(2, random.getrandbits(64) | 2, sb.DH_P).to_bytes(sb.DH_LEN, "big")
        return self.hello(hid or os.urandom(8), sb.HELLO_FIRST | sb.HELLO_LAN, n=os.urandom(8), extra=pub,
                          mac=bytes(sb.HELLO_MAC))

    def in_lobby(self, l):
        l.in_lobby = True
        l._sendto = lambda data, addr: None         # its HELLOs to LAN addresses go nowhere
        return l

    def test_strikes_count_per_ip_whatever_the_port(self):
        a = self.make("ALICE")
        ip = self.EVIL2[0]
        for i in range(sb.STRIKES_MAX):                                       # a new source port each time
            a._datagram(self.hello(os.urandom(8)), (ip, 40000 + i))
        self.assertTrue(a._blocked((ip, 50000), self.clock()))
        refused = a.stats["refused"]
        a._datagram(self.hello(os.urandom(8)), (ip, 50000))
        self.assertEqual((a.stats["refused"], a.stats["blocked"]), (refused, 1))

    def test_a_linked_peer_keeps_its_ip_blocked_for_others(self):
        """A linked peer on a blocked IP is exempt, and its own bad packets do not lift the block for a neighbour
        on that IP (another port)."""
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        p = a.peers[b.hid]
        for _ in range(sb.STRIKES_MAX):
            a._datagram(self.hello(os.urandom(8)), self.evil.getsockname())
        a._datagram(self.hello(os.urandom(8)), p.addr)                       # from the peer: judged, not ignored
        self.assertEqual(a.stats["blocked"], 0)
        a._datagram(self.hello(os.urandom(8)), (p.addr[0], 1))                # a neighbour on the same IP
        self.assertEqual(a.stats["blocked"], 1)

    def test_a_neighbour_on_a_blocked_ip_waits_for_the_block(self):
        a = self.in_lobby(self.make("ALICE"))
        for _ in range(sb.STRIKES_MAX):
            a._datagram(self.hello(os.urandom(8)), ("10.0.0.5", 30000))
        a._datagram(self.lan_first(), ("10.0.0.5", 20012))                    # a LAN helper on that IP
        self.assertEqual([c for c in a.cands if c.lobby], [])
        self.clock.t += sb.STRIKE_BLOCK_S + 1
        a._datagram(self.lan_first(), ("10.0.0.5", 20012))
        self.assertEqual([c.addr for c in a.cands if c.lobby], [("10.0.0.5", 20012)])

    def test_lan_candidates_are_capped_per_ip(self):
        """A full host of helpers (one per LAN port) all become candidates; more ports from that IP in
        LAN_CAND_WINDOW_S do not, and are not strikes."""
        a = self.in_lobby(self.make("ALICE"))
        ip = "192.168.1.20"
        for i in range(len(sb.LAN_PORTS) * 3):
            a._datagram(self.lan_first(), (ip, 20011 + i))
        self.assertEqual(sb.LAN_CAND_IP_MAX, len(sb.LAN_PORTS))
        self.assertEqual(sorted(c.addr[1] for c in a.cands if c.lobby), list(sb.LAN_PORTS))
        self.assertEqual(a.stats["lan_capped"], len(sb.LAN_PORTS) * 2)
        self.assertFalse(a._blocked((ip, 20011), self.clock()))
        a._datagram(self.lan_first(), ("192.168.1.21", 20011))               # another IP still gets through
        self.assertEqual(len([c for c in a.cands if c.lobby]), len(sb.LAN_PORTS) + 1)
        self.clock.t += sb.LAN_CAND_WINDOW_S + 0.1
        a._datagram(self.lan_first(), (ip, 30000))
        self.assertIn((ip, 30000), [c.addr for c in a.cands if c.lobby])

    def test_lan_candidates_are_capped_overall(self):
        a = self.in_lobby(self.make("ALICE"))
        for i in range(sb.LAN_CAND_MAX * 2):
            a._datagram(self.lan_first(), ("10.1.%d.%d" % (i // 200, i % 200 + 1), 20011))
        self.assertEqual(len([c for c in a.cands if c.lobby]), sb.LAN_CAND_MAX)
        self.assertEqual(a.stats["lan_capped"], sb.LAN_CAND_MAX)

    def test_strike_table_is_bounded(self):
        a = self.make("ALICE")
        for i in range(sb.STRIKE_ADDRS_MAX + 50):
            a._datagram(sb.DGRAM + bytes(4), ("198.51.%d.%d" % (i >> 8 & 255, i & 255), 1000 + i))
        self.assertLessEqual(len(a.strikes), sb.STRIKE_ADDRS_MAX)

    @staticmethod
    def junk_ip(i):
        return ("10.%d.%d.%d" % (i >> 16 & 255, i >> 8 & 255, i & 255), 1000)

    def test_a_flood_of_new_ips_does_not_lift_a_block(self):
        """Junk from more IPs than the strike table holds: the blocked IP stays blocked."""
        a = self.make("ALICE")
        for _ in range(sb.STRIKES_MAX):
            a._datagram(self.hello(os.urandom(8)), self.EVIL2)
        self.assertTrue(a._blocked(self.EVIL2, self.clock()))
        for i in range(sb.STRIKE_ADDRS_MAX + 100):
            a._datagram(sb.DGRAM + bytes(4), self.junk_ip(i))
        self.assertLessEqual(len(a.strikes), sb.STRIKE_ADDRS_MAX)
        self.assertTrue(a._blocked(self.EVIL2, self.clock()))

    def test_strike_table_trims_to_three_quarters_once(self):
        """Full, a new IP trims the table once to three quarters: the next quarter of new IPs costs no scan."""
        a = self.make("ALICE")
        full, keep = sb.STRIKE_ADDRS_MAX, sb.STRIKE_ADDRS_MAX - sb.STRIKE_ADDRS_MAX // 4
        for i in range(full):
            a._datagram(sb.DGRAM + bytes(4), self.junk_ip(i))
        self.assertEqual(len(a.strikes), full)
        a._datagram(sb.DGRAM + bytes(4), self.junk_ip(full))
        self.assertEqual(len(a.strikes), keep + 1)
        sizes = []
        for i in range(full + 1, full + full // 4):
            a._datagram(sb.DGRAM + bytes(4), self.junk_ip(i))
            sizes.append(len(a.strikes))
        self.assertEqual(sizes, list(range(keep + 2, full + 1)))           # one more each: no trim in between

    def test_strike_table_trim_drops_expired_entries_first(self):
        a = self.make("ALICE")
        old = sb.STRIKE_ADDRS_MAX // 4
        for i in range(old):
            a._datagram(sb.DGRAM + bytes(4), self.junk_ip(i))
        self.clock.t += sb.STRIKE_WINDOW_S + 1
        for i in range(old, sb.STRIKE_ADDRS_MAX + 1):
            a._datagram(sb.DGRAM + bytes(4), self.junk_ip(i))
        self.assertEqual(set(a.strikes), {self.junk_ip(i)[0] for i in range(old, sb.STRIKE_ADDRS_MAX + 1)})

    def lan_target_first(self, pub, echo=sb.NO_NONCE, ext_port=40001):
        head = struct.pack(">BBHH", sb.VERSION, sb.HELLO_FIRST, 0, ext_port) + os.urandom(8) + echo + pub
        return sb.DGRAM + bytes([sb.D_HELLO]) + os.urandom(8) + head + bytes(sb.HELLO_MAC)

    def test_a_bad_key_by_lan_target_is_a_strike(self):
        """The one way a bad first-contact key is struck: a LAN address answering for our find's candidate by its
        external port (the candidate's own address is known, never struck)."""
        a = self.make("ALICE")
        self.finding(a)
        a.cands.append(sb.Candidate(("203.0.113.7", 40001), self.clock(), lan_target=40001))
        for _ in range(sb.STRIKES_MAX):
            a._datagram(self.lan_target_first((1).to_bytes(sb.DH_LEN, "big")), ("192.168.1.30", 20011))
        self.assertTrue(a._blocked(("192.168.1.30", 1), self.clock()))

    def test_a_mismatched_reply_by_lan_target_is_a_strike(self):
        a = self.make("ALICE")
        self.finding(a)
        a.cands.append(sb.Candidate(("203.0.113.7", 40001), self.clock(), lan_target=40001))
        pub = pow(2, 99991, sb.DH_P).to_bytes(sb.DH_LEN, "big")
        for _ in range(sb.STRIKES_MAX):
            a._datagram(self.lan_target_first(pub, echo=os.urandom(8)), ("192.168.1.30", 20011))
        self.assertTrue(a._blocked(("192.168.1.30", 1), self.clock()))

    def logged(self, fn):
        """The sbhelper log lines fn() writes (a marker line keeps assertLogs from failing on none)."""
        with self.assertLogs("sbhelper", "INFO") as got:
            fn()
            sb.log.info("-- marker --")
        return [r.getMessage() for r in got.records][:-1]

    def test_refusals_from_one_ip_on_rotating_ports_log_one_line(self):
        a = self.make("ALICE")

        def flood():
            for i in range(500):
                a._datagram(self.first(), (self.EVIL2[0], 1000 + i))
        lines = self.logged(flood)
        self.assertEqual(len(lines), 1)
        self.assertIn(" ignored: ", lines[0])
        self.assertEqual(a.stats["refused"], 500)
        self.assertEqual(len(a.refused), 1)

    def test_refusals_from_many_ips_are_capped_per_window(self):
        """Rotating source IPs: at most REFUSED_LINES_MAX lines per REFUSED_LOG_S, then one line saying how many
        more were not logged, before the next one."""
        a = self.make("ALICE")

        def flood():
            for i in range(500):
                a._datagram(self.first(), ("10.9.%d.%d" % (i >> 8, i & 255), 1000))
        lines = self.logged(flood)
        self.assertEqual(len(lines), sb.REFUSED_LINES_MAX)
        self.assertLessEqual(len(a.refused), sb.REFUSED_LINES_MAX)
        self.clock.t += sb.REFUSED_LOG_S
        lines = self.logged(lambda: a._datagram(self.first(), ("10.9.200.1", 1000)))
        self.assertEqual(len(lines), 2)
        self.assertIn("%d more " % (500 - sb.REFUSED_LINES_MAX), lines[0])
        self.assertIn(" ignored: ", lines[1])

    def test_suppressed_refusals_are_counted_when_the_window_ends(self):
        a = self.make("ALICE")
        for i in range(sb.REFUSED_LINES_MAX + 7):
            a._datagram(self.first(), ("10.9.0.%d" % (i + 1), 1000))
        self.clock.t += sb.REFUSED_LOG_S
        self.assertEqual(len([m for m in self.logged(a.tick) if "7 more " in m]), 1)
        self.assertEqual([m for m in self.logged(a.tick) if " more " in m], [])      # said once

    def test_a_held_refusal_is_not_counted_as_suppressed(self):
        a = self.make("ALICE")
        for _ in range(sb.REFUSED_LINES_MAX * 3):
            a._datagram(self.first(), self.EVIL2)
        self.clock.t += sb.REFUSED_LOG_S
        lines = self.logged(lambda: a._datagram(self.first(), ("10.9.0.1", 1000)))
        self.assertEqual([m for m in lines if " more " in m], [])

    def test_refused_log_table_is_bounded(self):
        """_log_once's table (refusal and introduction lines) never grows past REFUSED_LOG_MAX keys."""
        a = self.make("ALICE")
        for i in range(sb.REFUSED_LOG_MAX + 50):
            a._log_once(("why", "10.8.%d.%d" % (i >> 8, i & 255)), self.clock(), sb.REFUSED_LOG_S)
        self.assertLessEqual(len(a.refused), sb.REFUSED_LOG_MAX)

    def test_refused_log_table_drops_expired_lines_first(self):
        """Full: the lines whose hold has run out go first (an introduction's 300 s one, older, stays)."""
        a = self.make("ALICE")
        intro = ("intro of CAROL", ("198.51.100.7", 20011))
        self.assertTrue(a._log_once(intro, self.clock(), 300.0))
        for i in range(sb.REFUSED_LOG_MAX - 1):
            a._log_once(("why", "10.8.%d.%d" % (i >> 8, i & 255)), self.clock(), sb.REFUSED_LOG_S)
        self.assertEqual(len(a.refused), sb.REFUSED_LOG_MAX)
        self.clock.t += 11.0
        new = ("bad first-contact key", "203.0.113.10")
        self.assertTrue(a._log_once(new, self.clock(), sb.REFUSED_LOG_S))
        self.assertEqual(set(a.refused), {intro, new})
        self.assertFalse(a._log_once(intro, self.clock(), 300.0))          # still held

    def test_refused_log_table_drops_the_least_recently_logged(self):
        """Full and none expired: the least recently logged go, and a line just logged stays held."""
        a = self.make("ALICE")
        for i in range(sb.REFUSED_LOG_MAX):
            a._log_once(("why", "10.8.%d.%d" % (i >> 8, i & 255)), self.clock(), sb.REFUSED_LOG_S)
            self.clock.t += 0.001
        new = ("bad first-contact key", "203.0.113.10")
        self.assertTrue(a._log_once(new, self.clock(), sb.REFUSED_LOG_S))
        self.assertLessEqual(len(a.refused), sb.REFUSED_LOG_MAX)
        self.assertNotIn(("why", "10.8.0.0"), a.refused)
        last = sb.REFUSED_LOG_MAX - 1
        self.assertIn(("why", "10.8.%d.%d" % (last >> 8, last & 255)), a.refused)
        self.assertFalse(a._log_once(new, self.clock(), sb.REFUSED_LOG_S))

    def test_dh_starts_are_capped_per_address(self):
        a = self.make("ALICE")
        self.finding(a)
        a.cands.append(sb.Candidate(self.EVIL2, self.clock()))
        calls = self.dh_counter(a)
        for _ in range(sb.DH_IP_MAX * 5):                                   # a new key each time: a flood
            a._datagram(self.first(), self.EVIL2)
        self.assertEqual(len(calls), sb.DH_IP_MAX)
        self.clock.t += sb.DH_WINDOW_S + 0.1
        a._datagram(self.first(), self.EVIL2)
        self.assertEqual(len(calls), sb.DH_IP_MAX + 1)

    def test_dh_starts_are_capped_per_ip_whatever_the_port(self):
        """One IP rotating its source port gets DH_IP_MAX key agreements (a host of helpers, one per LAN port), not
        all DH_GLOBAL_MAX; the rest are refused and counted, and another IP still gets through."""
        self.assertEqual(sb.DH_IP_MAX, len(sb.LAN_PORTS))
        a = self.make("ALICE")
        self.finding(a)
        calls = self.dh_counter(a)
        ip = self.EVIL2[0]
        for i in range(sb.DH_IP_MAX * 3):
            addr = (ip, 40000 + i)
            a.cands.append(sb.Candidate(addr, self.clock()))
            a._datagram(self.first(), addr)
        self.assertEqual(len(calls), sb.DH_IP_MAX)
        self.assertEqual(a.stats["dh_capped"], sb.DH_IP_MAX * 2)
        other = ("203.0.113.10", 40000)
        a.cands.append(sb.Candidate(other, self.clock()))
        a._datagram(self.first(), other)
        self.assertEqual(len(calls), sb.DH_IP_MAX + 1)

    def test_a_repeated_first_contact_costs_one_key(self):
        """A real candidate says the same first-contact HELLO every HELLO_S: one Diffie-Hellman, never capped."""
        a = self.make("ALICE")
        self.finding(a)
        a.cands.append(sb.Candidate(self.EVIL2, self.clock()))
        calls = self.dh_counter(a)
        hid, pub = os.urandom(8), pow(2, 99991, sb.DH_P).to_bytes(sb.DH_LEN, "big")
        for _ in range(sb.DH_IP_MAX * 5):
            a._datagram(self.first(hid=hid, pub=pub), self.EVIL2)
        self.assertEqual(len(calls), 1)

    def test_dh_starts_are_capped_overall(self):
        a = self.make("ALICE")
        self.finding(a)
        calls = self.dh_counter(a)
        for i in range(sb.DH_GLOBAL_MAX * 3):
            addr = ("203.0.113.%d" % (i + 1), 40000)
            a.cands.append(sb.Candidate(addr, self.clock()))
            a._datagram(self.first(), addr)
        self.assertEqual(len(calls), sb.DH_GLOBAL_MAX)

    def test_a_bad_datagram_does_not_stop_the_loop(self):
        a = self.make("ALICE")
        seen = []

        def boom(data, addr):
            seen.append(data)
            if len(seen) == 1:
                raise ValueError("a parser bug")
        a._datagram = boom
        self.evil.sendto(b"first", self.addr(a))
        self.evil.sendto(b"second", self.addr(a))
        time.sleep(0.05)
        with self.assertLogs("sbhelper", "ERROR"):
            a.on_readable(a.udp)
        self.assertEqual(seen, [b"first", b"second"])

    def test_a_datagram_that_raises_is_a_strike_and_logged_once_in_a_while(self):
        """A crashing input repeated: one traceback per DGRAM_ERROR_LOG_S (the log is on the helper's disk), every
        one counted, and the address struck out."""
        a = self.make("ALICE")

        def boom(data, addr):
            raise ValueError("a parser bug")
        a._datagram = boom
        for _ in range(20):
            self.evil.sendto(b"x", self.addr(a))
        time.sleep(0.05)
        with self.assertLogs("sbhelper", "ERROR") as got:
            a.on_readable(a.udp)
        self.assertEqual((len(got.records), a.stats["dgram_errors"]), (1, 20))
        self.assertTrue(a._blocked(self.evil.getsockname(), self.clock()))

    def test_fuzz_first_contact_and_introductions(self):
        """Random and mutated datagrams into HELLO, first contact and INTRO handling: nothing raises, and the link
        still carries a change afterwards."""
        rnd = random.Random(2026_12_12)
        a, b = self.make("ALICE"), self.make("BOB")
        heard = []
        real = b._sendto
        b._sendto = lambda data, addr: (heard.append(data), real(data, addr))
        self.link(a, b)
        b._sendto = real
        self.finding(a)
        a.cands.append(sb.Candidate(self.EVIL2, self.clock()))
        seeds = [d for d in heard if d[4] == sb.D_HELLO] + [self.first(), self.hello(os.urandom(8)),
                                                             self.hello(b.hid), sb.DGRAM + bytes(13)]
        p = b.peers[a.hid]
        kinds = [t for t in range(256) if t not in (sb.D_BYE, sb.D_HANGUP, sb.D_DECLINE)]   # those end it, rightly
        for i in range(4000):
            d = bytearray(rnd.choice(seeds))
            for _ in range(rnd.randint(1, 6)):
                k = rnd.randrange(4)
                if k == 0 and d:
                    d[rnd.randrange(len(d))] ^= 1 << rnd.randrange(8)
                elif k == 1:
                    del d[rnd.randrange(len(d) + 1):]
                elif k == 2:
                    d += os.urandom(rnd.randint(1, 300))
                else:
                    d[4:5] = bytes([rnd.choice((sb.D_HELLO, sb.D_INTRO, rnd.randrange(256)))])
            src = rnd.choice((self.EVIL2, ("127.0.0.1", 5), ("10.0.0.%d" % rnd.randint(1, 254), 20011)))
            a._datagram(bytes(d), src)
            if i % 4 == 0:                                                     # INTRO bodies from a real peer
                b._send(sb.D_INTRO, os.urandom(rnd.randint(0, 120)), p)
                b._send(rnd.choice(kinds), os.urandom(rnd.randint(0, 120)), p)
            if i % 200 == 0:
                self.pump(a, b, rounds=1)
        self.pump(rounds=2)
        b.set_local(name="BOB2")
        self.pump(rounds=3)
        self.assertIn("BOB2", rows(a)[1])


class Wire(unittest.TestCase):
    def test_stun_xor_and_plain(self):
        tx = b"123456789012"
        port, ip = 40001 ^ 0x2112, bytes(a ^ b for a, b in zip(socket.inet_aton("203.0.113.7"), b"\x21\x12\xa4\x42"))
        attr = struct.pack(">HHBBH", 0x0020, 8, 0, 1, port) + ip
        msg = struct.pack(">HHI", 0x0101, len(attr), sb.STUN_MAGIC) + tx + attr
        self.assertEqual(sb.stun_parse(msg), (tx, ("203.0.113.7", 40001)))
        attr = struct.pack(">HHBBH", 0x0001, 8, 0, 1, 1234) + socket.inet_aton("1.2.3.4")
        msg = struct.pack(">HHI", 0x0101, len(attr), sb.STUN_MAGIC) + tx + attr
        self.assertEqual(sb.stun_parse(msg), (tx, ("1.2.3.4", 1234)))
        self.assertIsNone(sb.stun_parse(msg[:4] + b"\0\0\0\0" + msg[8:]))
        self.assertIsNone(sb.stun_parse(b"SBL1" + bytes(30)))
        self.assertEqual(sb.stun_request(tx)[:8], struct.pack(">HHI", 1, 0, sb.STUN_MAGIC))

    def test_addresses(self):
        self.assertEqual(sb.parse_address("#10*0*0*22#"), ("10.0.0.22", sb.DEFAULT_UDP_PORT))
        self.assertEqual(sb.parse_address("10.0.0.60:20012"), ("10.0.0.60", 20012))
        for bad in ("", "10.0.0", "1.2.3.400", "a.b.c.d", "1.2.3.4:0", "1.2.3.4:x"):
            self.assertIsNone(sb.parse_address(bad), bad)
        self.assertEqual((sb.ip12("10.0.0.22"), sb.ip_from12("010000000022")), ("010000000022", "10.0.0.22"))


class Control(unittest.TestCase):
    """The Saturn's view of the links: POLL, FIND, DROP, TITLE?."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = Clock()
        self.la = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        self.lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        with open(os.path.join(self.dir, "b.txt"), "w") as f:
            f.write("BOB\n")
        self.ha = sb.Helper(os.path.join(self.dir, "a.txt"), self.la)
        self.hb = sb.Helper(os.path.join(self.dir, "b.txt"), self.lb)
        self.ca, self.cb = self.ha.new_call(), self.hb.new_call()

    def tearDown(self):
        self.la.close()
        self.lb.close()
        shutil.rmtree(self.dir)

    def ask(self, h, call, t, body=b"", seq=1):
        r = h.handle(call, t, seq, body)
        return sb.Decoder().feed(r)[0] if r else None

    def hello(self, h, call, game, title):
        body = bytes([1]) + struct.pack(">II", 3, game) + bytes([len(title)]) + title
        return self.ask(h, call, sb.T_HELLO, body)

    def pump(self):
        for _ in range(6):
            time.sleep(0.01)
            for l in (self.la, self.lb):
                l.on_readable(l.udp)
                l.tick()

    def test_find_poll_title_drop(self):
        t, _, body = self.hello(self.ha, self.ca, GAME_A, b"DIE HARD")
        self.assertEqual(struct.unpack(">I", body[1:5])[0], sb.CAPS)
        self.hello(self.hb, self.cb, GAME_B, b"LAST BRONX")
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_SET_NAME, b"\x05ALICE")[0], sb.T_OK)
        addr = ("127.0.0.1:%d" % self.lb.port).encode()
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_FIND, b"\0\0\x03" + bytes([len(addr)]) + addr)[0], sb.T_OK)
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_POLL)[2][0] & sb.F_FINDING, sb.F_FINDING)
        addr = ("127.0.0.1:%d" % self.la.port).encode()
        self.ask(self.hb, self.cb, sb.T_FIND, b"\0\0\x03" + bytes([len(addr)]) + addr)
        self.pump()
        t, s, st = self.ask(self.ha, self.ca, sb.T_POLL, seq=9)
        self.assertEqual((t, s, st[0], st[1]), (sb.T_STATE, 9, sb.F_FIND_FOUND, 1))
        idx, where, game = st[2], st[3], struct.unpack(">I", st[4:8])[0]
        self.assertEqual((where, game, st[10:22]), (sb.W_SWITCHBOARD, GAME_B, b"BOB" + bytes(9)))
        self.assertEqual(self.ask(self.hb, self.cb, sb.T_POLL)[2][10:15], b"ALICE")
        t, _, tb = self.ask(self.ha, self.ca, sb.T_TITLE_Q, struct.pack(">I", GAME_B))
        self.assertEqual((t, tb), (sb.T_TITLE, struct.pack(">I", GAME_B) + b"\x0aLAST BRONX"))
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_TITLE_Q, b"\0\0\0\1")[2], b"\0\0\0\1\0")
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_DROP, bytes([idx + 1]))[2][0], sb.E_NO_PEER)
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_DROP, bytes([idx]))[0], sb.T_OK)
        self.pump()
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_POLL)[2][1], 0)
        self.assertEqual(self.ask(self.hb, self.cb, sb.T_POLL)[2][3], sb.W_GONE)

    def test_find_body_checked(self):
        self.hello(self.ha, self.ca, GAME_A, b"X")
        for bad in (b"", b"\0\0", b"7a\x01", b"79\x04", b"\0\0\x03", b"\0\0\x03\x04abcd", b"\0\0\x03\x09999.1.1.1"):
            self.assertEqual(self.ask(self.ha, self.ca, sb.T_FIND, bad)[2][0], sb.E_BAD_BODY, bad)
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_DROP)[2][0], sb.E_BAD_BODY)
        self.assertEqual(self.ask(self.ha, self.ca, sb.T_CANCEL_FIND)[0], sb.T_OK)

    def test_requests_before_hello(self):
        for t in (sb.T_FIND, sb.T_DROP, sb.T_CANCEL_FIND, sb.T_TITLE_Q):
            self.assertEqual(self.ask(self.ha, self.ca, t, b"\0\0\x01")[2][0], sb.E_NEED_HELLO)

    def test_call_end_means_away(self):
        self.hello(self.ha, self.ca, GAME_A, b"X")
        self.assertEqual(self.la.local["where"], sb.W_SWITCHBOARD)
        self.ha.call_ended(self.ca)
        self.assertEqual(self.la.local["where"], sb.W_AWAY)

    def test_no_links_refuses_peer_requests(self):
        h = sb.Helper(os.path.join(self.dir, "c.txt"))
        c = h.new_call()
        self.hello(h, c, GAME_A, b"X")
        self.assertEqual(self.ask(h, c, sb.T_FIND, b"\0\0\x01")[2][0], sb.E_NO_LINKS)
        self.assertEqual(self.ask(h, c, sb.T_POLL)[2], b"\0\0")


if __name__ == "__main__":
    unittest.main()
