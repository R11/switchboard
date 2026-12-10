#!/usr/bin/env python3
"""A headless console that plays a lockstep session as patches/bomberman/hook.c does, behind a modeled call
(emu/modemline.py): one run a field (59.94 a second), frozen while it waits for a bundle; up packets by the hook's rules
(A5 until a span of 0, A6 until a RATE, then A4 with LEAD); bundles parsed byte for byte with its 32-bundle window. The
down stream crosses the line, then the Saturn's modem hands it to a 16550 at the call's DTE rate, and the FIFO is read
once a field (the pad read and the step come together) and continuously while waiting. model "hold" (the default, a real
NetLink + DreamPi, emu/modemline.py): a field that receives more than 16 bytes leaves the rest in the path (the modem's
ring, then the DreamPi side, then the socket: the helper is slowed); "drop" (the old model): those bytes overrun."""

import os
import socket
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "emu"))
from modemline import SB_DIV, DownPath, ModemLine, Uart16550  # noqa: E402

SYNC, SPAN, UPSYNC2, RATE, UPSYNC3, RESET = 0xA5, 0xA7, 0xA6, 0xA8, 0xA4, 0xA9
NONE, EVERY, LEAVING = 31, 0x20, 0x80
STALL, VALID = 0x80, 0x40
QN, UPK = 32, 5
FIELD_S = 1 / 59.94
POLL_S = 0.002


def rol(c, b):
    return (((c << 1) | (c >> 7)) & 0xFF) ^ b


