#!/usr/bin/env python3
"""A fake console for lab mode's game steps (S6/S7, lab_game.py): the fake linktest disc (fake_linktest.Client) until
an EXIT, then what a Satiator console does: its front (Aether: HELLO game 0, caps 100) calls back and takes T_LOAD,
says LOADING and BYE; the game disc's switchboard calls (HELLO, then HELLO again with caps 100 once it finds the
Satiator), takes START and GO; the game's hook plays one run per field in lockstep (A4 packets whose LEAD says it
takes LS_RESET, a state hash every 4th run from the bundles it played before that run) until LS_RESET; the reset brings the game's
switchboard back, which takes T_LOAD of the link test disc; then linktest again (a fresh boot: IDENT again).

Everything runs under the tests' virtual clock, on non-blocking sockets. Faults (Console.DEFAULTS): when the front
comes back after each EXIT (None: never), each run's extra time (a slower console)."""

import socket
import struct
import zlib

import fake_linktest as fake

FRONT_CAPS = 0x5F | 0x100               # Aether: a menu client that mounts images itself
GAME_CAPS = 0x5F                        # a game disc's switchboard, before its Satiator knock
LEAD = 31 | 0x20 | 0x40                 # LS_LEAD_NONE | LS_LEAD_EVERY | LS_LEAD_RESET
POLL_S = 0.3


