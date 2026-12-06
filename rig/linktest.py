#!/usr/bin/env python3
"""linktest.py: the link test disc (SBLINK) on the Mac rig. Up to two Beetle players boot it straight away, each behind
its own modelled line (emu/dlink.py --drop-on-boot, --line), plus headless bots (a helper and a scripted lobby Saturn
each, no link test of their own: their helpers echo our packets back). Mac-only: a local matchmaker and STUN, links and
LAN announces on 127.0.0.1 and ports of their own, so a live MACEMU or MiSTer never sees these players.

  /usr/bin/python3 rig/linktest.py start OUT --disc DIR [--players 2] [--bots 0] [--line1 BPS,MS] [--line2 BPS,MS]
                                    [--refuse AT]    a dial carrying AT (e.g. '\\N0') is never answered (dlink.py)
  /usr/bin/python3 rig/linktest.py set OUT N JSON         knobs through player N's companion page, e.g. '{"size":64}'
  /usr/bin/python3 rig/linktest.py add OUT N NAME          pick (or drop) a player by name in N's test
  /usr/bin/python3 rig/linktest.py measure OUT N SECS      wait SECS, then print both sides' numbers as JSON
  /usr/bin/python3 rig/linktest.py tap OUT N BTN...        presses on player N: A B C X Y Z L R START UP DOWN LEFT RIGHT
  /usr/bin/python3 rig/linktest.py shot OUT N LABEL        a screenshot; prints its path
  /usr/bin/python3 rig/linktest.py state OUT N             the companion page's link test section
  /usr/bin/python3 rig/linktest.py stop OUT

DIR holds SBLINK.cue and SBLINK.bin (build/SBLINK)."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(HERE))
from kit import kit  # noqa: E402

NLB = Path(os.environ.get("NLB", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/bridge"))
BTN = dict(A=0, X=1, START=3, UP=4, DOWN=5, LEFT=6, RIGHT=7, B=8, Y=9, Z=10, C=11, L=12, R=13)
MM_HTTP, MM_STUN = 18879, 18878
PLAYERS = {1: dict(name="LT1", ctl=17821, tcp=21111, udp=21112, web=17951),
           2: dict(name="LT2", ctl=17822, tcp=21121, udp=21122, web=17952)}
BOT_UDP = 21140


def start(out, disc, players, bots, lines, refuse=None):
    out = Path(out).resolve()
    out.mkdir(parents=True)
    k = kit()
    pids = []
    mm = subprocess.Popen(["/usr/bin/python3", str(HERE / "fakemm.py"), "--http", str(MM_HTTP), "--stun", str(MM_STUN)],
                          stdout=open(out / "fakemm.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    pids.append(mm.pid)
    time.sleep(1)
    lan = ",".join([str(PLAYERS[n]["udp"]) for n in range(1, players + 1)] +
                   [str(BOT_UDP + i) for i in range(bots)])
    for n in range(1, players + 1):
        p = PLAYERS[n]
        d = out / p["name"]
        d.mkdir()
        m3u = d / "discs.m3u"
        m3u.write_text("%s\n" % (Path(disc).resolve() / "SBLINK.cue"))
        mac = d / "mac"
        mac.mkdir()
        (mac / "netlink_player.txt").write_text(p["name"] + "\n")
        ini = d / "netlink.ini"
        ini.write_text("[helper]\ncode = 7926\nport = %d\npath = %s\nargs = --state-file %s --udp-port %d "
                       "--lan-ports %s --web-port %d --matchmaker http://127.0.0.1:%d/match_service.php "
                       "--stun 127.0.0.1:%d\n" % (p["tcp"], SWB / "helper/sbhelper.py", mac / "sbhelper_state.json",
                                                  p["udp"], lan, p["web"], MM_HTTP, MM_STUN))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", RIG=str(k), NLB=str(NLB))
        q = subprocess.Popen([str(k / ".venv/bin/python"), str(SWB / "emu/dlink.py"), str(m3u), "--out", str(mac),
                              "--control", str(p["ctl"]), "--ini", str(ini), "--drop-on-boot", "22"] +
                             (["--line", lines[n]] if lines.get(n) else []) + (["--refuse", refuse] if refuse else []),
                             stdout=open(mac / "stdout.log", "w"), stderr=subprocess.STDOUT, env=env,
                             start_new_session=True)
        pids.append(q.pid)
    if bots:
        b = subprocess.Popen(["/usr/bin/python3", str(Path(__file__).resolve()), "bots", str(out), str(bots), lan],
                             stdout=open(out / "bots.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
        pids.append(b.pid)
    (out / "pids").write_text(" ".join(map(str, pids)))
    (out / "setup.json").write_text(json.dumps(dict(players=players, bots=bots, lines=lines)))
    print("started %s: %s" % (out, " ".join(map(str, pids))))


def run_bots(out, n, lan):
    """Headless players: a helper each and a lobby Saturn that stays present (no link test: they reflect)."""
    sys.path.insert(0, str(SWB / "helper" / "tests"))
    import test_e2e
    mm = type("MM", (), {"url": "http://127.0.0.1:%d/match_service.php" % MM_HTTP})()
    st = type("ST", (), {"port": MM_STUN})()
    d = Path(out) / "bots"
    d.mkdir(exist_ok=True)
    hs, sats = [], []
    for i in range(n):
        name = "BOT%d" % (i + 1)
        hs.append(test_e2e.HelperProc(name, str(d), mm, st, name, args=["--lan-ports", lan], udp=BOT_UDP + i))
    for h in hs:
        sats.append(test_e2e.LobbySaturn(h, 0, b"BOT LOBBY", keep=True))
    print("bots up: %s" % " ".join("BOT%d" % (i + 1) for i in range(n)), flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while True:
            time.sleep(1)
    finally:
        for h in hs:
            h.stop()


def ctl(n, req):
    s = socket.create_connection(("127.0.0.1", PLAYERS[n]["ctl"]), timeout=300)
    f = s.makefile("rw")
    f.write(json.dumps(req) + "\n")
    f.flush()
    r = json.loads(f.readline())
    s.close()
    return r


def tap(n, names):
    for b in names:
        held = 6 if b.upper() in ("UP", "DOWN", "LEFT", "RIGHT") else 10
        ctl(n, dict(frames=held, buttons=[BTN[x.upper()] for x in b.split("+")]))
        ctl(n, dict(frames=10))


def api(n, body=None):
    url = "http://127.0.0.1:%d/api/%s" % (PLAYERS[n]["web"], "do" if body is not None else "state")
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-Switchboard": "1"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


def lt(n):
    return (api(n).get("state") or {}).get("linktest")


def add(n, name):
    x = lt(n)
    hit = [p for p in x["players"] if p["name"] == name]
    if not hit:
        return {"ok": False, "error": "no player %s: %s" % (name, [p["name"] for p in x["players"]])}
    return api(n, dict(op="lt_set", toggle=hit[0]["id"]))


def measure(out, n, secs):
    """Both sides' numbers after secs; the reports used are the newest that began after the wait started."""
    t0 = time.time()
    time.sleep(secs)
    x = lt(n)
    setup = json.loads((Path(out) / "setup.json").read_text())
    line = (setup.get("lines") or {}).get(str(n)) or "none (no line model)"
    return dict(link_model=line, waited=round(time.time() - t0, 1), cfg=x["cfg"]["text"], connect=x["connect"],
                dial=x["dial"], saturn=x["saturn"], helper=x["helper"], sweep=x["sweep"])


