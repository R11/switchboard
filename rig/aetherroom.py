#!/usr/bin/env python3
"""aetherroom.py: two Satiator consoles in Beetle booting Aether (at_start=1: online at boot) from a card folder whose
only discs are in AetherOnlineGames/. SAT1 hosts a room from the companion page and starts GAME1 (Aether mounts it),
then switches the room to GAME2: each hook resets its console into GAME1's switchboard (the fake Satiator puts Aether
back on any reset, so the image is put in the drive again, as a real Satiator with no Aether guard keeps it), which
boots GAME2 from the card itself. Each step passes when both helpers log the session's frames/s.

  /usr/bin/python3 rig/aetherroom.py run OUT --media DIR --aether BUILD --data DIR [--game1 SBBOMB] [--game2 SBWH4]
                                     [--line 14400,15] [--play 90]
  /usr/bin/python3 rig/aetherroom.py stop OUT

DIR: mkonline.py's AetherOnlineGames folder. BUILD: autoboot.iso and aether/LAUNCHER.BIN (saturn-autobuild's) plus
tools/aether (its omsat, for ONLINE.IDX/MAN). --data: Aether's other aether/ files (VRTILES.BIN, LOADBG.BIN, ...)."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SWB))
os.environ.setdefault("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/pad-back-to-room/"
                      "netlink/beetle-modem")
os.environ.setdefault("SIM_CORE", "/tmp/dhsmpc/mednafen_saturn_libretro.dylib")
import realsat as rs  # noqa: E402
from mkonline import disc_dir  # noqa: E402

TITLES = {"SBBOMB": "BOMBERMAN", "SBWH4": "WINTER HEAT", "SBTANK": "DEATH TANK", "SBDHL": "DIE HARD"}


def say(out, *a):
    line = "%s %s" % (time.strftime("%H:%M:%S"), " ".join(str(x) for x in a))
    print(line, flush=True)
    with open(Path(out) / "run.log", "a") as f:
        f.write(line + "\n")


def until(fn, secs, what, out):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(2)
    say(out, "FAIL timed out:", what, "shots", *shots("fail"))
    raise SystemExit(1)


def shots(label):
    got = []
    for n in (1, 2):
        try:
            got.append(rs.ctl(n, dict(frames=1, shot="%s.png" % label)).get("shot"))
        except OSError:
            got.append(None)
    return got


def api(n, body=None):
    try:
        return rs.api(n, body) or {}
    except OSError:
        return {}


def hlog(out, n):
    p = Path(out) / ("SAT%d" % n) / "mac" / "sbhelper.log"
    return p.read_text(errors="replace") if p.exists() else ""


def card(sd, a, discs):
    (sd / "aether").mkdir(parents=True)
    os.link(Path(a.aether) / "autoboot.iso", sd / "autoboot.iso")
    shutil.copy2(Path(a.aether) / "aether" / "LAUNCHER.BIN", sd / "aether" / "LAUNCHER.BIN")
    for f in Path(a.data).iterdir():
        if f.is_file():
            shutil.copy2(f, sd / "aether" / f.name)
    (sd / "aether" / "ONLINE.INI").write_bytes(b"at_start=1\npop_all=0\n")
    for code in discs:
        src = disc_dir(a.media, code)
        dst = sd / "AetherOnlineGames" / src.name
        dst.mkdir(parents=True)
        for f in src.iterdir():
            os.link(f, dst / f.name)
    tools = Path(a.aether) / "tools" / "aether" / "tools"
    # omsat fails when its pinned games.json lacks these discs' md5s (ONLINE.MAN, lab mode only); ONLINE.IDX is written
    r = subprocess.run(["/usr/bin/python3", "-E", "-s", "-m", "omsat", "online-idx", str(sd)], cwd=str(tools),
                       capture_output=True, text=True)
    if not (sd / "aether" / "ONLINE.IDX").is_file():
        raise SystemExit("omsat online-idx: %s" % (r.stdout + r.stderr)[-800:])
    return [sd / "AetherOnlineGames" / disc_dir(a.media, c).name / (disc_dir(a.media, c).name + ".cue") for c in discs]


def start(out, a):
    k = Path(os.environ["RIG"])
    pids = []
    mm = subprocess.Popen(["/usr/bin/python3", str(HERE / "fakemm.py"), "--http", str(rs.MM_HTTP), "--stun",
                           str(rs.MM_STUN)], stdout=open(out / "fakemm.log", "w"), stderr=subprocess.STDOUT,
                          start_new_session=True)
    pids.append(mm.pid)
    time.sleep(1)
    play = dict((n, rs.PLAYERS[n]) for n in (1, 2))
    lan = ",".join(str(p["udp"]) for p in play.values())
    for n, p in play.items():
        d = out / p["name"]
        sd = d / "sd"
        cues = card(sd, a, [a.game1, a.game2])
        menu = d / "autoboot.cue"
        menu.write_text('FILE "%s" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n' % (sd / "autoboot.iso"))
        (d / "discs.m3u").write_text("".join("%s\n" % c for c in [menu] + cues))
        mac = d / "mac"
        mac.mkdir()
        (mac / "netlink_player.txt").write_text(p["name"] + "\n")
        ini = d / "netlink.ini"
        ini.write_text("[helper]\ncode = 7926\nport = %d\npath = %s\nargs = --state-file %s --udp-port %d "
                       "--lan-ports %s --web-port %d --matchmaker http://127.0.0.1:%d/match_service.php "
                       "--stun 127.0.0.1:%d\n" % (p["tcp"], SWB / "helper/sbhelper.py", mac / "sbhelper_state.json",
                                                  p["udp"], lan, p["web"], rs.MM_HTTP, rs.MM_STUN))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", RIG=str(k), NLB=str(rs.NLB), SS_SATIATOR_DIR=str(sd))
        q = subprocess.Popen([str(k / ".venv/bin/python"), str(SWB / "emu/dlink.py"), str(d / "discs.m3u"), "--out",
                              str(mac), "--control", str(p["ctl"]), "--ini", str(ini), "--drop-on-boot", "22",
                              "--line", a.line], stdout=open(mac / "stdout.log", "w"), stderr=subprocess.STDOUT,
                             env=env, start_new_session=True)
        pids.append(q.pid)
    (out / "pids").write_text(" ".join(map(str, pids)))
    say(out, "started: fakemm %d, consoles %s" % (mm.pid, " ".join(map(str, pids[1:]))))


def lid(out, stop):
    """The fake Satiator shuts its lid on the next CD command, and Aether's launcher only polls status (step 7, "Disc
    never arrived"): when a console mounts an image from AetherOnlineGames, put that disc in its drive as a swap."""
    seen = {1: 0, 2: 0}
    while not stop.is_set():
        for n in (1, 2):
            p = Path(out) / ("SAT%d" % n) / "mac" / "worker-stderr.log"
            lines = p.read_text(errors="replace").splitlines() if p.exists() else []
            for line in lines[seen[n]:]:
                m = re.match(r"\[satiator\] emulate '/AetherOnlineGames/([^/]+)/out\.desc'", line)
                if not m:
                    continue
                cues = (Path(out) / ("SAT%d" % n) / "discs.m3u").read_text().splitlines()
                k = next(i for i, c in enumerate(cues) if Path(c).parent.name == m.group(1))
                for raw in (dict(eject=True), dict(disc=k), dict(eject=False)):
                    rs.ctl(n, dict(raw=raw))
                say(out, "SAT%d: %s in the drive (the lid's stand-in)" % (n, m.group(1)))
            seen[n] = len(lines)
        time.sleep(0.5)


