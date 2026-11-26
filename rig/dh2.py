#!/usr/bin/env python3
"""Play Die Hard Arcade (SBDHL) on two rig consoles at once (dlink.py control ports): each walks and punches, and
presses Start every --start-every seconds (the intro, the title menu, P2's join, a continue, a new game).

  /usr/bin/python3 rig/dh2.py --ports 17801,17802 [--secs 600] [--shots 60] [--tag dh] [--other CMD]

--other: a shell command with {btn} (start, a, right, ...) for a console that is not on a control port (the MiSTer:
ssh mister "echo 'press {btn}' > /tmp/padfifo" with rig/padd.py running); it gets the same presses as the others.
Prints each console's hook run and the game's credits (0x0609FD74) every --shots seconds, with a screenshot."""

import argparse
import json
import os
import socket
import subprocess
import threading
import time

BTN = {"a": 0, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7}
HOOK_S = 0x06002200                      # hook.c's S: run first
CREDITS = 0x0609FD74
DIRS = ("right", "right", None, "left", "down", None, None, "up")


class Ctl:
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=300)
        self.f = self.s.makefile("rw")
        self.lock = threading.Lock()

    def __call__(self, **req):
        with self.lock:
            self.f.write(json.dumps(req) + "\n")
            self.f.flush()
            return json.loads(self.f.readline())

    def peek(self, addr, n):
        r = self(raw=dict(peek=[["x", "%08X" % addr, n]]))
        return bytes.fromhex(r.get("mem", {}).get("x", "") or "")


def play(ctl, other, a, stop):
    k = 0
    start_next = time.time() + 2
    while not stop.is_set():
        if time.time() >= start_next:
            start_next = time.time() + a.start_every
            btns = ["start"]
        else:
            d = DIRS[(k // 3) % len(DIRS)]
            btns = ([d] if d else []) + (["a"] if k % 3 == 0 else [])
        if ctl:
            ctl(frames=8, buttons=[BTN[b] for b in btns])
        if other and "start" in btns:
            subprocess.run(other.format(btn="start"), shell=True)
        elif other and btns:
            subprocess.run(other.format(btn=btns[0]), shell=True)
        k += 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ports", default="17801,17802")
    ap.add_argument("--secs", type=float, default=600)
    ap.add_argument("--shots", type=float, default=60)
    ap.add_argument("--start-every", type=float, default=20)
    ap.add_argument("--tag", default="dh")
    ap.add_argument("--other")
    a = ap.parse_args()
    ctls = [Ctl(int(p)) for p in a.ports.split(",") if p]
    stop = threading.Event()
    ts = [threading.Thread(target=play, args=(c, a.other if i == 0 else None, a, stop), daemon=True)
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
            cr = (c.peek(CREDITS, 1) or b"\0")[0]
            shot = c(frames=1, shot="%s-%03d.png" % (a.tag, n)).get("shot")
            row.append("c%d run %d credits %d %s" % (i + 1, run, cr, os.path.basename(shot or "")))
        print("%6.0f s  %s" % (time.time() - t0, "  ".join(row)), flush=True)
    stop.set()
    [t.join(5) for t in ts]


if __name__ == "__main__":
    main()
