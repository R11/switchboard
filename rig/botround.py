#!/usr/bin/env python3
"""Seven headless players for a round of Saturn Bomberman hosted by a real console: each is an sbhelper with its own
name and ports and a scripted lobby disc (rig/roombots.py), on the real LAN and saturn.dreampipe.net room -1. They join
the first public Bomberman room hosted by HOST, go into the game when it starts and play its lockstep session with a
pad that follows the current mode.

  /usr/bin/python3 rig/botround.py start [--dir /tmp/botround] [--host R11] [--names BOT2,...] [--port 20013]
  /usr/bin/python3 rig/botround.py ctl [BOT3] idle|select|walk|play|status|stop|lobby|join [HOST]|leave|auto on|off
  /usr/bin/python3 rig/botround.py stop
  /usr/bin/python3 rig/botround.py selftest       a Mac-only round: fakemm, a host stand-in, the bots, every mode

Modes: idle (all pads released), select (C, the confirm button, three times a second apart, then nothing), play
(walk and drop bombs: rig/lsbots.bot_pad), walk (the same walking, never C). A bot's name before the
mode sets just that bot; a bare mode sets every bot. lobby: bots in a game hang up and go back to the lobby screen; they also do
that by themselves after LOST_S without a bundle. The process stops itself after --hours (default 2)."""

import argparse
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
sys.path.insert(0, HERE)
import test_e2e  # noqa: E402
from lsbots import bot_pad  # noqa: E402

sb = test_e2e.sb
BOMBERMAN = 0xBEA659FF
CTL_PORT = 7791
LOST_S = 120
PAD_C = 0x02
MODES = ("idle", "select", "play", "walk")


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
            out.append(dict(handle=hnd, flags=fl, game=game, seats=seats, taken=taken, members=nmem, host=name))
        return out

    def room(self):
        t, _, b = self.ask(sb.T_ROOM_Q, b"\0")
        return b[1], b[8]               # handle (0: none), my seat

    def do(self, op, a=0, b=0):
        t, _, body = self.ask(sb.T_ROOM_DO, bytes([op, a]) + struct.pack(">I", b))
        return 0 if t == sb.T_OK else body[0]


class Round:
    """What every bot reads: the mode, which room to join, the stop flag."""

    def __init__(self, a, names):
        self.lock = threading.Lock()
        self.mode = "idle"
        self.host, self.auto, self.game = a.host, True, a.game
        self.names = set(names)
        self.stopping = threading.Event()


