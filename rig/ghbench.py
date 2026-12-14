#!/usr/bin/env python3
"""Guardian Heroes' movies and leave in Beetle (lsharness.py, one console, seat 2 a bot the relay counts as a console),
driven by the hook's own state (the overlay loaded, the movie flag).

  RIG=<kit> $RIG/.venv/bin/python ghbench.py PLAIN.cue OUT [--fields N] [--skip SEAT@RUN] [--peer-lag RUNS]
        [--leave-at FIELD | --leave-in-movie RUN | --leave-in OVERLAY]

--skip: that seat presses Start at that run of the intro movie (0: this console, 1: the bot). --peer-lag: the bot's
movie ends RUNS runs after ours. --leave-*: this console holds A+B+C+Start for 30 fields from there; OUT/after_leave.png
60 fields later, and the centre pixel is reported (orange: the hook's stop, no Aether in the rig). Prints one line per change of the overlay or movie flag, then
a JSON summary.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lsharness as L  # noqa: E402

SYNC = 0xFFFF


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--fields", type=int, default=6000)
    ap.add_argument("--skip")
    ap.add_argument("--peer-lag", type=int, default=0)
    ap.add_argument("--leave-at", type=int)
    ap.add_argument("--leave-in-movie", type=int)
    ap.add_argument("--leave-in")
    a = ap.parse_args()

    h = L.Harness("gh", a.cue, a.out, 6)
    h.relay.consoles = {0, 1}
    sym = dict((l.split()[2], int(l.split()[0], 16)) for l in
               (L.SWB / "patches/guardian-heroes/build-harness/hook.sym").read_text().splitlines() if len(l.split()) == 3)
    G = sym["_G"]
    skip_seat, skip_run = (int(x) for x in a.skip.split("@")) if a.skip else (None, None)

    def ovl():
        p = h.u32(G + 8)
        return h.s.peek(p, 12).split(b"\0")[0].decode("ascii", "replace") if 0x06000000 <= p < 0x06100000 else ""

    movie = lambda: h.s.peek(G + 3, 1)[0]      # noqa: E731
    state = dict(movie_from=None, sync_from=None, leave_from=None, skipped=False)

    def bot(fr, seat=1):
        if h.rebuilt.get(fr - h.feed.delay) == SYNC:            # our console waits at a movie's end
            if state["sync_from"] is None:
                state["sync_from"] = fr
            return SYNC if fr >= state["sync_from"] + a.peer_lag else 0
        state["sync_from"] = None
        if skip_seat == 1 and state["movie_from"] is not None and fr == state["movie_from"] + skip_run:
            state["skipped"] = True
            return 0x0800
        if skip_seat == 1 and state["movie_from"] is not None and state["movie_from"] + skip_run < fr < \
                state["movie_from"] + skip_run + 4:
            return 0x0800
        return 0

    h.bot = bot
    last, f, fields_at = None, 0, {}
    while f < a.fields:
        st = h.state()
        o, m = ovl(), movie()
        if m and state["movie_from"] is None:
            state["movie_from"] = st["run"]
        if not m:
            state["movie_from"] = None
        key = (o, m)
        if key != last:
            last = key
            fields_at.setdefault(o, f)
            print("field %6d run %5d armed %d ovl %-12s movie %d" % (f, st["run"], st["armed"], o, m), flush=True)
            if f:
                h.s.shot("f%06d_%s.png" % (f, o or "boot"))
        if f and f % 600 == 0:
            h.s.shot("f%06d.png" % f)
        btn = None
        if skip_seat == 0 and m and state["movie_from"] is not None and \
                skip_run <= st["run"] - state["movie_from"] < skip_run + 4:
            btn = ["start"]
        lv = a.leave_at is not None and a.leave_at <= f
        lv = lv or (a.leave_in_movie is not None and m and state["movie_from"] is not None and
                    st["run"] - state["movie_from"] >= a.leave_in_movie)
        lv = lv or (a.leave_in is not None and o == a.leave_in and f - fields_at[o] > 300)
        if lv and state["leave_from"] is None:
            state["leave_from"] = f
            print("leave: A+B+C+Start from field %d (run %d, %s, movie %d)" % (f, st["run"], o, m), flush=True)
        if state["leave_from"] is not None:
            if f < state["leave_from"] + 30:
                btn = ["start", "a", "b", "c"]
            if f == state["leave_from"] + 60:
                h.s.shot("after_leave.png")
                break
        h.field({0: btn} if btn else None)
        f += 1
    h.s.shot("end.png")
    out = dict(h.state(), fields=f, ovl=ovl(), movie=movie(), skipped=state["skipped"])
    if state["leave_from"] is not None:
        from PIL import Image
        im = Image.open(Path(a.out) / "after_leave.png").convert("RGB")
        out["centre"] = im.getpixel((im.width // 2, im.height // 2))
        out["run_after_leave"] = h.state()["run"]
    print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
