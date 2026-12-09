#!/usr/bin/env python3
"""Headless room players for a bench: each is an sbhelper with its own name and ports and a scripted lobby screen
that shows rooms (HELLO caps 25F, game 0). When a room it is in starts a game it "puts in the disc" (a new call as
that disc's switchboard) and, for a lockstep game, plays like rig/lsbots.py (watchers send pads that are never played).

  /usr/bin/python3 rig/roombots.py DIR --names BOT3,BOT4 --port 20014 [--real-lan | --matchmaker URL --stun H:P] [--web PORT]
                                    [--room 97] [--lan 127.0.0.1:21003] [--helper PATH] [--lag-probe SPEC] [--idle]

--lan: announce only to that helper (a console on this Mac); --helper: that sbhelper.py; --lag-probe: given to each
bot's helper (the scenario's presses for its seat); --idle: the bots' pads idle in a game (the lag probe's menus).

Commands are lines in DIR/cmd (read once a second, then removed), each for one bot or for all:
  NAME|all join HOST    join the room HOST hosts       NAME|all watch HOST   join it to watch
  NAME|all leave        leave our room                 NAME|all take N / request N / detach
  NAME|all accept       accept the next invite         quit                 stop every helper and exit
Prints each bot's room and seat whenever they change, and its runs and bundle digest every 10 s in a game."""

import argparse
import hashlib
import os
import signal
import socket
import struct
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "helper", "tests"))
import test_e2e  # noqa: E402
from lsbots import bot_pad  # noqa: E402

sb = test_e2e.sb


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Screen(test_e2e.LobbySaturn):
    caps = 0x5F | sb.CAP_ROOMS

    def rooms(self):
        t, _, b = self.ask(sb.T_ROOMS_Q, b"\0")
        out, off = [], 4
        for _ in range(b[3]):
            hnd, fl, game, seats, taken, nmem, host, k = struct.unpack(">BBIBBBBB", b[off:off + 11])
            off += 11 + k
            name = b[off + 1:off + 1 + b[off]].decode()
            off += 1 + b[off]
            out.append(dict(handle=hnd, flags=fl, game=game, seats=seats, taken=taken, host=name))
        return out

    def room(self):
        t, _, b = self.ask(sb.T_ROOM_Q, b"\0")
        return b[1], b[8]               # handle, my seat

    def do(self, op, a=0, b=0):
        t, _, body = self.ask(sb.T_ROOM_DO, bytes([op, a]) + struct.pack(">I", b))
        return 0 if t == sb.T_OK else body[0]


