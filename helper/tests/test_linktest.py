#!/usr/bin/env python3
"""The link test: its packet codec, the helper's echo and numbers, two helpers passing a Saturn's packets, the
call switching into the stream. /usr/bin/python3 -m unittest -v test_linktest"""

import os
import socket
import struct
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_e2e  # noqa: E402
from test_links import LinkTest as LinksCase  # noqa: E402

sb = test_e2e.sb


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def up(seq, t, total, ack=None):
    head = bytes([seq, t >> 8, t & 0xFF]) + (bytes(ack) if ack is not None else b"")
    return sb.lt_pack(sb.LT_UP, head, total)


def ctrl(typ, body):
    return sb.lt_pack(sb.LT_CTRL, bytes([typ]) + body, 0)


def cfg(run=1, size=16, rate=0, d=2, mode=0, peers=()):
    return struct.pack(">BHBBBBBBBB", run, size, rate, d, mode, 0, 0, 0, 0, len(peers)) + bytes(peers)


def report(frames=600, rtt=(20, 21, 24), peers=()):
    v = [frames, 60, 10] + list(rtt) + [100, 100, 6, 6] + [0] * 7 + [sb.LT_UNKNOWN, 0, 500, 900, 10, 10]
    b = struct.pack(">IB" + "H" * 21, *v) + bytes([len(peers)])
    for idx, kind, med, mn in peers:
        b += struct.pack(">BBHHB", idx, kind, med, mn, 0)
    return b


class Codec(unittest.TestCase):
    def test_sizes_round_trip_including_the_long_form(self):
        p = sb.LtParser()
        for n in (6, 8, 16, 255, 256, 1024):
            ack = (3, 4) if n >= 8 else None
            pkt = up(7, 0x1234, n, ack)
            self.assertEqual(len(pkt), n)
            got = p.feed(pkt)
            self.assertEqual([(g[0], g[1][:3], g[2]) for g in got], [(sb.LT_UP, bytes([7, 0x12, 0x34]), n)])
        self.assertEqual(p.bad, 0)

    def test_padding_never_holds_a_framing_byte(self):
        pkt = up(0xA5, 0xA5A5, 1024)
        self.assertFalse(set(pkt[8:-1]) & {sb.SYNC, sb.ESC, sb.PLUS})

    def test_garbage_and_a_bad_check_are_counted_and_skipped(self):
        p = sb.LtParser()
        bad = bytearray(up(2, 9, 16))
        bad[5] ^= 0x40
        stream = b"\x00\x13" + up(1, 5, 6) + bytes(bad) + up(3, 7, 32)
        got = p.feed(stream[:9]) + p.feed(stream[9:])
        self.assertEqual([g[1][0] for g in got], [1, 3])
        self.assertGreaterEqual(p.bad, 1)

    def test_stats_are_order_statistics_and_say_unknown(self):
        self.assertEqual(sb.lt_stats([]), (0, None, None, None))
        self.assertEqual(sb.lt_stats(range(1, 11)), (10, 1, 6, 10))


