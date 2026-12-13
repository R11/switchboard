#!/usr/bin/env python3
"""Headless players for a room hosted by a real console. Each bot is an sbhelper with its own name and ports and a
scripted Saturn that behaves like a MiSTer player's: its helper loads discs through a fake MiSTer_cmd (rig/fakemister.py)
from the bot's own online folder (a lobby disc and the game's disc), and the console "resets" into whatever was loaded.
So a bot follows the room exactly as a MiSTer does: the room's start loads the game, the game's switchboard (the panel)
takes START, and when the session ends (the host reset, the room's game is over) the helper sends it back to the lobby
disc. Bots follow HOST into whatever public room HOST is in, accept HOST's invites, and play the session with a pad that
follows the current mode.

  /usr/bin/python3 rig/botround.py start [--dir /tmp/botround] [--host R11] [--names BOT2,...] [--port 20013]
                                         [--game-from SBBOMB.cue]     the game's id and title from the disc itself
  /usr/bin/python3 rig/botround.py ctl [BOT3] idle|select|walk|play|busy|lobby|leave|join [HOST]
  /usr/bin/python3 rig/botround.py ctl status|stop|follow HOST|auto on|off
  /usr/bin/python3 rig/botround.py ctl [BOT3] pause [RUN] | resume       stop sending pads from RUN (a slow console)
  /usr/bin/python3 rig/botround.py ctl HOST reset|start|leave     (selftest's host stand-in only)
  /usr/bin/python3 rig/botround.py stop
  /usr/bin/python3 rig/botround.py selftest       a Mac-only round: fakemm, a host stand-in, the bots, every behaviour

Modes: idle (all pads released), select (C, the confirm button, three times a second apart, then nothing), play (walk
and drop bombs: rig/lsbots.bot_pad), walk (the same walking, never C), busy (Bomberman, a pad change every 4-16 runs:
rig/lsbots.busy_pad), tank (Death Tank's 2-byte pad,
rig/lsbots.tank_pad: A to join and fire, Start through results and the shop, aim and drive), tankup (the same, never
aiming: own shells end the round), heat (Winter Heat's 2-byte pad, rig/lsbots.heat_pad: join, then mash A). A bot's
name before the word sets just that bot; a bare word every bot. lobby: the console is reset into the lobby disc (a
session ends). leave: leave the room (auto-follow is then off for that bot until join). join [HOST]: join HOST's room
and follow HOST again. A bot whose game gets no bundle for LOST_S is reset into the disc it is on, as a player would.
The process stops itself after --hours. line BPS,MS ([BOT] line ...): a --line bot's call from now on.

--line BPS,MS (--line-for NAME=BPS,MS): each bot plays as a console behind a modem call (rig/hookbot.py), not over a
direct socket; the old direct, unpaced link is only for runs without a line."""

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
import test_games  # noqa: E402
from fakemister import FakeMister  # noqa: E402
from hookbot import HookConsole  # noqa: E402
from lsbots import bot_pad, busy_pad, heat_pad, tank_pad  # noqa: E402

sb = test_e2e.sb
BOMBERMAN = 0x35F3A276          # SBBOMB v3 (patches/bomberman); --game-from reads the disc's own
CTL_PORT = 7791
LOST_S = 120                    # an intro movie on the slowest console holds every seat this long
BOOT_S = 2.0                    # a reset: the disc's switchboard calls the helper again after this
PAD_C = 0x02
MODES = ("idle", "select", "play", "walk", "busy", "tank", "tankup", "heat", "abcs")
LOBBY = (0, b"SATURN ONLINE")


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Screen(test_e2e.LobbySaturn):
    """A disc's panel on the helper call: the lobby disc (game 0) or a game disc's switchboard."""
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
        """(handle (0: none), my seat, phase)."""
        t, _, b = self.ask(sb.T_ROOM_Q, b"\0")
        off = 14
        for _ in range(b[13]):
            off += 5 + b[off + 4]
        phase = b[off] if off < len(b) else 0
        return b[1], b[8], phase

    def do(self, op, a=0, b=0):
        t, _, body = self.ask(sb.T_ROOM_DO, bytes([op, a]) + struct.pack(">I", b))
        return 0 if t == sb.T_OK else body[0]


