#!/usr/bin/env python3
"""The pad server of an emulated console (emu/sbemu.py, rig/macemu.py): steps dlink.py's console at a Saturn's pace
with a pad mode held, and answers one-line commands on 127.0.0.1:<ctl>:

  idle | select | walk | play | busy        pad modes
  tap A [DOWN ...]                          short presses: A B C X Y Z L R START UP DOWN LEFT RIGHT
  hold A+C 60                               hold buttons N frames
  shot [LABEL]                              a screenshot; answers its path
  status | disc N | discs | peek ADDR N [ADDR N ...]
  quit                                      (sbemu only) stop the console
"""

import json
import os
import re
import socket
import threading
import time
from pathlib import Path

FPS = 59.94
BTN = dict(A=0, X=1, START=3, UP=4, DOWN=5, LEFT=6, RIGHT=7, B=8, Y=9, Z=10, C=11, L=12, R=13)
DIRS = (BTN["RIGHT"], BTN["DOWN"], BTN["LEFT"], BTN["UP"])
MODES = ("idle", "select", "walk", "play", "busy")
PAD_BITS = ((0x80, "RIGHT"), (0x20, "DOWN"), (0x40, "LEFT"), (0x10, "UP"), (0x02, "C"))

_busy = {}


def busy_pad(seat, run):
    """A busy Bomberman player: a new direction (or none) every 4-16 runs and C tapped for 3 runs about once a second,
    ~8 pad changes a second (a real player's in a real battle: ~2, session 00089677 P1)."""
    seg, t = _busy.get(seat, (0, 0)) if _busy.get(seat, (0, 0))[1] <= run else (0, 0)
    while True:
        h = (seat * 2654435761 + seg * 40503) & 0xFFFFFFFF
        n = 4 + (h >> 7) % 13
        if run < t + n:
            break
        t += n
        seg += 1
    _busy[seat] = (seg, t)
    b = (0, 0x80, 0x20, 0x40, 0x10)[(h >> 3) % 5]
    if (run + 7 * seat) % 60 < 3:
        b |= 0x02
    return b


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Pad:
    def __init__(self, dl_port, seat=0):
        self.dl = dl_port
        self.mode, self.lock, self.jobs = "idle", threading.Lock(), []
        self.seat = seat
        self.f = None

    def ask(self, req):
        if self.f is None:
            s = socket.create_connection(("127.0.0.1", self.dl))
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
        if not done.wait(120 + int(req.get("frames", 0)) / FPS):
            box.setdefault("error", "the console did not answer")
        return box

    def must(self, req):
        """do(), raising the console's error (dlink gone, no answer) instead of returning it."""
        box = self.do(req)
        if box.get("error"):
            raise RuntimeError(box["error"])
        return box


def swap(pad, n, name):
    for raw in (dict(eject=True), dict(disc=n), dict(eject=False), dict(reset=True)):
        pad.must(dict(raw=raw))
        pad.must(dict(frames=10))
    say("disc %d (%s) in, reset" % (n, name))


def lid(pad, log, ds, sd):
    """A card menu's launch (Aether): the fake Satiator shows a mounted image only after a status command, and Aether
    waits on the periodic status, so each s_emulate is followed by the tray with that image's disc
    (s_emulate '': disc 0)."""
    by_dir = {str(Path(d).parent.resolve()).lower(): i for i, d in enumerate(ds)}
    sd = Path(sd).resolve()
    while not Path(log).exists():
        time.sleep(0.5)
    with open(log, errors="replace") as f:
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
            # s_emulate(''): back to the menu (a disc's exit, satret.c: then SYSRES, and a real Satiator boots its
            # menu). The SYSRES has run with the tray still open (the BIOS CD player): reset with the menu disc in.
            back = () if m.group(1) else (dict(reset=True),)
            for raw in (dict(eject=True), dict(disc=n), dict(eject=False)) + back:
                pad.do(dict(raw=raw))
                pad.do(dict(frames=10))
            say("lid: s_emulate '%s' -> disc %d (%s) in%s" % (m.group(1), n, disc_name(ds[n]), ", reset" if back else ""))


