#!/usr/bin/env python3
"""labdrive.py: the link test disc's lab probes (linktest/lab*.c) end to end in Beetle, without lab mode itself. The
daemon's 7926 helper is this script's `serve`: it answers HELLO and LT_GO, then runs a fixed script of LAB_STEPs
(helper/labwire.py) through IDENT, LINE (plain and stamped), FIFO, DECODE, XOR, SEAT (10 seats) and END, granting an
SD window after each result, and checks every result against what it sent. `run` boots the disc behind
rig/dlink.py's modelled line with the kit's fake Satiator on a copy of an SD folder, then reads the record back.
Mac-only and offline: no matchmaker, no peers.

  /usr/bin/python3 rig/labdrive.py run OUT --disc build/SBLINK --sd /tmp/aether-live/sd [--line 14400,15]
                                   [--seat-fields 900] [--timeout 600] [--kit KIT]
  python3 rig/labdrive.py serve OUT        (launched by the daemon: SBHELPER_PORT)

OUT gets sd/ (the copy: its aether/ folder and a sample ONLINE.MAN), drive.jsonl (every lab message), results.json and
report.json (the checks; ok is true when every one passed)."""

import json
import os
import random
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(SWB / "helper"))
sys.path.insert(0, str(HERE))
import sbhelper as sb  # noqa: E402
import labwire as lw  # noqa: E402

