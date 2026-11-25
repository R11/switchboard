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

    def test_two_byte_pads_up_whole_and_never_masked(self):
        p = sb.LsUpParser(2)
        stream = b"\xA5\x01" + sb.ls_up(7, 0xF0F8, 0x41, 2) + sb.ls_up(8, 0x1234, 0, 2)[:4] + sb.ls_up(9, 0x8008, 0x80, 2)
        self.assertEqual(len(sb.ls_up(0, 0, 0, 2)), 6)
        self.assertEqual(p.feed(stream[:7]) + p.feed(stream[7:]), [(7, 0xF0F8, 0x41), (9, 0x8008, 0x80)])
        self.assertEqual(sb.ls_pad(0xF0F8, 2), 0xF0F8)

    def test_two_byte_deltas_rebuild_every_bundle_and_six_fit_the_fifo(self):
        rows = [[0] * 6, [0x8000, 0, 0, 0, 0, 0x0400], [0x8000, 0, 0, 0, 0, 0x0408],
                [0xFFF8 - i for i in range(6)], [0, 0x1000, 0, 0, 0x0010, 0]]
        data, prev = b"", bytes(12)
        for f, r in enumerate(rows):
            cur = sb.ls_row(r, 2)
            data += sb.ls_down(f, prev, cur, 2)
            prev = cur
        p = sb.LsDownParser(6, 2)
        got = []
        for i in range(len(data)):
            got += p.feed(data[i:i + 1])
        self.assertEqual(got, [(f, sb.ls_row(r, 2)) for f, r in enumerate(rows)])
        self.assertEqual(len(sb.ls_down(3, sb.ls_row(rows[2], 2), sb.ls_row(rows[3], 2), 2)), 16)   # the 16-byte FIFO
        self.assertEqual(len(sb.ls_down(2, sb.ls_row(rows[1], 2), sb.ls_row(rows[2], 2), 2)), 6)    # one byte changed

    def test_twelve_seats_take_a_second_mask_byte_and_rebuild_every_bundle(self):
        rows = [[0] * 12, [0x84] + [0] * 10 + [0x10], [0x84] + [0] * 7 + [0x20, 0, 0, 0x10],
                [0x10 + i for i in range(12)], [0] * 12]
        data, prev = b"", bytes(12)
        for f, r in enumerate(rows):
            cur = sb.ls_row(r, 1)
            data += sb.ls_down(f, prev, cur, 1)
            prev = cur
        p = sb.LsDownParser(12, 1)
        got = []
        for i in range(len(data)):
            got += p.feed(data[i:i + 1])
        self.assertEqual(got, [(f, sb.ls_row(r, 1)) for f, r in enumerate(rows)])
        self.assertEqual(p.bad, 0)
        self.assertEqual(len(sb.ls_down(3, sb.ls_row(rows[2], 1), sb.ls_row(rows[3], 1), 1)), 17)  # every pad changed
        self.assertEqual(len(sb.ls_down(5, bytes(12), bytes(12), 1)), 5)                           # none changed
        self.assertEqual(len(sb.ls_down(5, bytes(8), bytes(8), 1)), 4)          # eight seats keep one mask byte

    def test_a_mask_naming_a_seat_past_twelve_is_refused(self):
        bad = bytes([0, 0x00, 0x10])            # seat 13
        p = sb.LsDownParser(12, 1)
        self.assertEqual(p.feed(bytes([sb.SYNC]) + bad + bytes([sb.ls_chk(bad)])), [])
        self.assertEqual(p.bad, 1)

    def test_twelve_seats_every_pad_changing_still_go_one_bundle_per_packet(self):
        f = sb.LsFeed(0, 12, 2, Clock(), 1)
        for fr in range(8):
            f.add(fr, sb.ls_row([(fr * 12 + i + 1) & 0xFF for i in range(12)], 1))    # 17-byte bundles
        got = sb.LsDownParser(12, 1)
        n = 0
        for r in range(4):
            f.feed(sb.ls_up(r, 0x04))
            data = f.out()
            self.assertLessEqual(len(data), max(sb.LS_BURST_MAX, 17))
            n += len(got.feed(data))
            self.assertGreaterEqual(n, r + 1)


