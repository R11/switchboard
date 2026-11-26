#!/usr/bin/env python3
"""pinetlink.py: a DreamPi's netlink.py (its transparent server, as dreampi.py runs it for 7926) between a modelled
modem line and the helper, with a scripted link test Saturn on the far end. Mac-only, no hardware.

  /usr/bin/python3 rig/pinetlink.py --netlink netlink.py [--sbhelper helper/sbhelper.py] [--down 1440] [--up 1440]
                                    [--size 128] [--every 4] [--secs 30] [--connect BPS] [--json]

netlink.py: a copy of the Pi's /home/pi/dreampi/netlink.py (scp pi:dreampi/netlink.py). The Saturn runs the link test
(echo only, SIZE bytes every EVERY fields) for SECS, then leaves as the disc does: BYE, its modem's +++ (passed on as
data), then carrier drops and the DreamPi's modem says NO CARRIER. Prints whether netlink.py's session returned and
the round trips the Saturn saw."""

import argparse
import importlib.util
import json
import logging
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import types

MODEM_BUF = 1024            # bytes the DreamPi's modem takes before flow control holds the writer


class Line:
    """The DreamPi's modem as netlink.py's serial port: up bytes (from the Saturn) come out of read(); write() feeds
    the down direction, drained at DOWN bytes/s, and blocks while the modem's buffer is full (CTS)."""

    def __init__(self, up_bps, down_bps):
        self.up_bps, self.down_bps = up_bps, down_bps
        self.cv = threading.Condition()
        self.rx = bytearray()           # arrived from the Saturn: netlink.py reads these
        self.up_q = bytearray()         # the Saturn's sent bytes still on the line
        self.down_q = bytearray()       # in the DreamPi modem's buffer
        self.to_saturn = bytearray()
        self.carrier = True
        self.timeout = 0.05
        self.writes_blocked_s = 0.0
        self.stop = False
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        last = time.monotonic()
        up_credit = down_credit = 0.0
        while not self.stop:
            time.sleep(0.005)
            now = time.monotonic()
            dt, last = now - last, now
            with self.cv:
                up_credit = min(up_credit + self.up_bps * dt, 64)
                n = int(up_credit)
                if n and self.up_q:
                    self.rx += self.up_q[:n]
                    up_credit -= min(n, len(self.up_q))
                    del self.up_q[:n]
                down_credit = min(down_credit + self.down_bps * dt, 64)
                n = int(down_credit)
                if n and self.down_q:
                    if self.carrier:
                        self.to_saturn += self.down_q[:n]
                    down_credit -= min(n, len(self.down_q))
                    del self.down_q[:n]
                self.cv.notify_all()

    # netlink.py's side
    @property
    def in_waiting(self):
        with self.cv:
            return len(self.rx)

    def read(self, n=1):
        end = time.monotonic() + (self.timeout or 0)
        with self.cv:
            while not self.rx and time.monotonic() < end:
                self.cv.wait(max(0.0, end - time.monotonic()))
            out = bytes(self.rx[:n])
            del self.rx[:n]
            return out

    def write(self, data):
        t0 = time.monotonic()
        with self.cv:
            while self.carrier and len(self.down_q) + len(data) > MODEM_BUF and not self.stop:
                self.cv.wait(0.05)
            if self.carrier:
                self.down_q += data     # on hook, the modem takes the bytes as commands and drops them
        self.writes_blocked_s += time.monotonic() - t0
        return len(data)

    # the Saturn's side
    def send(self, data):
        with self.cv:
            if self.carrier:
                self.up_q += data

    def recv(self):
        with self.cv:
            out = bytes(self.to_saturn)
            self.to_saturn.clear()
            return out

    def hang_up(self):
        with self.cv:
            self.carrier = False
            self.down_q.clear()
            self.rx += b"\r\nNO CARRIER\r\n"
            self.cv.notify_all()


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


QUEUES = []


def load_netlink(path):
    """netlink.py with its hardware-only imports stubbed; its queues are kept so their fill can be reported."""
    for stub in ("serial", "requests", "stun"):
        sys.modules.setdefault(stub, types.ModuleType(stub))
    nl = load(path, "pi_netlink")
    base = nl.queue.Queue

    class Kept(base):
        def __init__(self, *a, **k):
            base.__init__(self, *a, **k)
            self.peak = 0
            QUEUES.append(self)

        def _put(self, item):
            base._put(self, item)
            self.peak = max(self.peak, self._qsize())
    nl.queue = types.SimpleNamespace(Queue=Kept, Empty=nl.queue.Empty)
    return nl


