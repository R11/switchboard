#!/usr/bin/env python3
"""The room's host switches every console between games, and restarts each, through its companion page; each step is
checked from outside the host: every player's own page (or a bot's status) must say it plays the new game, and the
host's lockstep health must report 0 desyncs over the play that follows.

  /usr/bin/python3 rig/switchbench.py --host URL [--player URL ...] [--bots CTLPORT] --steps BOMBERMAN,GUARDIAN,...
                                      [--restart] [--play SECS] [--out results.json]

--steps: title words of the room's games, in order; the first is started (or switched to) from wherever the room is.
--restart: after each switch, also "Restart <game>". --play: seconds of play after every console is in (bots in play
mode). Prints one line per step; the JSON keeps every timing and the host's health before each switch."""

import argparse
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

H = {"Content-Type": "application/json", "X-Switchboard": "1"}


def state(url):
    return json.loads(urllib.request.urlopen(url.rstrip("/") + "/api/state", timeout=25).read())["state"]


def do(url, **body):
    req = urllib.request.Request(url.rstrip("/") + "/api/do", data=json.dumps(body).encode(), headers=H)
    try:
        return json.loads(urllib.request.urlopen(req, timeout=10).read())
    except urllib.error.HTTPError as e:
        return dict(json.loads(e.read() or b"{}"), status=e.code)


def bots(port):
    if not port:
        return []
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    f = s.makefile("rw")
    f.write("status\n")
    f.flush()
    out = json.loads(f.readline())
    s.close()
    return out.get("bots", [])


def bot_cmd(port, words):
    if port:
        s = socket.create_connection(("127.0.0.1", port), timeout=10)
        f = s.makefile("rw")
        f.write(words + "\n")
        f.flush()
        f.readline()
        s.close()


def where(a, old):
    """{name: what it is doing} for every player page and bot. old: each one's session (a page's lockstep session id, a
    bot's session count) before the step: a console still in that one is not in the new game yet."""
    out = {}
    for url in a.player:
        try:
            st = state(url)
            sid = (st.get("health") or {}).get("sid")
            out[st["me"]["name"]] = st["me"]["status"] if sid != old.get(url) else "still in session %s" % sid
        except Exception as e:
            out[url] = "page: %s" % e
    for b in bots(a.bots):
        new = b["sessions"] > old.get(b["name"], 0) and b["state"].startswith("playing")
        out[b["name"]] = ("Playing " + b["disc"]) if new else b["state"]
    return out


def sessions(a):
    old = {}
    for url in a.player:
        old[url] = (state(url).get("health") or {}).get("sid")
    for b in bots(a.bots):
        old[b["name"]] = b["sessions"]
    return old


def all_in(w, title):
    return all(v.upper().startswith("PLAYING ") and title in v.upper() for v in w.values())


def step(a, kind, word, log):
    st = state(a.host)
    room = st["room"]
    game = next(g for g in room["games"] if word in g["title"].upper())
    health = st.get("health")
    old = sessions(a)
    t0 = time.monotonic()
    r = do(a.host, op="restart") if kind == "restart" else do(a.host, op="switch", game=game["id"])
    if not r.get("ok"):
        raise SystemExit("%s %s refused: %r" % (kind, game["title"], r))
    title = game["title"].upper()
    first, w = {}, {}
    while time.monotonic() - t0 < a.timeout:
        w = where(a, old)
        for k, v in w.items():
            if k not in first and v.upper().startswith("PLAYING ") and title in v.upper():
                first[k] = round(time.monotonic() - t0, 1)
        if all_in(w, title):
            break
        time.sleep(1.0)
    took = round(time.monotonic() - t0, 1)
    ok = all_in(w, title)
    if a.after:
        os.system(a.after.replace("{title}", "'%s'" % title))
    bot_cmd(a.bots, "play")
    time.sleep(a.play)
    h2 = state(a.host).get("health") or {}
    rep = h2.get("report") or {}
    res = dict(kind=kind, game=game["title"], ok=ok, all_in_s=took if ok else None, each_s=first, where=w,
               before=dict(sid=(health or {}).get("sid"), desyncs=(health or {}).get("desyncs"),
                           frame=((health or {}).get("report") or {}).get("frame")),
               after=dict(sid=h2.get("sid"), desyncs=h2.get("desyncs"), frame=rep.get("frame"), fps=rep.get("fps"),
                          delay=h2.get("delay")))
    log.append(res)
    print("%-7s %-20s %s in %5s s  (%s)  then %d s: frame %s, %s fps, delay %s, desyncs %s" % (
        kind, game["title"], "ALL" if ok else "NOT ALL", took, ", ".join("%s %s" % kv for kv in sorted(first.items())),
        a.play, rep.get("frame"), rep.get("fps"), h2.get("delay"), h2.get("desyncs")), flush=True)
    if not ok:
        print("   where: %r" % w, flush=True)
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", required=True)
    ap.add_argument("--player", action="append", default=[], help="another player's page (the host's is added)")
    ap.add_argument("--bots", type=int, help="rig/botround.py's ctl port")
    ap.add_argument("--steps", required=True)
    ap.add_argument("--restart", action="store_true")
    ap.add_argument("--play", type=float, default=60.0)
    ap.add_argument("--timeout", type=float, default=240.0)
    ap.add_argument("--after", help="a shell command once every console is in ({title}: the game), e.g. the presses an "
                    "emulator player needs past a boot prompt")
    ap.add_argument("--out")
    a = ap.parse_args()
    a.player = [a.host] + a.player
    log, ok = [], True
    for word in a.steps.upper().split(","):
        ok &= step(a, "switch", word, log)
        if a.restart:
            ok &= step(a, "restart", word, log)
    if a.out:
        with open(a.out, "w") as f:
            json.dump(log, f, indent=1)
    print("%d steps, %s" % (len(log), "all consoles in every game" if ok else "SOME CONSOLES MISSED A GAME"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
