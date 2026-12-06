"""emu/modem.py's UART for rig/simtime.py with the hook's hot register accesses (LSR, RBR, MSR reads, the quirk write)
answered without the kit's general path; every result and state change is the same (SIMTIME_SLOW_MODEM=1 A/Bs it).
absent: the scratch register reads 0xFF, so a stock disc's NetLink launcher boots the game rather than its menu."""
import importlib.util
import os

_spec = importlib.util.spec_from_file_location(
    "rig_modem", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "emu",
                              "modem.py"))
rig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rig)
kit = rig.kit
RBR, LSR, MSR, SCR, QUIRK = 0x5895001, 0x5895015, 0x5895019, 0x589501D, 0x582503D


class Modem(rig.Modem):
    def __init__(self):
        super().__init__()
        self._cap = int(os.environ.get("SIM_RX_CAPACITY", "16"))
        self._slow = bool(os.environ.get("SIM_BOOT_IRQ") or os.environ.get("SIMTIME_SLOW_MODEM") or kit.TRACE_IO)
        self.absent = False             # the scratch register reads open bus: a stock disc's launcher sees no modem

    def advance(self, now):
        if self._slow:
            return rig.Modem.advance(self, now)
        self.clock = now
        p = self.pending
        while p and p[0][0] <= now:
            _, b = kit.heapq.heappop(p)
            if len(self.rx) >= self._cap:
                self.overrun += 1
                self.oe = True
            else:
                self.rx.append(b)
                self.rx_last = now
        tx = self.tx
        while tx and tx[0][0] <= now:
            due, b = tx.popleft()
            if not tx:
                self.thre_irq = True
            self.sent.append([due, b])

    def mmio(self, a, op, value, ts):
        if self.absent and op == 0 and a | 1 == SCR:
            self.advance(self.base + max(0, ts))
            return 0xFF
        if self._slow or op > 1:
            return rig.Modem.mmio(self, a, op, value, ts)
        a |= 1
        if op == 0 and a == LSR:
            self.advance(self.base + max(0, ts))
            v = (0x60 if not self.tx else 0) | bool(self.rx) | (2 if self.oe else 0)
            self.oe = False
        elif op == 0 and a == RBR and not self.reg[3] & 128:
            now = self.base + max(0, ts)
            self.advance(now)
            self.rx_last = now
            v = self.rx.popleft() if self.rx else 0
        elif op == 0 and a == MSR:
            self.advance(self.base + max(0, ts))
            v = 0x30 | (0x80 if self.connected and "nodcd" not in kit.MIMIC else 0) | self.msr_delta
            self.msr_delta = 0
        elif op == 1 and a == QUIRK:
            self.advance(self.base + max(0, ts))
            v = self.io[a] = value & 255
        else:
            return rig.Modem.mmio(self, a, op, value, ts)
        return v | (0x10000 if self.reg[4] & 8 and self.irq_id() != 1 else 0)
