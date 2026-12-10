"""Per-hop timestamps and clocks for lab mode (#20 interface section 4, data list L1-L5, L8, H1, R2, R3).

The six hops of a stamped packet: 1 Saturn send (S, in B5), 2 its helper's read (H), 3 that helper's UDP send (H),
4 the peer helper's receive (H), 5 its write to its modem (H), 6 the peer Saturn's read (S, back in its next B5).
Each helper logs its own hops in stamps.jsonl with (H, W) for every record, and they join on (sender, seq):
  {"ev": "up", seq, tx: [field16, frt], rx: [src, seq, field16, frt], h2, w2}  ours, hops 1-2 (and 6 of an earlier one)
  {"ev": "fwd", seq, h3, w3}                                                     ours, hop 3
  {"ev": "peer_in", from, seq, tx_field, tx_frt, h2, w2, w3, h4, w4, h5, w5}    the peer's packet, hops 4-5 here
H1 (helper <-> helper, 60 Hz, four stamps on each side's H and W) goes to probes.jsonl.gz with its round trip; at the end
h1_analysis gives the round trip and each direction's variation (one-way less its own minimum, a linear drift
removed), which hold with any constant offset between the Pis, and R2's validity check: the drift rate between the
Pis, fitted from H1 over the run, under 50 ppm, else the run is flagged (#20, 19:43Z). No absolute one-way delay is
derived, from W or from an offset estimate. NTP offset, root distance and jitter go to ntp.jsonl as data (each
minute, at the gate and the end), never checked; CPU load to cpu.jsonl every 10 s; L8 (DreamPi recovery: hang-up to
answering again) to recovery.jsonl.
"""

import array

import json
import os
import re
import struct
import subprocess
import time

import labwire as lw

PROBE_HZ = 60.0
NTP_EVERY_S = 60.0
CPU_EVERY_S = 10.0
LTD_LAB_PROBE, LTD_LAB_PROBE_ECHO, LTD_LAB_STAMP = 0x11, 0x12, 0x13
DRIFT_MAX_PPM = 50.0        # R2: the Pis' clocks may drift apart this fast over the run, else it is flagged
H1_WINDOWS = 20             # the run's H1 probes in this many windows; the drift is fitted to each window's minima
OVER_TIME_S = 60.0          # the round trip's distribution over time: one row a minute (#20 step 2)
FIELD_NS = 1e9 * 1001 / 60000       # a Saturn field (NTSC), nominal: S-stamps in ns for the modem leg's split; the
TICK_NS = 1e9 * 128 / 28636360      # console's own rate against the helper's clock is the fit's drift (C5)
TX_KEEP = 4096              # B5 tx stamps kept for the echo that comes back in a later B5


