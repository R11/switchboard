#!/usr/bin/env python3
"""Lockstep sessions: the Saturn byte codec, the host's relay, a seat's feed, and helpers playing one session.
/usr/bin/python3 -m unittest -v test_lockstep   (the e2e part starts real helpers: about a minute)"""

import json
import os
import signal
import socket
import struct
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_e2e  # noqa: E402

sb = test_e2e.sb
BOMBERMAN = 0xAEE297A9


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Codec(unittest.TestCase):
    def test_up_packets_survive_garbage_and_a_cut(self):
        p = sb.LsUpParser()
        stream = b"\x00\x13" + sb.ls_up(1, 0x84, 0x41) + sb.ls_up(2, 0xA5, 0)[:3] + sb.ls_up(3, 0x2B, 0xC0)
        self.assertEqual(p.feed(stream[:5]) + p.feed(stream[5:]), [(1, 0x84, 0x41), (3, 0x2B, 0xC0)])
        self.assertGreaterEqual(p.bad, 1)

    def test_down_deltas_rebuild_every_bundle(self):
        rows = [bytes(8), bytes([0x80, 0, 0, 0, 0, 0, 0, 2]), bytes([0x80, 0, 0, 0, 0, 0, 0, 2]),
                bytes([0xA5] * 8), bytes([0x2B, 0, 0xA5, 0, 0, 0, 0, 0])]
        data, prev = b"", bytes(8)
        for f, r in enumerate(rows):
            data += sb.ls_down(f, prev, r)
            prev = r
        p = sb.LsDownParser(8)
        got = []
        for i in range(len(data)):
            got += p.feed(data[i:i + 1])
        self.assertEqual(got, list(enumerate(rows)))
        self.assertEqual(len(sb.ls_down(5, bytes(8), bytes(8))), 4)

    def test_down_parser_takes_only_the_next_frame_and_a_good_check(self):
        p = sb.LsDownParser(4)
        one = bytes([0x10, 0, 0, 0])
        bad = bytearray(sb.ls_down(0, bytes(4), one))
        bad[-1] ^= 1
        self.assertEqual(p.feed(bytes(bad)), [])
        self.assertEqual(p.feed(sb.ls_down(1, bytes(4), one)), [])       # not the frame it waits for
        self.assertEqual(p.feed(sb.ls_down(0, bytes(4), one)), [(0, one)])
        self.assertEqual(p.feed(sb.ls_down(1, bytes(4), bytes([0x20, 0, 0, 0]))), [(1, bytes([0x20, 0, 0, 0]))])
        self.assertEqual(p.feed(sb.ls_down(2, bytes(4), bytes([0, 0, 0, 1]))), [(2, bytes([0x20, 0, 0, 1]))])

    def test_pad_never_says_no_pad(self):
        self.assertEqual(sb.ls_pad(0xF4), 0x34)
        self.assertEqual(sb.ls_pad(0x84), 0x84)


