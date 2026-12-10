"""Lab mode's session scheduler for one console (#20): the steps S0-S8 as LAB_STEP / ACK / RESULT / GRANT, with the
interface's resends, keepalive, budgets, raw windows and SD windows (notes/lab-interface.md). The wire is labwire's. A
Port carries the bytes and the clock, so the same code runs in sbhelper and under a virtual clock in tests. Python 3.7+.

The rules it keeps (interface sections 2 and 5, our answers of 15:20Z, section 9):
- LAB_STEP is resent with the same seq every 1 s until its ACK; every RESULT that comes is granted.
- LAB_PING after 1 s with nothing else sent (STEP resends do not count), never in a raw or SD window; 3 PINGs in a
  row with no PONG within 3 s each is a lost console.
- A FIFO step (S4 FIFO, HOLD) is sent only once the path down is empty: a PING, then its PONG (DRAIN_MAX_S at most).
  #20 step 2's smoke: HOLD x1 left its tail in the path, x2's STEP came seconds late and was resent each second, and
  the resends came inside x2's raw window as if they were the pattern ("lost" 6,957 bytes).
- A raw window (ACK flag 01): nothing goes to the console but the probe's own stream; its RESULT is awaited for the
  window's length + 5 s, or, for a window of a field count (SEAT, FIFO: the disc ends it on its own fields), those
  fields at RAW_MIN_FPS + RAW_CAP_S when that is longer. A step with no RESULT by then (or by its budget + 10 s) fails and is aborted on the disc.
- SD windows only between steps: a RESULT's GRANT, a pending SDREQ's before the next step (R4: a seq that is no
  result's or step's, here 0), and an ACK's flag 02 before its step runs (IDENT, EXIT). Everything to the console,
  control and peer packets included, is held for the window + 2 s or until LAB_SDDONE.
- A step that fails or is incomplete repeats once at once, then once more at the end of the session (before END,
  so the retries are inside the capture and END's totals); a game step (retry "end") only once, at the end: its
  console may need the whole session to come back.
- A step with a lead (a LINE and the DIAL that set up its call) runs only right after its lead was done; otherwise it
  fails unsent. Its retries run the lead again first.
- An EXIT step is over when the disc calls back (LT_GO); away_judge(run) -> [problems] judges it then (a game step's
  record), and away_failed(run) is told when its budget runs out.
"""

import collections
import random
import struct

import labwire as lw

STEP_RESEND_S = 1.0
PING_IDLE_S = 1.0
PONG_WAIT_S = 3.0
BLOB_LINE_BPS = 1000.0      # LAB_LOAD bytes a second the line is taken to carry (no PING behind them before then)
PONG_FIELD_NS, PONG_TICK_NS = 1e9 * 1001 / 60000, 1e9 * 128 / 28636360     # the disc's S-stamps (NTSC, nominal)
PONG_MISSES = 3
DRAIN_MAX_S = 30.0          # a FIFO step's wait for the path down to drain (a PONG to a PING sent after it began)
RAW_GRACE_S = 5.0
RAW_MIN_FPS = 30.0          # a raw window with a field count (SEAT, FIFO) ends on the disc's own count: its RESULT is
RAW_CAP_S = 30.0            # waited for its fields at this rate, plus this (R11's step 1 review, 3: a console under
                            # ~59 fields/s failed S5 at raw_s + 5 s, before its cross-check; NTSC is 59.94)
SD_GRACE_S = 2.0
SD_WINDOW_MS = 3000
SD_DRAIN_BELOW = 64 * 1024   # a step starts only once the console's record has at most this waiting for the card
SD_QUIET_S = 4.0            # no SDREQ this long after the last window or SDREQ: nothing waits for the card (lab.c: 3 s)
RESULT_GRACE_S = 10.0       # past a step's budget: the disc ends it itself (status 3), its RESULT may still be coming
CALL_BACK_S = 120.0         # a console whose call dropped has this long (DreamPi recovery, redial) to come back
REATTACHED = "our Saturn re-attached"   # sbhelper's LinkTest.end on a HELLO in the link test stream: the disc began again
FIELD_S = 1 / 60.0
SESSION_MAX = 0x0FFFFFFF    # R1: the record's name carries the session's low 7 hex digits; we pick sessions that fit
ST_BUSY, ST_BLOB, ST_UNSUPPORTED = 6, 7, 4
ABORT_STEP, ABORT_STOPPED = 1, 2   # LAB_ABORT's reason: this step; the session stopped (the disc says so)
IDENT_BODY_STATUS = (0, 10, 11, 12, 13)     # an IDENT RESULT with these still carries its body (section 9)
DIAL_BODY_STATUS = 8                        # call lost: a DIAL's body still has every command's answer (R15)

DONE, FAILED, INCOMPLETE, SKIPPED, STOPPED = "done", "failed", "incomplete", "skipped", "stopped"


