#!/usr/bin/env python3
"""Play Death Tank Zwei (SBTANK) on rig consoles at once (dlink.py control ports): each presses A to join, Start every
--start-every seconds (name done, round results, the shop, the title and menu after a game), then aims, drives and
fires. Never Start with B and C together (a self-destruct).

  /usr/bin/python3 rig/dtplay.py --ports 17801,17802 [--secs 600] [--shots 60] [--tag dt] [--other CMD] [--up N]

--other: a shell command with {btn} (start, a, up, ...) for a console that is not on a control port (the MiSTer:
ssh mister "echo 'press {btn}' > /tmp/padfifo" with rig/padd.py running); it gets the first console's presses.
--up N: the first N consoles only fire, never aim: from the round's straight-up start their shells come back on them,
so rounds end. Prints each console's hook run, the game's pad count (0x0603E988) and rand() index (0x06031F3C) every
--shots seconds, with a screenshot."""

import argparse
import os
import subprocess
import threading
import time

from dh2 import BTN as DH_BTN, Ctl

BTN = dict(DH_BTN, b=8, c=11, x=1, y=9, z=10, l=12, r=13)
HOOK_S = 0x06002200                      # hook.c's S: run first
PADS = 0x0603E988
RNG = 0x06031F3C
DIRS = ("up", "down", None, "right", "left", None)


def play(ctl, other, a, i, stop, up=False):
    k = 0
    start_next = time.time() + 2 + i
    join_next = time.time() + 4 + i
    while not stop.is_set():
        if time.time() >= start_next:
            start_next = time.time() + a.start_every
            btns = ["start"]
        elif time.time() >= join_next:
            join_next = time.time() + a.start_every
            btns = ["a"]
        elif up:
            btns = ["a"] if k % 6 == 0 else []
        else:
            d = DIRS[(k // 4 + i) % len(DIRS)]
            btns = ([d] if d else []) + (["a"] if k % 5 == 0 else []) + (["l"] if (k // 9) & 1 else ["r"])
        if ctl:
            ctl(frames=8, buttons=[BTN[b] for b in btns])
        else:
            time.sleep(8 / 60)
        if other and btns:
            subprocess.run(other.format(btn=btns[0]), shell=True)
        k += 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ports", default="17801,17802")
    ap.add_argument("--secs", type=float, default=600)
    ap.add_argument("--shots", type=float, default=60)
    ap.add_argument("--start-every", type=float, default=5)
    ap.add_argument("--tag", default="dt")
    ap.add_argument("--other")
    ap.add_argument("--up", type=int, default=0)
    a = ap.parse_args()
    ctls = [Ctl(int(p)) for p in a.ports.split(",") if p]
    stop = threading.Event()
    ts = [threading.Thread(target=play, args=(c, a.other if i == 0 else None, a, i, stop, i < a.up), daemon=True)
          for i, c in enumerate(ctls or [None])]
    [t.start() for t in ts]
    t0 = time.time()
    n = 0
    while time.time() - t0 < a.secs:
        time.sleep(min(a.shots, a.secs - (time.time() - t0)))
        n += 1
        row = []
        for i, c in enumerate(ctls):
            run = int.from_bytes(c.peek(HOOK_S, 4) or b"\0\0\0\0", "big")
            pads = (c.peek(PADS, 1) or b"\0")[0]
            rng = int.from_bytes(c.peek(RNG, 4) or b"\0\0\0\0", "big")
            shot = c(frames=1, shot="%s-%03d.png" % (a.tag, n)).get("shot")
            row.append("c%d run %d pads %d rng %03X %s" % (i + 1, run, pads, rng, os.path.basename(shot or "")))
        print("%6.0f s  %s" % (time.time() - t0, "  ".join(row)), flush=True)
    stop.set()
    [t.join(5) for t in ts]


if __name__ == "__main__":
    main()
