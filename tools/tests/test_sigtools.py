"""Tests for tools/: a tiny .sig written here, and synthetic SH-2 images. No real .sig pack or game needed.

    cd tools/tests && python3 -m unittest test_sigtools

Aether's (BSD-3-Clause, Aether's notice in docs/licences.md).
"""
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
import flirt_parse as fp  # noqa: E402
import flirt_scan  # noqa: E402
import poll_census  # noqa: E402
import sh2pool as sp  # noqa: E402
import vbl_census  # noqa: E402

# One tree node (8 bytes, byte 3 variant), two modules under it:
#   A: CRC over the next 4 bytes, names _slIntFunction (+0) and _slIntAlias (+6)
#   B: CRC over the next 2 bytes, a tail byte 0x9C (>= 0x80) 3 bytes after them, names _GFS_NwExecOne
PATTERN = [0x2F, 0x86, 0xD1, None, 0x41, 0x0B, 0x00, 0x09]
BODY_A = bytes([0x11, 0x22, 0x33, 0x44])
BODY_B = bytes([0x55, 0x66])
TAIL_B = (3, 0x9C)


def mb(n):
    """read_max_2_bytes encoding."""
    assert n < 0x8000
    return bytes([n]) if n < 0x80 else bytes([0x80 | n >> 8, n & 0xFF])


def name_rec(off, name, flags):
    return mb(off) + name.encode('ascii') + bytes([flags])


def make_sig(version=6, compressed=False):
    tree = bytes([1])                                        # root: one child
    mask = 0
    for i, p in enumerate(PATTERN):
        if p is None:
            mask |= 1 << (len(PATTERN) - 1 - i)
    tree += bytes([len(PATTERN)]) + mb(mask) + bytes(p for p in PATTERN if p is not None)
    tree += bytes([0])                                       # no children: modules follow
    # module A: crc group 1; two names; then more modules (0x10)
    tree += bytes([len(BODY_A)]) + struct.pack('>H', fp.crc16(BODY_A))
    tree += mb(0x40) + name_rec(0, '_slIntFunction', 0x01) + name_rec(6, '_slIntAlias', 0x10)
    # module B: crc group 2; one name, tail bytes (0x02), last module
    tree += bytes([len(BODY_B)]) + struct.pack('>H', fp.crc16(BODY_B))
    tree += mb(0x30) + name_rec(0, '_GFS_NwExecOne', 0x02) + mb(TAIL_B[0]) + bytes([TAIL_B[1]])
    lib = b'test lib'
    hdr = b'IDASGN' + bytes([version, 18]) + struct.pack('<IHHHHH', 4, 0x20, 0x0100,
                                                          0x10 if compressed else 0, 3, 0)
    hdr += bytes(12) + bytes([len(lib)]) + struct.pack('<H', 0) + struct.pack('<I', 3) + lib
    return hdr + (zlib.compress(tree) if compressed else tree)


def fn_bytes(variant, body, tail=None):
    b = bytes(variant if p is None else p for p in PATTERN) + body
    if tail:
        b += bytes(tail[0]) + bytes([tail[1]])
    return b


def put(buf, off, b):
    buf[off:off + len(b)] = b


BASE = 0x06004000
A_OFF, B_OFF, MISS_OFF = 0x100, 0x200, 0x300


def lib_image():
    buf = bytearray(0x400)
    put(buf, A_OFF, fn_bytes(0x10, BODY_A))
    put(buf, B_OFF, fn_bytes(0xEE, BODY_B, TAIL_B))
    put(buf, MISS_OFF, fn_bytes(0x10, bytes([0x11, 0x22, 0x33, 0x45])))   # pattern matches, CRC does not
    put(buf, MISS_OFF + 0x40, fn_bytes(0x10, BODY_B, (3, 0x9D)))          # CRC matches B, tail byte does not
    decoy = bytearray(fn_bytes(0x10, BODY_A))                             # CRC matches A, a fixed pattern byte does not
    fixed = next(i for i, p in enumerate(PATTERN) if p is not None)
    decoy[fixed] ^= 0xFF
    put(buf, MISS_OFF + 0x80, bytes(decoy))
    return bytes(buf)


class Crc(unittest.TestCase):
    def test_x25_check_value(self):
        # CRC-16/X-25 of "123456789" is 0x906E; FLIRT stores it byte-swapped
        self.assertEqual(fp.crc16(b'123456789'), 0x6E90)
        self.assertEqual(fp.crc16slow(b'123456789'), 0x6E90)


