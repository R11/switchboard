#!/usr/bin/env python3
"""Cold-boot a disc in Beetle, drive Battle Game to an 8-player match, take screenshots.

  RIG=<kit> $RIG/.venv/bin/python run8.py DISC.cue OUTDIR [--tap]

--tap: Beetle's own 6-player adaptor on port 1 (the stock disc then shows 7 players: tap + port 2).
Then 480 battle fields with a screenshot every 60.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from beetle import Saturn  # noqa: E402

# (buttons for pad 1, frames to wait after) from cold boot; menus answer only pad 1 except character select.
FLOW = [
    (None, 1800), ("start", 120), ("start", 120), ("start", 200), ("start", 200), ("start", 200),   # intro, title
    ("down", 20), ("a", 500),             # BATTLE GAME, loads Bomber Stadium
    ("a", 150),                           # Which mode: Match
    ("a", 120),                           # Battle
    ("a", 90, "players"),                 # Stage: Normal (8 players max) -- player list on screen
    ("a", 60), ("a", 60), ("a", 90),      # Mode Single, Players, OK
    ("a", 90), ("a", 90), ("a", 90),      # Rules, rule list OK, Com level
    ("a", 90), ("a", 180), ("a", 90),     # OK, Bombers, character select up
    ("a", 900, "select"),                 # pad 1 picks; the other pads pick on their own taps
    ("a", 120), ("a", 640),               # Stage, start (battle on screen by the end)
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--tap", action="store_true")
    a = ap.parse_args()
    s = Saturn(a.cue, a.out, multitap=(a.tap, False))
    for step in FLOW:
        if step[0]:
            s.press(0, *step[0].split("+"), after=0)
        s.run(step[1])
        if len(step) > 2:
            print("shot", s.shot(step[2] + ".png"))
    for i in range(480):
        s.run(1)
        if i % 60 == 0:
            print("shot", s.shot("battle%03d.png" % i))
    s.save("battle.state")


if __name__ == "__main__":
    main()
