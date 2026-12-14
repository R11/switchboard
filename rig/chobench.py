#!/usr/bin/env python3
"""Cho Aniki's session in Beetle (lsharness.py, one console, seat 2 a bot that the relay counts as a console), driven
by the game's own state: seat 1 takes the title, the two-player item and the select; in movie 5 (the "press Start"
screen after the prologue) the seats in --start5 press Start; in play both fly and fire.

  RIG=<kit> $RIG/.venv/bin/python chobench.py PLAIN.cue OUT [--fields N] [--start5 01] [--peer-skips-prologue]
        [--peer-lag RUNS | --peer-first] [--peer-start-in-barrier] [--leave-at FIELD]

--peer-lag: the bot's movie ends RUNS runs after ours (it sends pads, then LS_PAD_SYNC); --peer-first: its movies
end at once (SYNC while ours plays). --peer-start-in-barrier: in movie 5 it presses Start 20 runs into our wait.
--leave-at: this console holds A+B+C+Start 30 fields from that field; OUT/after_leave.png 60 fields later.
Prints one line per change of the game's mode words, then a JSON summary.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lsharness as L  # noqa: E402

MODE = 0x060557A4           # +2 sub, +4 join word (0x060557A8), +0xE movie, +0x10 skip flag
SYNC = 0xFFFF


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--fields", type=int, default=11000)
    ap.add_argument("--start5", default="0")
    ap.add_argument("--peer-skips-prologue", action="store_true")
    ap.add_argument("--peer-lag", type=int, default=0)
    ap.add_argument("--peer-first", action="store_true")
    ap.add_argument("--peer-start-in-barrier", action="store_true")
    ap.add_argument("--leave-at", type=int)
    a = ap.parse_args()

    h = L.Harness("cho", a.cue, a.out, 6)
    h.relay.consoles = {0, 1}

    def w(o):
        return int.from_bytes(h.s.peek(MODE + o, 2), "big")

    def wants(seat, f):
        mode, movie = w(0), w(0xE)
        if mode == 19 and movie == 5 and str(seat) in a.start5 and f % 60 < 4:
            return 0x0800
        if mode == 19 and movie == 2 and a.peer_skips_prologue and seat == 1 and f % 90 < 4:
            return 0x0800
        if seat == 0 and f % 120 < 4 and mode in (1, 15):
            return 0x0800
        if seat == 0 and mode in (4, 5) and f % 60 < 4:
            return 0x2000 if w(4) == 0 else 0x0800 if w(4) == 1 else 0
        if mode == 9:
            d = (0x8000, 0x8000, 0x1000, 0x8000, 0x2000, 0)[((f + 97 * seat) // 24) % 6]
            return d | (0x0400 if (f + seat) % 4 < 2 else 0)
        return 0

    now, sync_from = [0], [None]

    def bot(fr, seat=1):
        if a.peer_first and w(0) == 19 and w(0xE) in (2, 7):
            return SYNC
        if h.rebuilt.get(fr - h.feed.delay) == SYNC:            # our console waits at a movie's end
            if sync_from[0] is None:
                sync_from[0] = fr
            if fr < sync_from[0] + a.peer_lag:
                return 0x0800 if a.peer_start_in_barrier and w(0xE) == 5 and fr == sync_from[0] + 20 else 0
            return SYNC
        sync_from[0] = None
        return wants(1, now[0])

    h.bot = bot
    while not h.armed:
        h.field(None)
    last = None
    for f in range(a.fields):
        now[0] = f
        v = wants(0, f)
        if a.leave_at is not None and a.leave_at <= f < a.leave_at + 30:
            v = 0x0F00
        h.field({0: [n for n, b in L.PAD_BITS.items() if v & b]} if v else None)
        key = (w(0), w(2), w(4), w(0xE), w(0x10))
        if key != last:
            last = key
            print("field %6d run %5d mode %d sub %d join %04X movie %d skip %d" % ((f, h.state()["run"]) + key),
                  flush=True)
        if w(0) == 9 and f % 300 == 0:
            h.s.shot("play%06d.png" % f)
        if a.leave_at is not None and f == a.leave_at + 60:
            h.s.shot("after_leave.png")
            break
    print(json.dumps(dict(h.state(), fields=f + 1, mode=w(0), movie=w(0xE), join=w(4))), flush=True)


if __name__ == "__main__":
    main()
