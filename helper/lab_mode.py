"""Helper lab mode for the #20 measurement session: off unless sbhelper runs with --lab (or SBHELPER_LAB=1).

sbhelper's hooks (each marked "lab mode hook") call this object; outside lab mode none of them runs and none of these
files is imported. The pieces:
  labwire      the wire (R11's; pure)            lab_session  the S0-S8 scheduler for one console
  lab_gate     the S0 version gate                 lab_matrix   the plan: S0-S8, the modem matrix, SB_LAB_CTL
  lab_seats    S5's virtual seats and FIFO stream  lab_stamps   per-hop H-stamps, H1 probes, NTP, CPU
  lab_check    the per-step completeness check     lab_bundle   one archive per DreamPi
  lab_game     S6/S7: a game from recorded inputs between two link tests (the EXIT steps with a game)
  lab_summary  the measurements: summary.json's "measure", the lab peer's compact copy, END's screen lines
The wire is helper/labwire.py (R11's, with the disc-side builders the fake disc uses). Everything lands in
--lab-dir/S<session>/ as JSON lines (events, results, stamps, probes, check, recovery, ntp, cpu, seats), gate.json and
summary.json. Python 3.7+ (a DreamPi's python3). sbhelper hands itself in (attach), and labwire.sb is set to it, so a
helper loaded under another name (the tests' spec loader) is the one every part uses.
"""

import gzip
import hashlib
import json
import logging
import os
import random
import shutil
import struct
import tempfile
import time

import lab_check
import lab_game
import lab_gate
import lab_matrix
import lab_seats
import lab_session
import lab_stamps
import lab_summary
import labwire as lw

LTD_LAB_SYNC = 0x10         # D_LT kinds between lab helpers (an older helper ignores them)
LTD_LAB_PROBE, LTD_LAB_PROBE_ECHO, LTD_LAB_STAMP, LTD_LAB_SEAT, LTD_LAB_SEAT_ASK = 0x11, 0x12, 0x13, 0x14, 0x15
LOST_STOP_S = 600.0         # a session whose console was lost (no call back) stops and is summed up this long after
PEER_WAIT_S = 60.0          # a step both consoles run together waits this long for the other side
PEER_RESEND_S = 1.0         # hello, gate and "at" go again this often until the other side has answered (UDP)
PEER_JOIN_S = 600.0         # IDENT waits this long for the lab peer's helper (labrun2: the first console waits)
PEER_WHERE_S = 5.0          # where we are in the plan goes to the lab peer this often: a sync step waits for a peer still
PEER_BEHIND_MAX_S = 1800.0  # in an earlier step (a slower console falls behind over a long step), up to this
PEER_MINE_S = 15.0          # our measurements' compact copy goes to the lab peer this often (outside raw windows) and
                            # at every step's end, so each END screen has both consoles' numbers (#20 step 2)
LOG_FLUSH_S = 10.0          # the lab log is written this often outside raw windows, and at every step's end
LOG_FLUSH_BYTES = 4 << 20   # ... or once this much waits (rehearsal 3: a line-buffered write per record, on a
                            # sync-mounted SD card, stalled B's helper)
MIN_FREE_BYTES = 1536 << 20 # no session starts with less free under --lab-dir or --lab-keep
GZIP_STREAMS = ("probes",)  # H1 at 60 Hz, by far the largest stream: written gzipped
STREAM_MAX_BYTES = {"probes": 128 << 20}


class LabLog:
    """JSON lines per stream under dir/S<session>/; buffered until the session is known, then in memory until a
    flush (a step's end, LOG_FLUSH_S outside raw windows, LOG_FLUSH_BYTES): never a write a record."""

    def __init__(self, root, clock, mono_ns, real_ns):
        self.root, self.clock, self.mono_ns, self.real_ns = root, clock, mono_ns, real_ns
        self.dir = None
        self.pending = []
        self.counts = {}
        self.files = {}             # stream -> an open file, written at a flush only
        self.capped = set()         # streams past STREAM_MAX_BYTES: their records are counted, not written
        self.buf = {}               # stream -> lines waiting for the next flush
        self.buffered = 0
        self.flushed_t = None

    def open(self, session):
        if not self.root:
            return
        self.dir = os.path.join(self.root, "S%07X" % session)
        os.makedirs(self.dir, exist_ok=True)
        pend, self.pending = self.pending, []
        for stream, rec in pend:
            self._write(stream, rec)

    def write(self, stream, **rec):
        rec = dict(rec, h=self.mono_ns(), w=self.real_ns())
        self.counts[stream] = self.counts.get(stream, 0) + 1
        if self.dir is None:
            self.pending.append((stream, rec))
            if len(self.pending) > 10000:
                del self.pending[:1000]
            return
        self._write(stream, rec)

    def _write(self, stream, rec):
        if not self.root:
            return
        line = json.dumps(rec, sort_keys=True, default=_default) + "\n"
        self.buf.setdefault(stream, []).append(line)
        self.buffered += len(line)
        if self.buffered >= LOG_FLUSH_BYTES:
            self.flush()

    def flush(self):
        self.flushed_t = self.clock()
        if self.dir is None:
            return
        buf, self.buf, self.buffered = self.buf, {}, 0
        for stream, lines in buf.items():
            data = "".join(lines).encode()
            gz = stream in GZIP_STREAMS
            if gz:
                data = gzip.compress(data, 1)       # one member a flush: gzip readers read them all as one
            try:
                f = self.files.get(stream)
                if f is None:
                    f = self.files[stream] = open(os.path.join(self.dir, stream + (".jsonl.gz" if gz else ".jsonl")),
                                                  "ab")
                cap = STREAM_MAX_BYTES.get(stream)
                if cap is not None and f.tell() + len(data) > cap:
                    if stream not in self.capped:
                        self.capped.add(stream)
                        self.write("events", ev="stream_capped", which=stream, at_bytes=f.tell(), cap=cap)
                    continue
                f.write(data)
                f.flush()
            except OSError:
                pass

    def due(self, now):
        """True when LOG_FLUSH_S has passed since the last flush."""
        if self.flushed_t is None:
            self.flushed_t = now
        return now - self.flushed_t >= LOG_FLUSH_S

    def keep(self, to):
        """END: everything written, then the session's folder moved to `to` (the fast --lab-dir is temporary); one
        copy stays, and later records land in it."""
        self.close()
        if not (self.dir and to) or os.path.abspath(os.path.dirname(self.dir)) == os.path.abspath(to):
            return None
        dest = os.path.join(to, os.path.basename(self.dir))
        try:
            os.makedirs(to, exist_ok=True)
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            try:
                os.rename(self.dir, dest)
            except OSError:
                shutil.copytree(self.dir, dest)
                shutil.rmtree(self.dir, ignore_errors=True)
        except (OSError, shutil.Error):
            return None
        self.dir = dest
        return dest

    def close(self):
        self.flush()
        for f in self.files.values():
            try:
                f.close()
            except OSError:
                pass
        self.files = {}

    def put_json(self, name, obj):
        if self.dir is None:
            return None
        path = os.path.join(self.dir, name)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f, indent=1, sort_keys=True, default=_default)
        os.replace(tmp, path)
        return path


