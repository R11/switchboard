#!/usr/bin/env python3
"""Probe saturn.dreampipe.net/match_service.php semantics in room -1 with TEST-NET identities.
  /usr/bin/python3 rig/mm_probe.py EXPERIMENT [--log FILE]      (EXPERIMENT: see EXPERIMENTS below, or "all")
Every identity an experiment registers is timed out and status-checked before it returns.
Stock rooms are only ever asked `status`: a `match` there could take a real player's waiter.
Only rooms -1 and -2 are ever written to."""

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request

URL = "https://saturn.dreampipe.net/match_service.php"
KEY = "mySuperSecretSaturnKey1234"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
ROOM = "-1"
ROOM2 = "-2"                    # the only other two-character room no dial string reaches
STOCK_ROOMS = ["20", "21", "22", "23", "24", "25", "26", "09", "04", "35"]
GAP_S = 0.5                     # at most two requests a second

_last = [0.0]
_log = [None]
_t0 = time.time()


def ip12(ip):
    return "".join(x.zfill(3) for x in ip.split("."))


def call(action, ip, port=None, room=ROOM, tag=""):
    wait = _last[0] + GAP_S - time.time()
    if wait > 0:
        time.sleep(wait)
    p = {"action": action, "gameID": room, "client_ip": ip12(ip)}
    if port is not None:
        p["port"] = port
    p["key"] = KEY
    req = urllib.request.Request(URL + "?" + urllib.parse.urlencode(p), headers={"User-Agent": UA})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            code, body = r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read().decode(errors="replace")
    except Exception as e:  # noqa: BLE001
        code, body = None, "%s: %s" % (type(e).__name__, e)
    _last[0] = time.time()
    rec = {"t": round(t - _t0, 2), "tag": tag, "action": action, "room": room, "ip": ip, "port": port,
           "http": code, "body": body, "ms": int((_last[0] - t) * 1000)}
    line = json.dumps(rec)
    print(line, flush=True)
    if _log[0]:
        _log[0].write(line + "\n")
        _log[0].flush()
    try:
        return json.loads(body)
    except ValueError:
        return {"_raw": body}


def note(msg):
    print("# " + msg, flush=True)
    if _log[0]:
        _log[0].write("# " + msg + "\n")
        _log[0].flush()


def opp(r):
    a = r.get("opponent ip_address")
    if not a:
        return None
    return ".".join(str(int(a[0][i:i + 3])) for i in range(0, 12, 3)) + ":" + str(a[1])


class Ids:
    """The identities an experiment used, so cleanup cannot miss one."""

    def __init__(self, rooms=(ROOM,)):
        self.ips = set()
        self.rooms = rooms

    def __call__(self, ip, port):
        self.ips.add(ip)
        return ip, port

    def clean(self):
        for room in self.rooms:
            for ip in sorted(self.ips):
                call("timeout", ip, room=room, tag="cleanup")
        for room in self.rooms:
            for ip in sorted(self.ips):
                r = call("status", ip, room=room, tag="cleanup-check")
                if r.get("status") == "matched":
                    note("NOT CLEAN after timeout: %s room %s %s" % (ip, room, r))


def x_rewait(ids):
    """1: A waits, B matches A, A sees matched, A waits again at once; C then matches."""
    A, B, C = ids("192.0.2.11", 31001), ids("192.0.2.12", 31002), ids("192.0.2.13", 31003)
    call("wait", *A, tag="A wait")
    call("status", A[0], tag="A status before")
    r = call("match", *B, tag="B match")
    note("B got %s" % opp(r))
    call("status", A[0], tag="A status after B")
    call("status", A[0], tag="A status again (is matched sticky?)")
    call("wait", *A, tag="A re-wait")
    call("status", A[0], tag="A status after re-wait (did wait clear matched?)")
    r = call("match", *C, tag="C match")
    note("C got %s" % opp(r))
    call("status", A[0], tag="A status after C")
    r = call("match", *B, tag="B match again")
    note("B (second) got %s" % opp(r))


