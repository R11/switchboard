#!/usr/bin/env python3
"""How often the MiSTer daemon (NLB's SaturnPort, as rig/dlink.py runs it) reads what its Saturn sent: dlink's Wire has
no fd, so a read with an empty buffer sleeps out its timeout. Feeds the port a 7-byte packet every field, reads it as
netlink.py's serial_reader does (timeout 0.05, one byte, then what waits), and prints the reads' spacing and size.
rig/simtime.py --deliver rig models this as DAEMON_POLL_S.

  NLB=<bridge copy> /usr/bin/python3 rig/daemonpoll.py [SECS]
"""
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.environ.get("NLB", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/bridge"))
from saturn_port import SaturnPort  # noqa: E402


class Wire:
    fd = None

    def __init__(self):
        self.lock, self.buf = threading.Lock(), bytearray()

    def open(self):
        pass

    def close(self):
        pass

    def probe(self):
        return True

    def read(self):
        with self.lock:
            out = bytes(self.buf)
            self.buf.clear()
        return out

    def write(self, data):
        pass

    def set_dcd(self, on):
        pass


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
    w = Wire()
    port = SaturnPort(w, port_name="probe", baudrate=115200)
    port._online, port.timeout = True, 0.05
    done = threading.Event()

    def feed():
        t0, k = time.monotonic(), 0
        while not done.is_set():
            k += 1
            time.sleep(max(0.0, t0 + k / 59.94 - time.monotonic()))
            with w.lock:
                w.buf += b"\xa4" + bytes(6)
    threading.Thread(target=feed, daemon=True).start()
    sizes, gaps, last, end = [], [], None, time.monotonic() + secs
    while time.monotonic() < end:
        d = port.read(1)
        if not d:
            continue
        n = port.in_waiting
        if n:
            d += port.read(n)
        now = time.monotonic()
        if last is not None:
            gaps.append(now - last)
        last = now
        sizes.append(len(d) / 7.0)
    done.set()
    gaps.sort()
    print("%d reads; packets a read: median %.1f, mean %.2f, most %.0f; ms between reads: median %.1f, p90 %.1f" % (
        len(sizes), statistics.median(sizes), statistics.mean(sizes), max(sizes), 1000 * statistics.median(gaps),
        1000 * gaps[int(0.9 * len(gaps))]))


if __name__ == "__main__":
    main()
