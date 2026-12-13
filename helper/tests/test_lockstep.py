#!/usr/bin/env python3
"""Lockstep sessions: the Saturn byte codec, the host's relay, a seat's feed, and helpers playing one session.
/usr/bin/python3 -m unittest -v test_lockstep   (the e2e part starts real helpers: about a minute)"""

import collections
import json
import math
import os
import random
import re
import signal
import socket
import struct
import sys
import threading
import time
import types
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
        self.assertEqual(p.feed(stream[:5]) + p.feed(stream[5:]), [(1, 0x84, 0x41, None), (3, 0x2B, 0xC0, None)])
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
        self.assertEqual(p.feed(stream[:7]) + p.feed(stream[7:]), [(7, 0xF0F8, 0x41, None), (9, 0x8008, 0x80, None)])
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


class CheckParts(unittest.TestCase):
    """A hook built with LS_PARTS sends its check in four parts by run (state, fields per frame, a field count, the CD
    status) and says so in a wait's packets; the host's report names the part that differed first."""

    def test_a_waits_packet_says_parts_and_a_checks_value_never_does(self):
        f = sb.LsFeed(0, 2, 3, Clock(), 2)
        f.feed(sb.ls_up(0, 0, sb.LS_VALID | sb.LS_CAP_PARTS, 2, True, sb.LS_LEAD_NONE))
        self.assertFalse(f.parts)                       # a check of 1 at run 0
        f.feed(sb.ls_up(1, 0, sb.LS_STALL, 2, True, sb.LS_LEAD_NONE))
        self.assertFalse(f.parts)                       # an older hook's wait
        f.feed(sb.ls_up(1, 0, sb.LS_STALL | sb.LS_CAP_PARTS, 2, True, sb.LS_LEAD_NONE))
        self.assertTrue(f.parts)
        self.assertIn("checks in parts", f.hook_text())

    def relay(self):
        r = sb.LsRelay(2, 2, Clock())
        r.parts = True
        return r

    def both(self, r, frame, a, b):
        r.put_hash(0, frame, a)
        r.put_hash(1, frame, b)

    def test_the_first_differing_part_and_the_last_equal_check_before_it(self):
        r = self.relay()
        for f in (0, 4, 8, 12, 16, 20):                 # state fpf fields cd state fpf
            self.both(r, f, 3, 3)
        self.both(r, 24, 5, 6)                          # fields
        self.both(r, 32, 7, 8)                          # state
        self.assertEqual(r.desync, 2)
        self.assertEqual(r.first_desync, (24, {0: 5, 1: 6}))
        self.assertEqual(r.part_first, {"fields": (24, 8), "state": (32, 16)})
        self.assertIn("checks first differed: state 32 (equal at 16), fpf -, fields 24 (equal at 8); cd differed 0 "
                      "times", r.parts_text())

    def test_a_cd_status_that_differs_is_a_hint_not_a_desync(self):
        r = self.relay()
        self.both(r, 12, 1, 3)                          # cd
        self.both(r, 28, 1, 2)
        self.assertEqual((r.desync, r.first_desync, r.hints), (0, None, 2))
        self.assertIn("cd differed 2 times (first cd 12)", r.parts_text())
        old = sb.LsRelay(2, 2, Clock())                 # a hook with one check: run 12 is the state's
        self.both(old, 12, 1, 3)
        self.assertEqual((old.desync, old.hints, old.parts_text()), (1, 0, ""))

    def test_a_check_is_equal_only_once_every_console_has_sent_it(self):
        r = sb.LsRelay(3, 2, Clock())
        r.parts = True
        for s in range(3):
            r.put_hash(s, 0, 1)
        r.put_hash(0, 16, 1)
        r.put_hash(1, 16, 1)                            # the third console's check for 16 is not in yet
        r.put_hash(2, 32, 2)
        r.put_hash(0, 32, 1)
        self.assertEqual(r.part_first, {"state": (32, 0)})

    def test_the_host_takes_parts_from_its_own_saturn(self):
        ls = sb.Lockstep.__new__(sb.Lockstep)
        ls.feed = sb.LsFeed(0, 2, 3, Clock(), 2)
        ls.relay = self.relay()
        ls.relay.parts = False
        ls.host, ls.src, ls.left, ls.stats, ls.inputs = True, 0, False, {}, {}
        ls.L, ls.end_after = types.SimpleNamespace(clock=Clock()), None    # from_saturn's on_release reads L.clock()
        ls.pump = ls._emit = lambda: None
        ls.from_saturn(sb.ls_up(0, 0, sb.LS_STALL | sb.LS_CAP_PARTS, 2, True, sb.LS_LEAD_NONE))
        self.assertTrue(ls.relay.parts)


class LagProbe(unittest.TestCase):
    """--lag-probe: the hook's probe run in the drops slot (run % 8 == 6), the scenario's presses in our seat's pad,
    and R-F per press."""

    def feed(self):
        f = sb.LsFeed(0, 2, 3, Clock(), 2)
        f.feed(sb.ls_up(0, 0, sb.LS_STALL | sb.LS_CAP_PROBE, 2, True))
        return f

    def test_a_probe_hook_says_so_and_its_run_is_taken_from_the_drops_slot(self):
        f = self.feed()
        self.assertTrue(f.probe)
        f.feed(sb.ls_up(2, 0, sb.LS_VALID | 5, 2, True))           # drops, as ever
        f.feed(sb.ls_up(6, 0, sb.LS_VALID | 2, 2, True))           # the probe: changed 2 runs ago, at run 4
        f.feed(sb.ls_up(10, 0, sb.LS_VALID | 7, 2, True))          # drops again
        f.feed(sb.ls_up(14, 0, sb.LS_VALID | 10, 2, True))         # still run 4: not taken twice
        self.assertEqual(list(f.probe_runs), [4])
        self.assertEqual(f.aux["drops"], 2)
        for r in range(22, 134, 8):
            f.feed(sb.ls_up(r, 0, sb.LS_VALID | min(63, r - 4), 2, True))    # old: never a later change
        f.feed(sb.ls_up(134, 0, sb.LS_VALID | 4, 2, True))
        self.assertEqual(list(f.probe_runs), [4, 130])

    def test_a_slot_runs_report_after_its_wait_is_taken(self):
        f = self.feed()
        for r in range(1, 6):
            f.feed(sb.ls_up(r, 0, 0, 2, True))
        f.feed(sb.ls_up(6, 0, sb.LS_STALL | sb.LS_CAP_PROBE, 2, True))     # a wait in the pad read sends run 6 first
        f.feed(sb.ls_up(6, 0, sb.LS_CAP_PROBE, 2, True))
        f.feed(sb.ls_up(6, 0, sb.LS_VALID | 2, 2, True))                    # then the step its report
        self.assertEqual(list(f.probe_runs), [4])

    def test_without_the_probe_cap_the_slot_is_drops(self):
        f = sb.LsFeed(0, 2, 3, Clock(), 2)
        f.feed(sb.ls_up(0, 0, sb.LS_STALL, 2, True))
        f.feed(sb.ls_up(2, 0, sb.LS_VALID | 5, 2, True))
        f.feed(sb.ls_up(6, 0, sb.LS_VALID | 9, 2, True))
        self.assertEqual(list(f.probe_runs), [])
        self.assertEqual(f.aux["drops"], 4)

    def test_bombermans_preset_takes_the_menus_to_which_mode(self):
        """START, GAME MODE (A), down to BATTLE GAME, A: the presses then move BOMBER STADIUM's Which Mode? cursor
        (harness.py: the cursor 0x060C122C answers down from run 1900)."""
        p = sb.LagProbe("bomb", 1)
        self.assertEqual([p.bits(r, 0) for r in (1300, 1500, 1700, 1730, 1733)], [0x08, 0x04, 0x20, 0x04, 0])
        self.assertEqual(p.bits(1500, 1), 0)
        self.assertEqual(p.presses[0][:3], (2400, 0, 0x20))

    def test_presses_by_seat_and_R_minus_F(self):
        p = sb.LagProbe("wh,start=10,first=100,n=4,gap=50,seats=12", 2)
        self.assertEqual([x[:2] for x in p.presses], [(100, 0), (150, 1), (207, 0), (271, 1)])
        self.assertEqual(p.bits(11, 0), 0x0800)
        self.assertEqual(p.bits(11, 1), 0)
        self.assertEqual(p.bits(102, 0), 0x2000)
        self.assertEqual(p.bits(103, 0), 0)
        self.assertEqual(p.bits(151, 1), 0x1000)
        f = self.feed()
        f.probe_runs.extend([60, 100, 104, 106, 154, 212, 280])    # 60, 100: not after a press; 106: a second change
        f.run, f.aux["stalls"] = 100, 3
        p.update(f, 0, 0.0)
        f.run, f.aux["stalls"] = 500, 9
        self.assertTrue(p.update(f, 0, 60.0))
        d = p.summary(0)
        self.assertEqual(p.R, [104, 154, 212, 280])
        self.assertEqual(d["own"]["hist"], {"4": 1, "5": 1})
        self.assertEqual(d["peer"]["hist"], {"4": 1, "9": 1})
        self.assertEqual(d["extra"], {"6": 1})
        self.assertEqual(d["pauses_per_min"], 6.0)

    def test_a_press_goes_in_our_seats_pads_only(self):
        ls = sb.Lockstep.__new__(sb.Lockstep)
        ls.feed = self.feed()
        ls.width, ls.src, ls.ports, ls.relay = 2, 1, [0, 1], None
        ls.L = types.SimpleNamespace(clock=Clock())
        ls.probe = sb.LagProbe("wh,start=,first=10,n=2,gap=50,seats=12", 2)
        new = [(r + 3, 0x0004) for r in range(8, 64)] + [(64 + 3, 0xFFFF)]
        got = dict(ls._probe(new))
        self.assertEqual(got[10 + 3], 0x0004)                   # seat 1's press: not ours
        self.assertEqual(got[60 + 3], 0x1004)                   # seat 2's, held 3 runs
        self.assertEqual(got[62 + 3], 0x1004)
        self.assertEqual(got[63 + 3], 0x0004)
        self.assertEqual(got[64 + 3], 0xFFFF)                   # a sync pad stays one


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

    def test_death_tank_has_seven_lockstep_seats(self):
        self.assertEqual(sb.game_seats("DEATH TANK ZWEI"), (7, sb.K_LOCKSTEP, 2, 6))

    def test_fighting_vipers_is_a_two_seat_lockstep_title_that_waits_for_start(self):
        self.assertEqual(sb.game_seats("FIGHTING VIPERS"), (2, sb.K_LOCKSTEP, 2, 6))
        self.assertEqual(sb.game_seats("", 0x0C542E8C), (2, sb.K_LOCKSTEP, 2, 6))
        self.assertIsNone(sb.game_fixed_delay("FIGHTING VIPERS"))
        self.assertTrue(any(k in "FIGHTING VIPERS" for k in sb.TITLE_START))

    def test_virtua_fighter_2_is_a_two_seat_lockstep_title_that_waits_for_start(self):
        self.assertEqual(sb.game_seats("VIRTUA FIGHTER 2"), (2, sb.K_LOCKSTEP, 2, 6))
        self.assertEqual(sb.game_seats("", 0x6D6A0788), (2, sb.K_LOCKSTEP, 2, 6))
        self.assertIsNone(sb.game_fixed_delay("VIRTUA FIGHTER 2"))
        self.assertTrue(any(k in "VIRTUA FIGHTER 2" for k in sb.TITLE_START))

    def test_winter_heat_4p_is_a_four_seat_lockstep_title(self):
        d = sb.ROOM_FIXED_DELAY["WINTER HEAT 4P"]          # the table, not a copy of it (10 -> 8 -> 7 broke the copies)
        self.assertEqual(sb.game_seats("WINTER HEAT 4P"), (4, sb.K_LOCKSTEP, 2, d))    # starts at its fixed delay
        self.assertEqual(sb.game_seats("", 0x5AD43FB7), (4, sb.K_LOCKSTEP, 2, d))
        self.assertEqual((sb.game_fixed_delay("WINTER HEAT 4P"), sb.game_fixed_delay("", 0x5AD43FB7)), (d, d))
        self.assertEqual(sb.game_seats("WINTER HEAT"), (2, sb.K_RELAY, 1, 0))         # the XBAND build relays
        self.assertIsNone(sb.game_fixed_delay("WINTER HEAT"))
        self.assertTrue(any(k in "WINTER HEAT 4P" for k in sb.TITLE_START))
        self.assertFalse(any(k in "WINTER HEAT" for k in sb.TITLE_START))

    def test_die_hard_lockstep_is_its_own_title(self):
        self.assertEqual(sb.game_seats("DIE HARD ARCADE 2P"), (2, sb.K_LOCKSTEP, 2, 6))
        self.assertEqual(sb.game_seats("DIE HARD ARCADE"), (2, sb.K_RELAY, 1, 0))     # the XBAND build relays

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

    def test_the_budget_is_a_fifo_window_by_time_not_by_packets(self):
        clock = Clock()
        f = sb.LsFeed(0, 2, 2, clock)
        for fr in range(40):
            f.add(fr, bytes([fr, fr]))                  # every pad changes: 6-byte bundles, no spans
        self.feed(f, 0)
        clock.t += 10.0
        first = f.out()                                 # LS_RATE, a span for frame 0, frame 1, 2 bytes of frame 2
        self.assertEqual(len(first), 16)
        for _ in range(5):
            self.feed(f, 0, 0, sb.LS_STALL)             # its packets earn nothing
        self.assertEqual(f.out(), b"")
        clock.t += sb.LS_FIFO_WIN_S - 0.001
        self.assertEqual(f.out(), b"")                  # the whole window, however long since the last field
        clock.t += 0.002
        second = f.out()
        self.assertEqual(len(second), 16)               # frame 2's other 4 bytes first, then the window full again
        got = sb.LsDownParser(2)
        self.assertEqual([fr for fr, _ in got.feed(first + second)], [0, 1, 2, 3, 4])
        self.assertEqual(got.bad, 0)

    def test_a_hook_that_reads_twice_a_field_gets_its_16_bytes_in_half_the_window(self):
        """#20 B1 point 5 (R11 15:13Z): a hook built with LS_READ2 says LS_CAP_READ2 in a wait's packet; from then on its
        FIFO takes 16 bytes every LS_FIFO_WIN2_S. A hook that never says so keeps the whole window."""
        for read2 in (False, True):
            clock = Clock()
            f = sb.LsFeed(0, 2, 2, clock)
            for fr in range(40):
                f.add(fr, bytes([fr, fr]))
            self.feed(f, 0, 0, sb.LS_STALL | (sb.LS_CAP_READ2 if read2 else 0))
            self.assertEqual(f.read2, read2)
            clock.t += 10.0
            self.assertEqual(len(f.out()), 16)
            clock.t += sb.LS_FIFO_WIN2_S + 0.001
            self.assertEqual(len(f.out()), 16 if read2 else 0, read2)
        f.feed(sb.ls_up(1, 0, sb.LS_VALID | sb.LS_CAP_READ2, 1, True))
        self.assertTrue(f.read2)                        # a check's value never takes it away, nor says it
        g = sb.LsFeed(0, 2, 2, Clock())
        self.feed(g, 0, 0, sb.LS_VALID | sb.LS_CAP_READ2)
        self.assertFalse(g.read2)

    def read2_lost(self, win_fields):
        """Seven two-byte pads all changing, sent through a 14400 line (the other tests' 30 ms +-3 ms) into a hook that
        reads at both VBlank edges (0.15 and 0.85 field apart), at every phase: the most bytes any phase loses."""
        clock = Clock()
        seats = 7
        f = sb.LsFeed(0, seats, 6, clock, width=2)
        f.read2 = True
        f.win_s = lambda: win_fields * sb.LS_FIELD_S if win_fields else sb.LsFeed.win_s(f)
        for fr in range(300):
            f.add(fr, bytes((fr + s) & 0xFF for s in range(2 * seats)))
        sends, t0 = [], clock.t
        for run in range(300):
            f.feed(sb.ls_up(run, 0, 0, 2, v2=True, lead=0x20))
            for _ in range(17):
                clock.t += 0.001
                data = f.out()
                if data:
                    sends.append((clock.t, data))
        arrive, nxt = [], 0.0
        for i, (t, data) in enumerate(sends):
            late = ((i * 7919) % 7 - 3) / 1000.0
            for _ in data:
                nxt = max(nxt, t + 0.03 + late) + 10 / 14400.0
                arrive.append(nxt)
        worst = 0
        for phase in range(17):
            k, lost, n = 0, 0, 0
            while k < len(arrive):
                for r in (n, n + 0.15):
                    c = 0
                    while k < len(arrive) and arrive[k] <= t0 + phase / 1000.0 + r * sb.LS_FIELD_S:
                        c, k = c + 1, k + 1
                    lost += max(0, c - sb.LS_FIFO)
                n += 1
            worst = max(worst, lost)
        return worst

    def test_a_hook_that_reads_at_both_vblank_edges_never_overruns_at_its_window(self):
        """The longer gap between two VBlank-edge reads is 0.85 field: a window as long as the gap plus the jitter
        allowance the once-a-field window has (0.5 field) never overruns; 0.75 and 0.9 field do."""
        self.assertEqual(self.read2_lost(None), 0)
        self.assertGreater(self.read2_lost(0.75), 0)
        self.assertGreater(self.read2_lost(0.9), 0)

    def test_ten_busy_seats_never_overrun_a_fifo_read_once_a_field_at_14400(self):
        """The down stream through a 14400 modem (a byte every 10/14400 s, no flow control) into the hook's 16-byte FIFO,
        read once a field at any phase, the bytes up to 3 ms early or late on the way: no byte is lost, and every
        bundle still gets there."""
        clock = Clock()
        seats = 10
        f = sb.LsFeed(0, seats, 6, clock)
        rows, row = [], [0] * seats                     # each pad changes every 6-15 runs: ~7 changes a second
        for fr in range(400):
            row = [(fr & 0x3F) if (fr + 3 * s) % (6 + s) == 0 else row[s] for s in range(seats)]
            rows.append(bytes(row))
        for fr, row in enumerate(rows):
            f.add(fr, row)
        sends, t0 = [], clock.t
        for run in range(400):                          # a console that took a while to start: bundles wait for it
            if run % 50 == 0:
                clock.t += 0.3
            f.feed(sb.ls_up(run, 0, 0, v2=True, lead=0x20))
            for _ in range(17):
                clock.t += 0.001
                data = f.out()
                if data:
                    sends.append((clock.t, data))
        char = 10 / 14400.0
        arrive, nxt = [], 0.0
        for i, (t, data) in enumerate(sends):
            late = ((i * 7919) % 7 - 3) / 1000.0      # the DreamPi, its modem and the line: a few ms either way
            for b in data:
                nxt = max(nxt, t + 0.03 + late) + char
                arrive.append((nxt, b))
        for phase in range(0, 17, 2):
            read, lost, fifo, got = t0 + phase / 1000.0, 0, [], sb.LsDownParser(seats)
            k = 0
            out = []
            while k < len(arrive):
                read += sb.LS_FIELD_S
                while k < len(arrive) and arrive[k][0] <= read:
                    if len(fifo) >= 16:
                        lost += 1
                    else:
                        fifo.append(arrive[k][1])
                    k += 1
                out += got.feed(bytes(fifo))
                fifo = []
            self.assertEqual(lost, 0, "phase %d ms" % phase)
            self.assertEqual(got.bad, 0)
            self.assertEqual([r for _, r in out[:f.sent]], rows[:f.sent])
        self.assertGreaterEqual(f.sent, 390)

    def test_seven_two_byte_pads_all_changing_never_overrun_a_fifo_read_once_a_field(self):
        """Death Tank's largest bundle is 18 bytes: whole, it reaches a 16-byte FIFO between two reads a quarter of the
        time at 14400. Cut at the window, it crosses a read."""
        clock = Clock()
        seats = 7
        f = sb.LsFeed(0, seats, 6, clock, width=2)
        rows = [bytes((fr + s) & 0xFF for s in range(2 * seats)) for fr in range(300)]
        for fr, row in enumerate(rows):
            f.add(fr, row)
        sends, t0 = [], clock.t
        for run in range(300):
            f.feed(sb.ls_up(run, 0, 0, 2, v2=True, lead=0x20))
            for _ in range(17):
                clock.t += 0.001
                data = f.out()
                if data:
                    sends.append((clock.t, data))
        char = 10 / 14400.0
        arrive, nxt = [], 0.0
        for t, data in sends:
            for b in data:
                nxt = max(nxt, t + 0.03) + char
                arrive.append((nxt, b))
        for phase in range(0, 17, 2):
            read, lost, fifo, got, k, out = t0 + phase / 1000.0, 0, [], sb.LsDownParser(seats, 2), 0, []
            while k < len(arrive):
                read += sb.LS_FIELD_S
                while k < len(arrive) and arrive[k][0] <= read:
                    if len(fifo) >= 16:
                        lost += 1
                    else:
                        fifo.append(arrive[k][1])
                    k += 1
                out += got.feed(bytes(fifo))
                fifo = []
            self.assertEqual((lost, got.bad), (0, 0), "phase %d ms" % phase)
            self.assertEqual([r for _, r in out], rows[:len(out)])
        self.assertGreater(f.sent, 150)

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
        for _ in range(6):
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


