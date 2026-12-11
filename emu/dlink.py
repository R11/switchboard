#!/usr/bin/env python3
"""
One Beetle Saturn with the MiSTer daemon (a copy of Saturn_NetLink netlink/bridge, NLB) behind its UART, in this
process: the switchboard sees the same modem as on the MiSTer, AT*NL included. Disc control comes from worker_probe.py
(PROBE, default beetle_probe.py); modem.py here makes the kit's UART a bare wire. emu/sbemu.py runs it for a player.

  RIG=<kit> NLB=<bridge copy> python dlink.py DISCS.m3u --out DIR [--control 7788] [--ini netlink.ini]

Environment: SIM_BIOS (the BIOS folder, default RIG/local/bios), SIM_CORE (the core), SBHELPER_PLAYER_FILE (the
helper's player file, default the daemon's in DIR).

--ini: the daemon's netlink.ini; its [helper] section routes the code and launches the helper as
netlink_bridge.py does. Without it the 7926 -> 127.0.0.1:20011 route is there but nothing is launched.
The helper's peer links and LAN announces stay on 127.0.0.1 unless --real-lan (a bench with real peers).
--drop-on-boot SECS: a real NetLink behind a DreamPi in place of the MiSTer's held call (class DreamPiLine): a reset or
a Satiator image boot drops the Saturn's call, while the far end holds the dead call SECS more (the DreamPi measured
~22 s) unless the helper ends it first; a dial meanwhile gets NO CARRIER after the modem's S7 (30 s). The Saturn's modem also hangs up as a real one does: powered
off (SMPC NETLINKOFF 0x0B, seen with a rig/smpccore.sh core in SIM_CORE), DTR low under &D2 (the power-on default; our
init sets &D0), or +++ with 1 s guard times then ATH; and a UART divisor changed mid-call garbles every byte. The far end
notices such a hang-up after --hangup-notice seconds.
--line BPS,MS: the call as a modem pair (emu/modemline.py): LAPM frames of what each modem holds when its side of the
line goes idle, at BPS, then MS one way. A real NetLink behind the DreamPi fits 60 ms one way at most (14400,60): its
measured 106-129 ms round trips include the DreamPi's and the helper's time, so 60 ms is an upper bound, not a match.
The Saturn's modem then hands each byte to the UART one character after the last at the UART's own divisor (14400: 1440
B/s). --line-model hold (the default) is a real NetLink behind a DreamPi (R11's session S43C0ED3): the modem hands a byte
only while the FIFO has room, its ring (--line-hold RING, 767 B) stops the line when full, the DreamPi side holds up to
DREAMPI bytes (4096, assumed), and past that the daemon's serial write waits, so the helper is slowed; nothing is lost
and a game that reads too seldom sees backlog and latency. --line-model drop: the old model, no flow control, so the
FIFO overruns (real hardware never does). --fifo-hold: the older delivery, at 28.8k only while the FIFO has room.
--refuse AT: with --drop-on-boot, a dial whose commands carried AT (e.g. \\N0) is never answered (NO CARRIER after S7),
as the real DreamPi's modem failed ATA for a \\N0 dial.

Control, one JSON object per line on 127.0.0.1:<control>:
  {"frames":30,"buttons":[0],"shot":"a.png"}    step with buttons held (libretro IDs), then a screenshot
  {"raw":{"eject":true}} {"raw":{"disc":1}} {"raw":{"reset":true}}   disc control, straight to the worker
  {"raw":{"peek":[["rec","06002F00",128]]}}       work RAM only (and the worker's CPU registers) back in the reply
  {"status":true}                                 DCD and daemon state
  {"line":"2400,120"}                             --line's model from now on (a call made with --line only)
  {"quit":true}                                   stop the helper and exit (the worker ends at its stdin's EOF)
  {"watch":[["p1","060A0000",2]]}                 peek these every frame; watch.log gets each frame's time, the held
                                                  buttons and every watched value that changed ([] stops it)
"""

import argparse
import atexit
import collections
import json
import logging
import logging.handlers
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from modemline import DREAMPI_HOLD, MODELS, RING, ModemLine, char_s  # noqa: E402
from padserver import listen  # noqa: E402
import procs  # noqa: E402
RIG = Path(os.environ["RIG"])
NLB = Path(os.environ["NLB"])
PROBE = Path(os.environ.get("PROBE", str(HERE / "beetle_probe.py")))      # worker_probe.py with no cartridge
sys.path.insert(0, str(NLB))

