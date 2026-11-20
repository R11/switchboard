#!/usr/bin/env python3
"""Drive Saturn Bomberman's menus to a battle on the Mac rig (dlink.py control port), as seat 1: the menus answer
pad 1 only, and in a lockstep session pad 1 is seat 1 on every console. Timings are patches/bomberman/run8.py's.

  RIG=<kit> $RIG/.venv/bin/python rig/bm8.py [--port 7788] [--from modes] [--battle-shots 8] [--tag a] [--at-select CMD]

--from modes: the game shows NORMAL / BATTLE / MASTER GAME (reach it with Start presses and screenshots: the
intro's length depends on the console, so fixed waits from boot are only right on one machine).
--at-select: a shell command run 200 fields into character select, where every seat picks with its own pad: a real
console in another seat presses there (MiSTer: ssh mister "echo 'press a' > /tmp/padfifo", rig/padd.py running).
Screenshots land in the rig's sat/ directory: <tag>-players.png, <tag>-select.png, <tag>-battleNNN.png."""

import argparse
import json
import os
import socket
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "patches", "bomberman"))
from run8 import FLOW  # noqa: E402

BTN = {"a": 0, "x": 1, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7, "b": 8, "y": 9, "z": 10, "c": 11}


class Ctl:
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port))
        self.f = self.s.makefile("rw")

    def __call__(self, **req):
        self.f.write(json.dumps(req) + "\n")
        self.f.flush()
        return json.loads(self.f.readline())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7788)
    ap.add_argument("--from", dest="start", choices=("boot", "modes"), default="boot")
    ap.add_argument("--battle-shots", type=int, default=8)
    ap.add_argument("--every", type=int, default=60)
    ap.add_argument("--tag", default="bm")
    ap.add_argument("--at-select")
    a = ap.parse_args()
    ctl = Ctl(a.port)
    flow = FLOW[6:] if a.start == "modes" else FLOW
    for step in flow:
        if step[0]:
            ctl(frames=4, buttons=[BTN[b] for b in step[0].split("+")])
        wait = step[1]
        if len(step) > 2 and step[2] == "select" and a.at_select:
            ctl(frames=200)
            subprocess.run(a.at_select, shell=True, check=False)
            wait -= 200
        r = ctl(frames=wait, **({"shot": "%s-%s.png" % (a.tag, step[2])} if len(step) > 2 else {}))
        if r.get("shot"):
            print("shot", r["shot"], flush=True)
    for i in range(a.battle_shots):
        r = ctl(frames=a.every, shot="%s-battle%03d.png" % (a.tag, i * a.every))
        print("shot", r["shot"], flush=True)


if __name__ == "__main__":
    main()
