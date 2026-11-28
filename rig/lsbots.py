#!/usr/bin/env python3
"""Headless seats for a lockstep bench: each is an sbhelper with its own name and ports and a scripted Saturn that
sits in the switchboard on GAME, takes the session's START, then plays like the patched game: one up packet per run,
wait for that run's bundle (repeating the packet as a stall request), with a scripted pad.

  /usr/bin/python3 rig/lsbots.py DIR --session FILE --names BOT2,BOT3 --port 20012 [--matchmaker URL --stun H:P]
                                 [--real-lan] [--control 7790]

Ports are consecutive from --port (TCP and UDP alike). Logs per bot in DIR/<name>/; this process prints each bot's
runs, stalls and bundle digest every 10 s. Ctrl-C (or SIGTERM) stops the helpers.

A session with "pad": 2 (Guardian Heroes) plays 16-bit pads: idle until told otherwise on the control port, one line
per command on 127.0.0.1:<control>: "tap BUTTON [RUNS]" (every bot holds it for RUNS runs, default 6), "at RUN BUTTON
[RUNS]" (from run RUN on), "auto on" / "auto off" (walk and attack). Each bot applies a command at its own next run; every console sees that pad at the
same frame, as with any pad."""

import argparse
import collections
import hashlib
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "helper", "tests"))
import test_e2e  # noqa: E402

sb = test_e2e.sb
DIRS = (0x80, 0x20, 0x40, 0x10)         # right, down, left, up
GH_BITS = {"right": 0x8000, "left": 0x4000, "down": 0x2000, "up": 0x1000, "start": 0x0800, "a": 0x0400, "c": 0x0200,
           "b": 0x0100, "r": 0x0080, "x": 0x0040, "y": 0x0020, "z": 0x0010, "l": 0x0008}


def bot_pad(seat, run):
    """Walk one way for 64 runs, turn, and drop a bomb (C) for 4 runs in every 128."""
    b = DIRS[((run >> 6) + seat) & 3]
    if ((run + seat * 16) & 127) < 4:
        b |= 0x02
    return b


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


