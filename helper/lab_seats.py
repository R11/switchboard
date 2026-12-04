"""S5, the #20 wire at 10 seats with 2 real Saturns, and S4's helper-side streams (#20 data list W1-W7, C1, C2).

S5 (a SEAT raw window): seats 0 and 1 are the two real consoles (A and B; with no lab peer, seat 1 is virtual too),
seats 2-9 are virtual, each replayed from a line trace. Seat 9 is a watcher on a slow profile: its pad is idle and
nothing ever waits for it (W4 must be 0). Inputs are decided by each seat's owner at a deadline (edge-decided, #20):
  - the console's timeline is the lower envelope of (arrival - run x T) of its own up packets over the last 2 s, so
    it carries the up leg's floor and follows a console that stalled (each slip is logged);
  - a seat samples its pad for run n on that timeline and it plays at run n + DELAY;
  - its owner decides it at n + JITTER fields: a pad that reaches its owner later (a virtual seat: its trace's up leg
    over that trace's floor) is moved to the first run whose deadline it makes (W3: moved one run, or more);
  - the decided value then crosses the internet leg to every helper; a helper releases run r's bundle to its Saturn
    once every player seat's decided value for r is in (never the watcher's);
  - run r must reach the console by its timeline's r less the modem round trip (the last LINE step's median): one
    released later is late on the internet leg; a stall the Saturn reports on a run released in time is the modem
    leg's (W7). Pacing (W5): a helper whose Saturn runs ahead of the other console holds one run, at most once a
    second; our console's own slips are logged beside it.
The stream into the Saturn is lsnet.h's wire 1 as the hooks take it (sbhelper's ls_down for 10 seats, 2-byte pads,
ls_pad_reset after each), sent no faster than the console reads it (16 bytes a read, 1 or 2 reads a field). RESET is
never sent. The helper's CRC32 of every released row (every hash period) is W6's reference for the disc's.

Line traces (one file per virtual seat, the same format for every profile):
  # lab trace v1 name=<name>            comment lines start with #
  <modem_ms> <inet_ms> <loss>           one line per packet (one a field), in order; loss: - none, M lost on the
                                        modem leg, I lost on the internet leg (repaired by the next packet)
A trace shorter than the step is replayed from the top. A folder (--lab-traces) holds <profile>.<seat>.trace; any
missing one is made from the profile's seeded model (PROFILES) and written there, so a run's lines can be replayed.
"""

import collections
import os
import random
import struct
import zlib

import labwire as lw
import lab_session as ls

SEATS = 10
PADW = 2
DELAY = 10                  # input delay in runs (#20: a fixed 7-11; a step's meta "delay" sets its own)
WATCHER = 9
IDLE = 0                   # no button: a pad's set bits are presses (labseat.c counts pad & ~prev)
BLOB_SEAT, BLOB_DECODE = 1, 2
FIELD_S = 1 / 60.0
HASH_PERIOD = 600
PACE_EVERY_S = 1.0
PACE_AHEAD = 4              # runs our Saturn holds past the slowest console before we hold one
JITTER = 1.5                # fields an up leg may vary past its floor before its pad moves to a later run
ANCHOR_S = 2.0              # the console's timeline is the lower envelope of its last ANCHOR_S of runs
RTT_S = 0.09                # the modem leg's round trip when no LINE step has measured it
QUEUE = 7                   # bundles sent ahead of the Saturn's run (LS_QUEUE - 1)
REDUNDANT = 8               # decided values repeated in each LAB_SEAT datagram
FIFO_READ = 16

# profile models: (modem ms mean, jitter, spike share, spike ms, inet ms mean, jitter, loss share)
PROFILES = {
    "good": (45, 5, 0.0, 0, 15, 3, 0.0),
    "typical": (55, 15, 0.02, 100, 30, 10, 0.002),
    "bad": (80, 40, 0.05, 300, 60, 30, 0.02),
    "watcher_slow": (150, 80, 0.05, 400, 200, 100, 0.03),
}


def make_trace(profile, seat, n, seed):
    rng = random.Random("%s/%d/%d" % (profile, seat, seed))
    m, mj, sp, sms, i, ij, loss = PROFILES[profile]
    out = []
    burst = 0
    for _ in range(n):
        modem = max(5.0, rng.gauss(m, mj)) + (sms * rng.random() if rng.random() < sp else 0)
        inet = max(1.0, rng.gauss(i, ij))
        if burst:
            burst -= 1
            lost = "M"
        elif rng.random() < loss:
            lost = rng.choice("MI")
            burst = rng.randrange(0, 3) if lost == "M" else 0
        else:
            lost = "-"
        out.append((round(modem, 1), round(inet, 1), lost))
    return out