class Echo(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.lt = sb.LinkTest(None, self.clock)
        self.out = []
        self.lt.deliver = lambda b: self.out.append(b) or True
        self.lt.begin(bytes([1, 13]) + b"CONNECT 14400" + bytes([5]) + b"\\N3W2")

    def echoes(self):
        got = []
        for b in self.out:
            got += sb.LtParser().feed(b)
        self.out.clear()
        return got

    def test_echo_carries_seq_and_time_and_the_size_by_direction(self):
        self.lt.from_saturn(ctrl(sb.LTC_CFG, cfg(size=64, d=2)))
        self.lt.from_saturn(up(1, 300, 64, (0, 0)))
        e = self.echoes()
        self.assertEqual([(s, h[:3], n) for s, h, n in e], [(sb.LT_ECHO, bytes([1, 1, 44]), 64)])
        self.lt.from_saturn(ctrl(sb.LTC_CFG, cfg(size=64, d=0)))
        self.lt.from_saturn(up(2, 301, 64))
        self.assertEqual(self.echoes()[0][2], 6)

    def test_gaps_and_resends_are_counted(self):
        for s in (1, 2, 5, 5, 4, 6):
            self.lt.from_saturn(up(s, s, 6))
        self.assertEqual((self.lt.tot["gaps"], self.lt.tot["dups"]), (2, 2))

    def test_helper_round_trip_subtracts_the_fields_the_saturn_held_it(self):
        self.lt.from_saturn(up(1, 0x1100, 8, (0xFF, 0xFF)))
        self.clock.t += 0.5
        self.lt.fps = 60.0
        self.lt.from_saturn(up(2, 0x1130, 8, (0x10, 0x06)))   # the echo of field 0x100 arrived 6 fields ago
        self.assertEqual(len(self.lt.hrtt), 1)
        self.assertAlmostEqual(self.lt.hrtt[0][1], 0.4, places=6)
        self.lt.from_saturn(up(3, 0x1131, 8, (0x10, 0x07)))   # the same echo again: counted once
        self.lt.from_saturn(up(4, 0x1132, 8, (0x10, 0x0F)))   # 15: held too long to time
        self.assertEqual(len(self.lt.hrtt), 1)

    def test_reports_go_out_every_few_seconds_and_unknown_stays_unknown(self):
        self.lt.from_saturn(ctrl(sb.LTC_REPORT, report(rtt=(sb.LT_UNKNOWN,) * 3)))
        self.assertIsNone(self.lt.sat["rtt_med"])
        self.clock.t += sb.LT_REPORT_S
        self.lt.tick()
        got = [h for s, h, n in self.echoes() if s == sb.LT_CTRL and h[0] == sb.LTC_HREPORT]
        self.assertEqual(len(got), 1)
        self.assertEqual(struct.unpack(">H", got[0][13:15])[0], sb.LT_UNKNOWN)    # no helper round trip yet

    def test_log_rows_land_in_the_csv(self):
        with tempfile.TemporaryDirectory() as d:
            self.lt.log_path = os.path.join(d, "lt.csv")
            self.lt.from_saturn(ctrl(sb.LTC_REPORT, report()))
            self.clock.t += sb.LT_REPORT_S
            self.lt.tick()
            with open(self.lt.log_path) as f:
                lines = f.read().splitlines()
        self.assertEqual(lines[0].split(",")[:2], ["utc", "src"])
        self.assertEqual([ln.split(",")[1] for ln in lines[1:]], ["saturn", "helper"])

    def test_bye_ends_the_call(self):
        why = []
        self.lt.close_call = why.append
        self.lt.from_saturn(ctrl(sb.LTC_BYE, b"\x00"))
        self.assertEqual(len(why), 1)


class StubPeer:
    def __init__(self, idx, hid, name, state="linked"):
        self.idx, self.hid, self.name, self.state = idx, hid, name, state


class StubLinks:
    def __init__(self):
        self.peers = {}

    def _peer_by_idx(self, idx):
        return next((p for p in self.peers.values() if p.idx == idx), None)


class PeersNotice(unittest.TestCase):
    """LTC_PEERS goes out when the list changes (at most every LT_PEERS_MIN_S) or every LT_PEERS_S; between those the
    helper sleeps: next_due is not 0 while the list stands still (a link test idle used a whole core, O1)."""

    def setUp(self):
        self.clock = Clock()
        self.links = StubLinks()
        self.lt = sb.LinkTest(self.links, self.clock)
        self.out = []
        self.lt.deliver = lambda b: self.out.append(b) or True
        self.lt.begin(b"\x01\x00\x00")

    def peers_sent(self):
        got = []
        for b in self.out:
            got += [h[1:] for s, h, n in sb.LtParser().feed(b) if s == sb.LT_CTRL and h[0] == sb.LTC_PEERS]
        self.out.clear()
        return got

    def test_an_unchanged_list_sleeps_until_it_is_due_again(self):
        self.lt.tick()
        self.assertEqual(len(self.peers_sent()), 1)
        start = self.clock.t
        self.clock.t += sb.LT_PEERS_MIN_S
        self.lt.tick()
        self.assertEqual(self.peers_sent(), [])
        self.assertGreater(self.lt.next_due(), 0.5)
        self.lt.next_report = float("inf")              # the PEERS resend alone
        self.assertAlmostEqual(self.lt.next_due(), sb.LT_PEERS_S - sb.LT_PEERS_MIN_S)
        self.clock.t = start + sb.LT_PEERS_S
        self.assertEqual(self.lt.next_due(), 0.0)
        self.lt.tick()
        self.assertEqual(len(self.peers_sent()), 1)

    def test_a_change_while_it_sleeps_goes_out_on_the_next_step(self):
        self.lt.tick()
        self.peers_sent()
        self.clock.t += sb.LT_PEERS_MIN_S
        self.lt.tick()
        self.assertEqual(self.peers_sent(), [])
        self.clock.t += 0.01
        self.links.peers[b"h1"] = StubPeer(3, b"h1", "BOB")
        self.lt.tick()                                  # the step that brought the peer
        got = self.peers_sent()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], 1)
        self.assertIn(b"BOB", got[0])

    def test_a_peer_going_stale_wakes_the_helper_to_say_so(self):
        self.links.peers[b"h1"] = StubPeer(3, b"h1", "BOB")
        self.lt.from_peer[b"h1"] = (1, self.clock.t)    # its Saturn's packets
        self.lt.tick()
        self.assertEqual(self.peers_sent()[0][2] & sb.LTP_SATURN, sb.LTP_SATURN)
        self.clock.t += 5.0
        self.lt.from_peer[b"h1"] = (1, self.clock.t)    # more of them: the list is the same
        self.lt.tick()
        self.clock.t += sb.LT_PEERS_S - 5.0              # the resend, still fresh
        self.lt.tick()
        self.assertEqual(self.peers_sent()[0][2] & sb.LTP_SATURN, sb.LTP_SATURN)
        self.clock.t += sb.LT_PEERS_MIN_S
        self.lt.tick()
        self.lt.next_report = float("inf")
        self.assertAlmostEqual(self.lt.next_due(), 5.0 - sb.LT_PEERS_MIN_S)   # its packets stop counting, not the resend
        self.clock.t += self.lt.next_due()
        self.lt.tick()
        sent = self.peers_sent()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][2] & sb.LTP_SATURN, 0)


