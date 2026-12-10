#!/usr/bin/env python3
"""Play Winter Heat 4P (SBWH4) on rig consoles at once (dlink.py control ports): console 1 presses START at the title
and A for 11 EVENT HEAT; every console presses START for its first --join seconds (joining character select) and A
to pick; then each mashes A (the events' run and push) at its own pace, stops for 2 s in every 12 (a start waits for no
buttons) and taps B now and then (jump, tuck). A carries every result and intro screen.

  /usr/bin/python3 rig/whplay.py --ports 17801,17802 [--secs 600] [--shots 60] [--tag wh] [--other CMD]

--other: a shell command with {btn} (start, a, b) for a console that is not on a control port (the MiSTer:
ssh mister "echo 'press {btn}' > /tmp/padfifo" with rig/padd.py running); it gets the first console's presses.
Prints each console's hook run, the game's field count (0x06061DC4) and slRandom's state every --shots seconds, with a
screenshot."""

import argparse
import os
import subprocess
import threading
import time

from dh2 import BTN as DH_BTN, Ctl

BTN = dict(DH_BTN, b=8, c=11)
HOOK_S = 0x06002100                      # hook.c's S: run first
FIELDS = 0x06061DC4
RNG = 0x060FFF3C


def play(ctl, other, a, i, stop):
    t0 = time.time()
    k = 0
    while not stop.is_set():
        t = time.time() - t0
        if t < a.join:
            btns = ["start"] if (k + i) % 4 == 0 else ["a"] if (k + i) % 4 == 2 else []
            frames = 8
        elif (t + 3 * i) % 12 < 2:
            btns, frames = [], 8
        else:
            btns = ["b"] if k % 23 == 0 else ["a"] if k % 2 == 0 else []
            frames = 3 + i % 2
        if ctl:
            ctl(frames=frames, buttons=[BTN[b] for b in btns])
        else:
            time.sleep(frames / 60)
        if other and btns:
            subprocess.run(other.format(btn=btns[0]), shell=True)
        k += 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ports", default="17801,17802")
    ap.add_argument("--secs", type=float, default=600)
    ap.add_argument("--shots", type=float, default=60)
    ap.add_argument("--join", type=float, default=40)
    ap.add_argument("--tag", default="wh")
    ap.add_argument("--other")
    a = ap.parse_args()
    ctls = [Ctl(int(p)) for p in a.ports.split(",") if p]
    stop = threading.Event()
    ts = [threading.Thread(target=play, args=(c, a.other if i == 0 else None, a, i, stop), daemon=True)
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
            fc = int.from_bytes(c.peek(FIELDS, 4) or b"\0\0\0\0", "big")
            rng = int.from_bytes(c.peek(RNG, 4) or b"\0\0\0\0", "big")
            shot = c(frames=1, shot="%s-%03d.png" % (a.tag, n)).get("shot")
            row.append("c%d run %d fields %d rng %08X %s" % (i + 1, run, fc, rng, os.path.basename(shot or "")))
        print("%6.0f s  %s" % (time.time() - t0, "  ".join(row)), flush=True)
    stop.set()
    [t.join(5) for t in ts]


if __name__ == "__main__":
    main()