def write_trace(path, rows, name):
    with open(path, "w") as f:
        f.write("# lab trace v1 name=%s\n" % name)
        for m, i, l in rows:
            f.write("%.1f %.1f %s\n" % (m, i, l))


def read_trace(path):
    rows = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            p = line.split()
            rows.append((float(p[0]), float(p[1]), p[2] if len(p) > 2 else "-"))
    if not rows:
        raise ValueError("%s: no packets" % path)
    return rows


def trace_for(folder, profile, seat, n, seed):
    if folder:
        path = os.path.join(folder, "%s.%d.trace" % (profile, seat))
        if os.path.isfile(path):
            return read_trace(path), path
        rows = make_trace(profile, seat, n, seed)
        try:
            os.makedirs(folder, exist_ok=True)
            write_trace(path, rows, "%s seat %d" % (profile, seat))
        except OSError:
            path = None
        return rows, path
    return make_trace(profile, seat, n, seed), None


def _sha256(path):
    """The trace file's sha256 (in the seats log, so the bundle's copy can be checked), or None."""
    if not path:
        return None
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def pad_script(seed, seat, runs):
    """A seat's recorded input: a press of one button every 20-90 runs, held 3-12 runs. [(run, pad)] changes."""
    rng = random.Random("pads/%d/%d" % (seed, seat))
    out, r = [(0, IDLE)], rng.randrange(10, 60)
    while r < runs:
        bit = rng.choice((0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11))
        out.append((r, 1 << bit))
        r += rng.randrange(3, 13)
        out.append((r, IDLE))
        r += rng.randrange(20, 90)
    return out


def pad_at(script, run):
    pad = IDLE
    for r, v in script:
        if r > run:
            break
        pad = v
    return pad


def seat_step(lab, session, profile, fields):
    label = lab.label if lab is not None else "A"
    my = 0 if label == "A" else 1
    script = pad_script(session, my, fields + DELAY + 8)
    blob = lw.pad_changes(script)
    p = dict(wire=1, seats=SEATS, seat=my, padw=PADW, reads=1, second_at=0, fields=fields, silence=180,
             blob=BLOB_SEAT, crc=lw.crc32(blob), period=HASH_PERIOD)
    return ls.Step("S5 seats %s" % profile, 5, lw.P_SEAT, p, budget=int(fields / 60.0) + 30, raw_s=fields / 60.0,
                   blobs={BLOB_SEAT: blob}, meta=dict(sync=True, profile=profile, my_seat=my))


def decode_rows(seed, frames=600):
    """C2's rows: 10 seats of 2-byte pads from the seats' scripts."""
    scripts = [pad_script(seed, s, frames) for s in range(SEATS)]
    return [b"".join(struct.pack(">H", pad_at(scripts[s], f)) for s in range(SEATS)) for f in range(frames)]


def decode_step(session):
    """DECODE: labwire.down_stream's blob (bundles and spans as the helper sends them); the expected CRC32 is over
    the rows decoded (section 9: seats x 2 bytes per run)."""
    rows = decode_rows(session)
    blob = lw.down_stream(rows)
    crc = 0
    for r in rows:
        crc = zlib.crc32(r, crc)
    p = dict(wire=1, seats=SEATS, padw=PADW, blob=BLOB_DECODE, crc=lw.crc32(blob), repeats=100)
    return ls.Step("S4 DECODE", 4, lw.P_DECODE, p, budget=60, blobs={BLOB_DECODE: blob},
                   meta=dict(expect_crc=crc & 0xFFFFFFFF))


