"""emu/modemline.py against a real NetLink + DreamPi: R11's session S43C0ED3 (gist ffceab749a4e4a3eaa0413f45eb6de9d,
CONNECT 14400, lab S4 FIFO x1/x2). Its helper offered 8-22 B a field in eight steps of 120 fields; the console read
its FIFO once a field (x1) or twice (x2). Real hardware held: x1 took ~16 B a field with 0 overruns and 0 pattern
gaps, and ~1.5 KB stayed in the path; x2 took nearly all it was offered.
  python -m unittest -v test_modemline"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.environ.get("SBEMU_UNDER_TEST") or str(Path(__file__).resolve().parent.parent))
import modemline  # noqa: E402
from modemline import ModemLine, Uart16550  # noqa: E402

FIELD = 1 / 59.94
FIFO = 16
S43_X1_SENT = [959, 1200, 1440, 1680, 1921, 2160, 2399, 2640]       # results.jsonl, helper.fifo_sent
S43_X1_TAKEN = [904, 1188, 1427, 1674, 1899, 1923, 1921, 1921]
S43_X2_SENT = [957, 1201, 1439, 1680, 1920, 2165, 2395, 2640]
S43_X2_TAKEN = [912, 1188, 1439, 1673, 1910, 2165, 2396, 2638]


class Call:
    """The helper -> Saturn direction of one call: the helper's own queue (what the path refused: the sender slowed),
    the DreamPi side, the modem line at S43C0ED3's 14400 bps and 60 ms one way (R11's real lines: round trips of
    106-129 ms; 120 ms one way starves the FIFO once flow control releases under XON), the NetLink modem and its
    16550."""

    def __init__(self, mode, bps=14400, owd=0.060):
        self.mode = mode
        self.line = ModemLine(bps, owd)
        self.uart = Uart16550(8, mode=mode)
        self.path = modemline.DownPath(self.line, self.uart, mode=mode)
        self.sender = bytearray()
        self.seq = 0
        self.expect = 0
        self.gaps = 0
        self.slowed = 0             # bytes the sender held back at some tick because the path was full

    def offer(self, n):
        self.sender += bytes((self.seq + i) & 0xFF for i in range(n))
        self.seq += n

    def tick(self, now):
        took = self.path.offer(bytes(self.sender), now)
        self.slowed += len(self.sender) - took
        del self.sender[:took]
        self.path.tick(now)

    def read(self, now):
        data, _ = self.uart.read(now)
        for b in data:
            if b != self.expect & 0xFF:
                self.gaps += 1
            self.expect = b + 1
        return len(data)


def run(mode, sent, reads=1, per_tick=0.001):
    """Each step's bytes offered evenly over its 120 fields, the FIFO read `reads` times a field; per step:
    taken, overruns, the most one read took. Returns (rows, call)."""
    c = Call(mode)
    rows = []
    t = 0.0
    for total in sent:
        per = [total * (f + 1) // 120 - total * f // 120 for f in range(120)]
        row = dict(taken=0, overruns=0, most=0)
        ov0 = c.uart.overruns
        for f in range(120):
            c.offer(per[f])
            start = t
            marks = [start + FIELD * k / reads for k in range(reads)]
            while t < start + FIELD:
                c.tick(t)
                while marks and marks[0] <= t:
                    marks.pop(0)
                    n = c.read(t)
                    row["taken"] += n
                    row["most"] = max(row["most"], n)
                t += per_tick
        row["overruns"] = c.uart.overruns - ov0
        rows.append(row)
    return rows, c


def held(c):
    return len(c.sender) + c.path.held()


class S43C0ED3(unittest.TestCase):
    def test_x1_holds_like_the_real_netlink(self):
        rows, c = run("hold", S43_X1_SENT)
        self.assertEqual(sum(r["overruns"] for r in rows), 0)
        self.assertEqual(c.gaps, 0)
        self.assertEqual(c.slowed, 0, "S43C0ED3's helper was never slowed: its 14399 B all went out on time")
        for k, (r, sent) in enumerate(zip(rows, S43_X1_SENT)):
            if sent > FIFO * 120:       # steps 5-7: more than one FIFO a read
                self.assertAlmostEqual(r["taken"] / 120.0, 16.0, delta=0.3, msg="step %d" % k)
                self.assertLessEqual(r["most"], FIFO + 1)
            self.assertAlmostEqual(r["taken"], S43_X1_TAKEN[k], delta=0.03 * S43_X1_TAKEN[k], msg="step %d" % k)
        backlog = sum(S43_X1_SENT) - sum(r["taken"] for r in rows)
        self.assertAlmostEqual(backlog, sum(S43_X1_SENT) - sum(S43_X1_TAKEN), delta=150)    # real: 1542 B
        self.assertEqual(held(c), backlog, "every byte not taken is still held somewhere; none lost")

    def test_x1_the_old_model_drops(self):
        rows, c = run("drop", S43_X1_SENT)
        self.assertGreater(sum(r["overruns"] for r in rows[5:]), 0)
        self.assertGreater(c.gaps, 0)

    def test_x2_takes_nearly_everything(self):
        rows, c = run("hold", S43_X2_SENT, reads=2)
        self.assertEqual(sum(r["overruns"] for r in rows), 0)
        self.assertEqual(c.gaps, 0)
        for k, r in enumerate(rows):
            self.assertAlmostEqual(r["taken"], S43_X2_TAKEN[k], delta=0.03 * S43_X2_TAKEN[k], msg="step %d" % k)
            self.assertLessEqual(r["most"], FIFO)

    def test_past_line_rate_the_sender_is_slowed_not_dropped(self):
        rows, c = run("hold", [60 * 120] * 4)                   # 60 B a field: past the line and the DTE rate
        self.assertEqual(sum(r["overruns"] for r in rows), 0)
        self.assertEqual(c.gaps, 0)
        self.assertGreater(c.slowed, 0)
        self.assertLessEqual(c.path.held(), modemline.RING + modemline.DREAMPI_HOLD + modemline.ModemLine.N401)
        self.assertGreaterEqual(c.path.held(), modemline.XOFF + modemline.DREAMPI_HOLD - modemline.ModemLine.N401)


class Uart(unittest.TestCase):
    def test_hold_keeps_order_and_the_char_clock(self):
        u = Uart16550(8, mode="hold")
        ch = modemline.char_s(8)
        u.arrive(bytes(range(40)), 0.0)                        # 40 B at one a character: the FIFO fills at 16
        got, oe = u.read(30 * ch)
        self.assertEqual(got, bytes(range(16)))
        self.assertFalse(oe)
        u.arrive(bytes(range(40, 50)), 30 * ch)                # more behind the held bytes
        got, _ = u.read(30 * ch + 0.1 * ch)                    # just after the read: no tick yet
        self.assertEqual(got, b"")
        got, _ = u.read(1.0)
        self.assertEqual(got, bytes(range(16, 32)))
        rest = bytearray()
        for k in range(10):
            rest += u.read(1.0 + (k + 1) * 0.02)[0]
        self.assertEqual(bytes(rest), bytes(range(32, 50)))
        self.assertEqual(u.overruns, 0)

    def test_drop_is_the_old_model(self):
        u = Uart16550(8, mode="drop")
        u.arrive(bytes(range(40)), 0.0)
        got, oe = u.read(1.0)
        self.assertEqual(got, bytes(range(16)))
        self.assertTrue(oe)
        self.assertEqual(u.overruns, 24)
        self.assertEqual(Uart16550(8).mode, "hold")


class Line(unittest.TestCase):
    def test_no_hold_is_the_old_line(self):
        a, b = ModemLine(14400, 0.015), ModemLine(14400, 0.015)
        b.hold["down"] = None
        for ln in (a, b):
            ln.push("down", bytes(1000), 0.0)
            ln.tick(5.0)
        self.assertEqual(a.take("down"), b.take("down"))

    def test_flow_control_asserts_at_361_and_releases_under_150(self):
        """R11's step 2 review (the step-3 model; their decomp, unverified): the NetLink asserts flow control once its
        ring holds ~361 B received from the line and not yet handed on, and releases it under 150 B; 767 B is the hard
        bound. The model stopped the line only at a full ring (counting bytes in the air), ~400 B deeper."""
        ln = ModemLine(14400, 0.05)
        ln.hold["down"], ln.xoff["down"], ln.xon["down"] = modemline.RING, modemline.XOFF, modemline.XON
        ln.push("down", bytes(3000), 0.0)
        for k in range(1, 300):                         # 3 s, nothing taken: the ring fills, then the line stops
            ln.tick(k * 0.01)
        held = len(ln.dirs["down"]["out"])
        self.assertTrue(modemline.XOFF <= held < modemline.XOFF + 2 * ModemLine.N401, held)   # frames in the air land
        self.assertLessEqual(held, modemline.RING)
        sent = ln.sent["down"][0]
        ln.take("down", held - 200)                     # 200 still held: over XON, still stopped
        for k in range(300, 400):
            ln.tick(k * 0.01)
        self.assertEqual(ln.sent["down"][0], sent)
        ln.take("down", 60)                             # 140: under XON, the line goes again
        for k in range(400, 500):
            ln.tick(k * 0.01)
        self.assertGreater(ln.sent["down"][0], sent)
        self.assertLessEqual(len(ln.dirs["down"]["out"]), modemline.RING)

    def test_the_ring_stops_the_line(self):
        ln = ModemLine(14400, 0.0)
        ln.hold["down"] = 300
        ln.push("down", bytes(1000), 0.0)
        ln.tick(5.0)
        first = ln.take("down")
        self.assertGreater(len(first), 200)
        self.assertLessEqual(len(first), 300)
        self.assertEqual(ln.queued("down"), 1000 - len(first))    # the rest waits at the sending modem
        ln.ext["down"] = 100                                      # the receiver still holds 100 of them
        ln.tick(10.0)
        second = ln.take("down")
        self.assertLessEqual(len(second), 200)
        self.assertEqual(first + second, bytes(len(first) + len(second)))


if __name__ == "__main__":
    unittest.main()