def reset_into(out, n, folder):
    """Reset, then the image in the drive and Reset again, as realsat.reset."""
    cues = (Path(out) / ("SAT%d" % n) / "discs.m3u").read_text().splitlines()
    k = next(i for i, c in enumerate(cues) if i and Path(c).parent.name == folder)
    rs.ctl(n, dict(raw=dict(reset=True)))
    rs.ctl(n, dict(frames=20))
    for raw in (dict(eject=True), dict(disc=k), dict(eject=False), dict(reset=True)):
        rs.ctl(n, dict(raw=raw))
        rs.ctl(n, dict(frames=10))


def sessions(out, n):
    return re.findall(r"lockstep (\w{8}): our Saturn said GO", hlog(out, n))


def playing(out, sid, n, need=3):
    rows = re.findall(r"lockstep %s: (\d+) frames/s" % sid, hlog(out, n))
    return len([r for r in rows if int(r) > 0]) >= need


def step(out, a, label, game, switch=False):
    seen = [len(sessions(out, n)) for n in (1, 2)]

    def gid():
        r = (api(1).get("state") or {}).get("room") or {}
        return next((x["id"] for x in r.get("games", []) if TITLES.get(game, game) in x["title"] and x["all"]), None)
    g = until(gid, 120, "%s: %s in every seat's list" % (label, game), out)
    if switch:
        resets = [len(re.findall(r"hook resets the console", hlog(out, n))) for n in (1, 2)]
        until(lambda: api(1, {"op": "switch", "game": g}).get("ok"), 60, "%s: the switch" % label, out)
        say(out, label, "switch", game)
        until(lambda: all(len(re.findall(r"hook resets the console", hlog(out, n))) > resets[n - 1] for n in (1, 2)),
              120, "%s: both hooks reset" % label, out)
        for n in (1, 2):
            reset_into(out, n, disc_dir(a.media, a.game1).name)
    else:
        until(lambda: api(1, {"op": "game", "game": g}).get("ok"), 120, "%s: the room takes %s" % (label, game), out)
        until(lambda: api(1, {"op": "start"}).get("ok"), 120, "%s: the start" % label, out)
        say(out, label, "start", game)
    sids = until(lambda: all(len(sessions(out, n)) > seen[n - 1] for n in (1, 2)) and
                 [sessions(out, n)[-1] for n in (1, 2)], 600, "%s: both Saturns said GO" % label, out)
    sid = sids[0]
    until(lambda: all(playing(out, sid, n) for n in (1, 2)), 300, "%s: both play session %s" % (label, sid), out)
    time.sleep(a.play)
    say(out, "PASS", label, game, "session", sid, "shots", *shots(label))


