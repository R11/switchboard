"""Lab mode's wire as the link test disc speaks it (notes/lab-interface.md): the LT_CTRL bodies both ways, the
stamped packets, each probe's result, the SD record and the clock maths. linktest/labwire.c is the disc's side.

Pure: no sockets, no clock. The helper's lab mode (its script, scheduler and logs) builds on it."""

import struct
import zlib

import sbhelper as sb           # tests may swap in the module under test: labwire.sb = ...

CAP_LAB = 0x8000
LAB_VER, GO_VER, WIRE = 1, 2, 1
T_STEP, T_ABORT, T_PING, T_GRANT, T_LOAD, T_GET = 0x20, 0x21, 0x22, 0x23, 0x24, 0x25
T_ACK, T_RESULT, T_PONG, T_SDREQ, T_SDDONE, T_DATA = 0x28, 0x29, 0x2A, 0x2B, 0x2C, 0x2D
B5, B6, B7 = 0xB5, 0xB6, 0xB7
LAB_MIN = dict(sb.LT_MIN)
LAB_MIN.update({B5: 16, B6: 5, B7: 11})
PROBES = ("IDENT", "LINE", "DIAL", "FIFO", "DECODE", "XOR", "SEAT", "EXIT", "END")
(P_IDENT, P_LINE, P_DIAL, P_FIFO, P_DECODE, P_XOR, P_SEAT, P_EXIT, P_END) = range(9)
STATUS = ("ok", "aborted (helper)", "aborted (button B)", "budget spent", "unsupported probe", "bad params", "busy",
          "blob missing or bad CRC", "call lost", "helper silent", "SD error", "no Satiator", "manifest absent",
          "manifest too big")
ACK_RAW, ACK_SD = 0x01, 0x02
CAPS = dict(ident=0x01, stamped=0x02, dial=0x04, fifo=0x08, decode=0x10, xor=0x20, seat=0x40, sd=0x80,
            field_irq=0x100, load=0x200, exit=0x400)
R_HEAD, R_STEP, R_RESULT, R_BULK, R_SDW, R_NOTE, R_END = range(1, 8)
NOTES = {1: "call lost", 2: "redial", 3: "helper silent", 4: "button abort", 5: "result unacked", 6: "BULK dropped",
         7: "RESET seen in S5", 8: "EXIT"}
COMMON = 30
NONE16 = 0xFFFF
PIECE = 512
LOAD_UNIT = 32                  # the disc marks a blob in 32-byte units (plus the prefix pieces in order extend)


def crc32(data, crc=0):
    return zlib.crc32(data, crc) & 0xFFFFFFFF


def ctrl(typ, body):
    """An LT_CTRL packet of one lab message."""
    return sb.lt_pack(sb.LT_CTRL, bytes([typ]) + body, 0)


def parser():
    """The link test stream with lab mode's stamped syncs."""
    return sb.LtParser(LAB_MIN)


# ---- clocks ----

def hstamp(mono_ns, real_ns):
    return struct.pack(">QQ", mono_ns & (1 << 64) - 1, real_ns & (1 << 64) - 1)


def sstamp(b, off=0):
    """(field, frt): an S-stamp."""
    return struct.unpack_from(">IH", b, off)


def span256(a, b, tpf16):
    """From S-stamp a to b in 1/256 field, as the disc's lw_span256 (None: no tpf)."""
    if not tpf16:
        return None
    v = (b[0] - a[0]) * 256 + int((b[1] - a[1]) * 4096 / tpf16)
    return max(0, min(0xFFFE, v))


def unwrap16(low, ref):
    """A field's low 16 bits as the whole count nearest ref."""
    v = (ref & ~0xFFFF) | (low & 0xFFFF)
    if v < ref - 0x8000:
        v += 0x10000
    elif v > ref + 0x8000:
        v -= 0x10000
    return v