class Stamps:
    """The LINE runner (B5 in, B6 echo, B7 to the peer's Saturn) and the clocks."""

    def __init__(self, lab):
        self.lab = lab
        self.probe_seq = 0
        self.next_probe = None
        self.next_ntp = None
        self.next_cpu = None
        self.peer_probe_last = None
        self.line = None            # the running LINE step's numbers
        self.cpu_prev = None
        self.h1 = array.array("q")  # every echo: our H at the send, theirs at the receive and the echo, ours back
        # the modem leg, all session (#20 step 2): every round trip (H at its end, ns; source 0 PONG, 1 LINE's B5/B6),
        # and LINE's (S tx, H in, H echo, S rx) for its per-direction variation, as H1's
        self.modem = array.array("q")
        self.modem_dir = array.array("q")
        self.tx = {}                # B5 seq -> (its tx field unwrapped, frt, H when it came)
        self.field_ref = None

    # ---- the LINE step ----

    def prepare(self, run, session):
        self.line = dict(seq=run.seq, ups=0, echoes=0, fwd=0, peer_in=0, peer_out=0, rx=0, rx_peer=0, gaps=0, last=None,
                         size=run.params.get("size", 16), dir=run.params.get("dir", 2),
                         stamped=run.params.get("stamped", 1))

    def on_result(self, run, session):
        if self.line and self.line["seq"] == run.seq:
            run.helper["line"] = dict(self.line)
        self.line = None
        med = ((run.result or {}).get("rtt256") or {}).get("median")
        if med:                         # S5's modem round trip: the last LINE step's median (1/256 field)
            self.lab.line_rtt_s = med / 256.0 / 60.0

    def on_up(self, head, total):
        """A B5 from our Saturn (hops 1 and 2; its rx is hop 6 of an earlier packet)."""
        lab = self.lab
        if len(head) < 13:
            return
        v = lw.parse_b5(head)
        h2, w2 = lab.mono_ns(), lab.real_ns()
        ln = self.line
        if ln is not None:
            ln["ups"] += 1
            if ln["last"] is not None:
                ln["gaps"] += max(0, ((v["seq"] - ln["last"]) & 0xFFFF) - 1)
            ln["last"] = v["seq"]
            if v["src"] is not None:    # hop 6: this B5 says which B6 (src 0) or B7 (a peer's idx) was read last
                ln["rx"] += 1
                if v["src"]:
                    ln["rx_peer"] += 1
        lab.log.write("stamps", ev="up", seq=v["seq"], tx=list(v["tx"]), size=total,
                      rx=[v["src"], v["rx_seq"], v["rx"][0], v["rx"][1]], h2=h2, w2=w2)
        self._modem_line(v, h2)
        s = lab.session
        if s is not None and not s.holding():
            echo = lw.b6(v["seq"])          # 5 bytes, as labdrive: B5 + B6 + B7 at a field each fit 1440 B/s
            if lab.port.data(echo) and ln is not None:
                ln["echoes"] += 1
        p = lab.peer()
        if p is not None:
            w3 = lab.real_ns()
            payload = struct.pack(">HHHHQQQ", v["seq"], v["tx"][0], v["tx"][1], total, h2, w2, w3)
            if lab.peer_send_raw(LTD_LAB_STAMP, payload):
                lab.log.write("stamps", ev="fwd", seq=v["seq"], h3=lab.mono_ns(), w3=w3)
                if ln is not None:
                    ln["fwd"] += 1

    # ---- the modem leg (#20 step 2): its round trip all session, and LINE's per-direction variation ----

    def _unwrap(self, low):
        self.field_ref = lw.unwrap16(low, self.field_ref if self.field_ref is not None else low)
        return self.field_ref

    def _modem_line(self, v, h2):
        """A B5: keep its tx stamp; its rx (src 0) says when our B6 echo of an earlier one was read, so that one's
        round trip is the Saturn's own span, and its four stamps go to the per-direction fit."""
        f = self._unwrap(v["tx"][0])
        self.tx[v["seq"]] = (f, v["tx"][1], h2)
        if len(self.tx) > TX_KEEP:
            for k in list(self.tx)[:len(self.tx) - TX_KEEP]:
                del self.tx[k]
        if v["src"] != 0:
            return
        sent = self.tx.pop(v["rx_seq"], None)
        if sent is None:
            return
        rf = lw.unwrap16(v["rx"][0], f)
        s_tx = int(sent[0] * FIELD_NS + sent[1] * TICK_NS)
        s_rx = int(rf * FIELD_NS + v["rx"][1] * TICK_NS)
        if s_rx <= s_tx:
            return
        self.modem.extend((h2, s_rx - s_tx, 1))
        self.modem_dir.extend((s_tx, sent[2], sent[2], s_rx))

    def on_pong(self, rtt_ns):
        """lab_session: a PONG's round trip (the disc's hold taken out), between steps all session."""
        if rtt_ns > 0:
            self.modem.extend((self.lab.mono_ns(), int(rtt_ns), 0))

    def modem_recent(self, last, least):
        """The median of the modem leg's last `last` PING-to-PONG round trips (s: the helper's clock, as the host
        measures its own), or None with fewer than least (our Beetle pair: "the last 2 min" held none on console A
        after two HOLD steps and an S5 window, all raw windows)."""
        a = self.modem
        v = [a[i + 1] for i in range(0, len(a), 3) if a[i + 2] == 0][-int(last):]
        v.sort()
        return v[len(v) // 2] / 1e9 if len(v) >= least else None

    def modem_summary(self):
        """The modem leg (this console and its helper): the round trip's stats, jitter and its distribution over
        time, apart for PING to PONG (the helper's clock) and LINE's echoes (the console's field clock), and the
        difference of their medians; and LINE's per-direction variation
        (h1_analysis on the Saturn's and the helper's stamps: the drift is the console's field clock against the
        helper's, C5; no absolute one-way delay)."""
        a = self.modem
        out = {}
        for name, src in (("pong", 0), ("line", 1)):       # two clocks, never pooled (R11's step 2 review, 4)
            idx = [i for i in range(0, len(a), 3) if a[i + 2] == src]
            out[name] = leg_stats([a[i] for i in idx], [a[i + 1] for i in idx])
        p, q = _q50(out["pong"]), _q50(out["line"])
        out["diff_p50_ms"] = None if p is None or q is None else round(p - q, 3)
        d = self.modem_dir
        if len(d) >= 4:
            sp = h1_analysis((d[i], d[i + 1], d[i + 2], d[i + 3]) for i in range(0, len(d), 4))
            sp.pop("valid", None)
            sp.pop("why", None)
            sp.pop("drift_max_ppm", None)
            out["line_split"] = sp
        return out

    # ---- the peer ----

    def on_datagram(self, p, kind, b):
        lab = self.lab
        h4, w4 = lab.mono_ns(), lab.real_ns()
        s = lab.session
        if s is not None and (s.stopped or s.ended):
            if kind == LTD_LAB_PROBE and len(b) >= 20:      # the peer's session may still run: echoed, not logged
                lab.peer_send_raw(LTD_LAB_PROBE_ECHO, b[:20] + struct.pack(">QQQQ", w4, lab.real_ns(), h4,
                                                                            lab.mono_ns()))
            return
        if kind == LTD_LAB_STAMP and len(b) >= 32:
            seq, f, frt, total, h2, w2, w3 = struct.unpack(">HHHHQQQ", b[:32])
            s = lab.session
            delivered = False
            if s is not None and s.run is not None and s.run.step.probe == lw.P_LINE and s.run.state == "running" \
                    and not s.holding():
                b7 = lw.b7(p.idx & 0xFF, seq, f, frt)     # 11 bytes
                delivered = lab.port.data(b7)
                if delivered and self.line is not None:
                    self.line["peer_out"] += 1
            if self.line is not None:
                self.line["peer_in"] += 1
            lab.log.write("stamps", ev="peer_in", src=p.hid.hex(), seq=seq, tx_field=f, tx_frt=frt, h2=h2, w2=w2,
                          w3=w3, h4=h4, w4=w4, h5=lab.mono_ns() if delivered else None,
                          w5=lab.real_ns() if delivered else None, delivered=delivered)
        elif kind == LTD_LAB_PROBE and len(b) >= 20:
            seq, h1, w1 = struct.unpack(">IQQ", b[:20])
            if self.peer_probe_last is not None:
                d = (seq - self.peer_probe_last) & 0xFFFFFFFF
                if d != 1:
                    lab.log.write("probes", ev="peer_gap", seq=seq, after=self.peer_probe_last,
                                  reordered=d > 0x7FFFFFFF)
            if self.peer_probe_last is None or ((seq - self.peer_probe_last) & 0xFFFFFFFF) < 0x80000000:
                self.peer_probe_last = seq
            h3, w3 = lab.mono_ns(), lab.real_ns()
            lab.peer_send_raw(LTD_LAB_PROBE_ECHO, struct.pack(">IQQQQQQ", seq, h1, w1, w4, w3, h4, h3))
            lab.log.write("probes", ev="in", seq=seq, w1=w1, w2=w4, h2=h4)
        elif kind == LTD_LAB_PROBE_ECHO and len(b) >= 36:
            seq, h1, w1, w2, w3 = struct.unpack(">IQQQQ", b[:36])
            h2, h3 = struct.unpack(">QQ", b[36:52]) if len(b) >= 52 else (None, None)
            w4 = lab.real_ns()
            # the round trip less the far side's hold, each on one clock (H when the far side sent its H): it holds
            # with any offset between the Pis. No one-way delay is derived here (#20, 19:43Z).
            rtt = (h4 - h1) - (h3 - h2) if h2 is not None else (w4 - w1) - (w3 - w2)
            lab.log.write("probes", ev="echo", seq=seq, h1=h1, w1=w1, h2=h2, w2=w2, h3=h3, w3=w3, h4=h4, w4=w4,
                          rtt_ns=rtt)
            if h2 is not None:
                self.h1.extend((h1, h2, h3, h4))

    # ---- time ----

    def active(self):
        s = self.lab.session
        return bool(s is not None and not s.stopped and not s.ended)

    def next_due(self):
        if not self.active():
            return None
        now = self.lab.clock()
        between = self.lab.session.run is None          # NTP is read between steps only
        due = [t for t in (self.next_probe, self.next_ntp if between else None, self.next_cpu) if t is not None]
        if not due:
            return 0.0
        return max(0.0, min(due) - now)

    def tick(self):
        if not self.active():
            return
        now = self.lab.clock()
        s = self.lab.session
        if (self.next_ntp is None or now >= self.next_ntp) and s is not None and s.run is None:
            self.next_ntp = now + NTP_EVERY_S       # between steps only: its subprocesses must not stall a step
            self.sample_ntp("minute")
        if self.next_cpu is None or now >= self.next_cpu:
            self.next_cpu = now + CPU_EVERY_S
            self.sample_cpu()
        if self.next_probe is None or now >= self.next_probe:
            self.next_probe = (self.next_probe or now) + 1.0 / PROBE_HZ
            if self.next_probe < now:
                self.next_probe = now + 1.0 / PROBE_HZ
            if self.lab.peer() is not None:
                self.probe_seq = (self.probe_seq + 1) & 0xFFFFFFFF
                h1, w1 = self.lab.mono_ns(), self.lab.real_ns()
                self.lab.peer_send_raw(LTD_LAB_PROBE, struct.pack(">IQQ", self.probe_seq, h1, w1))

    # ---- NTP and CPU ----

    def sample_ntp(self, why):
        """NTP's offset, root distance and jitter (s) and its source, logged with an (H, W) pair as R2's data (never
        checked); None when no reading."""
        fn = self.lab.opts.ntp or read_ntp
        try:
            s = fn()
        except Exception as e:          # noqa: BLE001 - a broken reader is an unknown offset, never a crash
            self.lab.log.write("ntp", why=why, error=str(e))
            s = None
        if s is None:
            self.lab.log.write("ntp", why=why, offset_ms=None, root_distance_ms=None, jitter_ms=None)
            return None
        off, dist, src = s[:3]
        jit = s[3] if len(s) > 3 else None
        self.lab.log.write("ntp", why=why, offset_ms=off * 1e3, root_distance_ms=dist * 1e3,
                           jitter_ms=None if jit is None else jit * 1e3, source=src)
        return s

    def h1_summary(self):
        """h1_analysis of every echo this helper's probes got back."""
        a = self.h1
        return h1_analysis((a[i], a[i + 1], a[i + 2], a[i + 3]) for i in range(0, len(a), 4))

    def sample_cpu(self):
        """busy_pct: the whole machine's (/proc/stat); helper_pct: this helper process's own user + system time over
        the same interval (os.times, any OS; rehearsal 3: the MiSTer's 99% busy could not say whose it was)."""
        rec = {}
        t = os.times()
        now, cpu = time.monotonic(), t[0] + t[1]
        prev = getattr(self, "proc_prev", None)
        if prev and now > prev[0]:
            rec["helper_pct"] = round(100.0 * (cpu - prev[1]) / (now - prev[0]), 1)
        self.proc_prev = (now, cpu)
        try:
            with open("/proc/loadavg") as f:
                rec["loadavg"] = f.read().split()[:3]
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:]]
            idle, total = v[3] + (v[4] if len(v) > 4 else 0), sum(v)
            if self.cpu_prev:
                di, dt = idle - self.cpu_prev[0], total - self.cpu_prev[1]
                rec["busy_pct"] = round(100.0 * (1 - di / dt), 1) if dt else None
            self.cpu_prev = (idle, total)
        except (OSError, ValueError, IndexError):
            rec["error"] = "no /proc"
        self.lab.log.write("cpu", **rec)


