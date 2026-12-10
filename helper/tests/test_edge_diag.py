#!/usr/bin/env python3
"""--sync edge diagnostics (#20 freeze 16457397, R11 yes at 19:35:45Z): a D_LS_EDGE that _on_edge drops is logged
(rate-limited, its sender, size and first bytes); every edge helper, host or not, logs its edge state every
LS_REPORT_S and answers `ctl edge`; a release that waits over EDGE_STALL_S names its frame and the seats it waits on.
Simulated net and clock (test_rooms, test_edge_end's consoles).  /usr/bin/python3 -m unittest -v test_edge_diag"""

import logging
import struct
import types
import unittest

import test_edge_end
import test_rooms

sb = test_rooms.sb


class Lines(logging.Handler):
    """Every sbhelper message, kept (assertLogs cannot say a line did NOT come)."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.msgs = []

    def emit(self, record):
        self.msgs.append(record.getMessage())

    def having(self, text):
        return [m for m in self.msgs if text in m]


class EdgeDiag(test_rooms.Rooms):
    def setUp(self):
        super().setUp()
        self.lines = Lines()
        lg = logging.getLogger("sbhelper")
        lg.addHandler(self.lines)
        self.addCleanup(lg.removeHandler, self.lines)
        self.addCleanup(lg.setLevel, lg.level)
        lg.setLevel(logging.INFO)               # the default (WARNING) would hide the INFO lines under test

    def game(self):
        a, b, cons = test_edge_end.HostEndsWithCtlMenu.start(self, "edge")
        self.cons = cons
        return a, b

    def run_for(self, secs):
        for _ in range(int(secs / 0.05)):
            for c in self.cons:
                c.tick()
            self.advance(0.05, dt=0.05)

    def peer(self, l, name):
        return [p for p in l.peers.values() if p.name == name][0]

    # (1)
    def test_a_malformed_edge_datagram_is_logged_with_its_sender_size_and_first_bytes(self):
        a, b = self.game()
        body = struct.pack(">I", b.ls.sid) + b"\x01\x02\x03"
        b.ls._on_edge(self.peer(b, "A"), body)
        got = self.lines.having("dropped a D_LS_EDGE")
        self.assertEqual(len(got), 1, self.lines.msgs[-5:])
        self.assertIn("from A", got[0])
        self.assertIn("3 B", got[0])
        self.assertIn("010203", got[0])
        self.assertRegex(got[0], r"error|Error")
        for _ in range(5):                          # more within the window: counted, not logged
            b.ls._on_edge(self.peer(b, "A"), body)
        self.assertEqual(len(self.lines.having("dropped a D_LS_EDGE")), 1)
        self.run_for(sb.EDGE_DROP_LOG_S + 0.1)    # the game plays on (silent consoles would end it)
        self.assertIsNotNone(b.ls.edge)
        b.ls._on_edge(self.peer(b, "A"), body)
        got = self.lines.having("dropped a D_LS_EDGE")
        self.assertEqual(len(got), 2)
        self.assertIn("5 more dropped since", got[1])

    def test_a_datagram_of_another_session_is_not_a_drop(self):
        a, b = self.game()
        b.ls._on_edge(self.peer(b, "A"), struct.pack(">I", (b.ls.sid + 1) & 0xFFFFFFFF) + b"\x01\x02\x03")
        self.assertEqual(self.lines.having("dropped a D_LS_EDGE"), [])

    # (2)
    def test_every_edge_helper_host_and_not_logs_its_edge_state_every_10_s(self):
        a, b = self.game()
        n0 = {l.name: len([m for m in self.lines.having("edge state") if ("%08X" % l.ls.sid) in m]) for l in (a, b)}
        self.run_for(sb.LS_REPORT_S + 0.5)
        for l in (a, b):
            got = [m for m in self.lines.having("edge state") if ("%08X" % l.ls.sid) in m]
            self.assertGreaterEqual(len(got), 1, "%s logged its edge state" % l.name)
        st = self.lines.having("edge state")[-1]
        for word in ("decided", "released", "horizon", "held P1", "P2", "heard", " B"):
            self.assertIn(word, st)
        self.assertTrue(any(m for m in self.lines.having("edge state") if "seat 2" in m), "the non-host's line")
        self.assertTrue(sum(n0.values()) >= 0)

    def test_ctl_edge_dumps_the_state_and_says_when_there_is_no_edge_game(self):
        a, b = self.game()
        dr = sb.DebugRemote.__new__(sb.DebugRemote)
        dr.srv, dr.h = types.SimpleNamespace(conn=None), types.SimpleNamespace(links=b)
        out = dr.command(["edge"])
        self.assertTrue(out.startswith("ok edge"), out)
        for word in ("decided", "released", "horizon", "held P1"):
            self.assertIn(word, out)
        dr.h = types.SimpleNamespace(links=None)
        self.assertTrue(dr.command(["edge"]).startswith("error"))

    # (3)
    def test_a_release_that_waits_over_2_s_names_its_frame_and_the_seat(self):
        """The 16457397 freeze: one helper's D_LS_EDGE stops decoding at the other. B's release stops at the first
        frame it lacks A's pad for; past EDGE_STALL_S it says so (and the drops are logged)."""
        a, b = self.game()

        def bad(data, now):
            raise ValueError("D_LS_EDGE: short")
        b.ls.edge.receive = bad
        self.run_for(sb.EDGE_STALL_S + 1.5)
        got = [m for m in self.lines.having("release stalled") if ("%08X" % b.ls.sid) in m]
        self.assertTrue(got, self.lines.msgs[-8:])
        self.assertRegex(got[0], r"release stalled at frame \d+ waiting on seat 1 \(A\) for [2-9]\.\d s")
        f = int(got[0].split("frame ")[1].split()[0])
        self.assertEqual(f, b.ls.edge.next_rel)
        self.assertTrue(self.lines.having("dropped a D_LS_EDGE from A"))

    def test_a_game_that_plays_on_logs_no_stall(self):
        a, b = self.game()
        self.run_for(sb.EDGE_STALL_S + 2.0)
        self.assertEqual(self.lines.having("release stalled"), [])


class Core(unittest.TestCase):
    def test_waiting_names_the_seats_a_frame_lacks_under_the_horizon(self):
        es = sb.EdgeSession(0, 2, 3, host=True, width=2)
        for r in range(10):
            es.own(r, 0)
        es.release()
        f, missing = es.waiting()
        self.assertEqual((f, missing), (0, [1]))
        es._put(1, 0, 0)
        es.release()
        self.assertEqual(es.waiting(), (1, [1]))

    def test_receive_keeps_each_sender_seats_last_size(self):
        a = sb.EdgeSession(0, 2, 3, host=True, width=2)
        b = sb.EdgeSession(1, 2, 3, width=2)
        for r in range(5):
            a.own(r, 0)
        data = a.send(1.0)
        b.receive(data, 1.0)
        self.assertEqual(b.rx_size[0], len(data))


if __name__ == "__main__":
    unittest.main()
