"""emu/modem.py's 16550 under dlink's line models (SIM_RX_HOLD=1: hold, as a real NetLink; else drop, the old model).
Needs the kit's modem.py (KIT_RIG: Saturn_NetLink netlink/beetle-modem; skipped without one).
  KIT_RIG=.../netlink/beetle-modem python -m unittest -v test_modem"""

import heapq
import importlib
import json
import os
import sys
import unittest
from pathlib import Path

EMU = Path(os.environ.get("SBEMU_UNDER_TEST") or Path(__file__).resolve().parent.parent)
KIT = os.environ.get("KIT_RIG")


def make(hold):
    os.environ["SIM_RX_HOLD"] = "1" if hold else ""
    sys.path.insert(0, str(EMU))
    try:
        mod = importlib.import_module("modem")
    finally:
        sys.path.remove(str(EMU))
    m = mod.Modem()
    m.div = [8, 0]
    m.connected = True
    return m


def feed(m, data, t0):
    ch = m.char_ticks()
    for i, b in enumerate(data):
        heapq.heappush(m.pending, (t0 + i * ch, b))


def read_all(m, now):
    m.advance(now)
    out = bytes(m.rx)
    m.rx.clear()
    return out


@unittest.skipUnless(KIT and Path(KIT, "modem.py").is_file(), "KIT_RIG: the kit's beetle-modem folder")
class Fifo(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("SIM_RX_HOLD", None)

    def test_hold_never_overruns_and_keeps_order(self):
        m = make(True)
        ch = m.char_ticks()
        feed(m, bytes(range(40)), 0)
        self.assertEqual(read_all(m, 30 * ch), bytes(range(16)))
        self.assertEqual(m.overrun, 0)
        self.assertFalse(m.oe)
        self.assertEqual(m.status()["held"], 24)
        feed(m, bytes(range(40, 50)), 30 * ch)          # dlink's next frame, scheduled before the held bytes' ticks
        got = bytearray()
        for k in range(1, 40):
            got += read_all(m, 30 * ch + k * 4 * ch)
        self.assertEqual(bytes(got), bytes(range(16, 50)))
        self.assertEqual(m.overrun, 0)
        self.assertEqual(m.status()["held"], 0)

    def test_hold_lands_on_the_next_tick_not_at_the_read(self):
        m = make(True)
        ch = m.char_ticks()
        feed(m, bytes(range(20)), 0)
        self.assertEqual(len(read_all(m, int(20.5 * ch))), 16)
        m.advance(int(20.5 * ch) + ch // 10)            # a tenth of a character after the read: no tick yet
        self.assertEqual(len(m.rx), 0)
        m.advance(int(21.5 * ch))
        self.assertEqual(len(m.rx), 1)

    def test_drop_is_the_old_model(self):
        m = make(False)
        ch = m.char_ticks()
        feed(m, bytes(range(40)), 0)
        self.assertEqual(read_all(m, 40 * ch), bytes(range(16)))
        self.assertEqual(m.overrun, 24)
        self.assertEqual(m.status()["held"], 0)

    def test_a_dropped_call_loses_what_the_modem_held(self):
        m = make(True)
        feed(m, bytes(range(40)), 0)
        m.advance(30 * m.char_ticks())
        m.connected = False
        m.response("NO CARRIER", 30 * m.char_ticks())
        self.assertEqual(m.status()["held"], 0)

    def test_an_access_with_nothing_due_costs_nothing(self):
        """Each advance() is one console UART access. The hold walked its whole queue at a full FIFO and worked out the
        character time at every access: our pair's S1 line ran 27/35 fields a second against drop's 37/50 (36/49
        after this). Nothing new and nothing due is no work; a full FIFO moves the queue on in one step."""
        m = make(True)
        ch = m.char_ticks()
        feed(m, bytes(4000), 0)                         # a long backlog, the FIFO full from the first 16
        m.advance(20 * ch)
        calls = []
        orig = m.char_ticks
        m.char_ticks = lambda: calls.append(1) or orig()
        for k in range(1000):                           # a console polling LSR between two character ticks
            m.advance(20 * ch + k % 7)
        self.assertEqual(calls, [])
        before = [h[0] for h in list(m.held)[:3]]
        m.advance(40 * ch)                              # a full FIFO: every tick passes for the whole queue at once
        self.assertEqual([h[0] for h in list(m.held)[:3]], before)
        self.assertEqual(len(m.rx), 16)
        got = read_all(m, 41 * ch)
        self.assertEqual(len(got), 16)

    def test_a_snapshot_is_json(self):
        m = make(True)
        feed(m, bytes(range(40)), 0)
        m.advance(30 * m.char_ticks())
        d = json.loads(json.dumps(m.snapshot()))
        n = make(True)
        n.restore(d)
        self.assertEqual(n.status()["held"], m.status()["held"])


if __name__ == "__main__":
    unittest.main()