def _default(v):
    if isinstance(v, (bytes, bytearray)):
        return lab_session._jsonable(v)
    if isinstance(v, set):
        return sorted(v)
    return str(v)


def disk_free(path):
    """Free bytes on the file system that holds path (its nearest existing folder), or None."""
    path = os.path.abspath(path)
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def low_disk(opts):
    """Why no session may start (free space under --lab-dir or --lab-keep below MIN_FREE_BYTES), or None."""
    for path in (opts.dir, opts.keep):
        free = opts.disk_free(path) if path and opts.disk_free else None
        if free is not None and free < MIN_FREE_BYTES:
            return "%.2f GB free under %s, below %.1f GB" % (free / 1e9, path, MIN_FREE_BYTES / float(1 << 30))
    return None


class Options:
    """What --lab and its options set (main() fills it from argparse; tests set it directly)."""

    def __init__(self, **kw):
        self.role = kw.get("role", "A")                 # A leads (picks the session), B follows
        self.dir = kw.get("dir")
        self.plan = kw.get("plan", "full")              # full, or a JSON plan file (lab_matrix.load_plan)
        self.games_json = kw.get("games_json")
        self.commit = kw.get("commit")
        self.ctl = kw.get("ctl", "/run/sb-lab/ctl.json")
        self.wrapper_out = kw.get("wrapper_out", "/run/sb-lab/out.jsonl")
        self.peer = kw.get("peer")                      # the lab peer's player name (default: the one linked peer)
        self.helper_file = kw.get("helper_file")
        self.ntp = kw.get("ntp")                        # callable() -> (offset, root distance, source[, jitter])
        self.service_cmd = kw.get("service_cmd")        # callable(mode) for the dreampi/wrapper switch, or None
        self.listening = kw.get("listening", journal_listening)    # callable(mode, since) -> True/False/None
        self.listen_poll_s = kw.get("listen_poll_s", 1.0)
        self.traces = kw.get("traces")                  # folder of line traces for S5 (lab_seats format)
        self.scale = kw.get("scale", 1.0)               # tests: every step length times this
        self.capture = kw.get("capture")                # callable(dir) -> stop callable, or None (tcpdump)
        self.session = kw.get("session")                # a fixed session id (tests)
        self.recordings = kw.get("recordings")          # S6/S7's lsrec files, <id>.lsrec
        self.keep = kw.get("keep")                      # END moves the session's folder here (dir is a fast temp)
        self.disk_free = kw.get("disk_free", disk_free)  # callable(path) -> free bytes, or None


class Port:
    """lab_session's port onto the link test's call."""

    def __init__(self, lab):
        self.lab = lab

    def send(self, pkt):
        lt = self.lab.lt
        if not (lt and lt.active and lt.deliver):
            return False
        ok = bool(lt.deliver(pkt))
        if ok:
            self.lab.tx_bytes += len(pkt)
        return ok

    def raw(self, data):
        return self.send(data)

    def data(self, pkt):
        """A data packet (B6, B7) through the link test's own line window, as its echoes go: past 1.5 s of the
        CONNECT rate it is not sent, so a DreamPi's netlink.py never queues without end (design.md, Link test)."""
        lt = self.lab.lt
        return bool(lt and lt._to_saturn(pkt))

    def now(self):
        return self.lab.clock()

    def hstamp(self):
        return lw.hstamp(self.lab.mono_ns(), self.lab.real_ns())

    def log(self, kind, **kw):
        self.lab.log.write("events", ev=kind, **kw)