class Relay(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.r = sb.LsRelay(3, 2, self.clock)
        self.r.lined_up = True          # these start with every seat past its first run

    def test_the_first_bundles_wait_until_every_seat_reached_its_first_run(self):
        r = sb.LsRelay(3, 2, self.clock)
        r.put(0, 2, 0x80)                               # seat 1's run 0: the fast console
        self.assertEqual(r.emit(), [])                  # not into the game alone
        self.assertEqual(r.missing(), [1, 2])
        r.put(1, 2, 0)
        r.dead.add(2)                                   # a seat given up does not hold it
        self.assertEqual(r.emit(), [0, 1, 2])
        r.dead.discard(2)
        r.put(2, 3, 0)                                  # from here on: the usual rule
        self.assertEqual(r.emit(), [])

    def test_two_byte_rows(self):
        r = sb.LsRelay(2, 1, self.clock, 2)
        r.lined_up = True
        r.emit()
        r.put(1, 1, 0xF0F8)
        r.put(0, 1, 0x0401)
        self.assertEqual(r.emit(), [1])
        self.assertEqual(r.bundles[1], bytes([0x04, 0x01, 0xF0, 0xF8]))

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

    def test_a_seat_with_no_console_joins_a_sync_point_and_only_then(self):
        r = sb.LsRelay(4, 2, self.clock)
        r.lined_up = True
        r.emit()
        r.dead.add(3)                                   # seat 4: nobody; seat 3: a bench player (no state hashes)
        for s in (0, 1):
            r.put_hash(s, 0, 7)
        sync = sb.LS_SYNC[1]
        for f, pads in ((2, (sync, 0x10, 0x20)), (3, (sync, sync, 0x20)), (4, (0x01, 0x02, 0x20))):
            for s, p in enumerate(pads):
                r.put(s, f, p)
        self.assertEqual(r.emit(), [2, 3, 4])
        self.assertEqual([r.bundles[f] for f in (2, 3, 4)],
                         [bytes([0xFF, 0x10, 0xFF, 0xFF]), bytes([0xFF, 0xFF, 0xFF, 0xFF]), bytes([1, 2, 0x20, 0])])

    def test_a_seat_empty_at_the_start_is_an_unplugged_pad_from_the_first_bundle(self):
        r = sb.LsRelay(3, 2, self.clock)
        r.dead.add(1)
        r.absent.add(1)
        r.put(0, 2, 0x10)
        r.put(2, 2, 0x20)
        r.put_hash(0, 0, 1)
        r.put_hash(2, 0, 1)
        r.put(0, 3, sb.LS_SYNC[1])
        r.put(2, 3, sb.LS_SYNC[1])
        self.assertEqual(r.emit(), [0, 1, 2, 3])
        self.assertEqual([r.bundles[f] for f in range(4)],
                         [bytes([0, 0xFE, 0])] * 2 + [bytes([0x10, 0xFE, 0x20]), bytes([0xFF, 0xFF, 0xFF])])
        self.assertEqual(sb.ls_pad(0xFE), 0x3E)                 # a pad never sends it

    def test_a_hold_stops_every_seat_at_one_frame_and_lifting_it_goes_on(self):
        self.r.emit()
        self.r.hold = 3
        for f in (2, 3, 4):
            for s in range(3):
                self.r.put(s, f, f)
        self.assertEqual(self.r.emit(), [2])
        self.assertEqual(self.r.next, 3)
        self.r.hold = None
        self.assertEqual(self.r.emit(), [3, 4])

    def test_state_hashes_that_differ_count_once(self):
        self.r.put_hash(0, 8, 5)
        self.r.put_hash(1, 8, 5)
        self.assertEqual(self.r.desync, 0)
        self.r.put_hash(2, 8, 6)
        self.r.put_hash(1, 12, 1)
        self.r.put_hash(0, 12, 2)
        self.r.put_hash(2, 8, 7)
        self.assertEqual((self.r.desync, self.r.first_desync), (2, (8, {0: 5, 1: 5, 2: 6})))


class LiveSeats(unittest.TestCase):
    """A port plays whichever console the host says, from the next frame it bundles; bundles already made never change."""

    def setUp(self):
        self.clock = Clock()
        self.r = sb.LsRelay(3, 2, self.clock, 1, 4)    # three ports, four consoles: source 3 watches
        self.r.lined_up = True
        self.r.emit()

    def frame(self, f, pads):
        for s, p in enumerate(pads):
            if p is not None:
                self.r.put(s, f, p)

    def test_a_watcher_holds_nothing_until_a_port_plays_it_and_then_its_pad_is_that_ports(self):
        self.frame(2, (1, 2, 3, None))
        self.assertEqual(self.r.emit(), [2])                    # the watcher's pad is not waited for
        self.assertEqual(self.r.remap([0, 3, 2]), 3)            # the watcher in for port 2, from frame 3
        self.frame(3, (4, 5, 6, None))
        self.assertEqual((self.r.emit(), self.r.missing()), ([], [3]))
        self.frame(3, (None, None, None, 0x21))
        self.frame(4, (7, 0x3F, 9, 0x22))                     # source 1 sits out: its pad is never played
        self.assertEqual(self.r.emit(), [3, 4])
        self.assertEqual([self.r.bundles[f] for f in (2, 3, 4)],
                         [bytes([1, 2, 3]), bytes([4, 0x21, 6]), bytes([7, 0x22, 9])])

    def test_ports_swap_and_a_port_put_out_plays_an_idle_pad(self):
        self.assertEqual(self.r.remap([2, None, 0]), 2)
        self.assertIsNone(self.r.remap([2, None, 0]))          # the same ports: nothing to change
        self.frame(2, (0x10, 0x11, 0x12, 0x13))
        self.assertEqual(self.r.emit(), [2])
        self.assertEqual(self.r.bundles[2], bytes([0x12, 0, 0x10]))

    def test_a_port_unplugged_at_the_start_stays_unplugged_and_no_other_port_is_ever_unplugged(self):
        r = sb.LsRelay(3, 2, self.clock, 1, 4)
        r.lined_up = True
        r.dead.add(1)
        r.absent.add(1)
        r.emit()
        self.assertEqual(r.remap([3, 0, 2]), 2)                 # the game made port 2 a COM: no pad goes in
        self.assertEqual(r.ports, [3, None, 2])
        r.remap([None, 0, 2])                                   # port 1 put out mid-game: an idle pad, not unplugged
        for s, p in enumerate((5, 6, 7, 8)):
            r.put(s, 2, p)
        r.emit()
        self.assertEqual(r.bundles[2], bytes([0, sb.LS_ABSENT[1], 7]))

    def test_a_watching_console_reaches_a_sync_point_with_the_seats(self):
        sync = sb.LS_SYNC[1]
        for s in range(4):
            self.r.put_hash(s, 0, 1)                            # every source is a console
        self.frame(2, (sync, sync, sync, None))
        self.assertEqual((self.r.emit(), self.r.missing()), ([], [3]))      # at a sync point the watcher is waited for
        self.frame(2, (None, None, None, 0x01))                 # its drive is not ready yet
        self.frame(3, (sync, sync, sync, sync))
        self.assertEqual(self.r.emit(), [2, 3])
        self.assertEqual(self.r.bundles[2], bytes([0, sync, sync]))         # not everyone is there: the wait goes on
        self.assertEqual(self.r.bundles[3], bytes([sync] * 3))
        self.frame(4, (1, 2, 3, None))
        self.assertEqual(self.r.emit(), [4])                    # out of the wait, the watcher holds nothing again

    def test_a_given_up_console_does_not_hold_a_sync_point(self):
        sync = sb.LS_SYNC[1]
        for s in range(3):
            self.r.put_hash(s, 0, 1)
        self.r.dead.add(2)
        self.frame(2, (sync, sync, None, None))
        self.assertEqual(self.r.emit(), [2])
        self.assertEqual(self.r.bundles[2], bytes([sync] * 3))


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
        self.assertEqual(data[:4], sb.ls_span(0, 0))    # asks whether the hook takes v2; an older one ignores it
        self.assertLessEqual(len(data) - 4, sb.LS_BURST)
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

    def test_two_byte_pads_every_one_changing_still_go_one_bundle_per_packet(self):
        f = sb.LsFeed(0, 6, 2, Clock(), 2)
        for fr in range(8):
            f.add(fr, sb.ls_row([(fr * 6 + i + 1) * 8 for i in range(6)], 2))     # 16-byte bundles
        got = sb.LsDownParser(6, 2)
        n = 0
        for r in range(4):
            self.assertEqual(f.feed(sb.ls_up(r, 0x0400, 0, 2)), [(r + 2, 0x0400)])
            data = f.out()
            self.assertLessEqual(len(data), sb.LS_BURST_MAX)
            n += len(got.feed(data))
            self.assertGreaterEqual(n, r + 1)

    def test_an_old_run_says_the_saturn_is_alive_and_silence_is_measured(self):
        clock = Clock()
        f = sb.LsFeed(1, 2, 3, clock)
        for r in range(6):
            self.feed(f, r)
            clock.t += 0.1
        self.assertFalse(f.keepalive)                   # a repeat of the latest run is no keepalive
        self.feed(f, 5, 0, sb.LS_STALL)
        self.assertFalse(f.keepalive)
        clock.t += 0.7
        self.assertEqual(self.feed(f, 4), [])            # the hook's keepalive: an old run, played nowhere
        self.assertTrue(f.keepalive)
        self.assertEqual(f.max_quiet, 0.0)               # silences before it (a boot) are not its regime
        clock.t += 0.4
        self.feed(f, 4)
        self.assertAlmostEqual(f.max_quiet, 0.4, places=6)
        self.assertEqual(f.last_rx, clock.t)

    def test_p1s_first_start_is_found_in_the_bundles_and_nothing_else_counts(self):
        f = sb.LsFeed(1, 3, 2, Clock())
        rows = [bytes([sb.LS_START_BIT, 0, 0]),          # before the delay: not a press
                bytes([0, sb.LS_START_BIT, 0]),          # P2's START
                bytes([sb.LS_SYNC[1], 0, 0]),            # a sync point
                bytes([0, 0, 0]), bytes([sb.LS_START_BIT | 0x10, 0, 0])]
        for fr, row in enumerate(rows[1:], 1):
            f.add(fr, row)
        self.assertIsNone(f.p1_start)                    # frame 0 is missing: nothing past it counts yet
        f.add(0, rows[0])
        self.assertEqual(f.p1_start, 4)

    def test_p1s_first_start_in_two_byte_pads(self):
        f = sb.LsFeed(0, 2, 1, Clock(), width=2)
        f.add(0, bytes(4))
        f.add(1, bytes([0xFF, 0xFF, 0, 0]))              # a sync point
        f.add(2, bytes([0xFF, 0xFE, 0, 0]))              # no pad in the port
        f.add(3, bytes([0, 0, sb.LS_START_BIT, 0]))      # P2's START
        self.assertIsNone(f.p1_start)
        f.add(4, bytes([sb.LS_START_BIT | 0x04, 0, 0, 0]))
        self.assertEqual(f.p1_start, 4)
        self.assertEqual(sb.game_seats("FIGHTERS MEGAMIX"), (2, sb.K_LOCKSTEP, 2, 6))

    def test_aux_counters_unwrap_and_hashes_pass_on(self):
        f = sb.LsFeed(0, 1, 4)
        self.feed(f, 0, 0, sb.LS_VALID | 17)
        self.feed(f, 1, 0, sb.LS_VALID | 60)
        self.feed(f, 5, 0, sb.LS_VALID | 2)
        self.assertEqual((f.hashes, f.aux["stalls"]), ([(0, 17)], 6))


class FeedV2(unittest.TestCase):
    """A hook whose packets start A6: it sends a run only when its pad changed or every few runs, holds 32 bundles,
    and takes a span for bundles that repeat the last one."""

    def feed(self, f, run, pad=0, info=0):
        return f.feed(sb.ls_up(run, pad, info, v2=True))

    def test_spans_carry_repeated_bundles_and_the_window_is_32(self):
        clock = Clock()
        f = sb.LsFeed(0, 2, 2, clock)
        for fr in range(60):
            f.add(fr, bytes([0, 0]) if fr < 20 or fr >= 22 else bytes([fr, 0]))
        self.assertEqual(f.out(), b"")                  # nothing before the Saturn's first packet
        self.assertEqual(self.feed(f, 0, 3), [(2, 3)])
        self.assertTrue(f.v2)
        self.assertEqual(f.queue, sb.LS_QUEUE2)
        got = sb.LsDownParser(2)
        rows = []
        for _ in range(20):
            clock.t += sb.LS_FIELD_S
            rows += got.feed(f.out())
        self.assertEqual(got.bad, 0)
        self.assertEqual([fr for fr, _ in rows], list(range(sb.LS_QUEUE2)))     # run 0 + 31
        self.assertEqual(rows[20][1], bytes([20, 0]))
        self.assertEqual(rows[25][1], bytes([0, 0]))
        self.assertLess(f.down_bytes, 30)               # spans, not 32 bundles of 4 bytes
        self.assertEqual(f.sent, sb.LS_QUEUE2)

    def test_the_budget_refills_by_time_not_by_packets(self):
        clock = Clock()
        f = sb.LsFeed(0, 2, 2, clock)
        for fr in range(40):
            f.add(fr, bytes([fr, fr]))                  # every pad changes: 6-byte bundles, no spans
        self.feed(f, 0)
        clock.t += 10.0
        first = f.out()
        self.assertLessEqual(len(first), sb.LS_BURST_MAX)
        for _ in range(5):
            self.feed(f, 0, 0, sb.LS_STALL)             # its packets earn nothing
        self.assertEqual(f.out(), b"")
        clock.t += sb.LS_FIELD_S
        self.assertEqual(len(f.out()), 12)              # one field: LS_BURST, two bundles

    def test_a_skipped_run_plays_the_pad_before_it(self):
        f = sb.LsFeed(0, 1, 4)
        self.assertEqual(self.feed(f, 0, 7), [(4, 7)])
        self.assertEqual(self.feed(f, 5, 7), [(5, 7), (6, 7), (7, 7), (8, 7), (9, 7)])
        self.assertEqual(self.feed(f, 6, 9), [(10, 9)])

    def test_a_late_bundle_on_a_slow_line_is_not_sent_again_but_a_lost_one_is(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(40):
            f.add(fr, bytes([fr]))
        self.feed(f, 0)
        clock.t += 1.0
        f.out()
        self.feed(f, 1, 0, sb.LS_STALL)                 # it waits for bundle 1, sent a second ago ...
        clock.t += 0.7
        self.feed(f, 2)                                 # ... which came: a 0.7 s round trip
        self.assertAlmostEqual(f.rtt, 0.7, places=3)
        f.out()                                         # bundles from here on are sent now
        self.feed(f, f.sent - 1, 0, sb.LS_STALL)
        r, sent = f.run, f.sent
        clock.t += 1.0                                  # more than LS_NAK_S, less than 2.5 round trips
        self.feed(f, r, 0, sb.LS_STALL)
        self.assertEqual((f.naks, f.sent), (0, sent))
        clock.t += 1.0
        self.feed(f, r, 0, sb.LS_STALL)
        self.assertEqual((f.naks, f.sent), (1, r))

    def test_an_rx_error_goes_back_at_once(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(40):
            f.add(fr, bytes([fr]))
        self.feed(f, 0)
        for _ in range(4):
            clock.t += 1.0
            f.out()
        self.feed(f, 3, 0, sb.LS_VALID | 1)            # rx errors (run 3 carries that count) 1
        self.feed(f, 7, 0, sb.LS_VALID | 2)            # ... 2: the count is the change since its first report
        self.assertEqual(f.aux["rx_bad"], 1)
        self.assertGreater(f.sent, 8)
        f.rtt = 10.0                                    # time alone would not go back for 25 s
        self.feed(f, 7, 0, sb.LS_STALL)
        self.assertEqual((f.naks, f.sent), (1, 7))
        f.out()
        self.feed(f, 7, 0, sb.LS_STALL)                 # the same error count does not go back twice
        self.assertEqual(f.naks, 1)

    def test_a_wait_measures_the_round_trip_and_asks_for_a_delay(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(200):
            f.add(fr, bytes([0]))
        for r in range(0, 120, 2):                      # 60 runs a second
            clock.t += 2 / 60.0
            self.feed(f, r)
            f.out()
        self.assertEqual(f.need, 0)                     # it never waited
        clock.t += 0.01
        self.feed(f, 120, 0, sb.LS_STALL)
        sent = f.sent_at[120]
        clock.t = sent + 0.3
        self.feed(f, 121)
        self.assertAlmostEqual(f.fps, 60.0, delta=2.0)
        self.assertEqual(f.need, int(-(-0.3 * f.fps // 1)) + sb.LS_DELAY_MARGIN + sb.LS_UPK - 1)


class RelayDelay(unittest.TestCase):
    def test_added_delay_repeats_the_last_bundle_and_drops_no_pad(self):
        r = sb.LsRelay(2, 1, Clock())
        r.lined_up = True
        self.assertEqual(r.emit(), [0])
        for fr in range(1, 4):
            r.put(0, fr, fr)
            r.put(1, fr, 0x10 + fr)
        self.assertEqual(r.emit(), [1, 2, 3])
        r.add_delay(2)
        r.put(0, 4, 4)
        r.put(1, 4, 0x14)
        self.assertEqual(r.emit(), [4, 5, 6])
        self.assertEqual([r.bundles[f] for f in (3, 4, 5, 6)],
                         [bytes([3, 0x13]), bytes([3, 0x13]), bytes([3, 0x13]), bytes([4, 0x14])])
        self.assertEqual((r.shift, r.pnext, r.next), (2, 5, 7))
        r.put(0, 4, 9)                                  # a pad frame already bundled is late
        self.assertEqual(r.late, 1)


def session_file(d, seats, delay=3, game=BOMBERMAN, pad=None):
    path = os.path.join(d, "session.json")
    with open(path, "w") as f:
        json.dump(dict({"game": "%08X" % game, "seats": seats, "delay": delay}, **({"pad": pad} if pad else {})), f)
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
                self.seats, self.width = seed >> 8 & 0xFF, seed & 0xFF
                self.session_seed = struct.unpack(">I", b[22:26])[0] if len(b) >= 26 else None
                self.down = sb.LsDownParser(self.seats, self.width)
                self.s.settimeout(0.02)
                return self.seats
            time.sleep(0.3)
        raise AssertionError("no lockstep START in %.0fs\n%s" % (secs, self.helper.log()[-3000:]))

    def run(self, n, pad, stall_s=0.033, secs=30):
        """Runs n frames; pad(run) is this console's pad. Returns how many runs had to wait."""
        stalls, end = 0, time.monotonic() + secs
        for _ in range(n):
            r = self.runs
            self.s.sendall(sb.ls_up(r, pad(r), 0, self.width))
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
                        self.s.sendall(sb.ls_up(r, pad(r), sb.LS_STALL, self.width))
                    if time.monotonic() > end:
                        raise AssertionError("run %d: no bundle\n%s" % (r, self.helper.log()[-3000:]))
            stalls += waited
            self.runs += 1
        return stalls


class LsSaturnV2(LsSaturn):
    """The Bomberman hook since A6: once the helper sent a span of 0, a run goes up when its pad changed, every 5th
    run or after a wait; a wait sends a stall packet, repeats it rarely, and ends with an info-0 packet for the same
    run. Until then it sends every run, as A5."""

    def run(self, n, pad, stall_s=0.5, secs=30):
        stalls, end = 0, time.monotonic() + secs
        for _ in range(n):
            r = self.runs
            p = pad(r)
            v2 = self.down.v2
            if not v2:
                self.s.sendall(sb.ls_up(r, p, sb.LS_VALID | 0x15 if r % 4 == 0 else 0, self.width))
            elif r == 0 or p != getattr(self, "up_pad", None) or r % 5 == 0 or getattr(self, "waited", False):
                info = sb.LS_VALID | 0x15 if r % 4 == 0 else 0     # a state hash: the host counts it a console
                self.s.sendall(sb.ls_up(r, p, info, self.width, v2=True))
                self.up_pad, self.waited = p, False
            waited, next_ask = False, 0.0
            while len(self.bundles) <= r:
                if time.monotonic() >= next_ask:
                    next_ask = time.monotonic() + (stall_s if v2 else 0.033)
                    self.s.sendall(sb.ls_up(r, p, sb.LS_STALL, self.width, v2=v2))
                    waited = True
                try:
                    data = self.s.recv(4096)
                    if not data:
                        raise AssertionError("helper hung up")
                    self.bundles += [b for _, b in self.down.feed(data)]
                except socket.timeout:
                    pass
                if time.monotonic() > end:
                    raise AssertionError("run %d: no bundle\n%s" % (r, self.helper.log()[-3000:]))
            if waited and v2:
                self.s.sendall(sb.ls_up(r, p, 0, self.width, v2=True))
                self.waited = True
            stalls += waited
            self.runs += 1
            time.sleep(1 / 60.0)
        return stalls


def pad_of(seat):
    return lambda r: (seat * 37 + r * 11) & 0x3F | (0x80 if r % 7 == seat else 0)


class SessionBase(test_e2e.LobbyE2E):
    distinct = False

    def players(self, names, delay=3, pad=None):
        path = session_file(self.dir, names, delay, pad=pad)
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


class SessionV2(SessionBase):
    def test_a_v2_hook_gets_spans_and_the_host_raises_the_delay_without_losing_a_pad(self):
        names = ["HOST", "SEAT2"]
        path = session_file(self.dir, names, 3)
        out = []
        for i, nm in enumerate(names):
            h = test_e2e.HelperProc("p%d" % i, self.dir, self.mm, self.stun, nm, ["--session", path] + self.lan,
                                    udp=self.ports[i])
            self.helpers.append(h)
            sat = LsSaturnV2(h)
            self.saturns.append(sat)
            out.append((h, sat))
        self.start_all(out)
        pads = [lambda r, i=i: ((r // 3) * 5 + i) & 0x3F for i in range(2)]      # a new pad every third run
        self.play(out, 240, pads)
        ref = out[0][1].bundles[:240]
        self.assertEqual(out[1][1].bundles[:240], ref)
        log = out[0][0].log()
        self.assertRegex(log, r"input delay 3 -> \d+ frames")
        def changes(seq):
            return [p for k, p in enumerate(seq) if k == 0 or p != seq[k - 1]]
        for i in range(2):                               # every pad a seat sent is played, in order, none dropped
            played = changes([row[i] for row in ref[3:]])
            sent = changes([pads[i](r) for r in range(240)])
            self.assertGreater(len(played), 30)
            self.assertEqual(played, sent[:len(played)])


class Session(SessionBase):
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

    def test_two_byte_pads_reach_every_seat_whole_with_one_session_seed(self):
        names = ["HOST", "SEAT2", "SEAT3", "SEAT4", "SEAT5", "SEAT6"]
        out = self.players(names, delay=4, pad=2)
        self.start_all(out)
        self.assertEqual({s.width for _, s in out}, {2})
        seeds = {s.session_seed for _, s in out}
        self.assertEqual(len(seeds), 1)
        self.assertNotIn(None, seeds)

        def pad16(seat):
            return lambda r: ((seat * 0x1357 + r * 0x0BB8) & 0xFFF8) | (0x8000 if r % 5 == seat % 5 else 0)
        self.play(out, 90, [pad16(i) for i in range(6)])
        ref = out[0][1].bundles[:90]
        for _, s in out[1:]:
            self.assertEqual(s.bundles[:90], ref)
        for r in range(90):
            self.assertEqual(ref[r], sb.ls_row([pad16(i)(r - 4) if r >= 4 else 0 for i in range(6)], 2), "frame %d" % r)
        self.assertIn("2-byte pads", out[0][0].log())

    def test_a_seat_whose_session_file_disagrees_on_the_pad_width_is_not_started(self):
        names = ["HOST", "SEAT2"]
        out = self.players(names, delay=2, pad=2)
        h2 = out[1][0]
        other = os.path.join(self.dir, "other.json")
        with open(other, "w") as f:
            json.dump({"game": "%08X" % BOMBERMAN, "seats": names, "delay": 2, "pad": 1}, f)
        h2.stop(signal.SIGKILL)
        h2b = test_e2e.HelperProc("p1b", self.dir, self.mm, self.stun, "SEAT2", ["--session", other] + self.lan,
                                  udp=self.ports[1])
        self.helpers.append(h2b)
        s2 = LsSaturn(h2b)
        self.saturns.append(s2)
        t = threading.Thread(target=lambda: out[0][1].start(20))
        t.start()
        with self.assertRaises(AssertionError):
            s2.start(6)
        t.join(25)
        self.assertIn("does not match our session file", h2b.log())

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
        self.assertIn("seat 3 (SEAT3): its helper silent", out[0][0].log())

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



class SaveSaturn(LsSaturn):
    """A switchboard on a disc that shares the host's save: SAVE_PUT after HELLO, SAVE? after START, before GO."""
    caps = LsSaturn.caps | sb.CAP_SAVE

    def __init__(self, helper, save, game=BOMBERMAN, title=b"SATURN BOMBERMAN"):
        self.my_save = save
        super().__init__(helper, game, title)

    def hello(self):
        out = super().hello()
        for off in range(0, max(1, len(self.my_save)), 100):
            piece = self.my_save[off:off + 100]
            t, _, _ = self.ask(sb.T_SAVE_PUT, struct.pack(">HH", len(self.my_save), off) + piece)
            assert t == sb.T_OK
        return out

    def start(self, secs=60):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            rows, tr = self.state()
            if rows is None and "start" in tr:
                self.shared = self.fetch()
                return super().start(5)
            time.sleep(0.3)
        raise AssertionError("no lockstep START in %.0fs\n%s" % (secs, self.helper.log()[-3000:]))

    def state(self, touched=True):
        if getattr(self, "_held", None) is not None:
            b, self._held = self._held, None
            return None, {"start": b}
        rows, tr = super().state(touched)
        if rows is None and "start" in tr and not hasattr(self, "shared"):
            self._held = tr["start"]
        return rows, tr

    def fetch(self):
        """The session's shared save, or None."""
        out, off = b"", 0
        while True:
            t, _, b = self.ask(sb.T_SAVE_Q, struct.pack(">H", off))
            assert t == sb.T_SAVE, t
            if not b[0]:
                return None
            total, at = struct.unpack(">HH", b[1:5])
            assert at == off
            out += b[5:]
            off = len(out)
            if off >= total:
                return out


class SharedSave(SessionBase):
    def save_players(self, names, saves, delay=2):
        path = session_file(self.dir, names, delay)
        out = []
        for i, nm in enumerate(names):
            h = test_e2e.HelperProc("p%d" % i, self.dir, self.mm, self.stun, nm, ["--session", path] + self.lan,
                                    udp=self.ports[i])
            self.helpers.append(h)
            s = SaveSaturn(h, saves[i])
            self.saturns.append(s)
            out.append((h, s))
        return out

    def test_every_console_gets_the_hosts_save_whatever_its_own(self):
        host = bytes(range(256)) * 5 + b"HOST"              # 1284 bytes: three LS_SAVE pieces, 13 SAVE frames
        out = self.save_players(["HOST", "SEAT2", "SEAT3"], [host, b"", b"SEAT3'S OWN SAVE" * 40])
        self.start_all(out)
        for _, s in out:
            self.assertEqual(s.shared, host)
        self.play(out, 20)
        self.assertIn("the host's save is here (1284 bytes)", out[1][0].log())

    def test_a_host_with_no_save_shares_none_and_every_console_plays_without_one(self):
        out = self.save_players(["HOST", "SEAT2"], [b"", b"SEAT2'S OWN" * 30])
        self.start_all(out)
        for _, s in out:
            self.assertEqual(s.shared, b"")


if __name__ == "__main__":
    unittest.main()