def stats(samples):
    """(min, median, p90, p99, max) as the disc's lw_stats16; NONE16 each when there are none."""
    s = sorted(samples)
    n = len(s)
    if not n:
        return (NONE16,) * 5
    at = lambda k: s[min(n - 1, n * k // 100)]
    return s[0], s[n // 2], at(90), at(99), s[-1]


def hist_stats(h):
    """(mean x100, p99, max) of a histogram, as lw_hist_stats."""
    n = sum(h)
    if not n:
        return 0, 0, 0
    want, at, p99 = n * 99 // 100, 0, 0
    for v, c in enumerate(h):
        if at <= want < at + c:
            p99 = v
        at += c
    return min(0xFFFF, sum(v * c for v, c in enumerate(h)) * 100 // n), p99, max(v for v, c in enumerate(h) if c)


# ---- helper -> disc ----

def step(session, seq, sstep, probe, attempt, hs, budget, params=b""):
    return ctrl(T_STEP, struct.pack(">IHBBB", session, seq, sstep, probe, attempt) + hs +
                struct.pack(">HH", budget, len(params)) + params)


def abort(session, seq=0xFFFF, reason=0):
    return ctrl(T_ABORT, struct.pack(">IHB", session, seq, reason))


def ping(session, n, hs):
    return ctrl(T_PING, struct.pack(">IH", session, n) + hs)


def grant(session, seq, ms):
    return ctrl(T_GRANT, struct.pack(">IHH", session, seq, ms))


def load(session, blob, data, piece=PIECE):
    """LAB_LOAD packets for a whole blob, in order."""
    return [ctrl(T_LOAD, struct.pack(">IBHH", session, blob, len(data), off) + data[off:off + piece])
            for off in range(0, len(data), piece)]


def get(session, off, n):
    return ctrl(T_GET, struct.pack(">IIH", session, off, n))


def line_params(size, rate, dirn, mode, fields, stamped):
    return struct.pack(">HBBBHB", size, rate, dirn, mode, fields, stamped)


def dial_params(setup, ec, comp, mod, rep, cmds):
    """cmds: (flags, AT text): flags 01 apply to this dial, 02 query after hang-up, 00 probe only."""
    out = bytes([setup, ec, comp, mod, rep, len(cmds)])
    for fl, text in cmds:
        t = text.encode("ascii")
        out += bytes([fl, len(t)]) + t
    return out


def fifo_params(reads, second_at, most, start_bps, step_bps, steps, fields_per_step, irq=1, pause_at=0, pause=0):
    """irq (FIFO, DECODE, XOR): 1 the VBlank-IN interrupt counts fields, 0 the polled count only for this step.
    pause (the hold test, #20 step 2): in each rate step the disc reads for pause_at fields, reads nothing for pause
    fields, then reads to the step's end; the helper sends only until the pause ends, so every byte read after it is
    one the path held. 0: no pause (today's FIFO, the same bytes)."""
    out = struct.pack(">BHBHHBHB", reads, second_at, most, start_bps, step_bps, steps, fields_per_step, irq)
    return out + struct.pack(">HH", pause_at, pause) if pause else out


def decode_params(seats, blob, crc, repeats, wire=WIRE, padw=2, irq=1):
    return struct.pack(">BBBBIHB", wire, seats, padw, blob, crc, repeats, irq)


def xor_params(k, bytes_per_frame, groups, irq=1):
    return struct.pack(">BBHB", k, bytes_per_frame, groups, irq)


_PEEK_HEX = "0123456789abcdef"


def dial_refused(cmd):
    """True for a DIAL command the disc refuses (status 5), as the lab answer wrapper's refused(): anything that
    changes a modem for good, &W, &Y, &Z, ** or a %! write (%!aammvv), in any case and anywhere in the line; only the
    %!aa peek (exactly two hex digits) is allowed. Spaces and tabs are dropped first: a modem ignores them (V.250), so
    AT& W is AT&W."""
    c = "".join(cmd.split()).lower()
    if "&w" in c or "&y" in c or "&z" in c or "**" in c:
        return True
    i = c.find("%!")
    while i >= 0:
        h = 0
        while i + 2 + h < len(c) and c[i + 2 + h] in _PEEK_HEX:
            h += 1
        if h != 2:
            return True
        i = c.find("%!", i + 2)
    return False


def seat_params(seat, fields, blob=0, crc=0, seats=10, reads=1, second_at=0, silence=0, period=600, wire=WIRE,
                padw=2, stress=None):
    """stress (the input stress step, #20 step 2): dict(peer, blob, crc), the other real seat and its script's blob,
    so the disc matches every change of both real seats it applies against the scripts (its tail in the result)."""
    out = struct.pack(">BBBBBHIHBIH", wire, seats, seat, padw, reads, second_at, fields, silence, blob, crc, period)
    if stress:
        out += struct.pack(">BBBI", 1, stress["peer"], stress["blob"], stress["crc"])
    return out


def change_crc(pads):
    """The CRC32 of a seat's input stream as the stress step checks it: each distinct value in order, 2 bytes big
    endian, a value equal to the one before not counted (the disc's sent and applied CRCs; the scripts' here)."""
    crc, prev = 0, 0
    for v in pads:
        if v != prev:
            crc = zlib.crc32(struct.pack(">H", v), crc)
            prev = v
    return crc & 0xFFFFFFFF


def end_params(done, steps, lines=()):
    """END's params: the checker's counts, then the summary screen's lines (ASCII, 38 characters at most each)."""
    out = struct.pack(">HH", min(done, 0xFFFF), min(steps, 0xFFFF))
    lines = [l.encode("ascii", "replace")[:38] for l in lines][:20]
    if lines:
        out += bytes([len(lines)]) + b"".join(bytes([len(l)]) + l for l in lines)
    return out


def pad_changes(changes):
    """A SEAT up-pads blob: {run u32, pad u16} for each change, in run order."""
    return b"".join(struct.pack(">IH", r, p) for r, p in changes)


def pad_at(changes, run):
    pad = 0
    for r, p in changes:
        if r > run:
            break
        pad = p
    return pad


def down_stream(rows, width=2):
    """DECODE's blob: rows of pads as the helper sends them (a bundle, or a span when a row repeats)."""
    seats = len(rows[0]) // width
    prev, out = bytes(seats * width), b""
    for f, row in enumerate(rows):
        out += sb.ls_pad_reset(sb.ls_span(f, 1) if row == prev and f else sb.ls_down(f, prev, row, width))
        prev = row
    return out


def xor_frames(session, k, bpf, groups):
    """XOR's frames as the disc makes them: [[k frames of bpf bytes] per group]."""
    x, out = session or 0x9E3779B9, []
    for _ in range(groups):
        g = bytearray()
        for _ in range(k * bpf):
            x ^= (x << 13) & 0xFFFFFFFF
            x ^= x >> 17
            x ^= (x << 5) & 0xFFFFFFFF
            g.append(x & 0xFF)
        out.append([bytes(g[i * bpf:(i + 1) * bpf]) for i in range(k)])
    return out


# ---- stamped packets ----

def b6(seq):
    return sb.lt_pack(B6, struct.pack(">H", seq), 0)


def b7(idx, seq, field16, frt, flags=0):
    return sb.lt_pack(B7, struct.pack(">BHHHB", idx, seq, field16 & 0xFFFF, frt, flags), 0)


def parse_b5(head):
    seq, tf, tt, src, rseq, rf, rt = struct.unpack(">HHHBHHH", head[:13])
    return dict(seq=seq, tx=(tf, tt), src=None if src == 0xFF else src, rx_seq=rseq, rx=(rf, rt))


# ---- disc -> helper ----

def _str(b, off):
    n = b[off]
    return b[off + 1:off + 1 + n].decode("ascii", "replace"), off + 1 + n


def common(b, off=0):
    s0, s1 = sstamp(b, off), sstamp(b, off + 6)
    missed, tpf16, gap, draw, ovr, frm, bad = struct.unpack_from(">hIHIHHH", b, off + 12)     # R13: signed
    return dict(start=s0, end=s1, missed=missed, tpf16=tpf16, gap=gap, draw=draw, overruns=ovr, framing=frm, bad=bad)


def parse(typ, body):
    """A lab control body from the disc as a dict (type, session and the rest); None for any other type."""
    if len(body) < 4:
        return None
    ses = struct.unpack_from(">I", body)[0]
    d = dict(type=typ, session=ses)
    if typ == T_ACK and len(body) >= 17:
        seq, probe, status = struct.unpack_from(">HBB", body, 4)
        flags, arg = struct.unpack_from(">BH", body, 14)
        d.update(seq=seq, probe=probe, status=status, at=sstamp(body, 8), flags=flags, arg=arg)
    elif typ == T_RESULT and len(body) >= 12 + COMMON:
        seq, sstep, probe, attempt, status, part, parts = struct.unpack_from(">HBBBBBB", body, 4)
        d.update(seq=seq, sstep=sstep, probe=probe, attempt=attempt, status=status, part=part, parts=parts,
                 common=common(body, 12), body=bytes(body[12 + COMMON:]), raw=bytes(body))
    elif typ == T_PONG and len(body) >= 21:
        d.update(n=struct.unpack_from(">H", body, 4)[0], got=sstamp(body, 6), sent=sstamp(body, 12), state=body[18],
                 seq=struct.unpack_from(">H", body, 19)[0])
    elif typ == T_SDREQ and len(body) >= 8:
        d.update(pending=struct.unpack_from(">I", body, 4)[0])
    elif typ == T_SDDONE and len(body) >= 19:
        st, nb, cmds, fields, sf, st_, ovr = struct.unpack_from(">BIHHHHH", body, 4)
        d.update(status=st, bytes=nb, commands=cmds, fields=fields, slowest=(sf, st_), overruns=ovr,
                 pending=struct.unpack_from(">I", body, 19)[0] if len(body) >= 23 else None)
    elif typ == T_DATA and len(body) >= 8:
        d.update(off=struct.unpack_from(">I", body, 4)[0], data=bytes(body[8:]))
    else:
        return None
    return d


class Results:
    """LAB_RESULT parts in, whole results out (the parts' bodies joined in order)."""

    def __init__(self):
        self.parts = {}

    def add(self, d):
        key = (d["session"], d["seq"])
        got = self.parts.setdefault(key, {})
        got[d["part"]] = d
        if len(got) < d["parts"]:
            return None
        del self.parts[key]
        whole = dict(got[0])
        whole["body"] = b"".join(got[i]["body"] for i in range(d["parts"]))
        whole["raw_parts"] = [got[i]["raw"] for i in range(d["parts"])]
        whole["body"], miss = split_misses(whole["body"], whole.get("common"))
        whole["result"] = decode_result(whole["probe"], whole["body"])
        if miss:
            whole["result"]["missed_at"] = miss
        return whole


MISS_WHERE = ("none", "loop", "stall", "uart", "tail")


def split_misses(body, common):
    """A result body's missed-field list (step 4, #20: lab.c step_finish), when the step missed fields: the body
    without it, and [{field, run, where, n}] (the first 16: field from the step's start, run, where the code polled
    next, edges missed there)."""
    if not common or not common.get("missed") or len(body) < 3 or bytes(body[-2:]) != b"MS":
        return body, []
    n = body[-3]
    at = len(body) - 3 - 6 * n
    if n == 0 or at < 0:
        return body, []
    out = []
    for i in range(n):
        f, r, w, k = struct.unpack_from(">HHBB", body, at + 6 * i)
        out.append(dict(field=f, run=r, where=MISS_WHERE[w] if w < len(MISS_WHERE) else w, n=k))
    return bytes(body[:at]), out


def decode_result(probe, b):
    """A probe's result body as a dict (notes/lab-interface.md section 9)."""
    if probe == P_IDENT:
        ver, o = _str(b, 0)
        commit, o = _str(b, o)
        go_ver, lab_ver, caps, wire, sat = struct.unpack_from(">BBIBB", b, o)
        fw, o = _str(b, o + 8)
        aether, mst, mlen, mcrc = struct.unpack_from(">BBHI", b, o)
        o += 8
        return dict(version=ver, commit=commit, go_ver=go_ver, lab_ver=lab_ver, caps=caps, wire=wire,
                    satiator={0: None, 1: True, 2: False}.get(sat), firmware=fw, aether=bool(aether),
                    manifest_status=mst, manifest=bytes(b[o:o + mlen]), manifest_crc=mcrc,
                    manifest_ok=crc32(b[o:o + mlen]) == mcrc and len(b) - o == mlen)
    if probe == P_LINE:
        v = struct.unpack_from(">IIIIIIIIH5H", b)
        keys = ("up_bytes", "down_bytes", "up_packets", "down_packets", "lost", "resent", "not_sent", "cts_low")
        d = dict(zip(keys, v[:8]))
        if d["cts_low"] == 0xFFFFFFFF:
            d["cts_low"] = None
        d["rtt_n"] = v[8]
        d["rtt256"] = dict(zip(("min", "median", "p90", "p99", "max"), (None if x == NONE16 else x for x in v[9:])))
        return d
    if probe == P_DIAL:
        setup, n = b[0], b[1]
        o, cmds = 2, []
        for _ in range(n):
            fl, res = b[o], b[o + 1]
            text, o = _str(b, o + 2)
            cmds.append(dict(flags=fl, result=("none", "OK", "ERROR", "CONNECT", "NO CARRIER")[res], text=text))
        connect, o = _str(b, o)
        atd, fell = struct.unpack_from(">HB", b, o)
        missed = struct.unpack_from(">h", b, o + 3)[0] if len(b) >= o + 5 else None
        return dict(setup=setup, commands=cmds, connect=connect, atd_fields=None if atd == NONE16 else atd,
                    fallback=bool(fell), dial_missed=missed)
    if probe == P_FIFO:
        out, o = [], 1
        for _ in range(b[0]):
            taken, lost, ovr, ovf, most = struct.unpack_from(">IIHHB", b, o)
            hist = list(struct.unpack_from(">49H", b, o + 13))
            out.append(dict(taken=taken, lost=lost, overruns=ovr, overrun_fields=ovf, most=most, hist=hist))
            o += 13 + 98
        if len(b) >= o + HOLD_STEP * len(out) > o:    # a pause in the params: each step's hold after the steps
            for s in out:
                before, after, intact, first, drain = struct.unpack_from(">IIIBH", b, o)
                s["hold"] = dict(before=before, after=after, intact=intact, first=first,
                                 drain=None if drain == NONE16 else drain)
                o += HOLD_STEP
        return dict(steps=out)
    if probe == P_DECODE:
        frames, mn, med, mx, total, empty, crc = struct.unpack_from(">HHHHIHI", b)
        return dict(frames=frames, ticks=(mn, med, mx), total=total, empty=empty, crc=crc)
    if probe == P_XOR:
        mn, med, mx, empty, ok, groups = struct.unpack_from(">6H", b)
        return dict(ticks=(mn, med, mx), empty=empty, correct=ok, groups=groups)
    if probe == P_SEAT:
        hist = list(struct.unpack_from(">64H", b))
        o = 128
        mean, p99, mx, ovr, ovf, rx_bad, stall_fields, stalls, longest, listed = struct.unpack_from(">6HIHHB", b, o)
        o += 21
        st = [struct.unpack_from(">IIH", b, o + 10 * i) for i in range(listed)]
        o += 10 * listed
        runs, last, seats = struct.unpack_from(">IIB", b, o)
        o += 9
        presses = list(struct.unpack_from(">%dI" % seats, b, o))
        o += 4 * seats
        sent, nh, last_n = struct.unpack_from(">IHB", b, o)
        o += 7
        hashes = list(struct.unpack_from(">%dI" % last_n, b, o))
        o += 4 * last_n
        gap, draw, resets, ended = struct.unpack_from(">HIBB", b, o)
        stress = _stress_tail(b, o + 8) if len(b) > o + 8 else None
        return dict(stress=stress, hist=hist, mean100=mean, p99=p99, max=mx, overruns=ovr, overrun_fields=ovf, rx_bad=rx_bad,
                    stall_fields=stall_fields, stalls=stalls, longest=longest,
                    stall_list=[dict(run=r, field=f, fields=n) for r, f, n in st], runs=runs,
                    last_run=None if last == 0xFFFFFFFF else last, presses=presses, sent_presses=sent, hashes=nh,
                    last_hashes=hashes, gap=gap, draw=draw, resets=resets, ended_by="silence" if ended else "count")
    if probe == P_END:
        steps, ok, unacked, written, windows, errors, pending = struct.unpack_from(">HHHIHHI", b)
        return dict(steps=steps, ok=ok, unacked=unacked, sd_written=written, windows=windows, sd_errors=errors,
                    pending=pending)
    return dict(raw=bytes(b))


HOLD_STEP = 15                  # a hold step's tail: before, after, intact u32, first read u8, drain fields u16
STRESS_NONE, STRESS_SKIPPED = 0xFE, 0xFF    # a stress log entry's fields: never applied (the window ended), skipped


def _stress_tail(b, o):
    """SEAT's stress tail: the disc's own sent stream and, per real seat, its applied stream and each expected
    change's delay (fields from the pad read at the change's run to the field it was applied, runs between them)."""
    if b[o] != 1:
        return None
    sent_crc, sent_n, n = struct.unpack_from(">IHB", b, o + 1)
    o += 8
    seats = []
    for _ in range(n):
        seat, crc, applied, bad, k = struct.unpack_from(">BIHHH", b, o)
        o += 11
        log = [(b[o + 2 * i], b[o + 2 * i + 1]) for i in range(k)]
        o += 2 * k
        seats.append(dict(seat=seat, crc=crc, applied=applied, bad=bad, log=log))
    return dict(sent_crc=sent_crc, sent_n=sent_n, seats=seats)


def stress_tail(sent_crc, sent_n, seats):
    """seats: [dict(seat, crc, applied, bad, log=[(fields, runs)])], as the disc builds the tail."""
    out = struct.pack(">BIHB", 1, sent_crc, sent_n, len(seats))
    for s in seats:
        out += struct.pack(">BIHHH", s["seat"], s["crc"], s["applied"], s["bad"], len(s["log"]))
        out += b"".join(bytes(x) for x in s["log"])
    return out


# ---- the SD record ----

def records(data):
    """[(type, payload)] of a record file up to its first bad length or CRC; and the offset reading stopped at."""
    out, o = [], 0
    while o + 7 <= len(data):
        if data[o:o + 2] != b"LR":
            break
        n = struct.unpack_from(">H", data, o + 3)[0]
        if o + 7 + n > len(data) or sb.crc16(data[o:o + 5 + n]) != struct.unpack_from(">H", data, o + 5 + n)[0]:
            break
        out.append((data[o + 2], bytes(data[o + 5:o + 5 + n])))
        o += 7 + n
    return out, o


def record_name(session):
    """The record's 8.3 name: S and the session's low 7 hex digits."""
    return "S%07X.LAB" % (session & 0x0FFFFFFF)


def bulk(payload):
    """A BULK payload: (probe, part, kind, dict)."""
    probe, part, kind = struct.unpack_from(">BHB", payload)
    if kind == 1:
        first = struct.unpack_from(">I", payload, 4)[0]
        runs = [dict(run=first + i, check=(c, ct), applied=a, up=None if (u, ut) == (0xFFFF, 0xFFFF) else (u, ut))
                for i, (c, ct, a, u, ut) in enumerate(struct.iter_unpack(">5H", payload[8:]))]
        return probe, part, kind, dict(runs=runs)
    if kind == 2:
        period = struct.unpack_from(">H", payload, 4)[0]
        return probe, part, kind, dict(period=period, hashes=[h for (h,) in struct.iter_unpack(">I", payload[6:])])
    return probe, part, kind, dict(raw=payload[4:])


# ---- the disc's side, for fake discs and tests (helper/tests/fake_linktest.py, test_lab_mode) ----
# Builders of what the disc sends and parsers of what it receives, to section 9's layouts. linktest/lab*.c is the
# disc; these are its stand-in in Python, checked against the parsers above.

def go_body(connect=b"", dial=b"", caps=0x7FF, build=b"", go_ver=GO_VER, lab_ver=LAB_VER, wire=WIRE):
    """LT_GO's body: v2 with the lab tail (go_ver 1: today's, no tail)."""
    out = bytes([go_ver, len(connect)]) + connect + bytes([len(dial)]) + dial
    if go_ver >= GO_VER:
        out += struct.pack(">BIB", lab_ver, caps, wire) + bytes([len(build)]) + build
    return out


def parse_go(body):
    """LT_GO: dict(ver, connect, dial, lab_ver, caps, wire, build); lab_ver 0 for v1 or a tail cut short."""
    b = bytes(body)
    d = dict(ver=b[0] if b else 0, connect="", dial="", lab_ver=0, caps=0, wire=0, build="")
    try:
        d["connect"], o = _str(b, 1)
        d["dial"], o = _str(b, o)
        if d["ver"] >= GO_VER:
            lab_ver, caps, wire = struct.unpack_from(">BIB", b, o)
            build, _ = _str(b, o + 6)
            d.update(lab_ver=lab_ver, caps=caps, wire=wire, build=build)
    except (IndexError, struct.error):
        pass
    return d


def parse_h2s(typ, body):
    """A lab control body from the helper (types 20-25) as a dict; None if short or another type."""
    if len(body) < 4:
        return None
    d = dict(type=typ, session=struct.unpack_from(">I", body)[0])
    try:
        if typ == T_STEP:
            seq, sstep, probe, attempt = struct.unpack_from(">HBBB", body, 4)
            budget, n = struct.unpack_from(">HH", body, 25)
            if len(body) < 29 + n:
                return None
            d.update(seq=seq, sstep=sstep, probe=probe, attempt=attempt, hs=struct.unpack_from(">QQ", body, 9),
                     budget=budget, params=bytes(body[29:29 + n]))
        elif typ == T_ABORT:
            d.update(zip(("seq", "reason"), struct.unpack_from(">HB", body, 4)))
        elif typ == T_PING:
            d.update(n=struct.unpack_from(">H", body, 4)[0], hs=struct.unpack_from(">QQ", body, 6))
        elif typ == T_GRANT:
            d.update(zip(("seq", "ms"), struct.unpack_from(">HH", body, 4)))
        elif typ == T_LOAD:
            blob, total, off = struct.unpack_from(">BHH", body, 4)
            d.update(blob=blob, total=total, off=off, piece=bytes(body[9:]))
        elif typ == T_GET:
            d.update(zip(("off", "n"), struct.unpack_from(">IH", body, 4)))
        else:
            return None
    except struct.error:
        return None
    return d


PARAMS = {P_LINE: (">HBBBHB", ("size", "rate", "dir", "mode", "fields", "stamped")),
          P_FIFO: (">BHBHHBHB", ("reads", "second_at", "most", "start_bps", "step_bps", "steps", "fields_per_step",
                                 "irq")),
          P_DECODE: (">BBBBIHB", ("wire", "seats", "padw", "blob", "crc", "repeats", "irq")),
          P_XOR: (">BBHB", ("k", "bytes_per_frame", "groups", "irq")),
          P_SEAT: (">BBBBBHIHBIH", ("wire", "seats", "seat", "padw", "reads", "second_at", "fields", "silence",
                                    "blob", "crc", "period")),
          P_EXIT: (">B", ("why",)), P_END: (">HH", ("done", "steps"))}


def parse_params(probe, b):
    """A LAB_STEP's params as a dict (the *_params builders make them); ValueError when short. FIFO, DECODE and
    XOR without their irq byte (R16) read as irq 1."""
    try:
        if probe in (P_FIFO, P_DECODE, P_XOR) and len(b) == struct.calcsize(PARAMS[probe][0]) - 1:
            b = bytes(b) + b"\x01"
        if probe == P_DIAL:
            setup, ec, comp, mod, rep, n = struct.unpack_from(">6B", b)
            o, cmds = 6, []
            for _ in range(n):
                fl = b[o]
                text, o = _str(b, o + 1)
                cmds.append((fl, text))
            return dict(setup=setup, ec=ec, comp=comp, mod=mod, rep=rep, cmds=cmds)
        if probe == P_END and not b:
            return {}                       # END without the helper's count (an older helper)
        if probe == P_END and len(b) > 4:
            done, steps, n = struct.unpack_from(">HHB", b)
            o, lines = 5, []
            for _ in range(n):
                text, o = _str(b, o)
                lines.append(text)
            return dict(done=done, steps=steps, lines=lines)
        if probe == P_FIFO and len(b) >= 16:
            d = dict(zip(PARAMS[P_FIFO][1], struct.unpack_from(PARAMS[P_FIFO][0], b)))
            d["pause_at"], d["pause"] = struct.unpack_from(">HH", b, 12)
            return d
        if probe == P_SEAT and len(b) >= 27:
            d = dict(zip(PARAMS[P_SEAT][1], struct.unpack_from(PARAMS[P_SEAT][0], b)))
            flag, peer, blob, crc = struct.unpack_from(">BBBI", b, 20)
            if flag:
                d["stress"] = dict(peer=peer, blob=blob, crc=crc)
            return d
        if probe in PARAMS:
            fmt, keys = PARAMS[probe]
            return dict(zip(keys, struct.unpack_from(fmt, b)))
        return {}
    except (struct.error, IndexError) as e:
        raise ValueError("params of %s: %s" % (PROBES[probe] if probe < len(PROBES) else probe, e))


def ack_body(session, seq, probe, status, at, flags=0, arg=0):
    return struct.pack(">IHBB", session, seq, probe, status) + struct.pack(">IH", *at) + struct.pack(">BH", flags, arg)


def pong_body(session, n, got, sent, state=0, seq=0):
    return struct.pack(">IH", session, n) + struct.pack(">IH", *got) + struct.pack(">IH", *sent) + \
        struct.pack(">BH", state, seq)


def sdreq_body(session, pending):
    return struct.pack(">II", session, pending)


def sddone_body(session, status, nbytes, commands, fields, slowest=(0, 0), overruns=0, pending=None):
    b = struct.pack(">IBIHHHHH", session, status, nbytes, commands, fields, slowest[0], slowest[1], overruns)
    return b + (struct.pack(">I", pending) if pending is not None else b"")


def data_body(session, off, data):
    return struct.pack(">II", session, off) + data


def common_block(start=(0, 0), end=(0, 0), missed=0, tpf16=0, gap=0, draw=0, overruns=0, framing=0, bad=0):
    return struct.pack(">IHIH", start[0], start[1], end[0], end[1]) + \
        struct.pack(">hIHIHHH", missed, tpf16, gap, draw, overruns, framing, bad)


SLICE = 700                     # section 9 R3: a result's body in 700-byte slices, the head and common block in each


def result_packets(session, seq, sstep, probe, attempt, status, com, body):
    """LAB_RESULT packets (R3)."""
    slices = [body[i:i + SLICE] for i in range(0, len(body), SLICE)] or [b""]
    return [ctrl(T_RESULT, struct.pack(">IHBBBBBB", session, seq, sstep, probe, attempt, status, i, len(slices)) +
                 com + s) for i, s in enumerate(slices)]


def _lstr(s, limit=255):
    s = s.encode("ascii") if isinstance(s, str) else bytes(s)
    return bytes([len(s[:limit])]) + s[:limit]


def ident_result(version, commit, caps=0x7FF, satiator=1, firmware="", aether=1, manifest=None, status=None,
                 go_ver=GO_VER, lab_ver=LAB_VER, wire=WIRE):
    """IDENT's body; satiator 1 present, 2 none, 0 unknown; manifest None: absent (status 12)."""
    man = manifest or b""
    mst = 0 if manifest is not None else 12 if status is None else status
    return _lstr(version) + _lstr(commit) + struct.pack(">BBIBB", go_ver, lab_ver, caps, wire, satiator) + \
        _lstr(firmware) + struct.pack(">BBHI", aether, mst, len(man), crc32(man)) + man


def line_result(up_bytes=0, down_bytes=0, up_packets=0, down_packets=0, lost=0, resent=0, not_sent=0, cts_low=0,
                rtt_n=0, rtt256=(NONE16,) * 5):
    return struct.pack(">IIIIIIIIH5H", up_bytes, down_bytes, up_packets, down_packets, lost, resent, not_sent,
                       0xFFFFFFFF if cts_low is None else cts_low, rtt_n, *rtt256)


DIAL_RESULTS = ("none", "OK", "ERROR", "CONNECT", "NO CARRIER")


def dial_result(setup, cmds, connect, atd_fields, fallback=0, dial_missed=0):
    """cmds: (flags, result name, response text); atd_fields None: not measured (FFFF)."""
    out = bytes([setup, len(cmds)])
    for fl, res, text in cmds:
        out += bytes([fl, DIAL_RESULTS.index(res)]) + _lstr(text, 200)
    return out + _lstr(connect) + struct.pack(">HBh", NONE16 if atd_fields is None else min(atd_fields, 0xFFFE),
                                              fallback, dial_missed)


def fifo_result(steps):
    """steps: dict(taken, lost, overruns, overrun_fields, most, hist[49]) and, with a pause, hold=dict(before, after,
    intact, first, drain) each (drain None: never drained)."""
    out = bytes([len(steps)])
    for s in steps:
        out += struct.pack(">IIHHB", s["taken"], s["lost"], s["overruns"], s["overrun_fields"], s["most"]) + \
            struct.pack(">49H", *s["hist"])
    for s in steps:
        h = s.get("hold")
        if h is not None:
            out += struct.pack(">IIIBH", h["before"], h["after"], h["intact"], h["first"],
                               NONE16 if h["drain"] is None else min(h["drain"], 0xFFFE))
    return out


def decode_result_body(frames, ticks, total, empty, crc):
    return struct.pack(">HHHHIHI", frames, ticks[0], ticks[1], ticks[2], total, empty, crc)


def xor_result(ticks, empty, correct, groups):
    return struct.pack(">6H", ticks[0], ticks[1], ticks[2], empty, correct, groups)


def seat_result(hist, overruns=0, overrun_fields=0, rx_bad=0, stall_fields=0, stall_list=(), longest=0, stalls=None,
                runs=0, last_run=None, presses=(), sent_presses=0, hashes=(), gap=0, draw=0, resets=0, ended=0,
                stress=None):
    mean, p99, mx = hist_stats(hist)
    listed = list(stall_list)[:64]
    out = struct.pack(">64H", *hist) + struct.pack(">6HIHHB", mean, p99, mx, overruns, overrun_fields, rx_bad,
                                                   stall_fields, len(stall_list) if stalls is None else stalls,
                                                   longest, len(listed))
    out += b"".join(struct.pack(">IIH", r, f, n) for r, f, n in listed)
    out += struct.pack(">IIB", runs, 0xFFFFFFFF if last_run is None else last_run, len(presses))
    out += struct.pack(">%dI" % len(presses), *presses)
    last = list(hashes)[-8:]
    out += struct.pack(">IHB", sent_presses, min(0xFFFF, len(hashes)), len(last)) + \
        struct.pack(">%dI" % len(last), *last)
    out += struct.pack(">HIBB", gap, draw, resets, ended)
    return out + stress_tail(**stress) if stress else out


def end_result(steps, ok, unacked, written, windows, errors=0, pending=0):
    return struct.pack(">HHHIHHI", steps, ok, unacked, written, windows, errors, pending)


def b5(seq, tx, src=None, rx_seq=0, rx=(0, 0), total=16):
    """A stamped up packet; tx and rx are (field, frt), the field sent as its low 16 bits."""
    head = struct.pack(">HHHBHHH", seq, tx[0] & 0xFFFF, tx[1], 0xFF if src is None else src, rx_seq, rx[0] & 0xFFFF,
                       rx[1])
    return sb.lt_pack(B5, head, max(16, total))


def parse_b7(head):
    idx, seq, f, frt, flags = struct.unpack(">BHHHB", head[:8])
    return dict(idx=idx, seq=seq, tx=(f, frt), flags=flags)


def record(rtype, payload):
    """One SD record (R14: its CRC covers the magic, type, length and payload)."""
    core = b"LR" + bytes([rtype]) + struct.pack(">H", len(payload)) + payload
    return core + struct.pack(">H", sb.crc16(core))