class Lab:
    """Lab mode on one helper: one console (ours), and at most one lab peer helper."""

    def __init__(self, sb, helper, opts=None, clock=None, mono_ns=None, real_ns=None):
        self.sb = sb
        lw.sb = sb
        self.helper = helper
        self.opts = opts or Options()
        self.clock = clock or helper.clock
        self.mono_ns = mono_ns or (lambda: int(self.clock() * 1e9))
        self.real_ns = real_ns or (lambda: time.time_ns())   # W: CLOCK_REALTIME, as NTP steps and slews it (s. 4)
        self.lt = helper.lt
        self.lt.lab = self
        self.log = LabLog(self.opts.dir, self.clock, self.mono_ns, self.real_ns)
        self.port = Port(self)
        self.label = self.opts.role
        self.session = None
        self.sid = None
        self.tx_bytes = 0
        self.stopped = None
        self.gate = lab_gate.Gate(self)
        self.gate.start_prefetch()
        self.stamps = lab_stamps.Stamps(self)
        self.seats = lab_seats.SeatRunner(self)
        self.fifo = lab_seats.FifoRunner(self)
        self.checker = lab_check.Checker(self)
        self.recovery = lab_stamps.Recovery(self)
        self.games = lab_game.Games(self)
        self.peer_hid = None
        self.loop = getattr(self.opts, "loop", 0)      # --lab-loop: this Lab's session in the loop
        self.peer_state = {}        # what the lab peer said: hello, gate, at (step name), stop
        self.at_since = {}
        self.at_passed = set()      # (step, attempt) barriers passed
        self.at_alone = set()       # ... of them, those that passed with no lab peer there (PEER_WAIT_S ran out)
        self.peer_alone = set()     # (step, attempt) the lab peer ran alone: its "at" for them is stale
        self.at_sent = {}
        self.raw_ctl = None         # in a raw window: a parser for the RESULT that ends it
        self.game_plan = None       # the host's plan for the game step it is at (lab_game.py)
        self.game_plan_sent = -1e9
        self.game_since = {}        # step name -> when this helper came to it
        self.game_used = {}         # step name -> the host plan's n this helper ran (B)
        self.helper_md5 = _md5_file(self.opts.helper_file or getattr(sb, "__file__", None))
        self.capture_stop = None
        self.ltgo = None
        self.service_mode = self.service_pending = self.pending_ctl = None
        if self.opts.role != "B" or self.opts.session is not None:
            self.sid = (self.opts.session if self.opts.session is not None else
                        random.SystemRandom().randrange(1, lab_session.SESSION_MAX)) & lab_session.SESSION_MAX
        self.log.write("events", ev="lab_on", role=self.label, helper_md5=self.helper_md5, commit=self.commit(),
                       session=None if self.sid is None else "%07X" % self.sid)

    # ---- facts ----

    def low_disk(self):
        return low_disk(self.opts)

    def commit(self):
        """The switchboard commit this helper is pinned to: --lab-commit, else the pinned games.json's."""
        if self.opts.commit:
            return self.opts.commit
        g = self.gate.games()
        return (g or {}).get("switchboard", {}).get("commit")

    def caps(self):
        return lw.CAP_LAB

    # ---- sbhelper hooks ----

    def new_parser(self):
        return lw.parser()

    def on_lt_go(self, body):
        """LinkTest.begin: a link test call started (a new call, or our GO_ACK repeated)."""
        v = lw.parse_go(body)
        self.ltgo_body = body       # --lab-loop starts the next session on this call from it (DebugRemote._lab)
        caps = getattr(self.helper, "saturn_caps", 0)
        self.log.write("events", ev="lt_go", ver=v["ver"], lab_ver=v["lab_ver"], caps=v["caps"], wire=v["wire"],
                       build=v["build"], connect=v["connect"], dial=v["dial"], hello_lab=bool(caps & lw.CAP_LAB))
        self.recovery.call_up(v)
        if not caps & lw.CAP_LAB or v["ver"] < lw.GO_VER or v["lab_ver"] < 1:
            self._stop("console %s: linktest has no lab mode (LT_GO v%d): update the card" % (self.label, v["ver"]))
            return
        self.ltgo = v
        if self.games.call_open():
            return                  # the old disc, its core about to be reloaded with the game: not back yet
        if self.session is None:
            self._start_session()
        if self.session is not None:
            self.session.call_open(v)

    def _start_session(self):
        low = low_disk(self.opts)
        if low:
            if not self.stopped:
                logging.getLogger("sbhelper").warning("lab: no lab session: %s (free space, then restart the helper)",
                                                      low)
            self._stop("console %s: disk: %s" % (self.label, low))
            return
        if self.sid is None:
            hello = self.peer_state.get("hello")
            if not hello or hello.get("role") != "A":
                self.log.write("events", ev="waiting_for_leader")
                return
            self.sid = int(hello["session"], 16)
        self.log.open(self.sid)
        which = self.opts.plan
        hello = self.peer_state.get("hello") or {}
        if self.label == "B" and hello.get("role") == "A" and hello.get("plan") is not None:
            which = hello["plan"]           # B runs A's plan (step 4, F5C2E51: B's own default was the full plan)
        plan = lab_matrix.plan(self, which, self.sid)
        self.plan_steps = plan
        self.session = lab_session.Session(self.port, self.sid, plan, label=self.label,
                                           runners={lw.P_SEAT: self.seats, lw.P_FIFO: self.fifo,
                                                    lw.P_LINE: self.stamps, lw.P_DIAL: self.recovery,
                                                    lw.P_IDENT: self.gate, lw.P_DECODE: self.seats,
                                                    lw.P_EXIT: self.games},
                                           checker=self.checker.check)
        self.session.on_done = self._step_done
        self.session.on_rtt = self.stamps.on_pong
        self.session.end_lines = lambda: lab_summary.screen(self)
        self.session.away_judge = self.games.judge
        self.session.away_failed = self.games.away_failed
        self.session.ready = lambda: self.gate.passed
        self.session.next_ok = self._next_ok
        self.plan_names = [s.name for s in plan]
        self.log.write("events", ev="session", session="%07X" % self.sid, plan=self.plan_names)
        if self.opts.capture:
            try:
                self.capture_stop = self.opts.capture(self.log.dir)
            except Exception as e:      # noqa: BLE001 - a capture that cannot start is noted, never fatal
                self.log.write("events", ev="capture", error=str(e))
        if self.stopped:
            self.session.stop(self.stopped)
        self._peer_send(self._hello())

    def call_closed(self, why):
        """LinkTest.end: the local call ended (or the Saturn re-attached)."""
        self.recovery.call_down(why)
        lab_matrix.service_switch(self)
        if self.session is not None:
            self.session.call_closed(why)
        self.raw_ctl = None
        self.games.call_closed()

    def line_down(self):
        """Server: the far end closed the call (a DreamPi's modem hung up)."""
        self.recovery.line_down()

    def call_accepted(self):
        self.recovery.accepted()

    def on_hello(self, caps, game):
        """Server.handle(HELLO): a game step's front or game disc called in."""
        self.games.on_hello(caps, game)

    def on_my_game(self, game):
        """Server.handle(MY_GAME): a game step's disc has its menu up."""
        self.games.on_my_game(game)

    def holding(self):
        s = self.session
        return bool(s and (s.holding() or s.in_raw()))

    def raw_in(self, data):
        """LinkTest.from_saturn, before its parser: True if a raw window took the bytes."""
        s = self.session
        if not (s and s.in_raw()):
            return False
        r = s.run
        runner = s.runners.get(r.step.probe)
        if runner is not None and hasattr(runner, "raw_in"):
            runner.raw_in(r, s, data)
        # the window ends with the disc's RESULT back on the stream: B4, its length, 29, our session. lsnet's bytes
        # before it are not the stream, so the parser starts at that head (a parser fed them could sit inside a
        # false long packet until the RESULT's resends fill it)
        if self.raw_ctl is None:
            self.raw_tail = getattr(self, "raw_tail", b"")[-8:] + bytes(data)
            sig = struct.pack(">BI", 0x29, s.session)
            at = -1
            for k in range(len(self.raw_tail)):
                if self.raw_tail[k] == self.sb.LT_CTRL and (self.raw_tail[k + 2:k + 7] == sig or
                                                            (self.raw_tail[k + 1:k + 2] == b"\x00" and
                                                             self.raw_tail[k + 4:k + 9] == sig)):
                    at = k
                    break
            if at < 0:
                return True
            data, self.raw_tail = self.raw_tail[at:], b""
            self.raw_ctl = self.sb.LtParser({self.sb.LT_CTRL: 4})
        for sync, head, total in self.raw_ctl.feed(data):
            if head and 0x28 <= head[0] <= 0x2D:
                m = lw.parse(head[0], bytes(head[1:]))
                if m is not None and m.get("session") == s.session:
                    s.on_msg(m)
        if not s.in_raw():
            self.raw_ctl, self.raw_tail = None, b""
        return True

    def on_packet(self, sync, head, total):
        """LinkTest.from_saturn: True if lab mode took the packet (lab control, a stamped up)."""
        if sync == self.sb.LT_CTRL and head and 0x28 <= head[0] <= 0x2D:
            m = lw.parse(head[0], bytes(head[1:]))
            if m is None:
                self.log.write("events", ev="bad_lab_msg", type=head[0], body=bytes(head[1:]).hex())
            elif self.session is not None:
                self.session.on_msg(m)
            return True
        if sync == lw.B5:
            self.stamps.on_up(head, total)
            return True
        return False

    def on_datagram(self, p, body):
        kind = body[0]
        if self.peer_hid is None:
            self.peer_hid = p.hid
        if kind == LTD_LAB_SYNC:
            try:
                m = json.loads(body[1:].decode("utf-8"))
            except ValueError:
                return
            self._on_peer(m)
        elif kind in (LTD_LAB_PROBE, LTD_LAB_PROBE_ECHO, LTD_LAB_STAMP):
            self.stamps.on_datagram(p, kind, body[1:])
        elif kind == LTD_LAB_SEAT:
            self.seats.on_datagram(p, body[1:])
        elif kind == LTD_LAB_SEAT_ASK:
            self.seats.on_ask(body[1:])

    def next_due(self):
        due = [0.1] if getattr(self, "service_job", None) is not None else []   # its end is looked at (service_poll)
        if self.session is not None:            # a stopped one still grants its SDREQ and tells the console
            d = self.session.next_due()
            if d is not None:
                due.append(d)
        for part in (self.stamps, self.seats, self.games):
            d = part.next_due()
            if d is not None:
                due.append(d)
        if self.seats.warming():
            due.append(0.0)         # S5's traces are loading: the next slice at once
        waiting = (self.sid is not None and not self.peer_state.get("hello")) or \
            (self.gate.mine and not (self.peer_state.get("gate") or {}).get("have_yours"))
        if waiting and not self.stopped and self.helper.links:
            # with no lab peer linked there is nothing to resend: a look each PEER_RESEND_S (it spun the loop: a
            # whole core while one console ran alone, rehearsal 2's O1 beside LinkTest's own, #33)
            due.append(PEER_RESEND_S if self.peer() is None else
                       max(0.0, getattr(self, "peer_sent_t", -1e9) + PEER_RESEND_S - self.clock()))
        return min(due) if due else None

    def tick(self):
        s = self.session
        if s is not None and s.lost_t is not None and not (s.ended or s.stopped) and \
                self.clock() - s.lost_t >= LOST_STOP_S:
            # its END never comes (no console to run it): every writer stops and summary.json is written
            self._stop("console %s: lost, no call back in %.0f s" % (self.label, LOST_STOP_S))
            self.finish()
        if self.session is not None:
            self.session.tick()
            L = self.helper.links
            if L is not None and not (self.session.ended or self.session.stopped):
                L.last_touch = self.clock()     # a lab step is activity: the lobby's idle hang-up never ends one
                gone = getattr(self.sb, "GONE_LEAVE_S", 120.0)
                if L.absent_since is not None and self.clock() - L.absent_since >= gone - 1.0:
                    # away in a running session (a redial slow to come back): the session judges it, and the lobby's
                    # away hang-up never ends the lab peer's link (S92161FE: B hung up on A 11 times)
                    L.absent_since = self.clock() - (gone - 1.0)
        elif self.ltgo is not None and not self.stopped and self.helper.links is not None:
            self.helper.links.last_touch = self.clock()     # B before A's HELLO: waiting for the lab peer is activity
        if getattr(self, "switch_hangup", False):
            self.switch_hangup = False
            if self.lt.active and self.lt.close_call:
                self.lt.close_call("lab: the DreamPi service switches before the next DIAL", linger=False)
            else:
                lab_matrix.service_switch(self)
        lab_matrix.service_poll(self)       # a service switch running on its thread (S92161FE: 7 s in the loop)
        self.stamps.tick()
        self.seats.tick()
        self.games.tick()
        self._peer_resend()
        raw = self.session is not None and self.session.in_raw()
        if not raw and self.session is not None and self.clock() - getattr(self, "mine_t", -1e9) >= PEER_MINE_S:
            self._send_mine(again=getattr(self, "mine_copy", None) is not None)
        if self.session is not None and self.clock() - getattr(self, "where_t", -1e9) >= PEER_WHERE_S:
            self.where_t = self.clock()
            r = self.session.run
            q = self.session.queue[0] if r is None and self.session.queue else None
            # waiting to start a step (its barrier), we are at that step: the peer's behind-wait counts it (S92161FE)
            self._peer_send(dict(op="where", step=r.step.name if r is not None else q[0].name if q else None,
                                 attempt=r.attempt if r is not None else q[1] if q else None,
                                 done=len(self.session.history), waiting=r is None and q is not None))
        if self.log.due(self.clock()) and not (self.session is not None and self.session.in_raw()):
            self.log.flush()        # outside raw windows only: a step's end flushes anyway

    def _peer_resend(self):
        """The lab peer's messages are datagrams: hello until its hello came, our gate until it says it has it."""
        now = self.clock()
        if now - getattr(self, "peer_sent_t", -1e9) < PEER_RESEND_S or self.stopped or self.peer() is None:
            return
        self.peer_sent_t = now
        if self.sid is not None and not self.peer_state.get("hello"):
            self._peer_send(self._hello())
        mine = self.gate.mine
        if mine and not (self.peer_state.get("gate") or {}).get("have_yours"):
            self._peer_send(dict(mine, have_yours=bool(self.peer_state.get("gate"))))

    # ---- the lab peer ----

    def _named(self, p):
        """--lab-peer names a linked peer by its player name or its helper's id (16 hex digits, R11's F6)."""
        v = self.opts.peer.strip()
        return (p.name or "").upper() == v.upper() or (isinstance(p.hid, bytes) and p.hid.hex() == v.lower())

    def peer(self):
        L = self.helper.links
        if not L:
            return None
        live = [p for p in L.peers.values() if p.state == "linked"]
        if self.opts.peer:
            live = [p for p in live if self._named(p)]
        if self.peer_hid is not None:
            mine = [p for p in live if p.hid == self.peer_hid]
            if mine:
                return mine[0]
        return live[0] if len(live) == 1 else None

    def peer_problem(self):
        """Why the lab peer cannot be told, or None (S0 stops on it): a --lab-peer that is not linked, or several
        helpers linked and none named. No helper linked at all is one console's session."""
        L = self.helper.links
        if not L:
            return None
        live = [p for p in L.peers.values() if p.state == "linked"]
        if self.opts.peer:
            if not any(self._named(p) for p in live):
                return "console %s: the lab peer %s (--lab-peer) is not linked" % (self.label, self.opts.peer)
            return None
        if len(live) > 1:
            return "console %s: %d helpers are linked and --lab-peer names none of them: the lab peer is not " \
                   "known" % (self.label, len(live))
        return None

    def _peer_send(self, m):
        p = self.peer()
        if p is None:
            return False
        self.helper.links._send(self.sb.D_LT, bytes([LTD_LAB_SYNC]) + json.dumps(m).encode("utf-8"), p)
        return True

    def peer_send_raw(self, kind, payload):
        p = self.peer()
        if p is None:
            return False
        self.helper.links._send(self.sb.D_LT, bytes([kind]) + payload, p)
        return True

    def _on_peer(self, m):
        op = m.get("op")
        self.log.write("events", ev="peer", op=op, msg=m)
        if op == "hello":
            if m.get("loop", 0) != self.loop:
                return              # the lab peer's Lab of another --lab-loop session
            self.peer_state["hello"] = m
            if self.sid is None and m.get("role") == "A":
                self.sid = int(m["session"], 16)
                if self.lt.active and getattr(self, "ltgo", None) is not None:
                    self._start_session()
                    if self.session is not None:
                        self.session.call_open(self.ltgo)
            if not m.get("reply"):
                self._peer_send(dict(self._hello(), reply=True))
            self.gate.peer_changed()
        elif op == "gate":
            first = not self.peer_state.get("gate")
            self.peer_state["gate"] = m
            if self.gate.mine and (first or not m.get("have_yours")):
                self._peer_send(dict(self.gate.mine, have_yours=True))
            self.gate.peer_changed()
        elif op == "redo":
            if self.session is not None:
                self.session.redo(m.get("step"), int(m.get("attempt") or 0))
        elif op == "at":
            key = (m.get("step"), m.get("attempt", 0))
            if key in self.peer_alone:
                return                  # a stale one: the peer ran that attempt alone (review of d3b0f40)
            if key in self.at_alone:    # we ran it alone: our "at" for it is not a barrier any more
                self._peer_send(dict(op="alone", step=key[0], attempt=key[1]))
                return
            self.peer_state.setdefault("at", set()).add(key)
            if key in self.at_since and not m.get("reply"):
                self._peer_send(dict(op="at", step=key[0], attempt=key[1], reply=True))  # ours may have been lost
        elif op == "alone":
            key = (m.get("step"), m.get("attempt", 0))
            self.peer_alone.add(key)
            self.peer_state.get("at", set()).discard(key)
        elif op == "game" and self.label != "A":
            self.games.on_peer(m)
        elif op == "game_ok":
            self.peer_state.setdefault("game_ok", {})[m.get("step")] = m.get("n")
        elif op == "game_replay":
            self.games.on_replay(m)
        elif op == "game_replay_ok":
            self.games.replay_acked(m.get("step"))
        elif op in ("seat_rows", "seat_verdict"):
            self.seats.on_peer(m)
        elif op == "where":
            self.peer_state["where"] = (m, self.clock())
        elif op == "mine" and isinstance(m.get("mine"), dict):
            self.peer_state["mine"] = m["mine"]
        elif op == "stop":
            self._stop("the other console's helper stopped: %s" % m.get("why"), tell=False)

    def _next_ok(self, step, attempt=0):
        """Steps marked sync start on both consoles together; a peer that does not come within PEER_WAIT_S is
        logged and the step runs alone. A game step then waits for its plan (lab_game.py): the host's is sent until
        the other helper has it, the other helper's comes from the host. IDENT waits for the lab peer (_peer_here)."""
        if step.probe == lw.P_IDENT and not self._peer_here():
            return False
        if step.probe == lw.P_DIAL and not self._service_ready(step):
            return False
        if step.probe == lw.P_SEAT and not self.seats.warm(step, self.session.session):
            return False            # S5's traces load first, a slice a pass; the barrier's "at" waits for them
        if not self._barrier(step, attempt):
            return False
        if lab_game.is_game(step):
            return self._game_plan_ready(step)
        return True

    def _service_ready(self, step):
        """A DIAL that wants the other DreamPi service: the switch is made first and the DIAL waits until DreamPi
        listens again (0FF11EF: 7 of 7 first dials after a switch at the DIAL's own hang-up failed). The call ends for
        the switch; the console redials by itself, and its DIAL goes out on that call."""
        want = step.meta.get("service")
        if not want or self.opts.service_cmd is None:
            return True                 # no switch to make (the operator's setup is taken as right)
        if getattr(self, "service_job", None) is not None or self.service_pending is not None:
            return False
        if want == self.service_mode:
            return True
        self.service_pending = want
        self.pending_ctl = None
        try:
            os.remove(self.opts.ctl)    # the redial is answered plainly, never with the last DIAL's setup
        except (OSError, TypeError):
            pass
        self.log.write("events", ev="service_before_dial", step=step.name, mode=want)
        self.switch_hangup = True
        return False

    def _peer_here(self):
        """Whichever console starts first waits for the other (labrun2; rehearsal 1, N8: A ran S0 before B's helper
        had linked, stopped, and B never joined): with a lab peer named (--lab-peer) or one helper linked, IDENT waits
        for its hello. After PEER_JOIN_S the session goes on, and the gate says why (a named peer not linked)."""
        hello = self.peer_state.get("hello")
        if (hello and hello.get("saturn", True)) or (not self.opts.peer and self.peer() is None):
            return True             # the peer's Saturn too (B5F9598: a DreamPi helper says HELLO with none)
        now = self.clock()
        since = getattr(self, "join_since", None)
        if since is None:
            since = self.join_since = now
            self.log.write("events", ev="waiting_for_peer", peer=self.opts.peer, linked=self.peer() is not None)
        if now - since >= PEER_JOIN_S:
            if not getattr(self, "join_gave_up", False):
                self.join_gave_up = True
                self.log.write("events", ev="peer_not_joined", peer=self.opts.peer, waited_s=round(now - since, 1))
            return True
        return False

    def _barrier(self, step, attempt=0):
        """A sync step's attempt starts with the lab peer's same attempt (rehearsal 3: keyed by the name alone, a retry
        passed on the first attempt's "at" and ran against the other console's earlier attempt)."""
        # END waits for the lab peer's END too: a paired step it redoes reaches us before ours begins (S92161FE)
        if not (step.meta.get("sync") or step.probe == lw.P_END) or self.peer() is None:
            return True
        key = (step.name, attempt)
        if key in self.at_passed:
            return True
        now = self.clock()
        if key not in self.at_since:
            self.at_since[key] = now
        if now - self.at_sent.get(key, -1e9) >= PEER_RESEND_S:
            self.at_sent[key] = now
            self._peer_send(dict(op="at", step=step.name, attempt=attempt))
        passed = key in self.peer_state.get("at", set())
        if not passed and key in self.peer_alone:
            # the lab peer ran this attempt alone (its "at" for it was stale): so do we, at once (review of d3b0f40:
            # A passed on B's "at" and played a window B had finished alone, its seat 1 virtual, "done")
            self.log.write("events", ev="peer_ran_alone", step=step.name, attempt=attempt)
            self.at_alone.add(key)
            passed = True
        if not passed and self._peer_behind(step.name, now):
            self.at_since[key] = max(self.at_since[key], now - PEER_WAIT_S / 2.0)  # it is coming: keep waiting
        if not passed and now - self.at_since[key] >= PEER_WAIT_S:
            self.log.write("events", ev="peer_not_there", step=step.name, attempt=attempt)
            self.at_alone.add(key)
            self._peer_send(dict(op="alone", step=step.name, attempt=attempt))   # our "at"s for it are stale now
            passed = True
        if passed:
            self.at_passed.add(key)
            self.peer_state.get("at", set()).discard(key)
            self.at_sent.pop(key, None)
        return passed

    def _peer_behind(self, name, now):
        """The lab peer said (within 3 PEER_WHERE_S) it is running an earlier step of the plan than `name`: a slower
        console behind us, coming to this barrier. Waited for up to PEER_BEHIND_MAX_S from our own first wait here."""
        w = self.peer_state.get("where")
        names = getattr(self, "plan_names", None) or []
        if not w or now - w[1] > 3 * PEER_WHERE_S or name not in names or w[0].get("step") not in names:
            return False
        first = self.__dict__.setdefault("behind_since", {}).setdefault(name, now)
        if now - first >= PEER_BEHIND_MAX_S:
            return False
        return names.index(w[0]["step"]) < names.index(name)

    def paired(self, name, attempt):
        """A sync step's attempt runs with the lab peer's same attempt: its barrier passed on the peer's "at", not on
        PEER_WAIT_S running out (then the step runs alone)."""
        return self.peer() is not None and (name, attempt) not in self.at_alone

    def _game_plan_ready(self, step):
        now = self.clock()
        name = step.name
        since = self.game_since.setdefault(name, now)
        if self.label == "A":
            plan = self.game_plan
            if plan is None or plan.get("step") != name:
                plan = self.game_plan = self.games.host_plan(step)
                self.game_plan_sent = -1e9
            if self.peer() is None or plan.get("skip"):
                if self.peer() is not None:
                    self._peer_send(plan)       # the other helper skips it too
                return True
            if self.peer_state.get("game_ok", {}).get(name) == plan["n"]:
                return True
            if now - self.game_plan_sent >= PEER_RESEND_S:
                self.game_plan_sent = now
                self._peer_send(plan)
            if now - since >= PEER_WAIT_S:
                self.log.write("events", ev="peer_no_game_ok", step=name)
                return True
            return False
        got = self.peer_state.get("game", {}).get(name)
        if got is not None and got.get("n") != self.game_used.get(name):
            return True
        if now - since >= PEER_WAIT_S:
            self.log.write("events", ev="no_game_plan", step=name)
            return True
        return False

    def take_game_plan(self, step):
        """The plan a game step runs with (lab_game.Games.prepare), once; its wait for a plan starts again for a retry
        (the barrier is per attempt: a retry's is its own)."""
        self.game_since.pop(step.name, None)
        if self.label == "A":
            plan, self.game_plan = self.game_plan, None
            if plan is None or plan.get("step") != step.name:
                plan = self.games.host_plan(step)
            return plan
        got = self.peer_state.get("game", {}).get(step.name)
        if got is None or got.get("n") == self.game_used.get(step.name):
            return dict(op="game", step=step.name, skip="no game plan from the lab host")
        self.game_used[step.name] = got.get("n")
        return got

    def _hello(self):
        return dict(op="hello", role=self.label, session=None if self.sid is None else "%07X" % self.sid,
                    md5=self.helper_md5, commit=self.commit(), lab=lw.LAB_VER, plan=self._plan_spec(),
                    saturn=self.ltgo is not None and bool(self.lt.active), loop=self.loop)

    def _plan_spec(self):
        """A's plan as B builds it: "full", "short", "modem", or the plan file's entries; None from B (or for
        Steps)."""
        if self.label != "A":
            return None
        p = self.opts.plan
        if p is None or p in ("full", "short", "modem"):
            return p or "full"
        if isinstance(p, str):
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
        return None

    def _send_mine(self, again=False):
        """Our measurements' compact copy to the lab peer (for its END screen); never fatal. It is computed at a step's
        end (it changes then); again: the last copy goes once more (S92161FE: recomputed every PEER_MINE_S in the loop,
        it sorted every modem sample of the session and held B's DreamPi helper 0.8-3.4 s each time)."""
        self.mine_t = self.clock()
        if self.peer() is None:
            return
        try:
            if not again or getattr(self, "mine_copy", None) is None:
                self.mine_copy = lab_summary.mine(self)
            self._peer_send(dict(op="mine", mine=self.mine_copy))
        except Exception as e:          # noqa: BLE001
            self.log.write("events", ev="mine_not_sent", error=repr(e))

    def _step_done(self, run):
        try:
            self._step_done_logged(run)
        finally:
            self.log.flush()        # a step's records are on disk when it ends
            if run.step.probe != lw.P_END:
                self._send_mine()

    def _step_done_logged(self, run):
        self.checker.unchecked(run)
        self.log.write("results", step=run.step.name, sstep=run.step.sstep, probe=lw.PROBES[run.step.probe],
                       seq=run.seq, attempt=run.attempt, outcome=run.outcome, why=run.why,
                       params=lab_session._jsonable(run.params), result=lab_session._jsonable(run.result),
                       common=run.whole["common"] if run.whole else None,
                       status=run.whole["status"] if run.whole else None, helper=lab_session._jsonable(run.helper),
                       meta=run.step.meta)
        if run.step.probe == lw.P_IDENT and run.outcome != lab_session.DONE and not self.gate.passed and \
                run.attempt >= 1:
            self._stop("console %s: IDENT failed twice (%s): the gate cannot pass" % (self.label, run.why))
        if run.step.probe == lw.P_END:
            self.finish()
        redo = run.outcome in (lab_session.FAILED, lab_session.INCOMPLETE) and run.attempt < 2
        if redo and run.step.meta.get("sync") and run.step.probe != lw.P_EXIT and run.step.retry and \
                not run.no_retry and not self.stopped:
            self._peer_send(dict(op="redo", step=run.step.name, attempt=run.attempt + 1))

    def _stop(self, why, tell=True):
        if self.stopped:
            return
        self.stopped = why
        self.log.write("events", ev="stop", why=why)
        self.log.flush()
        if self.session is not None:
            self.session.stop(why)
        if tell:
            self._peer_send(dict(op="stop", why=why))
        self.gate.write_report(stop=why)
        self.log.keep(self.opts.keep)   # --lab-dir is a temp folder: a stopped session is kept as END's is

    def finish(self):
        if self.capture_stop:
            try:
                self.capture_stop()
            except Exception:           # noqa: BLE001
                pass
            self.capture_stop = None
        self.stamps.sample_ntp("end")
        self.log.flush()
        if self.session is not None:
            h1 = self.stamps.h1_summary()       # R2: the Pis' drift over the run; flagged, still bundled
            self.log.write("events", ev="h1", **h1)
            flags = [] if h1.get("valid") is not False else [h1["why"]]
            try:
                flags += lab_summary.fps_flags(self)
            except Exception as e:      # noqa: BLE001
                flags.append("fps flags: %r" % e)
            try:
                measure = lab_summary.measure(self)
            except Exception as e:      # noqa: BLE001 - the summary's numbers never stop the session's end
                measure = dict(error=repr(e))
            self.log.put_json("summary.json", dict(session="%07X" % self.sid, console=self.label,
                                                   steps=self.session.summary(), stopped=self.stopped,
                                                   counts=self.log.counts, h1=h1, valid=not flags, flags=flags,
                                                   before_end=self._before_end(), measure=measure))
        if self.opts.keep and self.log.dir and \
                os.path.abspath(os.path.dirname(self.log.dir)) != os.path.abspath(self.opts.keep):
            self.log.write("events", ev="kept", to=os.path.join(self.opts.keep, os.path.basename(self.log.dir)))
            self.log.keep(self.opts.keep)

    def _before_end(self):
        """The summary screen's two counts, of the steps before END, and what each counts (rehearsal 2, O4)."""
        hist = self.session.history
        at = next((i for i, r in enumerate(hist) if r.step.probe == lw.P_END), len(hist))
        end = hist[at].result if at < len(hist) else None
        return dict(helper=dict(attempts=at, passed=sum(1 for r in hist[:at] if r.outcome == lab_session.DONE)),
                    disc=dict(ran=end["steps"], status_ok=end["ok"]) if end else None,
                    what=dict(helper="every attempt before END, sent or not (check.jsonl's entries before END), and "
                                     "those done: the checker passed them",
                              disc="the steps the disc ran before END (an attempt it refused, or one never sent, is "
                                   "not one), and those whose RESULT was status 0"))