class FeedV3(unittest.TestCase):
    """A hook that took LS_RATE: its packets start A4 and carry LEAD (fewest bundles held at a step since the last
    packet, and whether it sends every run); the helper asks for every run once the round trip is short."""

    def feed(self, f, run, pad=0, info=0, held=sb.LS_LEAD_NONE, every=False):
        return f.feed(sb.ls_up(run, pad, info, v2=True, lead=held | (sb.LS_LEAD_EVERY if every else 0)))

    def rates(self, data):
        out = []
        for k in range(len(data)):
            if data[k] == sb.LS_RATE and k + 3 < len(data) and sb.ls_chk(data[k + 1:k + 3]) == data[k + 3]:
                out.append(data[k + 2])
        return out

    def test_a_go_back_after_a_skipped_packet_ending_in_a9_is_taken(self):
        """The hooks take the byte after any A9 as RESET's second byte. A hook that lost a bundle skips the packets after
        it; when the last of them ends in A9 the go-back's first sync is swallowed, and every go-back after it is the
        same bytes: frozen for good (10-seat Bomberman 5780DD1F, both Beetle hooks at RESET's first state)."""
        x = next(v for v in range(256) if sb.ls_down(2, bytes([2]), bytes([v]))[-1] == sb.LS_RESET)
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(40):
            f.add(fr, bytes([1 if fr == 0 else 2 if fr == 1 else x]))
        f.feed(sb.ls_up(0, 0, 0, v2=True, lead=0 | sb.LS_LEAD_EVERY))
        f.rate_t = clock.t + 100
        first = f.out()
        self.assertEqual(f.sent, 3)
        hook = sb.LsDownParser(1)
        hook.feed(first[5:])                            # bundle 0 lost to an overrun: 1 and 2 are skipped
        for _ in range(3):
            clock.t += 3.0
            f.feed(sb.ls_up(0, 0, sb.LS_STALL, v2=True, lead=0 | sb.LS_LEAD_EVERY))
            hook.feed(f.out())
        self.assertGreater(hook.next, 0)
        self.assertEqual(hook.resets, 0)

    def test_the_parser_loses_the_sync_after_a_stray_a9_as_the_hooks_do(self):
        p = sb.LsDownParser(1)
        self.assertEqual(p.feed(bytes([0x11, sb.LS_RESET]) + sb.ls_down(0, b"\0", b"\x07")), [])
        self.assertEqual(p.feed(bytes([sb.LS_RESET, 0]) + sb.ls_down(0, b"\0", b"\x07")), [(0, b"\x07")])
        self.assertEqual(p.feed(sb.ls_reset()), [])
        self.assertEqual(p.resets, 1)

    def test_lead_and_rate_survive_the_codecs(self):
        p = sb.LsUpParser()
        stream = b"\x00" + sb.ls_up(3, 0x84, 0x41, v2=True, lead=0x27) + sb.ls_up(4, 0x10, 0, v2=True)
        self.assertEqual(p.feed(stream[:6]) + p.feed(stream[6:]), [(3, 0x84, 0x41, 0x27), (4, 0x10, 0, None)])
        d = sb.LsDownParser(2)
        rows = d.feed(sb.ls_down(0, bytes(2), bytes([1, 2])) + sb.ls_rate(1, 1) + sb.ls_down(1, bytes([1, 2]),
                                                                                           bytes([1, 3])))
        self.assertEqual((d.rate, d.bad, [fr for fr, _ in rows]), (1, 0, [0, 1]))
        self.assertEqual(d.feed(sb.ls_rate(7, 5)), [])  # not the next frame: not taken
        self.assertEqual(d.rate, 1)

    def test_a_v2_hook_is_asked_rarely_until_the_round_trip_is_short_then_every_run(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(300):
            f.add(fr, bytes([0]))
        f.feed(sb.ls_up(0, 0, 0, v2=True))
        clock.t += 0.1
        self.assertEqual(self.rates(f.out()), [sb.LS_UPK])   # round trip unknown: rare, as v2
        self.feed(f, 1, held=3)
        self.assertTrue(f.v3 and not f.every)
        clock.t += sb.LS_RATE_S
        self.assertEqual(self.rates(f.out()), [])       # it said it sends rarely: nothing to ask
        self.feed(f, 2, info=sb.LS_STALL, held=0)       # it waits for bundle 2 ...
        f.sent_at[2] = clock.t
        clock.t += 0.1
        self.feed(f, 2, held=sb.LS_LEAD_NONE)           # ... a 100 ms round trip
        self.assertEqual(f.waits, 1)
        self.assertEqual(f.need, int(-(-0.1 * max(f.fps, 1.0) // 1)) + sb.LS_DELAY_MARGIN + sb.LS_UPK - 1)
        clock.t += sb.LS_RATE_S
        self.assertEqual(self.rates(f.out()), [1])
        self.feed(f, 3, held=4, every=True)
        clock.t += sb.LS_RATE_S
        self.assertEqual(self.rates(f.out()), [])
        self.feed(f, 4, info=sb.LS_STALL, held=0, every=True)
        f.sent_at[4] = clock.t
        clock.t += 0.1
        self.feed(f, 4, every=True)
        self.assertEqual(f.need, int(-(-f.rtt * max(f.fps, 1.0) // 1)) + sb.LS_DELAY_MARGIN)   # no unchanged-pad wait

    def test_a_round_trip_that_fills_the_line_goes_back_to_rare_for_the_session(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(300):
            f.add(fr, bytes([0]))
        f.feed(sb.ls_up(0, 0, 0, v2=True))
        f.out()
        for r, rtt in enumerate((0.1, 2.0, 2.0, 2.0, 0.1), 1):
            self.feed(f, r, info=sb.LS_STALL, held=0, every=True)
            f.sent_at[r] = clock.t
            clock.t += rtt
            self.feed(f, r, every=True)
        self.assertTrue(f.slow_line)
        self.assertFalse(f.want_every())
        clock.t += sb.LS_RATE_S
        self.assertEqual(self.rates(f.out()), [sb.LS_UPK])

    def test_a_slower_spell_keeps_every_run_and_its_round_trip_does_not_outlive_it(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(300):
            f.add(fr, bytes([0]))
        f.feed(sb.ls_up(0, 0, 0, v2=True))
        f.out()
        f.fps, f.fps_mark = 60.0, (clock.t + 1e6, 0)  # held at 60 runs a second

        def wait(r, rtt):
            self.feed(f, r, info=sb.LS_STALL, held=0, every=True)
            f.sent_at[r] = clock.t
            clock.t += rtt
            self.feed(f, r, every=True)
        for r, rtt in enumerate((0.1, 0.1, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5), 1):
            wait(r, rtt)                                # (the first 1 s of it a spike: LS_SPIKE_S)
        self.assertGreater(f.rtt, sb.LS_FAST_RTT)       # smoothed: past the threshold, but the line was fast once
        self.assertTrue(f.want_every())
        clock.t += sb.LS_RTT_STALE_S                    # the spell is over; the next wait is 0.1 s again
        wait(9, 0.1)
        self.assertAlmostEqual(f.rtt, 0.1, places=3)
        self.assertLessEqual(f.need, 7 + sb.LS_DELAY_MARGIN)
        wait(10, 0.14)                                  # within a burst: smoothed, not taken whole
        self.assertAlmostEqual(f.rtt, 0.108, places=3)
        wait(11, 0.4)                                   # a spike (past LS_SPIKE_X): not the line
        self.assertAlmostEqual(f.rtt, 0.108, places=3)

    def test_an_older_v2_hook_is_asked_a_few_times_then_only_now_and_then(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(300):
            f.add(fr, bytes([0]))
        f.feed(sb.ls_up(0, 0, 0, v2=True))
        n = 0
        for _ in range(4 * sb.LS_RATE_TRIES):
            clock.t += sb.LS_RATE_S
            n += len(self.rates(f.out()))
        self.assertEqual(n, sb.LS_RATE_TRIES + 2)       # 16 s: 8 quick asks, then one every LS_RATE_SLOW_S
        self.assertFalse(f.v3)
        self.assertIsNone(f.link()["held"])

    def test_a_hook_that_lost_every_quick_ask_still_goes_every_run(self):
        clock = Clock()
        f = sb.LsFeed(0, 1, 2, clock)
        for fr in range(600):
            f.add(fr, bytes([0]))
        f.feed(sb.ls_up(0, 0, 0, v2=True))
        f.fast = True                                   # a short round trip: it should send every run
        for _ in range(sb.LS_RATE_TRIES):               # every quick ask lost (an overrun while the game boots)
            clock.t += sb.LS_RATE_S
            f.out()
        clock.t += sb.LS_RATE_SLOW_S
        got = self.rates(f.out())
        self.assertEqual(len(got), 1)
        f.feed(sb.ls_up(1, 0, 0, lead=sb.LS_LEAD_EVERY | 3))
        self.assertTrue(f.v3 and f.every)

    @staticmethod
    def busy(fr, seats):
        """Every 2-byte pad changes every frame (A held, the rest moving): 4 + 2 x seats bytes a bundle."""
        return b"".join((((fr * (s + 3)) & 0x7F) | 0x0400).to_bytes(2, "big") for s in range(seats))

    def test_a_menu_at_30_runs_a_second_builds_its_lead_with_the_window_read_once_a_field(self):
        """#38: Winter Heat's menus, three busy seats (10-byte bundles), one run every 2 fields, out() once a field.
        Whole bundles only, one fits a 16-byte window: one bundle per 2 fields is the menu's own pace, so the lead
        never builds and every late field is a stall. Cut at the window, the stream fills it and the lead reaches
        the delay."""
        clock = Clock()
        seats, delay = 3, 6
        f = sb.LsFeed(0, seats, delay, clock, width=2)
        for fr in range(delay):
            f.add(fr, self.busy(fr, seats))
        leads = []
        for field in range(600):
            if field % 2 == 0:
                run = field // 2
                f.feed(sb.ls_up(run, 0, 0, 2, lead=sb.LS_LEAD_NONE))
                f.add(run + delay, self.busy(run + delay, seats))
                if field >= 200:
                    leads.append(f.sent - run)
            data = f.out()
            self.assertLessEqual(len(data), sb.LS_FIFO)
            clock.t += sb.LS_FIELD_S
        self.assertEqual(min(leads), delay)

    def stream(self, f, clock, seats, delay, runs, info_last=0):
        """A hook that sends every run at 60 runs a second, four busy seats: more than the window carries, so the
        helper is behind when it stops."""
        for fr in range(delay):
            f.add(fr, self.busy(fr, seats))
        for run in range(runs):
            f.feed(sb.ls_up(run, 0, info_last if run == runs - 1 else 0, 2,
                            lead=sb.LS_LEAD_NONE | sb.LS_LEAD_EVERY))
            f.add(run + delay, self.busy(run + delay, seats))
            f.out()
            clock.t += sb.LS_FIELD_S

    def test_a_hook_gone_quiet_is_loading_and_is_not_streamed_ahead(self):
        """#38: the game loads (no step, no FIFO read) with bundles still to send. A real NetLink holds what the FIFO
        cannot take, so all of it would arrive late after the load, ahead of what the game then needs: once the hook
        is quiet past a run's gap, nothing more goes until it sends again."""
        clock = Clock()
        f = sb.LsFeed(0, 4, 20, clock, width=2)
        self.stream(f, clock, 4, 20, 200)
        self.assertLess(f.sent, f.have)                 # bundles still to send when the load starts
        quiet_t, d0, late = clock.t, f.down_bytes, 0
        for k in range(120):                            # two seconds of load
            n = len(f.out())
            if clock.t - quiet_t >= 0.2:
                late += n
            clock.t += sb.LS_FIELD_S
        self.assertEqual(late, 0)
        self.assertLessEqual(f.down_bytes - d0, 5 * sb.LS_FIFO)
        # the load is from its last packet on: a wait that spans it measures no round trip (#34)
        self.assertAlmostEqual(f.load_t, quiet_t - sb.LS_FIELD_S)
        f.feed(sb.ls_up(200, 0, 0, 2, lead=sb.LS_LEAD_NONE | sb.LS_LEAD_EVERY))
        self.assertEqual(len(f.out()), sb.LS_FIFO)      # its next step: the stream goes on at once

    def test_a_hook_waiting_for_a_bundle_is_reading_its_fifo_and_is_fed(self):
        """A wait sends its stall packet once, then only every ~0.5 s: that silence is no load."""
        clock = Clock()
        f = sb.LsFeed(0, 4, 20, clock, width=2)
        self.stream(f, clock, 4, 20, 200, info_last=sb.LS_STALL)
        d0 = f.down_bytes
        for k in range(30):
            f.out()
            clock.t += sb.LS_FIELD_S
        self.assertGreater(f.down_bytes - d0, 10 * sb.LS_FIFO)

    def test_lead_is_the_fewest_held_over_the_last_window_and_none_is_no_sample(self):
        f = sb.LsFeed(0, 1, 2, Clock())
        self.feed(f, 0, held=9)
        for r in range(1, sb.LS_LOWER_RUNS):
            self.feed(f, r, held=sb.LS_LEAD_NONE if r == 50 else 7 if r == 40 else 9)
        self.assertIsNone(f.spare())                    # not yet a whole window
        self.feed(f, sb.LS_LOWER_RUNS, held=9)
        self.assertEqual(f.spare(), (7, 0))
        for r in range(sb.LS_LOWER_RUNS + 1, sb.LS_LOWER_RUNS + 60):
            self.feed(f, r, held=9)
        self.assertEqual(f.spare(), (9, 59))            # the 7 at run 40 has left the window
        self.assertEqual(f.link()["held"], 9)


class RelayLower(unittest.TestCase):
    def relay(self):
        r = sb.LsRelay(2, 6, Clock())
        r.lined_up = True
        return r

    def play(self, r, pads, frm, to):
        for fr in range(frm, to):
            for s in (0, 1):
                r.put(s, fr, pads[s](fr))
        return r.emit()

    def test_a_lower_delay_leaves_out_only_pad_frames_equal_to_the_bundle_before(self):
        r = self.relay()
        pads = [lambda fr: (fr // 4) & 0x3F, lambda fr: 0x10 if fr % 9 < 3 else 0]
        self.play(r, pads, 6, 40)
        r.add_delay(-3)
        self.assertEqual(r.delay_now(), 3)
        self.play(r, pads, 40, 120)
        self.assertEqual((r.lower, r.shift), (0, -3))
        rows = [r.bundles[f] for f in range(r.next)]
        self.assertEqual(len(rows), r.next)
        played = [b for k, b in enumerate(rows) if k == 0 or b != rows[k - 1]]
        sent = [sb.ls_row([pads[0](fr), pads[1](fr)], 1) for fr in range(6, r.pnext)]
        sent = [bytes(2)] + [b for k, b in enumerate(sent) if k == 0 or b != sent[k - 1]]
        self.assertEqual(played, sent)                  # every change of every pad, in order: none lost
        self.assertEqual(r.next, r.pnext - 3)

    def test_raising_and_lowering_cancel_and_a_lowering_waits_for_a_repeat(self):
        r = self.relay()
        r.add_delay(2)
        r.add_delay(-3)
        self.assertEqual((r.repeat, r.lower, r.delay_now()), (0, 1, 5))
        r.add_delay(4)
        self.assertEqual((r.repeat, r.lower, r.delay_now()), (3, 0, 9))
        pads = [lambda fr: fr & 0x3F, lambda fr: (fr * 3) & 0x3F]   # every frame changes
        r.add_delay(-5)
        self.play(r, pads, 6, 30)
        self.assertEqual((r.lower, r.shift), (2, 0))    # no two equal frames: nothing more is left out
        self.assertEqual(r.changed, 0)


class AdaptDelay(unittest.TestCase):
    """The host's choice of delay from every console's link (LsFeed.link)."""

    def ls(self, delay=6):
        clock = Clock()
        L = type("L", (), {"clock": clock})()
        ls = sb.Lockstep.__new__(sb.Lockstep)
        ls.L, ls.sid, ls.delay, ls.src, ls.srcs, ls.seats = L, 1, delay, None, ["A", "B"], 2
        ls.relay, ls.feed = sb.LsRelay(2, delay, clock), None
        ls.relay.consoles = {0, 1}
        ls.relay.lined_up = True
        ls.links_of, ls.asked, ls.lowered = {}, {}, None
        ls.lower_after, ls.backoff = 0.0, sb.LS_LOWER_BACKOFF_S[0]
        ls.rcfg, ls.cfg = None, None
        ls.dmode, ls.fixed, ls.t_first = sb.DM_ADAPTIVE, None, clock.t
        ls.game_fixed, ls.game_capped = None, False
        ls.stats, ls.stall_hist, ls.paced, ls.need_hist, ls.last_hist = {}, {}, None, {}, {}
        return ls, clock

    def link(self, need=0, waits=0, wait_run=0, held=None, held_from=0):
        return dict(queue=sb.LS_QUEUE2, need=need, waits=waits, wait_run=wait_run, held=held, held_from=held_from)

    def test_an_ask_is_taken_once_and_a_lowering_follows_whole_windows_of_lead(self):
        ls, clock = self.ls()
        r = ls.relay
        ls.links_of = {0: self.link(14, 1), 1: self.link(9, 3)}
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 14)
        r.repeat, r.shift, r.changed = 0, 8, 100
        ls.links_of = {0: self.link(14, 1, held=9, held_from=100), 1: self.link(9, 3, held=6, held_from=500)}
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 14)             # A's window still has runs from before frame 100 + 32
        ls.links_of[0]["held_from"] = 140
        r.next = r.pnext = sb.LS_FLOOR_RUNS             # (the asks' waits were that long ago: they lapsed)
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 14 - (6 - 1 - sb.LS_LOWER_SPARE))
        self.assertEqual(ls.lowered[1], 4)
        r.lower, r.shift = 0, 4                         # (made)
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 10)             # the same asks, not new: no raise back to 14

    def test_a_wait_after_a_lowering_puts_it_back_and_the_next_waits_longer(self):
        ls, clock = self.ls(10)
        r = ls.relay
        r.next = r.pnext = 500
        ls.links_of = {0: self.link(2, 1, held=8, held_from=600), 1: self.link(2, 1, held=8, held_from=600)}
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.lowered), (10 - 6, (500, 6)))
        r.lower, r.shift, r.changed = 0, -6, 505
        ls.links_of[1].update(waits=2, wait_run=520, need=2)    # B waited after it: back to 10, not just its ask
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 10)
        self.assertEqual(ls.lower_after, clock.t + sb.LS_LOWER_BACKOFF_S[0])
        r.repeat, r.shift, r.changed = 0, 0, 505
        for s in (0, 1):
            ls.links_of[s].update(held=8, held_from=1000)
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 10)             # not before the backoff
        clock.t = ls.lower_after
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 4)
        self.assertEqual(ls.backoff, 2 * sb.LS_LOWER_BACKOFF_S[0])
        r.lower, r.shift, r.changed = 0, -6, 1005       # that one held: the next lowering resets the backoff
        for s in (0, 1):
            ls.links_of[s].update(held=4, held_from=1100)
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.backoff), (2, sb.LS_LOWER_BACKOFF_S[0]))

    def test_a_lowering_a_whole_window_held_is_not_put_back_by_a_later_wait(self):
        ls, clock = self.ls(10)
        r = ls.relay
        r.next = r.pnext = 500
        ls.links_of = {0: self.link(2, 1, held=8, held_from=600), 1: self.link(2, 1, held=8, held_from=600)}
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.lowered), (4, (500, 6)))
        r.lower, r.shift, r.changed = 0, -6, 505
        for x in (0, 1):
            ls.links_of[x].update(held=2)               # (nothing more to take)
        r.next = r.pnext = 500 + sb.LS_LOWER_RUNS       # a whole window, no wait: it held
        ls._adapt_delay()
        self.assertIsNone(ls.lowered)
        ls.links_of[1].update(waits=2, wait_run=900, need=5)    # a later wait asks for its own need, not 10
        r.next = r.pnext = 905
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 5)

    def test_a_watchers_ask_never_moves_the_players_delay(self):
        ls, clock = self.ls(10)
        r = ls.relay
        r.consoles = {0, 1, 2}                          # source 2 watches: no port plays it
        ls.links_of = {0: self.link(9, 1), 1: self.link(9, 1), 2: self.link(18 + sb.LS_DELAY_MARGIN, 1)}   # 300 ms
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 10)
        ls.links_of[1] = self.link(13, 2)               # a player's ask still raises it
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 13)
        r.repeat, r.shift, r.changed = 0, 3, 100       # (made)
        ls.links_of[2] = self.link(25, 2, held=0, held_from=900)   # nor does a watcher's wait or LEAD hold it
        for s in (0, 1):
            ls.links_of[s].update(held=8, held_from=900)
        ls._adapt_delay()
        r.next = r.pnext = sb.LS_FLOOR_RUNS + 100       # (the players' asks lapsed)
        ls._adapt_delay()
        self.assertLess(r.delay_now(), 13)

    def test_an_older_seat_without_lead_is_never_lowered(self):
        ls, clock = self.ls(12)
        ls.links_of = {0: self.link(9, 1, held=20, held_from=900),
                       1: dict(self.link(9), waits=None)}       # an older helper: no LEAD, every ask taken
        ls._adapt_delay()
        self.assertEqual(ls.relay.delay_now(), 12)