class Window(unittest.TestCase):
    """What the helper hands the Saturn's line stays within a window: a backlog can neither hold a page's command
    back nor fill a DreamPi's netlink.py queue."""

    def setUp(self):
        self.clock = Clock()
        self.lt = sb.LinkTest(None, self.clock)
        self.out = []
        self.lt.deliver = lambda b: self.out.append(b) or True
        self.lt.begin(bytes([1, 12]) + b"CONNECT 2400" + bytes([0]))     # 240 B/s: the window is 512 B
        self.lt.from_saturn(ctrl(sb.LTC_CFG, cfg(size=128, d=2)))

    def sent(self):
        got = []
        for b in self.out:
            got += sb.LtParser().feed(b)
        self.out.clear()
        return [s for s, h, n in got]

    def test_data_past_the_window_is_not_sent_but_control_is(self):
        for k in range(8):
            self.lt.from_saturn(up(k + 1, 0x100 + k, 128, (0xFF, 0xFF)))
        self.assertEqual(self.sent(), [sb.LT_ECHO] * 4)
        self.assertEqual(self.lt.tot["dropped"], 4)
        self.assertEqual(self.lt.set_from_page({"run": 0})[0], 200)
        self.assertEqual(self.sent(), [sb.LT_CTRL])

    def test_an_ack_opens_the_window(self):
        for k in range(4):
            self.lt.from_saturn(up(k + 1, 0x100 + k, 128, (0xFF, 0xFF)))
        self.sent()
        self.lt.from_saturn(up(5, 0x104, 128, (0x10, 0x30)))       # the echo of 0x103 arrived: all four did
        self.assertEqual(self.sent(), [sb.LT_ECHO])

    def test_without_acks_the_line_counts_as_draining_at_its_connect_rate(self):
        for k in range(4):
            self.lt.from_saturn(up(k + 1, 0x100 + k, 128, (0xFF, 0xFF)))
        self.sent()
        self.clock.t += sb.LT_ACK_S + 128 / 240.0 + 0.01
        self.lt.from_saturn(up(5, 0x104, 128, (0xFF, 0xFF)))
        self.assertEqual(self.sent(), [sb.LT_ECHO])

    def test_a_repeated_old_ack_does_not_hold_the_window_shut(self):
        for k in range(8):
            self.lt.from_saturn(up(k + 1, 0x100 + k, 128, (0x10, 0x00)))   # every UP names the first echo only
        self.sent()
        self.clock.t += sb.LT_ACK_S + 2 * 128 / 240.0 + 0.01
        self.lt.from_saturn(up(9, 0x108, 128, (0x10, 0x00)))
        self.assertEqual(self.sent(), [sb.LT_ECHO])

    def test_the_packet_count_stays_under_netlink_pys_queue(self):
        self.lt.begin(bytes([1, 13]) + b"CONNECT 14400" + bytes([0]))
        self.lt.from_saturn(ctrl(sb.LTC_CFG, cfg(size=6, d=2)))
        for k in range(200):
            self.lt.from_saturn(up(k & 0xFF, 0x100 + k, 6, (0xFF, 0xFF)))
        self.assertEqual(len(self.sent()), sb.LT_WIN_PKTS)

    def test_redial_defaults_clears_the_modem_knobs(self):
        self.lt.cfg.update(ec=1, comp=1, mod=2, rep=1)
        self.assertEqual(self.lt.set_from_page({"action": "redial_defaults"})[0], 200)
        s, h, n = sb.LtParser().feed(self.out[-1])[0]
        self.assertEqual((h[0], h[1]), (sb.LTC_SET, 1))
        self.assertEqual(tuple(h[2 + 6:2 + 10]), (0, 0, 0, 0))


