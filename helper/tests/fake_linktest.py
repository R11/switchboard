#!/usr/bin/env python3
"""A fake `linktest` disc for lab mode (#20): the disc side of notes/lab-interface.md, sections 1-7 and the disc's
resolutions in section 9, over the helper's normal Saturn socket as the other suites' fake Saturns do. It speaks
labwire's layouts (the same ones linktest/lab*.c does): ACK and RESULT for each LAB_STEP, PONG for PING, its SD record
only inside granted windows (IDENT's manifest read too, R9), SDREQ when records wait, BYE and a redial for DIAL, the
SD window then BYE for EXIT, and FIFO and SEAT as raw windows (SEAT with sbhelper's lsnet parser and sender at 10 x 2
bytes). Faults come from its config (FakeDisc.DEFAULTS): delays, error statuses, a lost call, a silent console, an
SD write that overruns its window.

In process (tests): FakeDisc(clock, cfg) with feed()/tick()/take() under any clock; Client wraps it on a socket.
As a process:  python3 fake_linktest.py --port 20011 [--config faults.json] [--seconds 600]
"""

import argparse
import importlib.util
import json
import os
import socket
import struct
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

FIELD_S = 1 / 60.0
SEAT_FIFO = 16                  # the UART's receive FIFO
FRT_HZ = 28636360 / 128.0       # phi/128 (NTSC)
TPF = int(round(FRT_HZ * FIELD_S))
HELLO_CAPS = 0x5F | 0x1000