class DelayTuning(unittest.TestCase):
    """The delay's measurements: a slow line is three slow round trips in a row and is fast again after five fast
    ones; a wait that spans a load is no round trip; a console faster than the session (it stalls while another sets
    the pace) does not move the delay, its round trip without the margin is the floor of a lowering."""

    def feed(self):
        clock = Clock()
        f = sb.LsFeed(0, 2, 6, clock)
        f.every, f.fps, f.v2 = True, 60.0, True
        return f, clock

    def wait_once(self, f, clock, run, rtt):
        f.sent_at[run] = clock.t
        f.waiting = run
        clock.t += rtt
        f._waited(clock.t)

    def test_one_slow_round_trip_is_not_a_slow_line(self):
        f, clock = self.feed()
        self.wait_once(f, clock, 10, 0.9)               # one sample taken during a host stall
        self.wait_once(f, clock, 11, 0.05)
        self.assertFalse(f.slow_line)

    def test_a_slow_line_is_fast_again_after_fast_round_trips(self):
        f, clock = self.feed()
        for r in range(10, 10 + sb.LS_SLOW_SAMPLES):
            self.wait_once(f, clock, r, 0.9)
        self.assertTrue(f.slow_line)
        for r in range(20, 20 + sb.LS_FAST_SAMPLES - 1):
            self.wait_once(f, clock, r, 0.05)
        self.assertTrue(f.slow_line)
        self.wait_once(f, clock, 40, 0.05)
        self.assertFalse(f.slow_line)

    def test_a_spikes_waits_leave_the_round_trip_and_a_spell_moves_it(self):
        """#34 review C: a 250 ms spike's waits come one after another; smoothed in, they took a 106 ms line's round
        trip to the spike (and its ask to 18), and with the delay then covering the line, no other wait brought it
        back. A spell past LS_SPIKE_S is the line."""
        f, clock = self.feed()
        for r in range(5):
            self.wait_once(f, clock, r, 0.106)
        need = f.need
        for r in range(10, 18):                         # a spike: 8 waits of 250 ms ending within 0.3 s
            f.sent_at[r], f.waiting = clock.t - 0.25, r
            f._waited(clock.t)
            clock.t += 0.04
        self.assertEqual(f.need, need)
        self.assertEqual(f.waits, 13)                   # each still a wait (it puts a lowering back)
        clock.t += 20.0
        for r in range(20, 40):                         # a spell: 0.3 s round trips for 3 s
            self.wait_once(f, clock, r, 0.3)
            clock.t += 0.05
        self.assertGreater(f.need, 15)

    def test_a_wait_spanning_a_go_back_asks_for_nothing(self):
        f, clock = self.feed()
        self.wait_once(f, clock, 5, 0.05)
        need = f.need
        f.run, f.sent = 20, 25
        f.sent_at[20] = clock.t - 1.0                   # sent long ago: the go-back below re-sends from 20
        f.waiting = 20
        f.feed(sb.ls_up(20, 0, sb.LS_STALL, 1, v2=True))   # a stall on a run already sent: a go-back
        self.assertEqual(f.naks, 1)
        clock.t += 2.0                                  # the Saturn was loading
        f.spike = (clock.t - 3.0, clock.t - 0.1)        # (amid a slow spell: past LS_SPIKE_S, no spike)
        f._waited(clock.t)
        self.assertEqual(f.need, need)

    def test_an_old_run_keepalive_marks_a_load(self):
        f, clock = self.feed()
        f.run = 100
        f.sent_at[101] = clock.t
        clock.t += 0.1
        f.feed(sb.ls_up(90, 0, 0, 1, v2=True))          # an old run: the hook keeps the line alive while it loads
        f.waiting = 101
        clock.t += 2.0
        need = f.need
        f._waited(clock.t)
        self.assertEqual(f.need, need)