FPS = 59.94
RELAY_DELAY = 250000                     # emulated CPU ticks before an inbound byte (kit default)
LINE_CHAR = 28636360 * 10 // 28800       # never deliver faster than the 28.8k line rate


class Wire:
    """HpsBridge-shaped end for the daemon; the far side is the emulated UART."""
    fd = None

    def __init__(self):
        self.lock = threading.Lock()
        self.from_game = bytearray()
        self.to_game = collections.deque()
        self.dcd = False
        self.dcd_event = None
        self.full = None        # hold: true while the DreamPi side of the path is full

    def open(self): pass
    def close(self): pass
    def probe(self): return True

    def read(self):
        with self.lock:
            out = bytes(self.from_game)
            self.from_game.clear()
        return out

    def write(self, data):
        while self.full is not None and self.full():    # the DreamPi's serial write waits for CTS: the daemon's
            time.sleep(0.002)                           # reader, then the helper's socket, back up behind it
        with self.lock:
            self.to_game.extend(bytes(data))

    def set_dcd(self, on):
        with self.lock:
            if bool(on) != self.dcd:
                self.dcd = bool(on)
                self.dcd_event = self.dcd
                if not on:
                    self.to_game.clear()    # call data not yet delivered dies with the line, as on a modem

    def drain(self):
        with self.lock:
            out = bytes(self.to_game)
            self.to_game.clear()
        return out

    def take(self, n):
        with self.lock:
            out = [self.to_game.popleft() for _ in range(min(n, len(self.to_game)))]
            ev, self.dcd_event = self.dcd_event, None
        return out, ev


