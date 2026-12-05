"""Shared by the census scripts: images, flirt_scan names, PC-relative pool literals and GBR-relative accesses.

Decoding is by instruction pattern only, at every 2-byte offset, so data words that happen to decode as an
instruction are reported too. Read each hit before trusting it.

Aether's (BSD-3-Clause, Aether's notice in docs/licences.md).
"""
import struct


class Image(object):
    def __init__(self, path, base, data):
        self.path, self.base, self.data = path, base, data

    def w16(self, a):
        o = a - self.base
        return struct.unpack('>H', self.data[o:o + 2])[0] if 0 <= o <= len(self.data) - 2 else None


def parse_image_arg(s):
    """FILE@BASE (BASE in hex) -> Image."""
    if '@' not in s:
        raise ValueError('image must be FILE@BASE, e.g. 0BOOT.DAT@06010000: %r' % s)
    path, base = s.rsplit('@', 1)
    with open(path, 'rb') as f:
        return Image(path, int(base, 16), f.read())


def bare(name):
    return name.lstrip('_')


def read_names(paths, syms=()):
    """{bare name: set(addresses)} from flirt_scan TSVs plus NAME=HEX pairs. Several sigs naming one function at
    one address (sgl20a, sgl300 and sgl302j often do) count once."""
    out = {}
    for p in paths:
        with open(p) as f:
            for line in f:
                cols = line.rstrip('\r\n').split('\t')
                if len(cols) >= 3 and cols[0]:
                    out.setdefault(bare(cols[2]), set()).add(int(cols[0], 16))
    for s in syms:
        n, a = s.split('=', 1)
        out.setdefault(bare(n), set()).add(int(a, 16))
    return out


def aliases(a):
    """An address and its cache-through mirror (0x2xxxxxxx), both of which code uses."""
    a &= 0x0FFFFFFF
    return {a, a | 0x20000000}


def pool_loads(img):
    """[(pc, pool address, value, Rn)] for every mov.l @(disp,PC),Rn whose literal lies inside the image."""
    out, d, b = [], img.data, img.base
    for o in range(0, len(d) - 1, 2):
        op = (d[o] << 8) | d[o + 1]
        if op >> 12 == 0xD:
            la = ((b + o + 4) & ~3) + (op & 0xFF) * 4
            lo = la - b
            if lo + 4 <= len(d):
                out.append((b + o, la, struct.unpack('>I', d[lo:lo + 4])[0], (op >> 8) & 15))
    return out


def words_equal(img, values):
    """{word address: value} for every aligned 32-bit word in the image whose value is in values."""
    out, d = {}, img.data
    start = (-img.base) & 3
    for o in range(start, len(d) - 3, 4):
        v = struct.unpack('>I', d[o:o + 4])[0]
        if v in values:
            out[img.base + o] = v
    return out


def loaders_by_pool(img):
    """{pool address: [(pc, register)]}."""
    out = {}
    for pc, la, _, rn in pool_loads(img):
        out.setdefault(la, []).append((pc, rn))
    return out


def gbr_ops(img, off, want='W'):
    """[(pc, 'W'|'R', size)] for mov.b/w/l with @(disp,GBR) reaching GBR+off (decode only)."""
    out, d = [], img.data
    for o in range(0, len(d) - 1, 2):
        op = (d[o] << 8) | d[o + 1]
        if op >> 12 != 0xC:
            continue
        k = (op >> 8) & 15
        if k in (0, 1, 2, 4, 5, 6):
            sz = 1 << (k & 3)
            rw = 'W' if k < 4 else 'R'
            if (op & 0xFF) * sz == off and rw in want:
                out.append((img.base + o, rw, sz))
    return out


def arg_guess(img, pc, reg=4, back=12, ahead=8):
    """A constant loaded into r<reg> by mov.l @(disp,PC) near a call through the register loaded at pc: the last
    such load from `back` instructions before pc up to the first jsr/bsr/jmp/rts after it. A guess, not data flow:
    returns (value, load pc) or None."""
    end, slot = pc, None
    for i in range(1, ahead + 1):
        op = img.w16(pc + 2 * i)
        if op is None:
            break
        end = pc + 2 * i
        if (op & 0xF0FF) in (0x400B, 0x402B) or op >> 12 == 0xB or op == 0x000B:
            slot = img.w16(end + 2)
            break
    if slot is not None and (slot >> 8) & 15 == reg and slot >> 12 in (0x6, 0xD, 0xE):
        return None  # set in the delay slot: read it by hand
    best = None
    a = pc - 2 * back
    while a < end:
        op = img.w16(a)
        if op is not None and op >> 12 == 0xD and (op >> 8) & 15 == reg:
            la = ((a + 4) & ~3) + (op & 0xFF) * 4
            o = la - img.base
            if 0 <= o <= len(img.data) - 4:
                best = (struct.unpack('>I', img.data[o:o + 4])[0], a)
        elif op is not None and best and (op >> 8) & 15 == reg and op >> 12 in (0x6, 0xE):
            best = None  # r<reg> overwritten by mov Rm,Rn / mov #imm after the literal load
        a += 2
    return best