class Bot:
    def __init__(self, a, rnd, name, port, host_standin=False):
        self.name, self.rnd, self.dir = name, rnd, os.path.join(a.dir, name)
        os.makedirs(self.dir, exist_ok=True)
        pf = os.path.join(self.dir, "netlink_player.txt")
        with open(pf, "w") as f:
            f.write(name + "\n")
        env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(port), SBHELPER_PLAYER_FILE=pf,
                   SBHELPER_UDP_PORT=str(port), SBHELPER_STATE_FILE=os.path.join(self.dir, "sbhelper_state.json"),
                   PYTHONDONTWRITEBYTECODE="1", SBHELPER_WEB_PORT="0")
        if a.matchmaker:
            env.update(SBHELPER_UDP_HOST="127.0.0.1", SBHELPER_LAN_ADDR="127.0.0.1")
        args = (["--matchmaker", a.matchmaker, "--stun", a.stun] if a.matchmaker else []) + \
            (["--games", a.games] if host_standin and a.games else [])
        self.log_path = os.path.join(self.dir, "sbhelper.log")
        self.p = subprocess.Popen([sys.executable, test_e2e.SUT] + args, env=env, stdout=open(self.log_path, "a"),
                                  stderr=subprocess.STDOUT)
        self.port, self.host_standin, self.want_players = port, host_standin, a.players
        self.cmds = []
        self.state, self.room_host, self.handle, self.seat = "lobby", None, 0, None
        self.runs = self.stalls = self.sessions = 0
        self.last_bundle = None
        self.go_lobby = False
        self.mode, self.mode_ser = "idle", 0
        self.started = False
        self.played = None              # (room, game) of our last session: not gone into again

    def log(self):
        with open(self.log_path) as f:
            return f.read()

    def set_mode(self, mode):
        self.mode, self.mode_ser = mode, self.mode_ser + 1

    def command(self, words):
        self.cmds.append(words)

    def status(self):
        age = None if self.last_bundle is None else round(time.monotonic() - self.last_bundle, 1)
        return dict(name=self.name, mode=self.mode, state=self.state, room=self.room_host, handle=self.handle,
                    seat=None if self.seat is None else self.seat + 1, frame=self.runs, stalls=self.stalls,
                    last_bundle_s=age, sessions=self.sessions, helper_alive=self.p.poll() is None)

    def run(self):
        try:
            while not self.rnd.stopping.is_set():
                game = self.lobby()
                if game is None:
                    return
                self.play(game)
        except Exception as e:      # a bot that dies says so in status rather than vanishing
            self.state = "error: %r" % (e,)
            say("%s: %s" % (self.name, self.state))

    def lobby(self):
        """The lobby disc: rooms, our seat, until our room starts a game (its id) or we stop (None)."""
        s = Screen(self, 0, b"SATURN ONLINE")
        self.state, last = "lobby", None
        try:
            while not self.rnd.stopping.is_set():
                rows, tr = s.state(touched=True)
                cmds, self.cmds = self.cmds, []
                rooms = s.rooms()
                handle, seat = s.room()
                for w in cmds:
                    if w[0] == "join":
                        rs = [r for r in rooms if r["host"] == w[1]]
                        if rs:
                            say("%s: join %s -> %d" % (self.name, w[1], s.do(sb.RO_JOIN, rs[0]["handle"], 0)))
                        else:
                            self.cmds.append(w)
                    elif w[0] == "leave":
                        say("%s: leave -> %d" % (self.name, s.do(sb.RO_LEAVE)))
                if self.host_standin:
                    self.host_room(s, handle, rooms)
                elif not handle and self.rnd.auto:
                    for r in rooms:
                        if (r["game"] == self.rnd.game and not r["flags"] & (sb.RF_PRIVATE | sb.RF_PLAYING) and
                                r["taken"] < r["seats"] and r["host"] not in self.rnd.names and
                                self.rnd.host in ("any", r["host"])):
                            say("%s: join %s's room -> %d" % (self.name, r["host"],
                                                             s.do(sb.RO_JOIN, r["handle"], 0)))
                            break
                self.handle = handle
                self.seat = None if not handle or seat == sb.SEAT_NONE else seat
                mine = [r for r in rooms if r["handle"] == handle] if handle else []
                self.room_host = mine[0]["host"] if mine else None
                self.state = "lobby" if not handle else "in %s's room" % self.room_host
                view = (handle, seat)
                if view != last:
                    say("%s: room %d (%s) seat %s" % (self.name, handle, self.room_host,
                                                      "-" if self.seat is None else "P%d" % (self.seat + 1)))
                    last = view
                if self.played and self.played[0] != handle:
                    self.played = None
                if rows is not None and tr.get("want") and handle and self.played != (handle, tr["want"]):
                    self.played = (handle, tr["want"])
                    return tr["want"]
                time.sleep(1.0)
        finally:
            s.close()
        return None

    def host_room(self, s, handle, rooms):
        """The selftest's stand-in for the user: a public Bomberman room, started once every bot is seated."""
        if not handle:
            say("%s: create -> %d, game -> %d" % (self.name, s.do(sb.RO_CREATE, 0),
                                                  s.do(sb.RO_GAME, 0, self.rnd.game)))
            return
        mine = [r for r in rooms if r["handle"] == handle]
        if mine and mine[0]["taken"] >= self.want_players and not self.started:
            self.started = True
            say("%s: start -> %d" % (self.name, s.do(sb.RO_START)))

    def play(self, game):
        """Our room started game: its switchboard says HELLO, takes START and plays until told otherwise."""
        self.state = "loading %08X" % game
        s = test_e2e.LobbySaturn(self, game, b"SATURN BOMBERMAN")
        try:
            end, start = time.monotonic() + 120, None
            while time.monotonic() < end and start is None and not self.rnd.stopping.is_set():
                rows, tr = s.state()
                if rows is None and "start" in tr:
                    start = tr["start"]
                time.sleep(0.3)
            if start is None:
                say("%s: no START for %08X" % (self.name, game))
                return
            idx, g, master, seed = struct.unpack(">BIBI", start[:10])
            if master != sb.LS_MASTER:
                say("%s: a relay START: a bot cannot play that" % self.name)
                return
            assert s.ask(sb.T_GO, bytes([idx]) + start[1:5])[0] == sb.T_GO_ACK
            self.session(s, seed >> 8 & 0xFF, seed & 0xFF)
        finally:
            s.close()
            self.go_lobby = False

    def pad(self, r):
        rnd = self.rnd
        mode, ser = self.mode, self.mode_ser
        if self.mode_serial != ser:
            self.mode_serial, self.mode_from = ser, r
            self.modes.write("%d %s\n" % (r, mode))
            self.modes.flush()
        if mode in ("play", "walk") and not self.host_standin:
            p = bot_pad(self.seat or 0, r)
            return p & ~PAD_C if mode == "walk" else p
        if mode == "select" and not self.host_standin:
            t = r - self.mode_from - 6 * (self.seat or 0)
            return PAD_C if 0 <= t < 180 and t % 60 < 6 else 0
        return 0

    def session(self, s, seats, width):
        self.sessions += 1
        self.runs = self.stalls = 0
        self.mode_serial = -1
        self.state = "playing seat %s of %d" % ("?" if self.seat is None else self.seat + 1, seats)
        say("%s: %s" % (self.name, self.state))
        pads = open(os.path.join(self.dir, "pads.bin"), "wb")
        rows = open(os.path.join(self.dir, "bundles.bin"), "wb")
        self.modes = open(os.path.join(self.dir, "modes.txt"), "w")
        down = sb.LsDownParser(seats, width)
        s.s.settimeout(0.02)
        have = []
        self.last_bundle = t0 = time.monotonic()
        try:
            while not self.rnd.stopping.is_set():
                r = self.runs
                if self.host_standin:   # a console's pace: 60 runs a second
                    time.sleep(max(0.0, t0 + r / 60.0 - time.monotonic()))
                pad = self.pad(r)
                pads.write(pad.to_bytes(width, "big"))
                s.s.sendall(sb.ls_up(r, pad, 0, width))
                next_ask, waited = time.monotonic() + 0.033, False
                while not have:
                    if self.go_lobby or self.rnd.stopping.is_set() or time.monotonic() - self.last_bundle > LOST_S:
                        self.state = "back in the lobby (%s)" % ("told" if self.go_lobby or self.rnd.stopping.is_set()
                                                                 else "no bundle for %d s" % LOST_S)
                        say("%s: %s after frame %d" % (self.name, self.state, self.runs))
                        return
                    try:
                        data = s.s.recv(4096)
                        if not data:
                            self.state = "the helper hung up"
                            say("%s: %s at frame %d" % (self.name, self.state, self.runs))
                            return
                        have.extend(row for _, row in down.feed(data))
                    except socket.timeout:
                        pass
                    if not have:
                        waited = True
                        if time.monotonic() >= next_ask:
                            next_ask = time.monotonic() + 0.033
                            s.s.sendall(sb.ls_up(r, pad, sb.LS_STALL, width))
                rows.write(have.pop(0))
                self.last_bundle = time.monotonic()
                self.stalls += waited
                self.runs += 1
        finally:
            for f in (pads, rows, self.modes):
                f.close()