class Console(fake.Client):
    DEFAULTS = dict(
        front_s=(3.0,),             # after each EXIT: the front's call back (the last repeats); None: it never does
        load_s=4.0,                 # LOADING to the disc's call
        reset_s=3.0,                # LS_RESET to the game switchboard's call
        run_s=1 / 60.0,             # one run of the game's input step
        lag_s=0.0,                  # added to every run (a slower console)
    )

    def __init__(self, port, clock, cfg=None, sb=None, console=None):
        self.session_seeds = []          # the session seed each START gave the game (its RNG)
        super().__init__(port, clock=clock, cfg=cfg, sb=sb)
        self.sb = self.disc.sb
        self.ccfg = dict(self.DEFAULTS, **(console or {}))
        self.clock = clock
        self.mode = "linktest"
        self.fs = None              # the front's or game's socket
        self.dec = None
        self.seq = 0
        self.out_q = []             # requests to send, in order: (type, body)
        self.wait = None            # the seq of the request in flight
        self.next_at = None         # when the next call is placed
        self.stage = None
        self.exits = 0
        self.loads = []             # (mode, game) of every T_LOAD
        self.hellos = []            # (game, caps)
        self.games = []             # per game: dict(game, runs, resets, bundles digest)
        self.target = None
        self.play = None

    # ---- the loop ----

    def pump(self):
        if self.mode == "linktest":
            super().pump()
            d = self.disc
            if self.sock is None and sum(1 for e in d.log if e[:2] == ("hangup", "exit")) > self.exits:
                self.exits += 1
                fs = self.ccfg["front_s"]
                back = fs[min(self.exits - 1, len(fs) - 1)]
                d.connect_at = None
                self._go("front", None if back is None else self.clock() + back)
            return
        self.disc.tick()
        now = self.clock()
        if self.fs is None:
            if self.next_at is not None and now >= self.next_at:
                self._connect()
            return
        self._read()
        if self.fs is None:
            return
        if self.play is not None:
            self._play(now)
        elif self.wait is None:
            if self.out_q:
                self._send(*self.out_q.pop(0))
            elif self.stage == "poll" and now >= self.poll_at:
                self.poll_at = now + POLL_S
                self._send(self.sb.T_POLL, bytes([0, 1]))

    def _go(self, mode, at):
        self.mode, self.next_at = mode, at
        self.stage, self.wait, self.out_q, self.play = None, None, [], None

    def _connect(self):
        sb = self.sb
        self.fs = socket.create_connection(self.addr)
        self.fs.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.fs.setblocking(False)
        self.dec = sb.Decoder()
        self.next_at = None
        self.poll_at = 0.0
        if self.mode == "front":
            self.out_q = [(sb.T_HELLO, self._hello(FRONT_CAPS, 0, b"AETHER"))]
        else:
            title = b"LAB GAME"
            again = self.stage == "reset"
            first = GAME_CAPS | (0x100 | 0x2000 if again else 0)
            self.out_q = [(sb.T_HELLO, self._hello(first, self.target, title))]
            if not again:           # the switchboard knocks for its Satiator, finds it and says HELLO again
                self.out_q.append((sb.T_HELLO, self._hello(GAME_CAPS | 0x100 | 0x2000, self.target, title)))
            # then MY_GAME, its game once its menu is up (our Beetles' WH4: 0.8 s after the first HELLO)
            self.out_q.append((sb.T_MY_GAME, struct.pack(">I", self.target) + bytes([len(title)]) + title))
        self.stage = "hello"

    def _hello(self, caps, game, title):
        self.hellos.append((game, caps, self.mode))
        return bytes([5]) + struct.pack(">II", caps, game) + bytes([len(title)]) + title

    def _send(self, t, body):
        self.seq = (self.seq + 1) & 0xFF
        self.wait = self.seq
        try:
            self.fs.sendall(self.sb.encode(t, self.seq, body))
        except OSError:
            self._lost()

    def _close(self):
        if self.fs is not None:
            try:
                self.fs.close()
            except OSError:
                pass
        self.fs, self.dec, self.wait, self.out_q = None, None, None, []

    def _lost(self):
        """The helper closed the call."""
        self._close()
        if self.stage == "bye":
            return
        self.next_at = self.clock() + 1.0           # the switchboard dials again

    def _read(self):
        try:
            data = self.fs.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            self._lost()
            return
        if self.play is not None:
            self._play_in(data)
            return
        for t, seq, body in self.dec.feed(data):
            if seq != self.wait:
                continue
            self.wait = None
            self._reply(t, body)
            if self.fs is None or self.play is not None:
                return

    # ---- the control call ----

    def _reply(self, t, body):
        sb = self.sb
        if t == sb.T_WELCOME:
            if not self.out_q:
                self.stage = "poll"
            return
        if t == sb.T_LOAD:
            game = struct.unpack(">I", body[:4])[0]
            self.loads.append((self.mode, game))
            self.out_q = [(sb.T_LOADING, struct.pack(">IB", game, 0)), (sb.T_BYE, b"\x00")]
            self.stage, self.loading = "loading", game
            return
        if t == sb.T_OK and self.stage == "hello" and not self.out_q:
            self.stage = "poll"             # MY_GAME's OK, the last of the game disc's hellos
            return
        if t == sb.T_OK and self.stage == "loading" and not self.out_q:
            self.stage = "bye"
            self._close()
            game, at = self.loading, self.clock() + self.ccfg["load_s"]
            if game == sb.LT_MATCH:
                self._go("linktest", None)
                self.disc.connect_at = at
            else:
                self.target = game
                self._go("game", at)
            return
        if t == sb.T_START and self.mode == "game":
            idx, game, master, seed = struct.unpack(">BIBI", body[:10])
            self.seats, self.width = seed >> 8 & 0xFF, seed & 0xFF
            self.session_seeds.append(struct.unpack(">I", body[22:26])[0] if len(body) >= 26 else None)
            self.out_q = [(sb.T_GO, bytes([idx]) + struct.pack(">I", game))]
            self.stage = "go"
            return
        if t == sb.T_GO_ACK:
            self.play = dict(run=0, waiting=None, next=self.clock(), down=sb.LsDownParser(self.seats, self.width),
                             bundles=[], crc=0, stall_t=0.0, game=self.target)
            self.games.append(self.play)
            return

    # ---- the game's hook ----

    def _play(self, now):
        p, sb = self.play, self.sb
        if p["waiting"] is not None:
            if len(p["bundles"]) > p["waiting"]:
                p["run"] += 1
                p["waiting"] = None
                p["next"] = now + self.ccfg["run_s"] + self.ccfg["lag_s"]
            elif now - p["stall_t"] >= 0.5:
                p["stall_t"] = now
                self._up(p["waiting"], sb.LS_STALL)
            return
        if now < p["next"]:
            return
        r = p["run"]
        while p.get("crc_n", 0) < min(r, len(p["bundles"])):     # the state: the bundles played before run r
            p["crc"] = zlib.crc32(p["bundles"][p.get("crc_n", 0)], p["crc"])
            p["crc_n"] = p.get("crc_n", 0) + 1
        info = sb.LS_VALID | (p["crc"] & 0x3F) if r % 4 == 0 else 0
        self._up(r, info)
        p["waiting"], p["stall_t"] = r, now

    def _up(self, r, info):
        try:
            self.fs.sendall(self.sb.ls_up(r, 0, info, self.width, v2=True, lead=LEAD))
        except OSError:
            self._lost()

    def _play_in(self, data):
        p = self.play
        for _, row in p["down"].feed(data):
            p["bundles"].append(row)
        if p["down"].resets:
            p["reset_at_run"] = p["run"]
            self.play = None
            self._close()
            self.stage = "reset"
            self.next_at = self.clock() + self.ccfg["reset_s"]

    def close(self):
        self._close()
        super().close()


