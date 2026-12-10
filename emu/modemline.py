#!/usr/bin/env python3
"""The Saturn's call as a pair of modems (emu/dlink.py --line, rig/botround.py --line): the phone line between them,
and the Saturn's own modem handing what it receives to the NetLink's 16550 at the call's DTE rate.

Line models (dlink.py --line-model): "hold" (the default) is a real NetLink behind a DreamPi, as R11's session
S43C0ED3 measured it (CONNECT 14400; FIFO x1 at 18-22 B a field read once a field: 0 overruns, 0 gaps, ~16 B taken a
field, ~1.5 KB held, the helper never slowed). The NetLink's modem hands the 16550 a byte only while its FIFO has room
(the firmware's data_line_to_host waits on the FIFO-full bit), from its RING; once the ring holds XOFF bytes its V.42
flow control stops the line until it holds under XON (RING the hard bound), so the DreamPi side holds the rest, up to DREAMPI_HOLD; past that the DreamPi's serial write waits (RTS/CTS)
and the sender is slowed. Nothing is dropped. "drop" is the old model: no flow control, a full FIFO overruns."""

import collections
import os
import re
import threading

UART_CLOCK = 115200             # the NetLink UART's rate at divisor 1
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sbc.h")) as _f:
    SB_DIV = int(re.search(r"^#define SB_UART_DIVISOR (\d+)", _f.read(), re.M).group(1))   # every disc's divisor
RING = 767                      # the NetLink modem's line->host ring (firmware decomp, data_line_to_host): the hard bound
XOFF, XON = 361, 150            # its V.42 flow control asserts once the ring holds this much received and not handed on,
                                # and releases under XON (R11's decomp, FUN_bank2__13d9 / $71.2: unverified)
DREAMPI_HOLD = 4096             # ASSUMED, not measured: the DreamPi side's hold before its serial write waits (a
                                # Linux serial transmit buffer). S43C0ED3 only bounds it: RING + this >= ~1.5 KB.
MODELS = ("hold", "drop")


def char_s(div=SB_DIV):
    """One 10-bit character at the UART divisor `div`, in seconds."""
    return 10.0 * max(1, div) / UART_CLOCK


class ModemLine:
    """The call between the Saturn's modem and the DreamPi's: in each direction V.42 LAPM frames of whatever
    the modem holds when the line goes idle (up to N401 bytes, H bytes of HDLC each), at BPS, then OWD one way.
    hold[d]: the receiving modem's ring in bytes (None: unbounded, the old line); a frame goes only while the ring has
    room for it beside what is in the air, what is delivered but not taken, and ext[d] (what the receiving modem
    still holds after a take; the consumer sets it)."""
    N401, H = 128, 7

    def __init__(self, bps, owd):
        self.bps, self.owd = bps, owd
        self.lock = threading.Lock()
        self.dirs = {"up": self._dir(), "down": self._dir()}
        self.sent = {"up": [0, 0], "down": [0, 0]}      # bytes, frames
        self.hold = {"up": None, "down": None}
        self.ext = {"up": 0, "down": 0}
        self.xoff = {"up": None, "down": None}      # flow control's assert and release points (None: a full ring)
        self.xon = {"up": None, "down": None}
        self.flow_off = {"up": False, "down": False}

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
                most = self.N401
                if self.xoff[name] is not None:     # the receiver's flow control: what it holds, not what is in the air
                    fill = self.ext[name] + len(d["out"])
                    if self.flow_off[name] and fill < self.xon[name]:
                        self.flow_off[name] = False
                    elif not self.flow_off[name] and fill >= self.xoff[name]:
                        self.flow_off[name] = True
                    if self.flow_off[name]:
                        d["busy"] = max(d["busy"], now)
                        break
                if self.hold[name] is not None:
                    most = min(most, self.hold[name] - self.ext[name] - len(d["out"]) -
                               sum(len(f) for _, f in d["air"]))
                    if most <= 0:               # the far modem's ring is full: its V.42 flow control stops the line
                        d["busy"] = max(d["busy"], now)
                        break
                n = 0
                frame = bytearray()
                while d["buf"] and n < most and d["buf"][0][0] <= start:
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

    def queued(self, d):
        """Bytes the sending modem holds for the line (not yet in a frame)."""
        with self.lock:
            return len(self.dirs[d]["buf"])

    def held(self, d):
        """Every byte pushed in direction d and not yet taken."""
        with self.lock:
            x = self.dirs[d]
            return len(x["buf"]) + sum(len(f) for _, f in x["air"]) + len(x["out"])

    def clear(self):
        with self.lock:
            self.dirs = {"up": self._dir(), "down": self._dir()}
            self.ext = {"up": 0, "down": 0}


