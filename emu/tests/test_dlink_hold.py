"""emu/dlink.py's line glue under --line-model hold and drop, in this process: the line thread's tick every 1 ms, one
step a field, and in place of Beetle emu/modem.py's 16550 read once a field (as lab S4 FIFO x1 does). Replays R11's
S43C0ED3 FIFO x1 (see test_modemline.py) at sbemu's line 14400,15. Needs the kit's modem.py (KIT_RIG; skipped
without one); the daemon and the core are not used.
  KIT_RIG=.../netlink/beetle-modem python -m unittest -v test_dlink_hold"""

import collections
import heapq
import importlib
import os
import sys
import threading
import time
import types
import unittest
from pathlib import Path

EMU = Path(os.environ.get("SBEMU_UNDER_TEST") or Path(__file__).resolve().parent.parent)
KIT = os.environ.get("KIT_RIG")
HZ = 28636360
FIELD = 1 / 59.94
S43_X1_SENT = [959, 1200, 1440, 1680, 1921, 2160, 2399, 2640]
CHUNK = 256


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t


class FakeWorker:
    """The worker's step: incoming bytes into the modem, one field of emulated time, the FIFO read once mid-field."""

    def __init__(self, modem):
        self.m, self.clock, self.taken, self.most = modem, 0, bytearray(), 0
        self.ticks = int(HZ * FIELD)

    def ask(self, req):
        for due, b in req.get("incoming", ()):
            heapq.heappush(self.m.pending, (due, b))
        self.m.advance(self.clock + self.ticks // 2)
        got = bytes(self.m.rx)
        self.m.rx.clear()
        self.taken += got
        self.most = max(self.most, len(got))
        self.clock += self.ticks
        self.m.advance(self.clock)
        r = self.m.status()
        r.update(clock=self.clock)
        return r


def load(hold):
    """dlink and modem imported with dlink's required RIG and NLB set only meanwhile (later tests' children must not
    inherit them); SIM_RX_HOLD stays for the Modem made next (tearDown clears it)."""
    saved = {k: os.environ.get(k) for k in ("RIG", "NLB")}
    os.environ.setdefault("RIG", str(EMU))
    os.environ.setdefault("NLB", str(EMU))
    os.environ["SIM_RX_HOLD"] = "1" if hold else ""
    sys.path.insert(0, str(EMU))
    try:
        modem = importlib.import_module("modem")
        dlink = importlib.import_module("dlink")
    finally:
        sys.path.remove(str(EMU))
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return dlink, modem


def make_rig(model):
    """A dlink Rig with its call state as __init__ leaves it for --line 14400,15 --line-model MODEL, minus the daemon,
    the helper and the worker process."""
    dlink, modem = load(model == "hold")
    clock = Clock()
    dlink.time = types.SimpleNamespace(monotonic=clock.monotonic, sleep=lambda s: None, time=time.time,
                                       strftime=time.strftime)
    r = dlink.Rig.__new__(dlink.Rig)
    r.say = lambda msg: None
    r.wire = dlink.Wire()
    r.modem = types.SimpleNamespace(port=types.SimpleNamespace(_online=True))
    m = modem.Modem()
    m.div, m.connected = [8, 0], True
    r.w = FakeWorker(m)
    r.clock = r.next_due = r.rx_level = r.overrun = r.frames = r.fps_frames = r.step_bytes = 0
    r.inflight = collections.deque()
    r.rts, r.honour_rts, r.fifo_hold, r.force_off = True, False, False, False
    r.step_ms = r.prev_step_ms = 0.0
    r.fps_at = clock.t
    r.frame_ticks = int(HZ / dlink.FPS)
    r.div = [8, 0]
    r.dp = None
    r.watch, r.watched, r.wlog = [], {}, None
    r.hold = model == "hold"
    r.ring, r.dreampi = dlink.RING, dlink.DREAMPI_HOLD
    r.line = dlink.ModemLine(14400, 0.015)
    if r.hold:
        r.line.hold["down"] = r.ring
        r.wire.full = r.path_full
    r.worker_held = 0
    r.line_report = clock.t + 1e9
    return r, clock


def replay(model, sent):
    """The helper writes each field's share unless the path is full (then it waits: counted as slowed)."""
    rig, clock = make_rig(model)
    sender, seq, slowed = bytearray(), 0, 0
    for total in sent:
        for f in range(120):
            n = total * (f + 1) // 120 - total * f // 120
            sender += bytes((seq + i) & 0xFF for i in range(n))
            seq += n
            end = clock.t + FIELD
            while clock.t < end:
                if sender:                  # the daemon's socket reads: one write each, of up to CHUNK
                    if rig.wire.full is not None and rig.wire.full():
                        slowed += 1
                    else:
                        rig.wire.write(bytes(sender[:CHUNK]))
                        del sender[:CHUNK]
                rig.line_tick()
                clock.t += 0.001
            rig.step(1)
    w = rig.w
    gaps = sum(1 for a, b in zip(w.taken, w.taken[1:]) if b != (a + 1) & 0xFF)
    return dict(overruns=w.m.overrun, gaps=gaps, taken=len(w.taken), most=w.most, slowed=slowed,
                held=len(sender) + rig.path_held() + len(w.m.rx), path=rig.path_held(), sent=seq)


@unittest.skipUnless(KIT and Path(KIT, "modem.py").is_file(), "KIT_RIG: the kit's beetle-modem folder")
class Glue(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("SIM_RX_HOLD", None)

    def test_hold_s43_x1(self):
        r = replay("hold", S43_X1_SENT)
        self.assertEqual(r["overruns"], 0)
        self.assertEqual(r["gaps"], 0)
        self.assertEqual(r["slowed"], 0)
        self.assertLessEqual(r["most"], 17)
        self.assertEqual(r["taken"] + r["held"], r["sent"], "nothing lost")
        self.assertAlmostEqual(r["held"], 1542, delta=200)          # S43C0ED3: 1542 B not taken by the end

    def test_drop_s43_x1_overruns(self):
        r = replay("drop", S43_X1_SENT)
        self.assertGreater(r["overruns"], 1000)
        self.assertGreater(r["gaps"], 0)

    def test_hold_past_line_rate_slows_the_sender(self):
        r = replay("hold", [60 * 120] * 3)
        self.assertEqual(r["overruns"], 0)
        self.assertEqual(r["gaps"], 0)
        self.assertGreater(r["slowed"], 0)
        self.assertEqual(r["taken"] + r["held"], r["sent"])
        self.assertLessEqual(r["path"], 767 + 4096 + CHUNK)        # the rest waits at the sender
        self.assertGreaterEqual(r["path"], 767 + 4096 - 128)

    def test_a_full_path_makes_the_daemons_write_wait(self):
        dlink, _ = load(True)
        w = dlink.Wire()
        gate = threading.Event()
        w.full = lambda: not gate.is_set()
        t = threading.Thread(target=w.write, args=(b"abc",))
        t.start()
        t.join(0.2)
        self.assertTrue(t.is_alive())
        self.assertEqual(len(w.to_game), 0)
        gate.set()
        t.join(2)
        self.assertEqual(bytes(w.to_game), b"abc")


if __name__ == "__main__":
    unittest.main()
