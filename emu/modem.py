"""The kit's 16550 model (KIT_RIG/modem.py) as a bare wire for dlink.py: every byte the game sends
goes out, nothing is parsed as AT, no result codes of its own; DCD follows connect/disconnect.

SIM_RX_HOLD=1 (dlink --line-model hold, the default): the Saturn's modem holds what the FIFO has no room for, as a real
NetLink does (R11's S43C0ED3; emu/modemline.py): each byte lands on the modem's character clock, and while the FIFO
is full the byte waits and the clock ticks on, so it lands on the first tick after a read makes room. Bytes queued
behind it keep their order whatever dlink scheduled them for. Unset: the old model, a byte due on a full FIFO is lost
(an overrun)."""
import collections
import heapq
import importlib.util
import os
import sys

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("kit_modem", os.path.join(os.environ["KIT_RIG"], "modem.py"))
kit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kit)


class Modem(kit.Modem):
    def __init__(self):
        super().__init__()
        self.hold = os.environ.get("SIM_RX_HOLD") == "1"
        self.cap = int(os.environ.get("SIM_RX_CAPACITY", "16"))
        # hold: (due less shift, byte) in arrival order, each a character after the last. A full FIFO moves every one
        # on by whole characters: shift does that for all at once (each advance() is one console UART access: a
        # walk of the queue there cost our pair 10-14% of its fields a second under LINE)
        self.held = collections.deque()
        self.shift = 0

    def response(self, s, now):
        if not self.connected:          # the worker's disconnect: what the modem held for the call dies with it
            self.held.clear()

    def advance(self, now):
        self.clock = now
        cap = self.cap
        if self.hold:
            self._hold(now, cap)
        while self.pending and self.pending[0][0] <= now:
            _, b = kit.heapq.heappop(self.pending)
            if len(self.rx) >= cap:
                self.overrun += 1
                self.oe = True
            else:
                self.rx.append(b)
                self.rx_last = now
        while self.tx and self.tx[0][0] <= now:
            due, b = self.tx.popleft()
            if not self.tx:
                self.thre_irq = True
            self.sent.append([due, b])

    def _hold(self, now, cap):
        held = self.held
        if not self.pending and (not held or held[0][0] + self.shift > now):
            return                      # most accesses: nothing new, nothing due
        ch = self.char_ticks()
        while self.pending:
            due, b = heapq.heappop(self.pending)
            if held:
                due = max(due, held[-1][0] + self.shift + ch)
            held.append((due - self.shift, b))
        while held and held[0][0] + self.shift <= now:
            if len(self.rx) >= cap:     # full: every tick up to `now` passes; the queue keeps its spacing
                self.shift += ((now - held[0][0] - self.shift) // ch + 1) * ch
                break
            self.rx.append(held.popleft()[1])
            self.rx_last = now

    def snapshot(self):
        d = kit.Modem.snapshot(self)
        d["held"] = [list(h) for h in self.held]        # JSON (a save state)
        return d

    def restore(self, d):
        kit.Modem.restore(self, d)
        self.held = collections.deque(tuple(h) for h in d.get("held", []))

    def status(self):
        n = len(self.held) + len(self.pending)
        r = kit.Modem.status(self)
        r["held"] = n                   # bytes the modem holds for the FIFO (dlink's ring credit)
        return r

    def mmio(self, a, op, value, ts):
        if op == 5:                     # rig/smpccore.sh's core: an SMPC command (a), for the NetLink's power
            self.trace.append([self.clock, "SMPC", a])
            return 0
        return kit.Modem.mmio(self, a, op, value, ts)