class Uart16550:
    """The Saturn end of the call for a headless console: the Saturn's modem hands each byte to the UART on its
    character clock at the call's DTE rate. mode "hold" (a real NetLink): while the 16-byte FIFO is full the modem keeps
    the byte and its clock ticks on, so the byte lands on the first tick after a read makes room. "drop" (the old
    model, no flow control): a byte that lands on a full FIFO is lost (an overrun)."""
    FIFO = 16

    def __init__(self, div=SB_DIV, mode="hold"):
        assert mode in MODELS, mode
        self.mode = mode
        self.char = char_s(div)
        self.wire = collections.deque()     # (time it reached the modem, byte) not yet in the FIFO
        self.fifo = collections.deque()
        self.next_t = 0.0                   # the modem's next character tick
        self.overruns = 0                   # bytes lost
        self.oe = False                     # LSR overrun since the last read

    def arrive(self, data, now):
        self.wire.extend((now, b) for b in data)

    def _fill(self, now):
        while self.wire:
            t = max(self.next_t, self.wire[0][0])
            if t > now:
                break
            if len(self.fifo) < self.FIFO:
                self.fifo.append(self.wire.popleft()[1])
            elif self.mode == "drop":
                self.wire.popleft()
                self.overruns += 1
                self.oe = True
            else:                           # full: held; no read comes before `now`, so every tick up to it passes
                self.next_t = t + (int((now - t) / self.char) + 1) * self.char
                break
            self.next_t = t + self.char

    def read(self, now):
        """(bytes, overrun seen): every byte the FIFO holds at `now`, as the hook's rx() reads it."""
        self._fill(now)
        out, oe = bytes(self.fifo), self.oe
        self.fifo.clear()
        self.oe = False
        return out, oe

    def held(self):
        """Bytes the modem holds for the UART (not yet in the FIFO)."""
        return len(self.wire)

    def due(self):
        return max(self.next_t, self.wire[0][0]) if self.wire else None


class DownPath:
    """The helper -> Saturn direction of a call for a headless console: the DreamPi side (the line's sending end),
    the line, the NetLink modem's ring and its 16550. offer() takes what the path accepts: under "hold" the DreamPi
    side takes up to `dreampi` bytes and the caller keeps the rest (the sender slowed); under "drop" everything."""

    def __init__(self, line, uart, mode="hold", ring=RING, dreampi=DREAMPI_HOLD):
        assert mode in MODELS, mode
        self.line, self.uart, self.mode, self.dreampi = line, uart, mode, dreampi
        if mode == "hold":
            line.hold["down"] = ring
            line.xoff["down"], line.xon["down"] = XOFF, XON

    def room(self):
        return max(0, self.dreampi - self.line.queued("down")) if self.mode == "hold" else 1 << 30

    def offer(self, data, now):
        n = min(len(data), self.room())
        if n:
            self.line.push("down", data[:n], now)
        return n

    def tick(self, now):
        with self.line.lock:
            self.line.ext["down"] = self.uart.held()
        self.line.tick(now)
        got = self.line.take("down")
        if got:
            self.uart.arrive(got, now)

    def held(self):
        """Every byte the path holds for the console: not yet read from the FIFO."""
        return self.line.held("down") + self.uart.held() + len(self.uart.fifo)
