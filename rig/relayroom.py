#!/usr/bin/env python3
"""A two-seat relay room of one switchboard disc on the realsat rig: two Satiator-menu players in Beetle, each call
through dlink.py --line (the Saturn's own modem and its FIFO) and --drop-on-boot 22. SAT1 hosts, SAT2 joins, the
host picks the game and starts; the room's start boots the disc on both and the helpers relay the call.

  /usr/bin/python3 rig/relayroom.py run OUT --disc SBVON --title VIRTUAL-ON|EFE3800B [--line 14400,15] [--media DIR]
  /usr/bin/python3 rig/relayroom.py pair OUT LABEL         a screenshot of both consoles at once, side by side
  /usr/bin/python3 rig/relayroom.py tap OUT N|both BTN...  (realsat.py tap; both: at the same time)
  /usr/bin/python3 rig/relayroom.py mash OUT SECS BTN...   both consoles press BTNs in turn (4 frames on, 4 off), with a
                                                           screenshot pair every 15 s
  /usr/bin/python3 rig/relayroom.py end OUT                the host ends the game, both consoles press Reset, and
                                                           both are back in the room
  /usr/bin/python3 rig/relayroom.py relay OUT              each helper's relay lines
  /usr/bin/python3 rig/relayroom.py stats OUT              per console: UART overruns (dlink's count, frames), a..f handshakes, the relay's B/s
  /usr/bin/python3 rig/relayroom.py stop OUT

MEDIA holds DISC/ (default /tmp/segaget-media); --fifo-hold: dlink's old delivery that never overruns the FIFO;
--helper PATH: the sbhelper both run (default this checkout's); --region Japan: Japanese consoles (Beetle picks the region from the first disc otherwise). The run leaves the rig up; stop ends it."""

import argparse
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
                      "netlink/beetle-modem")      # the kit with the fake Satiator, as lsroom.py
os.environ.setdefault("SIM_CORE", "/tmp/dhsmpc/mednafen_saturn_libretro.dylib")
import realsat as rs  # noqa: E402