def encode_params(probe, p):
    """A step's params dict (labwire.parse_params' keys) as LAB_STEP's params bytes."""
    if probe == lw.P_LINE:
        return lw.line_params(p["size"], p["rate"], p["dir"], p["mode"], p["fields"], p["stamped"])
    if probe == lw.P_DIAL:
        return lw.dial_params(p["setup"], p["ec"], p["comp"], p["mod"], p["rep"], [tuple(c) for c in p["cmds"]])
    if probe == lw.P_FIFO:
        return lw.fifo_params(p["reads"], p["second_at"], p["most"], p["start_bps"], p["step_bps"], p["steps"],
                              p["fields_per_step"], p.get("irq", 1), p.get("pause_at", 0), p.get("pause", 0))
    if probe == lw.P_DECODE:
        return lw.decode_params(p["seats"], p["blob"], p["crc"], p["repeats"], p.get("wire", lw.WIRE),
                                p.get("padw", 2), p.get("irq", 1))
    if probe == lw.P_XOR:
        return lw.xor_params(p["k"], p["bytes_per_frame"], p["groups"], p.get("irq", 1))
    if probe == lw.P_SEAT:
        return lw.seat_params(p["seat"], p["fields"], p["blob"], p["crc"], p["seats"], p["reads"], p["second_at"],
                              p["silence"], p["period"], p.get("wire", lw.WIRE), p.get("padw", 2), p.get("stress"))
    if probe == lw.P_EXIT:
        return bytes([p.get("why", 0)])
    if probe == lw.P_END and p:
        return lw.end_params(p["done"], p["steps"], p.get("lines") or ())
    return b""


def window_fields(probe, p):
    """The fields a step lasts on the disc's own count (SEAT, FIFO raw windows; LINE), or None."""
    try:
        if probe in (lw.P_SEAT, lw.P_LINE):
            return int(p["fields"])
        if probe == lw.P_FIFO:
            return int(p["steps"]) * int(p["fields_per_step"])
    except (KeyError, TypeError, ValueError):
        pass
    return None


class Step:
    """One planned step. params: a dict (labwire.parse_params' keys). raw_s: the raw window's length when its ACK
    says raw. blobs: {blob id: bytes} sent with LAB_LOAD before the step. meta: what the plan says about it (setup,
    service, profile, sync: both consoles start it together). retry: True (once at once, once at the end), "end" (once,
    at the end) or False. lead: the step that must run, done, right before this one (a LINE's DIAL)."""

    def __init__(self, name, sstep, probe, params=None, budget=60, raw_s=0.0, expect_drop=False, meta=None,
                 blobs=None, retry=True, lead=None):
        self.name, self.sstep, self.probe = name, sstep, probe
        self.params = dict(params or {})
        self.budget, self.raw_s, self.expect_drop = budget, raw_s, expect_drop
        self.meta = dict(meta or {})
        self.blobs = dict(blobs or {})
        self.retry = retry
        self.lead = lead

    def __repr__(self):
        return "Step(%s)" % self.name


class Run:
    """A step's attempt in flight. state: send -> (sdfirst) -> running | raw | away -> result -> sd -> over."""

    def __init__(self, step, seq, attempt, t):
        self.step, self.seq, self.attempt = step, seq, attempt
        self.state = "send"
        self.sent_t = None
        self.started = t
        self.ack = None
        self.parts = Parts()
        self.whole = None           # labwire.Results' whole result (common, status, raw parts)
        self.result = None          # the decoded probe body ({} when none)
        self.raw_until = None
        self.deadline = None
        self.budget = step.budget   # a game step's comes from the host's plan (lab_game)
        self.params = dict(step.params)
        self.helper = {}            # the helper's own records for this step (the checker reads them)
        self.outcome = None
        self.why = ""
        self.skip = None            # a runner's prepare: why the step cannot run (it is skipped, never sent)
        self.drain_t = None         # a FIFO step: when its wait for the path down began; drained once a PONG came to
        self.drained = False        # a PING sent since
        self.no_retry = False       # a judge: running it again cannot help