class MisterConsole(Console):
    """A MiSTer on switchboard's own front: no Satiator, no front of ours. linktest's EXIT leaves it with nothing that
    calls (the BIOS). The helper's launcher (FakeLauncher) reloads its core with a disc: SBLINK boots linktest afresh,
    a game disc its switchboard (one HELLO: no Satiator, no LOADS_DISCS). A reload ends whatever ran, its call too.
    cues: the MGL's path for each disc -> its match id. exit_redial_s: linktest's exit_to_menu with no Satiator
    (satiator_return fails, then connect()): the disc dials again this long after EXIT's hang-up (None: it does not)."""

    def __init__(self, port, clock, cfg=None, sb=None, console=None, cues=None, boot_s=6.0, exit_redial_s=None):
        super().__init__(port, clock, cfg=cfg, sb=sb, console=console)
        self.cues = dict(cues or {})
        self.boot_s = boot_s
        self.exit_redial_s = exit_redial_s
        self.reloads = []           # the match id of every core reload, in order

    def reload(self, path):
        game = self.cues[path]
        self.reloads.append(game)
        if self.sock is not None:   # the core restarts: linktest's call ends with it
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
            self.disc.connected = False
        self._close()
        at = self.clock() + self.boot_s
        if game == self.sb.LT_MATCH:
            self._go("linktest", None)
            self.disc.after_exit = True         # a fresh boot: no session until IDENT
            self.disc.connect_at = at
        else:
            self.disc.connect_at = None
            self.target = game
            self._go("game", at)

    def pump(self):
        if self.mode == "linktest":
            fake.Client.pump(self)
            d = self.disc
            if self.sock is None and sum(1 for e in d.log if e[:2] == ("hangup", "exit")) > self.exits:
                self.exits += 1
                if self.exit_redial_s is not None:  # no Satiator to return to: linktest dials again at once
                    d.connect_at = self.clock() + self.exit_redial_s
                    return
                d.connect_at = None             # nothing calls back by itself: the helper reloads the core
                self._go("idle", None)
            return
        if self.mode == "idle":
            return
        super().pump()

    def _connect(self):
        if self.mode != "game":
            return super()._connect()
        sb = self.sb
        self.fs = socket.create_connection(self.addr)
        self.fs.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.fs.setblocking(False)
        self.dec = sb.Decoder()
        self.next_at = None
        self.poll_at = 0.0
        self.out_q = [(sb.T_HELLO, self._hello(GAME_CAPS, self.target, b"LAB GAME")),
                      (sb.T_MY_GAME, struct.pack(">I", self.target) + bytes([8]) + b"LAB GAME")]
        self.stage = "hello"


class FakeLauncher:
    """sbhelper's Launcher on a MiSTer: write_mgl names the disc, load() is load_core; console.reload follows."""

    def __init__(self, console=None):
        self.console = console
        self.mgl, self.cmd = None, "/dev/MiSTer_cmd"
        self.loads = []

    def available(self):
        return True

    def write_mgl(self, path):
        self.mgl = path

    def loading(self):
        return False

    def load(self):
        self.loads.append(self.mgl)
        if self.console is not None:
            self.console.reload(self.mgl)