class Relay(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.r = sb.LsRelay(3, 2, self.clock)

    def test_bundles_in_order_only_when_every_seat_is_in(self):
        self.assertEqual(self.r.emit(), [0, 1])         # frames below the delay are idle pads
        self.r.put(2, 3, 0x10)
        self.r.put(0, 2, 0x80)
        self.r.put(1, 3, 0x20)
        self.r.put(2, 2, 0x40)
        self.assertEqual(self.r.emit(), [])
        self.r.put(1, 2, 0x01)
        self.r.put(0, 3, 0x02)
        self.assertEqual(self.r.emit(), [2, 3])
        self.assertEqual([self.r.bundles[f] for f in range(4)],
                         [bytes(3), bytes(3), bytes([0x80, 0x01, 0x40]), bytes([0x02, 0x20, 0x10])])

    def test_a_late_seat_holds_the_frame_and_a_late_pad_is_dropped(self):
        self.r.emit()
        for s in (0, 1):
            self.r.put(s, 2, 4)
        self.clock.t += 2.9
        self.r.heard_from(2)
        self.assertEqual(self.r.check_lost(0), [])
        self.assertEqual(self.r.emit(), [])
        self.r.put(2, 2, 8)
        self.assertEqual(self.r.emit(), [2])
        self.r.put(2, 2, 9)                             # a resend after it was bundled
        self.assertEqual(self.r.bundles[2], bytes([4, 4, 8]))
        self.assertEqual(self.r.late, 1)

    def test_a_silent_seat_plays_on_as_an_idle_pad(self):
        self.r.emit()
        self.r.put(0, 2, 4)
        self.r.put(1, 2, 4)
        self.clock.t += 2.0
        self.r.heard_from(1)
        self.assertEqual(self.r.check_lost(0), [])
        self.clock.t += 1.5
        self.assertEqual(self.r.check_lost(0), [2])
        self.assertEqual(self.r.emit(), [2])
        self.assertEqual(self.r.bundles[2], bytes([4, 4, 0]))
        self.r.put(2, 3, 7)
        self.r.put(0, 3, 1)
        self.r.put(1, 3, 1)
        self.assertEqual(self.r.emit(), [3])
        self.assertEqual(self.r.bundles[3], bytes([1, 1, 0]))

    def test_state_hashes_that_differ_count_once(self):
        self.r.put_hash(0, 8, 5)
        self.r.put_hash(1, 8, 5)
        self.assertEqual(self.r.desync, 0)
        self.r.put_hash(2, 8, 6)
        self.r.put_hash(1, 12, 1)
        self.r.put_hash(0, 12, 2)
        self.r.put_hash(2, 8, 7)
        self.assertEqual((self.r.desync, self.r.first_desync), (2, (8, {0: 5, 1: 5, 2: 6})))


class Feed(unittest.TestCase):
    def feed(self, f, run, pad=0, info=0):
        return f.feed(sb.ls_up(run, pad, info))

    def test_a_byte_budget_per_packet_and_never_past_the_queue(self):
        f = sb.LsFeed(1, 2, 3, Clock())
        for fr in range(20):
            f.add(fr, bytes([fr, fr]))                  # every pad changes: 6-byte bundles
        self.assertEqual(f.out(), b"")                  # nothing before the Saturn's first packet
        self.assertEqual(self.feed(f, 0, 0x11), [(3, 0x11)])
        got = sb.LsDownParser(2)
        data = f.out()
        self.assertLessEqual(len(data), sb.LS_BURST)
        self.assertEqual([x[0] for x in got.feed(data)], [0, 1])
        self.assertEqual(f.out(), b"")
        for _ in range(3):                              # packets in one read: budgets add, to a cap
            self.feed(f, 0, 0x11, sb.LS_STALL)
        data = f.out()
        self.assertEqual(len(data), sb.LS_BURST_MAX)
        got.feed(data)
        for _ in range(12):                             # repeats while it waits each earn another budget
            self.feed(f, 0, 0x11, sb.LS_STALL)
            got.feed(f.out())
        self.assertEqual(f.sent, sb.LS_QUEUE)           # run 0 + LS_QUEUE - 1
        self.assertEqual(f.naks, 0)

    def test_a_repeat_goes_back_only_once_the_bundle_cannot_be_in_flight(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(10):
            f.add(fr, bytes([fr]))
        self.feed(f, 0)
        f.out()
        self.feed(f, 1)
        f.out()
        self.feed(f, 1, 0, sb.LS_STALL)
        f.out()
        self.assertEqual(f.naks, 0)
        self.assertGreater(f.sent, 2)
        clock.t += sb.LS_NAK_S + 0.01
        self.feed(f, 1, 0, sb.LS_STALL)
        self.assertEqual((f.sent, f.naks), (1, 1))
        got = sb.LsDownParser(1)
        got.next, got.last = 1, bytes([0])
        self.assertEqual(got.feed(f.out())[0], (1, bytes([1])))
        self.feed(f, 0, 0, sb.LS_STALL)                 # an old repeat changes nothing
        self.assertEqual(f.naks, 1)

    def test_lost_packets_play_the_last_pad_and_runs_wrap(self):
        f = sb.LsFeed(0, 1, 4)
        self.assertEqual(self.feed(f, 0, 1), [(4, 1)])
        self.assertEqual(self.feed(f, 3, 2), [(5, 1), (6, 1), (7, 2)])
        self.assertEqual(f.gaps, 2)
        for r in range(4, 1000):
            self.feed(f, r, 9)
        self.assertEqual(f.run, 999)

    def test_aux_counters_unwrap_and_hashes_pass_on(self):
        f = sb.LsFeed(0, 1, 4)
        self.feed(f, 0, 0, sb.LS_VALID | 17)
        self.feed(f, 1, 0, sb.LS_VALID | 60)
        self.feed(f, 5, 0, sb.LS_VALID | 2)
        self.assertEqual((f.hashes, f.aux["stalls"]), ([(0, 17)], 6))


def session_file(d, seats, delay=3, game=BOMBERMAN):
    path = os.path.join(d, "session.json")
    with open(path, "w") as f:
        json.dump({"game": "%08X" % game, "seats": seats, "delay": delay}, f)
    return path


class LsSaturn(test_e2e.LobbySaturn):
    """A switchboard on a lockstep disc, then the hook: one up packet per run, wait for that run's bundle."""

    def __init__(self, helper, game=BOMBERMAN, title=b"SATURN BOMBERMAN"):
        super().__init__(helper, game, title)
        self.bundles = []
        self.runs = 0

    def start(self, secs=60):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            rows, tr = self.state()
            if rows is None and "start" in tr:
                b = tr["start"]
                idx, game, master, seed = struct.unpack(">BIBI", b[:10])
                assert master == sb.LS_MASTER and seed >> 16 == sb.LS_MAGIC, b
                assert self.ask(sb.T_GO, bytes([idx]) + struct.pack(">I", game))[0] == sb.T_GO_ACK
                self.seats = seed >> 8 & 0xFF
                self.down = sb.LsDownParser(self.seats)
                self.s.settimeout(0.02)
                return self.seats
            time.sleep(0.3)
        raise AssertionError("no lockstep START in %.0fs\n%s" % (secs, self.helper.log()[-3000:]))

    def run(self, n, pad, stall_s=0.033, secs=30):
        """Runs n frames; pad(run) is this console's pad. Returns how many runs had to wait."""
        stalls, end = 0, time.monotonic() + secs
        for _ in range(n):
            r = self.runs
            self.s.sendall(sb.ls_up(r, pad(r)))
            waited, next_ask = False, time.monotonic() + stall_s
            while len(self.bundles) <= r:
                try:
                    data = self.s.recv(4096)
                    if not data:
                        raise AssertionError("helper hung up")
                    self.bundles += [b for _, b in self.down.feed(data)]
                except socket.timeout:
                    pass
                if len(self.bundles) <= r:
                    waited = True
                    if time.monotonic() >= next_ask:
                        next_ask = time.monotonic() + stall_s
                        self.s.sendall(sb.ls_up(r, pad(r), sb.LS_STALL))
                    if time.monotonic() > end:
                        raise AssertionError("run %d: no bundle\n%s" % (r, self.helper.log()[-3000:]))
            stalls += waited
            self.runs += 1
        return stalls


def pad_of(seat):
    return lambda r: (seat * 37 + r * 11) & 0x3F | (0x80 if r % 7 == seat else 0)


class Session(test_e2e.LobbyE2E):
    distinct = False

    def players(self, names, delay=3):
        path = session_file(self.dir, names, delay)
        out = []
        for i, nm in enumerate(names):
            h = test_e2e.HelperProc("p%d" % i, self.dir, self.mm, self.stun, nm, ["--session", path] + self.lan,
                                    udp=self.ports[i])
            self.helpers.append(h)
            s = LsSaturn(h)
            self.saturns.append(s)
            out.append((h, s))
        return out

    def start_all(self, out):
        seats = []
        threads = [threading.Thread(target=lambda s=s: seats.append(s.start())) for _, s in out]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(seats, [len(out)] * len(out))

    def play(self, out, n, pads=None):
        pads = pads or [pad_of(i) for i in range(len(out))]
        errs = []

        def go(s, pad):
            try:
                s.run(n, pad)
            except AssertionError as e:
                errs.append(e)
        threads = [threading.Thread(target=go, args=(s, pads[i])) for i, (_, s) in enumerate(out)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if errs:
            raise errs[0]

    def test_every_seat_gets_the_same_bundles_with_each_pad_in_its_seat(self):
        names = ["HOST", "SEAT2", "SEAT3"]
        out = self.players(names, delay=3)
        self.start_all(out)
        self.play(out, 120)
        ref = out[0][1].bundles[:120]
        for _, s in out[1:]:
            self.assertEqual(s.bundles[:120], ref)
        for r in range(120):
            want = bytes(sb.ls_pad(pad_of(i)(r - 3)) if r >= 3 else 0 for i in range(3))
            self.assertEqual(ref[r], want, "frame %d" % r)
        self.assertIn("we are the host", out[0][0].log())

    def test_a_late_seat_stalls_the_others_and_a_lost_one_is_played_idle(self):
        names = ["HOST", "SEAT2", "SEAT3"]
        out = self.players(names, delay=2)
        self.start_all(out)
        self.play(out, 30)
        late = []
        t = threading.Thread(target=lambda: late.append(out[0][1].run(10, pad_of(0))))
        t.start()
        time.sleep(1.0)
        self.assertTrue(t.is_alive())                       # waiting: the others' pads for run 32 are not in
        self.assertLess(len(out[0][1].bundles), 40)
        self.play(out[1:], 10, [pad_of(1), pad_of(2)])
        t.join()
        self.assertGreaterEqual(late[0], 1)           # it waited for them, then caught up
        for _, s in out[1:]:
            self.assertEqual(s.bundles[:40], out[0][1].bundles[:40])
        out[2][0].stop(signal.SIGKILL)                       # seat 3's helper dies
        t0 = time.monotonic()
        self.play(out[:2], 20, [pad_of(0), pad_of(1)])
        self.assertGreater(time.monotonic() - t0, sb.LS_LOST_S - 0.5)
        self.assertEqual(out[0][1].bundles[:60], out[1][1].bundles[:60])
        tail = out[0][1].bundles[45:60]
        self.assertTrue(all(b[2] == 0 for b in tail), tail)
        self.assertIn("seat 3's helper silent", out[0][0].log())

    def test_a_reset_re_attaches_and_the_session_ends(self):
        names = ["HOST", "SEAT2"]
        out = self.players(names, delay=2)
        self.start_all(out)
        self.play(out, 10)
        s = out[1][1]
        s.s.settimeout(3)
        s.reattach()
        self.assertIsNotNone(s.welcome)
        h = out[1][0]
        deadline = time.monotonic() + 5
        while "ended (our Saturn re-attached)" not in h.log() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertIn("ended (our Saturn re-attached)", h.log())
        t0 = time.monotonic()
        self.play(out[:1], 10, [pad_of(0)])                  # the host plays on at once: seat 2 is idle
        self.assertLess(time.monotonic() - t0, sb.LS_LOST_S - 1)
        deadline = time.monotonic() + 5
        while "seat 2 (" not in out[0][0].log() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertIn("seat 2 (", out[0][0].log())


if __name__ == "__main__":
    unittest.main()