class Peers(LinksCase):
    def pair(self):
        a, b = self.make("ALICE"), self.make("BOB")
        self.link(a, b)
        self.lts, self.outs = [], []
        for l in (a, b):
            lt = sb.LinkTest(l, self.clock)
            out = []
            lt.deliver = lambda x, out=out: out.append(x) or True
            l.lt = lt
            self.lts.append(lt)
            self.outs.append(out)
        return a, b

    def packets(self, i, sync):
        got = []
        for x in self.outs[i]:
            got += [g for g in sb.LtParser().feed(x) if g[0] == sync]
        return got

    def test_a_peer_without_a_test_reflects_our_packets(self):
        a, b = self.pair()
        ia = a.peers[b.hid].idx
        self.lts[0].begin(b"\x01\x00\x00")
        self.lts[0].from_saturn(ctrl(sb.LTC_CFG, cfg(peers=[ia])) + up(9, 0x0102, 40))
        self.pump(rounds=4)
        got = self.packets(0, sb.LT_PEER)
        self.assertEqual([(h[:5], n) for s, h, n in got], [(bytes([ia, 9, 1, 2, 1]), 40)])
        self.assertEqual(self.lts[1].reflected, 1)

    def test_two_saturns_get_each_others_packets_and_offsets(self):
        a, b = self.pair()
        ia, ib = a.peers[b.hid].idx, b.peers[a.hid].idx
        for lt, idx in ((self.lts[0], ia), (self.lts[1], ib)):
            lt.begin(b"\x01\x00\x00")
            lt.from_saturn(ctrl(sb.LTC_CFG, cfg(peers=[idx])))
        self.lts[1].from_saturn(up(4, 77, 16))
        self.pump(rounds=4)
        got = self.packets(0, sb.LT_PEER)
        self.assertEqual([(h[:5], n) for s, h, n in got], [(bytes([ia, 4, 0, 77, 0]), 16)])
        self.lts[0].from_saturn(ctrl(sb.LTC_REPORT, report(peers=[(ia, 1, 0x1000, 0x0FF0)])))
        self.lts[1].from_saturn(ctrl(sb.LTC_REPORT, report(peers=[(ib, 1, 0xF014, 0xF010)])))
        self.pump(rounds=4)
        self.assertEqual(self.lts[1].offs[a.hid][:2], (0x1000, 0x0FF0))
        row = dict(idx=ib, kind=1, off_med=0xF014, off_min=0xF010, gaps=0)
        self.assertEqual(self.lts[1].peer_rtt(row, self.lts[1].offs[a.hid]), 0x14)    # the clocks cancel

    def test_a_running_peer_that_did_not_pick_us_bounces_rather_than_delivers(self):
        a, b = self.pair()
        ia = a.peers[b.hid].idx
        for lt, peers in ((self.lts[0], [ia]), (self.lts[1], [])):
            lt.begin(b"\x01\x00\x00")
            lt.from_saturn(ctrl(sb.LTC_CFG, cfg(peers=peers)))
        self.lts[0].from_saturn(up(5, 9, 16))
        self.pump(rounds=4)
        self.assertEqual(self.packets(1, sb.LT_PEER), [])
        self.assertEqual([h[4] for s, h, n in self.packets(0, sb.LT_PEER)], [1])

    def test_an_unpicked_peer_is_not_sent_our_packets(self):
        a, b = self.pair()
        self.lts[0].begin(b"\x01\x00\x00")
        self.lts[0].from_saturn(ctrl(sb.LTC_CFG, cfg(peers=[])) + up(1, 1, 6))
        self.pump(rounds=4)
        self.assertEqual(self.lts[1].reflected, 0)