NLB = Path(os.environ.get("NLB", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/bridge"))
CTL, CALL = 17861, 21161
GRANT_MS = 3000
FPS = 59.94
SAMPLE_MAN = b'{"lab_test": "a placeholder: the field list is likeagfeld\'s (#20)", "front": "aether"}\n'


class Call:
    """The disc's call: control framing until LT_GO, then the link test stream with lab messages."""

    def __init__(self, sock, log):
        self.s, self.log = sock, log
        self.parser = lw.parser()
        self.inbox, self.raw, self.raw_in = [], False, bytearray()
        self.results = lw.Results()
        self.whole = []
        self.echoes = self.b6 = 0
        self.go = None
        self.last_tx = time.monotonic()
        self.pings = 0

    def send(self, data):
        self.s.sendall(data)
        self.last_tx = time.monotonic()

    def handshake(self):
        dec = sb.Decoder()
        buf = b""
        while self.go is None:
            buf = self.s.recv(4096)
            if not buf:
                raise SystemExit("call ended before LT_GO")
            for typ, seq, body in dec.feed(buf):
                if typ == sb.T_HELLO:
                    name = b"LABDRV"
                    out = bytes([sb.VERSION]) + struct.pack(">I", sb.CAPS | lw.CAP_LAB) + bytes([len(name)]) + name + \
                        struct.pack(">I", 0)
                    self.send(sb.encode(sb.T_WELCOME, seq, out))
                elif typ == sb.T_LT_GO:
                    self.go = body
                    self.send(sb.encode(sb.T_GO_ACK, seq))
        self.note("go", body=self.go.hex())

    def note(self, what, **kw):
        self.log.write(json.dumps(dict(t=round(time.monotonic(), 3), what=what, **kw)) + "\n")
        self.log.flush()

    def pump(self, secs):
        self.s.settimeout(max(0.001, secs))
        try:
            data = self.s.recv(8192)
        except socket.timeout:
            return
        if not data:
            raise SystemExit("the call ended")
        if self.raw:
            self.raw_in += data
            return
        for sync, head, total in self.parser.feed(data):
            if sync == sb.LT_UP and len(head) >= 3:
                self.send(sb.lt_pack(sb.LT_ECHO, bytes(head[:3]), 16))
                self.echoes += 1
            elif sync == lw.B5:
                self.send(lw.b6(lw.parse_b5(head)["seq"]))
                self.b6 += 1
            elif sync == sb.LT_CTRL and head and head[0] & 0xF0 == 0x20:
                m = lw.parse(head[0], bytes(head[1:]))
                if m:
                    self.note("in", type=m["type"], body=bytes(head[1:]).hex())
                    self.inbox.append(m)
                    if m["type"] == lw.T_RESULT:
                        w = self.results.add(m)
                        if w:
                            self.whole.append(w)

    def wait(self, pick, secs, ping=True):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            for i, m in enumerate(self.inbox):
                if pick(m):
                    return self.inbox.pop(i)
            if ping and not self.raw and time.monotonic() - self.last_tx >= 1.0:
                self.send(lw.ping(SES, self.pings, lw.hstamp(time.monotonic_ns(), time.time_ns())))
                self.pings += 1
            self.pump(0.05)
        return None


SES = random.Random(time.time_ns()).getrandbits(32)


def lab_step(c, seq, probe, params=b"", budget=120, sstep=1):
    pkt = lw.step(SES, seq, sstep, probe, 0, lw.hstamp(time.monotonic_ns(), time.time_ns()), budget, params)
    for _ in range(10):
        c.send(pkt)
        c.note("step", seq=seq, probe=lw.PROBES[probe])
        ack = c.wait(lambda m: m["type"] == lw.T_ACK and m["seq"] == seq, 1.0)
        if ack:
            return ack
    raise SystemExit("no ACK for step %d" % seq)


def result(c, seq, secs=90):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        for w in c.whole:
            if w["seq"] == seq:
                return w
        c.wait(lambda m: False, 0.2)
    raise SystemExit("no RESULT for step %d" % seq)


def window(c, seq):
    """SD windows between steps: the result's, then each SDREQ's while the disc has more."""
    c.send(lw.grant(SES, seq, GRANT_MS))
    done = [c.wait(lambda m: m["type"] == lw.T_SDDONE, GRANT_MS / 1000.0 + 2, ping=False)]
    while True:
        req = c.wait(lambda m: m["type"] == lw.T_SDREQ, 1.5)
        if not req:
            return done
        c.send(lw.grant(SES, 0xFFFF, GRANT_MS))
        done.append(c.wait(lambda m: m["type"] == lw.T_SDDONE, GRANT_MS / 1000.0 + 2, ping=False))


def fifo_window(c, rates, fields_per_step):
    """The pattern at each rate in turn, then silence: the window's raw bytes."""
    c.raw, i = True, 0
    for bps in rates:
        t_end = time.monotonic() + fields_per_step / FPS
        while time.monotonic() < t_end:
            n = max(1, int(bps / 100))
            c.send(bytes(0x30 + ((i + k) & 0x3F) for k in range(n)))
            i += n
            time.sleep(n / bps)
    time.sleep(0.5)
    c.raw = False
    c.raw_in.clear()
    return i


def seat_rows(runs, seat, changes, seed=11):
    rng, rows, row = random.Random(seed), [], bytearray(20)
    for r in range(runs):
        for s in range(10):
            if s != seat and rng.random() < 0.08:
                row[2 * s:2 * s + 2] = (rng.getrandbits(12) & 0x0FFF).to_bytes(2, "big")
        row[2 * seat:2 * seat + 2] = lw.pad_at(changes, r).to_bytes(2, "big")
        rows.append(bytes(row))
    return rows


def seat_window(c, rows, fields):
    """The seat's host side with sbhelper's own LsFeed (credit, go-back, spans, as a session's helper does), the
    rows bundled up front; returns {run: the pad its up packets carried}."""
    c.raw = True
    feed = sb.LsFeed(2, 10, 0, time.monotonic, 2)
    for f, row in enumerate(rows):
        feed.add(f, row)
    pads, end = {}, time.monotonic() + fields / FPS + 3.0
    c.s.settimeout(0.002)
    while time.monotonic() < end:
        try:
            data = c.s.recv(8192)
        except (BlockingIOError, socket.timeout):
            data = b""
        for frame, pad in feed.feed(data):
            pads.setdefault(frame, pad)
        out = feed.out()
        if out:
            c.send(out)
    c.raw = False
    c.raw_in.clear()
    c.note("seat", resent=feed.resent, naks=feed.naks, gaps=feed.gaps, packets=feed.packets, sent=feed.sent)
    return pads, feed


def check(report, name, ok, **kw):
    report["checks"].append(dict(name=name, ok=bool(ok), **kw))


def serve(out):
    out = Path(out)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", int(os.environ.get("SBHELPER_PORT", CALL))))
    srv.listen(1)
    conn, _ = srv.accept()
    log = open(out / "drive.jsonl", "a")
    c = Call(conn, log)
    rep = dict(session="%08X" % SES, checks=[], results={})
    seat_fields = int(os.environ.get("LAB_SEAT_FIELDS", "900"))
    try:
        c.handshake()
        go = c.go
        check(rep, "LT_GO v2 with the lab tail", go[0] == lw.GO_VER, go=go.hex())
        seq = 1

        def run(probe, params=b"", budget=120, sstep=1):
            nonlocal seq
            s, seq = seq, seq + 1
            ack = lab_step(c, s, probe, params, budget, sstep)
            return s, ack

        def finish(s, name):
            w = result(c, s)
            rep["results"][name] = dict(status=w["status"], common=w["common"], result=_json(w["result"]),
                                        parts=[p.hex() for p in w["raw_parts"]])
            window(c, s)
            return w

        s, ack = run(lw.P_IDENT, sstep=0)
        check(rep, "IDENT asks for an SD window", ack["flags"] == lw.ACK_SD and ack["status"] == 0)
        c.send(lw.grant(SES, s, GRANT_MS))
        w = finish(s, "ident")
        r = w["result"]
        check(rep, "IDENT: a Satiator, /aether, the manifest forwarded", w["status"] == 0 and r["satiator"] and
              r["aether"] and r["manifest"] == SAMPLE_MAN and r["manifest_ok"], status=w["status"])
        check(rep, "IDENT: build ids", r["go_ver"] == 2 and r["caps"] == 0x7FF and len(r["commit"]) == 7,
              version=r["version"], commit=r["commit"])
        for stamped in (0, 1):
            s, _ = run(lw.P_LINE, lw.line_params(16, 0, 2, 0, 300, stamped))
            w = finish(s, "line_stamped" if stamped else "line")
            r = w["result"]
            check(rep, "LINE%s: traffic both ways, round trips measured" % (" stamped" if stamped else ""),
                  w["status"] == 0 and r["up_packets"] > 200 and r["down_packets"] > 100 and r["rtt_n"] > 100 and
                  r["rtt256"]["median"] is not None, rtt256=r["rtt256"], n=r["rtt_n"])
        rates = [600, 900, 1200, 1500]
        s, ack = run(lw.P_FIFO, lw.fifo_params(1, 0, 48, 600, 300, len(rates), 120))
        check(rep, "FIFO opens a raw window", ack["flags"] == lw.ACK_RAW)
        sent = fifo_window(c, rates, 120)
        w = finish(s, "fifo")
        steps = w["result"]["steps"]
        check(rep, "FIFO: every step reported, bytes taken", w["status"] == 0 and len(steps) == len(rates) and
              sum(x["taken"] for x in steps) > sent // 2, taken=[x["taken"] for x in steps],
              lost=[x["lost"] for x in steps], overruns=[x["overruns"] for x in steps], sent=sent)
        rows = [bytes(20)] + [bytes(random.Random(i).getrandbits(8) for _ in range(20)) for i in range(1, 300)]
        blob = lw.down_stream(rows)
        for p in lw.load(SES, 1, blob):
            c.send(p)
        s, _ = run(lw.P_DECODE, lw.decode_params(10, 1, lw.crc32(blob), 4))
        w = finish(s, "decode")
        check(rep, "DECODE: the decoded pads' CRC is the rows'", w["status"] == 0 and
              w["result"]["crc"] == lw.crc32(b"".join(rows)) and w["result"]["frames"] == len(rows),
              ticks=w["result"]["ticks"], empty=w["result"]["empty"])
        s, _ = run(lw.P_XOR, lw.xor_params(4, 20, 200))
        w = finish(s, "xor")
        check(rep, "XOR: every group repaired", w["status"] == 0 and w["result"]["correct"] == 200,
              ticks=w["result"]["ticks"])
        changes = [(0, 0), (60, 0x0001), (90, 0), (200, 0x0004), (230, 0x0104), (260, 0)]
        pads = lw.pad_changes(changes)
        for p in lw.load(SES, 2, pads):
            c.send(p)
        s, ack = run(lw.P_SEAT, lw.seat_params(2, seat_fields, 2, lw.crc32(pads), silence=180, period=120),
                     budget=0)
        rows = seat_rows(seat_fields, 2, changes)
        pads_up, feed = seat_window(c, rows, seat_fields)
        w = finish(s, "seat")
        r = w["result"]
        n = r["runs"]
        crc, want = 0, []
        for i in range(n):
            crc = lw.crc32(rows[i], crc)
            if (i + 1) % 120 == 0:
                want.append(crc)
        check(rep, "SEAT: runs applied, hashes are the rows' CRC", w["status"] == 0 and n > seat_fields // 2 and
              r["hashes"] == len(want) and r["last_hashes"] == want[-8:], runs=n, stalls=r["stalls"],
              stall_fields=r["stall_fields"], overruns=r["overruns"], rx_bad=r["rx_bad"], mean100=r["mean100"],
              p99=r["p99"], max=r["max"])
        got = [pads_up.get(i) for i in range(n)]
        check(rep, "SEAT: the up pads are the change list's", got == [lw.pad_at(changes, i) for i in range(n)],
              packets=feed.packets, naks=feed.naks, resent=feed.resent)
        rep["seat_rows"] = [row.hex() for row in rows[:n]]
        s, _ = run(lw.P_END)
        w = finish(s, "end")
        check(rep, "END: totals (the steps before it)", w["status"] == 0 and w["result"]["steps"] == seq - 2 and
              w["result"]["ok"] == seq - 2 and not w["result"]["unacked"], end=w["result"])
        rep["steps"] = seq - 1
        rep["echoes"], rep["b6"], rep["pings"] = c.echoes, c.b6, c.pings
    except SystemExit as e:
        rep["error"] = str(e)
    finally:
        (out / "results.json").write_text(json.dumps(rep, indent=1, default=str))
        (out / "done").write_text("1")
        time.sleep(1.0)
        conn.close()
    while True:
        time.sleep(60)


def _json(x):
    if isinstance(x, bytes):
        return x.decode("utf-8", "replace")
    if isinstance(x, dict):
        return {k: _json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_json(v) for v in x]
    return x


def validate(out):
    """The record on the SD copy against what the stand-in received."""
    rep = json.loads((out / "results.json").read_text())
    ses = int(rep["session"], 16)
    path = out / "sd" / "aether" / "LAB" / lw.record_name(ses)
    data = path.read_bytes() if path.exists() else b""
    recs, end = lw.records(data)
    kinds = [t for t, _ in recs]
    sent = {bytes.fromhex(p) for r in rep["results"].values() for p in r["parts"]}
    saved = {p[1:] for t, p in recs if t == lw.R_RESULT}
    runs = [x for t, p in recs if t == lw.R_BULK for x in lw.bulk(p)[3].get("runs", [])]
    hashes = [h for t, p in recs if t == lw.R_BULK for h in lw.bulk(p)[3].get("hashes", [])]
    seat = rep["results"].get("seat", {}).get("result", {})
    checks = [("the record file is whole", bool(data) and end == len(data), dict(bytes=len(data), records=len(recs))),
              ("HEAD first, with the session", kinds[:1] == [lw.R_HEAD] and
               struct.unpack_from(">BI", recs[0][1])[1] == ses if recs else False, {}),
              ("every RESULT part received is in the record as sent", sent <= saved, dict(sent=len(sent),
                                                                                           saved=len(saved))),
              ("a STEP record for every step", kinds.count(lw.R_STEP) == rep.get("steps"),
               dict(steps=kinds.count(lw.R_STEP))),
              ("SEAT's per-run log covers every run", [x["run"] for x in runs] == list(range(seat.get("runs", -1))),
               dict(logged=len(runs))),
              ("SEAT's hashes in the record are the result's", hashes[-8:] == seat.get("last_hashes"),
               dict(n=len(hashes))),
              ("END recorded", lw.R_END in kinds, {})]
    rep["record"] = dict(path=str(path), bytes=len(data), kinds={str(k): kinds.count(k) for k in set(kinds)})
    rep["checks"] += [dict(name=n, ok=bool(ok), **kw) for n, ok, kw in checks]
    rep["ok"] = all(c["ok"] for c in rep["checks"]) and "error" not in rep
    rep.pop("seat_rows", None)
    (out / "report.json").write_text(json.dumps(rep, indent=1, default=str))
    return rep


def run(a):
    out = Path(a.out).resolve()
    out.mkdir(parents=True)
    sd = out / "sd"
    sd.mkdir()
    shutil.copytree(Path(a.sd) / "aether", sd / "aether")
    for f in (sd / "aether").glob("LAB"):
        shutil.rmtree(f)
    (sd / "aether" / "ONLINE.MAN").write_bytes(SAMPLE_MAN)
    disc = Path(a.disc).resolve()
    (out / "discs.m3u").write_text("%s\n" % (disc / "SBLINK.cue"))
    mac = out / "mac"
    mac.mkdir()
    (out / "netlink.ini").write_text("[helper]\ncode = 7926\nport = %d\npath = %s\nargs = serve %s\n" %
                                     (CALL, Path(__file__).resolve(), out))
    k = Path(a.kit)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", RIG=str(k), NLB=str(NLB), SS_SATIATOR_DIR=str(sd),
               LAB_SEAT_FIELDS=str(a.seat_fields))
    p = subprocess.Popen([str(k / ".venv/bin/python"), str(HERE / "dlink.py"), str(out / "discs.m3u"), "--out", str(mac),
                          "--control", str(CTL), "--ini", str(out / "netlink.ini"), "--drop-on-boot", "22",
                          "--line", a.line], stdout=open(mac / "stdout.log", "w"), stderr=subprocess.STDOUT, env=env,
                         start_new_session=True)
    try:
        end = time.monotonic() + a.timeout
        while time.monotonic() < end and not (out / "done").exists():
            if p.poll() is not None:
                raise SystemExit("dlink exited (%s): %s" % (p.returncode, mac / "stdout.log"))
            time.sleep(1)
        shot = _shot(out)
    finally:
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(10)
    if not (out / "done").exists():
        raise SystemExit("timed out: %s" % (mac / "stdout.log"))
    rep = validate(out)
    rep["shot"] = shot
    (out / "report.json").write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps(dict(ok=rep["ok"], failed=[c["name"] for c in rep["checks"] if not c["ok"]],
                          error=rep.get("error"), report=str(out / "report.json"))))
    return 0 if rep["ok"] else 1


def _shot(out):
    try:
        s = socket.create_connection(("127.0.0.1", CTL), timeout=30)
        f = s.makefile("rw")
        f.write(json.dumps(dict(frames=2, shot="summary.png")) + "\n")
        f.flush()
        return json.loads(f.readline()).get("shot")
    except (OSError, ValueError):
        return None


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run", "serve"))
    ap.add_argument("out")
    ap.add_argument("--disc", default=str(SWB / "build" / "SBLINK"))
    ap.add_argument("--sd", default="/tmp/aether-live/sd")
    ap.add_argument("--line", default="14400,15")
    ap.add_argument("--seat-fields", type=int, default=900)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--kit", default=os.environ.get("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/"
                                                    ".claude/worktrees/rig-main/netlink/beetle-modem"),
                    help="a Beetle kit whose core has the fake Satiator (SS_SATIATOR_DIR)")
    a = ap.parse_args()
    if a.cmd == "serve":
        serve(a.out)
        return 0
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
