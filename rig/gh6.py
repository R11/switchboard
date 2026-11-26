#!/usr/bin/env python3
"""Drive Guardian Heroes' menus on the Mac rig (dlink.py control port) as seat 1, with lsbots seats and another real
console joining where every player presses for themselves. Timings are patches/guardian-heroes/NOTES.md's.

  RIG=<kit> $RIG/.venv/bin/python rig/gh6.py versus|story [--port 7788] [--bots 7790] [--other CMD] [--tag t]
                                                        [--shots 10] [--every 60] [--play SECS] [--sym SYM]

Starts at the title ("PRESS START BUTTON"): before it each console answers its own save prompt and movie (--boot
does that for the Mac: A at the prompt, Start through the movie, until the hook says it is in lockstep). Waits are
game steps read from the hook (its run count), so a console that stalls waits as long in game terms.
--other: a shell command with {btn} (start, a, right, ...), run where the other real console presses for itself
(MiSTer: ssh mister "echo 'press {btn}' > /tmp/padfifo", rig/padd.py running). Screenshots land in the rig's sat/
directory as <tag>-<step>.png. --play: after the flow, both real consoles keep walking and attacking for SECS
(a long-session bench), with a screenshot every --every steps; in story a player's "You Lost..." gets their Start
(CONTINUE)."""

import argparse
import json
import os
import socket
import subprocess
import time

HOOK_SYM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "patches", "guardian-heroes", "build",
                        "hook.sym")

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
    ap.add_argument("mode", choices=("versus", "story"))
    ap.add_argument("--port", type=int, default=7788)
    ap.add_argument("--bots", type=int, default=7790, help="lsbots control port (0: none)")
    ap.add_argument("--other", help="shell command template pressing {btn} on the other real console")
    ap.add_argument("--tag", default="gh")
    ap.add_argument("--shots", type=int, default=10)
    ap.add_argument("--every", type=int, default=60)
    ap.add_argument("--play", type=float, default=0, help="seconds of continuous play after the flow")
    ap.add_argument("--no-flow", action="store_true", help="the session is already in the game: only --play")
    ap.add_argument("--boot", action="store_true", help="from the session's launch: prompt, movie, then the flow")
    ap.add_argument("--sym", default=HOOK_SYM, help="the hook build's symbols (its S address)")
    a = ap.parse_args()
    ctl, bots = Ctl(a.port), Bots(a.bots)

    def state():
        """(armed, run) from the hook's state: run is the game steps played in lockstep."""
        s = next(int(w[0], 16) for w in (l.split() for l in open(a.sym)) if w[2] == "_S")
        b = bytes.fromhex(ctl(raw={"peek": [["s", "%08X" % s, 6]]})["mem"]["s"])
        return b[5], int.from_bytes(b[0:4], "big")

    def wait(n, shot=None):
        """n game steps (lockstep runs), not emulator frames: a console that stalls has fewer steps per frame."""
        end = state()[1] + n
        while state()[1] < end:
            ctl(frames=min(30, max(1, end - state()[1])))
        if shot:
            print("shot", ctl(frames=1, shot="%s-%s.png" % (a.tag, shot))["shot"], flush=True)

    def press(btn, after, shot=None):
        ctl(frames=8, buttons=[BTN[b] for b in btn.split("+")])     # a frozen (stalled) field samples no pad
        wait(after, shot)

    def other(btn):
        if a.other:
            subprocess.run(a.other.format(btn=btn), shell=True, check=False)

    if a.boot:
        for btn in ["a", "start"] * 150:            # A: the save-device prompt (System Memory); Start: the movie
            if state()[0]:
                break
            ctl(frames=4, buttons=[BTN[btn]])
            ctl(frames=120)
        else:
            raise SystemExit("no lockstep")
    if a.no_flow:
        a.mode = "play"
    else:
        wait(180, "title")                      # every console in lockstep: presses while ours is frozen are lost
        press("start", 150, "menu")
    if a.mode == "versus":
        press("down", 40)
        press("a", 200)                     # VERSUS MODE
        press("a", 250, "setup")            # Unlimited Time Battle: the player setup
        bots("tap start")                   # each pad joins with its own Start
        other("start")
        wait(90, "joined")
        press("start", 60)                  # seat 1 ready
        bots("tap start")                   # everyone else ready
        other("start")
        wait(90, "ready")
        press("a", 1200, "stage")           # "Are you sure?"
        press("a", 700, "fight0")           # stage: Arena, then the load
        bots("auto on")
        for i in range(a.shots):
            wait(a.every, "battle%03d" % ((i + 1) * a.every))
    elif a.mode == "story":
        press("a", 600, "select")           # STORY MODE: player select
        other("start")                      # 2P joins with its own Start
        wait(60)
        other("right")
        wait(40)
        other("a")
        wait(40, "picked")
        press("a", 1200, "story")
        for _ in range(50):
            press("c", 30)                  # C advances the dialogue
        for i in range(a.shots):
            wait(a.every, "coop%03d" % ((i + 1) * a.every))
    print("flow done", flush=True)
    end, k, shot_at = time.monotonic() + a.play, 0, state()[1] + a.every
    story = a.mode == "story"

    def lost():
        """Story: bit 2 / bit 3 while 1P / 2P sits at "You Lost..." (the game waits for that player)."""
        return story and bytes.fromhex(ctl(raw={"peek": [["c", "0601DD6D", 1]]})["mem"]["c"])[0] & 0x0C

    while time.monotonic() < end:
        dead = lost()
        if dead:                                # Start = CONTINUE, before any direction moves the cursor
            if dead & 4:
                press("start", 40)
            if dead & 8:
                other("start")
                wait(40)
            continue
        d = ("right", "down", "right", "up", "left")[k % 5]
        other(d)
        if lost():
            continue
        ctl(frames=40, buttons=[BTN[d]])
        if lost():
            continue
        other(("a", "b", "x")[k % 3])
        if lost():
            continue
        press(d + "+" + ("a", "b", "c")[k % 3], 20)
        k += 1
        if state()[1] >= shot_at:
            shot_at = state()[1] + a.every
            print("shot", ctl(frames=1, shot="%s-play%07d.png" % (a.tag, state()[1]))["shot"], flush=True)
    print("play done after %d rounds, run %d" % (k, state()[1]), flush=True)


if __name__ == "__main__":
    main()