def x_order(ids, rounds=3, reverse=False):
    """2: A, B, C wait in that order; D matches, then E, then F, then G; repeated.
    reverse: A has the highest IP and port, so arrival order and address order disagree."""
    for n in range(rounds):
        base = 20 + 10 * n
        W = [ids("192.0.2.%d" % (base + k), 32000 + 10 * n + k) for k in range(3)]
        if reverse:
            W.reverse()
        M = [ids("192.0.2.%d" % (base + 5 + k), 32005 + 10 * n + k) for k in range(4)]
        note("round %d: waiters A=%s B=%s C=%s" % (n, W[0][0], W[1][0], W[2][0]))
        for i, w in enumerate(W):
            call("wait", *w, tag="r%d %s wait" % (n, "ABC"[i]))
            time.sleep(1.0)
        for i, m in enumerate(M):
            r = call("match", *m, tag="r%d %s match" % (n, "DEFG"[i]))
            note("r%d %s got %s" % (n, "DEFG"[i], opp(r)))
        for i, w in enumerate(W):
            call("status", w[0], tag="r%d %s status" % (n, "ABC"[i]))
        ids.clean()
        ids.ips.clear()


def x_lifetime(ids, ages):
    """3: a waiter registered once and never renewed; a fresh identity matches after each age."""
    for n, age in enumerate(ages):
        W = ids("192.0.2.%d" % (60 + n), 33000 + n)
        M = ids("192.0.2.%d" % (80 + n), 33100 + n)
        call("wait", *W, tag="life%d wait (age %ds)" % (n, age))
        time.sleep(age)
        r = call("match", *M, tag="life%d match after %ds" % (n, age))
        note("after %ds: %s" % (age, opp(r)))
        ids.clean()
        ids.ips.clear()


def x_stagger(ids, step, n):
    """3b: n waiters registered step seconds apart, then matched until empty: FIFO hands back the survivors,
    so one run brackets the lifetime to within step."""
    W = [ids("192.0.2.%d" % (170 + k), 33200 + k) for k in range(n)]
    M = [ids("192.0.2.%d" % (200 + k), 33300 + k) for k in range(n + 1)]
    born = []
    for k, w in enumerate(W):
        if k:
            time.sleep(step)
        born.append(time.time())
        call("wait", *w, tag="stagger W%d wait" % k)
    time.sleep(step)
    for k, m in enumerate(M):
        r = call("match", *m, tag="stagger M%d match" % k)
        o = opp(r)
        if o is None:
            break
        i = ["%s:%d" % w for w in W].index(o)
        note("alive: W%d, age %ds" % (i, time.time() - born[i]))
    note("waiters not returned are expired; ages at registration-order index: oldest first")


def x_rewait_dup(ids):
    """3b: the same identity waits twice; two matchers. Duplicate entry or refresh? Also a port change."""
    A = ids("192.0.2.91", 34001)
    M1, M2, M3 = ids("192.0.2.92", 34002), ids("192.0.2.93", 34003), ids("192.0.2.94", 34004)
    call("wait", *A, tag="A wait")
    call("wait", *A, tag="A wait again, same port")
    r = call("match", *M1, tag="M1 match")
    note("M1 got %s" % opp(r))
    r = call("match", *M2, tag="M2 match (a duplicate would answer here)")
    note("M2 got %s" % opp(r))
    call("wait", A[0], 34001, tag="A wait port 34001")
    call("wait", A[0], 34011, tag="A wait port 34011 (same IP, new port)")
    r = call("match", *M3, tag="M3 match")
    note("M3 got %s (newest port wins = overwrite)" % opp(r))
    r = call("match", *M2, tag="M2 match again")
    note("M2 again got %s" % opp(r))
    B = ids("192.0.2.95", 34005)
    call("timeout", A[0], tag="A timeout")
    call("wait", *A, tag="A wait (first in queue)")
    time.sleep(1.0)
    call("wait", *B, tag="B wait (second)")
    time.sleep(1.0)
    call("wait", *A, tag="A wait again (to the back, or keeps its place?)")
    r = call("match", *M1, tag="M1 match")
    note("M1 got %s (B = re-wait requeues at the back)" % opp(r))


def x_same_ip(ids):
    """4: two identities share client_ip, different ports; two matchers."""
    ip = "198.51.100.7"
    X, Y = ids(ip, 35001), ids(ip, 35002)
    M1, M2 = ids("198.51.100.21", 35101), ids("198.51.100.22", 35102)
    call("wait", *X, tag="X wait")
    call("wait", *Y, tag="Y wait (same IP)")
    r = call("match", *M1, tag="M1 match")
    note("M1 got %s" % opp(r))
    call("status", ip, tag="shared-IP status")
    r = call("match", *M2, tag="M2 match")
    note("M2 got %s" % opp(r))


