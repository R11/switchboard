#!/usr/bin/env python3
"""realsat.py: two to five real-Saturn players on the Mac, each the Satiator menu in Beetle with a real NetLink behind a
DreamPi (emu/dlink.py --drop-on-boot): a reset or an image boot drops the call, and the far end holds the dead call
until the helper ends it or the DreamPi notices (~22 s). Mac-only: a local matchmaker and STUN (rig/fakemm.py), links
and LAN announces on 127.0.0.1 and ports of their own, so a live MACEMU or MiSTer on the LAN never sees these players.

  /usr/bin/python3 rig/realsat.py start OUT [--menu MENU_CUE] --media DIR [--disc SBBOMB] [--helper2 PATH] [--stale 22]
                                  [--players N] [--line BPS,MS] [--line1 BPS,MS] [--line2 BPS,MS] [--helper PATH]
  /usr/bin/python3 rig/realsat.py tap OUT N BTN...            presses on player N (1 to 5): A B C X Y Z L R START UP...
  /usr/bin/python3 rig/realsat.py hold OUT N BTN FRAMES
  /usr/bin/python3 rig/realsat.py shot OUT N LABEL            a screenshot; prints its path
  /usr/bin/python3 rig/realsat.py api OUT N JSON              a companion-page action, e.g. '{"op":"create"}'
  /usr/bin/python3 rig/realsat.py state OUT N                 the companion page's state
  /usr/bin/python3 rig/realsat.py reset OUT N                 the Reset button as a Satiator has it: the image boots again
  /usr/bin/python3 rig/realsat.py line OUT N BPS,MS           player N's line model from now on (started with a line)
  /usr/bin/python3 rig/realsat.py stop OUT

MEDIA holds DISC's folder as mkonline.py names it (--disc, default SBBOMB); each player's SD card gets AetherOnlineGames/ that folder, and its m3u is [menu, DISC] so a reset
of a running image can boot that image again (the fake Satiator puts the menu back on reset; the real one does not).
--helper2: another sbhelper for player 2 (an older one: a helper that never ends a call itself).
--players: 1 to 5 (default 2). --line: every player's call as a modem line (dlink.py --line), e.g. 14400,60 for the
measured DreamPi call (an upper bound: its 106-129 ms round trips include the DreamPi's and the helper's time);
--lineN: player N's.
--helper: the sbhelper both players run (default this checkout's; --helper2 still overrides player 2's).
--menu: default $SB_MENU_CUE, else out/satmenu/menutest.cue (rig/satmenu.sh builds it)."""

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
sys.path.insert(0, str(SWB))
from mkonline import disc_dir  # noqa: E402

