#!/usr/bin/env python3
"""MACEMU: a real Saturn player on the Mac. The lobby disc runs in Beetle (rig/dlink.py: the MiSTer daemon behind the
emulated modem, a real sbhelper on the real LAN and room -1), with no cartridge and a live pad. The helper's load_core
goes to a fake MiSTer_cmd (rig/fakemister.py): the disc it names is swapped in and the Saturn reset, as a MiSTer reloads.
Its name and identity (state dir) are kept across runs, so peers see the same player come back.

  /usr/bin/python3 rig/macemu.py start [--dir /tmp/macemu] [--online DIR] [--name MACEMU] [--helper rig/sbdiag.py]
  /usr/bin/python3 rig/macemu.py ctl idle|select|walk|play|busy    pad modes, as rig/botround.py's
  /usr/bin/python3 rig/macemu.py ctl tap A [DOWN ...]              short presses: A B C X Y Z L R START UP DOWN LEFT RIGHT
  /usr/bin/python3 rig/macemu.py ctl hold A+C 60                   hold buttons N frames
  /usr/bin/python3 rig/macemu.py ctl shot [LABEL]                  a screenshot; prints its path
  /usr/bin/python3 rig/macemu.py ctl status | disc N | discs | peek 06005700 200 [ADDR N ...]
  /usr/bin/python3 rig/macemu.py stop

--online: a folder of disc folders (each with one .cue), e.g. SBLOBBY (build/SBLOBBY) and SBBOMB; the first disc booted is
SBLOBBY.
--satiator SD: a Satiator console instead (the kit's fake Satiator, RIG): SD holds online/<disc>/ with out.desc, the
helper has no launcher (as a DreamPi's), and the console boots --boot (a folder in SD/online, or a .cue in SD such as
autoboot.cue for a menu on the card, e.g. Aether) first.
--cd: a plain CD console (no launcher, no Satiator): it boots --boot from --online and its player swaps discs by hand.
--line BPS,MS and --drop-on-boot SECS: rig/dlink.py's line model. --ports DL,CTL,UDP,WEB[,CALL]: more players on one Mac.
The companion page for this player is on the Mac's LAN address, http://10.0.0.22:7927/ on the bench (join rooms there,
or with the pad)."""

import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(HERE))
from fakemister import FakeMister  # noqa: E402
from kit import kit  # noqa: E402
from lsbots import busy_pad  # noqa: E402

