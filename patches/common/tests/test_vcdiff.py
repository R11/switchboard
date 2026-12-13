#!/usr/bin/env python3
"""patches/common/vcdiff.py, the VCDIFF (RFC 3284) decoder the build side applies xdelta3 patches with.

  python3 -m unittest -v test_vcdiff      (from patches/common/tests)

The vectors are built by hand here (a few lines of window assembly; vcdiff.py has no encoder). FPS_T1 = the vanilla
Redump "Fire Prowrestling S - 6Men Scramble (Japan) (2M)" Track 1 also applies kactusken's Real Names (Unlocked)
xdelta to it and checks the published CRC32 99059042 (skipped without it)."""

import hashlib
import os
import sys
import tempfile
import time
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import vcdiff  # noqa: E402

FPS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "fire-pro-s")

RUN, ADD, COPY = 2, 1, 3


def varint(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def window(target, data, inst, addr, source=None, adler=True, indicator=None, delta_indicator=0):
    """One window: source = (length, position) of the source segment, target = the window's decoded bytes."""
    win = 0 if source is None else vcdiff.VCD_SOURCE
    if adler:
        win |= vcdiff.VCD_ADLER32
    if indicator is not None:
        win = indicator
    body = varint(len(target)) + bytes([delta_indicator]) + varint(len(data)) + varint(len(inst)) + varint(len(addr))
    if adler:
        body += (zlib.adler32(target) & 0xFFFFFFFF).to_bytes(4, "big")
    body += data + inst + addr
    head = bytes([win])
    if source is not None:
        head += varint(source[0]) + varint(source[1])
    return head + varint(len(body)) + body


def patch(*windows, hdr=0, extra=b""):
    return b"\xd6\xc3\xc4\x00" + bytes([hdr]) + extra + b"".join(windows)


def apply(src, delta):
    return b"".join(bytes(w) for w in vcdiff.iter_windows(src, delta))


class CodeTable(unittest.TestCase):
    def test_default_table(self):
        t = vcdiff.DEFAULT_TABLE
        self.assertEqual(len(t), 256)
        self.assertEqual(t[0], ((RUN, 0, 0), None))
        self.assertEqual(t[1], ((ADD, 0, 0), None))
        self.assertEqual(t[18], ((ADD, 17, 0), None))
        self.assertEqual(t[19], ((COPY, 0, 0), None))
        self.assertEqual(t[20], ((COPY, 4, 0), None))
        self.assertEqual(t[34], ((COPY, 18, 0), None))
        self.assertEqual(t[35], ((COPY, 0, 1), None))
        self.assertEqual(t[162], ((COPY, 18, 8), None))
        self.assertEqual(t[163], ((ADD, 1, 0), (COPY, 4, 0)))
        self.assertEqual(t[234], ((ADD, 4, 0), (COPY, 6, 5)))
        self.assertEqual(t[235], ((ADD, 1, 0), (COPY, 4, 6)))
        self.assertEqual(t[246], ((ADD, 4, 0), (COPY, 4, 8)))
        self.assertEqual(t[247], ((COPY, 4, 0), (ADD, 1, 0)))
        self.assertEqual(t[255], ((COPY, 4, 8), (ADD, 1, 0)))


class Decode(unittest.TestCase):
    def test_add(self):
        d = patch(window(b"hello", b"hello", bytes([1]) + varint(5), b""))
        self.assertEqual(apply(b"", d), b"hello")

    def test_add_sized_by_the_table(self):
        d = patch(window(b"abc", b"abc", bytes([4]), b""))      # index 4 = ADD 3
        self.assertEqual(apply(b"", d), b"abc")

    def test_run(self):
        d = patch(window(b"Z" * 300, b"Z", bytes([0]) + varint(300), b""))
        self.assertEqual(apply(b"", d), b"Z" * 300)

    def test_copy_from_source(self):
        src = b"0123456789abcdef"
        # segment = src[4:12] ("456789ab"); COPY 5 from segment offset 2 (mode 0, VCD_SELF) = "6789a"
        d = patch(window(b"6789a", b"", bytes([19]) + varint(5), varint(2), source=(8, 4)))
        self.assertEqual(apply(src, d), b"6789a")

    def test_copy_from_target_overlapping(self):
        # ADD "ab", then COPY 9 from target offset 0 (address = segment length + 0): a repeating pattern
        src = b"XYZ"
        tgt = b"ab" + b"ababababa"
        d = patch(window(tgt, b"ab", bytes([3]) + bytes([19]) + varint(9), varint(3 + 0), source=(3, 0)))
        self.assertEqual(apply(src, d), tgt)

    def test_copy_from_target_no_source(self):
        tgt = b"xyz" + b"xyzxyzx"
        d = patch(window(tgt, b"xyz", bytes([4, 19]) + varint(7), varint(0)))
        self.assertEqual(apply(b"", d), tgt)

    def test_here_and_near_modes(self):
        src = b"ABCDEFGHIJKLMNOP"
        # COPY 4 @ 8 (SELF, index 20: COPY 4 mode 0) -> "IJKL"; near[0] = 8
        # COPY 4 @ here - 20 = 0 (HERE, index 36: COPY 4 mode 1) -> "ABCD"; near[1] = 0
        # COPY 4 @ near[0] + 4 = 12 (mode 2, index 52: COPY 4 mode 2) -> "MNOP"
        # COPY 4 @ same[0 * 256 + 12] = 12 (mode 6, one address byte; index 116: COPY 4 mode 6) -> "MNOP"
        tgt = b"IJKLABCDMNOPMNOP"
        inst = bytes([20, 36, 52, 116])
        addr = varint(8) + varint(16 + 4 - 0) + varint(4) + bytes([12])
        d = patch(window(tgt, b"", inst, addr, source=(16, 0)))
        self.assertEqual(apply(src, d), tgt)

    def test_paired_instruction(self):
        # index 163: ADD 1 then COPY 4 mode 0
        src = b"QRSTUVWX"
        d = patch(window(b"!RSTU", b"!", bytes([163]), varint(1), source=(8, 0)))
        self.assertEqual(apply(src, d), b"!RSTU")

    def test_two_windows(self):
        src = b"0123456789"
        w1 = window(b"0123", b"", bytes([20]), varint(0), source=(10, 0))
        w2 = window(b"--6789", b"-", bytes([0]) + varint(2) + bytes([20]), varint(2), source=(6, 4))
        self.assertEqual(apply(src, patch(w1, w2)), b"0123--6789")

    def test_without_checksum(self):
        d = patch(window(b"hi", b"hi", bytes([3]), b"", adler=False))
        self.assertEqual(apply(b"", d), b"hi")

    def test_app_header_is_skipped(self):
        d = patch(window(b"hi", b"hi", bytes([3]), b""), hdr=vcdiff.VCD_APPHEADER, extra=varint(4) + b"name")
        self.assertEqual(apply(b"", d), b"hi")

    def test_decode_file_writes_and_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dpath, out = (os.path.join(tmp, n) for n in ("src", "d", "out"))
            with open(src, "wb") as f:
                f.write(b"0123456789")
            with open(dpath, "wb") as f:
                f.write(patch(window(b"789!", b"!", bytes([20 - 1]) + varint(3) + bytes([2]), varint(7),
                                     source=(10, 0))))
            r = vcdiff.decode_file(src, dpath, out)
            with open(out, "rb") as f:
                self.assertEqual(f.read(), b"789!")
            self.assertEqual(r.size, 4)
            self.assertEqual(r.crc32, zlib.crc32(b"789!") & 0xFFFFFFFF)
            self.assertEqual(r.md5, hashlib.md5(b"789!").hexdigest())
            self.assertEqual(r.windows, 1)


class Refuse(unittest.TestCase):
    def bad(self, delta, src=b"", msg=None):
        with self.assertRaises(vcdiff.VcdiffError) as cm:
            apply(src, delta)
        if msg:
            self.assertIn(msg, str(cm.exception))

    def test_bad_magic(self):
        self.bad(b"\xd6\xc3\xc5\x00\x00", msg="not a VCDIFF")

    def test_secondary_compressor(self):
        self.bad(patch(hdr=vcdiff.VCD_DECOMPRESS, extra=b"\x02"), msg="secondary compressor")

    def test_custom_code_table(self):
        self.bad(patch(hdr=vcdiff.VCD_CODETABLE), msg="code table")

    def test_compressed_sections(self):
        self.bad(patch(window(b"hi", b"hi", bytes([3]), b"", delta_indicator=1)), msg="secondary compressor")

    def test_bad_checksum(self):
        w = bytearray(window(b"hello", b"hello", bytes([1]) + varint(5), b""))
        w[-(2 + 5 + 1)] ^= 1               # the adler32's last byte (before data 5, inst 2, addr 0)
        self.bad(patch(bytes(w)), msg="adler32")

    def test_truncated(self):
        d = patch(window(b"hello", b"hello", bytes([1]) + varint(5), b""))
        for n in (3, 6, len(d) - 1):
            self.bad(d[:n])

    def test_copy_past_here(self):
        d = patch(window(b"abcd", b"", bytes([20]), varint(4), source=(4, 0)))   # address 4 == here
        self.bad(d, src=b"wxyz", msg="address")

    def test_segment_outside_source(self):
        d = patch(window(b"ab", b"", bytes([19]) + varint(2), varint(0), source=(8, 4)))
        self.bad(d, src=b"0123456789", msg="source")

    def test_target_length_mismatch(self):
        w = window(b"hello", b"hello", bytes([1]) + varint(5), b"")
        w = w.replace(bytes([len(w) - 2, 5]), bytes([len(w) - 2, 6]), 1)
        self.bad(patch(w))

    def test_unused_section_bytes(self):
        tgt = b"hi"
        body_ok = window(tgt, b"hi", bytes([3]), b"")
        extra = window(tgt, b"hi!", bytes([3]), b"")      # one data byte never read
        self.assertEqual(apply(b"", patch(body_ok)), tgt)
        self.bad(patch(extra), msg="unused")

    def test_target_window_source(self):
        self.bad(patch(window(b"hi", b"hi", bytes([3]), b"", source=(0, 0), indicator=vcdiff.VCD_TARGET)),
                 msg="VCD_TARGET")

    def test_decode_file_leaves_no_partial_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dpath, out = (os.path.join(tmp, n) for n in ("src", "d", "out"))
            with open(src, "wb") as f:
                f.write(b"0123")
            good = window(b"ok", b"ok", bytes([3]), b"")
            bad = bytearray(window(b"no", b"no", bytes([3]), b""))
            bad[-1 - 1 - 2] ^= 0xFF
            with open(dpath, "wb") as f:
                f.write(patch(good, bytes(bad)))
            with self.assertRaises(vcdiff.VcdiffError):
                vcdiff.decode_file(src, dpath, out)
            self.assertFalse(os.path.exists(out))


XDELTA = os.path.join(FPS, "kactusken-v0.1-real-names-unlocked.xdelta")


@unittest.skipUnless(os.environ.get("FPS_T1") and os.path.isfile(os.environ.get("FPS_T1", "")),
                     "FPS_T1 (vanilla Fire Prowrestling S (Japan) (2M) Track 1) not set")
class FireProS(unittest.TestCase):
    def test_kactusken_real_names_unlocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "en.bin")
            t = time.time()
            r = vcdiff.decode_file(os.environ["FPS_T1"], XDELTA, out)
            print("\n  decoded %d bytes in %d windows, %.1f s" % (r.size, r.windows, time.time() - t))
            self.assertEqual(r.size, 488802048)
            self.assertEqual("%08x" % r.crc32, "99059042")
            self.assertEqual(r.md5, "bc7fe293ff37a072a1a4074ac614c472")


if __name__ == "__main__":
    unittest.main()