class HookConsole:
    def __init__(self, sock, seats, width, line=None, div=SB_DIV, model="hold"):
        self.sock, self.seats, self.width = sock, seats, width
        self.line = ModemLine(*line) if line else None
        self.uart = Uart16550(div, mode=model)
        self.path = DownPath(self.line, self.uart, mode=model) if self.line else None
        self.masks = 2 if seats > 8 else 1
        self.run = self.rx_next = 0
        self.q = {}
        self.last = bytes(seats * width)
        self.st, self.c, self.k, self.rem, self.body = 0, 0, 0, 0, bytearray()
        self.v2 = self.v3 = self.every = self.rate = False
        self.lo = NONE
        self.stalls = self.drops = self.rx_bad = 0
        self.up_run, self.up_pad, self.waited = -1, 0, False
        self.down_bytes = self.up_bytes = 0
        self.closed = False

    # -- the call: socket <-> line <-> UART --

    def pump(self, now):
        try:
            while True:
                room = min(4096, self.path.room()) if self.path else 4096
                if room <= 0:                   # the path is full: what is left waits in the socket
                    break
                data = self.sock.recv(room)
                if not data:
                    self.closed = True
                    break
                self.down_bytes += len(data)
                if self.path:
                    self.path.offer(data, now)
                else:
                    self.uart.arrive(data, now)
        except (BlockingIOError, socket.timeout):
            pass
        except OSError:
            self.closed = True
        if self.line:
            self.path.tick(now)
            up = self.line.take("up")
            if up:
                self._send(up)

    def _send(self, data):
        try:
            self.sock.sendall(data)
        except OSError:
            self.closed = True

    def rx(self, now):
        data, oe = self.uart.read(now)
        if oe:
            self.rx_bad += 1
        for b in data:
            self.rx_byte(b)

    def rx_byte(self, b):
        st = self.st
        if st in (0, 1, 6):
            if st and b == self.rx_next & 0xFF and self.rx_next - self.run < QN:
                self.c = rol(0x5A, b)
                self.st = 2 if st == 1 else 7
            else:
                self.st = 1 if b == SYNC else 6 if b in (SPAN, RATE) else 9 if b == RESET else 0
                self.rate = b == RATE
        elif st >= 9:                       # the hooks' RESET check: the byte after an A9 is taken, sync or not
            self.st = st + 1 if b == (0x52, 0x53, 0x9E)[st - 9] else 0
            if self.st == 12:
                self.st = 0
        elif st in (2, 5):
            lo = st == 2
            if b >> (min(self.seats, 8) if lo else self.seats - 8):
                self.st = 0
                self.rx_bad += 1
                return
            self.c = rol(self.c, b)
            if lo:
                self.rem = b
                if self.masks == 2:
                    self.st = 5
                    return
            else:
                self.rem |= b << 8
            self.body = bytearray(self.last)
            self.k = 0
            self.need = bin(self.rem).count("1") * self.width
            self.st = 3 if self.rem else 4
        elif st == 3:
            while not self.rem >> (self.k // self.width) & 1:
                self.k += self.width
            self.body[self.k] = b
            self.k += 1
            self.c = rol(self.c, b)
            self.need -= 1
            if not self.need:
                self.st = 4
        elif st == 7:
            self.k = b
            self.c = rol(self.c, b)
            self.st = 8
        else:
            self.st = 0
            if b != self.c:
                self.rx_bad += 1
                return
            if st == 4:
                self.last = bytes(self.body)
                self.q[self.rx_next % QN] = self.last
                self.rx_next += 1
            elif self.rate:
                self.v2 = self.v3 = True
                self.every = self.k == 1
            else:
                if not self.k:
                    self.v2 = True
                while self.k and self.rx_next - self.run < QN:
                    self.q[self.rx_next % QN] = self.last
                    self.rx_next += 1
                    self.k -= 1

    # -- up packets --

    def send_pkt(self, run8, pad, info):
        body = bytes([run8 & 0xFF]) + (pad & ((1 << 8 * self.width) - 1)).to_bytes(self.width, "big") + bytes([info])
        if self.v3:
            leave = 0x0F00 if self.width == 2 else 0x0F            # lsnet.h's LS_LEAVE: START A C B
            body += bytes([self.lo | (EVERY if self.every else 0) |
                           (LEAVING if pad & leave == leave and pad != (1 << 8 * self.width) - 1 else 0)])
            self.lo = NONE
        c = 0x5A
        for x in body:
            c = rol(c, x)
        pkt = bytes([UPSYNC3 if self.v3 else UPSYNC2 if self.v2 else SYNC]) + body + bytes([c])
        self.up_bytes += len(pkt)
        if self.line:
            self.line.push("up", pkt, time.monotonic())
        else:
            self._send(pkt)

    def send_up(self, pad, info):
        kind = self.run & 3
        v = (0, self.stalls, self.drops, self.rx_bad)[kind]
        if self.up_run != self.run:
            self.up_pad, self.up_run, self.waited = pad, self.run, False
        if info & STALL:
            self.send_pkt(self.run, pad, info)
        else:       # no state hash (kind 0): a headless console has no game to hash
            self.send_pkt(self.run, pad, info | (VALID | (v & 0x3F) if kind else 0))

    # -- the session --

    def wait(self, pad, stop):
        """The hook's wait_bundle: frozen, reading the FIFO as bytes come, a repeat every ~0.5 s (A5: every 30 ms)."""
        self.stalls += 1
        self.lo = 0
        self.send_up(pad, STALL)
        self.waited = True
        nxt = time.monotonic() + (0.5 if self.v2 else 0.03)
        while True:
            now = time.monotonic()
            self.pump(now)
            self.rx(now)
            if self.rx_next > self.run:
                if self.v2:
                    self.send_pkt(self.run, self.up_pad, 0)
                return None
            why = stop() or ("the helper hung up" if self.closed else None)
            if why:
                return why
            if now >= nxt:
                nxt = now + (0.5 if self.v2 else 0.03)
                self.send_up(pad, STALL)
            time.sleep(POLL_S)

    def play(self, pad_fn, row_out, stop):
        """Runs the session until stop() gives a reason (returned). row_out(row) gets each run's bundle."""
        self.sock.setblocking(False)
        t0, k = time.monotonic(), 0
        while True:
            due = t0 + k * FIELD_S
            while True:
                now = time.monotonic()
                self.pump(now)
                if now >= due:
                    break
                time.sleep(min(POLL_S, due - now))
            why = stop() or ("the helper hung up" if self.closed else None)
            if why:
                return why
            pad = pad_fn(self.run)
            self.rx(now)
            if self.rx_next <= self.run:            # the pad read: before the field counts
                why = self.wait(pad, stop)
                if why:
                    return why
            self.lo = min(self.lo, self.rx_next - self.run)
            if not self.v2 or (self.up_run != self.run and (
                    self.every or not self.run or pad != self.up_pad or not self.run % UPK or self.waited or
                    self.rx_next <= self.run)):
                self.send_up(pad, 0)
            row_out(self.q[self.run % QN])
            self.run += 1
            now = time.monotonic()
            k = max(k + 1, int((now - t0) / FIELD_S) + 1)   # frozen fields are gone; the next vblank comes on time

    def counts(self):
        return dict(run=self.run, stalls=self.stalls, rx_bad=self.rx_bad, overruns=self.uart.overruns,
                    v3=self.v3, every=self.every, down=self.down_bytes, up=self.up_bytes)
