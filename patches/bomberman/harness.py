#!/usr/bin/env python3
"""One console's lockstep session in Beetle, in process: the stock disc, the hook (HARNESS=1 ./build.sh) put in RAM once
0KRNL.BIN is loaded, the helper's own host relay and feed (helper/sbhelper.py) in place of the call, a RAM mailbox in
place of the UART. Seat 1 is this console (Beetle pad 1, scripted); the other seats are scripted bots.

  RIG=<kit> $RIG/.venv/bin/python harness.py STOCK.cue OUT [--seats 10] [--delay 4] [--prog "..."] [--absent 3,4]

--prog: words run in order: p:BTN (seat 1 presses, + for chords), w:N (fields), s:NAME (screenshot), m:MODE (every bot:
idle, select, play, abcs: holds A+B+C+START), m:MODE@SEAT, run:N (fields until the hook's run reaches N), peek:ADDR:N. The default program
plays from the title to a Wide-stage battle and prints a JSON summary line last.
"""

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "helper"))
import sbhelper as sb  # noqa: E402
from beetle import Saturn  # noqa: E402

HOOK_BASE = 0x06005194
GETPER, GETPER_LIT = 0x06098EA4, 0x06007514
STEP, STEP_LIT = 0x06029364, 0x060070D0
SEED = 0x06005FFC
TICKS = 0x06006038
COUNT, TYPES = 0x0600606E, 0x06006062
DIRS = (0x80, 0x20, 0x40, 0x10)     # R D L U in the game's high byte
PAD_B, PAD_C, PAD_A, START_BIT = 0x01, 0x02, 0x04, 0x08

# From the title (the hook's title waits for START; START goes to Battle) to a Wide-stage battle with every pad.
PROG = ("w:600 s:title p:start w:700 s:stadium p:a w:150 p:a w:120 p:a w:90 p:right w:30 s:players peek:060C1235:1 p:a w:60 p:a w:60 "
        "p:a w:90 p:a w:90 p:a w:90 p:a w:90 p:a w:90 p:a w:180 p:a w:90 s:select m:select p:a w:600 s:picked m:idle "
        "p:a w:120 p:a w:640 s:stage p:a w:600 s:battle m:play w:600 s:battle10 w:600 s:battle20")


def bot(mode, seat, run):
    if mode == "select":                # C now and then: picks a character, confirms
        return PAD_C if run % 40 < 3 else 0
    if mode == "abcs":
        return START_BIT | PAD_A | PAD_C | PAD_B
    if mode == "play":
        b = DIRS[((run >> 6) + seat) & 3]
        return b | PAD_C if ((run + seat * 16) & 127) < 4 else b
    return 0