class Session:
    """The scheduler for one console. port: send(pkt) -> bool, now() -> s, hstamp() -> 16 bytes, log(kind, **kw).
    runners: probe -> an object with any of prepare(run, session), raw_start/raw_tick/raw_end(run, session, now),
    raw_in(run, session, data), raw_due(run, session, now), on_result(run, session). checker(run) -> [problems]."""

    def __init__(self, port, session, plan, label="A", runners=None, checker=None, sd_window_ms=SD_WINDOW_MS):
        self.port, self.session, self.label = port, session & SESSION_MAX, label
        self.queue = collections.deque((s, 0) for s in plan)
        self.at_end = []
        self.runners = runners or {}
        self.checker = checker or (lambda run: [])
        self.sd_window_ms = sd_window_ms
        self.seq = 0
        self.run = None
        self.history = []
        self.connected = False
        self.idented = False        # an IDENT this boot: the disc ignores lab messages before one
        self.satiator = True        # until IDENT says otherwise (a console with none gets no SD windows)
        self.hold_until = None
        self.hold_seq = None
        self.sdreq = None
        self.sd_seen_t = None       # the last SDREQ or SDDONE
        self.sd_backlog = None      # bytes the last SDDONE said still wait (None: a disc that does not say)
        self.last_tx = None
        self.ping_n = 0
        self.ping_t = {}            # PING n -> when it went (the last few): a drain's PONG must be to one after it began
        self.ping_out = None
        self.misses = 0
        self.lost = False
        self.lost_t = None          # when the console was lost (no call back in CALL_BACK_S); None once back
        self.dropped_at = None
        self.stopped = None
        self.stop_told = False      # the console was told the session stopped (ABORT FFFF, reason ABORT_STOPPED)
        self.ended = False
        self.on_done = None         # callable(run)
        self.on_rtt = None          # callable(ns): a PONG's round trip, the disc's hold taken out
        self.end_lines = None       # callable() -> [str]: END's summary screen (lab_summary)
        self.next_ok = None         # callable(step, attempt) -> bool: may it start now (a peer barrier)
        self.ready = None           # callable() -> bool: may a step other than IDENT run (the S0 gate passed)
        self.sd_log = []            # every SDDONE: the SD-window record
        self.away_judge = None      # callable(run) -> [problems]: an EXIT step's verdict when the disc is back
        self.away_failed = None     # callable(run): an EXIT step's budget ran out with the console away

    def _log(self, kind, **kw):
        self.port.log(kind, console=self.label, session="%07X" % self.session, **kw)

    # ---- holds ----

    def holding(self):
        """True while an SD window holds every byte to the console."""
        if self.hold_until is None:
            return False
        if self.port.now() >= self.hold_until:
            self._log("sd_window_end", seq=self.hold_seq, why="window + 2 s passed without LAB_SDDONE")
            self.sd_log.append(dict(seq=self.hold_seq, sddone=None))
            self.hold_until = self.hold_seq = None
            self._after_window()
            return False
        return True

    def sd_quiet(self):
        """True once the console's record has nothing waiting for the card: no window open, none asked for since
        SD_QUIET_S (a console with no Satiator never asks)."""
        if self.holding() or self.sdreq is not None or self.sd_backlog:
            return False
        return self.sd_seen_t is None or self.port.now() - self.sd_seen_t >= SD_QUIET_S

    def in_raw(self):
        return bool(self.run and self.run.state == "raw")

    def _send(self, pkt, idle=True):
        """idle: counts as traffic for the keepalive (a STEP resend does not, so a console that never ACKs is found
        silent by the PINGs that go beside it)."""
        if self.holding() or self.in_raw() or not self.connected:
            return False
        ok = self.port.send(pkt)
        if ok and idle:
            self.last_tx = self.port.now()
        return ok

    # ---- the call ----

    def call_open(self, go=None):
        """A linktest call with LT_GO v2: a redial keeps the session; after EXIT the disc booted fresh and the next
        step is IDENT again (inserted by _next_step)."""
        now = self.port.now()
        self.connected = True
        self.misses, self.ping_out, self.lost, self.lost_t = 0, None, False, None
        if self.dropped_at is not None:
            self._log("call_back", away_s=round(now - self.dropped_at, 3))
        self.dropped_at = None
        self.last_tx = None
        r = self.run
        if r and r.state == "send":
            r.sent_t = None
        if r and r.state == "away":
            r.helper["back_s"] = round(now - r.started, 3)
            r.back = True                   # judged by away_judge, once its runner is ready (a game's replay check)
            self._judge(r)

    def call_closed(self, why):
        now = self.port.now()
        self.connected = False
        self.dropped_at = now
        r = self.run
        if self.hold_until is not None:
            self.hold_until = self.hold_seq = None
        expected = bool(r and r.step.expect_drop and r.ack is not None)
        self._log("call_closed", why=why, expected=expected, step=r.step.name if r else None)
        if r and r.state in ("raw", "running") and not expected:
            r.helper["call_lost"] = r.helper.get("call_lost", 0) + 1
        if r and r.state == "sd":
            self._judge(r)
        if r and r.step.probe == lw.P_EXIT and r.ack is not None:
            self.idented = False
        if why == REATTACHED:
            # R11's rerun (#20, 12-05 18:06Z): B's Saturn began again with the call up (silent ~20 s, then a HELLO in the
            # link test stream and "call already up"); the disc ignores every lab message but an IDENT until it has a
            # session, so the PINGs went unanswered and every later step failed "lost console (no PONG)". Its next step
            # is IDENT again, and the step it was in is gone with the disc's state (an EXIT's game is judged as before)
            self.idented = False
            if r is not None and r.state != "away":
                if r.state == "raw":
                    runner = self.runners.get(r.step.probe)
                    if runner is not None and hasattr(runner, "raw_end"):
                        runner.raw_end(r, self, now)
                self._finish(r, FAILED, "the console began again (re-attach): the step is gone with its lab state")

    # ---- from the disc ----

    def on_msg(self, m):
        if m.get("session") != self.session:
            self._log("other_session", got="%08X" % m.get("session", 0), type=m.get("type"))
            return
        t = m["type"]
        if t == lw.T_PONG:
            rtt = None
            if self.ping_out and m["n"] == self.ping_out[0]:
                # the modem leg's round trip (#20 step 2): PING sent to PONG in, less the disc's hold between them
                hold = (m["sent"][0] - m["got"][0]) * PONG_FIELD_NS + (m["sent"][1] - m["got"][1]) * PONG_TICK_NS
                rtt = int((self.port.now() - self.ping_out[1]) * 1e9 - hold)
                self.misses, self.ping_out = 0, None
                if self.on_rtt is not None and rtt > 0:
                    self.on_rtt(rtt)
            self._log("pong", n=m["n"], got=m["got"], sent=m["sent"], state=m["state"], cur=m["seq"],
                      rtt_ms=None if rtt is None else round(rtt / 1e6, 3))
            r = self.run
            sent = self.ping_t.get(m["n"])
            if r is not None and r.drain_t is not None and not r.drained and sent is not None and sent >= r.drain_t:
                r.drained = True
                r.helper["drain_s"] = round(self.port.now() - r.drain_t, 3)
                self._log("drained", step=r.step.name, seq=r.seq, waited_s=r.helper["drain_s"])
            return
        self.misses, self.ping_out = 0, None
        if t == lw.T_ACK:
            self._on_ack(m)
        elif t == lw.T_RESULT:
            self._on_result(m)
        elif t == lw.T_SDREQ:
            self.sdreq = m["pending"]
            self.sd_seen_t = self.port.now()
            self._log("sdreq", pending=m["pending"])
        elif t == lw.T_SDDONE:
            over = m["status"] != 0 or m["overruns"] > 0 or m["fields"] * FIELD_S * 1000 > self.sd_window_ms
            # inside: the window came before the step ran (ACK flag 02: IDENT, EXIT), so it is within the step's
            # common block; a RESULT's window comes after the block was frozen
            inside = bool(self.run is not None and self.run.state == "sdfirst")
            rec = dict(seq=self.hold_seq, status=m["status"], bytes=m["bytes"], commands=m["commands"],
                       fields=m["fields"], slowest=m["slowest"], overruns=m["overruns"], overrun=over, inside=inside,
                       pending=m.get("pending"))
            self.sd_log.append(rec)
            self.sd_seen_t = self.port.now()
            # a window that wrote nothing ends the drain: the next would not either
            self.sd_backlog = m.get("pending") if m["status"] == 0 and m["bytes"] else None
            self._log("sddone", **rec)
            if self.run is not None:
                self.run.helper.setdefault("sddone", []).append(rec)
            self.hold_until = self.hold_seq = None
            self._after_window()
        elif t == lw.T_DATA:
            self._log("data", off=m["off"], n=len(m["data"]))

    def _after_window(self):
        r = self.run
        if r is None:
            return
        if r.state == "sdfirst":
            self._begin_running(r)
        elif r.state == "sd":
            self._judge(r)

    def _on_ack(self, m):
        r = self.run
        if not r or m["seq"] != r.seq:
            self._log("ack_stale", seq=m["seq"])
            return
        if r.ack is not None:
            return
        self._log("ack", step=r.step.name, seq=r.seq, status=m["status"], flags=m["flags"], arg=m["arg"], at=m["at"])
        if m["status"] == ST_BLOB:
            self._send_blobs(r)
            r.sent_t = None
            return
        if m["status"] == ST_BUSY:
            return
        r.ack = m
        if m["status"] != 0:
            self._finish(r, SKIPPED if m["status"] == ST_UNSUPPORTED else FAILED, "ACK status %d (%s)" % (
                m["status"], lw.STATUS[m["status"]] if m["status"] < len(lw.STATUS) else "?"))
            return
        if r.step.probe == lw.P_IDENT:
            self.idented = True
        # lab.c waits for a GRANT after an ACK with ACK_SD (IDENT and EXIT), a Satiator or none: IDENT for one with
        # time in it (its card facts; with no card nothing is written), EXIT for any (none: it leaves at once).
        # R11's rerun (#20, 11:32Z): B (a MiSTer) got none once its first IDENT said no Satiator, so its EXITs never
        # left and its later IDENTs never ended.
        if r.step.probe == lw.P_EXIT:
            r.state = "away"            # (its SD window,) BYE, the game, then the disc again: done when it calls back
            r.deadline = self.port.now() + r.budget
            self._log("away", step=r.step.name, budget=r.budget)
            if m["flags"] & lw.ACK_SD:
                self._grant(r.seq, self.sd_window_ms if self.satiator else 0)
            return
        if m["flags"] & lw.ACK_SD and (self.satiator or r.step.probe == lw.P_IDENT):
            r.state = "sdfirst"
            self._grant(r.seq, self.sd_window_ms)
            return
        self._begin_running(r)

    def _begin_running(self, r):
        now = self.port.now()
        raw = bool(r.ack and r.ack["flags"] & lw.ACK_RAW)
        runner = self.runners.get(r.step.probe)
        if raw:
            r.state = "raw"
            r.raw_until = now + r.step.raw_s
            fields = window_fields(r.step.probe, r.params)
            r.raw_cap = max(r.step.raw_s + RAW_GRACE_S, fields / RAW_MIN_FPS + RAW_CAP_S if fields else 0.0)
            r.deadline = now + r.raw_cap
            if runner is not None and hasattr(runner, "raw_start"):
                runner.raw_start(r, self, now)
        else:
            r.state = "running"
            fields = window_fields(r.step.probe, r.params)     # a LINE ends on the disc's own count too
            r.deadline = now + max(r.step.budget + RESULT_GRACE_S,
                                   fields / RAW_MIN_FPS + RAW_CAP_S if fields else 0.0)
        self._log("step_running", step=r.step.name, seq=r.seq, raw=raw, until=round(r.deadline - now, 3))

    def _on_result(self, m):
        r = self.run
        if not r or m["seq"] != r.seq:
            self._log("result_again", seq=m["seq"])
            # a step already over, its RESULT late (S92161FE: B's slow DIALs, "no RESULT by the budget + 10 s"):
            # decoded and logged whole, the disc's dial record and ATD time with it
            late = self.__dict__.setdefault("late_results", lw.Results())
            try:
                whole = late.add(m) if m.get("parts") else None
            except (struct.error, IndexError, ValueError, UnicodeDecodeError) as e:
                whole = None
                self._log("result_late", seq=m["seq"], error=str(e))
            if whole is not None:
                step = next((h.step.name for h in self.history if h.seq == m["seq"]), None)
                res = whole.get("result") or {}
                self._log("result_late", seq=m["seq"], step=step, status=whole.get("status"),
                          common=whole.get("common"), result=_jsonable(res))
            self._grant(m["seq"], 0)    # a step already over (our GRANT was lost): no second window
            return
        if r.whole is not None:
            if r.state == "sd":
                # sent again while its window is open: the RESULT crossed our GRANT, and the disc may be inside an SD
                # command with its UART unpolled, so no byte goes now. A window that lapsed without SDDONE is over
                # (holding() judges the step), so a lost GRANT shows up as no SDDONE, not as a second window.
                self._log("result_again_in_window", seq=r.seq)
            elif r.state == "over":
                self._grant(r.seq, 0)
            return
        whole = r.parts.add(m)
        if whole is None:
            return
        r.whole = whole
        if r.state == "raw":
            runner = self.runners.get(r.step.probe)
            if runner is not None and hasattr(runner, "raw_end"):
                runner.raw_end(r, self, self.port.now())
        r.state = "result"
        status = whole["status"]
        body_ok = status == 0 or (r.step.probe == lw.P_IDENT and status in IDENT_BODY_STATUS) or \
            (r.step.probe == lw.P_DIAL and status == DIAL_BODY_STATUS)
        r.result = (whole.get("result") or {}) if body_ok else {}
        if whole.get("error"):
            r.why = "result body: %s" % whole["error"]
        r.helper["status"] = status
        r.helper["commons_agree"] = all(lw.parse(lw.T_RESULT, p)["common"] == whole["common"]
                                        for p in whole["raw_parts"])
        self._log("result", step=r.step.name, seq=r.seq, attempt=r.attempt, status=status, parts=m["parts"],
                  common=whole["common"], result=_jsonable(r.result), raw=[p.hex() for p in whole["raw_parts"]])
        runner = self.runners.get(r.step.probe)
        if runner is not None and hasattr(runner, "on_result"):
            runner.on_result(r, self)
        if self.stopped or self.run is not r:
            self._grant(r.seq, 0)
            return
        win = self.sd_window_ms if self.satiator else 0
        r.state = "sd" if win else "result"
        if not self._grant(r.seq, win) and win:
            r.state = "result"
        if r.state == "result":
            self._judge(r)

    def _grant(self, seq, window_ms):
        held = self.hold_until
        # the GRANT that opens a window goes out; one with no window (an older step's RESULT sent again, crossing
        # our GRANT) is a byte like any other and waits out an open window: the disc sends that RESULT again
        if window_ms:
            self.hold_until = None
        ok = self._send(lw.grant(self.session, seq, window_ms))
        self.hold_until = held
        if window_ms and ok:
            self.hold_until = self.port.now() + window_ms / 1000.0 + SD_GRACE_S
            self.hold_seq = seq
            self._log("sd_window", seq=seq, ms=window_ms)
        return ok

    # ---- steps ----

    def _next_step(self):
        if self.run is not None or not self.connected or self.holding():
            return
        if self.sdreq is not None and self.satiator and self.idented:
            self.sdreq = None               # a stopped session's too: its record is the stop's evidence (N7)
            self._grant(0, self.sd_window_ms)
            return
        if self.sd_backlog is not None and self.sd_backlog > SD_DRAIN_BELOW and self.satiator and self.idented:
            # the backlog drains between steps, not into the next one's buffer (0FF11EF: 151 KB carried into S5)
            self._log("sd_drain", pending=self.sd_backlog)
            self.sd_backlog = None
            self._grant(0, self.sd_window_ms)
            return
        if self.stopped:
            return
        if self.at_end and (not self.queue or self.queue[0][0].probe == lw.P_END):
            self._log("retries_at_end", steps=[s.name for s, _ in self.at_end])
            self.queue.extendleft(reversed(self.at_end))
            self.at_end = []
        if not self.queue:
            if not self.ended:
                self.ended = True
                self._log("session_end", steps=len(self.history),
                          not_done=[r.step.name for r in self.history if r.outcome != DONE])
            return
        step, attempt = self.queue[0]
        if step.probe != lw.P_IDENT and not self.idented:
            self.queue.appendleft((Step("S0 IDENT again", 0, lw.P_IDENT, budget=120), 0))
            step, attempt = self.queue[0]
        if step.probe != lw.P_IDENT and self.ready is not None and not self.ready():
            return                  # nothing but IDENT before the S0 gate has passed (again, after an EXIT)
        if self.next_ok and not self.next_ok(step, attempt):
            return
        self.queue.popleft()
        self.seq = (self.seq + 1) & 0xFFFF or 1
        r = Run(step, self.seq, attempt, self.port.now())
        if step.probe == lw.P_END:              # the summary screen shows the checker's count (rehearsal 1, N12)
            r.params = dict(done=sum(1 for x in self.history if x.outcome == DONE), steps=len(self.history))
            if self.end_lines is not None:      # #20 step 2: the measurements, on the TV and in the SD record
                try:
                    r.params["lines"] = list(self.end_lines())
                except Exception as e:          # noqa: BLE001 - a summary that cannot be made never stops END
                    self._log("end_lines", error=repr(e))
        if step.lead is not None:
            last = self.history[-1] if self.history else None
            bad = None
            if last is None or last.step is not step.lead:
                bad = "not right after its %s" % step.lead.name
            elif last.outcome != DONE:
                bad = "its %s was %s (%s)" % (step.lead.name, last.outcome, last.why)
            if bad:
                self._log("step", step=step.name, sstep=step.sstep, probe=lw.PROBES[step.probe], seq=r.seq,
                          attempt=attempt, unsent=bad, meta=step.meta)
                self._finish(r, FAILED, bad)
                return
        self.run = r
        runner = self.runners.get(step.probe)
        if runner is not None and hasattr(runner, "prepare"):
            runner.prepare(r, self)
        if r.skip:
            self._log("step", step=step.name, sstep=step.sstep, probe=lw.PROBES[step.probe], seq=r.seq,
                      attempt=attempt, skip=r.skip, meta=step.meta)
            self._finish(r, SKIPPED, r.skip)
            return
        self._log("step", step=step.name, sstep=step.sstep, probe=lw.PROBES[step.probe], seq=r.seq, attempt=attempt,
                  params=_jsonable(r.params), budget=r.budget, meta=step.meta)
        self._send_blobs(r)
        if not self._draining(r, self.port.now()):
            self._send_step(r)

    def _send_blobs(self, r):
        total = 0
        for blob, data in sorted(r.step.blobs.items()):
            for pkt in lw.load(self.session, blob, data):
                self._send(pkt)
            r.helper.setdefault("blobs", {})[blob] = dict(total=len(data), crc=lw.crc32(data))
            total += len(data)
        if total:
            # the line takes a while to carry them (the input stress's two scripts, 9 KB, ~6 s at 14400): no PING
            # until then, and one already out is not missed behind them (our Beetle pair: "lost console (no PONG)")
            now = self.port.now()
            self.last_tx = max(self.last_tx or now, now + total / BLOB_LINE_BPS)
            self.ping_out = None

    def _send_step(self, r):
        hs = self.port.hstamp()
        pkt = lw.step(self.session, r.seq, r.step.sstep, r.step.probe, r.attempt, hs,
                      min(0xFFFF, int(r.budget)), encode_params(r.step.probe, r.params))
        if self._send(pkt, idle=r.sent_t is None):
            if r.sent_t is not None:
                r.helper["step_resends"] = r.helper.get("step_resends", 0) + 1
            r.sent_t = self.port.now()
            r.helper.setdefault("step_h", []).append(list(struct.unpack(">QQ", hs)))

    def _judge(self, r):
        if r.state == "over":
            return
        runner = self.runners.get(r.step.probe)
        if runner is not None and hasattr(runner, "judge_ready") and not runner.judge_ready(r, self.port.now()):
            if r.state != "xwait":          # S5: the lab peer's rows are not in yet (tick judges it again)
                self._log("step_waits", step=r.step.name, seq=r.seq, attempt=r.attempt, why="the lab peer's %s" % (
                    "replay record" if getattr(r, "back", False) else "rows"))
            r.state = "xwait"
            return
        if getattr(r, "back", False):       # an EXIT step: its game's verdict
            problems = list(self.away_judge(r)) if self.away_judge else []
            self._finish(r, INCOMPLETE if problems else DONE, "; ".join(problems))
            return
        status = r.whole["status"] if r.whole else None
        problems = []
        if status not in (0, None) and not (r.step.probe == lw.P_IDENT and status in IDENT_BODY_STATUS):
            problems.append("status %s" % (lw.STATUS[status] if status < len(lw.STATUS) else status))
        if r.why:
            problems.append(r.why)
        if not problems:
            problems = list(self.checker(r))
        self._finish(r, DONE if not problems else INCOMPLETE if status == 0 else FAILED, "; ".join(problems))

    def _finish(self, r, outcome, why=""):
        if r.state == "over":
            return
        if r.state == "away" and outcome == FAILED and self.away_failed:
            self.away_failed(r)
        r.outcome, r.why, r.state = outcome, why, "over"
        if self.run is r:
            self.run = None
        self.history.append(r)
        self._log("step_over", step=r.step.name, seq=r.seq, attempt=r.attempt, outcome=outcome, why=why,
                  secs=round(self.port.now() - r.started, 3))
        if outcome in (FAILED, INCOMPLETE) and r.step.retry and not self.stopped and not r.no_retry:
            unit = ([r.step.lead] if r.step.lead is not None else []) + [r.step]
            if r.step.retry == "end":
                if r.attempt == 0:
                    self.at_end += [(s, 1) for s in unit]   # once, at the end
            elif r.attempt == 0:
                self.queue.extendleft(reversed([(s, 1) for s in unit]))     # once at once
            elif r.attempt == 1:
                self.at_end += [(s, 2) for s in unit]       # once more at the end
        later = getattr(self, "redo_after", None)
        if later is not None and later[0] == r.step.name:
            self.redo_after = None
            self.redo(*later)
        if self.on_done:
            self.on_done(r)

    def redo(self, name, attempt):
        """The lab peer redoes paired step `name` at `attempt` (it failed there): we redo it too, the same attempt at
        the same point (S92161FE: B redid lines alone, A had them done, and every redo ran with no peer). Nothing if we
        redo it ourselves already, or never ran it."""
        if self.stopped or self.ended:
            return
        ran = [r for r in self.history if r.step.name == name]
        if self.run is not None and self.run.step.name == name and not ran:
            ran = [self.run]
        if not ran or max(r.attempt for r in ran) >= attempt:
            return
        if any(s.name == name and a >= attempt for s, a in list(self.queue) + self.at_end):
            return
        if self.run is not None and self.run.step.name == name:
            self.redo_after = (name, attempt)       # we are still in it: once ours is over (_finish)
            return
        step = ran[-1].step
        unit = ([step.lead] if step.lead is not None else []) + [step]
        self._log("redo_with_peer", step=name, attempt=attempt)
        if attempt == 1 and step.retry is True:
            self.queue.extendleft(reversed([(s, attempt) for s in unit]))
        else:
            self.at_end += [(s, attempt) for s in unit]

    def stop(self, why):
        """Stop the session (the S0 gate, the other console): an ABORT for a running step, then nothing more."""
        if self.stopped:
            return
        self.stopped = why
        r = self.run
        if r is not None:
            if r.state not in ("raw", "over"):
                self._abort(r.seq, ABORT_STEP, why, step=r.step.name)
            self._finish(r, STOPPED, why)
        self.queue.clear()
        self.at_end = []
        self._log("session_stopped", why=why)

    def _abort(self, seq, reason, why, step=None, retried=False):
        """LAB_ABORT, logged as an "abort" event (rehearsal 2, O2: N5's abort showed only as the stale RESULT and the
        next ACK). sent False: it could not go (a window, no call); retried: the caller tries again each tick, so only
        the one that went is logged."""
        sent = self._send(lw.abort(self.session, seq, reason))
        if sent or not retried:
            self._log("abort", seq=seq, reason=reason, why=why, step=step, sent=sent)
        return sent

    # ---- time ----

    def next_due(self):
        now = self.port.now()
        due = []
        if self.hold_until is not None:
            due.append(self.hold_until)
        r = self.run
        if r is not None and r.state == "send" and self.connected:
            if r.drain_t is not None and not r.drained:
                due.append(min(now + 0.05, r.drain_t + DRAIN_MAX_S))
            else:
                due.append(now if r.sent_t is None else r.sent_t + STEP_RESEND_S)
        if r is not None and r.deadline is not None and r.state != "xwait":
            due.append(r.deadline)
        if r is not None and r.state == "xwait":
            due.append(now + 0.1)
        if r is not None and r.state == "raw":
            runner = self.runners.get(r.step.probe)
            if runner is not None and hasattr(runner, "raw_due"):
                d = runner.raw_due(r, self, now)
                if d is not None:
                    due.append(d)
        if self.connected and self.idented and not self.in_raw() and self.hold_until is None:
            due.append((self.last_tx or now) + PING_IDLE_S)
            if self.ping_out:
                due.append(self.ping_out[1] + PONG_WAIT_S)
        if self.dropped_at is not None:
            due.append(self._back_by())
        if r is None and self.connected and not self.stopped and not self.ended:
            due.append(now + (0.25 if self.next_ok else 0.0))
        return max(0.0, min(due) - now) if due else None

    def _back_by(self):
        r = self.run
        t = self.dropped_at + CALL_BACK_S
        return max(t, r.deadline) if r is not None and r.state == "away" and r.deadline else t

    def tick(self):
        now = self.port.now()
        self.holding()
        if self.stopped and not self.stop_told and self.connected and self.idented:
            # the console's screen says so (rehearsal 1, N7: it still said "S0 IDENT done: ok"); a raw or SD window
            # holds it until the window is over
            self.stop_told = self._abort(0xFFFF, ABORT_STOPPED, self.stopped, retried=True)
        r = self.run
        if self.dropped_at is not None and now >= self._back_by() and not self.stopped:
            self._log("console_lost", why="no call back in time")
            self.dropped_at = None
            self.lost, self.lost_t = True, now
            if r is not None:
                self._finish(r, FAILED, "the console did not call back")
            return
        if r is not None and r.state == "raw":
            runner = self.runners.get(r.step.probe)
            if runner is not None and hasattr(runner, "raw_tick"):
                runner.raw_tick(r, self, now)
        if r is not None and r.state == "xwait":
            self._judge(r)
            r = self.run
        if r is not None and r.state == "send" and self.connected and \
                (r.sent_t is None or now - r.sent_t >= STEP_RESEND_S) and not self._draining(r, now):
            self._send_step(r)
        if r is not None and r.state == "away" and now >= r.deadline:
            self._finish(r, FAILED, "the console did not come back within the step's budget")
        elif r is not None and r.state in ("running", "raw", "sdfirst") and r.deadline is not None \
                and now >= r.deadline:
            if r.state == "raw":
                runner = self.runners.get(r.step.probe)
                if runner is not None and hasattr(runner, "raw_end"):
                    runner.raw_end(r, self, now)
                r.state = "result"
                why = "no RESULT in the raw window's cap (%.0f s)" % getattr(r, "raw_cap", r.step.raw_s + RAW_GRACE_S)
            else:
                why = "no RESULT by the budget + %.0f s (or its fields at %.0f a second + %.0f s)" % (
                    RESULT_GRACE_S, RAW_MIN_FPS, RAW_CAP_S)
            # the disc may still be running it (its budget is in its own fields): ended there too, so the next step
            # is not "busy" until it runs out (rehearsal 1, N5); its RESULT, if one comes, is then a stale one
            self._abort(r.seq, ABORT_STEP, why, step=r.step.name)
            self._finish(r, FAILED, why)
        if self.connected and self.idented and not self.in_raw() and not self.holding():
            if self.ping_out and now - self.ping_out[1] >= PONG_WAIT_S:
                self.misses += 1
                self._log("pong_missed", n=self.ping_out[0], misses=self.misses)
                self.ping_out = None
                if self.misses >= PONG_MISSES:
                    self._lost_console()
            if self.ping_out is None and (self.last_tx is None or now - self.last_tx >= PING_IDLE_S):
                self._ping(now)
        self._next_step()

    def _ping(self, now):
        self.ping_n = (self.ping_n + 1) & 0xFFFF
        if not self._send(lw.ping(self.session, self.ping_n, self.port.hstamp())):
            return False
        self.ping_out = (self.ping_n, now)
        self.ping_t[self.ping_n] = now
        while len(self.ping_t) > 16:
            del self.ping_t[next(iter(self.ping_t))]
        return True

    def _draining(self, r, now):
        """True while a FIFO step waits, before its first STEP, for the path down to drain: a PONG to a PING sent
        after the wait began (on_msg), or DRAIN_MAX_S passed. One PING goes at once; later ones are the keepalive's."""
        if r.step.probe != lw.P_FIFO or r.sent_t is not None or r.drained or not self.idented:
            return False
        if r.drain_t is None:
            r.drain_t = now
            self._log("drain", step=r.step.name, seq=r.seq)
            self.ping_out = None
            self._ping(now)
        elif now - r.drain_t >= DRAIN_MAX_S:
            r.drained = True
            r.helper["drain_s"] = None
            self._log("drain_timeout", step=r.step.name, seq=r.seq, waited_s=DRAIN_MAX_S)
            return False
        return True

    def _lost_console(self):
        self.misses = 0
        self.lost = True
        self._log("console_silent", why="%d PINGs with no PONG in %.0f s each" % (PONG_MISSES, PONG_WAIT_S))
        r = self.run
        if r is not None and r.state != "away":
            self._finish(r, FAILED, "lost console (no PONG)")

    def summary(self):
        out = collections.OrderedDict()
        for r in self.history:
            out.setdefault(r.step.name, []).append(dict(attempt=r.attempt, outcome=r.outcome, why=r.why))
        return out