class DelayLoop(unittest.TestCase):
    """A seat's ask covers the whole loop its pad makes: from its helper getting its pad for run n, through the host and
    back, to the end of its Saturn's wait on the bundle that plays it (n + delay). Timed from the bundle's send alone it
    covered only the modem leg, so a long internet path rode on the margin (#20)."""

    def seat(self):
        """Seat 2 of 2 at delay 4, 60 runs a second, an A5 hook: frames 0-3 are idle pads (none of ours in them)."""
        clock = Clock()
        f = sb.LsFeed(1, 2, 4, clock)
        f.fps, f.fps_mark = 60.0, (clock.t + 1e6, 0)   # held at 60 runs a second
        for fr in range(4):
            f.add(fr, bytes(2), fr, 0.0)
        return f, clock

    def run_to_wait(self, f, clock, load=False):
        """Runs 0-3 (run 0's pad plays at frame 4), then the Saturn waits on frame 4. load: it loaded meanwhile (an old
        run's keepalive)."""
        for r in range(4):
            f.feed(sb.ls_up(r, 0x10, 0))
            f.out()
            clock.t += 1 / 60.0
        if load:
            f.feed(sb.ls_up(1, 0, 0))                   # an old run: the hook keeps the line alive through a load
        f.feed(sb.ls_up(4, 0x10, sb.LS_STALL))
        self.assertEqual(f.waiting, 4)

    def end_wait(self, f, clock, modem):
        clock.t = f.sent_at[4] + modem
        f.feed(sb.ls_up(5, 0x10, 0))                    # an A5 hook says the wait ended with its next run
        self.assertEqual(f.waits, 1)

    def test_a_long_internet_leg_is_in_the_ask(self):
        f, clock = self.seat()
        t_pad = clock.t
        self.run_to_wait(f, clock)
        clock.t = t_pad + 0.150                         # the bundle playing run 0's pad comes back 150 ms on
        f.add(4, bytes([0, 0x10]), 4, 0.0)
        f.out()
        self.end_wait(f, clock, 0.055)                  # a short modem leg
        self.assertAlmostEqual(f.rtt, 0.055, places=6)  # the modem's own round trip is still the modem's ...
        self.assertTrue(f.fast and not f.slow_line)     # ... so the line's pace and go-backs are as before
        self.assertAlmostEqual(f.nak_after(), sb.LS_NAK_S)
        # 0.205 s x 60 = 12.3 frames: 13 + 3. Timed from the send alone: 0.055 x 60 = 3.3: 4 + 3
        self.assertEqual(f.need, 13 + sb.LS_DELAY_MARGIN)

    def test_its_lead_on_the_session_is_not_in_the_ask(self):
        f, clock = self.seat()
        t_pad = clock.t
        self.run_to_wait(f, clock)
        clock.t = t_pad + 0.150                         # 100 ms of the 150 its pad waited at the host for the others'
        f.add(4, bytes([0, 0x10]), 4, 0.100)
        f.out()
        self.end_wait(f, clock, 0.055)
        self.assertEqual(f.need, 7 + sb.LS_DELAY_MARGIN)    # 0.105 s x 60 = 6.3 frames

    def test_with_an_older_host_it_asks_for_its_modem_leg_as_before(self):
        f, clock = self.seat()
        t_pad = clock.t
        self.run_to_wait(f, clock)
        clock.t = t_pad + 0.150
        f.add(4, bytes([0, 0x10]))                      # no pad frame, no lead
        f.out()
        self.end_wait(f, clock, 0.055)
        self.assertIsNone(f.loop)
        self.assertEqual(f.need, 4 + sb.LS_DELAY_MARGIN)

    def test_a_short_path_asks_what_it_did(self):
        f, clock = self.seat()
        f.feed(sb.ls_up(0, 0x10, 0))
        f.add(4, bytes([0, 0x10]), 4, 0.0)              # the bundle playing run 0's pad is back at once ...
        f.credit = 64
        f.out()                                         # ... and sent at once
        sent = f.sent_at[4]
        clock.t += 1 / 60.0
        for r in range(1, 4):
            f.feed(sb.ls_up(r, 0x10, 0))
            f.out()
            clock.t += 1 / 60.0
        f.feed(sb.ls_up(4, 0x10, sb.LS_STALL))
        self.assertEqual(f.sent_at[4], sent)
        self.end_wait(f, clock, 0.105)                  # the modem alone makes it wait
        self.assertEqual(f.need, int(-(-f.rtt * 60.0 // 1)) + sb.LS_DELAY_MARGIN)
        self.assertEqual(f.need, 7 + sb.LS_DELAY_MARGIN)    # 0.105 s x 60 = 6.3 frames

    def test_a_loop_that_spans_a_load_asks_only_for_its_modem_leg(self):
        f, clock = self.seat()
        t_pad = clock.t
        self.run_to_wait(f, clock, load=True)
        clock.t = t_pad + 2.0                           # the bundle comes 2 s on: the Saturn was loading, not the line
        f.add(4, bytes([0, 0x10]), 4, 0.0)
        f.out()
        self.end_wait(f, clock, 0.055)
        self.assertEqual(f.need, 4 + sb.LS_DELAY_MARGIN)
        self.assertIsNone(f.loop)

    def play(self, f, clock, runs, legs, sched, delay=20):
        """Runs `runs` at 60 a second at `delay`: each run's pad in, and the bundle that plays it back legs(r) s later
        with no lead (the host's last pad in)."""
        for r in runs:
            f.feed(sb.ls_up(r, 0x10, 0))
            sched[r + delay] = clock.t + legs(r)
            for fr in sorted(k for k, t in sched.items() if t <= clock.t):
                f.add(fr, bytes([0, 0x10]), fr, 0.0)
                del sched[fr]
            f.out()
            clock.t += 1 / 60.0

    def test_a_wait_does_not_ratchet_the_ask_past_the_loop(self):
        """A wait happens only on a bundle later than the delay covers, so a loop timed on waits alone is always the
        delay or more: each wait asked for the delay plus the margin and the delay climbed to the cap. The ask takes
        a high share of every bundle's loop instead."""
        clock = Clock()
        f = sb.LsFeed(1, 2, 20, clock)
        f.fps, f.fps_mark = 60.0, (clock.t + 1e6, 0)
        f.credit, f.burst_max = 10 ** 6, 10 ** 6
        for fr in range(20):
            f.add(fr, bytes(2), fr, 0.0)
        f.rtt = 0.05
        sched = {}
        self.play(f, clock, range(0, 300), lambda r: 0.095, sched)     # 95 ms back from the host, every bundle
        self.play(f, clock, [300], lambda r: 0.500, sched)             # then one 500 ms spike: the Saturn waits on 320
        self.play(f, clock, range(301, 320), lambda r: 0.095, sched)
        f.feed(sb.ls_up(320, 0x10, sb.LS_STALL))
        clock.t = sched.pop(320)
        f.add(320, bytes([0, 0x10]), 320, 0.0)
        f.out()
        clock.t += 0.05
        f.feed(sb.ls_up(321, 0x10, 0))
        self.assertEqual(f.waits, 1)
        self.assertEqual(f.need, 9 + sb.LS_DELAY_MARGIN)   # (0.095 + 0.05) x 60 = 8.7 frames, not the spike's 33

    def test_the_host_knows_the_pad_frame_each_bundle_plays(self):
        r = sb.LsRelay(2, 1, Clock())
        r.lined_up = True
        r.emit()
        for fr in range(1, 4):
            r.put(0, fr, fr)
            r.put(1, fr, 0x10 + fr)
        r.emit()
        r.add_delay(2)
        r.put(0, 4, 4)
        r.put(1, 4, 0x14)
        r.emit()                                        # frames 4 and 5 repeat 3, whose pads are pad frame 3's
        self.assertEqual([r.pframes[f] for f in range(7)], [0, 1, 2, 3, 3, 3, 4])

    def test_a_seat_takes_the_pad_frames_and_its_lead_from_the_bundles_trailer(self):
        ls = sb.Lockstep.__new__(sb.Lockstep)
        ls.host, ls.host_hid, ls.sid, ls.seats, ls.width = False, "H", 7, 2, 1
        ls.host_next, ls.host_pnext, ls.solo = 0, None, False
        ls.feed = sb.LsFeed(1, 2, 4, Clock())
        ls.pump = lambda: None
        p = type("P", (), {"hid": "H"})()

        def bundle(first, n, pnext, leads):
            return struct.pack(">IIBB", 7, first, n, 2) + bytes(2 * n) + struct.pack(">I", pnext) + b"".join(
                struct.pack(">H", x) for x in leads)
        ls._on_bundle(p, bundle(0, 6, 4, [0xFFFF, 0xFFFF, 0, 5, 10, 15]))     # 2 frames of delay added
        self.assertEqual([ls.feed.pframe[f] for f in range(2, 6)], [0, 1, 2, 3])
        self.assertEqual([ls.feed.lead[f] for f in range(2, 6)], [0.0, 0.005, 0.01, 0.015])
        self.assertNotIn(0, ls.feed.pframe)             # no lead known: no loop on it
        ls._on_bundle(p, bundle(4, 3, 4, [99, 99, 20]))     # a third frame added
        self.assertEqual([ls.feed.pframe[f] for f in range(4, 7)], [2, 3, 3])   # 4 and 5 kept from their first copy
        ls._on_bundle(p, bundle(9, 2, 8, [30, 31]))     # 7 and 8 lost
        ls._on_bundle(p, bundle(9, 2, 7, [40, 41]))     # a later copy
        self.assertEqual((ls.feed.have, ls.feed.pframe[9], ls.feed.lead[10]), (7, 6, 0.031))
        ls._on_bundle(p, struct.pack(">IIBB", 7, 11, 1, 2) + bytes(2) + struct.pack(">I", 9))   # an older host
        self.assertNotIn(11, ls.feed.pframe)

    def test_a_lost_datagram_either_way_is_sent_again_on_the_next_resend(self):
        """The lab lost every copy of a run and never asked again (aether-lab-mode bd2c4c2). Here the host's resend
        starts at the seat's own `have`, and a seat's D_LS_IN carries every pad the host has not bundled."""
        sent = []
        p = type("P", (), {"hid": "S", "sess": True})()
        L = type("L", (), {"peers": {"S": p, "H": p}, "_send": lambda self_, t, body, to: sent.append((t, body)),
                           "clock": Clock()})()
        host = sb.Lockstep.__new__(sb.Lockstep)
        host.L, host.sid, host.width, host.recv, host.have = L, 7, 1, {"S": 1}, {"S": 0}
        host.relay = r = sb.LsRelay(2, 2, Clock())
        r.lined_up = True
        for fr in range(2, 12):
            r.put(0, fr, 0)
            r.put(1, fr, 0)
        r.emit()
        host.have["S"] = 6                              # its last D_LS_IN: bundles 0-5 in; 6-11 went out and were lost
        host._send_bundles("S", host.have["S"])
        first, n = struct.unpack(">II", sent[-1][1][:8])[1], sent[-1][1][8]
        self.assertEqual((sent[-1][0], first, n), (sb.D_LS_BUNDLE, 6, 6))
        seat = sb.Lockstep.__new__(sb.Lockstep)
        seat.L, seat.sid, seat.src, seat.width, seat.host_hid, seat.save_buf = L, 7, 1, 1, "H", None
        seat.host_next, seat.host_pnext = 10, 8         # the host has bundled pad frames under 8
        seat.inputs = {fr: 0x10 + fr for fr in range(6, 14)}    # the D_LS_IN with 8-13 was lost
        seat.feed, seat.alive_t = sb.LsFeed(1, 2, 2, Clock()), 0.0
        seat._send_in()
        t, body = sent[-1]
        first, n = struct.unpack(">IBIIB", body[:14])[3:]
        self.assertEqual((t, first, list(body[14:14 + n])), (sb.D_LS_IN, 8, [0x10 + fr for fr in range(8, 14)]))

    def test_a_seat_gone_solo_never_takes_the_hosts_bundles_again(self):
        ls = sb.Lockstep.__new__(sb.Lockstep)
        ls.host, ls.host_hid, ls.sid, ls.seats, ls.width, ls.delay = False, "H", 7, 2, 1, 2
        ls.relay, ls.ports, ls.src = None, [0, 1], 1
        ls.host_next, ls.host_pnext, ls.solo, ls.solo_heard, ls.inputs = 0, None, False, False, {}
        ls.feed = sb.LsFeed(1, 2, 2, Clock())
        ls.pump = lambda: None
        p = type("P", (), {"hid": "H"})()

        def bundle(first, rows):
            return struct.pack(">IIBB", 7, first, len(rows), 2) + b"".join(rows) + struct.pack(">I", first + len(rows))
        ls._on_bundle(p, bundle(0, [bytes([0x10 + f, 0x20 + f]) for f in range(4)]))
        ls.inputs = {4: 0x31, 5: 0x32}
        ls._go_solo("the host's helper is lost")
        self.assertEqual(ls.feed.have, 6)
        with self.assertLogs(sb.log, "INFO") as logs:
            ls._on_bundle(p, bundle(6, [b"\x77\x77", b"\x78\x78"]))     # the host's link back: frames not played yet
            ls._on_bundle(p, bundle(8, [b"\x79\x79"]))
        self.assertEqual(sum("came back after we went solo" in m for m in logs.output), 1)
        ls.inputs.update({6: 0x33, 7: 0x34, 8: 0x35})
        ls._solo()
        self.assertEqual(ls.feed.have, 9)
        self.assertEqual([ls.feed.bundles[f] for f in range(4, 9)],
                         [bytes([0, 0x31 + f - 4]) for f in range(4, 9)])   # our own pad alone, never the host's rows
        self.assertEqual(ls.host_next, 4)

    def test_the_host_sends_each_seat_its_own_lead(self):
        sent = []
        peer = type("P", (), {"sess": True, "hid": "S"})()
        L = type("L", (), {"peers": {"S": peer}, "_send": lambda self, t, body, p: sent.append(body)})()
        ls = sb.Lockstep.__new__(sb.Lockstep)
        ls.L, ls.sid, ls.recv = L, 7, {"S": 1}
        clock = Clock()
        ls.relay = r = sb.LsRelay(2, 1, clock)
        r.lined_up = True
        r.emit()
        r.put(1, 1, 5)
        clock.t += 0.1
        r.put(0, 1, 6)
        r.emit()
        ls._send_bundles("S", 0)
        seat = sb.Lockstep.__new__(sb.Lockstep)
        seat.host, seat.host_hid, seat.sid, seat.seats, seat.width = False, "H", 7, 2, 1
        seat.host_next, seat.host_pnext, seat.solo = 0, None, False
        seat.feed = sb.LsFeed(1, 2, 1, Clock())
        seat.pump = lambda: None
        seat._on_bundle(type("P", (), {"hid": "H"})(), sent[-1])
        self.assertEqual((seat.feed.pframe[1], seat.feed.lead[1]), (1, 0.1))   # seat 2's pad was in 100 ms early
        self.assertNotIn(0, seat.feed.pframe)           # bundle 0 plays no pad


class PaceDelay(AdaptDelay):
    """Proposal A on the host: who sets the pace."""

    def window(self, ls, stalls):
        """Two windows of the hooks' stall counts: {source: stalls over the last LS_LOWER_RUNS frames}."""
        r = ls.relay
        ls.stats = {s: {"stalls": 0} for s in stalls}
        ls.links_of = {s: self.link(0) for s in stalls}
        r.next = r.pnext = 10
        ls._adapt_delay()
        ls.stats = {s: {"stalls": n} for s, n in stalls.items()}
        r.next = r.pnext = 10 + sb.LS_LOWER_RUNS

    def test_a_console_faster_than_the_session_asks_without_its_margin(self):
        ls, clock = self.ls(6)
        self.window(ls, {0: 1, 1: 150})                 # A sets the pace; B stalled on half the runs: it is faster
        ls.links_of = {0: self.link(5, 1, wait_run=300), 1: self.link(14, 1, wait_run=300)}
        ls._adapt_delay()
        self.assertEqual(ls.relay.delay_now(), 14 - sb.LS_DELAY_MARGIN)
        self.assertEqual(ls.paced, [0])

    def test_when_every_console_stalls_every_ask_counts(self):
        ls, clock = self.ls(6)
        self.window(ls, {0: 150, 1: 150})
        ls.links_of = {0: self.link(5, 1, wait_run=300), 1: self.link(14, 1, wait_run=300)}
        ls._adapt_delay()
        self.assertEqual(ls.relay.delay_now(), 14)

    def test_a_lowering_stops_at_the_faster_consoles_floor(self):
        ls, clock = self.ls(14)
        self.window(ls, {0: 1, 1: 150})
        r = ls.relay
        r.repeat, r.shift, r.changed = 0, 0, 0
        ls.links_of = {0: self.link(5, held=12, held_from=100), 1: self.link(12, held=0, held_from=100)}
        ls._adapt_delay()                               # B held nothing (it is faster): its LEAD does not hold it
        self.assertEqual(r.delay_now(), 12 - sb.LS_DELAY_MARGIN)   # ... but its round trip is the floor

    def test_a_console_the_host_waits_on_is_never_faster_than_the_session(self):
        """#20: a 106 ms line stalled on 13% of runs at 7 frames beside a MiSTer that did not; it was counted faster
        than the session, so its asks lost the margin and its waits never put a lowering back. Its pad was the last
        one in at the host every frame: its stalls are its line's."""
        ls, clock = self.ls(7)
        r = ls.relay
        self.window(ls, {0: 1, 1: 40})
        r.last[1] = sb.LS_LOWER_RUNS                    # the host waited on B's pad every frame of the window
        ls.links_of = {0: self.link(4, 1, wait_run=300), 1: self.link(10, 1, wait_run=300)}
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 10)             # B's whole ask, not 10 - 3 = 7
        self.assertEqual(ls.paced, [0, 1])

    def test_a_console_the_host_waits_on_as_often_as_it_stalls_is_not_faster(self):
        """R11's #34 review: if the host waits on a console's pad only on the runs it stalls on, a line stalling on
        3% of runs is last in on 3%: past LS_PACE_STALLS, under a fixed share like 5%. Its own stalls are the measure."""
        ls, clock = self.ls(7)
        r = ls.relay
        self.window(ls, {0: 0, 1: 9})                   # B stalled on 3% of the window ...
        r.last[1] = 9                                   # ... and the host waited on its pad on those same runs
        ls.links_of = {0: self.link(4, 1, wait_run=300), 1: self.link(10, 1, wait_run=300)}
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.paced), (10, [0, 1]))

    def test_a_console_counted_faster_stays_so_until_the_host_waits_on_it_as_often_as_it_stalls(self):
        """#34 review B: a faster console at its floor (its round trip) is late, and last in, on its loop's tail."""
        ls, clock = self.ls(7)
        r = ls.relay
        self.window(ls, {0: 0, 1: 30})                  # B stalled on 10% of the window, last in on 6%
        r.last[1] = 18
        ls.paced = [0]                                  # (counted faster at the last look)
        ls.links_of = {0: self.link(4, 1, wait_run=300), 1: self.link(10, 1, wait_run=300)}
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.paced), (7, [0]))
        ls.paced = [0, 1]                               # it was not: 6% of 10% is past LS_PACE_LAST
        ls.links_of[1]["waits"] = 2
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.paced), (10, [0, 1]))

    def test_a_console_is_faster_only_beside_one_that_sets_the_pace(self):
        """Both stall on half the runs, the host waiting on B's pad: nobody sets the pace, every ask counts (#34)."""
        ls, clock = self.ls(6)
        r = ls.relay
        self.window(ls, {0: 150, 1: 150})
        r.last[1] = sb.LS_LOWER_RUNS
        ls.links_of = {0: self.link(14, 1, wait_run=300), 1: self.link(5, 1, wait_run=300)}
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.paced), (14, [0, 1]))     # not A's 14 - 3 = 11


