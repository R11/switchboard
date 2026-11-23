#!/usr/bin/env python3
"""Drive Fighters Megamix from its title to a versus fight on the Mac rig (dlink.py control port) as P1, with P2 an
lsbots seat or another real console. Waits are game steps read from the hook (its run count), so a console that
stalls waits as long in game terms.

  RIG=<kit> $RIG/.venv/bin/python rig/fm2.py [--port 7788] [--bots 7790] [--other CMD] [--tag fm]
                                             [--shots 10] [--every 60] [--play SECS] [--no-flow] [--sym SYM]

Starts at the title (lockstep starts there; before it each console boots on its own). --other: a shell command with
{btn} (start, a, right, ...) run where the other real console presses for itself (MiSTer: ssh mister "echo 'press
{btn}' > /tmp/padfifo", rig/padd.py running). Screenshots land in the rig's sat/ directory as <tag>-<step>.png.
--play: after the flow, both players walk and attack for SECS, a screenshot every --every steps."""

import argparse
import json
import os
import socket
import subprocess
import time

HOOK_SYM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "patches", "megamix", "build", "hook.sym")
BTN = {"a": 0, "x": 1, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7, "b": 8, "y": 9, "z": 10, "c": 11}


class Ctl:
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port))
        self.f = self.s.makefile("rw")

    def __call__(self, **req):
        self.f.write(json.dumps(req) + "\n")
        self.f.flush()
        return json.loads(self.f.readline())


class Bots:
    def __init__(self, port):
        self.f = socket.create_connection(("127.0.0.1", port)).makefile("rw") if port else None

    def __call__(self, line):
        if self.f:
            self.f.write(line + "\n")
            self.f.flush()
            self.f.readline()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7788)
    ap.add_argument("--bots", type=int, default=7790, help="lsbots control port (0: none)")
    ap.add_argument("--other", help="shell command template pressing {btn} on the other real console")
    ap.add_argument("--tag", default="fm")
    ap.add_argument("--shots", type=int, default=6)
    ap.add_argument("--every", type=int, default=120)
    ap.add_argument("--play", type=float, default=0, help="seconds of continuous play after the flow")
    ap.add_argument("--no-flow", action="store_true", help="already in a fight: only --play")
    ap.add_argument("--sym", default=HOOK_SYM, help="the hook build's symbols (its S address)")
    a = ap.parse_args()
    ctl, bots = Ctl(a.port), Bots(a.bots)
    s_addr = next(int(w[0], 16) for w in (l.split() for l in open(a.sym)) if w[2] == "_S")

    def state():
        """(armed, run): run is the game steps played in lockstep."""
        b = bytes.fromhex(ctl(raw={"peek": [["s", "%08X" % s_addr, 6]]})["mem"]["s"])
        return b[5], int.from_bytes(b[0:4], "big")

    def wait(n, shot=None):
        end = state()[1] + n
        while state()[1] < end:
            ctl(frames=min(30, max(1, end - state()[1])))
        if shot:
            print("shot", ctl(frames=1, shot="%s-%s.png" % (a.tag, shot))["shot"], flush=True)

    def press(btn, after, shot=None):
        ctl(frames=8, buttons=[BTN[b] for b in btn.split("+")])
        wait(after, shot)

    def p2(btn):
        bots("tap %s" % btn)
        if a.other:
            subprocess.run(a.other.format(btn=btn), shell=True, check=False)

    for _ in range(600):
        if state()[0]:
            break
        ctl(frames=30)
    else:
        raise SystemExit("no lockstep")
    if not a.no_flow:
        wait(200, "title")                  # the title ignores pads for its first 128 steps
        press("start", 150, "press")
        press("start", 200, "menu")
        press("down", 40)
        press("down", 40, "vs")
        press("a", 300, "type")             # VS MODE: game type
        press("down", 40)
        press("a", 300, "select")           # 1P VS 2P: character select
        press("a", 120)                     # P1 picks
        p2("a")                             # P2 picks
        wait(600, "picked")
        press("a", 900, "stage")            # stage type: P1's pick
        wait(300, "fight0")
        for i in range(a.shots):
            wait(a.every, "fight%04d" % ((i + 1) * a.every))
    print("flow done, run %d" % state()[1], flush=True)
    end, k = time.monotonic() + a.play, 0
    shot_at = state()[1] + a.every
    while time.monotonic() < end:
        d = ("right", "left", "right", "down", "left")[k % 5]
        p2(("left", "right", "a", "b", "x")[k % 5])
        ctl(frames=30, buttons=[BTN[d]])
        press(d + "+" + ("a", "b", "x")[k % 3], 20)
        k += 1
        if state()[1] >= shot_at:
            shot_at = state()[1] + a.every
            print("shot", ctl(frames=1, shot="%s-play%07d.png" % (a.tag, state()[1]))["shot"], flush=True)
    print("play done after %d rounds, run %d" % (k, state()[1]), flush=True)


if __name__ == "__main__":
    main()
