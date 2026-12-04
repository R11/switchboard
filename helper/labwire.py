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
          "blob missing or bad CRC", "call lost", "helper silent", "SD error", "no Satiator", "manifest absent")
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


def fifo_params(reads, second_at, most, start_bps, step_bps, steps, fields_per_step, irq=1):
    """irq (FIFO, DECODE, XOR): 1 the VBlank-IN interrupt counts fields, 0 the polled count only for this step."""
    return struct.pack(">BHBHHBHB", reads, second_at, most, start_bps, step_bps, steps, fields_per_step, irq)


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
                padw=2):
    return struct.pack(">BBBBBHIHBIH", wire, seats, seat, padw, reads, second_at, fields, silence, blob, crc, period)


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
        d.update(status=st, bytes=nb, commands=cmds, fields=fields, slowest=(sf, st_), overruns=ovr)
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
        whole["result"] = decode_result(whole["probe"], whole["body"])
        return whole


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
        return dict(setup=setup, commands=cmds, connect=connect, atd_fields=atd, fallback=bool(fell))
    if probe == P_FIFO:
        out, o = [], 1
        for _ in range(b[0]):
            taken, lost, ovr, ovf, most = struct.unpack_from(">IIHHB", b, o)
            hist = list(struct.unpack_from(">49H", b, o + 13))
            out.append(dict(taken=taken, lost=lost, overruns=ovr, overrun_fields=ovf, most=most, hist=hist))
            o += 13 + 98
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
        return dict(hist=hist, mean100=mean, p99=p99, max=mx, overruns=ovr, overrun_fields=ovf, rx_bad=rx_bad,
                    stall_fields=stall_fields, stalls=stalls, longest=longest,
                    stall_list=[dict(run=r, field=f, fields=n) for r, f, n in st], runs=runs,
                    last_run=None if last == 0xFFFFFFFF else last, presses=presses, sent_presses=sent, hashes=nh,
                    last_hashes=hashes, gap=gap, draw=draw, resets=resets, ended_by="silence" if ended else "count")
    if probe == P_END:
        steps, ok, unacked, written, windows, errors, pending = struct.unpack_from(">HHHIHHI", b)
        return dict(steps=steps, ok=ok, unacked=unacked, sd_written=written, windows=windows, sd_errors=errors,
                    pending=pending)
    return dict(raw=bytes(b))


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