def disc_name(cue):
    """A disc's folder name; "menu" for the card's autoboot (sbemu writes its cue into its own data folder)."""
    p = Path(cue)
    return "menu" if p.stem.lower() == "autoboot" else p.parent.name


def handle(pad, w, ds):
    if w[0] in MODES:
        with pad.lock:
            pad.mode = w[0]
        return "mode %s" % w[0]
    if w[0] == "tap":
        for b in w[1:]:
            ids = [BTN[x.upper()] for x in b.split("+")]
            held = 6 if b.upper() in ("UP", "DOWN", "LEFT", "RIGHT") else 14
            pad.must(dict(frames=held, buttons=ids))
            pad.must(dict(frames=12))
        return "tapped %s" % " ".join(w[1:])
    if w[0] == "hold":
        pad.must(dict(frames=int(w[2]) if len(w) > 2 else 30, buttons=[BTN[x.upper()] for x in w[1].split("+")]))
        return "held %s" % w[1]
    if w[0] == "shot":
        label = w[1] if len(w) > 1 else "shot"
        return pad.must(dict(frames=1, shot="%s_%s.png" % (time.strftime("%H%M%S"), label))).get("shot")
    if w[0] == "status":
        return json.dumps(dict(pad.must(dict(status=True)), mode=pad.mode))
    if w[0] == "disc":
        n = int(w[1])
        swap(pad, n, disc_name(ds[n]))
        return "ok"
    if w[0] == "peek":                  # peek ADDR N [ADDR N ...]: work RAM (hex) and the CPUs' state
        req = [["%s" % w[i], w[i], int(w[i + 1])] for i in range(1, len(w) - 1, 2)]
        r = pad.do(dict(raw=dict(peek=req)))
        return json.dumps(dict(mem=r.get("mem"), cpu=r.get("cpu"), registers=r.get("registers"), error=r.get("error")))
    if w[0] == "discs":
        return " ".join("%d:%s" % (i, disc_name(d)) for i, d in enumerate(ds))
    return "unknown: %s" % " ".join(w)


def wait_port(port, secs, alive=lambda: True):
    """True once 127.0.0.1:port accepts, False after secs or when alive() turns false."""
    end = time.monotonic() + secs
    while time.monotonic() < end and alive():
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return True
        except OSError:
            time.sleep(0.5)
    return False


def listen(port):
    srv = socket.socket()
    if os.name == "posix":              # on Windows SO_REUSEADDR lets a second process share the port
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(4)
    return srv


def serve_ctl(srv, pad, ds, stop=None, quit_ok=False):
    """Answer commands until `stop` is set (or, with quit_ok, a client sends quit). Commands run one at a time, each
    client on its own thread, so quit is answered while a long one runs."""
    stop = stop or threading.Event()
    one = threading.Lock()
    srv.settimeout(0.5)
    while not stop.is_set():
        try:
            c, _ = srv.accept()
        except socket.timeout:
            continue
        threading.Thread(target=answer, args=(c, pad, ds, stop, quit_ok, one), daemon=True).start()


def answer(c, pad, ds, stop, quit_ok, one):
    c.settimeout(None)
    f = c.makefile("rw")
    try:
        line = f.readline().split()
        if line and quit_ok and line[0] == "quit":
            r = "stopping"
            stop.set()
        elif line:
            with one:
                r = handle(pad, line, ds)
        if line:
            say("ctl %s -> %s" % (" ".join(line), r))
            f.write("%s\n" % r)
            f.flush()
    except Exception as e:
        try:
            f.write("error %s\n" % e)
            f.flush()
        except OSError:
            pass
    c.close()


BUSY = "busy: no answer in time"


def ctl(port, words, timeout=None):
    """The pad server's answer to one command: None when nothing listens on the port, BUSY when it does not answer in
    `timeout` seconds (default 130, plus a hold's frames)."""
    if timeout is None:
        n = words[2] if words[:1] == ["hold"] and len(words) > 2 else ""
        timeout = 130 + (int(n) / FPS if n.isdigit() else 0)
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
    except OSError:
        return None
    with s:
        s.settimeout(timeout)
        f = s.makefile("rw")
        try:
            f.write(" ".join(words) + "\n")
            f.flush()
            return f.readline().strip()
        except OSError:
            return BUSY