class DreamPiLine:
    """The Saturn's own modem while its call is cut: answers AT itself, a dial never connects. The daemon (the DreamPi
    side) keeps the old call until the helper closes it or `stale` runs out, then needs LISTEN_S to listen again."""
    LISTEN_S = 1.5              # dreampi.py from "NO CARRIER" back to <LISTENING> (03:57:02.08 -> 03:57:03.44)
    S7_S = 31.0                 # the switchboard's init sets S7=30, X1 (blind dial)

    GUARD_S = 1.0

    def __init__(self, rig, stale, notice, refuse=()):
        self.rig, self.stale, self.notice = rig, stale, notice
        self.refuse, self.refusing, self.refuse_end = [r.upper() for r in refuse], False, None
        self.hold = stale
        self.cut_at = self.free_at = None
        self.amp_d, self.mcr, self.call_div, self.garbled = 2, None, None, 0
        self.plus, self.plus_at, self.last_tx, self.esc, self.esc_line = 0, 0.0, 0.0, False, bytearray()
        self.line, self.echo, self.dial_end = bytearray(), True, None
        self.out = collections.deque()
        self.escaped = 0
        self.cmd_line, self.echo_nl = bytearray(), False

    @property
    def cut(self):
        return self.cut_at is not None

    def drop(self, why, hold=None):
        if self.cut:
            return
        self.hold = self.stale if hold is None else hold
        self.cut_at, self.free_at, self.escaped = time.monotonic(), None, 0
        self.line.clear()
        self.echo, self.dial_end = True, None
        self.esc, self.plus, self.call_div = False, 0, None
        self.rig.say("line: the Saturn's call drops (%s); the DreamPi holds it %.1f s" % (why, self.hold))

    def settings(self, line):
        """AT settings the Saturn's modem keeps: &D, reset to the power-on default by Z and &F."""
        s = line.upper().replace(" ", "")
        k = s.find("AT")
        if k < 0:
            return
        s = s[k + 2:]
        if "Z" in s or "&F" in s:
            self.amp_d = 2
        i = s.find("&D")
        if i >= 0 and i + 2 < len(s) and s[i + 2].isdigit():
            self.amp_d = int(s[i + 2])

    def hangup(self, why):
        self.rig.cut_line("the Saturn's modem hangs up: " + why, hold=self.notice)

    def device(self, trace, div):
        """The modem's view of the call from the UART and SMPC trace of one step."""
        online = not self.cut and self.rig.modem.port._online
        for ev in trace:
            if ev[1] == "SMPC":
                if ev[2] not in (0x10, 0x19, 0x1A):     # INTBACK, RESENAB, RESDISA: every field in some games
                    self.rig.say("SMPC command %02X" % ev[2])
                if ev[2] == 0x0B:
                    self.amp_d = 2
                    if online:
                        self.hangup("NETLINKOFF powers it off")
                        online = False
            elif ev[1] == "MCR":
                was, self.mcr = self.mcr, ev[2]
                if was is not None and was & 1 and not ev[2] & 1 and online:
                    self.rig.say("DTR low (MCR %02x) under &D%d" % (ev[2], self.amp_d))
                    if self.amp_d == 2:
                        self.hangup("DTR low under &D2")
                        online = False
                    elif self.amp_d == 1:
                        self.esc = True
        if online and self.call_div is None:
            self.call_div = list(div)
        elif not online:
            self.call_div = None

    def online_bytes(self, data):
        """Bytes from the game in a call: an escape and its commands are the modem's; a wrong DTE rate garbles."""
        now = time.monotonic()
        out = bytearray()
        for b in data:
            if self.esc:
                if b == 13:
                    cmd = self.esc_line.decode("ascii", "ignore").upper()
                    self.esc_line.clear()
                    self.settings(cmd)
                    if "ATH" in cmd:
                        self.hangup("+++ then %r" % cmd)
                        return b""
                    if "ATO" in cmd:
                        self.esc = False
                        self.rig.say("line: back online (%r)" % cmd)
                    else:
                        self._result("OK")
                elif b not in (10, 0):
                    self.esc_line.append(b)
                continue
            if b == 0x2B and (self.plus or now - self.last_tx >= self.GUARD_S):
                self.plus += 1
                self.plus_at = now
            else:
                self.plus = 0
            out.append(b)
            self.last_tx = now
        return bytes(out)

    def escape_tick(self):
        if self.plus == 3 and time.monotonic() - self.plus_at >= self.GUARD_S:
            self.plus, self.esc = 0, True
            self.rig.say("line: +++ escape: the Saturn's modem is in command mode")
            self._result("OK")

    def from_game(self, data):
        for b in data:
            if self.dial_end is not None:           # any key aborts a dial
                self.dial_end = None
                self._result("NO CARRIER")
                continue
            if self.echo:
                self.out.append(b)
            if b == 13:
                self.settings(self.line.decode("ascii", "ignore"))
                self._command(self.line.decode("ascii", "ignore").upper())
                self.line.clear()
            elif b not in (10, 0):
                self.line.append(b)

    def offline(self, data):
        """Command state on the uncut line: whole lines to the daemon, but a real modem answers AT*NL with ERROR."""
        fwd = bytearray()
        for b in data:
            self.cmd_line.append(b)
            if b == 13:
                line = bytes(self.cmd_line).decode("ascii", "ignore").upper()
                self.settings(line)
                if "ATZ" in line or "&F" in line:
                    self.refusing = False
                self.refusing = self.refusing or any(r in line for r in self.refuse)
                if self.refusing and "AT" in line and re.search(r"(?<!&)D[TP]?[0-9*#]", line[line.find("AT") + 2:]):
                    self.refuse_end = time.monotonic() + self.S7_S
                    self.rig.say("line: the far modem cannot answer this dial's settings %r" % self.refuse)
                elif b"*NL" in bytes(self.cmd_line).upper():
                    self.out.extend(bytes(self.cmd_line) if self.echo_nl else b"")
                    self._result("ERROR")
                else:
                    fwd += self.cmd_line
                self.cmd_line.clear()
        return bytes(fwd)

    def _command(self, s):
        k = s.find("AT")
        if k < 0:
            return
        s = s[k + 2:]
        if "E0" in s:
            self.echo = False
        if "Z" in s:
            self.echo = True
        if "D" in s.replace("&D", ""):
            self.dial_end = time.monotonic() + self.S7_S
            self.rig.say("line: the Saturn dials %r into a line nobody answers" % s)
            return
        self._result("OK")

    def _result(self, word):
        self.out.extend(("\r\n%s\r\n" % word).encode())

    def tick(self):
        now = time.monotonic()
        if self.refuse_end is not None and now >= self.refuse_end:
            self.refuse_end = None
            self._result("NO CARRIER")
        if not self.cut:
            return
        if self.dial_end is not None and now >= self.dial_end:
            self.dial_end = None
            self._result("NO CARRIER")
        port = self.rig.modem.port
        if self.free_at is None:
            if not port._online:
                self.free_at = now + self.LISTEN_S
                self.rig.say("line: the DreamPi's call ended %.1f s after the drop" % (now - self.cut_at))
            elif now - self.cut_at >= self.hold and self.escaped == 0:
                self.escaped = 1
                with self.rig.wire.lock:
                    self.rig.wire.from_game += b"+++"
                self.esc_at = now
            elif self.escaped == 1 and now - self.esc_at >= 1.2:
                self.escaped = 2
                with self.rig.wire.lock:
                    self.rig.wire.from_game += b"ATH0\r"
        elif now >= self.free_at and self.dial_end is None:
            self.cut_at = None
            self.rig.say("line: the DreamPi listens again")