class Bot:
    def __init__(self, a, name, port, index):
        self.name, self.index, self.dir = name, index, os.path.join(a.dir, name)
        os.makedirs(self.dir, exist_ok=True)
        pf = os.path.join(self.dir, "netlink_player.txt")
        with open(pf, "w") as f:
            f.write(name + "\n")
        env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(port), SBHELPER_PLAYER_FILE=pf,
                   SBHELPER_UDP_PORT=str(port), SBHELPER_STATE_FILE=os.path.join(self.dir, "sbhelper_state.json"),
                   PYTHONDONTWRITEBYTECODE="1", SBHELPER_WEB_PORT=str(a.web + index - 2 if a.web else 0))
        if not a.real_lan:
            env.update(SBHELPER_UDP_HOST="127.0.0.1", SBHELPER_LAN_ADDR="127.0.0.1")
        if a.lan:
            lan_host, _, lan_port = a.lan.rpartition(":")
            env.update(SBHELPER_LAN_ADDR=lan_host, SBHELPER_LAN_PORTS=lan_port)
        args = (["--matchmaker", a.matchmaker] if a.matchmaker else []) + (["--stun", a.stun] if a.stun else []) + \
            (["--room", a.room] if a.room else []) + (["--lag-probe", a.lag_probe] if a.lag_probe else [])
        self.idle = a.idle
        self.log_path = os.path.join(self.dir, "sbhelper.log")
        self.p = test_e2e.subprocess.Popen([sys.executable, a.helper or test_e2e.SUT] + args, env=env,
                                           stdout=open(self.log_path, "a"), stderr=test_e2e.subprocess.STDOUT)
        self.port = port
        self.cmds, self.lock = [], threading.Lock()
        self.state, self.runs, self.stalls, self.digest = "lobby", 0, 0, hashlib.sha1()
        self.accept = False
        self.skip = 0                   # a start this bot cannot play (a relay game): not put in again

    def log(self):
        with open(self.log_path) as f:
            return f.read()

    def command(self, words):
        with self.lock:
            self.cmds.append(words)

    def _do(self, s, words):
        op = words[0]
        if op in ("join", "watch"):
            rs = [r for r in s.rooms() if r["host"] == words[1]]
            if not rs:
                with self.lock:
                    self.cmds.insert(0, words)      # not listed yet: try again next round
                return
            say("%s: %s %s's room -> %d" % (self.name, op, words[1], s.do(sb.RO_JOIN, rs[0]["handle"], op == "watch")))
        elif op == "leave":
            say("%s: leave -> %d" % (self.name, s.do(sb.RO_LEAVE)))
        elif op in ("take", "request"):
            seat = int(words[1]) - 1
            say("%s: %s P%d -> %d" % (self.name, op, seat + 1, s.do(sb.RO_SEAT if op == "take" else sb.RO_REQUEST,
                                                                   seat, 0)))
        elif op == "detach":
            say("%s: detach -> %d" % (self.name, s.do(sb.RO_SEAT, sb.SEAT_NONE, 0)))
        elif op == "accept":
            self.accept = True

    def run(self):
        s = Screen(self, 0, b"SATURN ONLINE")
        last = None
        while True:
            rows, tr = s.state(touched=True)
            with self.lock:
                cmds, self.cmds = self.cmds, []
            for words in cmds:
                self._do(s, words)
            if self.accept:
                inv = [r for r in s.rooms() if r["flags"] & sb.RF_INVITED]
                if inv:
                    say("%s: accept %s's invite -> %d" % (self.name, inv[0]["host"], s.do(sb.RO_ANSWER, inv[0]["handle"], 1)))
                    self.accept = False
            view = s.room()
            if view != last:
                say("%s: room %d seat %s" % (self.name, view[0], "watching" if view[1] == sb.SEAT_NONE else
                                              "P%d" % (view[1] + 1)))
                last = view
            if rows is not None and tr.get("want") and tr["want"] != self.skip:
                game = tr["want"]
                s.close()
                self.play(game)
                s = Screen(self, 0, b"SATURN ONLINE")
                last = None
            time.sleep(1.0)

    def play(self, game):
        """Our room started game: its switchboard says HELLO, takes START and plays until the session ends."""
        self.state = "loading %08X" % game
        s = test_e2e.LobbySaturn(self, game, b"SATURN BOMBERMAN")
        say("%s: put in %08X; pending start %r" % (self.name, game, s.pending()))
        end = time.monotonic() + 120
        start = None
        while time.monotonic() < end and start is None:
            rows, tr = s.state()
            if rows is None and "start" in tr:
                start = tr["start"]
            time.sleep(0.3)
        if start is None:
            say("%s: no START for %08X" % (self.name, game))
            s.close()
            return
        idx, g, master, seed = struct.unpack(">BIBI", start[:10])
        if master != sb.LS_MASTER:
            say("%s: a relay START: a bot cannot play that" % self.name)
            self.skip = game
            s.close()
            return
        assert s.ask(sb.T_GO, bytes([idx]) + start[1:5])[0] == sb.T_GO_ACK
        seats, width = seed >> 8 & 0xFF, seed & 0xFF
        self.state = "playing %08X (%d seats)" % (game, seats)
        say("%s: %s" % (self.name, self.state))
        down = sb.LsDownParser(seats, width)
        s.s.settimeout(0.02)
        have = []
        while True:
            r = self.runs
            pad = 0 if self.idle else bot_pad(self.index, r)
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
            self.digest.update(have.pop(0))
            self.stalls += waited
            self.runs += 1
            if self.runs % sb.LS_DIGEST_EVERY == 0:
                say("%s: bundles 0-%d digest %s" % (self.name, self.runs - 1, self.digest.hexdigest()[:16]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--names", required=True)
    ap.add_argument("--port", type=int, default=20014)
    ap.add_argument("--matchmaker")
    ap.add_argument("--stun")
    ap.add_argument("--real-lan", action="store_true")
    ap.add_argument("--web", type=int, metavar="PORT", help="a companion page for each bot, from PORT up (notes, joins)")
    ap.add_argument("--room", help="the helpers' matchmaker room (sbhelper.py --room)")
    ap.add_argument("--lan", metavar="HOST:PORT", help="LAN announces go only there")
    ap.add_argument("--helper", help="the sbhelper.py to run (default this checkout's)")
    ap.add_argument("--lag-probe", metavar="SPEC")
    ap.add_argument("--idle", action="store_true")
    a = ap.parse_args()
    if not a.real_lan and not a.lan and not (a.matchmaker and a.stun):
        ap.error("off the real LAN the helpers need --matchmaker and --stun (rig/fakemm.py); or give --real-lan")
    os.makedirs(a.dir, exist_ok=True)
    bots = [Bot(a, n.strip().upper(), a.port + i, i + 2) for i, n in enumerate(a.names.split(","))]
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    cmd = os.path.join(a.dir, "cmd")
    try:
        for b in bots:
            threading.Thread(target=b.run, daemon=True).start()
        n = 0
        while True:
            time.sleep(1.0)
            n += 1
            if os.path.exists(cmd):
                with open(cmd) as f:
                    lines = [l.split() for l in f if l.strip()]
                os.remove(cmd)
                for w in lines:
                    if w == ["quit"]:
                        return
                    for b in bots:
                        if w[0] in (b.name, "all"):
                            b.command(w[1:])
            if n % 10 == 0:
                say(" | ".join("%s %s run %d stalls %d" % (b.name, b.state, b.runs, b.stalls) for b in bots))
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        for b in bots:
            if b.p.poll() is None:
                b.p.terminate()
        for b in bots:
            try:
                b.p.wait(5)
            except test_e2e.subprocess.TimeoutExpired:
                b.p.kill()


if __name__ == "__main__":
    main()