class Parse(unittest.TestCase):
    def check(self, sig):
        self.assertEqual(sig.header.library_name, b'test lib')
        node = sig.root.children[0]
        self.assertEqual(node.length, 8)
        self.assertEqual(node.variant_mask, [p is None for p in PATTERN])
        a, b = node.modules
        self.assertEqual([(f.name, f.offset) for f in a.public_functions],
                         [('_slIntFunction', 0), ('_slIntAlias', 6)])
        self.assertEqual((b.crc_length, b.tail_bytes[0].offset, b.tail_bytes[0].value), (2, 3, 0x9C))

    def test_plain(self):
        self.check(fp.parse_flirt_file(io.BytesIO(make_sig())))

    def test_compressed(self):
        self.check(fp.parse_flirt_file(io.BytesIO(make_sig(version=7, compressed=True))))

    def test_rejects_other_files(self):
        with self.assertRaises(fp.FlirtException):
            fp.parse_flirt_file(io.BytesIO(b'NOTSIG' + bytes(40)))


class Scan(unittest.TestCase):
    def test_hits_names_offsets_and_misses(self):
        sig = fp.parse_flirt_file(io.BytesIO(make_sig()))
        rows = flirt_scan.scan_image(lib_image(), BASE, [('t', sig)])
        self.assertEqual(rows, [
            (BASE + A_OFF, 't', '_slIntFunction', 0x40),
            (BASE + A_OFF + 6, 't', '_slIntAlias', 0x40),
            (BASE + B_OFF, 't', '_GFS_NwExecOne', 0x30),
        ])

    def test_cli_reads_the_env_folder(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'tiny.sig'), 'wb') as f:
                f.write(make_sig())
            img = os.path.join(d, 'exe.bin')
            with open(img, 'wb') as f:
                f.write(lib_image())
            env = dict(os.environ, SATURN_FLIRT_SIGS=d)
            out = subprocess.run([sys.executable, os.path.join(TOOLS, 'flirt_scan.py'), img, '%08X' % BASE],
                                 env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn('tiny hits 3', out.stderr)
            self.assertEqual(out.stdout.splitlines()[0], '%08X\ttiny\t_slIntFunction\t64' % (BASE + A_OFF))
            env.pop('SATURN_FLIRT_SIGS')
            out = subprocess.run([sys.executable, os.path.join(TOOLS, 'flirt_scan.py'), img, '%08X' % BASE],
                                 env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn('SATURN_FLIRT_SIGS', out.stderr)


# --- SH-2 code for the census tests ---------------------------------------------------------------------------
REG_FN, POLL_FN, CB = 0x06012570, 0x06037AFC, 0x06022478


def movl_pc(pc, rn, pool):
    """mov.l @(disp,PC),Rn at pc loading the word at pool."""
    disp = (pool - ((pc + 4) & ~3)) // 4
    assert 0 <= disp < 256 and pool & 3 == 0
    return 0xD000 | rn << 8 | disp


class Builder(object):
    def __init__(self, base, size=0x200):
        self.base, self.buf = base, bytearray(size)

    def w16(self, a, v):
        struct.pack_into('>H', self.buf, a - self.base, v)

    def w32(self, a, v):
        struct.pack_into('>I', self.buf, a - self.base, v)

    def image(self, path):
        return sp.Image(path, self.base, bytes(self.buf))


def exe_image():
    b = Builder(0x06010000)
    # slIntFunction(CB): mov.l fn,r1 / mov.l cb,r4 / jsr @r1 / nop ; pools at +0x40
    b.w16(0x06010000, movl_pc(0x06010000, 1, 0x06010040))
    b.w16(0x06010002, movl_pc(0x06010002, 4, 0x06010044))
    b.w16(0x06010004, 0x410B)
    b.w16(0x06010006, 0x0009)
    b.w32(0x06010040, REG_FN)
    b.w32(0x06010044, CB)
    # SYS_SETUINT through the BIOS pointer, cache-through alias
    b.w16(0x06010010, movl_pc(0x06010010, 2, 0x06010048))
    b.w32(0x06010048, 0x26000300)
    # direct store to the slot, and the slot's absolute address in a pool
    b.w16(0x06010020, 0xC205)                       # mov.l r0,@(0x14,gbr)
    b.w16(0x06010022, 0xC514)                       # mov.w @(0x28,gbr),r0: a read, not listed
    b.w16(0x06010024, movl_pc(0x06010024, 3, 0x0601004C))
    b.w32(0x0601004C, 0x060FFC14)
    # an ExecOne poll in the exe, and one pool word nobody loads
    b.w16(0x06010030, movl_pc(0x06010030, 0, 0x06010050))
    b.w32(0x06010050, POLL_FN)
    b.w32(0x06010100, POLL_FN)
    return b.image('exe')


def ovl_image():
    b = Builder(0x06060000)
    b.w16(0x06060000, movl_pc(0x06060000, 5, 0x06060010))
    b.w16(0x06060002, movl_pc(0x06060002, 5, 0x06060010))
    b.w32(0x06060010, POLL_FN | 0x20000000)
    # a registration whose r4 is set in the delay slot: no guess
    b.w16(0x06060020, movl_pc(0x06060020, 1, 0x06060040))
    b.w16(0x06060022, 0x410B)
    b.w16(0x06060024, 0xE401)                       # mov #1,r4 in the slot
    b.w32(0x06060040, REG_FN)
    return b.image('ovl')


NAMES_TSV = '%08X\tsgl300\t_slIntFunction\t16\n%08X\tsgl302j\t_slIntFunction\t16\n%08X\tsbl60\t_GFS_NwExecOne\t6916\n' % (
    REG_FN, REG_FN, POLL_FN)


class Census(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tsv = os.path.join(self.tmp.name, 'exe.tsv')
        with open(self.tsv, 'w') as f:
            f.write(NAMES_TSV)

    def tearDown(self):
        self.tmp.cleanup()

    def test_names_dedupe_and_bare(self):
        n = sp.read_names([self.tsv], ['INT_SetScuFunc=06040000'])
        self.assertEqual(n['slIntFunction'], {REG_FN})
        self.assertEqual(n['INT_SetScuFunc'], {0x06040000})

    def test_poll_census(self):
        tgt, missing = poll_census.targets(sp.read_names([self.tsv]), poll_census.POLLS)
        self.assertEqual(missing, ['GFS_NwGetStat', 'GFS_NwIsComplete', 'GFS_NwExecServer'])
        rows = poll_census.census([exe_image(), ovl_image()], tgt)
        self.assertEqual(rows, [
            ('exe', 0x06010050, POLL_FN, 'GFS_NwExecOne', [0x06010030]),
            ('exe', 0x06010100, POLL_FN, 'GFS_NwExecOne', []),
            ('ovl', 0x06060010, POLL_FN | 0x20000000, 'GFS_NwExecOne', [0x06060000, 0x06060002]),
        ])

    def test_vbl_census(self):
        rows = vbl_census.census([exe_image(), ovl_image()], sp.read_names([self.tsv]))
        self.assertEqual(rows, [
            ('call', 'exe', 0x06010040, 'slIntFunction r4=%08X?' % CB, [0x06010000]),
            ('bios', 'exe', 0x06010048, 'SYS_SETUINT', [0x06010010]),
            ('gbr', 'exe', 0x06010020, 'mov.l r0,@(0x14,gbr)', []),
            ('slot', 'exe', 0x0601004C, '060FFC14', [0x06010024]),
            ('call', 'ovl', 0x06060040, 'slIntFunction r4=?', [0x06060020]),
        ])

    def test_vbl_census_other_slot(self):
        rows = vbl_census.census([exe_image()], {}, gbr=0x060FFC00, slot=0x28)
        self.assertEqual([r[0] for r in rows], ['bios'])   # 0xC514 is a read of GBR+0x28; no stores, no pool

    def test_cli(self):
        exe = os.path.join(self.tmp.name, 'exe.bin')
        with open(exe, 'wb') as f:
            f.write(exe_image().data)
        out = subprocess.run([sys.executable, os.path.join(TOOLS, 'vbl_census.py'), '--names', self.tsv,
                              exe + '@06010000'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('# call 1, bios 1, gbr 1, slot 1 in 1 images', out.stdout)
        self.assertIn('not named in the TSVs: INT_SetScuFunc', out.stderr)
        out = subprocess.run([sys.executable, os.path.join(TOOLS, 'poll_census.py'), '--names', self.tsv,
                              exe + '@06010000'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('no PC-relative load', out.stdout)
        self.assertIn('# 2 pool words, 1 with loaders, in 1 images', out.stdout)


if __name__ == '__main__':
    unittest.main()