class FifoRunner:
    """C1's stream: the pattern 30-6F counting, at start + k * step B/s for each step of fields_per_step fields."""

    def __init__(self, lab):
        self.lab = lab
        self.w = None

    def raw_start(self, run, session, now):
        p = run.params
        self.w = dict(t0=now, sent=0, per=[0] * p["steps"], k=0, p=p, ctr=0, owed=0.0, last=now)
        run.helper["fifo_sent"] = self.w["per"]

    def raw_due(self, run, session, now):
        return now + FIELD_S / 2 if self.w else None

    def raw_tick(self, run, session, now):
        w = self.w
        if not w:
            return
        p = w["p"]
        k = int((now - w["t0"]) / (p["fields_per_step"] * FIELD_S))
        if k >= p["steps"]:
            return
        rate = p["start_bps"] + k * p["step_bps"]
        w["owed"] += rate * (now - w["last"])
        w["last"] = now
        n = int(w["owed"])
        if n <= 0:
            return
        w["owed"] -= n
        data = bytes(0x30 + ((w["ctr"] + i) % 0x40) for i in range(n))
        w["ctr"] = (w["ctr"] + n) % 0x40
        if self.lab.port.raw(data):
            w["per"][k] += n

    def raw_in(self, run, session, data):
        pass

    def raw_end(self, run, session, now):
        self.w = None