def run(a):
    out = Path(a.out).resolve()
    out.mkdir(parents=True)
    start(out, a)
    stop = threading.Event()
    threading.Thread(target=lid, args=(out, stop), daemon=True).start()

    def lobby():
        st = api(1).get("state") or {}
        return any(p.get("name") == "SAT2" for p in st.get("players", []))
    until(lobby, 400, "SAT2 in SAT1's lobby (Aether online at boot)", out)
    assert api(1, {"op": "create"}).get("ok")
    until(lambda: (api(1).get("state") or {}).get("room"), 30, "the room", out)
    rid = until(lambda: next((r["id"] for r in (api(2).get("state") or {}).get("rooms", [])), None), 60,
                "SAT2 sees the room", out)
    assert api(2, {"op": "join", "room": rid}).get("ok")
    until(lambda: sum(1 for s in ((api(1).get("state") or {}).get("room") or {}).get("seats", [])
                      if s and s.get("name")) >= 2, 120, "both seats", out)
    step(out, a, "aether-room", a.game1)
    stop.set()                          # the switchboard's own mount asks for status, so the fake's lid works there
    step(out, a, "switchboard-launch", a.game2, switch=True)
    for n in (1, 2):
        t = hlog(out, n)
        for pat in (r"is not on the SD card", r"did not boot"):
            if re.search(pat, t):
                say(out, "NOTE SAT%d's helper log has %r" % (n, pat))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run", "stop"))
    ap.add_argument("out")
    ap.add_argument("--media")
    ap.add_argument("--aether")
    ap.add_argument("--data")
    ap.add_argument("--game1", default="SBBOMB")
    ap.add_argument("--game2", default="SBWH4")
    ap.add_argument("--line", default="14400,15")
    ap.add_argument("--play", type=int, default=90, help="seconds of play before each step's screenshots")
    a = ap.parse_args()
    if a.cmd == "stop":
        rs.stop(a.out)
        return
    try:
        run(a)
    finally:
        rs.stop(a.out)


if __name__ == "__main__":
    main()
