#!/usr/bin/env python3
"""Drive Fighters Megamix from its title to a versus fight on the Mac rig (dlink.py control port) as P1, with P2 an
lsbots seat or another real console. Waits are game steps read from the hook (its run count), so a console that
stalls waits as long in game terms.

  RIG=<kit> $RIG/.venv/bin/python rig/fm2.py [--port 7788] [--bots 7790] [--other CMD] [--tag fm]
                                             [--shots 10] [--every 60] [--play SECS] [--no-flow] [--sym SYM]
                                             [--macemu] [--menu]

Starts at the title (lockstep starts there; before it each console boots on its own). --other: a shell command with
{btn} (start, a, right, ...) run where the other real console presses for itself (MiSTer: ssh mister "echo 'press
{btn}' > /tmp/padfifo", rig/padd.py running). Screenshots land in the rig's sat/ directory as <tag>-<step>.png.
--play: after the flow, both players walk and attack for SECS, a screenshot every --every steps; each mode change
is printed with its run, and the fights entered are counted. --macemu: the Mac console is rig/macemu.py's (a room
session), driven through its control port, which owns dlink's.

VS MODE's GAME TYPE is picked as 1P VS 2P: its cursor (GAME_TYPE) must read 0 before the A press, else the flow stops."""

import argparse
import json
import os
import socket
import subprocess
import time

HOOK_SYM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "patches", "megamix", "build", "hook.sym")
BTN = {"a": 0, "x": 1, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7, "b": 8, "y": 9, "z": 10, "c": 11}
GAME_TYPE = 0x0609441A                  # 0 1P VS 2P, 1 1P VS CPU
MODE = 0x060E105C                       # the state table index: 8 a fight
MACEMU_CTL = 7793
STALL_S = 180                           # no run for this long: a console is gone (a stage load never ending)


class Ctl:
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port))
        self.f = self.s.makefile("rw")

    def __call__(self, **req):
        self.f.write(json.dumps(req) + "\n")
        self.f.flush()
        return json.loads(self.f.readline())


class MacemuCtl:
    """Ctl's requests through rig/macemu.py's control port: its pad thread steps the console, so idle frames are
    waited out in real time."""

    NAME = {v: k.upper() for k, v in BTN.items()}

    def ask(self, line):
        f = socket.create_connection(("127.0.0.1", MACEMU_CTL), timeout=130).makefile("rw")
        f.write(line + "\n")
        f.flush()
        return f.readline().strip()

    def __call__(self, frames=1, buttons=(), shot=None, raw=None):
        if raw is not None:
            words = " ".join("%s %d" % (p[1], p[2]) for p in raw["peek"])
            mem = json.loads(self.ask("peek " + words))["mem"]
            return {"mem": {p[0]: mem[p[1]] for p in raw["peek"]}}
        if buttons:
            self.ask("hold %s %d" % ("+".join(self.NAME[b] for b in buttons), frames))
        else:
            time.sleep(frames / 60.0)
        return {"shot": self.ask("shot " + shot[:-4]) if shot else None}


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
    ap.add_argument("--macemu", action="store_true", help="the Mac console is rig/macemu.py's")
    ap.add_argument("--menu", action="store_true", help="start at MODE SELECT, cursor on 1P MODE")
    a = ap.parse_args()
    ctl, bots = (MacemuCtl() if a.macemu else Ctl(a.port)), Bots(a.bots)
    s_addr = next(int(w[0], 16) for w in (l.split() for l in open(a.sym)) if w[2] == "_S")

    def peek(addr, n):
        return int(ctl(raw={"peek": [["m", "%08X" % addr, n]]})["mem"]["m"], 16)

    def state():
        """(armed, run): run is the game steps played in lockstep."""
        b = bytes.fromhex(ctl(raw={"peek": [["s", "%08X" % s_addr, 6]]})["mem"]["s"])
        return b[5], int.from_bytes(b[0:4], "big")

    def wait(n, shot=None):
        end = state()[1] + n
        last, since = state()[1], time.monotonic()
        while last < end:
            ctl(frames=min(30, max(1, end - last)))
            run = state()[1]
            if run != last:
                last, since = run, time.monotonic()
            elif time.monotonic() - since > STALL_S:
                raise SystemExit("stalled at run %d, mode %d" % (run, peek(MODE, 4)))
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
        if not a.menu:
            wait(200, "title")              # the title ignores pads for its first 128 steps
            press("start", 150, "press")
            press("start", 200, "menu")
        press("down", 40)
        press("down", 40, "vs")
        press("a", 300, "type")             # VS MODE: game type
        for _ in range(2):
            if peek(GAME_TYPE, 1) == 0:
                break
            press("up", 40)
        cur = peek(GAME_TYPE, 1)
        print("game type cursor %d at run %d" % (cur, state()[1]), flush=True)
        if cur != 0:
            raise SystemExit("game type is not 1P VS 2P")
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
    mode, fights = None, 0
    while time.monotonic() < end:
        m = peek(MODE, 4)
        if m != mode:
            if m == 8:
                fights += 1
            print("%s mode %s -> %d at run %d, game type %d, fights %d"
                  % (time.strftime("%H:%M:%S"), mode, m, state()[1], peek(GAME_TYPE, 1), fights), flush=True)
            mode = m
        d = ("right", "left", "right", "down", "left")[k % 5]
        p2(("left", "right", "a", "b", "x")[k % 5])
        ctl(frames=30, buttons=[BTN[d]])
        press(d + "+" + ("a", "b", "x")[k % 3], 20)
        k += 1
        if state()[1] >= shot_at:
            shot_at = state()[1] + a.every
            print("shot", ctl(frames=1, shot="%s-play%07d.png" % (a.tag, state()[1]))["shot"], flush=True)
    print("play done after %d rounds, run %d, fights entered %d" % (k, state()[1], fights), flush=True)


if __name__ == "__main__":
    main()