class LoopSim:
    """A closed loop around the host's own relay and delay: its LsRelay (put, emit: last-in counted as the host counts
    it), its _adapt_delay, and a real LsFeed (_waited, link) for each console's helper. Each console ticks at its own
    rate: a tick sends its pad for that run, then plays the run when its bundle is in, or waits for it (a stall; its
    hook says when the wait ends, which its helper times as a round trip). A console: dict(line=fn(n) -> its Saturn
    line's round trip for run / bundle n, s; up=the share of it on the way up; net=s each way between its helper and
    the host's (0: the host's own); period=s a run; burst=runs played at once (an emulator that runs a few frames
    back to back, as the Mac Beetle's pads come in: the host's last-in count sees one pad in three); phase=s;
    catchup=True: it makes up the runs its waits cost, so a long spell leaves no phase between the consoles).
    last="stalls" makes the host's last-in counts each console's stalls (the host waits on a console only on the runs
    it stalls on). loads=[(console, from s, to s, stalls a second)]: its hook stalls through a load (counted, but
    such a wait asks for nothing). fixed: the game's own delay (ROOM_FIXED_DELAY), which nothing moves."""

    def __init__(self, consoles, delay=7, last="relay", loads=(), mod=None, fixed=None):
        import heapq
        mod = mod or sb
        self.mod, self.cons, self.d0, self.last_mode, self.loads, self.heapq = mod, consoles, delay, last, loads, heapq
        self.clock = clock = Clock()
        self.t0 = clock.t
        n = len(consoles)
        ls = self.ls = mod.Lockstep.__new__(mod.Lockstep)
        ls.L, ls.sid, ls.delay, ls.src, ls.seats = type("L", (), {"clock": clock})(), 1, delay, None, n
        ls.srcs = ["MAC", "MISTER", "C", "D"][:n]
        ls.relay, ls.feed = mod.LsRelay(n, delay, clock), None
        ls.relay.consoles, ls.relay.lined_up = set(range(n)), True
        ls.links_of, ls.asked, ls.lowered = {}, {}, None
        ls.lower_after, ls.backoff = 0.0, mod.LS_LOWER_BACKOFF_S[0]
        ls.rcfg, ls.cfg = None, None
        ls.dmode, ls.fixed, ls.t_first = mod.DM_ADAPTIVE, None, clock.t
        ls.game_fixed, ls.game_capped = fixed, False
        ls.stats, ls.stall_hist, ls.paced, ls.need_hist, ls.last_hist = {}, {}, None, {}, {}
        self.lines = []
        for c in consoles:
            cache = []

            def get(k, cache=cache, fn=c["line"]):
                while len(cache) <= k:
                    cache.append(fn(len(cache)))
                return cache[k]
            self.lines.append(get)
        self.feeds = []
        for i in range(n):
            f = mod.LsFeed(i, n, delay, clock)
            f.every, f.fps, f.v2, f.queue = True, 60.0, True, mod.LS_QUEUE2
            self.feeds.append(f)
        self.run, self.blocked, self.stalls, self.left = [0] * n, [False] * n, [0] * n, [0] * n
        self.up_now, self.load_stalls = [0.0] * n, [0.0] * n
        self.sat = [set() for _ in range(n)]            # bundles at each Saturn
        self.q, self.seq, self.chunks = [], 0, {}
        self.trace = []                                 # each 1/60 s at the host: (delay in play, paced, stalls each)
        self.marks, self.span = [], set()               # every 10 s: (frame, its delay if it held, last-ins, stalls)
        for i in range(n):
            self.push(clock.t + consoles[i].get("phase", 0.0), "tick", i)
        self.push(clock.t, "adapt", None)
        self.emitted(ls.relay.emit())

    def push(self, t, kind, arg):
        self.seq += 1
        self.heapq.heappush(self.q, (t, self.seq, kind, arg))

    def leg(self, c, k, up):
        u = self.cons[c].get("up", 0.5)
        return self.lines[c](k) * (u if up else 1.0 - u)

    def emitted(self, frames):
        r, now = self.ls.relay, self.clock.t
        for b in frames:
            pf = r.pframes.get(b)
            for c in range(len(self.cons)):
                h = now + self.cons[c]["net"]           # its helper sends it on to its Saturn then (LsFeed.add)
                f = self.feeds[c]
                f.sent_at[b] = h
                lead, pad = r.lead_of(b, c), f.pad_t.get(pf) if pf is not None else None
                if pad is not None and lead is not None:
                    f.loops.append(max(0.0, h - pad - lead))
                self.push(h + self.leg(c, b, False), "bundle", (c, b))

    def tick_at(self, c, t):
        con = self.cons[c]
        p, ph = con["period"] * con.get("burst", 1), con.get("phase", 0.0)
        return self.t0 + ph + math.ceil((t - self.t0 - ph) / p - 1e-9) * p

    def on_tick(self, c):
        con = self.cons[c]
        if con.get("catchup"):                          # an emulator keeps to its clock: it makes up the runs a wait
            self.left[c] += con.get("burst", 1)         # cost, back to back
            self.push(self.clock.t + con["period"] * con.get("burst", 1), "tick", c)
            if self.blocked[c]:
                return
        else:
            self.left[c] = con.get("burst", 1)
        self.up_now[c] = self.leg(c, self.run[c], True)
        self.step(c)

    def step(self, c):
        con = self.cons[c]
        while self.left[c]:
            n, now = self.run[c], self.clock.t
            at_helper = now + self.up_now[c]
            stall = n not in self.sat[c]
            self.push(at_helper, "up", (c, n, stall))
            key = (c, at_helper + con["net"])           # pads that come in together are put before one emit
            if key not in self.chunks:
                self.chunks[key] = []
                self.push(key[1], "pads", key)
            self.chunks[key].append(n + self.d0)
            if stall:
                self.stalls[c] += 1
                self.blocked[c] = True
                return
            self.play(c)
        if not con.get("catchup"):
            self.push(self.tick_at(c, self.clock.t + 1e-6), "tick", c)

    def play(self, c):
        n, f = self.run[c], self.feeds[c]
        held = 0
        while n + held in self.sat[c]:
            held += 1
        if f.held_from is None:
            f.held_from = n
        f.held.append((n, min(held, 254)))              # LEAD: the bundles its hook holds at the step
        while f.held and f.held[0][0] < n - self.mod.LS_LOWER_RUNS:
            f.held.popleft()
        self.sat[c].discard(n)
        self.run[c] += 1
        self.left[c] -= 1

    def on_up(self, c, n, stall):
        f = self.feeds[c]                               # LsFeed.feed: a stalled run's packet starts a wait; that run's
        if f.waiting is not None and (n > f.waiting or n == f.waiting and not stall):  # again, or the next's, ends it
            f._waited(self.clock.t)
        if stall and f.waiting is None:
            f.waiting = n
        f._pad_in(n + self.d0, self.clock.t)

    def on_adapt(self):
        ls, r = self.ls, self.ls.relay
        rel = self.clock.t - self.t0
        for c, a, b, per_s in self.loads:
            if a <= rel < b:
                self.load_stalls[c] += per_s / 60.0
        counts = [self.stalls[c] + int(self.load_stalls[c]) for c in range(len(self.cons))]
        ls.stats = {c: {"stalls": counts[c] & 0xFFFF} for c in range(len(self.cons))}
        if self.last_mode == "stalls":
            r.last = counts
        for c, f in enumerate(self.feeds):
            ln = f.link()
            ln["waits"] &= 0xFF                         # (one byte on the wire)
            ls.links_of[c] = ln
        ls._adapt_delay()
        self.emitted(r.emit())
        d = r.delay + r.shift
        self.trace.append((d, tuple(ls.paced or ()), tuple(self.stalls)))
        self.span.add(d)
        if len(self.trace) % 600 == 1:
            self.marks.append((r.next, d if len(self.span) == 1 else None, list(r.last), list(self.stalls)))
            self.span = set()
        self.push(self.clock.t + 1 / 60.0, "adapt", None)

    def go(self, seconds):
        end = self.clock.t + seconds
        while self.q and self.q[0][0] <= end:
            t, _, kind, arg = self.heapq.heappop(self.q)
            self.clock.t = max(self.clock.t, t)
            if kind == "tick":
                self.on_tick(arg)
            elif kind == "bundle":
                c, b = arg
                self.sat[c].add(b)
                if self.blocked[c] and b == self.run[c]:
                    self.blocked[c] = False             # its hook says its wait ended (as an A6 hook does)
                    self.push(self.clock.t + self.leg(c, b, True), "up", (c, b, False))
                    self.play(c)
                    self.step(c)
            elif kind == "up":
                self.on_up(*arg)
            elif kind == "pads":
                for fr in self.chunks.pop(arg):
                    self.ls.relay.put(arg[0], fr, 0)
                self.emitted(self.ls.relay.emit())
            else:
                self.on_adapt()
        self.clock.t = end
        return self

    def hold(self, delay):
        """No adapting: the session stays at this delay (to read the line's counts at it)."""
        self.ls._adapt_delay = lambda: None
        self.ls.relay.add_delay(delay - self.ls.relay.delay_now())
        return self

    def shares(self, c, delay):
        """(the host's last-in share, stall share) of console c over the 10 s spans held wholly at this delay."""
        fr = last = st = 0
        for a, b in zip(self.marks, self.marks[1:]):
            if b[1] == delay:
                fr, last, st = fr + b[0] - a[0], last + b[2][c] - a[2][c], st + b[3][c] - a[3][c]
        return (last / float(fr), st / float(fr)) if fr else None

    def since(self, seconds):
        """The trace from this many seconds in."""
        return self.trace[int(seconds * 60):]