class Round:
    """What every bot reads: the mode, whom to follow, the stop flag."""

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
        self.online = os.path.join(self.dir, "games", "online")
        self.discs = {"SBLOBBY": LOBBY}
        if not os.path.exists(os.path.join(self.online, "SBLOBBY")):
            test_games.make_lobby_disc(os.path.join(self.online, "SBLOBBY"))
        for disc, game, title in a.games:
            self.discs[disc] = (game, title.encode())
            if not os.path.exists(os.path.join(self.online, disc)):
                test_games.make_disc(os.path.join(self.online, disc), disc, game, title)
        self.mister = FakeMister(os.path.join(self.dir, "MiSTer_cmd"), self.on_load,
                                 lambda m: say("%s: %s" % (self.name, m)))
        env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(port), SBHELPER_PLAYER_FILE=pf,
                   SBHELPER_UDP_PORT=str(port), SBHELPER_STATE_FILE=os.path.join(self.dir, "sbhelper_state.json"),
                   PYTHONDONTWRITEBYTECODE="1", SBHELPER_WEB_PORT="0")
        if a.matchmaker:
            env.update(SBHELPER_UDP_HOST="127.0.0.1", SBHELPER_LAN_ADDR="127.0.0.1")
        args = (["--matchmaker", a.matchmaker, "--stun", a.stun] if a.matchmaker else []) + \
            ["--games", self.online, "--mister-cmd", os.path.join(self.dir, "MiSTer_cmd"), "--mgl-dir", self.dir]
        self.log_path = os.path.join(self.dir, "sbhelper.log")
        self.p = subprocess.Popen([sys.executable, test_e2e.SUT] + args, env=env, stdout=open(self.log_path, "a"),
                                  stderr=subprocess.STDOUT)
        self.port, self.host_standin, self.want_players = port, host_standin, a.players
        self.cmds = []
        self.lock = threading.Lock()
        self.disc, self.reload = LOBBY, None
        self.state, self.room_host, self.handle, self.seat, self.phase = "booting", None, 0, None, 0
        self.follow = True              # follow the round's host; "leave" stops it, "join" starts it again
        self.runs = self.stalls = self.sessions = self.loads = 0
        self.last_bundle = None
        self.mode, self.mode_ser = "idle", 0
        self.started = False            # host stand-in: its first start is pressed (later ones on "HOST start")
        self.press_start = self.reset = False
        self.pause_at = None            # pause RUN: from that run the console sends nothing (a slow console)
        self.join_at = 0.0
        self.line = a.line_for.get(name, a.line)     # (bps, one way s) or None: the old direct, unpaced link
        self.hook = None

    def log(self):
        with open(self.log_path) as f:
            return f.read()

    def on_load(self, cue):
        """The helper's load_core: the console resets into that disc."""
        folder = os.path.basename(os.path.dirname(cue))
        disc = self.discs.get(folder)
        if disc is None:
            say("%s: load_core of %s: not one of our discs" % (self.name, cue))
            return
        with self.lock:
            self.reload = disc
            self.loads += 1

    def take_reload(self):
        with self.lock:
            d, self.reload = self.reload, None
        return d

    def set_mode(self, mode):
        self.mode, self.mode_ser = mode, self.mode_ser + 1

    def command(self, words):
        with self.lock:
            self.cmds.append(words)

    def status(self):
        age = None if self.last_bundle is None else round(time.monotonic() - self.last_bundle, 1)
        return dict(name=self.name, mode=self.mode, state=self.state, room=self.room_host, handle=self.handle,
                    line=self.line, hook=self.hook.counts() if self.hook else None,
                    seat=None if self.seat is None else self.seat + 1, phase=self.phase, frame=self.runs,
                    stalls=self.stalls, last_bundle_s=age, sessions=self.sessions, loads=self.loads,
                    disc=self.disc[1].decode(), follow=self.follow, helper_alive=self.p.poll() is None)

    def run(self):
        try:
            while not self.rnd.stopping.is_set():
                start = self.panel()
                if start is not None:
                    self.play(*start)
                d = self.take_reload()
                if d is not None:
                    self.disc = d
                    self.state = "resetting into %s" % d[1].decode()
                    time.sleep(BOOT_S)
        except Exception as e:      # a bot that dies says so in status rather than vanishing
            self.state = "error: %r" % (e,)
            say("%s: %s" % (self.name, self.state))

    def _commands(self, s, rooms, handle):
        with self.lock:
            cmds, self.cmds = self.cmds, []
        for w in cmds:
            if w[0] == "join":
                if len(w) > 1:
                    self.rnd.host = w[1]
                self.follow, self.join_at = True, 0.0
            elif w[0] == "leave":
                self.follow = False
                say("%s: leave -> %d" % (self.name, s.do(sb.RO_LEAVE) if handle else 0))
            elif w[0] == "lobby":
                with self.lock:
                    self.reload = LOBBY
                say("%s: reset into the lobby disc" % self.name)

    def _follow(self, s, rooms, handle):
        """In HOST's public room, or asking to be; accept HOST's invite."""
        if not (self.follow and self.rnd.auto) or self.host_standin or time.monotonic() < self.join_at:
            return
        host = self.rnd.host
        mine = [r for r in rooms if r["handle"] == handle] if handle else []
        if mine and mine[0]["host"] == host:
            return
        for r in rooms:
            if r["host"] != host or r["host"] in self.rnd.names:
                continue
            if r["flags"] & sb.RF_INVITED:
                say("%s: accept %s's invite -> %d" % (self.name, host, s.do(sb.RO_ANSWER, r["handle"], 1)))
            elif not r["flags"] & (sb.RF_PRIVATE | sb.RF_PLAYING) and r["taken"] < r["seats"]:
                say("%s: join %s's room -> %d" % (self.name, host, s.do(sb.RO_JOIN, r["handle"], 0)))
            else:
                continue
            self.join_at = time.monotonic() + 5.0
            return

    def panel(self):
        """The disc's panel until a START for this disc ((call, START body)), a reload or a stop (None)."""
        game, title = self.disc
        s = Screen(self, game, title)
        self.state, last = "on %s" % title.decode(), None
        try:
            while not self.rnd.stopping.is_set():
                rows, tr = s.state(touched=True)
                if rows is None and "start" in tr:
                    if game:
                        s, keep = None, s
                        return keep, tr["start"]
                    say("%s: a START on the lobby disc: ignored" % self.name)
                rooms = s.rooms()
                handle, seat, phase = s.room()
                self._commands(s, rooms, handle)
                if self.host_standin:
                    self.host_room(s, handle, rooms, phase)
                else:
                    self._follow(s, rooms, handle)
                self.handle, self.phase = handle, phase
                self.seat = None if not handle or seat == sb.SEAT_NONE else seat
                mine = [r for r in rooms if r["handle"] == handle] if handle else []
                self.room_host = mine[0]["host"] if mine else None
                self.state = "%s, %s" % (title.decode(), "lobby" if not handle else "in %s's room" % self.room_host)
                view = (handle, seat, phase, game)
                if view != last:
                    say("%s: %s room %d (%s) seat %s phase %d" % (self.name, title.decode(), handle, self.room_host,
                                                                  "-" if self.seat is None else "P%d" % (self.seat + 1),
                                                                  phase))
                    last = view
                if self.reload is not None:
                    return None
                time.sleep(0.5)
        finally:
            if s is not None:
                s.close()
        return None

    def host_room(self, s, handle, rooms, phase):
        """The selftest's stand-in for the user: a public room, started once every bot is seated."""
        if not handle:
            say("%s: create -> %d, game -> %d" % (self.name, s.do(sb.RO_CREATE, 0),
                                                  s.do(sb.RO_GAME, 0, self.rnd.game)))
            return
        mine = [r for r in rooms if r["handle"] == handle]
        if (mine and mine[0]["taken"] >= self.want_players and phase == sb.PH_IDLE and not self.started) or \
                self.press_start:
            self.started, self.press_start = True, False
            say("%s: start -> %d" % (self.name, s.do(sb.RO_START)))

    def play(self, s, start):
        """GO, then the session until the helper ends it (a reload), we are told to, or the bundles stop."""
        try:
            idx, g, master, seed = struct.unpack(">BIBI", start[:10])
            if master != sb.LS_MASTER:
                say("%s: a relay START: a bot cannot play that" % self.name)
                return
            if s.ask(sb.T_GO, bytes([idx]) + start[1:5])[0] != sb.T_GO_ACK:
                say("%s: GO refused" % self.name)
                return
            self.session(s, seed >> 8 & 0xFF, seed & 0xFF)
        finally:
            s.close()

    def _in_game_commands(self):
        """lobby or leave during a game: the player resets (into the lobby disc, or this disc to leave from its
        panel), which ends the session for this console."""
        with self.lock:
            words = [w[0] for w in self.cmds]
            if "lobby" in words:
                self.cmds = [w for w in self.cmds if w[0] != "lobby"]
                self.reload = LOBBY
            elif "leave" in words:
                self.reload = self.disc

    def pad(self, r):
        mode, ser = self.mode, self.mode_ser
        if self.mode_serial != ser:
            self.mode_serial, self.mode_from = ser, r
            self.modes.write("%d %s\n" % (r, mode))
            self.modes.flush()
        if mode in ("tank", "tankup") and not self.host_standin:
            return tank_pad(self.seat or 0, r - self.mode_from, mode == "tankup")
        if mode == "heat" and not self.host_standin:
            return heat_pad(self.seat or 0, r - self.mode_from)
        if mode == "busy" and not self.host_standin:
            return busy_pad(self.seat or 0, r)
        if mode in ("play", "walk") and not self.host_standin:
            p = bot_pad(self.seat or 0, r)
            return p & ~PAD_C if mode == "walk" else p
        if mode == "abcs":                      # A+B+C+START held: the hook's leave
            return 0x0F00 if getattr(self, "width", 1) == 2 else 0x0F
        if mode == "select" and not self.host_standin:
            t = r - self.mode_from - 6 * (self.seat or 0)
            return PAD_C if 0 <= t < 180 and t % 60 < 6 else 0
        return 0

    def session(self, s, seats, width):
        self.width = width
        self.sessions += 1
        self.runs = self.stalls = 0
        self.mode_serial = -1
        self.state = "playing seat %s of %d" % ("?" if self.seat is None else self.seat + 1, seats)
        say("%s: %s" % (self.name, self.state))
        tag = "s%d" % self.sessions
        pads = open(os.path.join(self.dir, "pads-%s.bin" % tag), "wb")
        rows = open(os.path.join(self.dir, "bundles-%s.bin" % tag), "wb")
        self.modes = open(os.path.join(self.dir, "modes-%s.txt" % tag), "w")
        if self.line:
            try:
                return self._hook_session(s, seats, width, pads, rows)
            finally:
                for f in (pads, rows, self.modes):
                    f.close()
        down = sb.LsDownParser(seats, width)
        s.s.settimeout(0.02)
        have = []
        self.last_bundle = t0 = time.monotonic()
        try:
            while not self.rnd.stopping.is_set():
                r = self.runs
                while self.pause_at is not None and r >= self.pause_at and not self.rnd.stopping.is_set():
                    self.state = "paused at run %d" % r
                    time.sleep(0.05)
                if self.host_standin:   # a console's pace: 60 runs a second
                    time.sleep(max(0.0, t0 + r / 60.0 - time.monotonic()))
                pad = self.pad(r)
                pads.write(pad.to_bytes(width, "big"))
                s.s.sendall(sb.ls_up(r, pad, 0, width))
                next_ask, waited = time.monotonic() + 0.033, False
                while not have:
                    self._in_game_commands()
                    if self.reset:          # the stand-in's console is reset: its disc's switchboard comes back
                        self.reset = False
                        with self.lock:
                            self.reload = self.disc
                    if self.reload is not None or self.rnd.stopping.is_set():
                        self.state = "the game ends here (%s)" % ("reset" if self.reload is not None else "stop")
                        say("%s: %s after frame %d" % (self.name, self.state, self.runs))
                        return
                    if time.monotonic() - self.last_bundle > LOST_S:
                        say("%s: no bundle for %d s after frame %d: reset" % (self.name, LOST_S, self.runs))
                        with self.lock:
                            self.reload = self.disc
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

    def _hook_session(self, s, seats, width, pads, rows):
        """The session as a hook behind its call (rig/hookbot.py): paced, v3 wire, the line, the DTE and the FIFO."""
        h = self.hook = HookConsole(s.s, seats, width, line=self.line)
        self.last_bundle = time.monotonic()

        def pad(r):
            while self.pause_at is not None and r >= self.pause_at and not self.rnd.stopping.is_set():
                self.state = "paused at run %d" % r
                time.sleep(0.05)
            p = self.pad(r)
            pads.write(p.to_bytes(width, "big"))
            return p

        def row(b):
            rows.write(b)
            self.last_bundle = time.monotonic()
            self.runs, self.stalls = h.run + 1, h.stalls

        def stop():
            self._in_game_commands()
            if self.reset:
                self.reset = False
                with self.lock:
                    self.reload = self.disc
            if self.reload is not None or self.rnd.stopping.is_set():
                return "reset" if self.reload is not None else "stop"
            if time.monotonic() - self.last_bundle > LOST_S:
                with self.lock:
                    self.reload = self.disc
                return "no bundle for %d s" % LOST_S
            return None
        why = h.play(pad, row, stop)
        self.state = "the game ends here (%s)" % why
        say("%s: %s after frame %d; hook %s" % (self.name, self.state, h.run, json.dumps(h.counts())))

    def set_line(self, line):
        self.line = line
        if self.hook and self.hook.line and line:
            with self.hook.line.lock:
                self.hook.line.bps, self.hook.line.owd = line

    def close(self):
        self.mister.close()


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
        who = [b for b in bots if w and b.name == w[0].upper()]
        targets = who or [b for b in bots if not b.host_standin]
        words = w[1:] if who else w
        if who and who[0].host_standin and words[:1] in (["reset"], ["start"], ["leave"]):
            if words[0] == "reset":
                who[0].reset = True
            elif words[0] == "start":
                who[0].press_start = True
            else:
                who[0].command(words)       # it makes a new room at once
        elif words and words[0] in MODES:
            with rnd.lock:
                if not who:
                    rnd.mode = words[0]
                for b in targets:
                    b.set_mode(words[0])
            say("%s mode %s" % (w[0].upper() if who else "every bot", words[0]))
        elif words[:1] == ["status"]:
            reply = dict(mode=rnd.mode, host=rnd.host, auto=rnd.auto, up_s=int(time.time() - t0),
                         stops_in_s=int(rnd.deadline - time.monotonic()), bots=[b.status() for b in bots])
        elif words[:1] == ["line"] and len(words) == 2:
            for b in targets:
                b.set_line(parse_line(words[1]))
            say("%s line %s" % (w[0].upper() if who else "every bot", words[1]))
        elif words[:1] == ["pause"]:
            for b in targets:
                b.pause_at = int(words[1]) if len(words) > 1 else 0
        elif words[:1] == ["resume"]:
            for b in targets:
                b.pause_at = None
        elif words[:1] in (["join"], ["leave"], ["lobby"]):
            for b in targets:
                b.command(words)
        elif words[:1] == ["follow"] and len(words) == 2:
            rnd.host = words[1].upper()
        elif words[:1] == ["auto"] and len(words) == 2 and words[1] in ("on", "off"):
            rnd.auto = words[1] == "on"
        elif words[:1] == ["stop"]:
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
    say("%d bots on ports %d-%d, ctl 127.0.0.1:%d, %s, following %s, game %08X, stops in %g h" % (
        len(names), a.port, a.port + len(names) - 1, a.ctl_port, a.matchmaker or "saturn.dreampipe.net room -1",
        a.host, a.game, a.hours))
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
        b.close()
        if b.p.poll() is None:
            b.p.terminate()
    for b in bots:
        try:
            b.p.wait(8)
        except subprocess.TimeoutExpired:
            b.p.kill()
    say("stopped")


