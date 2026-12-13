#!/usr/bin/env python3
"""A VCDIFF (RFC 3284) decoder, for applying xdelta3 patches on the build side without xdelta3.

  vcdiff.py SOURCE PATCH OUT        decode PATCH against SOURCE into OUT; prints size, CRC32, md5 and time

Decode only. What xdelta3's output uses: windows with a source segment (VCD_SOURCE), ADD, RUN and COPY through the
default code table and address cache (near 4, same 3), and xdelta3's adler32 of each target window (win_indicator
bit 0x04, the 4 bytes after the section lengths). An application header (xdelta3 puts the file names there) is
skipped. Refused with a VcdiffError: a secondary compressor (hdr_indicator VCD_DECOMPRESS or a nonzero
delta_indicator), a custom code table, VCD_TARGET windows, truncated or inconsistent input, an address outside the
window, a checksum that does not match. The source is read through mmap and the output written one window at a time,
so a 489 MB disc track decodes in bounded memory (one target window, at most MAX_WINDOW bytes).
"""

import hashlib
import mmap
import os
import sys
import time
import zlib
from collections import namedtuple

MAGIC = b"\xd6\xc3\xc4\x00"
VCD_DECOMPRESS, VCD_CODETABLE, VCD_APPHEADER = 0x01, 0x02, 0x04        # hdr_indicator
VCD_SOURCE, VCD_TARGET, VCD_ADLER32 = 0x01, 0x02, 0x04                 # win_indicator (0x04: xdelta3's checksum)
NOOP, ADD, RUN, COPY = 0, 1, 2, 3
S_NEAR, S_SAME = 4, 3
MAX_WINDOW = 1 << 26              # a sanity bound on one target window; xdelta3 writes at most 16 MiB

Result = namedtuple("Result", "size crc32 md5 windows")


class VcdiffError(Exception):
    pass


def _default_table():
    """RFC 3284 section 5.6: 256 entries of (inst1, inst2), each (type, size, mode) or None."""
    t = [((RUN, 0, 0), None)]
    t += [((ADD, s, 0), None) for s in [0] + list(range(1, 18))]
    for m in range(9):
        t += [((COPY, s, m), None) for s in [0] + list(range(4, 19))]
    for m in range(6):
        t += [((ADD, a, 0), (COPY, c, m)) for a in range(1, 5) for c in range(4, 7)]
    for m in range(6, 9):
        t += [((ADD, a, 0), (COPY, 4, m)) for a in range(1, 5)]
    t += [((COPY, 4, m), (ADD, 1, 0)) for m in range(9)]
    assert len(t) == 256
    return tuple(t)


DEFAULT_TABLE = _default_table()


class _Reader:
    def __init__(self, buf, start=0, end=None, what="patch"):
        self.buf, self.pos, self.end, self.what = buf, start, len(buf) if end is None else end, what

    def byte(self):
        if self.pos >= self.end:
            raise VcdiffError("truncated %s at byte %d" % (self.what, self.pos))
        b = self.buf[self.pos]
        self.pos += 1
        return b

    def varint(self):
        n = 0
        for _ in range(10):
            b = self.byte()
            n = (n << 7) | (b & 0x7F)
            if not b & 0x80:
                return n
        raise VcdiffError("integer too long in %s at byte %d" % (self.what, self.pos))

    def take(self, n):
        if self.pos + n > self.end:
            raise VcdiffError("truncated %s at byte %d (%d bytes wanted)" % (self.what, self.pos, n))
        b = self.buf[self.pos:self.pos + n]
        self.pos += n
        return b


def iter_windows(source, delta):
    """Yields each target window (a bytearray) of delta decoded against source (bytes or mmap: sliced directly, so no
    view of an mmap outlives the decode and it can be closed after an error)."""
    src = source
    if bytes(delta[:4]) != MAGIC:
        raise VcdiffError("not a VCDIFF (RFC 3284) patch: header %s" % bytes(delta[:4]).hex())
    r = _Reader(memoryview(delta), 4)
    hdr = r.byte()
    if hdr & VCD_DECOMPRESS:
        raise VcdiffError("the patch uses a secondary compressor (id %d); not supported: make it with xdelta3 -S none"
                          % r.byte())
    if hdr & VCD_CODETABLE:
        raise VcdiffError("the patch carries its own code table; only the default code table is supported")
    if hdr & ~(VCD_DECOMPRESS | VCD_CODETABLE | VCD_APPHEADER):
        raise VcdiffError("unknown header indicator bits %02X" % hdr)
    if hdr & VCD_APPHEADER:
        r.take(r.varint())
    n = 0
    while r.pos < r.end:
        n += 1
        yield _window(r, src, n)