class SeatRunner:
    """S5's helper side (and DECODE's expected CRC)."""

    def __init__(self, lab):
        self.lab = lab
        self.st = None
        self.peer_runs = {}             # run -> (pad, arrival t) from the lab peer's LAB_SEAT

    # -- DECODE: nothing to stream; the expected CRC is in the step's meta --

    def prepare(self, run, session):
        if run.step.probe == lw.P_DECODE:
            run.helper["expect_crc"] = run.step.meta.get("expect_crc")
        if run.step.probe == lw.P_SEAT:
            self.peer_runs = {}

    # -- SEAT --

    def raw_start(self, run, session, now):
        p = run.params
        prof = run.step.meta.get("profile", "good")
        sid = session.session
        my = p["seat"]
        fields = p["fields"]
        has_peer = self.lab.peer() is not None
        seats = []
        traces = {}
        for s in range(SEATS):
            if s == my:
                kind = "own"
            elif s in (0, 1) and has_peer:
                kind = "peer"
            elif s == WATCHER:
                kind = "watcher"
            else:
                kind = "virtual"
            if kind in ("virtual", "watcher"):
                tp = "watcher_slow" if kind == "watcher" else prof
                rows, path = trace_for(self.lab.opts.traces, tp, s, fields + 64, sid)
                traces[s] = dict(profile=tp, path=path, packets=len(rows), sha256=_sha256(path))
            else:
                rows = None
            seats.append(dict(kind=kind, rows=rows, floor=min(x[0] for x in rows) if rows else 0.0,
                              script=pad_script(sid, s, fields + DELAY + 64),
                              decided={}, arrive={}, last_pad=IDLE, moved1=0, moved_more=0, presses=0,
                              pending=None))
        self.st = dict(t0=now, p=p, my=my, seats=seats, next_run=0, released=[], prev=bytes(SEATS * PADW),
                       crc=0, crcs=[], up=self.lab.sb.LsUpParser(width=PADW), sat_run=-1, sat_run_full=-1,
                       last_pace=now - PACE_EVERY_S, held=[], late=[], fifo_t=now, fifo_room=FIFO_READ * p["reads"],
                       queue=bytearray(), bytes_field=collections.Counter(), watcher_lag=[], profile=prof,
                       released_at={}, sent_seat=0, has_peer=has_peer, delay=run.step.meta.get("delay", DELAY),
                       rtt=getattr(self.lab, "line_rtt_s", None) or RTT_S, est_win=collections.deque(), slips=[],
                       watcher_waits=0)
        run.helper["seats"] = dict(profile=prof, traces=traces, has_peer=has_peer, my_seat=my)
        self.lab.log.write("seats", ev="start", step=run.step.name, profile=prof, traces=traces, has_peer=has_peer,
                           my_seat=my, delay=DELAY)

    def raw_due(self, run, session, now):
        return now + FIELD_S / 4 if self.st else None

    def raw_in(self, run, session, data):
        st = self.st
        if not st:
            return
        now = self.lab.clock()
        for run_lo, pad, info, lead in st["up"].feed(data):
            full = st["sat_run_full"] + ((run_lo - st["sat_run_full"]) & 0xFF) if st["sat_run_full"] >= 0 else run_lo
            if full < st["sat_run_full"]:
                continue
            st["sat_run_full"] = full
            st["sat_lead"] = lead
            # the console's timeline: the lower envelope of (arrival - run x T) over the last ANCHOR_S, so it
            # follows a console that stalled (each slip of a field or more is logged: W5's input)
            est = now - full * FIELD_S
            win = st["est_win"]
            win.append((now, est))
            while win and win[0][0] < now - ANCHOR_S:
                win.popleft()
            anchor = min(e for _, e in win)
            if "anchor" in st and anchor - st["anchor_logged"] >= FIELD_S:
                st["slips"].append((full, round((anchor - st["anchor_logged"]) * 1000, 1)))
                self.lab.log.write("seats", ev="slip", run=full, ms=round((anchor - st["anchor_logged"]) * 1000, 1))
                st["anchor_logged"] = anchor
            if "anchor" not in st:
                st["anchor_logged"] = anchor
            st["anchor"] = anchor
            # our own seat: the pad sampled at run `full`, to play at full + DELAY, reached its owner (us) now
            self._arrive(st["seats"][st["my"]], full + st["delay"], pad, now, own=True)

    def _watcher_val(self, st, r, w, now):
        """The watcher's entry in run r's row: idle, at once, whatever its line (W4: nothing waits for it)."""
        return (IDLE, st["t0"])

    def _deadline(self, st, r):
        """The owner's deadline for run r: its sample's time on the console's timeline (whose anchor already carries
        the up leg's floor) plus JITTER fields for the up leg's variation."""
        return st.get("anchor", st["t0"]) + (r - st["delay"] + JITTER) * FIELD_S

    def _arrive(self, seat, r, pad, t, own=False):
        """A seat's pad for run r reached its owner at t: decide it (edge-decided), counting moved presses."""
        st = self.st
        dec = seat["decided"]
        if r not in dec and t <= self._deadline(st, r):
            dec[r] = (pad, t)
            return
        # late (its run was already decided, as the pad before): the pad lands on the first open run whose deadline
        # it makes; a change that lands there is a moved press (W3)
        k = r
        while k in dec or self._deadline(st, k) < t:
            k += 1
        before = dec.get(k - 1, dec.get(r - 1, (IDLE, 0)))[0]
        dec[k] = (pad, t)
        if pad != before and k > r:
            if k - r == 1:
                seat["moved1"] += 1
            else:
                seat["moved_more"] += 1

    def _decide_own(self, st, now):
        """Our seat's owner is us: every run whose deadline passed with no pad from our Saturn is decided as the pad
        before it, and the decided values go to the lab peer at once (each datagram repeats the last few)."""
        seat = st["seats"][st["my"]]
        if "anchor" not in st or seat["kind"] != "own":
            return
        dec = seat["decided"]
        r = st.setdefault("own_next", st["delay"])
        start = r
        while r in dec or now >= self._deadline(st, r):
            if r not in dec:
                dec[r] = (dec.get(r - 1, (IDLE, 0))[0], self._deadline(st, r))
            r += 1
        st["own_next"] = r
        if r != start:
            self._send_peer(st, r - 1)

    def _virtual(self, seat, s, r, now):
        """A virtual seat's decided value for run r and when it reaches us. Its owner decides at the deadline with the
        newest sample that had reached it by then (its trace's modem leg; a packet lost there is carried by the next
        one), so a late sample is a moved press (W3), never a wait; the decided value then crosses the internet leg
        (an I-lost packet is repaired by the next, a field later)."""
        st = self.st
        rows = seat["rows"]
        n = r - st["delay"]
        if n < 0:
            return (IDLE, st["t0"])
        dl = self._deadline(st, r)
        anchor = st.get("anchor", st["t0"])

        floor = seat["floor"]

        def reached(m):                 # the trace's up-leg variation over its floor, on our console's timeline
            k = m
            while rows[k % len(rows)][2] == "M" and k < m + 64:
                k += 1
            return anchor + k * FIELD_S + (rows[k % len(rows)][0] - floor) / 1000.0
        script = seat["script"]
        got = n
        while got > 0 and reached(got) > dl:
            got -= 1
        pad = pad_at(script, got) if seat["kind"] != "watcher" else IDLE
        if pad != seat.get("decided_pad", IDLE):
            c = got                         # the change this pad came with: when it was sampled
            while c > 0 and pad_at(script, c - 1) == pad:
                c -= 1
            late = r - (c + st["delay"])
            if late == 1:
                seat["moved1"] += 1
            elif late > 1:
                seat["moved_more"] += 1
            seat["decided_pad"] = pad
        j = n
        while rows[j % len(rows)][2] == "I" and j < n + REDUNDANT:
            j += 1
        return pad, dl + rows[j % len(rows)][1] / 1000.0 + (j - n) * FIELD_S

    def raw_tick(self, run, session, now):
        st = self.st
        if not st:
            return
        p = st["p"]
        # the FIFO: 16 bytes a read, reads per field
        fields = int((now - st["fifo_t"]) / FIELD_S)
        if fields > 0:
            st["fifo_t"] += fields * FIELD_S
            st["fifo_room"] = FIFO_READ * p["reads"]
        self._decide_own(st, now)
        self._log_rate(st, now)
        # release runs whose every player's decided value is in
        while st["next_run"] < p["fields"] and len(st["queue"]) < 64:
            r = st["next_run"]
            if r - max(0, st["sat_run_full"]) > QUEUE:
                break
            if r >= st["delay"] and "anchor" not in st:
                break                       # deadlines run on the console's timeline: wait for its first run
            row, ready, last_seat, last_t = [], True, None, None
            for s, seat in enumerate(st["seats"]):
                kind = seat["kind"]
                if r < st["delay"]:
                    val = (IDLE, st["t0"])
                elif kind == "own":
                    val = seat["decided"].get(r) if r < st.get("own_next", st["delay"]) else None
                elif kind == "peer":
                    val = self.peer_runs.get(r)
                elif kind == "watcher":
                    w = self._virtual(seat, s, r, now)
                    val = self._watcher_val(st, r, w, now)      # never waited on: its pad is idle
                    if val is None:                             # W4, measured: the release stopped for the watcher
                        if st.get("watcher_wait_run") != r:
                            st["watcher_wait_run"] = r
                            st["watcher_waits"] += 1
                    else:
                        st["watcher_lag"].append(w[1] - self._deadline(st, r))
                else:
                    val = seat.get("cache", {}).get(r)
                    if val is None:
                        val = self._virtual(seat, s, r, now)
                        seat.setdefault("cache", {})[r] = val
                    if val[1] > now:
                        val = None
                if val is None:
                    ready = False
                    break
                if kind != "watcher" and (last_t is None or val[1] > last_t):
                    last_seat, last_t = s, val[1]
                row.append(val[0])
            if not ready:
                break
            # pacing (W5): our Saturn ahead of the slowest console by PACE_AHEAD runs: hold this run once a second
            if self._pace(st, r, now):
                break
            for s, seat in enumerate(st["seats"]):
                seat["presses"] += bin(row[s] & ~seat["last_pad"] & 0xFFFF).count("1")
                seat["last_pad"] = row[s]
            cur = b"".join(struct.pack(">H", v) for v in row)
            sb = self.lab.sb
            st["queue"] += sb.ls_pad_reset(sb.ls_down(r, st["prev"], cur, PADW))
            st["prev"] = cur
            st["crc"] = zlib.crc32(cur, st["crc"])
            if (r + 1) % p["period"] == 0:
                st["crcs"].append(st["crc"] & 0xFFFFFFFF)
            due = st.get("anchor", st["t0"]) + r * FIELD_S - st["rtt"]       # it must reach the console by then
            late = now - due
            leg = "internet" if last_seat is not None and st["seats"][last_seat]["kind"] != "own" else "modem"
            if late > 0:
                st["late"].append((r, round(late * 1000, 1), last_seat, leg))
            st["released_at"][r] = now
            st["next_run"] += 1
        # write what the FIFO takes this field
        if st["queue"] and st["fifo_room"] > 0:
            n = min(st["fifo_room"], len(st["queue"]))
            data = bytes(st["queue"][:n])
            if self.lab.port.raw(data):
                del st["queue"][:n]
                st["fifo_room"] -= n
                st["bytes_field"][int((now - st["t0"]) / FIELD_S)] += n

    def _log_rate(self, st, now):
        """Once a second: the console's run (one a field it plays), the runs released to it and the queue. Rehearsal
        1, N4: S5 stalled with the emulators at ~25 fields a second against wall-clock deadlines; this tells a console
        that runs slow from a release that waits."""
        t, k = st.setdefault("rate_t", st["t0"]), st.setdefault("rate_run", st["sat_run_full"])
        if now - t < 1.0:
            return
        run = st["sat_run_full"]
        self.lab.log.write("seats", ev="rate", run=run, released=st["next_run"], queue=len(st["queue"]),
                           runs_per_s=round((run - k) / (now - t), 1), late=len(st["late"]), held=len(st["held"]))
        st["rate_t"], st["rate_run"] = now, run

    def _pace(self, st, r, now):
        if not st["has_peer"] or now - st["last_pace"] < PACE_EVERY_S:
            return False
        peer_run = max(self.peer_runs) if self.peer_runs else None
        mine = st["sat_run_full"]
        if peer_run is None or mine < 0 or mine - (peer_run - st["delay"]) < PACE_AHEAD:
            return False
        st["last_pace"] = now
        st["held"].append((r, mine, peer_run))
        self.lab.log.write("seats", ev="pace", run=r, ours=mine, peer=peer_run)
        return True

    def _send_peer(self, st, r):
        seat = st["seats"][st["my"]]
        lo = max(st["delay"], r - REDUNDANT + 1)
        pads = [seat["decided"].get(k, (IDLE, 0))[0] for k in range(lo, r + 1)]
        if pads:
            self.lab.peer_send_raw(0x14, struct.pack(">IB", lo, len(pads)) + b"".join(struct.pack(">H", v)
                                                                                      for v in pads))

    def on_datagram(self, p, b):
        if len(b) < 5:
            return
        lo, n = struct.unpack(">IB", b[:5])
        now = self.lab.clock()
        for i in range(n):
            if 5 + 2 * i + 2 > len(b):
                break
            r = lo + i
            if r not in self.peer_runs:
                self.peer_runs[r] = (struct.unpack(">H", b[5 + 2 * i:7 + 2 * i])[0], now)

    def raw_end(self, run, session, now):
        st = self.st
        if not st:
            return
        bf = sorted(st["bytes_field"].values()) or [0]
        lag = sorted(st["watcher_lag"]) or [0.0]
        summary = dict(
            released=st["next_run"], crcs=st["crcs"], crc=st["crc"] & 0xFFFFFFFF,
            moved1=[s["moved1"] for s in st["seats"]], moved_more=[s["moved_more"] for s in st["seats"]],
            presses=[s["presses"] for s in st["seats"]], late_runs=len(st["late"]),
            late_by_leg=dict(collections.Counter(x[3] for x in st["late"])),
            held=len(st["held"]), held_runs=[h[0] for h in st["held"]][:64], slips=st["slips"][:64],
            delay=st["delay"], rtt_ms=round(st["rtt"] * 1000, 1),
            watcher_waits=st["watcher_waits"], watcher_lag_ms=dict(p50=round(lag[len(lag) // 2] * 1000, 1),
                                                 max=round(lag[-1] * 1000, 1)),
            bytes_per_field=dict(mean=round(sum(bf) / max(1, len(bf)), 2), max=bf[-1]),
            late_first=st["late"][:64])
        com = (run.whole or {}).get("common")
        if com and now > st["t0"]:              # the console's field rate over the window (N4: logged, not checked)
            fields = com["end"][0] - com["start"][0]
            fps = fields / (now - st["t0"])
            rate = dict(console_fields=fields, window_s=round(now - st["t0"], 3), console_fps=round(fps, 2),
                        console_slow=fps < 55.0)
            summary.update(rate)
            self.lab.log.write("seats", ev="console_rate", step=run.step.name, **rate)
        run.helper["seats"].update(summary)
        self.lab.log.write("seats", ev="end", step=run.step.name, **summary)
        run.helper["seats"]["late_all"] = [x[0] for x in st["late"]]    # every late run, for W7's join only
        self.st = None

    def on_result(self, run, session):
        """W7: join the disc's stalls (its first 64) with every run we released late: a stall on a run we released
        late is the internet leg's, one we released in time the modem leg's."""
        r = run.result or {}
        h = run.helper.get("seats")
        if run.step.probe != lw.P_SEAT or not h:
            return
        late = set(h.pop("late_all", None) or [x[0] for x in h.get("late_first", [])])
        legs = collections.Counter()
        for s in r.get("stall_list", []):
            legs["internet" if s["run"] in late else "modem"] += 1
        h["stall_legs"] = dict(legs)
        self.lab.log.write("seats", ev="stalls_by_leg", step=run.step.name, legs=dict(legs),
                           disc_stalls=r.get("stalls"), disc_stall_fields=r.get("stall_fields"))

    def next_due(self):
        return None

    def tick(self):
        pass