def control(rnd, bots, port):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(4)
    t0 = time.time()
    while True:
        c, _ = srv.accept()
        f = c.makefile("rw")
        w = (f.readline() or "").split()
        reply = {"ok": True}
        if w and w[0] in MODES:
            with rnd.lock:
                rnd.mode = w[0]
                for b in bots:
                    b.set_mode(w[0])
            say("mode %s" % w[0])
        elif len(w) == 2 and w[1] in MODES and any(b.name == w[0].upper() for b in bots):
            with rnd.lock:
                for b in bots:
                    if b.name == w[0].upper():
                        b.set_mode(w[1])
            say("%s mode %s" % (w[0].upper(), w[1]))
        elif w[:1] == ["status"]:
            reply = dict(mode=rnd.mode, host=rnd.host, auto=rnd.auto, up_s=int(time.time() - t0),
                         stops_in_s=int(rnd.deadline - time.monotonic()), bots=[b.status() for b in bots])
        elif w[:1] == ["join"]:
            for b in bots:
                b.command(["join", w[1] if len(w) > 1 else rnd.host])
        elif w[:1] == ["leave"]:
            for b in bots:
                b.command(["leave"])
        elif w[:1] == ["lobby"]:
            for b in bots:
                b.go_lobby = True
        elif w[:1] == ["auto"] and len(w) == 2 and w[1] in ("on", "off"):
            rnd.auto = w[1] == "on"
        elif w[:1] == ["stop"]:
            rnd.stopping.set()
        else:
            reply = {"ok": False, "error": "? %s" % " ".join(w)}
        f.write(json.dumps(reply) + "\n")
        f.flush()
        c.close()