def _window(r, src, n):
    win = r.byte()
    if win & VCD_TARGET:
        raise VcdiffError("window %d copies from earlier target data (VCD_TARGET); not supported" % n)
    if win & ~(VCD_SOURCE | VCD_ADLER32):
        raise VcdiffError("window %d: unknown indicator bits %02X" % (n, win))
    slen = spos = 0
    if win & VCD_SOURCE:
        slen, spos = r.varint(), r.varint()
        if spos + slen > len(src):
            raise VcdiffError("window %d: source segment %d+%d is outside the %d-byte source" % (n, spos, slen, len(src)))
    dlen = r.varint()
    body = _Reader(r.buf, r.pos, r.pos + dlen, "window %d" % n)
    if body.end > r.end:
        raise VcdiffError("truncated patch: window %d needs %d bytes, %d left" % (n, dlen, r.end - r.pos))
    r.pos = body.end
    tlen = body.varint()
    if tlen > MAX_WINDOW:
        raise VcdiffError("window %d: target window of %d bytes is past the %d-byte bound" % (n, tlen, MAX_WINDOW))
    if body.byte():
        raise VcdiffError("window %d: sections are compressed (secondary compressor); not supported" % n)
    ldata, linst, laddr = body.varint(), body.varint(), body.varint()
    want = int.from_bytes(bytes(body.take(4)), "big") if win & VCD_ADLER32 else None
    if body.pos + ldata + linst + laddr != body.end:
        raise VcdiffError("window %d: section lengths do not add up to the window's length" % n)
    data = _Reader(r.buf, body.pos, body.pos + ldata, "window %d data" % n)
    inst = _Reader(r.buf, data.end, data.end + linst, "window %d instructions" % n)
    addr = _Reader(r.buf, inst.end, inst.end + laddr, "window %d addresses" % n)

    out = bytearray()
    near, same, slot = [0] * S_NEAR, [0] * (S_SAME * 256), 0
    table = DEFAULT_TABLE
    while inst.pos < inst.end:
        for op in table[inst.byte()]:
            if op is None:
                continue
            kind, size, mode = op
            if kind == NOOP:
                continue
            if size == 0:
                size = inst.varint()
            if len(out) + size > tlen:
                raise VcdiffError("window %d: instructions write past its %d-byte target" % (n, tlen))
            if kind == ADD:
                out += data.take(size)
            elif kind == RUN:
                out += bytes(data.take(1)) * size
            else:
                here = slen + len(out)
                if mode == 0:
                    a = addr.varint()
                elif mode == 1:
                    a = here - addr.varint()
                elif mode < 2 + S_NEAR:
                    a = near[mode - 2] + addr.varint()
                else:
                    a = same[(mode - 2 - S_NEAR) * 256 + addr.byte()]
                near[slot] = a
                slot = (slot + 1) % S_NEAR
                same[a % (S_SAME * 256)] = a
                if not 0 <= a < here:
                    raise VcdiffError("window %d: COPY address %d outside 0..%d" % (n, a, here - 1))
                if a < slen:                       # from the source segment, then on into the target if it crosses
                    k = min(size, slen - a)
                    out += src[spos + a:spos + a + k]
                    size -= k
                    a = slen
                t = a - slen
                while size:                        # from this target window: overlaps repeat the bytes just written
                    k = min(size, len(out) - t)
                    out += out[t:t + k]
                    t += k
                    size -= k
    if len(out) != tlen:
        raise VcdiffError("window %d: decoded %d bytes, its header says %d" % (n, len(out), tlen))
    if data.pos != data.end or addr.pos != addr.end:
        raise VcdiffError("window %d: unused bytes in its data or address section" % n)
    got = zlib.adler32(out) & 0xFFFFFFFF if want is not None else None
    if got != want:
        raise VcdiffError("window %d: adler32 %08X, the patch says %08X" % (n, got, want))
    return out


def decode_file(source, patch, out):
    """Decodes patch (a path) against source (a path) into out (a path), through out.part: on any error nothing is
    left at out. Returns Result."""
    with open(patch, "rb") as f:
        delta = f.read()
    tmp = out + ".part"
    crc, md5, size, n = 0, hashlib.md5(), 0, 0
    try:
        with open(source, "rb") as f:
            src = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) if os.path.getsize(source) else b""
            try:
                with open(tmp, "wb") as o:
                    for w in iter_windows(src, delta):
                        o.write(w)
                        crc = zlib.crc32(w, crc)
                        md5.update(w)
                        size += len(w)
                        n += 1
            finally:
                if isinstance(src, mmap.mmap):
                    src.close()
        os.replace(tmp, out)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return Result(size, crc & 0xFFFFFFFF, md5.hexdigest(), n)


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    t = time.time()
    try:
        r = decode_file(*sys.argv[1:])
    except VcdiffError as e:
        raise SystemExit("vcdiff: %s" % e)
    print("%s: %d bytes, %d windows, CRC32 %08x, md5 %s, %.1f s" % (sys.argv[3], r.size, r.windows, r.crc32, r.md5,
                                                                    time.time() - t))


if __name__ == "__main__":
    main()
