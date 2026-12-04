#!/usr/bin/env python3
"""helper/labwire.py's disc-side half (the builders a fake disc sends with, the parsers of what the helper sends)
against its own helper-side half, so a fake disc and lab mode speak section 9's layouts. The real disc is
test_lab's job. python3 -m unittest -v test_labwire_disc"""

import os
import struct
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import test_e2e  # noqa: E402
import labwire as lw  # noqa: E402

sb = test_e2e.sb
lw.sb = sb
SES = 0x0ABCDEF1
HS = lw.hstamp(1, 2)


def head(pkt):
    got = sb.LtParser(lw.LAB_MIN).feed(pkt)
    assert len(got) == 1, got
    return got[0][1]


class HelperToDisc(unittest.TestCase):
    def test_each_message_parses_back(self):
        m = lw.parse_h2s(lw.T_STEP, head(lw.step(SES, 7, 2, lw.P_LINE, 1, HS, 90, b"\x01\x02"))[1:])
        self.assertEqual((m["session"], m["seq"], m["sstep"], m["probe"], m["attempt"], m["hs"], m["budget"],
                          m["params"]), (SES, 7, 2, lw.P_LINE, 1, (1, 2), 90, b"\x01\x02"))
        self.assertEqual(lw.parse_h2s(lw.T_GRANT, head(lw.grant(SES, 3, 3000))[1:])["ms"], 3000)
        self.assertEqual(lw.parse_h2s(lw.T_ABORT, head(lw.abort(SES, 0xFFFF, 1))[1:])["seq"], 0xFFFF)
        self.assertEqual(lw.parse_h2s(lw.T_PING, head(lw.ping(SES, 9, HS))[1:])["n"], 9)
        self.assertEqual(lw.parse_h2s(lw.T_GET, head(lw.get(SES, 900, 100))[1:])["n"], 100)
        pieces = lw.load(SES, 1, bytes(range(256)) * 3)
        got = [lw.parse_h2s(lw.T_LOAD, head(p)[1:]) for p in pieces]
        self.assertEqual([(g["off"], len(g["piece"]), g["total"]) for g in got], [(0, 512, 768), (512, 256, 768)])
        self.assertIsNone(lw.parse_h2s(lw.T_STEP, head(lw.step(SES, 1, 0, 0, 0, HS, 0, b"xyz"))[1:-1]))

    def test_params_round_trip(self):
        self.assertEqual(lw.parse_params(lw.P_LINE, lw.line_params(16, 0, 2, 0, 3600, 1)),
                         dict(size=16, rate=0, dir=2, mode=0, fields=3600, stamped=1))
        self.assertEqual(lw.parse_params(lw.P_DIAL, lw.dial_params(3, 1, 1, 0, 0, [(1, "AT\\N0"), (2, "AT&V1")])),
                         dict(setup=3, ec=1, comp=1, mod=0, rep=0, cmds=[(1, "AT\\N0"), (2, "AT&V1")]))
        self.assertEqual(lw.parse_params(lw.P_FIFO, lw.fifo_params(2, 1864, 48, 480, 120, 8, 120))["second_at"], 1864)
        self.assertEqual(lw.parse_params(lw.P_SEAT, lw.seat_params(1, 18000, 1, 0xDEAD, period=600))["seat"], 1)
        self.assertEqual(lw.parse_params(lw.P_DECODE, lw.decode_params(10, 2, 5, 100))["repeats"], 100)
        self.assertEqual(lw.parse_params(lw.P_XOR, lw.xor_params(4, 8, 1000))["groups"], 1000)
        with self.assertRaises(ValueError):
            lw.parse_params(lw.P_SEAT, b"\x01")