def run(a):
    os.makedirs(a.dir, exist_ok=True)
    names = [n.strip().upper() for n in a.names.split(",")]
    rnd = Round(a, names)
    rnd.deadline = time.monotonic() + a.hours * 3600
    bots = [Bot(a, rnd, n, a.port + i) for i, n in enumerate(names)]
    if a.host_standin:
        bots.insert(0, Bot(a, rnd, a.host_standin, a.port - 1, host_standin=True))
    signal.signal(signal.SIGTERM, lambda *_: rnd.stopping.set())
    signal.signal(signal.SIGINT, lambda *_: rnd.stopping.set())
    threading.Thread(target=control, args=(rnd, bots, a.ctl_port), daemon=True).start()
    threads = [threading.Thread(target=b.run, daemon=True) for b in bots]
    for t in threads:
        t.start()
    say("%d bots on ports %d-%d, ctl 127.0.0.1:%d, %s, host %s, stops in %g h" % (
        len(names), a.port, a.port + len(names) - 1, a.ctl_port, a.matchmaker or "saturn.dreampipe.net room -1",
        a.host, a.hours))
    n = 0
    while not rnd.stopping.wait(1.0):
        n += 1
        if time.monotonic() > rnd.deadline:
            say("the %g h limit: stopping" % a.hours)
            rnd.stopping.set()
        if n % 30 == 0:
            say("mode %s | " % rnd.mode + " | ".join("%s %s f%d st%d" % (b.name, b.state, b.runs, b.stalls)
                                                    for b in bots))
    say("stopping")
    for t in threads:
        t.join(5)
    for b in bots:
        if b.p.poll() is None:
            b.p.terminate()
    for b in bots:
        try:
            b.p.wait(8)
        except subprocess.TimeoutExpired:
            b.p.kill()
    say("stopped")


def ctl(port, line):
    try:
        c = socket.create_connection(("127.0.0.1", port), timeout=5)
    except OSError:
        return None
    f = c.makefile("rw")
    f.write(line + "\n")
    f.flush()
    out = json.loads(f.readline())
    c.close()
    return out


def show(st):
    if not st or "bots" not in st:
        return json.dumps(st)
    lines = ["mode %s, host %s, auto-join %s, up %d s, stops in %d s" % (
        st["mode"], st["host"], "on" if st["auto"] else "off", st["up_s"], st["stops_in_s"])]
    for b in st["bots"]:
        lines.append("  %-6s %-6s %-24s room %-6s seat %-4s frame %-6d stalls %-5d last bundle %s s%s" % (
            b["name"], b.get("mode", "-"), b["state"][:24], b["room"] or "-", "P%d" % b["seat"] if b["seat"] else "-", b["frame"],
            b["stalls"], "-" if b["last_bundle_s"] is None else b["last_bundle_s"],
            "" if b["helper_alive"] else "  HELPER DEAD"))
    return "\n".join(lines)