def _pct(v, q):
    return v[min(len(v) - 1, int(q * len(v)))]


def _ms_stats(v):
    v = sorted(v)
    return dict(min=round(v[0] / 1e6, 3), p50=round(_pct(v, 0.5) / 1e6, 3), p90=round(_pct(v, 0.9) / 1e6, 3),
                p95=round(_pct(v, 0.95) / 1e6, 3), p99=round(_pct(v, 0.99) / 1e6, 3), max=round(v[-1] / 1e6, 3))


def _q50(leg):
    return (leg.get("rtt_ms") or {}).get("p50")


def jitter_ms(v):
    """The mean change between consecutive round trips (ns in, ms out): RFC 3550's D, unsmoothed."""
    if len(v) < 2:
        return None
    return round(sum(abs(v[i] - v[i - 1]) for i in range(1, len(v))) / (len(v) - 1) / 1e6, 3)


def over_time(t, v, every_s=OVER_TIME_S):
    """The round trip's distribution over time: [s from the first sample, n, min, median, p95, max ms] a window."""
    if not t:
        return []
    t0, rows, cur = t[0], [], {}
    for x, y in zip(t, v):
        cur.setdefault(int((x - t0) / 1e9 // every_s), []).append(y)
    for k in sorted(cur):
        w = sorted(cur[k])
        rows.append([int(k * every_s), len(w), round(w[0] / 1e6, 2), round(_pct(w, 0.5) / 1e6, 2),
                     round(_pct(w, 0.95) / 1e6, 2), round(w[-1] / 1e6, 2)])
    return rows


def leg_stats(t, v):
    """A leg's round trips (t: H ns at each, v: ns, in time order): stats, jitter, the distribution over time."""
    if not v:
        return dict(samples=0)
    return dict(samples=len(v), rtt_ms=_ms_stats(v), jitter_ms=jitter_ms(v), over_time=over_time(t, v))


def _slope(pts):
    n = len(pts)
    mx = sum(x for x, _ in pts) / n
    my = sum(y for _, y in pts) / n
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    return sum((x - mx) * (y - my) for x, y in pts) / sxx if sxx else 0.0


def h1_analysis(samples, windows=H1_WINDOWS, drift_max_ppm=DRIFT_MAX_PPM):
    """H1 over a run (#20, 19:43Z). samples: (h1, h2, h3, h4) per echo: our clock at the send and back, the far
    side's at the receive and the echo. Gives the round trip, each direction's variation (its one-way time on the two
    clocks less its own minimum, a linear drift removed) and R2's verdict: valid when the drift rate between the two
    clocks, fitted to each window's minimum one-way times, is under drift_max_ppm. The far clock's offset cancels in
    every number, so none of them depends on it, and no absolute one-way delay is given."""
    t, up, down, rtt = [], [], [], []
    samples = sorted(samples)
    for h1, h2, h3, h4 in samples:
        t.append(h1)
        up.append(h2 - h1)              # one way plus the offset
        down.append(h4 - h3)            # one way less the offset
        rtt.append((h4 - h1) - (h3 - h2))
    n = len(t)
    if n < 2 * windows:
        return dict(samples=n, valid=None, why="too few H1 probes (%d) for a drift fit" % n)
    t0, span = t[0], (t[-1] - t[0]) or 1
    lo_up, lo_down = {}, {}
    for i in range(n):
        k = min(windows - 1, int((t[i] - t0) * windows / span))
        if k not in lo_up or up[i] < lo_up[k][1]:
            lo_up[k] = (t[i] - t0, up[i])
        if k not in lo_down or down[i] < lo_down[k][1]:
            lo_down[k] = (t[i] - t0, down[i])
    # up's minimum moves with the drift (+r), down's against it (-r); a path change common to both cancels
    r = (_slope([(x, y - lo_up[0][1]) for x, y in lo_up.values()]) -
         _slope([(x, y - lo_down[0][1]) for x, y in lo_down.values()])) / 2.0
    du = [up[i] - r * (t[i] - t0) for i in range(n)]
    dd = [down[i] + r * (t[i] - t0) for i in range(n)]
    mu, md = min(du), min(dd)
    ppm = r * 1e6
    valid = abs(ppm) < drift_max_ppm
    return dict(samples=n, seconds=round(span / 1e9, 1), rtt_ms=_ms_stats(rtt), jitter_ms=jitter_ms(rtt),
                over_time=over_time(t, rtt),
                up_var_ms=_ms_stats([x - mu for x in du]), down_var_ms=_ms_stats([x - md for x in dd]),
                drift_ppm=round(ppm, 3), drift_max_ppm=drift_max_ppm, valid=valid,
                why="" if valid else "the clocks drift %.1f ppm apart (over %.0f): the per-direction variation is "
                                     "not trustworthy" % (ppm, drift_max_ppm))


def parse_chronyc(text):
    """`chronyc tracking`: (offset s, root distance s, jitter s) or None. Root distance: root delay / 2 + root
    dispersion; jitter: its RMS offset."""
    m = re.search(r"System time\s*:\s*([\d.]+) seconds (fast|slow)", text)
    d = re.search(r"Root delay\s*:\s*([\d.]+) seconds", text)
    disp = re.search(r"Root dispersion\s*:\s*([\d.]+) seconds", text)
    rms = re.search(r"RMS offset\s*:\s*([\d.]+) seconds", text)
    if not (m and d and disp):
        return None
    off = float(m.group(1)) * (1 if m.group(2) == "fast" else -1)
    return off, float(d.group(1)) / 2 + float(disp.group(1)), float(rms.group(1)) if rms else None


def parse_ntpq(text):
    """`ntpq -c rv`: offset, rootdelay, rootdisp and sys_jitter in ms."""
    def num(k):
        m = re.search(r"\b%s=(-?[\d.]+)" % k, text)
        return float(m.group(1)) if m else None
    off, rd, disp, jit = num("offset"), num("rootdelay"), num("rootdisp"), num("sys_jitter")
    if off is None or rd is None or disp is None:
        return None
    return off / 1e3, (rd / 2 + disp) / 1e3, None if jit is None else jit / 1e3


def parse_timedatectl(text):
    """`timedatectl timesync-status`: Offset, Root distance and Jitter (systemd-timesyncd)."""
    def ms(k):
        m = re.search(r"%s:\s*([+-]?[\d.]+)(us|ms|s)\b" % k, text)
        if not m:
            return None
        return float(m.group(1)) * {"us": 1e-6, "ms": 1e-3, "s": 1.0}[m.group(2)]
    off = ms("Offset")
    dist = ms("Root distance")
    if off is None or dist is None:
        return None
    return off, dist, ms("Jitter")


READERS = ((["chronyc", "tracking"], parse_chronyc, "chronyc"),
           (["ntpq", "-c", "rv"], parse_ntpq, "ntpq"),
           (["timedatectl", "timesync-status"], parse_timedatectl, "timedatectl"))


def read_ntp():
    """The first reader this machine has that gives an answer: (offset s, root distance s, source, jitter s or None),
    else None."""
    for cmd, parse, name in READERS:
        try:
            out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        got = parse(out.decode("utf-8", "replace"))
        if got is not None:
            return got[0], got[1], name, got[2]
    return None


class Recovery:
    """L8, DreamPi recovery, and the DIAL runner's helper side: every hang-up to the next answered call, timed.
    One record per cycle in recovery.jsonl: call_down (our call ended), line_down (the far end closed: the DreamPi
    hung up), accepted (its next call reached us), call_up (LT_GO on it), and the DIAL result's ATD -> CONNECT fields
    when there is one. derived_recovery_s = accepted - line_down - the disc's 2 s wait - its ATD -> CONNECT time:
    labelled derived, since the disc's dial time is in its own fields."""

    def __init__(self, lab):
        self.lab = lab
        self.cur = None
        self.ctl = None

    def _now(self):
        return self.lab.mono_ns(), self.lab.real_ns()

    def call_down(self, why):
        h, w = self._now()
        s = self.lab.session
        step = s.run.step.name if s is not None and s.run is not None else None
        self.cur = dict(why=why, step=step, down=(h, w))

    def line_down(self):
        if self.cur is not None and "line_down" not in self.cur:
            self.cur["line_down"] = self._now()

    def accepted(self):
        if self.cur is not None and "accepted" not in self.cur:
            self.cur["accepted"] = self._now()

    def call_up(self, ltgo):
        if self.cur is None:
            return
        self.cur["up"] = self._now()
        self.cur["connect"] = ltgo.get("connect")
        self.lab.log.write("recovery", ev="cycle", **self.cur)
        self.last = self.cur
        self.cur = None

    # the DIAL step's runner: SB_LAB_CTL before the step, the service switch at the hang-up, the timing after

    def prepare(self, run, session):
        import lab_matrix
        lab_matrix.write_ctl(self.lab, run)

    def on_result(self, run, session):
        last = getattr(self, "last", None)
        r = (run.result or {}) if (run.whole or {}).get("status") == 0 else {}     # a lost call's ATD is no timing
        rec = dict(step=run.step.name, setup=run.step.meta.get("setup"), atd_fields=r.get("atd_fields"),
                   connect=r.get("connect"), fallback=r.get("fallback"))
        if last and "line_down" in last and "accepted" in last and r.get("atd_fields") is not None:
            gap = (last["accepted"][0] - last["line_down"][0]) / 1e9
            rec.update(accept_after_line_down_s=round(gap, 3),
                       derived_recovery_s=round(gap - 2.0 - r["atd_fields"] / 60.0, 3), derived=True)
        elif last and "accepted" in last:
            rec.update(accept_after_call_down_s=round((last["accepted"][0] - last["down"][0]) / 1e9, 3))
        run.helper["recovery"] = rec
        run.helper["wrapper"] = read_wrapper_out(self.lab.opts.wrapper_out, run.step.meta.get("setup"))
        self.lab.log.write("recovery", ev="dial", **rec)


def read_wrapper_out(path, setup):
    """The answer wrapper's records (helper/dreampi_lab.py's SB_LAB_OUT) for this setup, if it wrote any."""
    out = []
    if not path:
        return out
    try:
        with open(path) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("setup") == setup:
                    out.append(r)
    except OSError:
        pass
    return out[-40:]