def _md5_file(path):
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except OSError:
        return None


def attach(sb, helper, opts):
    """sbhelper's entry: lab mode on this helper."""
    lab = Lab(sb, helper, opts)
    helper.lab = lab
    return lab


def service_command(template):
    """--lab-service-cmd as a callable(mode): mode "wrapper" runs it with action start, "dreampi" with stop."""
    if not template:
        return None
    import shlex
    import subprocess

    def run(mode):
        action = "start" if mode == "wrapper" else "stop"
        subprocess.run(shlex.split(template.replace("{action}", action)), check=True, timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return run


def journal_listening(mode, since):
    """True once the unit DreamPi runs as (mode: "dreampi", or the lab's "wrapper") logged `<LISTENING>` since `since`
    (epoch s); None when its journal cannot be read."""
    import shutil
    import subprocess
    exe = shutil.which("journalctl")
    if not exe:
        return None
    unit = "sb-lab-dreampi" if mode == "wrapper" else "dreampi"

    def read(*args):
        try:
            out = subprocess.run([exe, "--no-pager", "-q", "-o", "cat", "-u", unit] + list(args),
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        return None if out.returncode else out.stdout
    got = read("--since", "@%d" % int(since))
    if got and b"<LISTENING>" in got:
        return True
    # a user who cannot read the unit's journal sees none of it: unknown, not "not yet"
    return False if got or read("-n", "1", "-u", "dreampi", "-u", "sb-lab-dreampi") else None


def tcpdump_capture(spec):
    """--lab-capture: a callable(dir) that starts tcpdump on the session's folder and returns its stop, or None with
    a note in the log when tcpdump is not there (the bundle says so)."""
    if spec in (None, "", "off"):
        return None
    import shutil
    import signal
    import subprocess

    def start(folder):
        exe = shutil.which("tcpdump")
        if not exe or not folder:
            with open(os.path.join(folder or ".", "capture.note"), "w") as f:
                f.write("no tcpdump on this machine: no packet capture\n")
            return None
        iface = "any" if spec == "auto" else spec
        p = subprocess.Popen([exe, "-i", iface, "-n", "-s", "128", "-w", os.path.join(folder, "capture.pcap"),
                              "udp or tcp port 20011"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop():
            p.send_signal(signal.SIGINT)
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        return stop
    return start


def options_from_args(a, here, state):
    """Options from sbhelper's --lab-* arguments."""
    # the session's logs go to a fast folder (rehearsal 3: the MiSTer's SD is mounted sync; /tmp is tmpfs) and END
    # copies them to --lab-keep, lab/ beside the state file by default, where the recordings stay
    keep = getattr(a, "lab_keep", None) or os.path.join(os.path.dirname(os.path.abspath(state)), "lab")
    root = a.lab_dir or os.path.join(tempfile.gettempdir(), "sbhelper-lab")
    # the pinned games.json: beside sbhelper.py (an install), else the checkout's, at the repo root (rehearsal 1, N9)
    games = os.path.join(here, "games.json")
    if not os.path.exists(games) and os.path.exists(os.path.join(os.path.dirname(here), "games.json")):
        games = os.path.join(os.path.dirname(here), "games.json")
    if a.lab_plan not in (None, "full", "short"):
        try:                        # a plan file's mistake stops the helper now, not at the session's start
            lab_matrix.plan(None, a.lab_plan, 1)
        except (OSError, ValueError) as e:
            raise SystemExit("--lab-plan: %s" % e)
    return Options(role=a.lab_role, dir=root, plan=a.lab_plan,
                   games_json=a.lab_games_json or games, commit=a.lab_commit,
                   ctl=a.lab_ctl, wrapper_out=a.lab_wrapper_out, peer=a.lab_peer,
                   helper_file=os.path.join(here, "sbhelper.py"), traces=a.lab_traces,
                   recordings=a.lab_recordings or os.path.join(keep, "recordings"), keep=keep,
                   service_cmd=service_command(a.lab_service_cmd), capture=tcpdump_capture(a.lab_capture))