class Saturn:
    """The link test disc on the far end: HELLO, LT_GO, CFG, echo traffic, then BYE and the hang-up."""

    def __init__(self, sb, line, size, every, connect):
        self.sb, self.line, self.size, self.every, self.connect = sb, line, size, every, connect
        self.dec = sb.Decoder()
        self.lt = sb.LtParser()
        self.sent = {}
        self.rtts = []
        self.last_echo_t = None
        self.ctl = []
        self.mode = "control"

    def _wait_frame(self, want, secs=10.0):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            for ftype, seq, body in self.dec.feed(self.line.recv()):
                if ftype == want:
                    return body
            time.sleep(0.01)
        raise RuntimeError("no frame %02X from the helper" % want)

    def _poll(self):
        now = time.monotonic()
        for sync, head, total in self.lt.feed(self.line.recv()):
            if sync == self.sb.LT_ECHO and len(head) >= 3:
                t = head[1] << 8 | head[2]
                if t in self.sent:
                    self.rtts.append((now, now - self.sent.pop(t)))
                self.last_echo_t = t
            elif sync == self.sb.LT_CTRL and head:
                self.ctl.append((now, head[0]))

    def start(self):
        sb = self.sb
        hello = bytes([5]) + struct.pack(">I", sb.CAPS | sb.CAP_LINKTEST) + struct.pack(">I", sb.LT_MATCH) + \
            bytes([9]) + b"LINK TEST"
        self.line.send(sb.encode(sb.T_HELLO, 1, hello))
        self._wait_frame(sb.T_WELCOME)
        connect = b"CONNECT %d" % self.connect
        self.line.send(sb.encode(sb.T_LT_GO, 2, bytes([1, len(connect)]) + connect + bytes([0])))
        self._wait_frame(sb.T_GO_ACK)
        cfg = struct.pack(">BHBBBBBBBB", 1, self.size, 2, 2, 0, 0, 0, 0, 0, 0)
        self.line.send(sb.lt_pack(sb.LT_CTRL, bytes([sb.LTC_CFG]) + cfg, 0))

    def run(self, secs):
        sb = self.sb
        field = 1.0 / 60
        end = time.monotonic() + secs
        n = seq = 0
        nxt = time.monotonic()
        while time.monotonic() < end:
            self._poll()
            if time.monotonic() >= nxt:
                nxt += field
                n += 1
                if n % self.every == 0:
                    seq = (seq + 1) & 0xFF
                    t = n & 0xFFFF
                    ack = ((self.last_echo_t & 0xFFF) << 4) if self.last_echo_t is not None else 0xF
                    self.sent[t] = time.monotonic()
                    self.line.send(sb.lt_pack(sb.LT_UP, bytes([seq, t >> 8, t & 0xFF, ack >> 8, ack & 0xFF]),
                                              self.size))
            time.sleep(0.002)

    def leave(self):
        """linktest/main.c leave() and hang_up(): BYE, a quarter second, +++ between 1 s guard times, ATH0."""
        sb = self.sb
        self.line.send(sb.lt_pack(sb.LT_CTRL, bytes([sb.LTC_BYE, 0]), 0))
        time.sleep(0.25 + 1.0)
        for ch in b"+++":              # the DreamPi's USB modem hands them over a read apiece
            self.line.send(bytes([ch]))
            time.sleep(0.02)
        time.sleep(1.0)
        self.line.hang_up()


def stuck_threads():
    """netlink.py's session threads still alive, each as the netlink.py function and line it waits in."""
    out = []
    for tid, frame in sys._current_frames().items():
        f, where = frame, None
        while f is not None:
            if f.f_code.co_filename.endswith(".py") and f.f_globals.get("__name__") == "pi_netlink":
                where = "%s:%d" % (f.f_code.co_name, f.f_lineno)
                break
            f = f.f_back
        if where:
            out.append(where)
    return sorted(out)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--netlink", required=True)
    ap.add_argument("--sbhelper", default=os.path.join(here, "..", "helper", "sbhelper.py"))
    ap.add_argument("--down", type=float, default=1440.0, help="bytes/s into the Saturn")
    ap.add_argument("--up", type=float, default=1440.0, help="bytes/s from the Saturn")
    ap.add_argument("--size", type=int, default=128)
    ap.add_argument("--every", type=int, default=4)
    ap.add_argument("--secs", type=float, default=30.0)
    ap.add_argument("--wait", type=float, default=15.0, help="seconds netlink.py gets to end its session")
    ap.add_argument("--connect", type=int, help="the CONNECT rate the Saturn reports (default: --down x 10)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    sb = load(a.sbhelper, "sbhelper_under_test")
    nl = load_netlink(a.netlink)
    tmp = tempfile.TemporaryDirectory()
    srv = sb.Server(sb.Helper(os.path.join(tmp.name, "player.txt")), "127.0.0.1", 0)
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            srv.step(0.02)
    threading.Thread(target=serve, daemon=True).start()

    line = Line(a.up, a.down)
    pi = nl.Netlink.__new__(nl.Netlink)
    pi.logger = logging.getLogger("netlink.py")
    pi.osName = "linux"
    done = threading.Event()
    th = threading.Thread(target=lambda: (pi.netlink_transparent_server(
        {"host": "127.0.0.1", "port": str(srv.addr[1]), "name": "Switchboard helper"}, line), done.set()),
        daemon=True)
    th.start()

    sat = Saturn(sb, line, a.size, a.every, a.connect or int(a.down * 10))
    sat.start()
    sat.run(a.secs)
    t_bye = time.monotonic()
    sat.leave()
    returned = done.wait(a.wait)
    rt = [r for _, r in sat.rtts]
    out = dict(netlink_returned=returned,
               netlink_return_s=round(time.monotonic() - t_bye, 2) if returned else None,
               echoes=len(rt), rtt_med_s=round(sorted(rt)[len(rt) // 2], 3) if rt else None,
               rtt_max_s=round(max(rt), 3) if rt else None,
               rtt_last_s=round(rt[-1], 3) if rt else None,
               writes_blocked_s=round(line.writes_blocked_s, 1),
               queues_peak_now=[(q.peak, q.qsize(), q.maxsize) for q in QUEUES],
               stuck=stuck_threads())
    print(json.dumps(out) if a.json else "\n".join("%s: %s" % kv for kv in out.items()), flush=True)
    stop.set()
    line.stop = True
    os._exit(0 if returned else 1)


if __name__ == "__main__":
    main()
