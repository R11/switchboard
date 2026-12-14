#!/usr/bin/env python3
"""A lockstep room on one virtual clock: headless Beetle consoles (rig/simprobe.py, one process each, stepped a field
at a time), rig/hookbot.py bots, the real helper code (helper/sbhelper.py: Links, Rooms, Lockstep, Helper, Companion)
on a simulated network, and every call through emu/modemline.py's line and the Saturn's modem. Nothing waits for the
wall clock, so a run goes as fast as the slowest Beetle and the same scenario gives the same result. README-simtime.md.

  /usr/bin/python3 rig/simtime.py quick [OUT]                          the per-change check (~1 min)
  /usr/bin/python3 rig/simtime.py full [OUT] [--only NAME,...] [--jobs N]  the pre-ship matrix
  /usr/bin/python3 rig/simtime.py run OUT --game dt --seats 7 [--beetles 2] [--line 14400,15] [--secs 300]
                                  [--line2 14400,60 --secs2 240] [--seed 1] [--helper PY] [--deliver exact|rig]
  /usr/bin/python3 rig/simtime.py report OUT
  /usr/bin/python3 rig/simtime.py discs                                build the plain discs the games need

Seats past --beetles are bots. Every number in the report names its link model; "sim" counts (UART overruns,
quantum clamps, the run's wall time) are the simulator's own.
"""

import argparse
import calendar
import collections
import heapq
import json
import logging
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "emu"))
from modemline import SB_DIV, char_s  # noqa: E402
SWB = HERE.parent
KIT = Path(os.environ.get("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/"
                                 "pad-back-to-room/netlink/beetle-modem"))
SIM_CORE = os.environ.get("SIM_CORE", "/tmp/dhsmpc/mednafen_saturn_libretro.dylib")
DISCS = Path(os.environ.get("SIMTIME_DISCS", "/tmp/simtime/discs"))
EPOCH = 1798761600              # log timestamps: virtual seconds after 2027-01-01 00:00:00 UTC
FIELD_S = 1 / 59.94
DAEMON_POLL_S = 0.0545          # dlink's fd-less Wire: the daemon's read sleeps out its timeout (rig/daemonpoll.py)
BTN = {"a": 0, "x": 1, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7, "b": 8, "y": 9, "z": 10, "c": 11,
       "l": 12, "r": 13}
BITS2 = {"right": 0x8000, "left": 0x4000, "down": 0x2000, "up": 0x1000, "start": 0x0800, "a": 0x0400, "c": 0x0200,
         "b": 0x0100, "r": 0x0080, "x": 0x0040, "y": 0x0020, "z": 0x0010, "l": 0x0008}


def online_cue(online, disc):
    sys.path.insert(0, str(SWB))
    from mkonline import disc_cue
    return disc_cue(online, disc)


def load_sb(helper=None):
    if helper:
        os.environ["SBHELPER_UNDER_TEST"] = str(Path(helper).resolve())
    sys.path.insert(0, str(SWB / "helper" / "tests"))
    sys.path.insert(0, str(HERE))
    import test_lobby  # noqa: E402
    return test_lobby


# -- the games --

def _sym(d):
    rows = (SWB / "patches" / d / "build" / "hook.sym").read_text().split("\n")
    return dict((l.split()[2], int(l.split()[0], 16)) for l in rows if len(l.split()) == 3)


def _hook(d):
    return (SWB / "patches" / d / "build" / "hook.bin").read_bytes()


