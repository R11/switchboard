#!/usr/bin/env python3
"""The online lag benchmark on the Mac rig: one Beetle console (rig/macemu.py --cd, no cartridge) on a PROBE=1 disc
and one headless seat (rig/lsbots.py), both helpers with the same sbhelper.py --lag-probe scenario, a session file
that pins the input delay, rig/fakemm.py for the links. Offline: links and announces on 127.0.0.1 ports of its own.

  /usr/bin/python3 rig/lagonline.py run OUT --online DIR --boot SBWH4 --probe wh [--delay 1] [--line 14400,15]
                                    [--bot-first] [--secs 900]

DIR holds <boot>/ (mkonline.py --probe). --bot-first: the bot is seat 1 (its helper hosts), so the scenario's seat-1
presses are the peer's on the Beetle console. OUT/report.json: the Beetle helper's per-press lines and its summary."""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
MM_HTTP, MM_STUN = 18879, 18878
DL, CTL, UDP, WEB, CALL = 18991, 18992, 22191, 18993, 22192
BOT_PORT, BOT_CTL = 22200, 7795
LAN = "%d,%d" % (UDP, BOT_PORT)
TITLES = {"wh": ("WINTER HEAT 4P", 2), "bomb": ("SATURN BOMBERMAN", 1)}


def say(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def wait_log(path, pattern, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        try:
            m = re.search(pattern, path.read_text(errors="replace"))
        except OSError:
            m = None
        if m:
            return m
        time.sleep(1)
    raise SystemExit("%s: no %r in %.0f s" % (path, pattern, secs))


def run(a):
    out = Path(a.out).resolve()
    out.mkdir(parents=True)
    game_key = a.probe.split(",")[0]
    title, width = TITLES[game_key]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", SBHELPER_LAN_PORTS=LAN)
    procs = []
    mm = subprocess.Popen(["/usr/bin/python3", str(HERE / "fakemm.py"), "--http", str(MM_HTTP), "--stun", str(MM_STUN)],
                          stdout=open(out / "fakemm.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    procs.append(mm)
    mac, sfile = out / "mac", out / "session.json"
    seats = ["LAGBOT", "LAGMAC"] if a.bot_first else ["LAGMAC", "LAGBOT"]
    mmurl = "http://127.0.0.1:%d/match_service.php" % MM_HTTP
    hargs = "--session %s --matchmaker %s --stun 127.0.0.1:%d --lan-addr 127.0.0.1 --lan-ports %s --lag-probe %s" % (
        sfile, mmurl, MM_STUN, LAN, a.probe)
    rep = dict(boot=a.boot, probe=a.probe, delay=a.delay, line=a.line, seats=seats)
    try:
        time.sleep(1)
        subprocess.run(["/usr/bin/python3", str(HERE / "macemu.py"), "start", "--dir", str(mac), "--name", "LAGMAC",
                        "--cd", "--online", a.online, "--boot", a.boot, "--helper-args", hargs,
                        "--ports", "%d,%d,%d,%d,%d" % (DL, CTL, UDP, WEB, CALL)] +
                       (["--line", a.line] if a.line else []),
                       check=True, stdout=open(out / "macemu.log", "w"), stderr=subprocess.STDOUT, env=env)
        log = mac / "current" / "mac" / "sbhelper.log"
        game = wait_log(log, r"HELLO ver \d+ caps \w+ game (\w{8})", 240).group(1)
        sess = dict(seats=seats, delay=a.delay, pad=width, mode="fixed", pin=True, game=game)
        if a.record:
            sess["record"] = str(out / "match.lsrec")
        sfile.write_text(json.dumps(sess))
        bots = subprocess.Popen(["/usr/bin/python3", str(HERE / "lsbots.py"), str(out / "bots"), "--session",
                                 str(sfile), "--names", "LAGBOT", "--port", str(BOT_PORT), "--title", title,
                                 "--control", str(BOT_CTL), "--matchmaker", mmurl, "--stun", "127.0.0.1:%d" % MM_STUN,
                                 "--lag-probe", a.probe, "--idle"],
                                stdout=open(out / "lsbots.log", "w"), stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)
        procs.append(bots)
        wait_log(log, r"our Saturn said GO", 300)
        say("lockstep started (game %s, delay %d%s)" % (game, a.delay, ", line %s" % a.line if a.line else ""))
        if a.watch:                     # emu/dlink.py: each frame's changed values in mac/current/mac/watch.log
            import socket
            with socket.create_connection(("127.0.0.1", DL), timeout=60) as c:
                w = [(n, ad, int(k)) for n, ad, k in (x.split(":") for x in a.watch.split(","))]
                c.sendall((json.dumps({"watch": w}) + "\n").encode())
                say("watch: %s" % c.makefile().readline().strip())
        m = wait_log(log, r"lag probe summary (\{.*\})", a.secs)
        text = log.read_text(errors="replace")
        rep["summary"] = json.loads(m.group(1))
        rep["presses"] = re.findall(r"lag probe: press (\d+) by seat (\d+) at run (\d+): (.*)", text)
        rep["delays"] = re.findall(r"input delay .*", text)
        rep["log"] = str(log)
        say(re.findall(r"lag probe \w+: R-F.*", text)[-1])
    finally:
        subprocess.run(["/usr/bin/python3", str(HERE / "macemu.py"), "stop", "--dir", str(mac)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for p in procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    (out / "report.json").write_text(json.dumps(rep, indent=1))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run",))
    ap.add_argument("out")
    ap.add_argument("--online", required=True, help="the folder holding the PROBE=1 disc folder")
    ap.add_argument("--boot", default="SBWH4")
    ap.add_argument("--probe", default="wh", help="sbhelper.py --lag-probe, given to both helpers")
    ap.add_argument("--delay", type=int, default=1)
    ap.add_argument("--line", metavar="BPS,MS", help="the Beetle console's call on emu/dlink.py's line model")
    ap.add_argument("--bot-first", action="store_true")
    ap.add_argument("--record", action="store_true", help="the host's bundles to OUT/match.lsrec")
    ap.add_argument("--watch", metavar="NAME:ADDR:N,...", help="work RAM the Beetle console logs every frame it changes")
    ap.add_argument("--secs", type=float, default=900, help="how long the scenario may take once lockstep starts")
    return run(ap.parse_args())


if __name__ == "__main__":
    sys.exit(main())