NLB = Path(os.environ.get("NLB", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/bridge"))
DL, CTL, UDP, WEB, CALL = 7792, 7793, 20012, 7927, 20011
FPS = 59.94
BTN = dict(A=0, X=1, START=3, UP=4, DOWN=5, LEFT=6, RIGHT=7, B=8, Y=9, Z=10, C=11, L=12, R=13)
DIRS = (BTN["RIGHT"], BTN["DOWN"], BTN["LEFT"], BTN["UP"])
MODES = ("idle", "select", "walk", "play", "busy")
PAD_BITS = ((0x80, "RIGHT"), (0x20, "DOWN"), (0x40, "LEFT"), (0x10, "UP"), (0x02, "C"))


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def discs(online):
    """[cue] in boot order: the lobby disc first."""
    out = []
    for d in sorted(Path(online).iterdir()):
        cues = sorted(d.glob("*.cue")) if d.is_dir() else []
        if cues:
            out.append(cues[0])
    out.sort(key=lambda c: c.parent.name.upper() != "SBLOBBY")
    return out


def start(a):
    M = Path(a.dir)
    state = M / "state"
    state.mkdir(parents=True, exist_ok=True)
    (M / "mgl").mkdir(exist_ok=True)
    out = M / ("run-" + time.strftime("%H%M%S"))
    mac = out / "mac"
    mac.mkdir(parents=True)
    cur = M / "current"
    if cur.is_symlink() or cur.exists():
        cur.unlink()
    cur.symlink_to(out)
    player = state / "netlink_player.txt"
    if not player.exists():
        player.write_text(a.name + "\n")
    (mac / "netlink_player.txt").write_text(player.read_text())
    if a.cd:
        ds = [c for c in discs(a.online) if c.parent.name.upper() == a.boot.upper()]
        if not ds:
            raise SystemExit("%s/%s: no disc to boot" % (a.online, a.boot))
    elif a.satiator and (Path(a.satiator) / a.boot).is_file():
        ds = [Path(a.satiator) / a.boot] + discs(Path(a.satiator) / "AetherOnlineGames")
    elif a.satiator:
        ds = [c for c in discs(Path(a.satiator) / "online") if c.parent.name.upper() == a.boot.upper()]
        if not ds:
            raise SystemExit("%s/online/%s: no disc to boot" % (a.satiator, a.boot))
    else:
        ds = discs(a.online)
    if not ds or not (a.satiator or a.cd) and ds[0].parent.name.upper() != "SBLOBBY":
        raise SystemExit("%s: needs an SBLOBBY folder (build/SBLOBBY) and the game discs" % a.online)
    (M / "discs.m3u").write_text("".join("%s\n" % d for d in ds))
    (M / "discs.json").write_text(json.dumps([str(d) for d in ds]))
    ini = out / "mac-netlink.ini"
    launch = "" if a.satiator or a.cd else "--games %s --mister-cmd %s --mgl-dir %s " % (a.online, M / "MiSTer_cmd", M / "mgl")
    ini.write_text("[helper]\ncode = 7926\nport = %d\npath = %s\nargs = --state-file %s --player-file %s "
                   "--udp-port %d %s--web-port %d %s\n"
                   % (CALL, os.path.abspath(a.helper) if a.helper else SWB / "helper/sbhelper.py",
                      state / "sbhelper_state.json", player, UDP, launch, WEB, a.helper_args))
    q = subprocess.Popen(["/usr/bin/python3", "-I", str(Path(__file__).resolve()), "serve", "--dir", str(M),
                          "--ports", a.ports, "--busy-seat", str(a.busy_seat)] + (["--satiator", a.satiator] if a.satiator else []) +
                         (["--cd"] if a.cd else []),
                         stdout=open(out / "pad.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(2)
    k = Path(a.kit) if a.kit else kit()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", RIG=str(k), NLB=str(NLB))
    if a.satiator:
        env["SS_SATIATOR_DIR"] = os.path.abspath(a.satiator)
    line = (["--line", a.line] if a.line else []) + (["--drop-on-boot", str(a.drop_on_boot)] if a.drop_on_boot else []) + \
        (["--fifo-hold"] if a.fifo_hold else [])
    p = subprocess.Popen([str(k / ".venv/bin/python"), str(HERE / "dlink.py"), str(M / "discs.m3u"), "--out",
                          str(mac), "--control", str(DL), "--ini", str(ini), "--real-lan"] + line,
                         stdout=open(mac / "stdout.log", "w"), stderr=subprocess.STDOUT, env=env, start_new_session=True)
    (M / "pids").write_text("%d %d" % (p.pid, q.pid))
    print("dlink %d (kit %s), pad server %d, out %s, discs: %s" % (p.pid, k, q.pid, out,
                                                                   ", ".join(d.parent.name for d in ds)))


class Pad:
    def __init__(self, seat=0):
        self.mode, self.lock, self.jobs = "idle", threading.Lock(), []
        self.seat = seat
        self.f = None

    def ask(self, req):
        if self.f is None:
            s = socket.create_connection(("127.0.0.1", DL))
            self.f = s.makefile("rw")
        self.f.write(json.dumps(req) + "\n")
        self.f.flush()
        return json.loads(self.f.readline())

    def run(self):
        run, sel_t = 0, 0
        t0, stepped = time.monotonic(), 0
        while True:
            # a console's pace: Beetle left free outruns the others and spends the session waiting for them
            lag = t0 + stepped / FPS - time.monotonic()
            if lag > 0:
                time.sleep(lag)
            elif lag < -0.5:
                t0, stepped = time.monotonic(), 0
            with self.lock:
                job = self.jobs.pop(0) if self.jobs else None
                mode = self.mode
            if job:
                req, box, done = job
                try:
                    box.update(self.ask(req))
                except Exception as e:
                    self.f = None
                    box["error"] = str(e)
                done.set()
                continue
            buttons = []
            if mode == "busy":
                b = busy_pad(self.seat, 2 * run)
                buttons = [BTN[n] for bit, n in PAD_BITS if b & bit]
            elif mode in ("walk", "play"):
                buttons = [DIRS[(run >> 6) & 3]]
                if mode == "play" and (run & 127) < 4:
                    buttons.append(BTN["C"])
            elif mode.startswith("select"):
                if mode == "select":
                    with self.lock:
                        self.mode = mode = "select:3"
                    sel_t = 0
                n = int(mode.split(":")[1])
                if n > 0:
                    if sel_t < 8:
                        buttons = [BTN["C"]]
                    sel_t += 1
                    if sel_t >= 60:
                        sel_t = 0
                        with self.lock:
                            self.mode = "select:%d" % (n - 1)
            try:
                self.ask(dict(frames=2, buttons=buttons))
                stepped += 2
            except Exception as e:
                self.f = None
                say("dlink: %s" % e)
                time.sleep(1)
            run += 1

    def do(self, req):
        box, done = {}, threading.Event()
        with self.lock:
            self.jobs.append((req, box, done))
        done.wait(120)
        return box


def swap(pad, n, name):
    for raw in (dict(eject=True), dict(disc=n), dict(eject=False), dict(reset=True)):
        pad.do(dict(raw=raw))
        pad.do(dict(frames=10))
    say("disc %d (%s) in, reset" % (n, name))


def lid(pad, log, ds):
    """A card menu's launch (Aether): the fake Satiator shows a mounted image only after a status command, and Aether
    waits on the periodic status, so each s_emulate is followed by the tray with that image's disc (s_emulate '': disc 0)."""
    by_dir = {str(Path(d).parent.resolve()).lower(): i for i, d in enumerate(ds)}
    sd = Path(ds[0]).parent.resolve()
    with open(log) as f:
        f.seek(0, 2)
        while True:
            line = f.readline()
            if not line:
                time.sleep(0.1)
                continue
            m = re.match(r"\[satiator\] emulate '(.*)'$", line.strip())
            if not m:
                continue
            n = 0 if not m.group(1) else by_dir.get(str((sd / m.group(1).lstrip("/")).parent).lower())
            if n is None:
                say("lid: %s is not in the disc list" % m.group(1))
                continue
            for raw in (dict(eject=True), dict(disc=n), dict(eject=False)):
                pad.do(dict(raw=raw))
                pad.do(dict(frames=10))
            say("lid: s_emulate '%s' -> disc %d (%s) in" % (m.group(1), n, Path(ds[n]).parent.name))


def handle(pad, w, ds):
    if w[0] in MODES:
        with pad.lock:
            pad.mode = w[0]
        return "mode %s" % w[0]
    if w[0] == "tap":
        for b in w[1:]:
            ids = [BTN[x.upper()] for x in b.split("+")]
            held = 6 if b.upper() in ("UP", "DOWN", "LEFT", "RIGHT") else 14
            pad.do(dict(frames=held, buttons=ids))
            pad.do(dict(frames=12))
        return "tapped %s" % " ".join(w[1:])
    if w[0] == "hold":
        pad.do(dict(frames=int(w[2]) if len(w) > 2 else 30, buttons=[BTN[x.upper()] for x in w[1].split("+")]))
        return "held %s" % w[1]
    if w[0] == "shot":
        label = w[1] if len(w) > 1 else "shot"
        return pad.do(dict(frames=1, shot="%s_%s.png" % (time.strftime("%H%M%S"), label))).get("shot")
    if w[0] == "status":
        return json.dumps(dict(pad.do(dict(status=True)), mode=pad.mode))
    if w[0] == "disc":
        n = int(w[1])
        swap(pad, n, Path(ds[n]).parent.name)
        return "ok"
    if w[0] == "peek":                  # peek ADDR N [ADDR N ...]: work RAM (hex) and the CPUs' state
        req = [["%s" % w[i], w[i], int(w[i + 1])] for i in range(1, len(w) - 1, 2)]
        r = pad.do(dict(raw=dict(peek=req)))
        return json.dumps(dict(mem=r.get("mem"), cpu=r.get("cpu"), registers=r.get("registers"), error=r.get("error")))
    if w[0] == "discs":
        return " ".join("%d:%s" % (i, Path(d).parent.name) for i, d in enumerate(ds))
    return "unknown: %s" % " ".join(w)


def serve(a):
    M = Path(a.dir)
    ds = json.loads((M / "discs.json").read_text())
    pad = Pad(a.busy_seat)

    def on_load(cue):
        name = Path(cue).parent.name.upper()
        idx = [i for i, d in enumerate(ds) if Path(d).parent.name.upper() == name]
        if not idx:
            say("load_core of %s: not one of %s" % (cue, ", ".join(Path(d).parent.name for d in ds)))
            return
        threading.Thread(target=swap, args=(pad, idx[0], name), daemon=True).start()
    mister = None if a.satiator or a.cd else FakeMister(M / "MiSTer_cmd", on_load, say)
    end = time.monotonic() + 60
    while time.monotonic() < end:               # dlink's control port: the Saturn is up
        try:
            socket.create_connection(("127.0.0.1", DL), timeout=1).close()
            break
        except OSError:
            time.sleep(1)
    threading.Thread(target=pad.run, daemon=True).start()
    if a.satiator and len(ds) > 1 and Path(ds[0]).parent.resolve() == Path(a.satiator).resolve():
        threading.Thread(target=lid, args=(pad, M / "current/mac/worker-stderr.log", ds), daemon=True).start()
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", CTL))
    srv.listen(4)
    say("pad server on %d" % CTL)
    try:
        while True:
            c, _ = srv.accept()
            f = c.makefile("rw")
            try:
                line = f.readline().split()
                if line:
                    r = handle(pad, line, ds)
                    say("ctl %s -> %s" % (" ".join(line), r))
                    f.write("%s\n" % r)
                    f.flush()
            except Exception as e:
                f.write("error %s\n" % e)
                f.flush()
            c.close()
    finally:
        if mister:
            mister.close()


def ctl(words):
    try:
        s = socket.create_connection(("127.0.0.1", CTL), timeout=130)
    except OSError:
        print("not running")
        return 1
    f = s.makefile("rw")
    f.write(" ".join(words) + "\n")
    f.flush()
    print(f.readline().strip())
    return 0


def stop(a):
    M = Path(a.dir)
    pids = (M / "pids").read_text().split() if (M / "pids").exists() else []
    for pid in pids:
        try:
            os.killpg(int(pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    time.sleep(3)
    for pat in ("beetle_probe.py %s" % M, "mgl-dir %s/mgl" % M, "macemu.py serve --dir %s" % M, "%s/discs.m3u" % M,
                "state-file %s/state" % M):
        subprocess.run(["pkill", "-f", pat])
    print("stopped")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("start", "serve", "ctl", "stop"))
    ap.add_argument("words", nargs="*")
    ap.add_argument("--dir", default=os.environ.get("MACEMU_DIR", "/tmp/macemu"))
    ap.add_argument("--online", default=None, help="disc folders (default: DIR/online)")
    ap.add_argument("--name", default="MACEMU")
    ap.add_argument("--helper", help="the helper to run (default helper/sbhelper.py; rig/sbdiag.py for instruments)")
    ap.add_argument("--helper-args", default="", help="more helper arguments, e.g. --session /tmp/x.json")
    ap.add_argument("--satiator", metavar="SD", help="a Satiator console with this SD folder (see above)")
    ap.add_argument("--boot", default="SBBOMB", help="--satiator, --cd: the folder the console boots first")
    ap.add_argument("--cd", action="store_true", help="a plain CD console: --boot from --online, no launcher, no Satiator")
    ap.add_argument("--kit", help="the Beetle kit (default rig/kit.py's; the fake Satiator needs one that has it)")
    ap.add_argument("--line", metavar="BPS,MS")
    ap.add_argument("--drop-on-boot", type=float, metavar="SECS")
    ap.add_argument("--fifo-hold", action="store_true", help="dlink.py --fifo-hold: the line model without the modem's DTE")
    ap.add_argument("--busy-seat", type=int, default=0, help="busy mode's pattern (rig/lsbots.busy_pad's seat)")
    ap.add_argument("--ports", default="7792,7793,20012,7927,20011", help="DL,CTL,UDP,WEB[,CALL]: the dlink control, "
                    "pad, helper UDP, page and local-call ports")
    a = ap.parse_args()
    global DL, CTL, UDP, WEB, CALL
    ports = [int(x) for x in a.ports.split(",")]
    DL, CTL, UDP, WEB = ports[:4]
    CALL = ports[4] if len(ports) > 4 else 20011
    a.dir = os.path.abspath(a.dir)
    a.online = os.path.abspath(a.online or os.path.join(a.dir, "online"))
    if a.cmd == "start":
        start(a)
    elif a.cmd == "serve":
        serve(a)
    elif a.cmd == "ctl":
        return ctl(a.words)
    else:
        stop(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