class DtPlay:
    """rig/dtplay.py's play() for console i (as rig/lsroom.py runs it on every Beetle seat), by field: a step of 8
    fields; Start every 5 s from 2 + i s, A every 5 s from 4 + i s, else aim, fire every 5th step, L or R."""
    DIRS = ("up", "down", None, "right", "left", None)

    def __init__(self, i):
        self.i, self.k, self.start_next, self.join_next, self.cur = i, 0, 2.0 + i, 4.0 + i, []

    def __call__(self, field):
        if field % 8 == 0:
            now = field * FIELD_S
            if now >= self.start_next:
                self.start_next, btns = now + 5.0, ["start"]
            elif now >= self.join_next:
                self.join_next, btns = now + 5.0, ["a"]
            else:
                d = self.DIRS[(self.k // 4 + self.i) % len(self.DIRS)]
                btns = ([d] if d else []) + (["a"] if self.k % 5 == 0 else []) + (["l"] if (self.k // 9) & 1 else ["r"])
            self.cur = [BTN[b] for b in btns]
            self.k += 1
        return self.cur


class DeathTank:
    """The plain disc (simtime.py discs: the stock image, this checkout's hook, the system IP) with START's seeds put
    in the hook's mailbox before it boots, as the switchboard leaves them. Beetle seats play rig/lsroom.py's driver
    (dtplay.py from GO), bots botround.py's tank mode; measured from GO, as lsroom.py does."""
    key, title, width, d = "dt", "DEATH TANK ZWEI", 2, "death-tank"
    HOOK_BASE, MAILBOX = 0x06002E40, 0x06003FF8

    def __init__(self, sim):
        self.sim = sim
        self.disc = DISCS / "dt" / "SIMDT.cue"
        self.sbdisc = Path(os.environ.get("SIMTIME_SBTANK") or online_cue("/tmp/dt/out/AetherOnlineGames", "SBTANK"))
        self.hook16 = _hook(self.d)[:16].hex()
        self.S = _sym(self.d)["_S"]

    def peeks(self):
        return [["hk", "%08X" % self.HOOK_BASE, 16], ["s", "%08X" % self.S, 4]]

    def arm(self, mem, seeds):
        if mem.get("hk") != self.hook16:
            return None
        return [{"addr": "%08X" % self.MAILBOX, "hex": seeds.hex()}]

    def seeds(self, sid, seats):
        sb = self.sim.sb
        return sb.ls_session_seed(sid).to_bytes(4, "big") + sb.ls_start_seed(seats, self.width).to_bytes(4, "big")

    def run_of(self, mem):
        return int(mem.get("s", "ffffffff"), 16)

    def driver(self, b):
        play = DtPlay(b.index)
        return lambda: play(b.fields - b.armed_at)

    def bot_pad(self, bot, run):
        from lsbots import tank_pad
        return tank_pad(bot.seat, run)

    def start(self, t_go):
        self.sim.measure_from(t_go)

    def tick(self):
        pass


class Bomberman:
    """The stock disc with this checkout's hook put in RAM once 0KRNL.BIN is in (patches/bomberman/harness.py's way,
    with the UART hook, not the mailbox one): the hook, START's seed, the two literals. SAT1 drives the menus to a Wide
    battle as rig/bomb10.py does, the other seats in its modes (select, idle); then every pad busy and the measuring
    starts (bomb10.py's p1)."""
    key, title, width, d = "bomb", "BOMBERMAN", 1, "bomberman"
    HOOK_BASE, SEED = 0x06005194, 0x06005FFC
    GETPER, GETPER_LIT, STEP_LIT = 0x06098EA4, 0x06007514, 0x060070D0
    STEP = 0x06029364
    PAD_BITS = ((0x80, "right"), (0x20, "down"), (0x40, "left"), (0x10, "up"), (0x02, "c"))
    boot_modem = {"absent": True}       # the stock disc's NetLink launcher would show its menu
    # SIMTIME_BOMB_FLOW=story: START, GAME MODE, NORMAL GAME, 2 PLAYER GAME (seat 2 is player 2)
    STORY = [("START", 200), ("A", 200), ("A", 200), ("DOWN", 30), ("A", 600, "stage")]

    def __init__(self, sim):
        import bomb10
        self.sim, self.bomb10 = sim, bomb10
        self.disc = Path(os.environ.get("SIMTIME_BOMB_STOCK", "/tmp/simtime/stock/bomb/Saturn Bomberman (USA) (1S).cue"))
        self.sbdisc = Path(os.environ.get("SIMTIME_SBBOMB", "/tmp/sbonline-wh4/SBBOMB/SBBOMB.cue"))
        sym = _sym(self.d)
        assert sym["_hook_getper"] == self.HOOK_BASE
        self.hook, self.hook_step, self.S, self.started = _hook(self.d), sym["_hook_step"], sym["_S"], sym["_started"]
        self.mode, self.mode_t = "idle", 0.0
        self.script, self.wait_to, self.tap, self.after = None, None, None, None

    def peeks(self):
        return [["g", "%08X" % self.GETPER_LIT, 4], ["t", "%08X" % self.STEP_LIT, 4], ["s", "%08X" % self.S, 4],
                ["go", "%08X" % (self.started & ~3), 4]]

    def arm(self, mem, seeds):
        if mem.get("g") != "%08x" % self.GETPER or mem.get("t") != "%08x" % self.STEP:
            return None
        return [{"addr": "%08X" % self.HOOK_BASE, "hex": self.hook.hex()}, {"addr": "%08X" % self.SEED, "hex": seeds.hex()},
                {"addr": "%08X" % self.GETPER_LIT, "hex": "%08x" % self.HOOK_BASE},
                {"addr": "%08X" % self.STEP_LIT, "hex": "%08x" % self.hook_step}]

    def seeds(self, sid, seats):
        return self.sim.sb.ls_start_seed(seats, self.width).to_bytes(4, "big")

    def run_of(self, mem):
        """The hook's run; its state (in the IP's security code) holds IP bytes until the hook starts."""
        go = bytes.fromhex(mem.get("go", "00000000"))[self.started & 3]
        return int(mem.get("s", "ffffffff"), 16) if go else 0

    def set_mode(self, mode):
        self.mode, self.mode_t = mode, self.sim.clock()
        for c in self.sim.consoles:
            if isinstance(c, SimBot):
                c.mode_from = c.h.run
        self.sim.say("pads:", mode)

    def driver(self, b):
        """rig/macemu.py's pad loop (a step every 2 fields) in the current mode; SAT1 also taps the menus."""
        state = dict(sel=None)

        def buttons():
            if b.index == 0 and self.tap and self.tap[1] > 0:
                self.tap[1] -= 1
                return [BTN[x.lower()] for x in self.tap[0].split("+")]
            mode = self.mode if b.index or self.mode == "busy" else "idle"
            step = b.fields // 2
            if mode == "busy":
                v = __import__("lsbots").busy_pad(b.index, 2 * step)
                return [BTN[n] for bit, n in self.PAD_BITS if v & bit]
            if mode == "select":
                if state["sel"] is None or state["sel"][2] != self.mode_t:
                    state["sel"] = [3, 0, self.mode_t, step]
                n, t = state["sel"][0], step - state["sel"][3]
                if n > 0:
                    if t >= 60:
                        state["sel"][0] -= 1
                        state["sel"][3] = step
                        t = 0
                    if state["sel"][0] > 0 and t < 8:
                        return [BTN["c"]]
            return []
        return buttons

    def bot_pad(self, bot, run):
        from lsbots import busy_pad
        if self.mode == "busy":
            return busy_pad(bot.seat, run)
        if self.mode == "select":
            t = run - (bot.mode_from or 0) - 6 * bot.seat
            return 0x02 if 0 <= t < 180 and t % 60 < 6 else 0
        return 0

    def start(self, t_go):
        b = self.bomb10
        if os.environ.get("SIMTIME_BOMB_FLOW") == "story":
            self.script = [("wait", 900)] + [("tap",) + m for m in self.STORY] + [("mode", "busy")]
            return
        self.script = [("wait", 900)] + [("tap",) + m for m in b.MENU] + [("mode", "select")] + \
            [("tap",) + m for m in b.AFTER_SELECT] + [("mode", "busy")]

    def tick(self):
        """SAT1's menus, by its hook's run (bomb10.py menus()): a tap is 4 fields, then N runs from there."""
        host = self.sim.beetles[0] if self.sim.beetles else None
        if host is None or not self.script and self.wait_to is None:
            return
        if self.tap:
            if self.tap[1] > 0:
                return
            self.wait_to, self.after, self.tap = host.run + self.tap_n, self.tap[2], None
            return
        if self.wait_to is not None:
            if host.run < self.wait_to:
                return
            self.wait_to = None
            if self.after == "picked":
                self.set_mode("idle")
            self.after = None
        if not self.script:
            return
        op = self.script.pop(0)
        if op[0] == "wait":
            self.wait_to = op[1] + 1
        elif op[0] == "mode":
            self.set_mode(op[1])
            if op[1] == "busy":
                self.sim.measure_from(self.sim.clock())
        else:
            self.tap, self.tap_n = [op[1], 4, op[3] if len(op) > 3 else None], op[2]
            self.sim.say("SAT1 taps", op[1], "at run", host.run)


GAMES = {"dt": DeathTank, "bomb": Bomberman}


# -- the clock and the event queue --

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Events:
    def __init__(self, clock):
        self.clock, self.q, self.n = clock, [], 0

    def at(self, t, fn, *a):
        self.n += 1
        heapq.heappush(self.q, (t, self.n, fn, a))

    def run_until(self, t_end):
        while self.q and self.q[0][0] <= t_end:
            t, _, fn, a = heapq.heappop(self.q)
            self.clock.t = max(self.clock.t, t)
            fn(*a)
        self.clock.t = max(self.clock.t, t_end)


# -- logs: every helper writes its own, stamped with the virtual clock (rig/bomb10.py parses them) --

class LogRouter(logging.Handler):
    def __init__(self, clock):
        super().__init__()
        self.clock, self.cur, self.other = clock, None, None

    def emit(self, rec):
        f = self.cur.logf if self.cur is not None else self.other
        if f is None:
            return
        t = EPOCH + self.clock() - 1000.0
        f.write("%s,%03d sbhelper %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)), int(t * 1000) % 1000,
                                              rec.levelname, rec.getMessage()))


def vt_of(stamp):
    """Virtual seconds of a log line's timestamp."""
    return calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S")) + int(stamp[20:23]) / 1000.0 - EPOCH + 1000.0


# -- the call: the phone line and the Saturn's own modem --

class Call:
    """One seat's call: an emu/modemline.py ModemLine between its Saturn's modem and its helper. Pushes come in time
    order per direction; frames are formed up to a horizon and their arrivals scheduled as events."""

    def __init__(self, sim, bps, owd, to_helper, to_saturn, direct=False):
        sys.path.insert(0, str(SWB / "emu"))
        from modemline import ModemLine
        self.sim, self.line = sim, ModemLine(bps, owd)
        self.to_helper, self.to_saturn = to_helper, to_saturn
        self.direct = direct            # a Beetle: its arrivals are booked as they are formed, before its field runs
        self.poll, self.poll_phase = None, 0.0
        self.last_down = 0.0
        self.chase = {}

    def lookahead(self):
        """The least time from a push to its arrival: one byte's frame and the one-way delay."""
        return (1 + self.line.H) * 8.0 / self.line.bps + self.line.owd

    def push(self, d, data, now):
        self.line.push(d, data, now)

    def form(self, d, horizon, chase=True):
        """chase: a push made from an event; bytes left behind a busy line are formed by an event when it frees.
        A Beetle's own pushes (its field's bytes) are formed at its next field instead."""
        self.line.form(horizon)
        buf = self.line.dirs[d]["buf"]
        if chase and buf:
            t = max(self.line.dirs[d]["busy"], buf[0][0])
            if self.chase.get(d) != t:
                self.chase[d] = t
                self.sim.ev.at(t, self.form, d, t)
        air = self.line.dirs[d]["air"]
        while air:
            t, frame = air.popleft()
            if d == "up":
                if self.poll:               # the daemon's serial reader wakes every poll s (deliver=rig)
                    t = self.poll_phase + math.ceil((t - self.poll_phase) / self.poll) * self.poll
                self.sim.ev.at(t, self.to_helper, frame)
                continue
            t = self.last_down = max(t, self.last_down)
            if self.direct:
                self.to_saturn(t, frame)
            else:
                self.sim.ev.at(t, self.to_saturn, frame)

    def set(self, bps, owd):
        self.line.bps, self.line.owd = bps, owd


def parse_line(s):
    bps, _, ms = s.partition(",")
    return float(bps), float(ms or 0) / 1000.0


# -- a helper: the real code, driven as helper/sbhelper.py's Server.step drives it --

class SimHelper:
    def __init__(self, sim, name, n):
        tl, sb = sim.tl, sim.sb
        self.sim, self.name, self.sb = sim, name, sb
        self.dir = sim.out / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.logf = open(self.dir / "sbhelper.log", "w", buffering=1 << 16)
        self.sock = DelaySock(sim, self, tl.Sock, "198.51.100.%d" % n, "192.168.%d.%d" % (n, 10 + n), 20011)
        sim.log.cur = self
        self.L = l = sb.Links(port=20011, clock=sim.clock, wall=sim.wall, broadcast_ports=(20011, 20012, 20013),
                              lobby=True, udp=self.sock, mm_sync=True, matchmaker=sim.mm, stun=None)
        l.stun_host = None
        l.ext = (self.sock.pub, 20011)
        l.sock, l.name = self.sock, name
        pf = self.dir / "netlink_player.txt"
        pf.write_text(name + "\n")
        self.H = sb.Helper(str(pf), links=l, clock=sim.clock)
        self.C = sb.Companion(self.H)
        l.ls = sb.Lockstep(l)
        l.ls.deliver = self.to_saturn
        l.set_local(name=name, game=0, title="SATURN ONLINE", where=sb.W_SWITCHBOARD)
        l.set_present(True)
        sim.log.cur = None
        self.call = None                # the seat's Call once its console plays
        self.call_in = bytearray()
        self.timer = None
        self.waking = False
        self.wake()

    def to_saturn(self, data):
        if self.call is None:
            return False
        if self.sim.trace is not None:
            self.sim.trace.append((round(self.sim.clock() - 1000.0, 4), self.name, "down", bytes(data).hex()))
        self.call.push("down", data, self.sim.clock())
        self.call.form("down", self.sim.clock())
        return True

    def from_call(self, data):
        if self.sim.trace is not None:
            self.sim.trace.append((round(self.sim.clock() - 1000.0, 4), self.name, "up", bytes(data).hex()))
        self.call_in += data
        self.wake_soon()

    def wake_soon(self):
        """Inputs that arrive at one instant are read together, as a woken Server reads all its sockets hold."""
        if not self.waking:
            self.waking = True
            self.sim.ev.at(self.sim.clock(), self._woken)

    def _woken(self):
        self.waking = False
        self.wake()

    def wake(self):
        sim, l = self.sim, self.L
        sim.log.cur = self
        try:
            l._events()
            l.on_readable(l.udp)
            if self.call_in:
                data = bytes(self.call_in)
                self.call_in.clear()
                if l.ls.active:
                    l.ls.from_saturn(data)
            l.tick()
            self.H.tick()
            l._events()
            dues = [d for d in (l.next_due(), self.H.next_due()) if d is not None]
        finally:
            sim.log.cur = None
        if dues:
            t = sim.clock() + max(min(dues), 0.0005)
            if self.timer is None or t < self.timer - 1e-9 or self.timer <= sim.clock():
                self.timer = t
                sim.ev.at(t, self._timer, t)

    def _timer(self, t):
        if self.timer == t:
            self.timer = None
            self.wake()

    def act(self, **req):
        self.sim.log.cur = self
        try:
            return self.C.act(req)
        finally:
            self.sim.log.cur = None
            self.wake()

    def state(self):
        self.sim.log.cur = self
        try:
            return self.C.state()[0]
        finally:
            self.sim.log.cur = None


class DelaySock:
    """test_lobby's Sock, with each datagram delivered `sim.peer_s` later and its receiver woken."""

    def __init__(self, sim, owner, base, pub, lan, port):
        self.sim, self.owner = sim, owner
        self.s = base(sim.net, pub, lan, port)
        self.s.owner = owner
        self.pub, self.port, self.lan, self.inbox = self.s.pub, port, self.s.lan, self.s.inbox

    def sendto(self, data, addr):
        self.sim.ev.at(self.sim.clock() + self.sim.peer_s, self._deliver, bytes(data), tuple(addr))

    def _deliver(self, data, addr):
        before = {n: len(n.inbox) for n in self.sim.net.nodes}
        self.sim.net.deliver(self.s, data, addr)
        for n in self.sim.net.nodes:
            if len(n.inbox) > before.get(n, 0):
                n.owner.wake_soon()

    def recvfrom(self, n):
        return self.s.recvfrom(n)

    def getsockname(self):
        return self.s.getsockname()

    def close(self):
        self.s.close()


# -- a bot: rig/hookbot.py's HookConsole, its play loop as events --

class SimBot:
    def __init__(self, sim, helper, seat, seats, width, game):
        import hookbot
        self.sim, self.helper, self.seat, self.game = sim, helper, seat, game
        self.h = hookbot.HookConsole(None, seats, width)
        self.h.line = self            # its send_pkt pushes here
        self.hb = hookbot
        self.call = None
        self.t0 = self.k = 0
        self.cur_pad, self.next_ask, self.mode_from = 0, 0.0, 0

    # HookConsole.send_pkt calls line.push("up", pkt, time.monotonic())
    def push(self, d, data, _now):
        now = self.sim.clock()
        self.call.push("up", data, now)
        self.call.form("up", now)

    def arrive(self, data):
        self.h.uart.arrive(data, self.sim.clock())

    def start(self, call, phase=0.0):
        self.call = call
        self.t0, self.k = self.sim.clock() + phase, 0
        self.sim.ev.at(self.t0, self.field)

    def field(self):
        h, now = self.h, self.sim.clock()
        self.cur_pad = pad = self.game.bot_pad(self, h.run)
        h.rx(now)
        if h.rx_next <= h.run:
            h.stalls += 1
            h.lo = 0
            h.send_up(pad, self.hb.STALL)
            h.waited = True
            self.next_ask = now + (0.5 if h.v2 else 0.03)
            self.sim.ev.at(now + self.hb.POLL_S, self.poll)
            return
        self.finish()

    def poll(self):
        h, now = self.h, self.sim.clock()
        h.rx(now)
        if h.rx_next > h.run:
            if h.v2:
                h.send_pkt(h.run, h.up_pad, 0)
            self.finish()
            return
        if now >= self.next_ask:
            self.next_ask = now + (0.5 if h.v2 else 0.03)
            h.send_up(self.cur_pad, self.hb.STALL)
        self.sim.ev.at(now + self.hb.POLL_S, self.poll)

    def finish(self):
        h, now, pad = self.h, self.sim.clock(), self.cur_pad
        h.lo = min(h.lo, h.rx_next - h.run)
        if not h.v2 or (h.up_run != h.run and (h.every or not h.run or pad != h.up_pad or not h.run % self.hb.UPK or
                                               h.waited or h.rx_next <= h.run)):
            h.send_up(pad, 0)
        h.run += 1
        self.k = max(self.k + 1, int((now - self.t0) / FIELD_S) + 1)
        self.sim.ev.at(self.t0 + self.k * FIELD_S, self.field)

    def counts(self):
        return dict(self.h.counts(), overruns=self.h.uart.overruns)


# -- a Beetle console: rig/simprobe.py stepped one field per request --

class SimBeetle:
    AHEAD = 1.25                        # bytes up to this many of the last field's lengths go in: the worker's modem
                                        # holds any past the field's real end

    def __init__(self, sim, d, index, game, deliver):
        self.sim, self.index, self.game, self.deliver = sim, index, game, deliver
        self.helper, self.seat = None, index
        self.dir = d / "beetle"
        self.dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, SIM_BIOS=str(KIT / "local/bios"), SIM_OUTPUT=str(self.dir), SIM_ROLE="sat",
                   SIM_CACHE="full", SIM_RX_CAPACITY="16", SIM_RIG=str(HERE / "simmodem"), KIT_RIG=str(KIT),
                   SIM_CORE=SIM_CORE, PYTHONDONTWRITEBYTECODE="1")
        self.p = subprocess.Popen([str(KIT / ".venv/bin/python"), str(HERE / "simprobe.py"), str(game.disc)], cwd=KIT,
                                  env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=open(self.dir / "worker-stderr.log", "w"), text=True, bufsize=1)
        self.ready = False
        self.call = None
        self.seeds = None
        self.armed, self.arm_patch, self.armed_at = False, None, 0
        self.driver = game.driver(self)
        self.c = None                   # virtual time at the end of the last field run
        self.tick = 0                   # its CPU ticks then
        self.hz = 28636360.0
        self.F = FIELD_S
        self.fields = 0
        self.run = -1
        self.char = char_s(SB_DIV)      # the call's DTE rate, as the switchboard leaves it
        self.next_u = 0.0               # the Saturn's modem: when it may hand the UART its next byte
        self.uart_q = collections.deque()   # (time the modem hands it over, byte)
        self.arrived = collections.deque()  # deliver=rig: (arrival at the modem, byte)
        self.dl_next = 0.0
        self.overruns = self.clamped = 0
        self.F_range = (1.0, 0.0)
        self.ov_log = []                # (virtual s, hook run, bytes lost in that field)
        self.up_bytes = 0
        self.debug_peek = [["dbg", os.environ["SIMTIME_PEEK"].split(":")[0], int(os.environ["SIMTIME_PEEK"].split(":")[1])]] \
            if os.environ.get("SIMTIME_PEEK") else []
        self.shot_every = int(os.environ.get("SIMTIME_SHOTS", "0")) or None
        self.shot_at = self.shot_every
        # SIMTIME_SHOT_RUNS=R,...: a screenshot and SIMTIME_RUN_PEEK=ADDR:N,... when the hook's run first reaches each R,
        # so every console's frames and RAM can be compared at the same run
        self.shot_runs = sorted(int(x) for x in os.environ.get("SIMTIME_SHOT_RUNS", "").split(",") if x)
        self.run_peek = [["rp%d" % i, a, int(n)] for i, (a, n) in
                         enumerate(x.split(":") for x in os.environ.get("SIMTIME_RUN_PEEK", "").split(",") if x)]
        self.run_log, self.run_shot = [], None

    def wait_ready(self):
        for line in self.p.stdout:
            if line.startswith("READY"):
                self.ready = True
                return
        raise RuntimeError("simprobe exited: %s" % (self.dir / "worker-stderr.log"))

    def start(self, call, seeds, phase=0.0):
        self.call, self.seeds = call, seeds
        self.c = self.sim.clock() + phase

    def arrive(self, now, data):
        """Bytes off the line at the Saturn's modem at `now` (booked when the line forms their frame)."""
        if self.deliver == "rig":
            self.arrived.extend((now, b) for b in data)
            return
        for b in data:
            u = max(now, self.next_u)
            self.uart_q.append((u, b))
            self.next_u = u + self.char

    def _to_ticks(self, t):
        return self.tick + int(round((t - self.c) * self.hz))

    def send(self):
        """Run one field from self.c: the bytes the modem hands the UART in it, the seat's pad, the seed once."""
        end = self.c + self.F * self.AHEAD
        inc = []
        if self.deliver == "rig":
            # emu/dlink.py's step: what has reached the modem by the field's start, from max(start, last due) on,
            # at most two fields' worth
            t = max(self.c, self.dl_next)
            n = max(0, int((self.c + 2 * self.F - t) / self.char))
            k = 0
            while self.arrived and self.arrived[0][0] <= self.c and k < n:
                inc.append([self._to_ticks(t + k * self.char), self.arrived.popleft()[1]])
                k += 1
            if k:
                self.dl_next = t + k * self.char
        else:
            while self.uart_q and self.uart_q[0][0] < end:
                u, b = self.uart_q.popleft()
                if u < self.c:
                    self.clamped += 1
                    u = self.c
                inc.append([self._to_ticks(u), b])
        # the driver starts with the hook in RAM (rig/lsroom.py starts it at GO, past the BIOS)
        req = dict(frames=1, buttons=self.driver() if self.armed else [], peek=self.game.peeks() + self.debug_peek)
        if inc:
            req["incoming"] = inc
        if self.fields == 0:
            req["modem_set"] = dict({"div": [SB_DIV, 0], "connected": True}, **getattr(self.game, "boot_modem", {}))
        if self.shot_at is not None and self.fields >= self.shot_at:
            req["shot"] = "f%06d.png" % self.fields
            self.shot_at = self.fields + self.shot_every
        if self.armed and self.shot_runs and self.run >= self.shot_runs[0]:
            r = self.shot_runs.pop(0)
            req["shot"], self.run_shot = "r%06d.png" % r, r
            req["peek"] = req["peek"] + self.run_peek
        if self.arm_patch:
            req["patch"], self.arm_patch = self.arm_patch, None
            self.armed, self.armed_at = True, self.fields
            if getattr(self.game, "boot_modem", None):
                req["modem_set"] = {"absent": False}
        self.p.stdin.write(json.dumps(req) + "\n")

    def collect(self):
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("simprobe exited: %s" % (self.dir / "worker-stderr.log"))
            if line.startswith("OK "):
                break
            if line.startswith("ERROR"):
                raise RuntimeError(line.strip())
        r = json.loads(line[3:])
        t0, tick0, hz = self.c, self.tick, self.hz
        self.hz = float(r.get("hz") or self.hz)
        self.tick = int(r["clock"])
        self.F = (self.tick - tick0) / hz
        self.c = t0 + self.F
        self.F_range = (min(self.F_range[0], self.F), max(self.F_range[1], self.F))
        self.fields += 1
        ov = r.get("overrun", 0)
        if ov > self.overruns:
            self.ov_log.append((round(self.c - 1000.0, 3), self.run, ov - self.overruns))
        self.overruns = ov
        mem = r.get("mem") or {}
        if self.run_shot is not None:
            self.run_log.append(dict(want=self.run_shot, field=self.fields, run=self.game.run_of(mem),
                                     mem={k: mem.get(k) for k, _, _ in self.run_peek}))
            self.run_shot = None
        if not self.armed:
            self.arm_patch = self.game.arm(mem, self.seeds)
        self.run = self.game.run_of(mem) if self.armed else -1
        if "dbg" in mem and self.sim.trace is not None:
            self.sim.trace.append((round(self.c - 1000.0, 4), self.helper.name, "peek", mem["dbg"]))
        sent = r.get("sent") or []
        if sent:
            by_t = collections.OrderedDict()
            for due, b in sent:
                t = self.c if self.deliver == "rig" else t0 + (int(due) - tick0) / hz
                by_t.setdefault(t, bytearray()).append(b)
            for t, data in by_t.items():
                self.call.push("up", bytes(data), t)
                self.up_bytes += len(data)
        self.call.form("up", self.c, chase=False)

    def close(self):
        try:
            self.p.stdin.write(json.dumps({"quit": True}) + "\n")
            self.p.stdin.flush()
            self.p.wait(10)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            self.p.kill()


# -- the room and the run --

class Sim:
    def __init__(self, out, game, seats, beetles, lines, seed, helper=None, deliver="exact", peer_ms=0.5,
                 settle=0.0, phases=True, cap=1200.0, mixed=None):
        self.out = Path(out).resolve()
        if self.out.exists():
            shutil.rmtree(self.out)
        self.out.mkdir(parents=True)
        self.tl = load_sb(helper)
        self.sb = self.tl.sb
        self.seats, self.nbeetle = seats, min(beetles, seats)
        self.lines, self.settle, self.phases, self.cap = lines, settle, phases, cap
        self.mixed = mixed                  # ports (1-based) whose line changes after the first phase; None: all
        self.seed, self.deliver, self.peer_s = seed, deliver, peer_ms / 1000.0
        rng = random.Random(seed)
        random.seed(seed)
        self.sb.os.urandom = lambda n: bytes(rng.getrandbits(8) for _ in range(n))
        self.clock = Clock()
        self.wall = lambda: 1.7e9 + self.clock.t
        self.ev = Events(self.clock)
        self.log = LogRouter(self.clock)
        self.log.other = open(self.out / "sim.log", "w", buffering=1)
        lg = logging.getLogger("sbhelper")
        lg.handlers[:] = [self.log]
        lg.setLevel(logging.INFO)
        lg.propagate = False
        self.net = self.tl.Net()
        self.mm = self.tl.LocalMM(self.clock)
        self.game = GAMES[game](self)
        self.helpers, self.consoles, self.calls, self.beetles = [], [], [], []
        self.t_end = None
        # SIMTIME_TRACE=1: every call's bytes at its helper, and SIMTIME_PEEK=ADDR:N of each Beetle's RAM every field
        self.trace = [] if os.environ.get("SIMTIME_TRACE") else None
        self.meta = dict(game=game, seats=seats, beetles=self.nbeetle, lines=lines, seed=seed, deliver=deliver,
                         peer_ms=peer_ms, settle=settle, phases_offset=phases, mixed=mixed,
                         helper=str(helper or "this checkout"),
                         out=str(self.out), phases=[])

    def say(self, *a):
        line = "%8.2f %s" % (self.clock() - 1000.0, " ".join(str(x) for x in a))
        print(line, flush=True)
        self.log.other.write(line + "\n")

    def advance(self, secs):
        self.ev.run_until(self.clock() + secs)

    def until(self, cond, secs, what):
        end = self.clock() + secs
        while self.clock() < end:
            self.advance(0.25)
            if cond():
                return
        raise SystemExit("sim: %s: not within %.0f s" % (what, secs))

    def names(self):
        """rig/lsroom.py's: the Beetle consoles SAT1.., then the bots, numbered on."""
        return ["SAT%d" % (i + 1) if i < self.nbeetle else "BOT%d" % (i + 1) for i in range(self.seats)]

    def setup_room(self):
        """The lobby and the room as lsroom.py makes them: every helper linked, SAT1 creates the room and picks the
        game, the rest join in order, SAT1 starts; each console is then on the game's switchboard, and says GO."""
        sb, g = self.sb, self.game
        got = sb.read_disc(str(g.sbdisc)) if g.sbdisc.exists() else None
        gid, title = got or (0x7AC60B37 if g.key == "dt" else 0x35F3A276, g.title)
        for i, n in enumerate(self.names()):
            self.helpers.append(SimHelper(self, n, i + 1))
            self.advance(1.0)
        hs = self.helpers
        linked = lambda h: {p.name for p in h.L.peers.values() if p.state == "linked"}
        self.until(lambda: all(linked(h) >= {x.name for x in hs} - {h.name} for h in hs), 120, "every helper linked")
        rows = [(gid, title)]
        for h in hs:
            h.L.games_source = lambda: (2, rows, False)
            h.H.client_games = {gid: title}
            h.L.rooms_client = True
            h.L._info_all()
            for p in h.L.peers.values():
                p.games_asked = 0
        self.advance(sb.GAMES_ASK_S + 2)
        host = hs[0]
        assert host.act(op="create")[1].get("ok"), "create"
        assert host.act(op="game", game="%08x" % gid)[1].get("ok"), "game"
        self.advance(2.5)
        for h in hs[1:]:
            self.until(lambda: h.state()["rooms"], 20, "%s sees the room" % h.name)
            assert h.act(op="join", room=h.state()["rooms"][0]["id"])[1].get("ok"), "join"
            self.advance(0.5)
        self.until(lambda: len(host.L.rooms.room().members) == len(hs), 20, "everyone in the room")
        seats = [s.get("name") for s in host.state()["room"]["seats"]]
        self.say("seats:", " ".join("P%d %s" % (i + 1, n) for i, n in enumerate(seats) if n))
        rep = host.act(op="start")[1]
        assert rep.get("ok"), "start: %r" % (rep,)
        for h in hs:
            self.log.cur = h
            h.L.set_local(game=gid, where=sb.W_SWITCHBOARD, title=title)
            self.log.cur = None
            h.wake()
        self.until(lambda: all(h.L.ls.pending for h in hs), 30, "every helper has its START")
        for h in hs:
            self.log.cur = h
            assert h.L.ls.go(gid), h.name
            self.log.cur = None
            h.wake()
        sid = hs[0].L.ls.sid
        self.sid = "%08X" % sid
        self.say("session %s: every helper took GO" % self.sid)
        return sid

    def measure_from(self, t):
        """The phases start here: each line model in turn for its seconds; the run ends after the last."""
        t += self.settle
        for k, (ln, secs) in enumerate(self.lines):
            self.meta["phases"].append(dict(line=ln, t0=t, t1=t + secs))
            if k:
                self.ev.at(t, self._set_line, ln)
            t += secs
        self.t_end = t
        self.say("measuring from %.1f to %.1f" % (self.meta["phases"][0]["t0"] - 1000, t - 1000))

    def run(self):
        wall0 = time.time()
        g = self.game
        names = self.names()
        try:
            pre = [SimBeetle(self, self.out / names[i], i, g, self.deliver) for i in range(self.nbeetle)]
            sid = self.setup_room()                         # the cores load meanwhile
            for b in pre:
                b.wait_ready()
            t_go = self.clock()
            wall_go = time.time()
            seeds = g.seeds(sid, self.seats)
            bps, owd = parse_line(self.lines[0][0])
            for i, h in enumerate(self.helpers):
                port = h.L.ls.seat
                if i < self.nbeetle:
                    c = pre[i]
                    c.helper, c.seat, c.seeds = h, port, seeds
                else:
                    c = SimBot(self, h, port, self.seats, g.width, g)
                call = Call(self, bps, owd, h.from_call, c.arrive, direct=i < self.nbeetle)
                if self.deliver == "rig" and i < self.nbeetle:
                    call.poll, call.poll_phase = DAEMON_POLL_S, t_go + (i * 0.381966) % 1.0 * DAEMON_POLL_S
                h.call = call
                self.calls.append(call)
                self.consoles.append(c)
                phase = (i * 0.6180339887) % 1.0 * FIELD_S if self.phases else 0.0
                if i < self.nbeetle:
                    c.start(call, seeds, phase)
                    self.beetles.append(c)
                else:
                    c.start(call, phase)
            self.say("consoles start: %d Beetle, %d bots, line %s" % (self.nbeetle, self.seats - self.nbeetle,
                                                                        self.lines[0][0]))
            self.meta.update(t_go=t_go, sid=self.sid, ports={h.name: h.L.ls.seat for h in self.helpers})
            g.start(t_go)
            self._loop(t_go + self.cap)
            self.meta["wall_s"] = time.time() - wall0
            self.meta["wall_session_s"] = time.time() - wall_go
            self.meta["session_s"] = self.clock() - t_go
        finally:
            self.meta["consoles"] = {}
            for h, c in zip(self.helpers, self.consoles):
                if isinstance(c, SimBeetle):
                    self.meta["consoles"][h.name] = dict(kind="beetle", fields=c.fields, run=c.run,
                                                         uart_overruns=c.overruns, clamped=c.clamped,
                                                         field_ms=[round(x * 1000, 3) for x in c.F_range],
                                                         overrun_fields=c.ov_log[:200], run_log=c.run_log)
                else:
                    self.meta["consoles"][h.name] = dict(kind="bot", **c.counts())
            for b in self.beetles:
                b.close()
            for h in self.helpers:
                h.logf.flush()
            (self.out / "meta.json").write_text(json.dumps(self.meta, indent=1))
            if self.trace is not None:
                (self.out / "trace.json").write_text(json.dumps(self.trace))

    def _set_line(self, ln):
        bps, owd = parse_line(ln)
        moved = []
        for h in self.helpers:
            if self.mixed is None or h.L.ls.seat + 1 in self.mixed:
                h.call.set(bps, owd)
                moved.append(h.name)
        self.say("lines now", ln, "for", ",".join(moved))

    def _loop(self, cap):
        """Each step runs every Beetle whose next field needs nothing the event queue has not reached, then the queue
        up to where the Beetles' new bytes could first arrive; the line's least latency is the lookahead."""
        bs = self.beetles
        last_say, forced = self.clock(), 0
        while self.clock() < (self.t_end or cap):
            end = self.t_end or cap
            look = min(c.lookahead() for c in self.calls)
            p = self.clock()
            ready = [b for b in bs if b.c + b.F * b.AHEAD <= p + look + 1e-9]
            if bs and not ready:
                ready = [min(bs, key=lambda b: b.c)]
                forced += 1
            for b in ready:
                b.send()
            for b in ready:
                b.p.stdin.flush()
            self.ev.run_until(min(min([b.c for b in bs] or [end]) + look, end))
            for b in ready:
                b.collect()
            self.game.tick()
            if self.clock() - last_say >= 30:
                last_say = self.clock()
                self.say("runs", " ".join("%s:%d" % (b.helper.name, b.run) for b in bs))
                for h in self.helpers:
                    h.logf.flush()
        if self.t_end is None:
            self.say("never reached the measured phase within %.0f s" % self.cap)
        self.meta["forced_steps"] = forced


# -- the report: every helper's own 10 s lines (rig/bomb10.py's parser) --

def report(out, quiet=False):
    import bomb10
    out = Path(out)
    meta = json.loads((out / "meta.json").read_text())
    sid = meta.get("sid")
    host = None
    summary = dict(meta=meta, seats={})
    for name in meta["ports"]:
        text = (out / name / "sbhelper.log").read_text(errors="replace")
        rows = bomb10.parse(text, sid)
        dg = bomb10.digests(text, sid)
        s = summary["seats"][name] = dict(digest=dg[-1] if dg else None, phases={}, sim=meta["consoles"].get(name))
        for k, ph in enumerate(meta["phases"]):
            sel = [r for r in rows if ph["t0"] <= vt_of(r["t"]) <= ph["t1"] + 0.5]
            if len(sel) < 2:
                continue
            a, b = sel[0], sel[-1]
            row = dict(line=ph["line"], fps_med=statistics.median(r["fps"] for r in sel[1:]),
                       fps_min=min(r["fps"] for r in sel[1:]),
                       down_med=statistics.median(r["down"] for r in sel[1:]), down_max=max(r["down"] for r in sel[1:]),
                       up_med=statistics.median(r["up"] for r in sel[1:]),
                       delay="%d-%d" % (min(r["delay"] for r in sel), max(r["delay"] for r in sel)),
                       delay_med=statistics.median(r["delay"] for r in sel), delay_end=b["delay"],
                       stalls=b["stalls"] - a["stalls"], rx=b["rx"] - a["rx"], gobacks=b["goback"] - a["goback"],
                       rtt=b["rtt"], hook=b["hook"], frames=b["frame"] - a["frame"], secs=len(sel) * 10 - 10)
            dm = [int(x) for x in __import__("re").findall(r"desyncs (\d+)", b["rest"])]
            if dm:
                row["desyncs"] = dm[-1]
                host = name
            s["phases"][str(k)] = row
    (out / "report.json").write_text(json.dumps(summary, indent=1))
    if not quiet:
        print_report(summary)
    return summary


def print_report(summary):
    m = summary["meta"]
    print("%s: %s, %d seats (%d Beetle), session %s, deliver %s, seed %d; whole run %.0f wall s, session %.0f "
          "virtual s" % (Path(m.get("out", "")).name or "run", m["game"], m["seats"], m["beetles"], m.get("sid"),
                         m["deliver"], m["seed"], m.get("wall_s", 0), m.get("session_s", 0)))
    for k, ph in enumerate(m["phases"]):
        print("\nphase %d, line %s (%.0f s): console  fps(med/min)  down B/s(med/max)  up B/s  delay(range,med)  "
              "stalls  rx errors  go-backs  round trip  hook  | sim: UART overruns, clamps" % (
                  k, ph["line"], ph["t1"] - ph["t0"]))
        for name, s in summary["seats"].items():
            r = s["phases"].get(str(k))
            if not r:
                continue
            sm = s.get("sim") or {}
            print("  %-6s %3s/%-3s  %5s/%-5s  %4s  %6s,%-4s %6d %6d %6d  %8s  %s%s  | %s, %s" % (
                name, r["fps_med"], r["fps_min"], r["down_med"], r["down_max"], r["up_med"], r["delay"],
                r["delay_med"], r["stalls"], r["rx"], r["gobacks"], r["rtt"], r["hook"],
                "  desyncs %d" % r["desyncs"] if "desyncs" in r else "",
                sm.get("uart_overruns", sm.get("overruns", "-")), sm.get("clamped", "-")))
    print("\ndigests:", json.dumps({n: s["digest"] for n, s in summary["seats"].items()}))


# -- sim against a real-time run --

TOL = (("fps_med", "frames/s (median)", lambda rt: 2.0),
       ("delay_top", "delay, frames (most)", lambda rt: 1.0),
       ("down_med", "down B/s (median)", lambda rt: max(10.0, 0.10 * rt)),
       ("up_med", "up B/s (median)", lambda rt: max(10.0, 0.10 * rt)),
       ("rx10", "rx errors / 10 min", lambda rt: max(5.0, 0.5 * rt)),
       ("gb10", "go-backs / 10 min", lambda rt: max(5.0, 0.5 * rt)),
       ("desyncs", "desyncs", lambda rt: 0.0))


def _ref(path):
    """A real-time run (rig/bomb10.py or rig/lsroom.py OUT): {port: (name, kind, {phase index: row})}."""
    import re
    path = Path(path)
    rep = json.loads((path / "report.json").read_text())
    seats = rep.get("seats", rep)
    line = next(l for l in (path / "bench.log").read_text().splitlines() if " seats: " in l)
    ports = dict((n, int(p[1:]) - 1) for p, n in re.findall(r"(P\d+) (\S+)", line) if n != "None")
    out = {}
    for name, s in seats.items():
        if name not in ports:
            continue
        kind = "MiSTer" if name == "R11" else "bot" if name.startswith("BOT") else "beetle"
        out[ports[name]] = (name, kind, dict((int(k[1:]) - 1, v) for k, v in s["phases"].items()))
    return out


def _sim(path):
    rep = json.loads((Path(path) / "report.json").read_text())
    m = rep["meta"]
    out = {}
    for name, s in rep["seats"].items():
        out[m["ports"][name]] = (name, (s.get("sim") or {}).get("kind", "?"), dict((int(k), v) for k, v in s["phases"].items()))
    return out, m


def _metric(row, key):
    if key in ("rx10", "gb10"):
        secs = row.get("secs") or 1
        return 600.0 * row["rx" if key == "rx10" else "gobacks"] / secs
    if key == "delay_top":
        return int(row["delay"].split("-")[1])
    return row.get(key)


def compare(sim_out, ref, quiet=False):
    """Sim against real time, per phase and seat kind (Beetle, bot): each metric's median over that kind's seats."""
    sim, m = _sim(sim_out)
    rt = _ref(ref)
    lines = m["lines"]
    rows = []
    for k, (ln, secs) in enumerate(lines):
        for kind in ("beetle", "bot"):
            sp = [v[2][k] for p, v in sim.items() if v[1] == kind and k in v[2]]
            rp = [v[2][k] for p, v in rt.items() if v[1] == kind and k in v[2]]
            if not sp or not rp:
                continue
            for key, label, tol in TOL:
                sv = [x for x in (_metric(r, key) for r in sp) if x is not None]
                rv = [x for x in (_metric(r, key) for r in rp) if x is not None]
                if not sv or not rv:
                    continue
                a, b = statistics.median(rv), statistics.median(sv)
                rows.append(dict(phase=k, line=ln if not m.get("mixed") or not k else "%s (seats %s)" % (
                    ln, ",".join(map(str, m["mixed"]))), kind=kind, metric=label, rt=round(a, 1), sim=round(b, 1),
                    tol=round(tol(a), 1), ok=abs(a - b) <= tol(a) + 1e-9))
    if not quiet:
        print("%s against %s (deliver %s)" % (Path(sim_out).name, ref, m["deliver"]))
        print("  %-5s %-22s %-7s %-24s %9s %9s %7s  %s" % ("phase", "link model", "seats", "metric", "real-time",
                                                           "sim", "+-tol", "agree"))
        for r in rows:
            print("  %-5s %-22s %-7s %-24s %9s %9s %7s  %s" % (r["phase"], r["line"], r["kind"], r["metric"], r["rt"],
                                                               r["sim"], r["tol"], "yes" if r["ok"] else "NO"))
    return rows


# -- commands --

def build_discs():
    """Both hooks built in this checkout; Death Tank's plain disc (its stock image, that hook, the system IP). Bomberman
    boots its stock image (SIMTIME_BOMB_STOCK) and gets the hook in RAM."""
    for d in ("death-tank", "bomberman"):
        subprocess.run([str(SWB / "patches" / d / "build.sh")], check=True, stdout=subprocess.DEVNULL)
    src = Path(os.environ.get("DT_SRC", "/tmp/dt/src/Duke Nukem 3D (USA).cue"))
    out = DISCS / "dt"
    subprocess.run(["/usr/bin/python3", "-I", str(SWB / "patches" / "death-tank" / "mkdt.py"), str(src), str(out),
                    "--name", "SIMDT", "--plain", "--hook", str(SWB / "patches" / "death-tank" / "build" / "hook.bin")],
                   check=True)


def one(out, game, seats, beetles, line, secs, line2=None, secs2=0, seed=1, helper=None, deliver="exact",
        settle=0.0, quiet=False, mixed=None):
    lines = [(line, secs)] + ([(line2, secs2)] if line2 and secs2 else [])
    Sim(out, game, seats, beetles, lines, seed, helper, deliver, settle=settle, mixed=mixed).run()
    return report(out, quiet)


QUICK = dict(game="dt", seats=3, beetles=2, line="14400,15", secs=60, settle=30.0)
FULL = [
    ("dt2", dict(game="dt", seats=2, beetles=2, line="14400,15", secs=600)),
    ("dt7", dict(game="dt", seats=7, beetles=2, line="14400,15", secs=600, line2="14400,60", secs2=480,
                 mixed=[2, 4, 7])),
    ("bomb2", dict(game="bomb", seats=2, beetles=2, line="14400,15", secs=240, line2="14400,60", secs2=240)),
    ("bomb10", dict(game="bomb", seats=10, beetles=2, line="14400,15", secs=600, line2="14400,60", secs2=480,
                    mixed=[2, 3, 6, 9], floor=45)),       # ten bombers' battle runs 46-50 frames/s offline
]


def verdict(summary, floor=55):
    """The gate: every seat holds the same bundles, no desync, the room at game pace (floor frames/s). [] passes."""
    bad = []
    seats = summary["seats"]
    dg = {s["digest"][1] if s["digest"] else None for s in seats.values()}
    if len(dg) != 1 or None in dg:
        bad.append("bundle digests differ or are missing: %s" % sorted(map(str, dg)))
    for name, s in seats.items():
        for k, r in s["phases"].items():
            if r.get("desyncs"):
                bad.append("%s phase %s (%s): %d desyncs" % (name, k, r["line"], r["desyncs"]))
            if r["fps_med"] < floor:
                bad.append("%s phase %s (%s): %s frames/s" % (name, k, r["line"], r["fps_med"]))
    if not any(s["phases"] for s in seats.values()):
        bad.append("no measured phase")
    return bad


def matrix(rows):
    """One line per run, phase and seat kind, each with its link model."""
    print("\n%-8s %-5s %-22s %-6s %5s %6s %7s %6s %7s %10s %6s  %s" % (
        "run", "phase", "link model", "seats", "fps", "delay", "down/s", "up/s", "rx/10m", "goback/10m", "desync",
        "wall s (x real time)"))
    for name, summ in rows:
        m = summ["meta"]
        speed = "%.0f (x%.1f)" % (m.get("wall_s", 0), m.get("session_s", 0) / max(1e-6, m.get("wall_session_s", 1)))
        for k, (ln, secs) in enumerate(m["lines"]):
            for kind in ("beetle", "bot"):
                ph = [s["phases"][str(k)] for s in summ["seats"].values()
                      if str(k) in s["phases"] and (s.get("sim") or {}).get("kind") == kind]
                if not ph:
                    continue
                med = lambda f: statistics.median(f(r) for r in ph)
                link = ln if not (k and m.get("mixed")) else "%s seats %s" % (ln, ",".join(map(str, m["mixed"])))
                print("%-8s %-5d %-22s %-6s %5.0f %6s %7.0f %6.0f %7.1f %10.1f %6s  %s" % (
                    name, k, link, kind, med(lambda r: r["fps_med"]), ph[0]["delay"], med(lambda r: r["down_med"]),
                    med(lambda r: r["up_med"]), med(lambda r: 600.0 * r["rx"] / max(1, r["secs"])),
                    med(lambda r: 600.0 * r["gobacks"] / max(1, r["secs"])),
                    max([r.get("desyncs", 0) for s in summ["seats"].values() for r in s["phases"].values()]), speed))


def main():
    if os.environ.get("PYTHONHASHSEED") != "0":       # set iteration order is part of what a run does
        os.execve(sys.executable, [sys.executable] + sys.argv, dict(os.environ, PYTHONHASHSEED="0"))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("quick", "full", "run", "report", "discs", "compare"))
    ap.add_argument("out", nargs="?")
    ap.add_argument("ref", nargs="?", help="compare: a real-time run's OUT (rig/bomb10.py or rig/lsroom.py)")
    ap.add_argument("--game", default="dt")
    ap.add_argument("--seats", type=int, default=2)
    ap.add_argument("--beetles", type=int, default=2)
    ap.add_argument("--line", default="14400,15")
    ap.add_argument("--secs", type=float, default=300)
    ap.add_argument("--line2")
    ap.add_argument("--secs2", type=float, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--helper", help="the sbhelper.py under test (default this checkout's)")
    ap.add_argument("--deliver", default="exact", choices=("exact", "rig"),
                    help="exact: a Saturn and its modem as they are; rig: the Mac rig's own timing on Beetle seats "
                         "(dlink.py's per-field hand-over and stamping, the daemon's 50 ms serial poll)")
    ap.add_argument("--settle", type=float, default=0.0, help="virtual seconds from GO before the first phase")
    ap.add_argument("--only", help="full: these matrix rows only")
    ap.add_argument("--jobs", type=int, default=1, help="full: rows run at once (each needs a core per Beetle)")
    ap.add_argument("--mixed", help="--line2 for these seats only (ports, 1-based: 2,4,7); default every seat")
    a = ap.parse_args()
    sys.path.insert(0, str(HERE))
    if a.cmd == "discs":
        build_discs()
    elif a.cmd == "report":
        report(a.out)
    elif a.cmd == "compare":
        compare(a.out, a.ref)
    elif a.cmd == "run":
        one(a.out, a.game, a.seats, a.beetles, a.line, a.secs, a.line2, a.secs2, a.seed, a.helper, a.deliver,
            a.settle, mixed=[int(x) for x in a.mixed.split(",")] if a.mixed else None)
    elif a.cmd == "quick":
        t0 = time.time()
        summ = one(a.out or "/tmp/simtime/quick", seed=a.seed, helper=a.helper, deliver=a.deliver, quiet=True,
                   **QUICK)
        matrix([("quick", summ)])
        bad = verdict(summ)
        print("\nquick check %s in %.0f s wall%s" % ("FAILED" if bad else "passed", time.time() - t0,
                                                    "".join("\n  " + b for b in bad)))
        return 1 if bad else 0
    else:
        base = Path(a.out or "/tmp/simtime/full")
        only = set(a.only.split(",")) if a.only else None
        todo = [(n, dict(kw)) for n, kw in FULL if not only or n in only]
        floors = dict((n, kw.pop("floor", 55)) for n, kw in todo)
        base.mkdir(parents=True, exist_ok=True)
        procs = []
        for name, kw in todo:           # each row its own process, --jobs at once
            while sum(p.poll() is None for _, p in procs) >= a.jobs:
                time.sleep(1)
            argv = [sys.executable, __file__, "run", str(base / name), "--seed", str(a.seed), "--deliver", a.deliver]
            for k, v in kw.items():
                argv += ["--" + k, ",".join(map(str, v)) if isinstance(v, list) else str(v)]
            argv += ["--helper", a.helper] if a.helper else []
            procs.append((name, subprocess.Popen(argv, stdout=open(str(base / name) + ".out", "w"),
                                                 stderr=subprocess.STDOUT)))
        for _, p in procs:
            p.wait()
        rows = [(n, json.loads((base / n / "report.json").read_text())) for n, _ in procs
                if (base / n / "report.json").exists()]
        matrix(rows)
        bad = [(n, verdict(s, floors[n])) for n, s in rows]
        for n, b in bad:
            for x in b:
                print("  %s: %s" % (n, x))
        return 1 if any(b for _, b in bad) or len(rows) < len(procs) else 0


if __name__ == "__main__":
    sys.exit(main())
