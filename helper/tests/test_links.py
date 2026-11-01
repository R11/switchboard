#!/usr/bin/env python3
"""sbhelper peer links on localhost sockets with a fake clock.  /usr/bin/python3 -m unittest -v test_links"""

import importlib.util
import os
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

    def test_bye_from_shutdown(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        a.shutdown()
        self.pump(b, rounds=2)
        self.assertEqual(rows(b)[1]["ALICE"][1], sb.W_GONE)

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
            self.link(a, self.make("P%d" % i))
        extra = self.make("EXTRA")
        self.assertFalse(a.start_find(None, sb.ROLE_DIRECT, self.addr(extra)))
        extra.start_find(None, sb.ROLE_DIRECT, self.addr(a))
        self.pump()
        self.assertEqual((len(a.peers), a.state_body()[1]), (sb.MAX_PEERS, sb.MAX_PEERS))
        self.assertNotIn("EXTRA", rows(a)[1])
        self.assertEqual(rows(extra)[1], {})

    def test_hello_from_a_known_peer_is_not_a_new_link(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        before = rows(a)[1]
        self.finding(a)                                      # e.g. reached again through the matchmaker
        b._hello(self.addr(a))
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
        a._hello(self.addr(b), target=b.port + 1)
        self.pump(rounds=3)
        self.assertEqual(rows(b)[1], {})
        a._hello(self.addr(b), target=b.port)
        self.pump(rounds=3)
        self.assertIn("ALICE", rows(b)[1])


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