class LowerRule(AdaptDelay):
    """The lowering never takes the delay under a console's loop ask, and still comes down after a slow spell (#20:
    a 106 ms line that needs 10 frames was lowered to 7 again and again, and stalled 8 times a second there). A closed
    loop (LoopSim) calibrated on R11's A/B (Mac Beetle host on a modelled 14400 line + MiSTer): the health rows' last-in
    share of the Mac is ~0.30 at 7 and at 9 frames, it stalls on ~13% of runs at 7 and none at 9, and asks 10."""

    @staticmethod
    def modem(seed, base=0.087, mean=0.008, cap=0.140, spikes=None, spike=0.25, spike_runs=12):
        """A 14400-modelled line, ~106 ms: exponential jitter on its base, and with spikes a short one every 15-30 s."""
        rnd = random.Random(seed)
        nxt = [int(rnd.uniform(*spikes) * 60) if spikes else 0]

        def loop(n):
            x = min(cap, base + rnd.expovariate(1 / mean))
            if spikes and n >= nxt[0]:
                if n < nxt[0] + spike_runs:
                    return max(x, spike)
                nxt[0] = n + int(rnd.uniform(*spikes) * 60)
            return x
        return loop

    @staticmethod
    def lan(seed):
        rnd = random.Random(seed)
        return lambda n: 0.009 + rnd.random() * 0.004

    def mac(self, seed, **kw):
        """The host's own console on the modem line: most of the line on the way down, its pads three at a time."""
        return dict(line=self.modem(seed, **kw), net=0.0, period=1 / 60.0, burst=3, up=0.1)

    def mister(self, seed):
        return dict(line=self.lan(seed + 50), net=0.0035, period=1 / 60.0)

    LOAD = [(0, 2.0, 8.0, 12.0)]    # the Mac's hook stalls through the game's load: past 2% while LEAD fills (R11's A/B)

    def test_the_closed_loop_counts_last_in_as_the_host_does(self):
        """R11's A/B health rows (`held`: frames the host waited on the Mac's pad): ~0.30 of frames at 7 and at 9 (it
        stalled on 13% of runs at 7, none at 9); the MiSTer's 0.02 at 9. Not the longest loop every run (~1.0)."""
        at = {}
        for d in (7, 9):
            sim = LoopSim([self.mac(1), self.mister(1)]).hold(d).go(60)
            at[d] = sim.shares(0, d), sim.shares(1, d)
        for d in (7, 9):
            self.assertTrue(0.2 <= at[d][0][0] <= 0.5, (d, at))
        self.assertTrue(0.05 <= at[7][0][1] <= 0.25, at)
        self.assertLessEqual(at[9][0][1], 0.002)
        self.assertLessEqual(at[9][1][0], 0.05)

    def settles(self, sim, seed):
        late = sim.since(30)
        delays = collections.Counter(d for d, _, _ in late)
        self.assertGreaterEqual(min(delays), 9, (seed, delays))     # never 7 or 8 once it has measured the line
        self.assertLessEqual(max(delays) - min(delays), 2, (seed, delays))     # a wobble of the ask, no swing
        self.assertLessEqual(late[-1][2][0] - late[0][2][0], 10, seed)         # (main: ~4000 stalls at 7)

    def test_a_106_ms_line_settles_where_it_does_not_stall_and_never_drops_to_7(self):
        for seed in (1, 2, 3):
            sim = LoopSim([self.mac(seed), self.mister(seed)], loads=self.LOAD).go(600)
            self.settles(sim, seed)

    def test_where_the_host_waits_on_a_console_only_as_it_stalls_it_still_settles(self):
        """R11's premise for #34 (the host's last-in counts are each console's stalls): the Mac at 7 is last in on
        as few runs as it stalls on, so a fixed share (5%) between LS_PACE_STALLS and that counts it faster."""
        for seed in (1, 2, 3):
            sim = LoopSim([self.mac(seed), self.mister(seed)], last="stalls", loads=self.LOAD).go(600)
            self.settles(sim, seed)

    def test_a_106_ms_line_with_spikes_settles_at_its_ask(self):
        """#34 review C: a 250 ms spike every 15-30 s. Its waits took the round trip to the spike, the ask to 16-19,
        and the floor held that ask for LS_FLOOR_RUNS after each spike."""
        for seed in (1, 2, 3):
            sim = LoopSim([self.mac(seed, spikes=(15.0, 30.0)), self.mister(seed)]).go(600)
            delays = collections.Counter(d for d, _, _ in sim.since(30))
            self.assertGreaterEqual(min(delays), 9, (seed, delays))
            self.assertLessEqual(max(delays), 12, (seed, delays))

    def test_a_faster_console_at_its_floor_stays_faster(self):
        """#34 review B: a console whose clock runs 5% fast, on a ~106 ms line, beside a short-line host. It stalls
        on most runs; at its floor (its loop, without the margin) its pad is late, and last in, on its loop's tail.
        It must not flip to setting the pace (+3 frames) and back (LEAD takes them off) as that tail comes and goes."""
        for seed in (1, 2, 3):
            fast = dict(line=self.modem(seed), net=0.004, period=(1 / 60.0) * 0.95)
            sim = LoopSim([dict(self.mister(seed), net=0.0), fast]).go(600)
            late = sim.since(60)
            self.assertEqual({p for _, p, _ in late}, {(0,)}, seed)
            delays = {d for d, _, _ in late}
            self.assertLessEqual(max(delays) - min(delays), 1, (seed, delays))

    def test_after_a_slow_spell_the_delay_comes_back_down(self):
        quiet, lan = self.modem(4, base=0.050, mean=0.004, cap=0.080), self.lan(56)
        spell, spell2 = self.modem(5, base=0.300, mean=0.010, cap=0.360), self.modem(6, base=0.300, mean=0.010, cap=0.360)
        line = lambda n: spell(n) if 60 * 60 <= n < 80 * 60 else quiet(n)     # noqa: E731
        line2 = lambda n: spell2(n) if 60 * 60 <= n < 80 * 60 else lan(n)     # noqa: E731
        # (on both lines, and each console makes up its waits: a spell on one line leaves the consoles a phase apart,
        # and the other's LEAD then holds the delay)
        sim = LoopSim([dict(self.mac(4), line=line, catchup=True), dict(self.mister(6), line=line2, catchup=True)]).go(60)
        before = sim.trace[-1][0]
        self.assertLessEqual(before, 9)                 # 50-80 ms: 5 frames and the margin
        sim.go(20)
        self.assertGreaterEqual(max(d for d, _, _ in sim.trace[60 * 60:]), 20)    # the spell's loop is asked for
        stalls = sim.stalls[0]
        sim.go(120)
        self.assertLessEqual(sim.trace[-1][0], before + 1)  # its ask lapsed (LS_FLOOR_RUNS) and LEAD brought it down
        self.assertLessEqual(sim.stalls[0] - stalls, 5)

    def test_a_game_with_its_own_delay_holds_it_through_spikes_a_slow_spell_and_a_short_path(self):
        """#19 with #34: a fixed-delay game (Winter Heat 4P at 10) never takes the spike rule's round trip, the
        floor, the pace-setter's share or LEAD's lowering: through spikes, a 300 ms spell and a LAN pair it stays at
        10 from its first frame."""
        fixed = sb.game_fixed_delay("WINTER HEAT 4P")
        quiet, lan = self.modem(4, base=0.050, mean=0.004, cap=0.080), self.lan(56)
        spell, spell2 = self.modem(5, base=0.300, mean=0.010, cap=0.360), self.modem(6, base=0.300, mean=0.010, cap=0.360)
        line = lambda n: spell(n) if 60 * 60 <= n < 80 * 60 else quiet(n)     # noqa: E731
        line2 = lambda n: spell2(n) if 60 * 60 <= n < 80 * 60 else lan(n)     # noqa: E731
        for cons in ([self.mac(1, spikes=(15.0, 30.0)), self.mister(1)],
                     [dict(self.mac(4), line=line, catchup=True), dict(self.mister(6), line=line2, catchup=True)],
                     [dict(self.mister(7), net=0.0), self.mister(8)]):
            sim = LoopSim(cons, delay=fixed, fixed=fixed).go(180)
            self.assertEqual({d for d, _, _ in sim.trace}, {fixed})
            self.assertEqual(sim.ls.relay.delay_now(), fixed)

    def test_a_short_path_seat_still_lowers_to_its_minimum(self):
        sim = LoopSim([dict(self.mister(7), net=0.0), self.mister(8)], delay=12).go(60)
        # a loop under a frame: the bundle it plays and LS_LOWER_SPARE more held at every step, and no wait (but
        # bundle 0's own trip at the start)
        self.assertEqual(sim.trace[-1][0], 3)
        self.assertEqual(sum(sim.since(1)[-1][2]) - sum(sim.since(1)[0][2]), 0)

    def test_a_lowering_makes_no_wait_of_its_own_and_is_never_put_back_on_a_steady_line(self):
        """#20 P5: a 250 ms line from 19 frames. Every lowering's transition (the pad frames left out) must leave the
        console its spare bundle: no wait after it, so nothing puts it back."""
        cons = [dict(line=lambda n: 0.250, net=0.0, period=1 / 60.0, up=0.1),
                dict(line=lambda n: 0.010, net=0.0035, period=1 / 60.0)]
        sim = LoopSim(cons, delay=19).go(120)
        delays = [d for d, _, _ in sim.trace]
        first = next(i for i, d in enumerate(delays) if d < 19)
        self.assertTrue(all(b <= a for a, b in zip(delays[first:], delays[first + 1:])), sorted(set(delays)))
        self.assertLess(delays[-1], 19)
        self.assertEqual(sim.stalls, [1, 1])            # bundle 0's own trip only

    def test_a_quiet_window_of_lead_never_lowers_under_a_consoles_ask(self):
        ls, clock = self.ls(12)
        r = ls.relay
        r.next = r.pnext = 200
        ls.links_of = {0: self.link(10, 1, wait_run=150, held=9, held_from=100),    # it waited at 150, asking 10
                       1: self.link(0, held=9, held_from=100)}
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 10)             # LEAD alone (9 held) would take it to 12 - 7 = 5
        r.lower, r.shift, r.changed = 0, -2, 0
        r.next = r.pnext = 150 + sb.LS_FLOOR_RUNS       # no wait since: the ask lapsed
        ls.links_of[0]["held_from"] = ls.links_of[1]["held_from"] = 1800
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 10 - (9 - 1 - sb.LS_LOWER_SPARE))


class RelayLead(unittest.TestCase):
    def test_the_relay_keeps_each_sources_lead_on_the_last_pad_in(self):
        clock = Clock()
        r = sb.LsRelay(2, 1, clock)
        r.lined_up = True
        r.emit()
        r.put(0, 1, 5)
        clock.t += 0.1
        r.put(1, 1, 6)
        self.assertEqual(r.emit(), [1])
        self.assertAlmostEqual(r.lead_of(1, 0), 0.1)
        self.assertEqual(r.lead_of(1, 1), 0.0)
        self.assertIsNone(r.lead_of(0, 0))              # frame 0 plays no pad