def stop(out):
    p = Path(out) / "pids"
    for pid in (p.read_text().split() if p.exists() else []):
        try:
            os.killpg(int(pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    time.sleep(2)
    subprocess.run(["pkill", "-f", "%s/LT" % Path(out).resolve()])
    subprocess.run(["pkill", "-f", "%s/bots" % Path(out).resolve()])
    print("stopped")


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return 2
    cmd, out = a[0], a[1] if len(a) > 1 else None

    def opt(name, default=None):
        return a[a.index(name) + 1] if name in a else default
    if cmd == "start":
        start(out, opt("--disc", str(SWB / "build" / "SBLINK")), int(opt("--players", "2")), int(opt("--bots", "0")),
              {1: opt("--line1"), 2: opt("--line2")}, opt("--refuse"))
    elif cmd == "bots":
        run_bots(out, int(a[2]), a[3])
    elif cmd == "set":
        print(json.dumps(api(int(a[2]), dict(json.loads(a[3]), op="lt_set"))))
    elif cmd == "add":
        print(json.dumps(add(int(a[2]), a[3])))
    elif cmd == "measure":
        print(json.dumps(measure(out, int(a[2]), float(a[3])), indent=1))
    elif cmd == "tap":
        tap(int(a[2]), a[3:])
    elif cmd == "shot":
        print(ctl(int(a[2]), dict(frames=1, shot="%s_%s.png" % (time.strftime("%H%M%S"), a[3]))).get("shot"))
    elif cmd == "state":
        print(json.dumps(lt(int(a[2])), indent=1))
    elif cmd == "stop":
        stop(out)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