class Call(unittest.TestCase):
    """A Saturn on the helper's TCP side: HELLO, LT_GO, then the stream; a HELLO in it re-attaches."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        h = sb.Helper(os.path.join(self.tmp.name, "player.txt"))
        self.srv = sb.Server(h, "127.0.0.1", 0)
        self.s = socket.create_connection(self.srv.addr)
        self.s.settimeout(0.05)
        self.dec = sb.Decoder()

    def tearDown(self):
        self.s.close()
        self.srv.close()
        self.tmp.cleanup()

    def exchange(self, data, rounds=6):
        self.s.sendall(data)
        got = b""
        for _ in range(rounds):
            self.srv.step(0.02)
            try:
                got += self.s.recv(65536)
            except socket.timeout:
                pass
        return got

    def test_the_stream_echoes_and_a_hello_returns_to_control_mode(self):
        hello = bytes([5]) + struct.pack(">I", sb.CAPS | sb.CAP_LINKTEST) + struct.pack(">I", sb.LT_MATCH) + \
            bytes([9]) + b"LINK TEST"
        got = self.dec.feed(self.exchange(sb.encode(sb.T_HELLO, 1, hello)))
        caps = struct.unpack(">I", got[0][2][1:5])[0]
        self.assertTrue(caps & sb.CAP_LINKTEST)
        got = self.dec.feed(self.exchange(sb.encode(sb.T_LT_GO, 2, bytes([1, 7]) + b"CONNECT" + bytes([0]))))
        self.assertEqual(got[0][:2], (sb.T_GO_ACK, 2))
        echoes = sb.LtParser().feed(self.exchange(up(1, 50, 16)))
        self.assertEqual([(s, h[:3]) for s, h, n in echoes if s == sb.LT_ECHO], [(sb.LT_ECHO, bytes([1, 0, 50]))])
        self.assertEqual(self.srv.helper.lt.connect, "CONNECT")
        got = self.dec.feed(self.exchange(sb.encode(sb.T_HELLO, 3, hello)))
        self.assertEqual(got[0][0], sb.T_WELCOME)
        self.assertFalse(self.srv.helper.lt.active)


    def go(self):
        hello = bytes([5]) + struct.pack(">I", sb.CAPS | sb.CAP_LINKTEST) + struct.pack(">I", sb.LT_MATCH) + \
            bytes([9]) + b"LINK TEST"
        self.exchange(sb.encode(sb.T_HELLO, 1, hello))
        self.exchange(sb.encode(sb.T_LT_GO, 2, bytes([1, 0, 0])))
        self.assertTrue(self.srv.helper.lt.active)

    def test_after_bye_the_call_stays_open_until_the_far_end_closes(self):
        self.go()
        self.exchange(ctrl(sb.LTC_BYE, b"\x00"))
        self.assertIsNone(self.srv.conn)
        self.assertFalse(self.srv.helper.lt.active)
        self.s.sendall(b"+++")                  # the Saturn's escape after its BYE is taken, not refused
        self.srv.step(0.02)
        self.assertEqual(len(self.srv.lingering), 1)
        with self.assertRaises(socket.timeout):
            self.s.recv(1)
        self.s.close()
        self.srv.step(0.05)
        self.assertEqual(self.srv.lingering, {})

    def test_an_idle_link_test_sleeps_in_select(self):
        """O1: past LT_PEERS_MIN_S with the peer list unchanged, step() must block, not spin."""
        self.go()
        self.exchange(b"", rounds=2)
        self.srv.helper.lt.peers_at -= sb.LT_PEERS_MIN_S + 0.1       # the window after a PEERS, list unchanged
        n, end = 0, time.monotonic() + 0.3
        while time.monotonic() < end:
            self.srv.step(0.1)
            n += 1
        self.assertLessEqual(n, 10)

    def test_the_echo_still_goes_out_at_once(self):
        """The Saturn's packet wakes select: its echo is back in well under a field (median and p90 over 50,
        a field apart, inside the unacknowledged window)."""
        import statistics
        import threading
        self.go()
        self.srv.helper.lt.peers_at -= sb.LT_PEERS_MIN_S + 0.1
        stop = []
        th = threading.Thread(target=lambda: [self.srv.step(0.5) for _ in iter(lambda: bool(stop), True)],
                              daemon=True)
        th.start()
        try:
            self.s.settimeout(0.2)
            try:
                while self.s.recv(65536):
                    pass
            except socket.timeout:
                pass
            self.s.settimeout(2)
            p, lat = sb.LtParser(), []
            for i in range(50):
                t = time.perf_counter()
                self.s.sendall(up(i, i, 16))
                got = False
                while not got:
                    got = any(s == sb.LT_ECHO and h[0] == i for s, h, n in p.feed(self.s.recv(65536)))
                lat.append(time.perf_counter() - t)
                time.sleep(0.016)
        finally:
            stop.append(1)
            th.join(2)
        lat.sort()
        self.assertLess(statistics.median(lat), 0.002, lat)
        self.assertLess(lat[44], 0.005, lat)

    def test_a_lingering_call_closes_after_its_time(self):
        clock = Clock()
        self.srv.clock = clock
        self.go()
        self.exchange(ctrl(sb.LTC_BYE, b"\x00"))
        clock.t += sb.BYE_LINGER_S
        self.srv.step(0.02)
        self.assertEqual(self.srv.lingering, {})
        self.assertEqual(self.s.recv(16), b"")

if __name__ == "__main__":
    unittest.main()


class CCodec(unittest.TestCase):
    """linktest/lt.c (the Saturn's) against lt_pack and LtParser, both ways."""

    @classmethod
    def setUpClass(cls):
        import shutil
        import subprocess
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = os.path.join(cls.tmp.name, "clt")
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        ltc = os.environ.get("LTC_UNDER_TEST") or os.path.join(repo, "linktest", "lt.c")      # prove_fail.py
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Werror", "-I", repo, "-I", os.path.join(repo, "linktest"),
                               "-o", cls.exe, os.path.join(os.path.dirname(os.path.abspath(__file__)), "clt_main.c"),
                               ltc])
        cls.clt = staticmethod(lambda *a, inp=None: subprocess.run([cls.exe] + list(a), input=inp,
                                                                   stdout=subprocess.PIPE).stdout.decode())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_stamped_syncs_are_junk_until_lab_mode(self):
        """B5-B7 are packets only once IDENT started lab mode (the disc's parser lab flag); before, the link test
        parses exactly as it did."""
        b6 = sb.lt_pack(0xB6, b"\x00\x07", 0)
        up = sb.lt_pack(sb.LT_UP, b"\x01\x02\x03", 6)
        self.assertEqual(self.clt("feed", inp=(b6 + up).hex().encode()).split("\n")[:2],
                         ["b1 6 010203", "bad 0"])

    def test_packets_are_byte_identical(self):
        for sync, head, total in ((sb.LT_UP, b"\x01\x02\x03", 6), (sb.LT_UP, b"\xA5\x2B\x7D\x00\xFF", 64),
                                  (sb.LT_ECHO, b"\x10\x20\x30", 1024), (sb.LT_CTRL, b"\x02" + bytes(range(60)), 0),
                                  (sb.LT_PEER, b"\x03\x04\x05\x06\x01", 300),
                                  (sb.LT_CTRL, b"\x10" + bytes(range(254)), 0)):
            c = bytes.fromhex(self.clt("pack", "%02x" % sync, head.hex(), str(total)).strip())
            self.assertEqual(c, sb.lt_pack(sync, head, total))

    def test_offline_it_calls_again_with_a_bounded_backoff_and_never_gives_up(self):
        """#20 B7 (2026-12-09 12:03): a launched SBLINK whose call went away sat at "No helper answered" and never
        dialled again. Each failure waits longer, up to a cap, and the calls never stop; a call that works resets."""
        start = 0xFFFFF000              # the field count wraps inside the run
        waits = [int(x) for x in self.clt("retry", "60", "300", str(start)).split()]
        self.assertEqual(len(waits), 300)
        self.assertEqual(waits[:6], [5 * 60, 10 * 60, 20 * 60, 40 * 60, 80 * 60, 80 * 60])
        self.assertEqual(set(waits[4:]), {80 * 60})
        self.assertEqual([int(x) for x in self.clt("retry", "50", "2", "0", "ok").split()], [5 * 50, 5 * 50])

    def test_the_c_parser_reads_python_packets_and_counts_a_bad_one(self):
        bad = bytearray(sb.lt_pack(sb.LT_ECHO, b"\x09\x00\x01", 16))
        bad[6] ^= 1
        stream = b"\xA5\x13" + sb.lt_pack(sb.LT_ECHO, b"\x01\x00\x07", 6) + bytes(bad) + \
            sb.lt_pack(sb.LT_PEER, b"\x02\x05\x00\x09\x01", 512)
        out = self.clt("feed", inp=stream.hex().encode()).splitlines()
        self.assertEqual([ln.split()[:2] for ln in out[:-1]], [["b2", "6"], ["b3", "512"]])
        self.assertEqual(out[-1], "bad 1")