def load_sb():
    mod = sys.modules.get("sbhelper")
    if mod is not None:
        return mod
    spec = importlib.util.spec_from_file_location("sbhelper", os.path.join(os.path.dirname(HERE), "sbhelper.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def manifest(front="aether", discs=None, commit="672e9c0", build="0.3-abcdef0", schema=2):
    """An ONLINE.MAN (the 17:09Z spec) listing {disc: (match id, Track 01 md5)}."""
    rows = [{"disc": d, "match_id": m, "cue": "/AetherOnlineGames/%s/%s.cue" % (d, d),
             "track01": "/AetherOnlineGames/%s/%s (Track 01).bin" % (d, d), "track01_md5": h}
            for d, (m, h) in sorted((discs or {}).items())]
    return json.dumps({"format": 1, "front": front, "aether_build": build, "switchboard_commit": commit,
                       "games_json_schema": schema, "written": "2026-12-04T18:00:00Z", "discs": rows}).encode()


class FakeDisc:
    DEFAULTS = dict(
        go_ver=2, caps=0x7FF, hello_lab=True, version="261204", commit="672e9c0", satiator=True, firmware="163",
        aether=True, manifest=None, connect=b"CONNECT 14400/ARQ",
        delay_s=0.04,               # the modem leg, one way, each direction
        ack_delay_s=0.0,
        silent_from=None,           # from this time on (its clock) the disc sends nothing at all
        drop_call_in=None,          # a probe name: the call drops (DCD low) half way through that step, once
        redial_s=6.0,               # a hang-up to the next call (BYE, 2 s, DreamPi recovery, dial, train)
        exit_back_s=20.0,           # EXIT: the game, then the disc again
        sd_write_s=0.3,
        sd_overrun=False,           # every window's writes take the window + 1 s, with an overrun
        status={},                  # probe name -> RESULT status
        unsupported=(),             # probe names ACKed with status 4
        dial_answer=None,           # per command result name ("OK", "ERROR", ...)
        sd_dir=None,                # the SD card (a folder); None: in memory
        seat_hash_bad=False,        # the disc's SEAT hash differs from the helper's (W6)
        backlog_after=None,         # {probe name: s}: once, when a raw window of that probe ends, the path down still
                                    # holds that long of it (a HOLD's tail, #20 step 2): what the helper sends next
                                    # comes only then, all at once
        seat_fifo=False,            # SEAT reads a 16-byte UART FIFO once a field (labseat.c): more bytes in between
                                    # overrun it, and lsnet.h drops what it holds and resyncs (rx_bad)
        seat_lose=(),               # SEAT runs whose bundle the modem leg loses, once each
        stall_every_s=0.2,          # SEAT's stall(): LS_STALL as the wait begins, then one every 0x2000 spins; R11's
                                    # pair (#20, 12-05 18:06Z): a stalled console's packets came 195-200 ms apart on
                                    # the MiSTer, 160-240 on the Mac's Beetle (the seats log's slips)
        dial_fallback=False,        # every DIAL falls back to the modem's defaults (its result says so)
        missed={},                  # probe name -> the fields missed its common block reports
        satiator_unknown=False,     # IDENT says it could not tell whether a Satiator is there (byte 0)
        no_result=(),               # probe names whose RESULT never comes (the step is ACKed, then nothing)
        tpf16={},                   # probe name -> the ticks per field x16 its common block reports
        dial_atd=1500,              # a DIAL's ATD -> CONNECT fields (None: not measured)
        dial_missed=0,              # the fields a DIAL's blocking modem I/O kept from the polled count
        end_window_short=0,         # END's window writes this many bytes less than were waiting (O3)
        answered=None,              # callable() -> bool: a dial now reaches the helper (False: DreamPi not listening)
        sd_window_bytes=None,       # a window writes at most this many bytes of whole records (labsd.c: 8 x 2 KB)
        backlog=0,                  # bytes of BULK records waiting from the start of the session (earlier steps' logs)
        sdreq_after_window_s=0.2,   # after a window, the next SDREQ (records still waiting) comes this much later
        fps=60.0,                   # the console's fields a second (an emulator under load runs slower): its field
                                    # count, a LINE's length and a step's budget (budget x 60 fields) go by it
    )

    def __init__(self, clock, cfg=None, sb=None):
        self.sb = sb or load_sb()
        import labwire as lw
        lw.sb = self.sb
        self.lw = lw
        self.clock = clock
        self.cfg = dict(self.DEFAULTS, **(cfg or {}))
        self.t0 = clock()
        self.session = None
        self.out = []               # (when, bytes) to the helper
        self.inq = []               # (when, bytes) from the helper
        self.down_until = 0.0       # backlog_after: nothing from the helper arrives before this
        self.parser = lw.parser()
        self.connected = False
        self.want_close = False
        self.connect_at = clock()
        self.steps = {}
        self.cur = None
        self.results = {}           # seq -> [packets, tries, next t]
        self.records = []           # SD records waiting for a window
        self.sd = bytearray()
        self.windows = []
        self.blobs = {}
        self.last_rx = clock()
        self.sd_busy = None         # the window being written
        self.sdreq_t = None
        self.dropped_once = False
        self.raw = None
        self.line = None
        self.seat = None
        self.rx_stamp = (None, 0, (0, 0))
        self.log = []
        self.calls = 0
        self.after_exit = False
        self.rx_log = []            # (when it arrived, bytes): what reached the disc
        self.win_log = []           # [GRANT arrived, SDDONE sent]: its SD windows
        self.aborts = []            # (seq, reason) of every LAB_ABORT

    # ---- clocks ----

    def fs(self):
        return 1.0 / self.cfg["fps"]

    def field(self):
        return int((self.clock() - self.t0) / self.fs())

    def stamp(self):
        return self.field(), int(((self.clock() - self.t0) % self.fs()) / self.fs() * FIELD_S * FRT_HZ) & 0xFFFF

    def silent(self):
        s = self.cfg["silent_from"]
        return s is not None and self.clock() >= s

    # ---- the call ----

    def hello_frames(self):
        sb, lw = self.sb, self.lw
        caps = HELLO_CAPS | (lw.CAP_LAB if self.cfg["hello_lab"] else 0)
        hello = bytes([5]) + struct.pack(">II", caps, sb.LT_MATCH) + bytes([9]) + b"LINK TEST"
        go = lw.go_body(self.cfg["connect"], b"\\N3W2", self.cfg["caps"], b"%s-%s" % (
            self.cfg["version"].encode(), self.cfg["commit"].encode()), go_ver=self.cfg["go_ver"])
        return sb.encode(sb.T_HELLO, 1, hello), sb.encode(sb.T_LT_GO, 2, go)

    def on_connected(self):
        self.connected, self.want_close, self.connect_at = True, False, None
        self.calls += 1
        self.parser = self.lw.parser()
        self.inq, self.out = [], []
        self.last_rx = self.clock()
        if self.after_exit:                 # a fresh boot: no session until IDENT
            self.after_exit = False
            self.session, self.steps, self.cur, self.results = None, {}, None, {}
        for seq, st in self.steps.items():
            if st.get("redial") and not st.get("done"):
                st["redial"] = False
                self._complete(seq)         # DIAL's RESULT arrives on the new call
        for k in self.results:
            self.results[k][2] = self.clock() + 0.3

    def begin_again(self):
        """The Saturn began again with the call still up (a reset, or a MiSTer core load): main()'s connect() finds
        DCD high and sends HELLO and LT_GO on the same call, "call already up"; lab mode is off until an IDENT."""
        self.cfg["silent_from"] = None
        self.cfg["connect"] = b"call already up: CONNECT unknown"
        self.session, self.steps, self.cur, self.results, self.records = None, {}, None, {}, []
        self.raw = self.line = self.seat = self.sd_busy = None
        self.parser = self.lw.parser()
        self.inq, self.out = [], []
        self.last_rx = self.clock()
        self.log.append(("began again", round(self.clock(), 3)))

    def on_closed(self):
        self.connected = False
        if self.connect_at is None:
            self.connect_at = self.clock() + self.cfg["redial_s"]

    def hang_up(self, why, back_s, bye=True):
        if bye:
            self._send(self.lw.ctrl(0x04, b"\x00"))
        self.want_close = True
        self.connect_at = self.clock() + back_s
        self.log.append(("hangup", why, round(self.clock(), 3)))

    # ---- bytes ----

    def feed(self, data):
        self.inq.append((max(self.clock() + self.cfg["delay_s"], self.down_until), bytes(data)))

    def take(self):
        now = self.clock()
        due = b"".join(b for t, b in self.out if t <= now)
        self.out = [(t, b) for t, b in self.out if t > now]
        return due

    def _send(self, pkt, extra=0.0):
        if self.silent() or not self.connected or self.want_close:
            return
        self.out.append((self.clock() + self.cfg["delay_s"] + extra, pkt))

    def _lab(self, typ, body):
        self._send(self.lw.ctrl(typ, body))

    def _note(self, what, arg=0):
        self.records.append(self.lw.record(self.lw.R_NOTE, struct.pack(">BI", what, arg) +
                                           struct.pack(">IH", *self.stamp())))

    # ---- time ----

    def tick(self):
        now = self.clock()
        if self.sd_busy is not None and now >= self.sd_busy["until"]:
            self._sd_done()
        due = [b for t, b in self.inq if t <= now]
        self.inq = [(t, b) for t, b in self.inq if t > now]
        for b in due:
            self._in(b)
        if not self.connected or self.want_close:
            return
        if self.raw is not None:
            self._raw_tick(now)
            return
        if self.line is not None:
            self._line_tick(now)
        st = self.steps.get(self.cur) if self.cur is not None else None
        if st is not None and not st.get("done"):
            drop = self.cfg["drop_call_in"]
            if drop and not self.dropped_once and self.lw.PROBES[st["probe"]] == drop and st.get("until") and \
                    now >= (st["t"] + st["until"]) / 2:
                self.dropped_once = True
                self.line = None
                self._complete(self.cur, 8, send=False)
                self._note(1)
                self.hang_up("call lost", self.cfg["redial_s"], bye=False)
                return
            if st.get("until") is not None and now >= st["until"]:
                self._complete(self.cur)
            elif st.get("budget") and now - st["t"] >= st["budget"] / FIELD_S * self.fs() and \
                    st.get("until") is not None:
                self._complete(self.cur, 3)
            elif now - self.last_rx >= 15.0 and self.sd_busy is None:
                self._note(3)
                self._complete(self.cur, 9)
        if self.sd_busy is None:
            for seq in list(self.results):
                pkts, tries, at = self.results[seq]
                if now >= at:
                    if tries >= 10:
                        del self.results[seq]
                        self._note(5, seq)
                        continue
                    for p in pkts:
                        self._send(p)
                    self.results[seq] = [pkts, tries + 1, now + 1.0]
            idle = self.cur is None or self.steps.get(self.cur, {}).get("done")
            due = any(r[2] != self.lw.R_SDW for r in self.records)      # an SDW alone is not due (labsd.c)
            if idle and due and self.session is not None and not self.results and \
                    (self.sdreq_t is None or now - self.sdreq_t >= 3.0):
                self.sdreq_t = now
                self._lab(self.lw.T_SDREQ, self.lw.sdreq_body(self.session, sum(len(r) for r in self.records)))

    def _in(self, data):
        if self.silent():
            return
        self.last_rx = self.clock()
        self.rx_log.append((self.clock(), len(data)))
        if self.raw is not None:
            self._raw_in(data)
            return
        lw = self.lw
        for sync, head, total in self.parser.feed(data):
            if sync == self.sb.LT_CTRL and head and 0x20 <= head[0] <= 0x25:
                m = lw.parse_h2s(head[0], bytes(head[1:]))
                if m is not None:
                    self._on_lab(m)
            elif sync in (lw.B6, lw.B7, self.sb.LT_ECHO) and self.line is not None:
                self._line_rx(sync, head)

    # ---- lab messages ----

    def _on_lab(self, m):
        lw = self.lw
        t = m["type"]
        if t == lw.T_STEP and m["probe"] == lw.P_IDENT and m["session"] != self.session:
            if self.session is not None:    # lab.c's new_session: the old session's state and its unwritten records go
                self.steps, self.cur, self.results, self.records = {}, None, {}, []
            self.session = m["session"]
            self.records.append(lw.record(lw.R_HEAD, struct.pack(">BI", 1, self.session)))
            for _ in range(self.cfg["backlog"] // 1207):
                self.records.append(lw.record(lw.R_BULK, bytes(1200)))
        if self.session is None or m["session"] != self.session:
            return
        if t == lw.T_PING:
            st = self.steps.get(self.cur, {}) if self.cur is not None else {}
            self._lab(lw.T_PONG, lw.pong_body(self.session, m["n"], self.stamp(), self.stamp(),
                                              1 if self.cur is not None and not st.get("done") else 0, self.cur or 0))
        elif t == lw.T_STEP:
            self._on_step(m)
        elif t == lw.T_GRANT:
            self._on_grant(m)
        elif t == lw.T_LOAD:
            b = self.blobs.get(m["blob"])
            if b is None or len(b) != m["total"]:
                b = self.blobs[m["blob"]] = bytearray(m["total"])
            b[m["off"]:m["off"] + len(m["piece"])] = m["piece"]
        elif t == lw.T_ABORT:
            self.aborts.append((m["seq"], m["reason"]))
            if self.cur is not None and m["seq"] in (self.cur, 0xFFFF):
                self._complete(self.cur, 1)

    def _ack(self, seq, probe, status, flags=0, arg=0):
        return self.lw.ctrl(self.lw.T_ACK, self.lw.ack_body(self.session, seq, probe, status, self.stamp(), flags, arg))

    def _on_step(self, m):
        lw = self.lw
        seq = m["seq"]
        st = self.steps.get(seq)
        if st is not None:                  # a resend: the ACK again; it never runs twice
            if st.get("ack"):
                self._send(st["ack"])
            return
        if self.cur is not None and not self.steps[self.cur].get("done"):
            self._send(self._ack(seq, m["probe"], 6))
            return
        name = lw.PROBES[m["probe"]] if m["probe"] < len(lw.PROBES) else "?"
        status, flags = 0, 0
        try:
            p = lw.parse_params(m["probe"], m["params"])
        except ValueError:
            p, status = {}, 5
        if name in self.cfg["unsupported"] or m["probe"] >= len(lw.PROBES):
            status = 4
        if status == 0 and m["probe"] == lw.P_DIAL and any(lw.dial_refused(t) for _, t in p.get("cmds", [])):
            status = 5                      # R17: a command that changes a modem for good
        if status == 0 and m["probe"] in (lw.P_SEAT, lw.P_DECODE) and p.get("blob"):
            blob = self.blobs.get(p["blob"])
            if blob is None or lw.crc32(bytes(blob)) != p["crc"]:
                self._send(self._ack(seq, m["probe"], 7, 0, 0))
                return
        if status == 0 and (m["probe"] in (lw.P_IDENT, lw.P_EXIT)):
            flags |= lw.ACK_SD              # lab.c: IDENT and EXIT always wait for a GRANT, a Satiator or none
        if status == 0 and m["probe"] in (lw.P_FIFO, lw.P_SEAT):
            flags |= lw.ACK_RAW
        ack = self._ack(seq, m["probe"], status, flags)
        st = dict(probe=m["probe"], sstep=m["sstep"], attempt=m["attempt"], t=self.clock(), params=p, ack=ack,
                  budget=m["budget"], start=self.stamp())
        self.steps[seq] = st
        self.records.append(lw.record(lw.R_STEP, struct.pack(">I", self.session) + bytes(m["params"]) +
                                      struct.pack(">IH", *self.stamp())))
        self._send(ack, self.cfg["ack_delay_s"])
        if status != 0:
            st["done"] = True
            return
        self.cur = seq
        self._run(seq, st, p)

    def _run(self, seq, st, p):
        lw = self.lw
        probe, now = st["probe"], self.clock()
        if probe == lw.P_IDENT:
            st["wait_sd"] = True            # the card facts wait for a window with time in it (R9), card or none
        elif probe == lw.P_LINE:
            st["until"] = now + p["fields"] * self.fs()
            self.line = dict(seq=0, sent={}, rtts=[], up=0, down=0, upb=0, downb=0, stamped=p["stamped"],
                             size=p["size"], next=now)
        elif probe == lw.P_DIAL:
            st["redial"] = True
            self.hang_up("dial", self.cfg["redial_s"])
        elif probe in (lw.P_FIFO, lw.P_SEAT):
            total = p["fields"] if probe == lw.P_SEAT else p["steps"] * p["fields_per_step"]
            silence = (p.get("silence") or 180) * FIELD_S if probe == lw.P_SEAT else 3.0
            # seat_fps: a SEAT window ends on the console's own field count (labseat.c), a slower console's later
            per = self.fs() if probe == lw.P_SEAT and self.cfg.get("seat_fps") else FIELD_S
            if probe == lw.P_FIFO and p.get("pause"):
                silence = 1e9               # the pause and the drain are silent by design (labprobe.c)
            self.raw = dict(seq=seq, probe=probe, p=p, until=now + total * per, last=now, per_field={},
                            silence=silence, field0=self.field())
            if probe == lw.P_SEAT:
                self._seat_start(p)
        elif probe == lw.P_EXIT:
            st["exit"] = True               # its GRANT (a window or none) is the way out (lab.c's grant())
        else:
            st["until"] = now

    def _exit(self, seq):
        self.steps[seq]["done"] = True
        self.cur = None
        self.after_exit = True
        self.hang_up("exit", self.cfg["exit_back_s"])

    def _complete(self, seq, status=None, send=True):
        lw = self.lw
        st = self.steps[seq]
        st["done"] = True
        probe = st["probe"]
        status = self.cfg["status"].get(lw.PROBES[probe], 0) if status is None else status
        st["status"] = status
        body = self._body(st) if status == 0 or probe == lw.P_IDENT else b""
        if probe == lw.P_IDENT and status == 0:
            status = st.get("ident_status", 0)
        irq_off = (st.get("params") or {}).get("irq", 1) == 0
        com = lw.common_block(st.get("start", self.stamp()), self.stamp(), self.cfg["missed"].get(lw.PROBES[probe], 0),
                              self.cfg["tpf16"].get(lw.PROBES[probe], 0 if irq_off else TPF * 16), 40, 1200)
        pkts = lw.result_packets(self.session, seq, st["sstep"], probe, st["attempt"], status, com, body)
        for pk in pkts:
            self.records.append(lw.record(lw.R_RESULT, self.sb.LtParser(lw.LAB_MIN).feed(pk)[0][1]))
        if self.cur == seq:
            self.cur = None
        if lw.PROBES[probe] in self.cfg["no_result"]:
            send = False
        self.results[seq] = [pkts, 0, self.clock() if send else self.clock() + 1e9]

    def _body(self, st):
        lw, probe, p, cfg = self.lw, st["probe"], st.get("params") or {}, self.cfg
        if probe == lw.P_IDENT:
            if not cfg["satiator"]:
                st["ident_status"] = 11
                return lw.ident_result(cfg["version"], cfg["commit"], cfg["caps"], satiator=2, aether=0,
                                       go_ver=cfg["go_ver"])
            if cfg["manifest"] is None:
                st["ident_status"] = 12
            elif len(cfg["manifest"]) > 4096:                   # as the disc: status 13, nothing forwarded
                st["ident_status"] = 13
                return lw.ident_result(cfg["version"], cfg["commit"], cfg["caps"], satiator=1,
                                       firmware=cfg["firmware"], aether=int(cfg["aether"]), manifest=None, status=13,
                                       go_ver=cfg["go_ver"])
            return lw.ident_result(cfg["version"], cfg["commit"], cfg["caps"],
                                   satiator=0 if cfg["satiator_unknown"] else 1, firmware=cfg["firmware"],
                                   aether=int(cfg["aether"]), manifest=cfg["manifest"], go_ver=cfg["go_ver"])
        if probe == lw.P_LINE:
            ln = self.line or st.get("line") or dict(rtts=[], up=0, down=0, upb=0, downb=0)
            st["line"], self.line = ln, None
            return lw.line_result(ln["upb"], ln["downb"], ln["up"], ln["down"], max(0, ln["up"] - ln["down"] - 3), 0,
                                  0, 0, len(ln["rtts"]), lw.stats(ln["rtts"]))
        if probe == lw.P_DIAL:
            ans = cfg["dial_answer"] or ["OK"] * len(p["cmds"])
            return lw.dial_result(p["setup"], [(fl, ans[i] if i < len(ans) else "OK", "%s\n" % (
                ans[i] if i < len(ans) else "OK")) for i, (fl, _) in enumerate(p["cmds"])],
                cfg["connect"].decode(), cfg["dial_atd"], 1 if cfg["dial_fallback"] else 0, cfg["dial_missed"])
        if probe == lw.P_FIFO:
            per = st.get("per_step") or [0] * p["steps"]
            holds = st.get("holds") or [None] * p["steps"]
            return lw.fifo_result([dict(taken=n, lost=0, overruns=0, overrun_fields=0, most=16,
                                        hist=[0] * 16 + [max(1, n // 16)] + [0] * 32, **(
                                            dict(hold=h) if h is not None else {})) for n, h in zip(per, holds)])
        if probe == lw.P_DECODE:
            rows = self.sb.LsDownParser(p["seats"], p["padw"]).feed(bytes(self.blobs.get(p["blob"], b"")))
            crc = 0
            for _, row in rows:
                crc = zlib.crc32(row, crc)
            return lw.decode_result_body(len(rows), (10, 12, 20), 12 * len(rows), 2, crc & 0xFFFFFFFF)
        if probe == lw.P_XOR:
            return lw.xor_result((5, 6, 9), 1, p["groups"], p["groups"])
        if probe == lw.P_SEAT:
            s = self.seat
            hist = [0] * 64
            for n in s["per_field"].values():
                hist[min(63, n)] += 1
            return lw.seat_result(hist, overruns=s["overruns"], overrun_fields=s["overruns"],
                                  rx_bad=s["down"].bad + s["overruns"], stall_fields=s["stall_fields"],
                                  stall_list=s["stalls"], longest=max([x[2] for x in s["stalls"]] or [0]),
                                  runs=s["run"], last_run=s["run"] - 1 if s["run"] else None, presses=s["presses"],
                                  sent_presses=s["sent_presses"], hashes=s["hashes"], gap=40,
                                  ended=1 if s.get("by_silence") else 0, stress=self._stress_body())
        if probe == lw.P_END:
            # as end_body: the attempts before END and their status 0, the bytes buffered now (END's own STEP
            # record among them), then the END record itself, which END's window writes with them (O3)
            before = [x for x in self.steps.values() if x is not st]
            body = lw.end_result(len(before), sum(1 for x in before if x.get("status", 0) == 0 and x.get("done")),
                                 0, len(self.sd), len(self.windows), 0, sum(len(r) for r in self.records))
            self.records.append(lw.record(lw.R_END, body))
            st["end_window"] = True
            return body
        return b""

    def _stress_body(self):
        x = (self.seat or {}).get("stress")
        if not x:
            return None
        return dict(sent_crc=x["sent_crc"], sent_n=x["sent_n"],
                    seats=[dict(seat=y["seat"], crc=y["crc"], applied=y["applied"], bad=y["bad"], log=y["log"])
                           for y in x["seats"]])

    # ---- SD windows ----

    def _on_grant(self, m):
        seq, ms = m["seq"], m["ms"]
        if seq in self.results:
            del self.results[seq]
        st = self.steps.get(seq)
        if st is not None and st.get("wait_sd") and not ms:
            return                          # R9: IDENT waits for a window with time in it
        if not ms:
            if st is not None and st.get("exit") and not st.get("done"):
                self._exit(seq)             # a GRANT with no window: EXIT goes at once
            return
        took = ms / 1000.0 + 1.0 if self.cfg["sd_overrun"] else self.cfg["sd_write_s"]
        if not self.cfg["satiator"]:
            took = FIELD_S                  # labsd_window with no card: the card facts, nothing written
        self.sd_busy = dict(seq=seq, ms=ms, until=self.clock() + took, took=took)
        self.win_log.append([self.clock(), None])
        if st is not None and st.get("exit"):
            self._note(8)

    def _sd_done(self):
        w, self.sd_busy = self.sd_busy, None
        lw = self.lw
        cap, n = self.cfg["sd_window_bytes"], 0
        if self.cfg["satiator"]:
            while n < len(self.records) and (cap is None or not n or
                                             sum(len(r) for r in self.records[:n + 1]) <= cap):
                n += 1
        data = b"".join(self.records[:n])
        self.records = self.records[n:]
        # lab.c: a window clears its SDREQ; the next goes at a later lab_poll, behind the SDDONE on the line
        self.sdreq_t = self.clock() - 3.0 + self.cfg["sdreq_after_window_s"]
        st = self.steps.get(w["seq"])
        if st is not None and st.get("end_window") and self.cfg["end_window_short"]:
            data = data[:-self.cfg["end_window_short"]]
        self.sd += data
        if self.cfg["sd_dir"]:
            path = os.path.join(self.cfg["sd_dir"], ("aether/LAB/" if self.cfg["aether"] else "LAB/") +
                                lw.record_name(self.session))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "ab") as f:
                f.write(data)
        fields = int(w["took"] / FIELD_S)
        self.win_log[-1][1] = self.clock()
        self.windows.append((w["seq"], len(data), self.clock()))
        self.last_rx = self.clock()
        done = lw.sddone_body(self.session, 0, len(data), 2 + 2 * max(1, len(data) // 2048), fields, (fields, 100),
                              1 if self.cfg["sd_overrun"] else 0, pending=sum(len(r) for r in self.records))
        self._lab(lw.T_SDDONE, done)
        self.records.append(lw.record(lw.R_SDW, done[4:19]))    # as the disc: the window's SDDONE, in the next one
        if st is not None and st.get("wait_sd"):
            st["wait_sd"] = False
            self._complete(w["seq"])
        elif st is not None and st.get("exit"):
            self._exit(w["seq"])

    # ---- LINE ----

    def _line_tick(self, now):
        ln, lw = self.line, self.lw
        while ln is not None and now >= ln["next"]:
            ln["next"] += FIELD_S
            ln["seq"] = (ln["seq"] + 1) & 0xFFFF
            f, frt = self.stamp()
            ln["sent"][ln["seq"]] = (f, frt)
            if ln["stamped"]:
                src, rseq, rx = self.rx_stamp
                pkt = lw.b5(ln["seq"], (f, frt), src, rseq, rx, ln["size"])
            else:
                pkt = self.sb.lt_pack(self.sb.LT_UP, bytes([ln["seq"] & 0xFF, (f >> 8) & 0xFF, f & 0xFF]),
                                      max(6, ln["size"]))
            ln["up"] += 1
            ln["upb"] += len(pkt)
            self._send(pkt)

    def _line_rx(self, sync, head):
        ln, lw = self.line, self.lw
        f, frt = self.stamp()
        ln["down"] += 1
        ln["downb"] += len(head) + 3
        if sync == lw.B6:
            seq = struct.unpack(">H", head[:2])[0]
            sent = ln["sent"].pop(seq, None)
            if sent is not None:
                ln["rtts"].append(lw.span256(sent, (f, frt), TPF * 16))
            self.rx_stamp = (0, seq, (f, frt))
        elif sync == lw.B7:
            v = lw.parse_b7(head)
            self.rx_stamp = (v["idx"], v["seq"], (f, frt))
        else:
            ln["rtts"].append(256 * max(0, f - (head[1] << 8 | head[2])))

    # ---- raw windows ----

    def _raw_in(self, data):
        w = self.raw
        w["last"] = self.clock()
        if w["probe"] == self.lw.P_FIFO:
            f = self.field()
            w["per_field"][f] = w["per_field"].get(f, 0) + len(data)
        else:
            s = self.seat
            s["per_field"][self.field()] = s["per_field"].get(self.field(), 0) + len(data)
            if self.cfg["seat_fifo"] and s["in_stall"] is None:
                room = SEAT_FIFO - len(s["fifo"])           # read once a field: the UART holds 16 bytes
                s["fifo"] += data[:max(0, room)]
                if len(data) > room:
                    s["overrun"] = True
                return
            self._seat_feed(data)

    def _seat_feed(self, data):
        """Bytes the disc's lsnet read: bundles in order (a bundle of another frame is skipped, as lsnet.h does); a
        bundle seat_lose names is lost once on the line, so the disc waits for it."""
        s = self.seat
        for frame, row in s["down"].feed(data):
            if frame in self.cfg["seat_lose"] and frame not in s["lost"]:
                s["lost"].add(frame)
                d = s["down"]
                d.next, d.last, d.st = frame, s["last_row"], 0
                break
            s["queue"].append((frame, row))
            s["last_row"] = row

    def _raw_tick(self, now):
        w = self.raw
        if w["probe"] == self.lw.P_SEAT:
            self._seat_tick()
        silent = now - w["last"] >= w["silence"]
        if now >= w["until"] or silent:
            st = self.steps[w["seq"]]
            back = (self.cfg["backlog_after"] or {}).pop(self.lw.PROBES[w["probe"]], None)
            if back:
                self.down_until = now + back
            if w["probe"] == self.lw.P_FIFO:
                p = w["p"]
                per = [0] * p["steps"]
                f0 = w["field0"]
                for f in sorted(w["per_field"]):
                    per[min(p["steps"] - 1, max(0, f - f0) // max(1, p["fields_per_step"]))] += w["per_field"][f]
                st["per_step"] = per
                if p.get("pause"):
                    st["holds"] = self._holds(w)
            else:
                s = self.seat
                s["by_silence"] = s["by_silence"] or silent
                if s["in_stall"] is not None:   # stall() ends on the window too, and lists itself
                    r0, f0 = s["in_stall"]
                    s["stalls"].append((r0, f0, self.field() - f0))
                    s["stall_fields"] += self.field() - f0
                    s["in_stall"] = s["stall_next"] = None
            self.raw = None
            self.parser = self.lw.parser()
            self._complete(w["seq"])

    def _holds(self, w):
        """A path that holds every byte (a real NetLink's, R11's S43C0ED3): what came in a step's pause is read
        after it, intact, in reads of the most a read takes; the helper is silent after the pause."""
        p, f0, out = w["p"], w["field0"], []
        most, per, reads = p["most"], p["fields_per_step"], p["reads"]
        for k in range(p["steps"]):
            before = after = 0
            for f, n in w["per_field"].items():
                at = f - f0 - k * per
                if 0 <= at < per:
                    if at < p["pause_at"]:
                        before += n
                    else:
                        after += n
            out.append(dict(before=before, after=after, intact=after, first=min(most, after),
                            drain=-(-after // (most * reads)) if after else 0))
        return out

    # ---- SEAT: lsnet at 10 (or 4) seats x 2 bytes, one run a field ----

    def _seat_start(self, p):
        lw = self.lw
        blob = bytes(self.blobs.get(p["blob"], b"")) if p["blob"] else b""
        changes = [struct.unpack_from(">IH", blob, i) for i in range(0, len(blob) - len(blob) % 6, 6)]
        self.seat = dict(p=p, down=self.sb.LsDownParser(p["seats"], p["padw"]), queue=[], run=0, field=self.field(),
                         changes=changes, crc=0, hashes=[], stall_fields=0, stalls=[], in_stall=None,
                         presses=[0] * p["seats"], prev=[0] * p["seats"], sent_presses=0, local_prev=0,
                         per_field={}, by_silence=False, fifo=bytearray(), overrun=False, overruns=0, lost=set(),
                         last_row=bytes(2 * p["seats"]), stall_next=None, up_pad=0, readf={})
        st = p.get("stress")
        if st:                              # labseat.c's stress matcher: ours, then the peer seat's script
            pb = bytes(self.blobs.get(st["blob"], b""))
            peer = [struct.unpack_from(">IH", pb, i) for i in range(0, len(pb) - len(pb) % 6, 6)]
            self.seat["stress"] = dict(sent_crc=0, sent_n=0, seats=[
                self._stress_seat(p["seat"], changes), self._stress_seat(st["peer"], peer)])
        del lw

    @staticmethod
    def _stress_seat(seat, entries):
        ch, prev = [], 0
        for r, v in entries:
            if v != prev:
                ch.append((r, v))
                prev = v
        return dict(seat=seat, ch=ch, at=0, prev=0, crc=0, applied=0, bad=0,
                    log=[(0xFE, 0xFE)] * min(len(ch), 768))

    def _stress_apply(self, x, v, row):
        """labseat.c's stress_apply: a seat's applied value against its script's next change (STRESS_LOOK on)."""
        s = self.seat
        if v == x["prev"]:
            return
        x["prev"] = v
        x["crc"] = zlib.crc32(struct.pack(">H", v), x["crc"]) & 0xFFFFFFFF
        x["applied"] += 1
        for c in range(x["at"], min(len(x["ch"]), x["at"] + 9)):
            r, want = x["ch"][c]
            if r > row:
                break
            if want == v:
                for k in range(x["at"], min(c, 768)):
                    x["log"][k] = (0xFF, 0xFF)
                runs, f = row - r, self.field() - s["readf"].get(r, self.field())
                if c < 768:
                    x["log"][c] = (0xFD if runs >= 64 else min(0xFD, f), min(0xFD, runs))
                x["at"] = c + 1
                return
        x["bad"] += 1

    def _seat_up(self, info):
        """lsnet.h's ls_send_up on a v1 hook (lab mode sends no span or rate): sync A5, the run, the pad of the run's
        first packet, info, check; no LEAD."""
        s = self.seat
        self.out.append((self.clock() + self.cfg["delay_s"], self.sb.ls_up(s["run"], s["up_pad"], info, 2)))

    def _seat_tick(self):
        """labseat.c's lab_seat_run, a field edge at a time: read the FIFO, offer this run's pad (a v1 hook sends
        every run), then play the run, or stall() until its bundle is in. A stall reads the FIFO every spin, sends
        LS_STALL as it begins and again every 0x2000 spins (stall_every_s), and plays the run the moment its bundle
        is in; the loop's next pass then sees a new field at once, so the run after a stall can play in the same
        field. No field edge is taken while a stall spins."""
        s = self.seat
        now = self.clock()
        if s["stall_next"] is not None:
            if s["queue"]:
                self._seat_play()
            elif now >= s["stall_next"]:
                s["stall_next"] = now + self.cfg["stall_every_s"]
                self._seat_up(self.sb.LS_STALL)
            if s["stall_next"] is not None:
                return
        if self.field() == s["field"]:
            return
        s["field"] = self.field()
        if s["overrun"]:                    # lsnet.h's ls_lsr: the FIFO's bytes go too, and the parser resyncs
            s["overrun"], s["fifo"] = False, bytearray()
            s["overruns"] += 1
            s["down"].st = 0
        elif s["fifo"]:
            data, s["fifo"] = bytes(s["fifo"]), bytearray()
            self._seat_feed(data)
        pad = self.lw.pad_at(s["changes"], s["run"])
        s["readf"][s["run"]] = self.field()
        s["readf"].pop(s["run"] - 64, None)
        if s.get("stress") and pad != s["local_prev"]:
            s["stress"]["sent_crc"] = zlib.crc32(struct.pack(">H", pad), s["stress"]["sent_crc"]) & 0xFFFFFFFF
            s["stress"]["sent_n"] += 1
        s["sent_presses"] += bin(pad & ~s["local_prev"] & 0xFFFF).count("1")
        s["local_prev"] = s["up_pad"] = pad
        k = s["run"] & 3                    # ls_send_up(0): the hash at run & 3 == 0, else S.aux (stalls, -, rx_bad)
        v = s["crc"] if not k else len(s["stalls"]) if k == 1 else (s["down"].bad + s["overruns"]) if k == 3 else 0
        self._seat_up(self.sb.LS_VALID | (v & 0x3F))
        if s["queue"]:
            self._seat_play()
            return
        s["in_stall"] = (s["run"], self.field())
        s["stall_next"] = now + self.cfg["stall_every_s"]
        self._seat_up(self.sb.LS_STALL)

    def _seat_play(self):
        """apply_run: the run's bundle plays (a stall it ended is listed: its run, first field, fields)."""
        s = self.seat
        frame, row = s["queue"].pop(0)
        if s["in_stall"] is not None:
            r0, f0 = s["in_stall"]
            n = self.field() - f0
            s["stalls"].append((r0, f0, n))
            s["stall_fields"] += n
            s["in_stall"] = s["stall_next"] = None
        for i in range(s["p"]["seats"]):
            pad = row[2 * i] << 8 | row[2 * i + 1]
            s["presses"][i] += bin(pad & ~s["prev"][i] & 0xFFFF).count("1")
            s["prev"][i] = pad
        for x in (s.get("stress") or {}).get("seats", []):
            self._stress_apply(x, row[2 * x["seat"]] << 8 | row[2 * x["seat"] + 1], s["run"])
        row = bytes(row) + bytes(2 * (10 - s["p"]["seats"]))       # labseat.c hashes all LS_SEATS (10) pads
        s["crc"] = zlib.crc32(row[::-1] if self.cfg["seat_hash_bad"] else row, s["crc"]) & 0xFFFFFFFF
        s["run"] += 1
        if s["run"] % s["p"]["period"] == 0:
            s["hashes"].append(s["crc"])


class Client:
    """A FakeDisc on the helper's TCP port: connects, says HELLO and LT_GO, then carries the stream; hangs up and
    redials when the disc does."""

    def __init__(self, port, clock=time.monotonic, cfg=None, sb=None, host="127.0.0.1"):
        self.addr = (host, port)
        self.disc = FakeDisc(clock, cfg, sb)
        self.sock = None
        self.control = True
        self.dec = None

    def pump(self):
        d = self.disc
        now = d.clock()
        if self.sock is None and d.connect_at is not None and now >= d.connect_at and not d.silent() and \
                d.cfg.get("answered") and not d.cfg["answered"]():
            d.log.append(("dial not answered", round(now, 3)))
            d.connect_at = now + d.cfg["redial_s"]          # nobody listening: the disc dials again later
        if self.sock is None and d.connect_at is not None and now >= d.connect_at and not d.silent():
            self.sock = socket.create_connection(self.addr)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)    # as the helper's side: no Nagle wait
            self.sock.setblocking(False)
            d.on_connected()
            hello, go = d.hello_frames()
            self.sock.sendall(hello + go)
            self.dec = d.sb.Decoder()
            self.control = True
        if self.sock is None:
            d.tick()
            return
        while True:
            try:
                data = self.sock.recv(65536)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                self._closed()
                return
            if data == b"":
                self._closed()
                return
            if self.control:
                frames = self.dec.feed(data)
                if any(f[0] == d.sb.T_GO_ACK for f in frames):
                    self.control = False
            else:
                d.feed(data)
        d.tick()
        out = d.take()
        if out:
            try:
                self.sock.sendall(out)
            except OSError:
                self._closed()
                return
        if d.want_close and not d.out:     # its last bytes (an ACK, the BYE) go first
            self._closed()

    def begin_again(self):
        """FakeDisc.begin_again on the open call: its HELLO and LT_GO in the link test stream (a re-attach)."""
        d = self.disc
        d.begin_again()
        hello, go = d.hello_frames()
        self.sock.sendall(hello + go)
        self.dec = d.sb.Decoder()
        self.control = True

    def _closed(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.disc.on_closed()

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=20011)
    ap.add_argument("--config", help="JSON: FakeDisc.DEFAULTS keys to change (manifest and connect as strings)")
    ap.add_argument("--seconds", type=float, default=900.0)
    a = ap.parse_args(argv)
    cfg = {}
    if a.config:
        with open(a.config) as f:
            cfg = json.load(f)
        for k in ("manifest", "connect"):
            if isinstance(cfg.get(k), str):
                cfg[k] = cfg[k].encode()
    c = Client(a.port, cfg=cfg, host=a.host)
    end = time.monotonic() + a.seconds
    while time.monotonic() < end:
        c.pump()
        time.sleep(0.002)
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