class Harness:
    def __init__(self, cue, out, seats, delay, absent=(), hook=None, jitter=0.0, slow=0):
        self.s = Saturn(cue, out, multitap=(True, True), pads=1)
        self.seats, self.delay = seats, delay
        self.relay = sb.LsRelay(seats, delay, clock=lambda: 0.0)
        self.relay.consoles = {0, 1} if slow else {0}
        self.slow, self.synced = slow, 0     # seat 2 a console that reaches each sync point `slow` runs after us
        self.relay.absent = set(absent)
        self.fields = 0
        self.feed = sb.LsFeed(0, seats, delay, clock=lambda: self.fields * sb.LS_FIELD_S)
        self.feed.queue_v2 = min(8, sb.LS_QUEUE2)       # a HARNESS=1 hook holds 8
        self.modes = ["idle"] * seats
        self.tx = 0
        self.bot_next = 0               # the next frame the bots have put a pad for
        hook = Path(hook or HERE / "build-harness" / "hook.bin")
        sym = dict((l.split()[2], int(l.split()[0], 16)) for l in (hook.with_suffix(".sym")).read_text().splitlines()
                   if len(l.split()) == 3)
        assert sym["_hook_getper"] == HOOK_BASE
        self.hook, self.step, self.S, self.G = hook.read_bytes(), sym["_hook_step"], sym["_S"], sym["_G"]
        self.MB = sym["_mb"]
        self.RX, self.TX = self.MB + 0x10, self.MB + 0x90
        self.armed = False
        self.fields = 0
        self.jitter, self.rng = jitter, random.Random(1)
        self.up = sb.LsUpParser()
        self.ready = 0
        self.ready_stalls = self.ready_bad = 0  # stall packets sent while the hook said ready; of them, not the sync pad
        self.first, self.hashes, self.hash_split = {}, 0, 0  # a run's first packet; state hashes the helper took; of them,
                                                            # not the one the run's step sends
        self.desync_hashes = 0

    def u32(self, a):
        return int.from_bytes(self.s.peek(a, 4), "big")

    def arm(self):
        """Once 0KRNL.BIN is in: the hook, the switchboard's START seed, then the two literals."""
        if self.u32(GETPER_LIT) != GETPER or self.u32(STEP_LIT) != STEP:
            return
        self.s.poke(self.MB, bytes(0xD0))
        self.s.poke(HOOK_BASE, self.hook)
        self.s.poke(SEED, sb.ls_start_seed(self.seats).to_bytes(4, "big"))
        self.s.poke(GETPER_LIT, HOOK_BASE.to_bytes(4, "big"))
        self.s.poke(STEP_LIT, self.step.to_bytes(4, "big"))
        self.armed = True

    def pump(self):
        if not self.armed:
            self.arm()
            return
        head = self.s.peek(self.MB + 2, 1)[0]
        ready = self.s.peek(self.G + 1, 1)[0]     # hook.c's G.ready
        data = b""
        while self.tx != head:
            data += self.s.peek(self.TX + self.tx, 1)
            self.tx = (self.tx + 1) & 0x3F
        for fr8, pad, info, _ in self.up.feed(data):
            r = self.feed._unwrap(fr8) if self.feed.run >= 0 else fr8     # a v2 hook skips runs: whole run numbers
            if r % 4 == 0:                  # the helper takes a run's first packet, its hash if it has one
                if r not in self.first:
                    self.first[r] = info
                    self.hashes += bool(info & sb.LS_VALID)
                elif info & sb.LS_VALID and not info & sb.LS_STALL and self.first[r] & sb.LS_VALID:
                    self.hash_split += (self.first.pop(r) & 0x3F) != (info & 0x3F)
            for k in [k for k in self.first if k < r - 64]:
                del self.first[k]
            if info & sb.LS_STALL and ready and self.ready:
                self.ready_stalls += 1
                self.ready_bad += pad != sb.LS_SYNC[1]
        self.ready = ready
        for frame, pad in self.feed.feed(data):
            self.relay.put(0, frame, pad)
            self.synced = self.synced + 1 if pad == sb.LS_SYNC[1] else 0
            while self.bot_next <= frame:
                for k in range(1, self.seats):
                    b = bot(self.modes[k], k, self.bot_next)
                    if k == 1 and self.slow and self.synced > self.slow:
                        b = sb.LS_SYNC[1]
                    self.relay.put(k, self.bot_next, b)
                self.bot_next += 1
        for f in self.relay.emit():
            self.feed.add(f, self.relay.bundles[f])
        if self.jitter and self.rng.random() < self.jitter:
            return                      # nothing for the Saturn this field: it waits in the next pad read
        rh, rt = self.s.peek(self.MB, 2)
        room = (rt - rh - 1) & 0x7F
        out = self.feed.out()
        assert len(out) <= room, "rx ring full"
        for b in out:
            self.s.poke(self.RX + rh, bytes([b]))
            rh = (rh + 1) & 0x7F
        self.s.poke(self.MB, bytes([rh]))

    def field(self, pads=None):
        self.pump()
        self.s.run(1, pads)
        self.fields += 1

    def wait(self, n, pads=None):
        for _ in range(n):
            self.field(pads)

    def press(self, *buttons):
        self.wait(4, {0: buttons})

    def state(self):
        b = self.s.peek(self.S, 36)     # lsnet.h's S: run, seats, bytes to 15, rem, extra, aux[4], pads, rx_next
        return dict(seats=b[4], run=int.from_bytes(b[0:4], "big"), rx_next=int.from_bytes(b[32:36], "big"),
                    stalls=int.from_bytes(b[22:24], "big"), drops=int.from_bytes(b[24:26], "big"),
                    rx_bad=int.from_bytes(b[26:28], "big"), absent=int.from_bytes(self.s.peek(self.G + 8, 2), "big"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--seats", type=int, default=10)
    ap.add_argument("--delay", type=int, default=4)
    ap.add_argument("--absent", default="", help="seats (1-based) with nobody at the start")
    ap.add_argument("--prog", default=PROG)
    ap.add_argument("--hook", help="a HARNESS=1 hook.bin (default build-harness/hook.bin)")
    ap.add_argument("--jitter", type=float, default=0.0,
                    help="fraction of fields the Saturn is sent nothing, with bundles at most one past its run")
    ap.add_argument("--slow", type=int, default=0, help="seat 2 is a console that reaches each sync point N runs later")
    a = ap.parse_args()
    absent = [int(x) - 1 for x in a.absent.split(",") if x]
    if a.jitter:
        sb.LS_QUEUE = sb.LS_QUEUE2 = 2
    h = Harness(a.cue, a.out, a.seats, a.delay, absent, a.hook, a.jitter, a.slow)
    while not h.armed:
        h.field()
    for w in a.prog.split():
        k, _, v = w.partition(":")
        if k == "p":
            h.press(*v.split("+"))
        elif k == "w":
            h.wait(int(v))
        elif k == "run":
            while h.state()["run"] < int(v):
                h.field()
        elif k == "s":
            print("shot", h.s.shot(v + ".png"), json.dumps(h.state()), flush=True)
        elif k == "m":
            mode, _, seat = v.partition("@")
            for i in ([int(seat) - 1] if seat else range(1, a.seats)):
                h.modes[i] = mode
        elif k == "reset":              # the helper's LS_RESET: the disc must boot again (0KRNL's literal back to stock)
            assert h.u32(GETPER_LIT) == HOOK_BASE
            rh = h.s.peek(h.MB, 1)[0]
            for b in sb.ls_reset():
                h.s.poke(h.RX + rh, bytes([b]))
                rh = (rh + 1) & 0x7F
            h.s.poke(h.MB, bytes([rh]))
            n = next((k for k in range(3000) if h.s.run(1) or h.u32(GETPER_LIT) == GETPER), None)
            h.s.run(240)
            print("reset", json.dumps(dict(fields=n, run=h.state()["run"])), h.s.shot("after_reset.png"), flush=True)
        elif k == "peek":
            ad, n = v.split(":")
            print(ad, h.s.peek(int(ad, 16), int(n)).hex(), flush=True)
    st = h.state()
    st.update(fields=h.fields, count=h.s.peek(COUNT, 1)[0], types=h.s.peek(TYPES, 12).hex(),
              bundles=h.feed.have, digest=h.feed.digest.hexdigest()[:16], up_bad=h.feed.parser.bad,
              ready_stalls=h.ready_stalls, ready_bad=h.ready_bad, hashes=h.hashes, hash_split=h.hash_split,
              v3=h.feed.v3, every=h.feed.every, spare=h.feed.spare(), rtt=h.feed.rtt, packets=h.feed.packets,
              leaving=h.feed.leaving, hooked=h.u32(GETPER_LIT) == HOOK_BASE)
    print(json.dumps(st), flush=True)


if __name__ == "__main__":
    main()
