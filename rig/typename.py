#!/usr/bin/env python3
"""Pad presses that type NAME on the switchboard's letter grid (cursor on A) and save it.
  typename.py NAME --mac     -> rig/mac.sh ctl requests, one per line
  typename.py NAME --mister  -> pad.py script lines"""
import json
import sys

ROWS = ["ABCDEFGHIJ", "KLMNOPQRST", "UVWXYZ0123", "456789_"]   # saturn-app keyboard widget
MAC = {"up": 4, "down": 5, "left": 6, "right": 7, "a": 0, "b": 8, "start": 3}
MISTER = {"up": "lsup", "down": "lsdown", "left": "lsleft", "right": "lsright"}   # the hat does not reach the core


def presses(name):
    r = c = 0
    out = []
    for ch in name.upper():
        tr = next(i for i, row in enumerate(ROWS) if ch in row)
        tc = ROWS[tr].index(ch)
        out += ["down" if tr > r else "up"] * abs(tr - r) + ["right" if tc > c else "left"] * abs(tc - c) + ["a"]
        r, c = tr, tc
    return out + ["start"]


if __name__ == "__main__":
    for p in presses(sys.argv[1]):
        if "--mac" in sys.argv:
            print(json.dumps({"frames": 4, "buttons": [MAC[p]]}))
            print(json.dumps({"frames": 4}))
        else:
            print("press %s\nwait 0.25" % MISTER.get(p, p))