class Worker:
    def __init__(self, disc, out, hold=False):
        env = dict(os.environ, SIM_BIOS=os.environ.get("SIM_BIOS") or str(RIG / "local/bios"), SIM_OUTPUT=str(out),
                   SIM_ROLE="sat", SIM_CACHE="full", SIM_RX_CAPACITY="16", SIM_RIG=str(HERE), KIT_RIG=str(RIG),
                   SIM_RX_HOLD="1" if hold else "",
                   SIM_CORE=os.environ.get("SIM_CORE") or str(RIG / "core-source/mednafen_saturn_libretro.dylib"),
                   PYTHONDONTWRITEBYTECODE="1")
        self.p = subprocess.Popen([sys.executable, str(PROBE), disc], cwd=RIG, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=open(Path(out) / "worker-stderr.log", "w"), text=True)
        for line in self.p.stdout:
            if line.startswith("READY"):
                break
        self.dir = Path(out) / "sat"

    def ask(self, req):
        self.p.stdin.write(json.dumps(req) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("worker exited")
            if line.startswith("OK "):
                return json.loads(line[3:])
            if line.startswith("ERROR"):
                raise RuntimeError(line.strip())


class Rig:
    def __init__(self, a):
        self.out = Path(a.out).resolve()        # the helper runs in its own directory
        self.out.mkdir(parents=True, exist_ok=True)
        self.log = open(self.out / "rig.log", "a", buffering=1)
        handler = logging.handlers.RotatingFileHandler(self.out / "daemon.log", maxBytes=8 << 20, backupCount=1)
        handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
        logging.basicConfig(level=a.log_level.upper(), handlers=[handler])
        logging.getLogger("Tunnel").addHandler(handler)

        from at_modem import ATModem
        from front_door import Session
        from mister_netlink import MisterNetlink
        from saturn_port import SaturnPort
        import configparser
        import helper
        player = str(self.out / "netlink_player.txt")
        helper_cfg = helper.DEFAULT
        if a.ini:
            cfg = configparser.ConfigParser()
            cfg.read(a.ini)
            helper_cfg = helper.from_ini(cfg, os.path.dirname(os.path.abspath(a.ini)))
            if helper_cfg:
                helper_cfg.env["SBHELPER_PLAYER_FILE"] = os.environ.get("SBHELPER_PLAYER_FILE") or player
                helper_cfg.log_path = str(self.out / "sbhelper.log")
                if not a.real_lan:
                    helper_cfg.env.update(SBHELPER_UDP_HOST="127.0.0.1", SBHELPER_LAN_ADDR="127.0.0.1")
        self.helper = helper.HelperProcess(helper_cfg if a.ini else None)
        self.wire = Wire()
        self.session = Session(player)
        port = SaturnPort(self.wire, port_name="beetle", baudrate=115200)
        port.session = self.session
        self.modem = ATModem(port, session=self.session)
        self.modem.netlink = MisterNetlink(port, front_end=self.modem, verbose=False, xbos_interop=True,
                                           session=self.session, helper=helper_cfg)
        self.helper.start()
        self.noted = None
        atexit.register(self.helper.stop)
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        threading.Thread(target=self.daemon, daemon=True).start()

        self.hold = a.line_model == "hold"
        ring, _, dp = a.line_hold.partition(",")
        self.ring, self.dreampi = int(ring), int(dp or DREAMPI_HOLD)
        self.w = Worker(a.disc, self.out, self.hold and bool(a.line))
        self.ctl = queue.Queue()
        self.clock = 0
        self.next_due = 0
        self.inflight = collections.deque()
        self.rx_level = 0
        self.rts = True
        self.honour_rts = False
        self.overrun = 0
        self.fifo_hold = a.fifo_hold
        self.frames = self.fps_frames = 0
        self.step_ms = self.prev_step_ms = 0.0
        self.step_bytes = 0
        self.fps_at = time.monotonic()
        self.frame_ticks = int(28636360 / FPS)
        self.div = [8, 0]
        self.dp = DreamPiLine(self, a.drop_on_boot, a.hangup_notice, a.refuse or ()) \
            if a.drop_on_boot is not None else None
        self.keep_on_reset = a.keep_on_reset
        self.line = None
        if a.line:
            bps, _, ms = a.line.partition(",")
            self.line = ModemLine(float(bps), float(ms or 0) / 1000.0)
            self.say("line: %s bps, %s ms one way, LAPM frames of up to %d B + %d" % (
                bps, ms or 0, ModemLine.N401, ModemLine.H))
            if self.hold:
                self.line.hold["down"] = self.ring
                self.wire.full = self.path_full
            self.say("line model: %s" % ("hold (a real NetLink: ring %d B, DreamPi side %d B, then the sender waits)" % (
                self.ring, self.dreampi) if self.hold else "drop (the old model: the FIFO overruns)"))
        self.worker_held = 0
        self.line_report = time.monotonic() + 10
        if self.line:       # the daemon's tick blocks for a whole call
            threading.Thread(target=self.line_loop, daemon=True).start()
        self.stderr_log, self.stderr_pos, self.stderr_at = self.out / "worker-stderr.log", 0, 0.0
        self.force_off = False
        self.quitting = threading.Event()
        self.watch, self.watched, self.wlog = [], {}, None

    def say(self, msg):
        line = "%s %s" % (time.strftime("%H:%M:%S"), msg)
        print(line, flush=True)
        self.log.write(line + "\n")

    def daemon(self):
        logging.getLogger("dlink").info("daemon ready (NLB %s)", NLB)
        while True:
            try:
                self.modem.tick()
                self.helper.tick()
                self.note_pids()
            except Exception:
                logging.getLogger("dlink").exception("daemon tick")
            time.sleep(0.001)

    def note_pids(self):
        """The helper's and worker's pids in OUT/pids.json: sbemu's stop --force ends them when dlink cannot."""
        w = getattr(self, "w", None)
        got = dict(helper=getattr(self.helper.proc, "pid", None), worker=w.p.pid if w else None)
        if got != self.noted:
            self.noted = got
            procs.write_pids(self.out / "pids.json", **got)

    def online(self):
        return self.modem.port._online and not (self.dp and self.dp.cut)

    def path_full(self):
        """hold: the DreamPi side (the line's sending end and what the daemon wrote) holds its share."""
        return self.online() and self.line.queued("down") + len(self.wire.to_game) >= self.dreampi

    def path_held(self):
        """Bytes on their way to the game: the DreamPi side, the line, the Saturn's modem (not yet in the FIFO)."""
        return len(self.wire.to_game) + (self.line.held("down") if self.line else 0) + self.worker_held

    def line_loop(self):
        while True:
            try:
                self.line_tick()
            except Exception:
                logging.getLogger("dlink").exception("line tick")
            time.sleep(0.001)

    def line_tick(self):
        now = time.monotonic()
        if not self.online():
            self.line.clear()
            return
        data = self.wire.drain()
        if data:
            self.line.push("down", data, now)
        self.line.tick(now)
        up = self.line.take("up")
        if up:
            with self.wire.lock:
                self.wire.from_game += up
        if now >= self.line_report:
            self.line_report = now + 10
            s = self.line.sent
            self.say("line: up %d B in %d frames, down %d B in %d frames; %d B held for the game" % (
                s["up"][0], s["up"][1], s["down"][0], s["down"][1], self.path_held()))

    def to_daemon(self, data):
        if self.line and self.online():
            self.line.push("up", data, time.monotonic())
        else:
            with self.wire.lock:
                self.wire.from_game += data

    def watch_boots(self):
        """A Satiator image boot (the fake Satiator's "emulate" line) drops the call, as a reset does."""
        now = time.monotonic()
        if now < self.stderr_at:
            return
        self.stderr_at = now + 0.25
        try:
            with open(self.stderr_log, "rb") as f:
                f.seek(self.stderr_pos)
                new = f.read()
        except OSError:
            return
        self.stderr_pos += len(new)
        for ln in new.decode("latin-1").splitlines():
            if ln.startswith("[satiator] emulate '") and not ln.startswith("[satiator] emulate ''"):
                self.cut_line(ln.strip())

    def cut_line(self, why, hold=None):
        if not self.dp.cut:
            self.force_off = True
        self.dp.drop(why, hold)

    def step(self, frames=1, buttons=(), shot=None, extra=None):
        req = dict(extra or {}, frames=frames, buttons=list(buttons))
        if self.watch:
            req["peek"] = self.watch
        if shot:
            req["shot"] = shot
        while self.inflight and self.inflight[0] <= self.clock:
            self.inflight.popleft()
        room = 16 - self.rx_level - len(self.inflight) if self.rts else 0
        if self.dp:
            self.watch_boots()
            self.dp.tick()
            self.dp.escape_tick()
        if self.dp and self.dp.cut:
            self.wire.take(1 << 16)             # the old call's bytes never reach this Saturn
            inc = [self.dp.out.popleft() for _ in range(min(max(0, room), len(self.dp.out)))]
            ev = False if self.force_off else None
            self.force_off = False
        elif self.dp and self.dp.out:
            inc, ev = [self.dp.out.popleft() for _ in range(min(max(0, room), len(self.dp.out)))], None
        elif self.line and self.online() and not self.fifo_hold:
            _, ev = self.wire.take(0)
            char = self.char_ticks()
            t = max(self.clock, self.next_due)
            inc = list(self.line.take("down", max(0, int((self.clock + 2 * self.frame_ticks - t) // char))))
            if self.hold:
                with self.line.lock:
                    self.line.ext["down"] += len(inc)       # in the Saturn's modem from now on: the ring credit
        elif self.line and self.online():
            _, ev = self.wire.take(0)
            inc = list(self.line.take("down", max(0, room)))
        else:
            inc, ev = self.wire.take(max(0, room))
        if ev is not None:
            req["connect" if ev else "disconnect"] = True
            self.say("DCD %s" % ("on" if ev else "off"))
        if inc and self.line and self.online() and not self.fifo_hold:
            # the Saturn's modem: one byte a character time at the UART's own rate; under hold the worker keeps a byte
            # (and those behind it, in order) while the FIFO is full; under drop it lands anyway and overruns
            char, t = self.char_ticks(), max(self.clock, self.next_due)
            req["incoming"] = [[t + i * char, b] for i, b in enumerate(inc)]
            self.next_due = t + len(inc) * char
            self.say("to game %d B: %s |%s|" % (len(inc), bytes(inc).hex(" "), printable(inc)))
        elif inc:
            t = max(self.clock + RELAY_DELAY, self.next_due)
            req["incoming"] = [[t + i * LINE_CHAR, b] for i, b in enumerate(inc)]
            self.next_due = t + len(inc) * LINE_CHAR
            self.inflight.extend(t + i * LINE_CHAR for i in range(len(inc)))
            self.say("to game %d B: %s |%s|" % (len(inc), bytes(inc).hex(" "), printable(inc)))
        t_ask, self.prev_step_ms = time.monotonic(), self.step_ms
        r = self.w.ask(req)
        self.step_ms = (time.monotonic() - t_ask) * 1000.0
        self.step_bytes = len(req.get("incoming") or ())
        if self.wlog:
            self.log_watch(r, buttons)
        if r.get("clock", self.clock) > self.clock and frames == 1:
            self.frame_ticks = r["clock"] - self.clock
        self.clock = r.get("clock", self.clock)
        self.div = r.get("div") or self.div
        self.rx_level = r.get("rx", 0)
        self.worker_held = r.get("held", 0)
        if self.line and self.hold:
            with self.line.lock:
                self.line.ext["down"] = self.worker_held     # the ring credit: what the Saturn's modem still holds
        regs = r.get("regs") or [0] * 8
        if self.dp:
            self.dp.device(r.get("trace") or [], r.get("div") or [0, 0])
        if regs[4] & 2 and not self.honour_rts:
            self.honour_rts = True
            self.say("game drives RTS (MCR %02x); honouring it" % regs[4])
        self.rts = bool(regs[4] & 2) or not self.honour_rts
        sent = r.get("sent", [])
        if sent:
            data = bytes(b for _, b in sent)
            if self.dp and self.dp.cut:
                self.dp.from_game(data)
            elif self.dp and not self.modem.port._online:
                with self.wire.lock:
                    self.wire.from_game += self.dp.offline(data)
            elif self.dp:
                if self.dp.call_div and list(r.get("div") or []) != self.dp.call_div:
                    self.dp.garbled += len(data)     # before the escape check: the modem never sees a +++ in them
                    self.say("UART divisor %r, the call's %r: %d B garbled (%d in all)" %
                             (r.get("div"), self.dp.call_div, len(data), self.dp.garbled))
                    fwd = bytes(len(data))
                    self.dp.plus, self.dp.last_tx = 0, time.monotonic()
                else:
                    fwd = self.dp.online_bytes(data)
                self.to_daemon(fwd)
            else:
                self.to_daemon(data)
            self.say("from game %d B: %s |%s|" % (len(data), data[:64].hex(" "), printable(data[:64])))
        self.frames += frames
        now = time.monotonic()
        if now >= self.fps_at + 10:
            self.say("emulator %.1f frames/s (wall clock)" % ((self.frames - self.fps_frames) / (now - self.fps_at)))
            self.fps_at, self.fps_frames = now, self.frames
        if r.get("overrun", 0) > self.overrun:
            self.say("UART overrun total %d (this frame took %.1f ms of wall time, the one before %.1f; %d B handed to "
                     "the UART in it)" % (r["overrun"], self.step_ms, self.prev_step_ms, self.step_bytes))
            self.overrun = r["overrun"]
        return r

    def char_ticks(self):
        """One character at the UART's divisor, in the worker's CPU ticks."""
        return max(100, round(28636360 * char_s(self.div[0] + 256 * self.div[1])))

    def log_watch(self, r, buttons):
        """One line per frame: wall time, frame, held buttons (a mask of libretro IDs), then name=hex per change."""
        mask = sum(1 << b for b in buttons)
        mem = r.get("mem") or {}
        ch = ["%s=%s" % (k, v) for k, v in sorted(mem.items()) if self.watched.get(k) != v]
        self.watched.update(mem)
        self.wlog.write("%.4f %d %x%s\n" % (time.time(), r.get("frame", -1), mask, "".join(" " + c for c in ch)))

    def control_server(self, port):
        srv = listen(port)
        while True:     # a client that keeps its connection (gh6.py, fm2.py) must not shut out a line change
            c, _ = srv.accept()
            threading.Thread(target=self.control_client, args=(c,), daemon=True).start()

    def control_client(self, c):
        f = c.makefile("rw")
        try:
            for line in f:
                done = threading.Event()
                box = {}
                req = json.loads(line)
                if req.get("quit"):
                    self.quitting.set()
                self.ctl.put((req, done, box))
                done.wait()
                f.write(json.dumps(box) + "\n")
                f.flush()
        except (OSError, ValueError):       # a client killed mid-request must not take the control port with it
            pass
        c.close()

    def run(self, port):
        threading.Thread(target=self.control_server, args=(port,), daemon=True).start()
        self.say("running; control on 127.0.0.1:%d; output %s" % (port, self.out))
        next_t = time.time()
        while True:
            try:
                req, done, box = self.ctl.get_nowait()
            except queue.Empty:
                req = None
            if req is None:
                self.step(1)
            elif "raw" in req:
                self.say("control %s" % json.dumps(req["raw"]))
                if self.dp and req["raw"].get("reset") and not self.keep_on_reset:
                    self.cut_line("reset")
                bad = [p for p in req["raw"].get("peek", []) if not ram_range(int(p[1], 16), int(p[2]))]
                if bad:     # the worker maps any address into host memory unchecked: the core segfaults
                    box.update(error="peek outside work RAM: %r" % bad)
                    done.set()
                    continue
                r = self.w.ask(dict(req["raw"], frames=0))
                box.update(mem=r.get("mem"), registers=r.get("registers"), cpu=r.get("cpu"))
                done.set()
                continue
            elif req.get("quit"):
                self.say("control: quit")
                box.update(quit=True)
                done.set()
                sys.exit(0)
            elif "line" in req:
                if self.line:
                    bps, _, ms = str(req["line"]).partition(",")
                    with self.line.lock:
                        self.line.bps, self.line.owd = float(bps), float(ms or 0) / 1000.0
                    self.say("line: now %s bps, %s ms one way" % (bps, ms or 0))
                box.update(line=bool(self.line))
                done.set()
                continue
            elif "watch" in req:
                bad = [p for p in req["watch"] if not ram_range(int(p[1], 16), int(p[2]))]
                if bad:
                    box.update(error="watch outside work RAM: %r" % bad)
                else:
                    self.watch, self.watched = [list(p) for p in req["watch"]], {}
                    if self.watch and not self.wlog:
                        self.wlog = open(self.out / "watch.log", "a", buffering=1)
                    elif not self.watch and self.wlog:
                        self.wlog.close()
                        self.wlog = None
                    self.say("watch %s" % json.dumps(self.watch))
                    box.update(watch=len(self.watch))
                done.set()
                continue
            elif req.get("status"):
                box.update(dcd=self.wire.dcd, name=self.session.name, game="%08X" % self.session.game,
                           mode=self.session.mode, status=self.session.status(), held=self.path_held())
                done.set()
                continue
            else:
                n = int(req.get("frames", 1))
                for i in range(n):
                    if self.quitting.is_set():      # a long hold must not keep quit waiting
                        break
                    shot = req.get("shot") if i == n - 1 else None
                    self.step(1, req.get("buttons", []), shot)
                    next_t = max(next_t + 1 / FPS, time.time() - 0.1)
                    time.sleep(max(0, next_t - time.time()))
                box.update(shot=str(self.w.dir / req["shot"]) if req.get("shot") else None, t=time.time())
                done.set()
                continue
            next_t = max(next_t + 1 / FPS, time.time() - 0.1)
            time.sleep(max(0, next_t - time.time()))


def ram_range(addr, n):
    return any(lo <= addr and addr + n <= hi for lo, hi in ((0x00200000, 0x00300000), (0x06000000, 0x06100000)))


def printable(data):
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("disc", help=".cue or .m3u")
    ap.add_argument("--out", required=True)
    ap.add_argument("--control", type=int, default=7788)
    ap.add_argument("--log-level", default="info")
    ap.add_argument("--ini", help="netlink.ini with a [helper] section")
    ap.add_argument("--real-lan", action="store_true", help="the helper links and announces on the real network")
    ap.add_argument("--drop-on-boot", type=float, metavar="SECS", help="a real NetLink and DreamPi (see above)")
    ap.add_argument("--keep-on-reset", action="store_true",
                    help="with --drop-on-boot: a reset keeps the call, as a Satiator launch did on hardware (2026-12-09)")
    ap.add_argument("--line", metavar="BPS[,MS]", help="the call as a modem line: LAPM frames at BPS, MS one way")
    ap.add_argument("--line-model", choices=MODELS, default="hold",
                    help="with --line: hold (a real NetLink + DreamPi, flow controlled) or drop (the old model, overruns)")
    ap.add_argument("--line-hold", default="%d,%d" % (RING, DREAMPI_HOLD), metavar="RING[,DREAMPI]",
                    help="hold: the NetLink modem's ring and the DreamPi side's bytes before the sender waits")
    ap.add_argument("--fifo-hold", action="store_true",
                    help="with --line: hand the game bytes at 28.8k only while its FIFO has room (no overruns), as "
                         "before the line model had the Saturn's modem")
    ap.add_argument("--hangup-notice", type=float, default=2.0, metavar="SECS",
                    help="the far end's NO CARRIER after the Saturn's modem hangs up (assumed)")
    ap.add_argument("--refuse", action="append", metavar="AT",
                    help="with --drop-on-boot: a dial whose commands carried AT (e.g. \\N0) is never answered, as "
                         "the real DreamPi's modem failed ATA for \\N0")
    a = ap.parse_args()
    Rig(a).run(a.control)


if __name__ == "__main__":
    main()