def x_empty(ids):
    """5: match with nobody waiting; does match or status register the caller?"""
    E, F, G, H = (ids("192.0.2.%d" % k, 36000 + k) for k in (101, 102, 103, 104))
    r = call("match", *E, tag="E match, empty room")
    note("E got %s" % opp(r))
    call("status", E[0], tag="E status after its own empty match")
    r = call("match", *F, tag="F match (finds E if match registered E)")
    note("F got %s" % opp(r))
    call("status", G[0], tag="G status, never registered")
    r = call("match", *H, tag="H match (finds G if status registered G)")
    note("H got %s" % opp(r))


def x_race(ids, rounds=3):
    """6: one waiter, two matchers fired back-to-back with no gap (the only exception to GAP_S)."""
    import threading
    for n in range(rounds):
        W = ids("192.0.2.%d" % (110 + n), 37000 + n)
        P, Q = ids("192.0.2.%d" % (120 + n), 37100 + n), ids("192.0.2.%d" % (130 + n), 37200 + n)
        call("wait", *W, tag="race%d W wait" % n)
        out = {}
        go = threading.Event()

        def fire(who, ident):
            go.wait()
            out[who] = raw_match(ident, "race%d %s match" % (n, who))

        ts = [threading.Thread(target=fire, args=(w, i)) for w, i in (("P", P), ("Q", Q))]
        for t in ts:
            t.start()
        time.sleep(0.6)
        go.set()
        for t in ts:
            t.join()
        note("race%d P got %s, Q got %s" % (n, opp(out["P"]), opp(out["Q"])))
        call("status", W[0], tag="race%d W status" % n)
        ids.clean()
        ids.ips.clear()
        time.sleep(1.0)


def raw_match(ident, tag):
    p = {"action": "match", "gameID": ROOM, "client_ip": ip12(ident[0]), "port": ident[1], "key": KEY}
    req = urllib.request.Request(URL + "?" + urllib.parse.urlencode(p), headers={"User-Agent": UA})
    t = time.time()
    with urllib.request.urlopen(req, timeout=10) as r:
        body = r.read().decode(errors="replace")
    rec = {"t": round(t - _t0, 3), "tag": tag, "action": "match", "room": ROOM, "ip": ident[0],
           "port": ident[1], "body": body, "ms": int((time.time() - t) * 1000)}
    print(json.dumps(rec), flush=True)
    if _log[0]:
        _log[0].write(json.dumps(rec) + "\n")
    return json.loads(body)


def x_misc(ids):
    """7: does wait clear a pending matched?; status after timeout; matched record lifetime; room spelling."""
    A, B, C = ids("192.0.2.141", 38001), ids("192.0.2.142", 38002), ids("192.0.2.143", 38003)
    call("wait", *A, tag="A wait")
    call("match", *B, tag="B match")
    call("timeout", A[0], tag="A timeout while matched")
    call("status", A[0], tag="A status after timeout (clean?)")
    r = call("match", *C, tag="C match after A timeout")
    note("C got %s" % opp(r))
    D, E = ids("192.0.2.144", 38004), ids("192.0.2.145", 38005)
    call("wait", *D, tag="D wait")
    call("match", *E, tag="E match")
    call("status", D[0], tag="D status (matched)")
    time.sleep(150)
    call("status", D[0], tag="D status 150s later, never acknowledged (does matched expire?)")
    call("status", B[0], tag="B status: does the matcher also get a record?")
    call("status", E[0], tag="E status: does the matcher also get a record?")
    F, G = ids("192.0.2.146", 38006), ids("192.0.2.147", 38007)
    call("wait", F[0], F[1], room="-01", tag="F wait room -01")
    r = call("match", G[0], G[1], room="-1", tag="G match room -1 (is -01 the same room?)")
    note("G got %s" % opp(r))
    call("timeout", F[0], room="-01", tag="F timeout room -01")


def x_pool(ids, n=20):
    """7c: n waiters at once, n+1 matchers: does every waiter come back, oldest first?"""
    W = [ids("198.51.100.%d" % (100 + k), 39200 + k) for k in range(n)]
    M = [ids("198.51.100.%d" % (150 + k), 39300 + k) for k in range(n + 1)]
    for i, w in enumerate(W):
        call("wait", *w, tag="pool W%d wait" % i)
    got = []
    for i, m in enumerate(M):
        r = call("match", *m, tag="pool M%d match" % i)
        got.append(opp(r))
    want = ["%s:%d" % w for w in W] + [None]
    note("pool: %s" % ("all %d back in arrival order, then nobody" % n if got == want else "DIFFERS: %s" % got))