def parse_line(v):
    """BPS,MS -> (bps, one way in seconds)."""
    bps, _, ms = v.partition(",")
    return float(bps), float(ms or 0) / 1000.0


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
    lines = ["mode %s, following %s, auto-join %s, up %d s, stops in %d s" % (
        st["mode"], st["host"], "on" if st["auto"] else "off", st["up_s"], st["stops_in_s"])]
    for b in st["bots"]:
        lines.append("  %-6s %-6s %-34s seat %-4s phase %d frame %-6d stalls %-5d sessions %d loads %d%s%s" % (
            b["name"], b.get("mode", "-"), b["state"][:34], "P%d" % b["seat"] if b["seat"] else "-", b["phase"],
            b["frame"], b["stalls"], b["sessions"], b["loads"], "" if b["follow"] else "  (not following)",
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
    d = a.dir + "-selftest"
    shutil.rmtree(d, ignore_errors=True)
    mm, st = test_e2e.Matchmaker(), test_e2e.Stun()
    port = a.ctl_port + 1
    common = ["--dir", d, "--ctl-port", str(port), "--port", str(a.port), "--names", a.names] + \
        (["--line", a.line_raw] if a.line_raw else [])
    start(argparse.Namespace(dir=d, ctl_port=port), common + [
        "--matchmaker", mm.url, "--stun", "127.0.0.1:%d" % st.port, "--host", "HOST", "--host-standin", "HOST"])
    names = [n.strip().upper() for n in a.names.split(",")]
    nbots = len(names)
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

    def bots(s):
        return [b for b in s["bots"] if b["name"] != "HOST"]

    def playing(s, who=None):
        return all(b["state"].startswith("playing") for b in s["bots"] if who is None or b["name"] in who)

    def in_room(s):
        return all(b["room"] == "HOST" and b["phase"] == 0 and b["state"].endswith("in HOST's room") for b in s["bots"])

    try:
        s = wait(playing, 240)
        print(show(s))
        check("all %d bots and the host in one lockstep session, each loaded by its helper" % nbots,
              playing(s) and all(b["loads"] >= 1 and b["disc"] == "SATURN BOMBERMAN" for b in s["bots"]))
        check("seats 1-%d, the host in seat 1" % (nbots + 1),
              sorted(b["seat"] or 0 for b in s["bots"]) == list(range(1, nbots + 2)) and s["bots"][0]["seat"] == 1)
        t_run = 0
        solo = names[1 if nbots > 1 else 0]
        for mode, secs in (("idle", 6), ("select", 6), ("play", 8), ("walk", 8), (solo + " play", 8), ("idle", 4)):
            ctl(port, mode)
            time.sleep(secs)
            t_run += secs
            if " " in mode:
                cur = ctl(port, "status")
                check("status shows modes: %s play, the rest walk" % solo,
                      {b["name"]: b["mode"] for b in bots(cur)} ==
                      {b["name"]: "play" if b["name"] == solo else "walk" for b in bots(cur)})
        s = ctl(port, "status")
        check("frames advance at a console's pace: %d in %.0f s" % (min(b["frame"] for b in s["bots"]), t_run),
              t_run * 50 < min(b["frame"] for b in s["bots"]) < t_run * 70)
        seats = {b["name"]: b["seat"] - 1 for b in s["bots"]}
        nseat = nbots + 1
        ctl(port, "HOST reset")             # mid-game, as a MiSTer's OSD reset: its disc's switchboard comes back
        s = wait(in_room, 60)
        print(show(s))
        check("the host's reset ends the game for every bot: all back in HOST's room, none playing", in_room(s))
        check("each bot went back through a lobby-disc load (like a MiSTer)",
              all(b["loads"] >= 2 for b in bots(s)))
        check("the room is clean after the reset (phase idle on every bot)", all(b["phase"] == 0 for b in bots(s)))

        rows = {}
        for name, seat in seats.items():
            raw = open(os.path.join(d, name, "bundles-s1.bin"), "rb").read()
            rows[name] = [raw[i:i + nseat] for i in range(0, len(raw) - nseat + 1, nseat)]
        n = min(len(r) for r in rows.values())
        ref = rows["HOST"][:n]
        check("every console took the same %d bundles" % n, all(r[:n] == ref for r in rows.values()))
        delay = sb.game_seats("SATURN BOMBERMAN")[3]
        ok = True
        seen = {m: set() for m in MODES}
        for name, seat in seats.items():
            pads = open(os.path.join(d, name, "pads-s1.bin"), "rb").read()
            modes = [l.split() for l in open(os.path.join(d, name, "modes-s1.txt"))]
            for f in range(delay, n):
                if ref[f][seat] != sb.ls_pad(pads[f - delay]):
                    ok = False
                at = [m for r, m in modes if int(r) <= f - delay]
                if name != "HOST" and at:
                    seen[at[-1]].add(ref[f][seat])
        check("each seat's byte in the bundles is its pad from %d frames before" % delay, ok)
        check("idle: bots' pads all released (%s)" % sorted(seen["idle"]), seen["idle"] == {0})
        check("select: only C, and released (%s)" % sorted(seen["select"]), seen["select"] == {0, PAD_C})
        check("play: walking and bombs", any(v & 0xF0 for v in seen["play"]) and any(v & PAD_C for v in seen["play"]))
        check("walk: directions, never C", any(v & 0xF0 for v in seen["walk"]) and
              not any(v & PAD_C for v in seen["walk"]))

        ctl(port, "HOST start")             # one press brings everyone in again
        s = wait(playing, 120)
        check("one Start after the reset brings everyone in", playing(s))
        print(show(s))
        ctl(port, "%s leave" % solo)
        s = wait(lambda s: [b for b in s["bots"] if b["name"] == solo][0]["room"] is None, 60)
        check("per-bot leave: %s leaves (its session ends, it is out of the room)" % solo,
              [b for b in s["bots"] if b["name"] == solo][0]["room"] is None)
        check("the others play on", playing(s, set(names + ["HOST"]) - {solo}))
        ctl(port, "%s join HOST" % solo)
        time.sleep(8)
        s = ctl(port, "status")
        check("no joining mid-game: %s waits outside" % solo, [b for b in s["bots"] if b["name"] == solo][0]["room"] is None)
        ctl(port, "HOST reset")
        s = wait(lambda s: [b for b in s["bots"] if b["name"] == solo][0]["room"] == "HOST" and in_room(s), 90)
        check("per-bot join: once the game is over %s is back in HOST's room" % solo, in_room(s))
        old = {b["name"]: b["handle"] for b in s["bots"]}
        ctl(port, "HOST leave")             # the host makes a new room: the old one passes to a bot
        s = wait(lambda s: in_room(s) and s["bots"][0]["handle"] != old["HOST"], 60)
        check("the bots follow the host into its new room", in_room(s) and
              all(b["handle"] == s["bots"][0]["handle"] for b in s["bots"]))
        ctl(port, "lobby")
        s = wait(lambda s: all(b["disc"] == "SATURN ONLINE" and not b["state"].startswith("playing")
                               for b in bots(s)), 60)
        check("ctl lobby: every bot reset into the lobby disc", all(b["disc"] == "SATURN ONLINE" for b in bots(s)))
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
    ap.add_argument("--names", default="BOT2,BOT3,BOT4,BOT5,BOT6,BOT7")
    ap.add_argument("--port", type=int, default=20013, help="first helper port; LAN announces reach 20011-20019")
    ap.add_argument("--host", default="R11", help="follow this player into its public room")
    ap.add_argument("--game", type=lambda x: int(x, 16), default=BOMBERMAN)
    ap.add_argument("--game-from", metavar="CUE", help="the game's match id and title from this disc (as the helper "
                    "reads it), e.g. the cue in mkonline.py's Saturn Bomberman (Aether) folder")
    ap.add_argument("--title", default="SATURN BOMBERMAN", help="the game disc's title (rooms seat by it)")
    ap.add_argument("--disc", default="SBBOMB", help="the game disc's folder name")
    ap.add_argument("--games-from", metavar="CUE,...", help="more game discs: each one's folder, id and title")
    ap.add_argument("--ctl-port", type=int, default=CTL_PORT)
    ap.add_argument("--hours", type=float, default=2.0)
    ap.add_argument("--matchmaker")
    ap.add_argument("--stun")
    ap.add_argument("--host-standin")
    ap.add_argument("--line", metavar="BPS,MS", help="each bot a console behind a modem call (rig/hookbot.py: paced, the "
                    "hook's v3 wire, emu/modemline.py's line, a 14400 DTE into a 16-byte FIFO); without it the old "
                    "direct link, unpaced")
    ap.add_argument("--line-for", action="append", default=[], metavar="NAME=BPS,MS", help="one bot's own line")
    a = ap.parse_args()
    a.line_raw, a.line = a.line, parse_line(a.line) if a.line else None
    a.line_for = dict((x.split("=")[0].upper(), parse_line(x.split("=")[1])) for x in a.line_for)
    if a.game_from:
        got = sb.read_disc(a.game_from)
        if not got:
            ap.error("%s: no switchboard payload" % a.game_from)
        a.game, a.title = got
    a.games = [(a.disc, a.game, a.title)]
    for cue in (a.games_from or "").split(","):
        if cue:
            got = sb.read_disc(cue)
            if not got:
                ap.error("%s: no switchboard payload" % cue)
            a.games.append((os.path.basename(os.path.dirname(os.path.abspath(cue))), got[0], got[1]))
    a.dir = os.path.abspath(a.dir)
    a.players = len(a.names.split(",")) + 1
    a.host = a.host.upper()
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