def start(a, extra):
    os.makedirs(a.dir, exist_ok=True)
    if ctl(a.ctl_port, "status"):
        raise SystemExit("already running on ctl port %d" % a.ctl_port)
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "run"] + extra,
                         stdout=open(os.path.join(a.dir, "botround.log"), "a"), stderr=subprocess.STDOUT,
                         env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), start_new_session=True)
    with open(os.path.join(a.dir, "pid"), "w") as f:
        f.write(str(p.pid))
    print("started pid %d, log %s" % (p.pid, os.path.join(a.dir, "botround.log")))


def stop(a):
    ctl(a.ctl_port, "stop")
    pidf = os.path.join(a.dir, "pid")
    pid = int(open(pidf).read()) if os.path.exists(pidf) else None
    end = time.monotonic() + 25
    while pid and time.monotonic() < end:
        try:
            if os.waitpid(pid, os.WNOHANG)[0]:
                break                   # our own child (selftest): reaped
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.5)
    else:
        if pid:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    left = group(pid)
    print("stopped" + (" (left: %s)" % left if left else ""))
    return left


def group(pid):
    return subprocess.run(["pgrep", "-g", str(pid)], capture_output=True).stdout.split() if pid else []


def selftest(a):
    """A Mac-only round: fakemm and STUN in this process, a host stand-in (seat 1) and the bots on 127.0.0.1."""
    import shutil
    import test_games
    d = a.dir + "-selftest"
    shutil.rmtree(d, ignore_errors=True)
    games = os.path.join(d, "games")
    test_games.make_disc(os.path.join(games, "SBBM"), "SBBM", BOMBERMAN, "SATURN BOMBERMAN")
    mm, st = test_e2e.Matchmaker(), test_e2e.Stun()
    port = a.ctl_port + 1
    common = ["--dir", d, "--ctl-port", str(port), "--port", str(a.port), "--names", a.names]
    start(argparse.Namespace(dir=d, ctl_port=port), common + [
        "--matchmaker", mm.url, "--stun", "127.0.0.1:%d" % st.port, "--host", "HOST", "--host-standin", "HOST",
        "--games", games])
    nbots = len(a.names.split(","))
    fails = []

    def check(what, ok):
        print("%s  %s" % ("ok  " if ok else "FAIL", what), flush=True)
        if not ok:
            fails.append(what)

    def wait(cond, secs):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            s = ctl(port, "status")
            if s and cond(s):
                return s
            time.sleep(1)
        return ctl(port, "status")

    try:
        s = wait(lambda s: all(b["state"].startswith("playing") for b in s["bots"]), 240)
        print(show(s))
        check("all %d bots and the host in one lockstep session" % nbots,
              all(b["state"].startswith("playing") for b in s["bots"]))
        check("seats 1-%d, the host in seat 1" % (nbots + 1),
              sorted(b["seat"] or 0 for b in s["bots"]) == list(range(1, nbots + 2)) and s["bots"][0]["seat"] == 1)
        marks = {}
        t_run = 0
        solo = a.names.split(",")[1 if nbots > 1 else 0].strip().upper()
        for mode, secs in (("idle", 6), ("select", 6), ("play", 8), ("walk", 8), (solo + " play", 8), ("idle", 4)):
            ctl(port, mode)
            time.sleep(secs)
            t_run += secs
            if " " in mode:
                cur = ctl(port, "status")
                check("status shows modes: %s play, the rest walk" % solo,
                      {b["name"]: b["mode"] for b in cur["bots"]} ==
                      {b["name"]: "play" if b["name"] == solo else "walk" for b in cur["bots"]})
        s = ctl(port, "status")
        print(show(s))
        check("frames advance at a console's pace: %d in %.0f s" % (min(b["frame"] for b in s["bots"]), t_run),
              t_run * 50 < min(b["frame"] for b in s["bots"]) < t_run * 70)
        seats = {b["name"]: b["seat"] - 1 for b in s["bots"]}
        ctl(port, "lobby")
        time.sleep(3)
        delay = sb.game_seats("SATURN BOMBERMAN")[3]
        rows = {}
        for name, seat in seats.items():
            raw = open(os.path.join(d, name, "bundles.bin"), "rb").read()
            rows[name] = [raw[i:i + 8] for i in range(0, len(raw) - 7, 8)]
        n = min(len(r) for r in rows.values())
        ref = rows["HOST"][:n]
        check("every console took the same %d bundles" % n, all(r[:n] == ref for r in rows.values()))
        ok = True
        seen = {m: set() for m in MODES}
        per_bot = {}
        for name, seat in seats.items():
            pads = open(os.path.join(d, name, "pads.bin"), "rb").read()
            modes = [l.split() for l in open(os.path.join(d, name, "modes.txt"))]
            for f in range(delay, n):
                if ref[f][seat] != sb.ls_pad(pads[f - delay]):
                    ok = False
                at = [m for r, m in modes if int(r) <= f - delay]
                if name != "HOST" and at:
                    seen[at[-1]].add(ref[f][seat])
                    last = [(int(r), m) for r, m in modes if m != "idle"][-1]
                    nxt = [int(r) for r, m in modes if int(r) > last[0]]
                    if last[0] <= f - delay and (not nxt or f - delay < nxt[0]):
                        per_bot.setdefault(name, set()).add(ref[f][seat])
        check("each seat's byte in the bundles is its pad from %d frames before" % delay, ok)
        check("idle: bots' pads all released (%s)" % sorted(seen["idle"]), seen["idle"] == {0})
        check("select: only C, and released (%s)" % sorted(seen["select"]), seen["select"] == {0, PAD_C})
        check("play: walking and bombs (%d distinct bytes)" % len(seen["play"]),
              any(v & 0xF0 for v in seen["play"]) and any(v & PAD_C for v in seen["play"]))
        check("walk: directions, never C (%d distinct bytes)" % len(seen["walk"]),
              any(v & 0xF0 for v in seen["walk"]) and not any(v & PAD_C for v in seen["walk"]))
        check("per-bot: %s bombs, the others' last mode (walk) has no C" % solo,
              bool(per_bot.get(solo)) and any(v & PAD_C for v in per_bot[solo]) and
              not any(v & PAD_C for n_, vs in per_bot.items() if n_ != solo for v in vs))
        check("host's seat stays released", {r[0] for r in ref} == {0})
        s = wait(lambda s: all(b["state"] in ("lobby",) or "room" in b["state"] for b in s["bots"]), 30)
        check("ctl lobby: every bot back on the lobby screen", all(not b["state"].startswith("playing")
                                                                   for b in s["bots"]))
    finally:
        left = stop(argparse.Namespace(dir=d, ctl_port=port))
        check("stop: no process left", not left)
        check("stop: ctl port closed", ctl(port, "status") is None)
        mm.close()
        st.close()
    print("%d failed" % len(fails))
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("start", "run", "ctl", "stop", "selftest"))
    ap.add_argument("words", nargs="*")
    ap.add_argument("--dir", default="/tmp/botround")
    ap.add_argument("--names", default="BOT2,BOT3,BOT4,BOT5,BOT6,BOT7,BOT8")
    ap.add_argument("--port", type=int, default=20013, help="first helper port; LAN announces reach 20011-20019")
    ap.add_argument("--host", default="R11", help="join this player's public room ('any': any player's)")
    ap.add_argument("--game", type=lambda x: int(x, 16), default=BOMBERMAN)
    ap.add_argument("--ctl-port", type=int, default=CTL_PORT)
    ap.add_argument("--hours", type=float, default=2.0)
    ap.add_argument("--matchmaker")
    ap.add_argument("--stun")
    ap.add_argument("--host-standin")
    ap.add_argument("--games")
    a = ap.parse_args()
    a.dir = os.path.abspath(a.dir)
    a.players = len(a.names.split(",")) + 1
    if a.cmd == "run":
        run(a)
    elif a.cmd == "start":
        start(a, [x for x in sys.argv[2:]])
    elif a.cmd == "ctl":
        out = ctl(a.ctl_port, " ".join(a.words))
        print("not running" if out is None else show(out) if a.words[:1] == ["status"] else json.dumps(out))
    elif a.cmd == "stop":
        stop(a)
    else:
        return selftest(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