MENU = os.environ.get("SB_MENU_CUE", str(SWB / "out/satmenu/menutest.cue"))   # rig/satmenu.sh builds it
NLB = Path(os.environ.get("NLB", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/bridge"))
BTN = dict(A=0, X=1, START=3, UP=4, DOWN=5, LEFT=6, RIGHT=7, B=8, Y=9, Z=10, C=11, L=12, R=13)
MM_HTTP, MM_STUN = 18779, 18778
PLAYERS = dict((n, dict(name="SAT%d" % n, ctl=17800 + n, tcp=21001 + 10 * n, udp=21002 + 10 * n, web=17930 + n))
               for n in range(1, 6))


def start(out, menu, media, stale, helper2, disc="SBBOMB", lines=None, helper1=None, players=2, fifo_hold=False):
    out = Path(out).resolve()
    out.mkdir(parents=True)
    k = kit()
    pids = []
    mm = subprocess.Popen(["/usr/bin/python3", str(HERE / "fakemm.py"), "--http", str(MM_HTTP), "--stun", str(MM_STUN)],
                          stdout=open(out / "fakemm.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    pids.append(mm.pid)
    time.sleep(1)
    play = dict((n, PLAYERS[n]) for n in range(1, players + 1))
    lan = ",".join(str(p["udp"]) for p in play.values())
    for n, p in play.items():
        d = out / p["name"]
        src = disc_dir(media, disc)
        sd = d / "sd" / "AetherOnlineGames" / src.name
        sd.mkdir(parents=True)
        for f in src.iterdir():
            os.link(f, sd / f.name)
        m3u = d / "discs.m3u"
        m3u.write_text("%s\n%s\n" % (Path(menu).resolve(), sd / (src.name + ".cue")))
        mac = d / "mac"
        mac.mkdir()
        (mac / "netlink_player.txt").write_text(p["name"] + "\n")
        helper = helper2 if n == 2 and helper2 else helper1 or SWB / "helper/sbhelper.py"
        ini = d / "netlink.ini"
        ini.write_text("[helper]\ncode = 7926\nport = %d\npath = %s\nargs = --state-file %s --udp-port %d "
                       "--lan-ports %s --web-port %d --matchmaker http://127.0.0.1:%d/match_service.php "
                       "--stun 127.0.0.1:%d\n" % (p["tcp"], helper, mac / "sbhelper_state.json", p["udp"], lan,
                                                  p["web"], MM_HTTP, MM_STUN))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", RIG=str(k), NLB=str(NLB), SS_SATIATOR_DIR=str(d / "sd"))
        q = subprocess.Popen([str(k / ".venv/bin/python"), str(SWB / "emu/dlink.py"), str(m3u), "--out", str(mac),
                              "--control", str(p["ctl"]), "--ini", str(ini), "--drop-on-boot", str(stale)] +
                             (["--line", lines[n]] if lines and lines.get(n) else []) +
                             (["--fifo-hold"] if fifo_hold else []),
                             stdout=open(mac / "stdout.log", "w"), stderr=subprocess.STDOUT, env=env,
                             start_new_session=True)
        pids.append(q.pid)
    (out / "pids").write_text(" ".join(map(str, pids)))
    print("started %s: fakemm %d, players %s" % (out, mm.pid, " ".join(map(str, pids[1:]))))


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
        held = 6 if b.upper() in ("UP", "DOWN", "LEFT", "RIGHT") else 14
        ctl(n, dict(frames=held, buttons=[BTN[x.upper()] for x in b.split("+")]))
        ctl(n, dict(frames=12))


def api(n, body=None):
    url = "http://127.0.0.1:%d/api/%s" % (PLAYERS[n]["web"], "do" if body is not None else "state")
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-Switchboard": "1"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


def reset(n):
    """The Satiator boots the image again on Reset: reset (the fake puts the menu back), then the image as disc 1."""
    ctl(n, dict(raw=dict(reset=True)))
    ctl(n, dict(frames=20))
    for raw in (dict(eject=True), dict(disc=1), dict(eject=False), dict(reset=True)):
        ctl(n, dict(raw=raw))
        ctl(n, dict(frames=10))


def stop(out):
    p = Path(out) / "pids"
    for pid in (p.read_text().split() if p.exists() else []):
        try:
            os.killpg(int(pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    time.sleep(2)
    subprocess.run(["pkill", "-f", "%s/SAT" % Path(out).resolve()])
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
        n = int(opt("--players", "2"))
        start(out, opt("--menu", MENU), opt("--media"), float(opt("--stale", "22")), opt("--helper2"), opt("--disc", "SBBOMB"),
              dict((k, opt("--line%d" % k, opt("--line"))) for k in range(1, n + 1)), opt("--helper"), n)
    elif cmd == "tap":
        tap(int(a[2]), a[3:])
    elif cmd == "hold":
        ctl(int(a[2]), dict(frames=int(a[4]), buttons=[BTN[x.upper()] for x in a[3].split("+")]))
    elif cmd == "shot":
        print(ctl(int(a[2]), dict(frames=1, shot="%s_%s.png" % (time.strftime("%H%M%S"), a[3]))).get("shot"))
    elif cmd == "api":
        print(json.dumps(api(int(a[2]), json.loads(a[3]))))
    elif cmd == "state":
        print(json.dumps(api(int(a[2])), indent=1))
    elif cmd == "reset":
        reset(int(a[2]))
    elif cmd == "line":
        print(json.dumps(ctl(int(a[2]), dict(line=a[3]))))
    elif cmd == "stop":
        stop(out)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