def x_self(ids):
    """7d: can a waiter's own match return itself?"""
    A, B = ids("198.51.100.171", 39401), ids("198.51.100.172", 39402)
    call("wait", *A, tag="A wait (only waiter)")
    r = call("match", *A, tag="A match, same IP and port")
    note("A alone got %s" % opp(r))
    call("status", A[0], tag="A status")
    call("wait", *A, tag="A wait")
    r = call("match", A[0], 39411, tag="A match, same IP, other port")
    note("A (other port) got %s" % opp(r))
    call("wait", *A, tag="A wait")
    time.sleep(1.0)
    call("wait", *B, tag="B wait")
    r = call("match", *A, tag="A match with A oldest, B behind")
    note("A with B behind got %s" % opp(r))
    call("status", B[0], tag="B status")


def x_rooms(ids):
    """8: is one-entry-per-IP per room or across rooms? Only rooms -1 and -2; X's port says which wait answered."""
    ids.rooms = (ROOM, ROOM2)
    A, B = ROOM, ROOM2

    def step(n, title):
        ids.clean()
        ids.ips.clear()
        note("rooms%d: %s" % (n, title))

    step(0, "are the queues separate at all?")
    Y, M = ids("192.0.2.221", 40001), ids("192.0.2.222", 40002)
    call("wait", Y[0], Y[1], room=B, tag="Y wait -2")
    r = call("match", M[0], M[1], room=A, tag="M match -1 (finds Y if rooms share one queue)")
    note("M in -1 got %s" % opp(r))
    r = call("match", M[0], M[1], room=B, tag="M match -2")
    note("M in -2 got %s" % opp(r))

    for n, (first, second) in ((1, (A, B)), (2, (B, A))):
        step(n, "X waits in %s (port 1), then in %s (port 2)" % (first, second))
        X = ids("192.0.2.%d" % (223 + 3 * n), 0)[0]
        M1, M2 = ids("192.0.2.%d" % (224 + 3 * n), 40100 + n), ids("192.0.2.%d" % (225 + 3 * n), 40200 + n)
        call("wait", X, 41001, room=first, tag="X wait %s port 41001" % first)
        call("wait", X, 41002, room=second, tag="X wait %s port 41002" % second)
        call("status", X, room=first, tag="X status %s" % first)
        call("status", X, room=second, tag="X status %s" % second)
        r = call("match", M1[0], M1[1], room=first, tag="M1 match %s (X still there?)" % first)
        note("rooms%d M1 in %s got %s" % (n, first, opp(r)))
        r = call("match", M2[0], M2[1], room=second, tag="M2 match %s" % second)
        note("rooms%d M2 in %s got %s" % (n, second, opp(r)))
        call("status", X, room=first, tag="X status %s after both" % first)
        call("status", X, room=second, tag="X status %s after both" % second)

    step(3, "X waits in -1; Y waits in -2; X matches in -2")
    X, Y, M = ids("192.0.2.232", 42001), ids("192.0.2.233", 42002), ids("192.0.2.234", 42003)
    call("wait", X[0], X[1], room=A, tag="X wait -1")
    call("wait", Y[0], Y[1], room=B, tag="Y wait -2")
    r = call("match", X[0], 42011, room=B, tag="X match -2 port 42011 (Y, or X itself if one queue)")
    note("rooms3 X in -2 got %s" % opp(r))
    for ip, nm in ((X[0], "X"), (Y[0], "Y")):
        call("status", ip, room=A, tag="%s status -1" % nm)
        call("status", ip, room=B, tag="%s status -2" % nm)
    r = call("match", M[0], M[1], room=A, tag="M match -1 (X's -1 entry survived?)")
    note("rooms3 M in -1 got %s" % opp(r))

    step(4, "X waits in -1; X times out in -2")
    X, M = ids("192.0.2.235", 43001), ids("192.0.2.236", 43002)
    call("wait", X[0], X[1], room=A, tag="X wait -1")
    call("timeout", X[0], room=B, tag="X timeout -2")
    call("status", X[0], room=A, tag="X status -1")
    r = call("match", M[0], M[1], room=A, tag="M match -1 (X survived a -2 timeout?)")
    note("rooms4 M in -1 got %s" % opp(r))

    step(5, "X waits in -1 and -2; Z matches X in -2; X's status in each room")
    X, Z, M = ids("192.0.2.237", 0)[0], ids("192.0.2.238", 44002), ids("192.0.2.239", 44003)
    call("wait", X, 44001, room=A, tag="X wait -1 port 44001")
    call("wait", X, 44011, room=B, tag="X wait -2 port 44011")
    r = call("match", Z[0], Z[1], room=B, tag="Z match -2")
    note("rooms5 Z in -2 got %s" % opp(r))
    call("status", X, room=A, tag="X status -1 (Z's match visible here?)")
    call("status", X, room=B, tag="X status -2")
    r = call("match", M[0], M[1], room=A, tag="M match -1 (X still waiting in -1?)")
    note("rooms5 M in -1 got %s" % opp(r))
    call("status", X, room=A, tag="X status -1 after M")
    call("status", X, room=B, tag="X status -2 after M (Z's record survived a -1 match?)")

    step(6, "Z matches X in -2; X waits in -1 before reading -2: does the -2 matched record survive?")
    X, Z, M = ids("192.0.2.240", 45001), ids("192.0.2.241", 45002), ids("192.0.2.242", 45003)
    call("wait", X[0], X[1], room=B, tag="X wait -2")
    r = call("match", Z[0], Z[1], room=B, tag="Z match -2")
    note("rooms6 Z in -2 got %s" % opp(r))
    call("wait", X[0], 45011, room=A, tag="X wait -1 port 45011, -2 record unread")
    call("status", X[0], room=B, tag="X status -2 (still matched to Z?)")
    call("status", X[0], room=A, tag="X status -1")
    r = call("match", M[0], M[1], room=A, tag="M match -1")
    note("rooms6 M in -1 got %s" % opp(r))
    call("status", X[0], room=B, tag="X status -2 after M")


