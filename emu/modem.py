"""The kit's 16550 model (KIT_RIG/modem.py) as a bare wire for dlink.py: every byte the game sends
goes out, nothing is parsed as AT, no result codes of its own; DCD follows connect/disconnect."""
import importlib.util
import os
import sys

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("kit_modem", os.path.join(os.environ["KIT_RIG"], "modem.py"))
kit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kit)


class Modem(kit.Modem):
    def response(self, s, now):
        pass

    def advance(self, now):
        self.clock = now
        cap = int(os.environ.get("SIM_RX_CAPACITY", "16"))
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

    def mmio(self, a, op, value, ts):
        if op == 5:                     # rig/smpccore.sh's core: an SMPC command (a), for the NetLink's power
            self.trace.append([self.clock, "SMPC", a])
            return 0
        return kit.Modem.mmio(self, a, op, value, ts)