def say(out, *a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(Path(out) / "bench.log", "a") as f:
        f.write(line + "\n")


def until(fn, secs, what, out):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(1)
    say(out, "timed out:", what)
    raise SystemExit(1)


def api(n, body=None):
    try:
        return rs.api(n, body) or {}
    except OSError:
        return {}


def state(n):
    return api(n).get("state") or {}


def hlog(out, n):
    p = Path(out) / ("SAT%d" % n) / "mac" / "sbhelper.log"
    return p.read_text(errors="replace") if p.exists() else ""


def relays(out, n):
    return re.findall(r"^.*relay [0-9A-F]{8}.*$", hlog(out, n), re.M)


def run(a):
    out = Path(a.out).resolve()
    if a.region:
        os.environ["SIM_CORE_OPTS"] = "beetle_saturn_region=" + a.region
    rs.start(out, rs.MENU, a.media, 22, None, a.disc, {1: a.line, 2: a.line}, a.helper, 2, a.fifo_hold)
    (out / "seats.json").write_text(json.dumps(dict(disc=a.disc, title=a.title, line=a.line)))
    until(lambda: "SAT2" in [p["name"] for p in state(1).get("players", [])], 400, "SAT2 in SAT1's lobby", out)
    assert api(1, {"op": "create"}).get("ok")
    rid = until(lambda: next((r["id"] for r in state(2).get("rooms", [])), None), 60, "SAT2 sees the room", out)
    assert api(2, {"op": "join", "room": rid}).get("ok")

    def full():
        r = state(1).get("room") or {}
        return sum(1 for s in r.get("seats", []) if s and s.get("name")) >= 2 and r
    until(full, 120, "both seats taken", out)

    def gid():
        r = state(1).get("room") or {}
        return next((x["id"] for x in r.get("games", [])
                     if a.title.lower() in (x["title"].lower(), x["id"]) and x["all"]), None)
    g = until(gid, 120, "the game both have", out)
    say(out, "room %s, game %s" % (rid, g))
    assert api(1, {"op": "game", "game": g}).get("ok")
    t0 = time.time()
    assert api(1, {"op": "start"}).get("ok")
    until(lambda: all(any("begins" in x for x in relays(out, n)) for n in (1, 2)), 400, "both relays begin", out)
    say(out, "both relays begin, %.0f s after start" % (time.time() - t0))


def pair(out, label):
    got = {}

    def one(n):
        got[n] = rs.ctl(n, dict(frames=1, shot="%s_%s.png" % (time.strftime("%H%M%S"), label))).get("shot")
    ts = [threading.Thread(target=one, args=(n,)) for n in (1, 2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    m = Path(out) / "pairs" / ("%s_%s.png" % (time.strftime("%H%M%S"), label))
    m.parent.mkdir(exist_ok=True)
    subprocess.run([str(rs.kit() / ".venv/bin/python"), str(HERE / "montage.py"), str(m), got[1], got[2]], check=True)
    print(m)


def tap(who, btns):
    if who == "both":
        ts = [threading.Thread(target=rs.tap, args=(n, btns)) for n in (1, 2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    else:
        rs.tap(int(who), btns)


def mash(out, secs, btns):
    stop = threading.Event()

    def one(n):
        k = 0
        while not stop.is_set():
            b = btns[(k + n) % len(btns)]
            rs.ctl(n, dict(frames=4, buttons=[rs.BTN[x.upper()] for x in b.split("+")]))
            rs.ctl(n, dict(frames=4))
            k += 1
    ts = [threading.Thread(target=one, args=(n,), daemon=True) for n in (1, 2)]
    [t.start() for t in ts]
    t0 = time.time()
    while time.time() - t0 < secs:
        time.sleep(min(15, max(0, secs - (time.time() - t0))))
        pair(out, "mash%03d" % (time.time() - t0))
    stop.set()
    [t.join(5) for t in ts]


def end(out):
    out = Path(out).resolve()
    mark = dict((n, len(hlog(out, n))) for n in (1, 2))
    r = api(1, {"op": "end"})
    say(out, "end:", json.dumps(r))
    time.sleep(3)
    for n in (1, 2):
        rs.reset(n)
    say(out, "both reset")

    def back():
        return all("MY_GAME" in hlog(out, n)[mark[n]:] and (state(n).get("room") or {}).get("id") for n in (1, 2))
    until(back, 240, "both switchboards back in the room", out)
    say(out, "both switchboards back in the room")


def stats(out):
    for n in (1, 2):
        rig = Path(out) / ("SAT%d" % n) / "mac" / "rig.log"
        r = rig.read_text(errors="replace") if rig.exists() else ""
        over = re.findall(r"UART overrun total (\d+)", r)
        f = len(re.findall(r"from game 1 B: 66 \|f\|", r))
        log = hlog(out, n)
        ts = lambda m: time.mktime(time.strptime(m[:19], "%Y-%m-%d %H:%M:%S"))
        b = re.findall(r"^(\S+ \S+) .*relay ([0-9A-F]{8}) .*begins", log, re.M)
        e = re.findall(r"^(\S+ \S+) .*relay ([0-9A-F]{8}) .*ended \(([^)]*)\): sent (\d+) B, received (\d+) B, "
                       r"(\d+) payloads lost", log, re.M)
        print("SAT%d: UART overruns %s in %d frames, a..f handshakes %d" % (n, over[-1] if over else 0, len(over), f))
        for t0, rid in b:
            for t1, rid2, why, sent, recv, lost in e:
                if rid2 == rid:
                    d = max(1.0, ts(t1) - ts(t0))
                    print("  relay %s %.0f s (%s): sent %s B (%.0f B/s), received %s B (%.0f B/s), %s lost"
                          % (rid, d, why, sent, int(sent) / d, recv, int(recv) / d, lost))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run", "pair", "tap", "mash", "end", "relay", "stats", "stop"))
    ap.add_argument("out")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--disc")
    ap.add_argument("--title")
    ap.add_argument("--line", default="14400,15")
    ap.add_argument("--media", default="/tmp/segaget-media")
    ap.add_argument("--helper", help="the sbhelper both consoles' helpers run")
    ap.add_argument("--region", help="the consoles' region, a beetle_saturn_region value (e.g. Japan)")
    ap.add_argument("--fifo-hold", action="store_true", help="dlink's old delivery: no UART overruns (a diagnosis)")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a)
    elif a.cmd == "pair":
        pair(a.out, a.rest[0])
    elif a.cmd == "tap":
        tap(a.rest[0], a.rest[1:])
    elif a.cmd == "mash":
        mash(a.out, float(a.rest[0]), a.rest[1:])
    elif a.cmd == "end":
        end(a.out)
    elif a.cmd == "relay":
        for n in (1, 2):
            print("SAT%d" % n)
            print("\n".join(relays(a.out, n)[-6:]))
    elif a.cmd == "stats":
        stats(a.out)
    else:
        rs.stop(a.out)


if __name__ == "__main__":
    main()