class Parts:
    """LAB_RESULT parts in (R3: the head and common block in each), the whole result out once every part is in, as
    labwire.Results, but a body that does not decode is an error on the result, not an exception."""

    def __init__(self):
        self.got = {}

    def add(self, d):
        self.got[d["part"]] = d
        if len(self.got) < d["parts"] or any(i not in self.got for i in range(d["parts"])):
            return None
        whole = dict(self.got[0])
        whole["body"] = b"".join(self.got[i]["body"] for i in range(d["parts"]))
        whole["raw_parts"] = [self.got[i]["raw"] for i in range(d["parts"])]
        whole["body"], miss = lw.split_misses(whole["body"], whole.get("common"))
        try:
            whole["result"] = lw.decode_result(whole["probe"], whole["body"]) if whole["body"] else {}
            if miss:
                whole["result"]["missed_at"] = miss
        except (struct.error, IndexError, ValueError, UnicodeDecodeError) as e:
            whole["result"], whole["error"] = {}, str(e)
        return whole


def shuffled(items, seed):
    """A fixed shuffle: both helpers of a session get the same order from its id."""
    items = list(items)
    random.Random(seed).shuffle(items)
    return items


def _jsonable(v):
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (bytes, bytearray)):
        try:
            s = bytes(v).decode("ascii")
            if all(32 <= ord(c) < 127 or c in "\r\n" for c in s):
                return s
        except UnicodeDecodeError:
            pass
        return "hex:" + bytes(v).hex()
    return v