def x_stock(ids, ips):
    """Every TEST-NET IP the probe used, status in the stock rooms: must not be matched there."""
    for room in STOCK_ROOMS:
        for ip in ips:
            r = call("status", ip, room=room, tag="stock check")
            if r.get("status") == "matched":
                note("VISIBLE in stock room %s: %s" % (room, r))


ALL_IPS = (["192.0.2.%d" % k for k in (11, 12, 13)] + ["192.0.2.%d" % k for k in range(20, 57)]
           + ["192.0.2.%d" % k for k in range(60, 96)] + ["198.51.100.7", "198.51.100.21", "198.51.100.22"]
           + ["192.0.2.%d" % k for k in range(101, 105)] + ["192.0.2.%d" % k for k in range(110, 133)]
           + ["192.0.2.%d" % k for k in range(141, 148)] + ["198.51.100.%d" % k for k in range(100, 173)] + ["192.0.2.%d" % k for k in range(170, 211)]
           + ["192.0.2.%d" % k for k in range(221, 243)])

EXPERIMENTS = {
    "rewait": x_rewait, "order": x_order, "dup": x_rewait_dup, "sameip": x_same_ip,
    "empty": x_empty, "race": x_race, "misc": x_misc, "order-rev": lambda ids: x_order(ids, 2, reverse=True),
    "pool": x_pool, "self": x_self, "rooms": x_rooms,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("experiment", choices=sorted(EXPERIMENTS) + ["lifetime", "stagger", "stock", "stock-rooms", "sweep"])
    ap.add_argument("--ages", default="30,90,150,240", help="lifetime: comma-separated seconds")
    ap.add_argument("--log")
    a = ap.parse_args()
    if a.log:
        _log[0] = open(a.log, "a")
    note("start %s %s" % (a.experiment, time.strftime("%Y-%m-%d %H:%M:%S %Z")))
    ids = Ids()
    try:
        if a.experiment == "lifetime":
            x_lifetime(ids, [int(s) for s in a.ages.split(",")])
        elif a.experiment == "stagger":
            x_stagger(ids, int(a.ages.split(",")[0]), int(a.ages.split(",")[1]))
        elif a.experiment == "stock":
            x_stock(ids, sorted(set(ALL_IPS)))
        elif a.experiment == "sweep":
            for ip in sorted(set(ALL_IPS)):
                call("timeout", ip, tag="sweep")
                call("timeout", ip, room=ROOM2, tag="sweep")
        elif a.experiment == "stock-rooms":
            x_stock(ids, ["192.0.2.%d" % k for k in range(221, 243)])
        else:
            EXPERIMENTS[a.experiment](ids)
    finally:
        ids.clean()
    return 0


if __name__ == "__main__":
    sys.exit(main())
