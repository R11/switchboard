#!/usr/bin/env python3
"""Any lsharness.py game's session in Beetle driven by a timetable: presses by field for this console and by run for
the bot seat (counted as a console, so a SYNC wait needs its answer), watched words printed when they change, and
A+B+C+Start held for a leave.

  RIG=<kit> $RIG/.venv/bin/python leavebench.py GAME PLAIN.cue OUT [--fields N] [--press FIELD:PAD[:N]]...
        [--bot RUN:PAD[:N]]... [--bot-sync [--bot-lag RUNS]] [--watch ADDR:SIZE]... [--leave-at FIELD | --leave-after-arm N] [--shots N]

PAD is a hex 2-byte pad (R L D U St A C B | R X Y Z L 0 0 0; 0800 Start, 0400 A); N fields or runs (default 4).
--bot-sync: the bot answers SYNC whenever this console sent SYNC (a movie's end); --bot-lag: only once this console
has sent SYNC for that many runs (a peer still in its movie). --leave-at: this console holds
A+B+C+Start for 30 fields from that field; OUT/after_leave.png 60 fields later and its centre pixel in the summary
(the hook's stop is orange with no Aether in the rig). Prints a JSON summary last.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lsharness as L  # noqa: E402

SYNC = 0xFFFF


def spans(items):
    out = []
    for it in items:
        p = it.split(":")
        out.append((int(p[0]), int(p[1], 16), int(p[2]) if len(p) > 2 else 4))
    return out


def at(table, t):
    return next((v for s, v, n in table if s <= t < s + n), 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", choices=sorted(L.GAMES))
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--fields", type=int, default=6000)
    ap.add_argument("--press", action="append", default=[])
    ap.add_argument("--bot", action="append", default=[])
    ap.add_argument("--bot-sync", action="store_true")
    ap.add_argument("--bot-lag", type=int, default=0)
    ap.add_argument("--watch", action="append", default=[])
    ap.add_argument("--leave-at", type=int)
    ap.add_argument("--leave-after-arm", type=int, help="... or this many fields after the session armed")
    ap.add_argument("--shots", type=int, default=600)
    a = ap.parse_args()

    h = L.Harness(a.game, a.cue, a.out, 6)
    h.relay.consoles = {0, 1}
    press, botp = spans(a.press), spans(a.bot)
    watch = [(int(w.split(":")[0], 16), int(w.split(":")[1])) for w in a.watch]

    def bot(fr, seat=1):
        if a.bot_sync and all(h.rebuilt.get(fr - h.feed.delay - k) == SYNC for k in range(a.bot_lag + 1)):
            return SYNC
        return at(botp, fr - h.feed.delay)

    h.bot = bot
    last, leave_from = None, None
    f = 0
    while f < a.fields:
        st = h.state()
        if a.leave_after_arm is not None and a.leave_at is None and h.armed:
            a.leave_at = f + a.leave_after_arm
        key = (st["armed"],) + tuple(h.s.peek(ad, n).hex() for ad, n in watch)
        if key != last:
            last = key
            print("field %6d run %6d %s" % (f, st["run"], " ".join(str(k) for k in key)), flush=True)
        if f and a.shots and f % a.shots == 0:
            h.s.shot("f%06d.png" % f)
        v = at(press, f)
        boot = h.g["boot"]
        if not h.armed and boot and f % 120 < 4:          # each console's own boot, as lsharness.py presses it
            v = L.PAD_BITS[boot[(f // 120) % len(boot)]]
        if a.leave_at is not None and a.leave_at <= f:
            if leave_from is None:
                leave_from = f
                print("leave: A+B+C+Start from field %d (run %d)" % (f, st["run"]), flush=True)
            if f < leave_from + 30:
                v = 0x0F00
            if f == leave_from + 60:
                h.s.shot("after_leave.png")
                break
        h.field({0: [n for n, b in L.PAD_BITS.items() if v & b]} if v else None)
        f += 1
    h.s.shot("end.png")
    out = dict(h.state(), fields=f)
    if leave_from is not None:
        from PIL import Image
        im = Image.open(Path(a.out) / "after_leave.png").convert("RGB")
        out["centre"] = im.getpixel((im.width // 2, im.height // 2))
    print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