class DiscToHelper(unittest.TestCase):
    def test_ack_pong_sddone_parse(self):
        a = lw.parse(lw.T_ACK, lw.ack_body(SES, 4, lw.P_FIFO, 0, (100, 7), lw.ACK_RAW, 0))
        self.assertEqual((a["seq"], a["probe"], a["at"], a["flags"]), (4, lw.P_FIFO, (100, 7), lw.ACK_RAW))
        p = lw.parse(lw.T_PONG, lw.pong_body(SES, 5, (1, 2), (3, 4), 1, 9))
        self.assertEqual((p["n"], p["got"], p["sent"], p["state"], p["seq"]), (5, (1, 2), (3, 4), 1, 9))
        d = lw.parse(lw.T_SDDONE, lw.sddone_body(SES, 0, 16384, 9, 150, (20, 300), 1))
        self.assertEqual((d["bytes"], d["commands"], d["fields"], d["slowest"], d["overruns"]),
                         (16384, 9, 150, (20, 300), 1))
        self.assertEqual(lw.parse(lw.T_SDREQ, lw.sdreq_body(SES, 77))["pending"], 77)
        self.assertEqual(lw.parse(lw.T_DATA, lw.data_body(SES, 9, b"ab"))["data"], b"ab")

    def whole(self, probe, body, status=0):
        com = lw.common_block((10, 1), (70, 2), tpf16=3730 * 16, gap=40)
        r = lw.Results()
        out = [r.add(lw.parse(lw.T_RESULT, head(p)[1:])) for p in
               lw.result_packets(SES, 3, 1, probe, 0, status, com, body)]
        self.assertTrue(out[-1] is not None and all(o is None for o in out[:-1]))
        self.assertEqual(out[-1]["common"]["tpf16"], 3730 * 16)
        return out[-1]["result"]

    def test_results_round_trip_through_decode_result(self):
        man = b'{"format": 1}'
        r = self.whole(lw.P_IDENT, lw.ident_result("261204", "de3d59e", firmware="163", manifest=man))
        self.assertEqual((r["version"], r["commit"], r["satiator"], r["manifest"], r["manifest_ok"]),
                         ("261204", "de3d59e", True, man, True))
        r = self.whole(lw.P_IDENT, lw.ident_result("261204", "de3d59e", satiator=2, manifest=None))
        self.assertEqual((r["satiator"], r["manifest_status"]), (False, 12))
        r = self.whole(lw.P_LINE, lw.line_result(1, 2, 3, 4, 0, 0, 0, None, 5, (10, 20, 30, 40, 50)))
        self.assertEqual((r["cts_low"], r["rtt256"]["p99"]), (None, 40))
        r = self.whole(lw.P_DIAL, lw.dial_result(2, [(1, "OK", "OK\n"), (0, "ERROR", "ERROR\n")], "CONNECT 14400",
                                                 1500))
        self.assertEqual([c["result"] for c in r["commands"]], ["OK", "ERROR"])
        self.assertEqual(r["atd_fields"], 1500)
        st = dict(taken=1, lost=2, overruns=3, overrun_fields=4, most=16, hist=list(range(49)))
        self.assertEqual(self.whole(lw.P_FIFO, lw.fifo_result([st, st]))["steps"][1]["hist"][48], 48)
        self.assertEqual(self.whole(lw.P_DECODE, lw.decode_result_body(600, (1, 2, 3), 4, 5, 6))["crc"], 6)
        self.assertEqual(self.whole(lw.P_XOR, lw.xor_result((1, 2, 3), 4, 999, 1000))["correct"], 999)
        hist = [0] * 64
        hist[8] = 100
        r = self.whole(lw.P_SEAT, lw.seat_result(hist, stall_fields=5, stall_list=[(10, 20, 5)], longest=5, runs=900,
                                                 last_run=899, presses=list(range(10)), sent_presses=4,
                                                 hashes=list(range(12))))
        self.assertEqual((r["stalls"], r["stall_list"][0]["run"], r["presses"][9], r["hashes"], r["last_hashes"][0]),
                         (1, 10, 9, 12, 4))
        self.assertEqual(self.whole(lw.P_END, lw.end_result(12, 11, 0, 300000, 25))["windows"], 25)

    def test_a_long_result_comes_in_700_byte_slices(self):
        pkts = lw.result_packets(SES, 1, 0, lw.P_IDENT, 0, 0, lw.common_block(), bytes(2000))
        self.assertEqual(len(pkts), 3)
        self.assertEqual([lw.parse(lw.T_RESULT, head(p)[1:])["part"] for p in pkts], [0, 1, 2])


class StampsAndGo(unittest.TestCase):
    def test_b5_and_b7(self):
        h = head(lw.b5(0x1234, (0x12345, 99), 3, 7, (0x10001, 5), total=40))
        v = lw.parse_b5(h)
        self.assertEqual((v["seq"], v["tx"], v["src"], v["rx_seq"], v["rx"]), (0x1234, (0x2345, 99), 3, 7, (1, 5)))
        self.assertEqual(lw.parse_b7(head(lw.b7(4, 9, 0x10002, 3, 1))), dict(idx=4, seq=9, tx=(2, 3), flags=1))

    def test_go_v2_and_v1(self):
        g = lw.parse_go(lw.go_body(b"CONNECT 14400", b"\\N3W2", 0x7FF, b"261204-de3d59e"))
        self.assertEqual((g["ver"], g["lab_ver"], g["caps"], g["wire"], g["build"]), (2, 1, 0x7FF, 1, "261204-de3d59e"))
        g = lw.parse_go(lw.go_body(b"CONNECT", b"", go_ver=1))
        self.assertEqual((g["ver"], g["lab_ver"], g["connect"]), (1, 0, "CONNECT"))
        lt = sb.LinkTest(None)
        lt.begin(lw.go_body(b"CONNECT 2400", b"\\N0", build=b"x"))
        self.assertEqual((lt.sat_ver, lt.connect, lt.dial), (2, "CONNECT 2400", "\\N0"))

    def test_record_reads_back(self):
        data = lw.record(lw.R_NOTE, b"\x01\x00\x00\x00\x01" + bytes(6)) + lw.record(lw.R_END, b"x")
        self.assertEqual([t for t, _ in lw.records(data)[0]], [lw.R_NOTE, lw.R_END])


if __name__ == "__main__":
    unittest.main()