def tank_pad(seat, run, up=False):
    """Death Tank (2 bytes, R L D U St A C B | R X Y Z L 0 0 0): A to join, Start every 5 s (name done, results, the
    shop), then aim with the D-pad, drive with the shoulders and fire A; never Start with B and C (a self-destruct).
    up: fire only, never aim, so the round's straight-up start brings the shells back down on the tank."""
    k = (run + 23 * seat) % 300
    if k < 3:
        return 0x0800
    if 40 <= k < 43:
        return 0x0400
    if up:
        return 0x0400 if (run + seat) % 36 < 2 else 0
    d = (0x1000, 0x2000, 0, 0x8000, 0x4000, 0)[((run + 37 * seat) // 30) % 6]
    return d | (0x0400 if (run + seat) % 50 < 2 else 0) | (0x0008 if ((run + seat * 31) // 70) & 1 else 0x0080)


def heat_pad(seat, run):
    """Winter Heat (2 bytes, R L D U St A C B | R X Y Z L and A C B's first field): for the first minute START twice
    2 s apart (joining character select; a second START undoes a pause it made in an event) and A every 10 s, then mash
    A at a seat's own pace, still for 1 s in every 10 (a start waits for no buttons), B now and then (jump, tuck)."""
    k = (run + 23 * seat) % 600
    if run < 3600:
        return 0x0800 if k < 3 or 120 <= k < 123 else 0x0400 if 40 <= k < 43 else 0
    if k < 60:
        return 0
    return (0x0400 if (run // (1 + seat % 2)) % 2 else 0) | (0x0100 if k % 97 < 2 else 0)


def gh_auto(seat, run):
    """Guardian Heroes: walk a square, 32 runs a side, with A, B or C for 3 runs in every 32."""
    d = (GH_BITS["right"], GH_BITS["down"], GH_BITS["left"], GH_BITS["up"])[((run >> 5) + seat) & 3]
    if ((run + seat * 11) & 31) < 3:
        d |= (GH_BITS["a"], GH_BITS["b"], GH_BITS["c"])[((run >> 5) + seat) % 3]
    return d


class Script:
    """The 16-bit bots' commands (control port), applied by each bot at its own run."""

    def __init__(self):
        self.lock = threading.Lock()
        self.auto = False
        self.taps = []                  # (bits, runs, serial)
        self.at = []                    # (run, bits, runs): the same runs on every bot
        self.serial = 0

    def command(self, line):
        w = line.split()
        with self.lock:
            if w[:1] == ["tap"] and len(w) >= 2 and all(b in GH_BITS for b in w[1].split("+")):
                bits = 0
                for b in w[1].split("+"):
                    bits |= GH_BITS[b]
                self.serial += 1
                self.taps.append((bits, int(w[2]) if len(w) > 2 else 6, self.serial))
                return "ok"
            if w[:1] == ["at"] and len(w) >= 3 and all(b in GH_BITS for b in w[2].split("+")):
                bits = 0
                for b in w[2].split("+"):
                    bits |= GH_BITS[b]
                self.serial += 1
                self.at.append((int(w[1]), bits, int(w[3]) if len(w) > 3 else 6))
                return "ok"
            if w[:1] == ["auto"] and len(w) == 2:
                self.auto = w[1] == "on"
                return "ok"
        return "? " + line

    def pad(self, bot, seat, run):
        with self.lock:
            for bits, runs, serial in self.taps:
                if serial not in bot.taps_seen:
                    bot.taps_seen[serial] = run
            held = 0
            for at, bits, runs in self.at:
                if at <= run < at + runs:
                    held |= bits
            for bits, runs, serial in self.taps:
                if bot.taps_seen[serial] <= run < bot.taps_seen[serial] + runs:
                    held |= bits
            return held | (gh_auto(seat, run) if self.auto else 0)


def control(port, script):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(4)
    while True:
        c, _ = srv.accept()
        f = c.makefile("rw")
        for line in f:
            f.write(script.command(line.strip()) + "\n")
            f.flush()
        c.close()


class Bot:
    def __init__(self, a, name, port):
        self.name, self.dir = name, os.path.join(a.dir, name)
        os.makedirs(self.dir, exist_ok=True)
        pf = os.path.join(self.dir, "netlink_player.txt")
        with open(pf, "w") as f:
            f.write(name + "\n")
        env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(port), SBHELPER_PLAYER_FILE=pf,
                   SBHELPER_UDP_PORT=str(port), SBHELPER_STATE_FILE=os.path.join(self.dir, "sbhelper_state.json"),
                   PYTHONDONTWRITEBYTECODE="1", SBHELPER_WEB_PORT="0")
        if not a.real_lan:
            env.update(SBHELPER_UDP_HOST="127.0.0.1", SBHELPER_LAN_ADDR="127.0.0.1")
        args = ["--session", a.session] + (["--matchmaker", a.matchmaker] if a.matchmaker else []) + \
            (["--stun", a.stun] if a.stun else [])
        self.log_path = os.path.join(self.dir, "sbhelper.log")
        self.p = subprocess.Popen([sys.executable, test_e2e.SUT] + args, env=env, stdout=open(self.log_path, "a"),
                                  stderr=subprocess.STDOUT)
        self.port = port
        self.seat = None
        self.runs = self.stalls = 0
        self.digest = hashlib.sha1()
        self.state = "starting"
        self.taps_seen = {}
        self.slow = a.slow / 1000.0

    def log(self):
        with open(self.log_path) as f:
            return f.read()

    def play(self, game, title):
        s = test_e2e.LobbySaturn(self, game, title)
        assert s.my_game(game, title) == sb.T_OK
        self.state = "in the switchboard"
        while True:
            rows, tr = s.state()
            if rows is None and "start" in tr:
                b = tr["start"]
                idx, g, master, seed = struct.unpack(">BIBI", b[:10])
                if master == sb.LS_MASTER and seed >> 16 == sb.LS_MAGIC:
                    assert s.ask(sb.T_GO, bytes([idx]) + b[1:5])[0] == sb.T_GO_ACK
                    break
            time.sleep(0.3)
        seats, width = seed >> 8 & 0xFF, seed & 0xFF
        sess = json.load(open(self.session_path))
        self.seat = [x.upper() for x in sess["seats"]].index(self.name)
        self.state = "playing seat %d of %d" % (self.seat + 1, seats)
        down = sb.LsDownParser(seats, width)
        s.s.settimeout(0.02)
        have = collections.deque()
        while True:
            r = self.runs
            pad = self.script.pad(self, self.seat, r) if width == 2 else bot_pad(self.seat, r)
            s.s.sendall(sb.ls_up(r, pad, 0, width))
            next_ask, waited = time.monotonic() + 0.033, False
            while not have:
                try:
                    data = s.s.recv(4096)
                    if not data:
                        self.state = "the helper hung up"
                        return
                    have.extend(row for _, row in down.feed(data))
                except socket.timeout:
                    pass
                if not have:
                    waited = True
                    if time.monotonic() >= next_ask:
                        next_ask = time.monotonic() + 0.033
                        s.s.sendall(sb.ls_up(r, pad, sb.LS_STALL, width))
            if self.slow:
                time.sleep(self.slow)
            self.digest.update(have.popleft())
            self.stalls += waited
            self.runs += 1
            if self.runs % sb.LS_DIGEST_EVERY == 0:
                print(time.strftime("%H:%M:%S"), "%s: bundles 0-%d digest %s" % (
                    self.name, self.runs - 1, self.digest.hexdigest()[:16]), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--session", required=True)
    ap.add_argument("--names", required=True)
    ap.add_argument("--port", type=int, default=20012)
    ap.add_argument("--title", default="SATURN BOMBERMAN")
    ap.add_argument("--matchmaker")
    ap.add_argument("--stun")
    ap.add_argument("--real-lan", action="store_true")
    ap.add_argument("--control", type=int, default=7790, help="command port for 16-bit bots (pad 2 sessions)")
    ap.add_argument("--slow", type=float, default=0, help="ms each bot sleeps per run: a slow seat that stalls the rest")
    a = ap.parse_args()
    if not a.real_lan and not (a.matchmaker and a.stun):
        ap.error("off the real LAN the helpers need --matchmaker and --stun (rig/fakemm.py); or give --real-lan")
    a.session = os.path.abspath(a.session)
    game = int(json.load(open(a.session))["game"], 16)
    bots = []
    script = Script()
    threading.Thread(target=control, args=(a.control, script), daemon=True).start()
    for i, name in enumerate(n.strip().upper() for n in a.names.split(",")):
        b = Bot(a, name, a.port + i)
        b.session_path = a.session
        b.script = script
        bots.append(b)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        for b in bots:
            threading.Thread(target=b.play, args=(game, a.title.encode()), daemon=True).start()
        while True:
            time.sleep(10)
            print(time.strftime("%H:%M:%S"), " | ".join("%s %s run %d stalls %d" % (b.name, b.state, b.runs, b.stalls)
                                                       for b in bots), flush=True)
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        for b in bots:
            if b.p.poll() is None:
                b.p.terminate()
        for b in bots:
            try:
                b.p.wait(5)
            except subprocess.TimeoutExpired:
                b.p.kill()


if __name__ == "__main__":
    main()
