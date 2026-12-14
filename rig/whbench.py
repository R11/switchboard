#!/usr/bin/env python3
"""Winter Heat rooms on the realsat rig: N Satiator-menu players (rig/realsat.py, 2-4), every call on one line model, a
room created on SAT1's companion page, joined by the rest, WINTER HEAT started; every console plays as rig/whplay.py;
after --secs the lines change to --line2 for --secs2.

  /usr/bin/python3 rig/whbench.py run OUT --players 4 --line 14400,15 [--line2 14400,60] [--secs 600] [--secs2 480]
                                  [--menu CUE] [--media DIR] [--spike LINE/EVERY/FOR]

--spike: in the first phase the last player's line is LINE for FOR seconds every EVERY seconds (the host's delay jumps
up as its round trip does, then comes down again).
  /usr/bin/python3 rig/whbench.py report OUT

report: each helper's desyncs, digests and delays (its own log), and each console's hook counters, from the host's 10 s
lines."""

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/pad-back-to-room/"
                      "netlink/beetle-modem")
os.environ.setdefault("SIM_CORE", "/tmp/dhsmpc/mednafen_saturn_libretro.dylib")
import realsat as rs  # noqa: E402
from dh2 import Ctl  # noqa: E402
import whplay  # noqa: E402

MENU = rs.MENU
TITLE = "WINTER HEAT"


def say(out, *a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(Path(out) / "bench.log", "a") as f:
        f.write(line + "\n")


def until(fn, secs, what):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(1)
    raise SystemExit("timed out: %s" % what)


def hlog(out, n):
    p = Path(out) / ("SAT%d" % n) / "mac" / "sbhelper.log"
    return p.read_text(errors="replace") if p.exists() else ""


def api(n, body=None):
    try:
        return rs.api(n, body) or {}
    except OSError:
        return {}


def room_up(out, players):
    def lobby():
        s1 = api(1).get("state")
        return s1 and all(any(p["name"] == "SAT%d" % n and p.get("invite") for p in s1["players"])
                          for n in range(2, players + 1))
    until(lobby, 300, "every player in the lobby")
    api(1, {"op": "create"})
    until(lambda: (api(1).get("state") or {}).get("room"), 20, "the room")
    for n in range(2, players + 1):
        rid = until(lambda: next((r["id"] for r in (api(n).get("state") or {}).get("rooms", [])), None), 30,
                    "SAT%d sees it" % n)
        assert api(n, {"op": "join", "room": rid})["ok"]
        until(lambda: (api(n).get("state") or {}).get("room"), 20, "SAT%d is in" % n)

    def gid():
        r = (api(1).get("state") or {}).get("room") or {}
        return next((g["id"] for g in r.get("games", []) if TITLE in g["title"] and g["all"]), None)
    assert api(1, {"op": "game", "game": until(gid, 60, "the game everyone has")})["ok"]
    assert api(1, {"op": "start"})["ok"]
    until(lambda: all("our Saturn said GO" in hlog(out, n) for n in range(1, players + 1)), 300, "every console in")


def spikes(out, players, line, spike, stop):
    ln, every, dur = spike.split("/")
    while not stop.wait(float(every)):
        rs.ctl(players, dict(line=ln))
        say(out, "SAT%d line %s" % (players, ln))
        if stop.wait(float(dur)):
            break
        rs.ctl(players, dict(line=line))
        say(out, "SAT%d line %s" % (players, line))


def run(out, players, line, line2, secs, secs2, menu, media, spike=None):
    rs.start(out, menu, media, 22, None, "SBWH4", dict((n, line) for n in range(1, players + 1)), None, players)
    try:
        say(out, "started", players, "players", line)
        room_up(out, players)
        say(out, "every console said GO")
        ctls = [Ctl(rs.PLAYERS[n]["ctl"]) for n in range(1, players + 1)]
        stop = threading.Event()

        class A:
            join = 40.0
        ts = [threading.Thread(target=whplay.play, args=(c, None, A, i, stop), daemon=True) for i, c in enumerate(ctls)]
        [t.start() for t in ts]
        spiked = threading.Event()
        if spike:
            threading.Thread(target=spikes, args=(out, players, line, spike, spiked), daemon=True).start()
        t0 = time.time()
        k = 0
        for phase, (ln, dur) in enumerate(((line, secs), (line2, secs2))):
            if not ln or not dur:
                continue
            if phase:
                spiked.set()
                for n in range(1, players + 1):
                    rs.ctl(n, dict(line=ln))
                say(out, "lines now", ln)
            end = time.time() + dur
            while time.time() < end:
                time.sleep(min(60, max(1, end - time.time())))
                k += 1
                row = []
                for i, c in enumerate(ctls):
                    run_ = int.from_bytes(c.peek(whplay.HOOK_S, 4) or b"\0" * 4, "big")
                    shot = c(frames=1, shot="wh-%03d.png" % k).get("shot")
                    row.append("SAT%d run %d %s" % (i + 1, run_, os.path.basename(shot or "")))
                say(out, "%.0f s" % (time.time() - t0), " ".join(row))
        stop.set()
        spiked.set()
        [t.join(10) for t in ts]
    finally:
        rs.stop(out)
    report(out)


def report(out):
    for d in sorted(Path(out).glob("SAT*")):
        log = (d / "mac" / "sbhelper.log").read_text(errors="replace") if (d / "mac" / "sbhelper.log").exists() else ""
        digests = re.findall(r"bundles 0-(\d+) digest (\w+)", log)
        ends = re.findall(r"lockstep \w+ ended \(([^)]*)\): (.*)", log)
        reports = re.findall(r"(\d+) frames/s, .*?; frame (\d+), delay (\d+);.*", log)
        delays = sorted(set(int(x[2]) for x in reports))
        print("%s: last digest %s; delays seen %s; %d desync lines" % (
            d.name, digests[-1] if digests else None, delays, len(re.findall(r"desync", log))))
        for e in ends[-1:]:
            print("   ended (%s): %s" % e)
    with open(Path(out) / "digests.json", "w") as f:
        json.dump({d.name: re.findall(r"bundles 0-(\d+) digest (\w+)",
                                      (d / "mac" / "sbhelper.log").read_text(errors="replace"))
                   for d in sorted(Path(out).glob("SAT*")) if (d / "mac" / "sbhelper.log").exists()}, f, indent=1)


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run", "report"))
    ap.add_argument("out")
    ap.add_argument("--players", type=int, default=2)
    ap.add_argument("--line", default="14400,15")
    ap.add_argument("--line2", default="14400,60")
    ap.add_argument("--secs", type=float, default=600)
    ap.add_argument("--secs2", type=float, default=480)
    ap.add_argument("--menu", default=MENU)
    ap.add_argument("--media", default="/tmp/wh4/on/AetherOnlineGames")
    ap.add_argument("--spike")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.out, a.players, a.line, a.line2, a.secs, a.secs2, a.menu, a.media, a.spike)
    else:
        report(a.out)


if __name__ == "__main__":
    main()