class DelayModes(AdaptDelay):
    """The room's delay mode, acted on by the lockstep host: fixed freezes after measuring, breaks gates each change."""

    def mode(self, ls, m):
        ls.cfg = {"dmode": m}

    def settle(self, ls, held_from=1000, held=2):
        for s in (0, 1):
            ls.links_of[s].update(held=held, held_from=held_from)

    def test_fixed_measures_then_freezes_and_waits_later_change_nothing(self):
        ls, clock = self.ls(6)
        self.mode(ls, sb.DM_FIXED)
        r = ls.relay
        ls.links_of = {0: self.link(14, 1), 1: self.link(9, 1)}
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 14)             # measuring: raised as adaptive would
        r.repeat, r.shift, r.changed = 0, 8, 100
        self.settle(ls)
        ls._adapt_delay()
        self.assertIsNone(ls.fixed)                     # a clean window, but not LS_FIX_MIN_S in yet
        clock.t += sb.LS_FIX_MIN_S
        ls._adapt_delay()
        self.assertEqual(ls.fixed, 14)
        ls.links_of[1].update(waits=2, wait_run=2000, need=30)      # a slow spell: the game waits, nothing moves
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 14)
        self.settle(ls, held_from=3000, held=12)
        clock.t += 100
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), 14)             # nor down after it
        ls.cfg = {"dmode": sb.DM_ADAPTIVE}              # the host switches to adaptive: asks from now on count
        self.settle(ls, held_from=3000, held=2)
        ls._adapt_delay()
        self.assertEqual((ls.fixed, r.delay_now()), (None, 14))     # not the spell's, made while frozen
        ls.links_of[1].update(waits=3, wait_run=3100, need=20)
        ls._adapt_delay()
        self.assertEqual((ls.fixed, r.delay_now()), (None, 20))

    def test_fixed_lowers_while_measuring_and_freezes_only_where_nothing_is_left_to_take(self):
        ls, clock = self.ls(12)
        self.mode(ls, sb.DM_FIXED)
        r = ls.relay
        clock.t += sb.LS_FIX_MIN_S
        ls.links_of = {0: self.link(4, 1), 1: self.link(4, 1)}
        self.settle(ls, held_from=500, held=8)
        ls._adapt_delay()
        self.assertEqual((ls.fixed, r.delay_now()), (None, 12 - 6))
        r.lower, r.shift, r.changed = 0, -6, 505
        self.settle(ls, held_from=600, held=2)
        ls._adapt_delay()
        self.assertEqual(ls.fixed, 6)

    def test_fixed_freezes_at_the_limit_with_a_seat_that_never_reports_lead(self):
        ls, clock = self.ls(12)
        self.mode(ls, sb.DM_FIXED)
        ls.links_of = {0: self.link(9, 1, held=20, held_from=900), 1: dict(self.link(9), waits=None)}
        ls._adapt_delay()
        self.assertIsNone(ls.fixed)
        clock.t += sb.LS_FIX_MAX_S
        ls._adapt_delay()
        self.assertEqual(ls.fixed, 12)

    def test_breaks_mode_gates_the_relay_and_the_room_decides_the_mode(self):
        ls, clock = self.ls(6)
        room = sb.Room(1, b"H" * 8, clock.t)
        room.start = dict(sid=7)
        ls.rcfg = dict(sid=7, dmode=sb.DM_FIXED)
        ls.L.rooms = type("R", (), {"room": lambda self: room})()
        room.dmode = sb.DM_BREAKS
        ls.links_of = {0: self.link(9, 1), 1: self.link(9, 1)}
        ls._adapt_delay()
        self.assertEqual((ls.relay.breaks, ls.relay.delay_now()), (sb.LS_BREAK_RUNS, 9))
        room.start = dict(sid=8)                        # the room moved on: the start's own mode
        ls._adapt_delay()
        self.assertEqual(ls.relay.breaks, 0)
        self.assertEqual(ls.dmode, sb.DM_FIXED)
        ls.rcfg = None
        self.mode(ls, sb.DM_ADAPTIVE)
        ls._adapt_delay()
        self.assertEqual((ls.dmode, ls.relay.breaks), (sb.DM_ADAPTIVE, 0))

    def wait(self, ls, s, need, run):
        ls.links_of[s].update(waits=ls.links_of[s]["waits"] + 1, wait_run=run, need=need)

    def test_a_game_with_its_own_delay_plays_at_it_from_frame_0_and_nothing_moves_it(self):
        for m in (sb.DM_ADAPTIVE, sb.DM_FIXED, sb.DM_BREAKS):
            ls, clock = self.ls(sb.game_seats("WINTER HEAT 4P")[3])
            ls.game_fixed = sb.game_fixed_delay("WINTER HEAT 4P")
            self.mode(ls, m)
            r = ls.relay
            self.assertEqual(r.delay_now(), 7, m)           # the start's delay is the game's
            ls._adapt_delay()                               # no console has reported: nothing to do
            ls.links_of = {0: self.link(14, 1), 1: self.link(9, 1)}
            seen = set()
            for step in range(40):
                clock.t += 5
                if step % 3 == 0:
                    self.wait(ls, step % 2, 20 + step, 100 * step)  # waits asking far past it
                if step % 3 == 1:
                    self.settle(ls, held_from=100 * step + 1000, held=25)   # LEAD: bundles to spare
                if step % 3 == 2:
                    self.settle(ls, held_from=100 * step + 1000, held=0)
                ls._adapt_delay()
                r.changed = r.next = 100 * step
                seen.add(r.delay_now())
            self.assertEqual(seen, {7}, m)
            self.assertEqual((r.repeat, r.lower, r.breaks, ls.fixed), (0, 0, 0, None), m)
            for m2 in (sb.DM_ADAPTIVE, sb.DM_FIXED, sb.DM_BREAKS):     # the host changes the mode mid-game
                self.mode(ls, m2)
                self.wait(ls, 0, 25, 9000)
                ls._adapt_delay()
                self.assertEqual((r.delay_now(), r.breaks), (7, 0), (m, m2))

    def test_a_game_delay_a_start_disagrees_with_is_made_the_games_at_once(self):
        ls, clock = self.ls(6)                          # an older room host's start
        ls.game_fixed = 10
        ls._adapt_delay()
        self.assertEqual((ls.relay.delay_now(), ls.relay.repeat), (10, 4))

    def test_a_game_delay_past_a_hook_queue_is_clamped_once(self):
        ls, clock = self.ls(10)
        ls.game_fixed = 10
        r = ls.relay
        a5 = lambda: dict(self.link(9, 1), queue=sb.LS_QUEUE)
        ls.links_of = {0: self.link(9, 1), 1: a5()}
        ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.game_capped), (10, False))    # B may yet say A6: not judged
        clock.t += sb.LS_FIX_MIN_S
        with self.assertLogs(sb.log, "WARNING"):
            ls._adapt_delay()
        self.assertEqual((r.delay_now(), ls.game_fixed), (sb.LS_QUEUE - 2, sb.LS_QUEUE - 2))
        ls.links_of[1] = self.link(9, 1)                # it says A6 later: the clamp stands
        ls._adapt_delay()
        self.assertEqual(r.delay_now(), sb.LS_QUEUE - 2)
        ls, clock = self.ls(10)
        ls.game_fixed = 10
        ls.links_of = {0: self.link(9, 1), 1: self.link(9, 1)}
        ls._adapt_delay()                               # every queue known and big enough: judged, kept
        self.assertEqual((ls.relay.delay_now(), ls.game_capped), (10, True))

    def test_a_game_without_its_own_delay_still_follows_the_rooms_mode(self):
        self.assertIsNone(sb.game_fixed_delay("FIGHTERS MEGAMIX"))
        for m, want in ((sb.DM_ADAPTIVE, 14), (sb.DM_FIXED, 14), (sb.DM_BREAKS, 14)):
            ls, clock = self.ls(sb.game_seats("FIGHTERS MEGAMIX")[3])
            self.mode(ls, m)
            r = ls.relay
            ls.links_of = {0: self.link(14, 1), 1: self.link(9, 1)}
            ls._adapt_delay()
            self.assertEqual((r.delay_now(), r.breaks), (want, sb.LS_BREAK_RUNS if m == sb.DM_BREAKS else 0), m)
            r.repeat, r.shift, r.changed = 0, 8, 100
            clock.t += sb.LS_FIX_MIN_S
            self.settle(ls)
            ls._adapt_delay()
            self.assertEqual(ls.fixed, 14 if m == sb.DM_FIXED else None, m)
            self.wait(ls, 1, 20, 2000)
            ls._adapt_delay()
            self.assertEqual(r.delay_now(), 14 if m == sb.DM_FIXED else 20, m)   # fixed froze; the others raise

    def test_the_health_report_says_the_delay_in_play_not_one_waiting_for_a_break(self):
        ls, clock = self.ls(6)
        ls.recv, ls.stats, ls.health_mark, ls.t0 = {}, {}, None, clock.t
        ls._send_map = lambda: None
        ls.relay.breaks = 60
        ls.relay.add_delay(4)
        ls._report_health(clock.t + 1)
        self.assertEqual((ls.health["delay"], ls.relay.delay_now()), (6, 10))

