#!/usr/bin/env python3
"""The Saturn's call as a pair of modems (emu/dlink.py --line, rig/botround.py --line): the phone line between them,
and the Saturn's own modem handing what it receives to the NetLink's 16550 at the call's DTE rate."""

import collections
import threading

UART_CLOCK = 115200             # the NetLink UART's rate at divisor 1 (DLL 8: 14400, the switchboard's call)


def char_s(div=8):
    """One 10-bit character at the UART divisor `div`, in seconds."""
    return 10.0 * max(1, div) / UART_CLOCK


class ModemLine:
    """The call between the Saturn's modem and the DreamPi's: in each direction V.42 LAPM frames of whatever
    the modem holds when the line goes idle (up to N401 bytes, H bytes of HDLC each), at BPS, then OWD one way."""
    N401, H = 128, 7

    def __init__(self, bps, owd):
        self.bps, self.owd = bps, owd
        self.lock = threading.Lock()
        self.dirs = {"up": self._dir(), "down": self._dir()}
        self.sent = {"up": [0, 0], "down": [0, 0]}      # bytes, frames

    @staticmethod
    def _dir():
        return dict(buf=collections.deque(), busy=0.0, air=collections.deque(), out=bytearray())

    def push(self, d, data, now):
        with self.lock:
            self.dirs[d]["buf"].extend((now, b) for b in data)

    def tick(self, now):
        with self.lock:
            self._form(now)
            for d in self.dirs.values():
                while d["air"] and d["air"][0][0] <= now:
                    d["out"] += d["air"].popleft()[1]

    def form(self, now):
        """Frames that start by `now`, left in each direction's "air" as (arrival, bytes); nothing delivered."""
        with self.lock:
            self._form(now)

    def _form(self, now):
        for name, d in self.dirs.items():
            while d["buf"]:
                start = max(d["busy"], d["buf"][0][0])
                if start > now:
                    break
                n = 0
                frame = bytearray()
                while d["buf"] and n < self.N401 and d["buf"][0][0] <= start:
                    frame.append(d["buf"].popleft()[1])
                    n += 1
                d["busy"] = start + (n + self.H) * 8.0 / self.bps
                d["air"].append((d["busy"] + self.owd, bytes(frame)))
                self.sent[name][0] += n
                self.sent[name][1] += 1

    def take(self, d, n=1 << 20):
        with self.lock:
            out = self.dirs[d]["out"]
            got = bytes(out[:n])
            del out[:n]
            return got

    def clear(self):
        with self.lock:
            self.dirs = {"up": self._dir(), "down": self._dir()}


class Uart16550:
    """The Saturn end of the call for a headless console: the modem hands each byte to the UART one character time
    after the last (no flow control), and the 16-byte FIFO loses what arrives while it is full."""
    FIFO = 16

    def __init__(self, div=8):
        self.char = char_s(div)
        self.wire = collections.deque()     # (arrival time, byte) not yet in the FIFO
        self.fifo = collections.deque()
        self.next_t = 0.0
        self.overruns = 0                   # bytes lost
        self.oe = False                     # LSR overrun since the last read

    def arrive(self, data, now):
        for b in data:
            t = max(self.next_t, now)
            self.wire.append((t, b))
            self.next_t = t + self.char

    def _fill(self, now):
        while self.wire and self.wire[0][0] <= now:
            b = self.wire.popleft()[1]
            if len(self.fifo) >= self.FIFO:
                self.overruns += 1
                self.oe = True
            else:
                self.fifo.append(b)

    def read(self, now):
        """(bytes, overrun seen): every byte the FIFO holds at `now`, as the hook's rx() reads it."""
        self._fill(now)
        out, oe = bytes(self.fifo), self.oe
        self.fifo.clear()
        self.oe = False
        return out, oe

    def due(self):
        return self.wire[0][0] if self.wire else None