class RelayBreaks(RelayLower):
    """A change of delay only where every pad has been unchanged LS_BREAK_RUNS bundles, or at a sync point."""

    def busy_then_still(self, still_from, still_to):
        return [lambda fr: 0x21 if still_from <= fr < still_to else (fr // 3) & 0x3F,
                lambda fr: 0 if still_from <= fr < still_to else (fr // 5) & 0x1F]

    def test_a_raise_waits_for_a_break_and_no_pad_is_lost(self):
        r = self.relay()
        r.breaks = 20
        pads = self.busy_then_still(100, 130)
        self.play(r, pads, 6, 50)
        r.add_delay(3)
        self.play(r, pads, 50, 110)
        self.assertEqual((r.shift, r.repeat), (0, 3))   # pads change every few frames: no break yet
        self.play(r, pads, 110, 200)
        self.assertEqual((r.shift, r.repeat), (3, 0))
        self.assertGreaterEqual(r.changed, 6 + 100 - 6 + 20)    # inside the still spell, after 20 unchanged bundles
        self.assertLess(r.changed, 6 + 130 - 6)
        rows = [r.bundles[f] for f in range(r.next)]
        played = [b for k, b in enumerate(rows) if k == 0 or b != rows[k - 1]]
        sent = [sb.ls_row([pads[0](fr), pads[1](fr)], 1) for fr in range(6, r.pnext)]
        sent = [bytes(2)] + [b for k, b in enumerate(sent) if k == 0 or b != sent[k - 1]]
        self.assertEqual(played, sent)

    def test_a_lowering_waits_for_a_break_too(self):
        r = self.relay()
        r.breaks = 20
        pads = self.busy_then_still(150, 190)
        self.play(r, pads, 6, 40)
        r.add_delay(-3)
        self.play(r, pads, 40, 150)
        self.assertEqual((r.shift, r.lower), (0, 3))    # equal pairs come up, but no break
        self.play(r, pads, 150, 220)
        self.assertEqual((r.shift, r.lower), (-3, 0))
        self.assertGreaterEqual(r.changed, 150 - 6 + 20 - 3)

    def test_a_sync_point_is_a_break(self):
        r = self.relay()
        r.consoles = {0, 1}
        r.breaks = 60
        pads = [lambda fr: 0xFF if fr == 60 else fr & 0x3F, lambda fr: 0xFF if fr == 60 else (fr * 7) & 0x3F]
        self.play(r, pads, 6, 50)
        r.add_delay(2)
        self.play(r, pads, 50, 59)
        self.assertEqual(r.repeat, 2)
        self.play(r, pads, 59, 80)
        self.assertEqual((r.repeat, r.changed), (0, 62))  # both repeats right after the sync bundle, 60


class Transport(unittest.TestCase):
    """A transport game (Aether's WarCraft II port): its 'pad' is LS_TRANSPORT bytes of the game's own protocol, one slot per
    run, never a pad. The width is also the wire version in START's seed, so a hook that sends 1 or 2 never sees it."""
    W = 12

    def slot(self, k, seat=0):
        """A slot whose first byte holds St A C B (0x0F) and whose high nibbles are all set: every pad rule would bite."""
        return bytes([0x0F | (k << 4 & 0xF0), 0xFF, 0xF0 | seat, k & 0xFF, 0x0F, 0xE0 | k & 0x1F, 0x41, 1, 2, 3,
                      k & 0xFF, 0xFF ^ seat])

    def test_the_transport_width_is_a_wire_version_of_its_own(self):
        self.assertEqual(sb.LS_TRANSPORT, self.W)
        self.assertIn(self.W, sb.LS_WIDTHS)
        for w in (3, 8, 11, 13):
            self.assertNotIn(w, sb.LS_WIDTHS)
        self.assertEqual(sb.ls_start_seed(2, self.W), 0x4C53020C)
        self.assertEqual(sb.game_seats("WARCRAFT II 2P"), (2, sb.K_LOCKSTEP, self.W, 6))
        self.assertEqual(sb.game_seats("WARCRAFT II XBAND"), (2, sb.K_RELAY, 1, 0))     # the relay disc

    def test_twelve_byte_up_packets_survive_garbage_and_a_cut(self):
        p = sb.LsUpParser(self.W)
        a, b = sb.ls_up(7, int.from_bytes(self.slot(7), "big"), 0, self.W, v2=True, lead=0x60), \
            sb.ls_up(8, int.from_bytes(self.slot(8), "big"), sb.LS_STALL, self.W, v2=True, lead=0x5F)
        self.assertEqual(len(a), 17)
        stream = b"\x13\xA4" + a + b[:9] + b
        got = p.feed(stream[:11]) + p.feed(stream[11:])
        self.assertEqual(got, [(7, int.from_bytes(self.slot(7), "big"), 0, 0x60),
                               (8, int.from_bytes(self.slot(8), "big"), sb.LS_STALL, 0x5F)])

    def test_a_slot_is_never_taken_for_a_pad_mark_or_a_start(self):
        f = sb.LsFeed(0, 2, 6, Clock(), width=self.W)
        out = []
        for r in range(30):
            out += f.feed(sb.ls_up(r, int.from_bytes(self.slot(r), "big"), 0, self.W, v2=True, lead=0x60))
        self.assertEqual(out, [(r + 6, int.from_bytes(self.slot(r), "big")) for r in range(30)])
        self.assertFalse(f.leaving)                             # LEAD 0x60: no leave bit
        for fr in range(40):
            f.add(fr, self.slot(fr) + self.slot(fr, 1))
        self.assertIsNone(f.p1_start)
        r = sb.LsRelay(2, 2, Clock(), width=self.W)
        for fr in range(2, 30):
            r.put(0, fr, int.from_bytes(self.slot(fr), "big"))
            r.put(1, fr, int.from_bytes(self.slot(fr, 1), "big"))
        r.emit()
        for fr in range(2, 30):
            self.assertEqual(r.bundles[fr], self.slot(fr) + self.slot(fr, 1), "frame %d" % fr)

    def run_feed(self, seat, seats=2, frames=200, paced=False):
        """paced: the console plays a run only once its bundle is in (as a hook does), so every bundle comes."""
        clock = Clock()
        f = sb.LsFeed(seat, seats, 6, clock, width=self.W)
        rows = [b"".join(self.slot(fr * 3 + s, s) for s in range(seats)) for fr in range(frames)]
        for fr, row in enumerate(rows):
            f.add(fr, row)
        hook, chunks = sb.LsDownParser(seats, self.W), []
        got = []
        for run in range(frames * 3 if paced else frames):
            if paced:
                run = len(got)
                if run == frames:
                    break
            f.feed(sb.ls_up(run, 0, 0, self.W, v2=True, lead=sb.LS_LEAD_RESET | sb.LS_LEAD_NONE))
            for _ in range(30):
                clock.t += 0.001
                data = f.out()
                if data:
                    chunks.append((data, f.tail))
                    got += hook.feed(data)
        return rows, got, chunks, hook

    def test_a_seat_never_gets_its_own_slot_back_so_every_bundle_is_one_fifo_window(self):
        rows, got, chunks, hook = self.run_feed(0)
        self.assertEqual(len(got), 200)
        self.assertEqual(hook.bad, 0)
        for fr, row in got:
            self.assertEqual(row[:self.W], bytes(self.W), "frame %d: our own slot came back" % fr)
            self.assertEqual(row[self.W:], rows[fr][self.W:], "frame %d" % fr)
        # whole bundles only; the one cut is R11's 00 after a bundle ending in A9 (ls_pad_reset), 1 byte a window later
        self.assertEqual([(c[-1], tail) for c, tail in chunks if tail and (c[-1], tail) != (sb.LS_RESET, b"\0")], [])
        self.assertLessEqual(max(len(c) for c, _ in chunks), sb.LS_FIFO)
        rows, got, chunks, _ = self.run_feed(1)
        self.assertEqual([row[self.W:] for _, row in got], [bytes(self.W)] * 200)
        self.assertEqual([row[:self.W] for _, row in got], [r[:self.W] for r in rows])

    def test_a_watcher_gets_every_slot(self):
        rows, got, chunks, _ = self.run_feed(2, paced=True)
        self.assertEqual([row for _, row in got], rows)
        self.assertTrue([c for c, tail in chunks if tail])      # two whole slots: 28 bytes, over two FIFO windows

    def test_a_session_file_takes_the_transport_width_and_nothing_between(self):
        import tempfile
        import types
        with tempfile.TemporaryDirectory() as d:
            for pad, ok in ((self.W, True), (2, True), (3, False), (13, False)):
                path = os.path.join(d, "s%d.json" % pad)
                with open(path, "w") as f:
                    json.dump({"game": "%08X" % BOMBERMAN, "seats": ["A", "B"], "pad": pad}, f)
                ls = sb.Lockstep(types.SimpleNamespace(), path)
                self.assertEqual(ls.cfg["pad"] if ls.cfg else None, pad if ok else None, "pad %d" % pad)


def session_file(d, seats, delay=3, game=BOMBERMAN, pad=None, extra=None):
    path = os.path.join(d, "session.json")
    with open(path, "w") as f:
        json.dump(dict({"game": "%08X" % game, "seats": seats, "delay": delay}, **({"pad": pad} if pad else {}),
                       **(extra or {})), f)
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


class LsSaturnV3(LsSaturn):
    """The Bomberman hook since A4 (patches/bomberman/hook.c): as LsSaturnV2 until the helper sends LS_RATE, then A4
    packets carrying LEAD, every run when the rate said 1. pause(run): the seconds the console stops before that run."""

    pause = staticmethod(lambda r: 0)

    def run(self, n, pad, stall_s=0.5, secs=60):
        stalls, end = 0, time.monotonic() + secs
        lo = sb.LS_LEAD_NONE
        for _ in range(n):
            r = self.runs
            time.sleep(self.pause(r))
            p = pad(r)
            v3, every = self.down.rate is not None, self.down.rate == 1

            def send(info):
                nonlocal lo
                lead = lo | (sb.LS_LEAD_EVERY if every else 0) if v3 else None
                self.s.sendall(sb.ls_up(r, p, info, self.width, v2=self.down.v2, lead=lead))
                lo = sb.LS_LEAD_NONE
            try:
                data = self.s.recv(4096)
                self.bundles += [b for _, b in self.down.feed(data)]
            except socket.timeout:
                pass
            lo = min(lo, len(self.bundles) - r, sb.LS_LEAD_NONE)
            if not self.down.v2:
                send(sb.LS_VALID | 0x15 if r % 4 == 0 else 0)
            elif every or r == 0 or p != getattr(self, "up_pad", None) or r % 5 == 0 or getattr(self, "waited", False):
                send(sb.LS_VALID | 0x15 if r % 4 == 0 else 0)
                self.up_pad, self.waited = p, False
            waited, next_ask = False, 0.0
            while len(self.bundles) <= r:
                if time.monotonic() >= next_ask:
                    next_ask = time.monotonic() + (stall_s if self.down.v2 else 0.033)
                    lo = 0
                    send(sb.LS_STALL)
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
            if waited and self.down.v2:
                send(0)
                self.waited = True
            stalls += waited
            self.runs += 1
            time.sleep(1 / 60.0)
        return stalls


def pad_of(seat):
    return lambda r: (seat * 37 + r * 11) & 0x3F | (0x80 if r % 7 == seat else 0)


class SessionBase(test_e2e.LobbyE2E):
    distinct = False

    def players(self, names, delay=3, pad=None, args=(), extra=None):
        path = session_file(self.dir, names, delay, pad=pad, extra=extra)
        out = []
        for i, nm in enumerate(names):
            h = test_e2e.HelperProc("p%d" % i, self.dir, self.mm, self.stun, nm, ["--session", path] + self.lan +
                                    list(args),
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


class SessionV3(SessionBase):
    def players_v3(self, names, delay):
        path = session_file(self.dir, names, delay)
        out = []
        for i, nm in enumerate(names):
            h = test_e2e.HelperProc("p%d" % i, self.dir, self.mm, self.stun, nm, ["--session", path] + self.lan,
                                    udp=self.ports[i])
            self.helpers.append(h)
            sat = LsSaturnV3(h)
            self.saturns.append(sat)
            out.append((h, sat))
        return out

    def test_every_run_goes_up_the_delay_comes_down_and_a_wait_puts_it_back_with_no_pad_lost(self):
        self.down_and_back(sb.LS_LOWER_RUNS // 2, put_back=True)     # a wait inside the window after the lowering

    def test_a_lowering_that_held_a_window_is_not_put_back_a_later_wait_asks_its_own_need(self):
        self.down_and_back(sb.LS_LOWER_RUNS + 20, put_back=False)    # the lowering held LS_LOWER_RUNS runs before it

    @staticmethod
    def stop_after_lowering(helper, after):
        """SEAT2's pause(run): 0.4 s once, `after` runs past the last lowering the host's log has shown by then; a
        next lowering needs LS_LOWER_RUNS + LS_QUEUE2 runs, so none comes between. stop["at"]: the run it stopped at."""
        import re
        stop, seen = {}, {"pos": 0, "buf": b"", "last": None}

        def pause(r):
            if "at" in stop:
                return 0
            with open(helper.log_path, "rb") as f:
                f.seek(seen["pos"])
                seen["buf"] += f.read()
                seen["pos"] = f.tell()
            done, _, seen["buf"] = seen["buf"].rpartition(b"\n")
            for m in re.finditer(rb"input delay \d+ -> \d+ frames from frame (\d+) \(fewest", done):
                seen["last"] = int(m.group(1))
            if seen["last"] is None or r < seen["last"] + after:
                return 0
            stop["at"] = r
            return 0.4
        return pause, stop

    def down_and_back(self, after, put_back):
        import re
        names = ["HOST", "SEAT2"]
        out = self.players_v3(names, 12)
        out[1][1].pause, stop = self.stop_after_lowering(out[0][0], after)
        self.start_all(out)
        pads = [lambda r, i=i: ((r // 3) * 5 + i) & 0x3F for i in range(2)]      # a new pad every third run
        n = 1000
        self.play(out, n, pads)
        ref = out[0][1].bundles[:n]
        self.assertEqual(out[1][1].bundles[:n], ref)
        log = out[0][0].log()
        self.assertIn("hook takes LS_RATE", log)
        self.assertIn("every run", log)
        downs = [(int(a), int(b), int(c)) for a, b, c in
                 re.findall(r"input delay (\d+) -> (\d+) frames from frame (\d+) \(fewest", log)]
        self.assertTrue(downs, log[-3000:])
        self.assertIn("at", stop, log[-3000:])
        at = stop["at"]
        self.assertLess(downs[0][1], 12)
        self.assertLess(downs[0][2], at)
        last = [d for d in downs if d[2] < at][-1]
        self.assertEqual(put_back, at - last[2] < sb.LS_LOWER_RUNS)
        ups = [int(b) for b, f in re.findall(r"input delay \d+ -> (\d+) frames at frame (\d+)", log) if int(f) >= at]
        if put_back:
            self.assertTrue(ups and ups[0] >= last[0], log[-3000:])            # put back
        else:   # its own need, less than before (no raise at all when the lowering left that much)
            self.assertTrue(all(b < last[0] for b in ups), log[-3000:])

        def changes(seq):
            return [p for k, p in enumerate(seq) if k == 0 or p != seq[k - 1]]
        for i in range(2):                               # every pad a seat sent is played, in order, none dropped
            played = changes([row[i] for row in ref[12:]])
            sent = changes([pads[i](r) for r in range(n)])
            self.assertGreater(len(played), 200)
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



class EdgeSession(SessionBase):
    def test_with_sync_edge_every_seat_releases_the_same_bundles_with_no_host_in_between(self):
        """#20 C2: every helper started with --sync edge decides its own seat's pads and sends them to every other
        helper; each releases a frame once every seat's pad is in: the same bundles on every console."""
        names = ["HOST", "SEAT2", "SEAT3"]
        out = self.players(names, delay=3, args=["--sync", "edge"])
        self.start_all(out)
        self.play(out, 120)
        ref = out[0][1].bundles[:120]
        for _, s in out[1:]:
            self.assertEqual(s.bundles[:120], ref)
        for r in range(120):
            want = bytes(sb.ls_pad(pad_of(i)(r - 3)) if r >= 3 else 0 for i in range(3))
            self.assertEqual(ref[r], want, "frame %d" % r)
        for h, _ in out:
            self.assertIn("--sync edge", h.log())

    def test_four_seats_at_their_own_delays_with_changes_and_a_late_seat_play_identical_frames(self):
        """Per-seat delays (R11 15:32Z), from the session file's edge_sched: each seat plays its own console's pad at
        its own delay, changes land at the same frame on every console, and a console that stops 0.6 s holds every
        console without a frame differing."""
        names = ["HOST", "SEAT2", "SEAT3", "SEAT4"]
        sched = [[0, 2, 6], [0, 3, 9], [150, 4, 5], [200, 2, 3], [260, 1, 7]]
        out = self.players(names, delay=3, args=["--sync", "edge"], extra={"edge_sched": sched})
        self.start_all(out)

        def late(r, base=pad_of(2)):
            if r == 120:
                time.sleep(0.6)
            return base(r)
        self.play(out, 360, [pad_of(0), pad_of(1), late, pad_of(3)])
        ref = out[0][1].bundles[:360]
        for _, s in out[1:]:
            self.assertEqual(s.bundles[:360], ref)
        es = sb.EdgeSession(0, 4, 3, host=True)
        for f, x, d in sched:
            es.schedule(f, x - 1, d)
        for r in range(360):
            want = bytes(sb.ls_pad(pad_of(i)(es.sample(r, i))) if es.sample(r, i) >= 0 else 0 for i in range(4))
            self.assertEqual(ref[r], want, "frame %d" % r)
        self.assertEqual([es.delay_at(300, i) for i in range(4)], [7, 3, 9, 5])
        self.assertIn("seat 4 at delay 5 from frame 150", out[0][0].log())

    def test_a_seat_whose_helper_dies_plays_idle_from_the_same_frame_on_every_console(self):
        names = ["HOST", "SEAT2", "SEAT3"]
        out = self.players(names, delay=3, args=["--sync", "edge"])
        self.start_all(out)
        self.play(out, 90)
        out[2][0].stop(signal.SIGKILL)
        self.play(out[:2], 300)
        ref = out[0][1].bundles[:390]
        self.assertEqual(out[1][1].bundles[:390], ref)
        m = re.search(r"seat 3 \(SEAT3\): its helper silent 3 s; an idle pad from frame (\d+)", out[0][0].log())
        self.assertIsNotNone(m, out[0][0].log()[-3000:])
        x = int(m.group(1))
        self.assertTrue(90 <= x < 390)
        for r in range(390):
            want = sb.ls_pad(pad_of(2)(r - 3)) if 3 <= r < x else 0
            self.assertEqual(ref[r][2], want, "frame %d" % r)

    def test_a_session_file_start_that_falls_back_to_host_says_why_once(self):
        """A session-file start that falls back to host-decided (a seat's helper without --sync edge) says so once, at the
        start, naming that helper, as a room start does."""
        names = ["HOST", "SEAT2", "SEAT3"]
        path = session_file(self.dir, names, 3)
        out = []
        for i, nm in enumerate(names):
            args = ["--sync", "edge"] if nm != "SEAT2" else []
            h = test_e2e.HelperProc("p%d" % i, self.dir, self.mm, self.stun, nm, ["--session", path] + self.lan + args,
                                    udp=self.ports[i])
            self.helpers.append(h)
            s = LsSaturn(h)
            self.saturns.append(s)
            out.append((h, s))
        seats = []
        first = [threading.Thread(target=lambda s=s: seats.append(s.start())) for _, s in out[:2]]
        for t in first:
            t.start()
        time.sleep(3.0)                                          # SEAT3's console comes later: the host waits for it
        last = threading.Thread(target=lambda: seats.append(out[2][1].start()))
        last.start()
        for t in first + [last]:
            t.join()
        self.play(out, 60)
        self.assertEqual(out[0][1].bundles[:60], out[1][1].bundles[:60])
        off = [l for l in out[0][0].log().splitlines() if "--sync edge off" in l]
        self.assertEqual(len(off), 1, off)
        self.assertIn("SEAT2", off[0])
        self.assertNotIn("SEAT3", off[0].split("--sync edge off", 1)[1])

    def test_a_helper_without_sync_edge_keeps_the_session_on_the_host(self):
        names = ["HOST", "SEAT2"]
        out = self.players(names, delay=3)
        self.start_all(out)
        self.play(out, 60)
        self.assertEqual(out[0][1].bundles[:60], out[1][1].bundles[:60])
        self.assertNotIn("--sync edge", out[0][0].log())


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
            self.has = b[0]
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
        self.assertEqual([s.has for _, s in out], [sb.SAVE_OWN, 1, 1])     # only the host's game writes it back
        self.play(out, 20)
        self.assertIn("the host's save is here (1284 bytes)", out[1][0].log())

    def test_a_host_with_no_save_shares_none_and_every_console_plays_without_one(self):
        out = self.save_players(["HOST", "SEAT2"], [b"", b"SEAT2'S OWN" * 30])
        self.start_all(out)
        for _, s in out:
            self.assertEqual(s.shared, b"")
        self.assertEqual([s.has for _, s in out], [sb.SAVE_OWN, 1])


if __name__ == "__main__":
    unittest.main()
