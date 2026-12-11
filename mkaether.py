#!/usr/bin/env python3
"""mkaether.py: the Aether Card Manager's game feed (#20, the patch feed: aether/games.json and aether/patches/<DISC>.bps).

    python3 mkaether.py make DISC RETAIL.cue BUILT.cue --hardware proven|untested [--not-ready] [--notes TEXT]
    python3 mkaether.py check                     every entry against its patch, games.json and sbhelper (also a test)

make: RETAIL.cue is the unmodified Redump dump (split tracks), BUILT.cue the disc mkonline.py made from it. Every track
after Track 01 must be the retail one byte for byte (the Card Manager copies the user's own); Track 01's BPS (against
the Redump Track 01; Sega's XBAND OS files, XBAND/XBAND.DAT, DRAMDB.BIN, THEME and the old XBAND OS past
XBAND.BIN's end, zeroed first so no patch carries them: target is that disc, built_track01_md5 mkonline.py's) goes to aether/patches/<DISC>.bps, applied back and compared before it is kept, and the entry to
aether/games.json (replaced if there): disc, title, match_id, seats, min_players, players_per_saturn (games.json's),
aether_ready, aether_compat (helper/sbhelper.py AETHER_COMPAT), source {release (games.json's source image), tracks:
[{track, md5, size}]}, target {track01_md5, built_track01_md5, bps, bps_sha256}, hardware (proven | untested; proven
carries hardware_md5, the disc that ran, and check refuses it unless that is the target), notes. Deterministic: the same discs make the same files.

check: for each entry, the patch is there with its sha256 and its BPS header says the listed source and target
Track 01 sizes; the source Track 01 md5 is games.json's for that disc; the target Track 01 md5 is one games.json lists
for it (track01_md5, track01_md5_aether or track01_md5_probe); aether_compat is sbhelper's; the match id and seats are
games.json's. So a disc rebuilt without its patch, or a patch for a disc that is no longer published, fails.

The BPS reader is the Aether Card Manager's (Bps.cs); the writer is its tools/omsat/mkpatches.py plus a match of moved
source bytes (_literal), so the patches stay standard BPS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
FEED = os.path.join(HERE, "aether", "games.json")
PATCHES = os.path.join(HERE, "aether", "patches")
SECTOR, USER = 2352, 2048
FORMAT = 1
INTERFACE = ("XBAND/XBAND.DAT", "XBAND/DRAMDB.BIN")                                     # XBAND OS screens, sounds, text
INTERFACE_DIRS = ("XBAND/THEME",)


class PatchError(Exception):
    pass


# --- BPS -------------------------------------------------------------------------------------------------------------

def crc32(b) -> int:
    return zlib.crc32(b) & 0xFFFFFFFF


def _num(x: int) -> bytes:
    out = bytearray()
    while True:
        b = x & 0x7F
        x >>= 7
        if x == 0:
            out.append(0x80 | b)
            return bytes(out)
        out.append(b)
        x -= 1


def _read_num(p, at: int, end: int) -> tuple[int, int]:
    data, shift = 0, 1
    while True:
        if at >= end:
            raise PatchError("the patch ends inside a number")
        x = p[at]
        at += 1
        data += (x & 0x7F) * shift
        if x & 0x80:
            return data, at
        if shift > 1 << 49:
            raise PatchError("a number in the patch is too large")
        shift <<= 7
        data += shift


class _Ops:
    """Actions in target order, merged where they continue each other: ('S', source offset, n), ('T', target offset,
    n) and ('L', bytes)."""

    def __init__(self):
        self.ops: list = []
        self.o = 0

    def source(self, s: int, n: int):
        if n <= 0:
            return
        last = self.ops[-1] if self.ops else None
        if last and last[0] == "S" and last[1] + last[2] == s:
            self.ops[-1] = ("S", last[1], last[2] + n)
        else:
            self.ops.append(("S", s, n))
        self.o += n

    def literal(self, b: bytes):
        if not b:
            return
        last = self.ops[-1] if self.ops else None
        if last and last[0] == "L":
            last[1].extend(b)
        else:
            self.ops.append(("L", bytearray(b)))
        self.o += len(b)

    def zeros(self, n: int, target_before_zero: bool):
        """n zero bytes: a TargetCopy of the byte before when it is zero, else one literal zero first."""
        if n <= 0:
            return
        if not target_before_zero:
            self.literal(b"\x00")
            n -= 1
            if n == 0:
                return
        d = self.o - 1
        last = self.ops[-1] if self.ops else None
        if last and last[0] == "T" and last[1] + last[2] == d:
            self.ops[-1] = ("T", last[1], last[2] + n)
        else:
            self.ops.append(("T", d, n))
        self.o += n


BLOCK = 64


def _bkey(b) -> bytes:
    return hashlib.blake2b(b, digest_size=8).digest()


def _blocks(source) -> dict:
    """The source's user data in 64-byte blocks at 64-byte offsets, by content (uniform blocks left out)."""
    out: dict = {}
    for k in range(len(source) // SECTOR):
        for at in range(k * SECTOR + 16, k * SECTOR + 16 + USER, BLOCK):
            b = source[at:at + BLOCK]
            if b.count(b[0]) != BLOCK:
                out.setdefault(_bkey(b), at)
    return out


def _literal(ops: _Ops, t, a: int, b: int, s, blocks):
    """t[a:b] from the patch, except runs the source holds anywhere (a 64-byte block of it, extended), which are
    copied: so a file the source has, moved or embedded, is not carried as data."""
    i = lit = a
    while blocks is not None and i + BLOCK <= b:
        so = blocks.get(_bkey(t[i:i + BLOCK]))
        if so is None or s[so:so + BLOCK] != t[i:i + BLOCK]:
            i += 1
            continue
        x, y = i, so
        while x > lit and y > 0 and t[x - 1] == s[y - 1]:
            x, y = x - 1, y - 1
        e, z = i + BLOCK, so + BLOCK
        while e < b and z < len(s) and t[e] == s[z]:
            e, z = e + 1, z + 1
        ops.literal(bytes(t[lit:x]))
        ops.source(y, e - x)
        i = lit = e
    ops.literal(bytes(t[lit:b]))


def _diff_into(ops: _Ops, t, t0: int, n: int, s, s0: int | None, tprev_zero: bool, blocks=None):
    """t[t0:t0+n] against s[s0:s0+n] (None: nothing to compare): equal runs of 8 bytes or more are copied, zero runs of
    16 or more repeated, the rest read from the patch."""
    i = 0
    lit_from = 0
    while i < n:
        if s0 is not None and t[t0 + i] == s[s0 + i]:
            j = i
            while j < n and t[t0 + j] == s[s0 + j]:
                j += 1
            if j - i >= 8:
                _literal(ops, t, t0 + lit_from, t0 + i, s, blocks)
                ops.source(s0 + i, j - i)
                i = lit_from = j
                continue
            i = j
            continue
        if t[t0 + i] == 0:
            j = i
            while j < n and t[t0 + j] == 0:
                j += 1
            if j - i >= 16:
                _literal(ops, t, t0 + lit_from, t0 + i, s, blocks)
                before = t[t0 + i - 1] == 0 if t0 + i > 0 else False
                ops.zeros(j - i, before)
                i = lit_from = j
                continue
            i = j
            continue
        i += 1
    _literal(ops, t, t0 + lit_from, t0 + n, s, blocks)


def _key(user) -> bytes:
    return hashlib.blake2b(user, digest_size=12).digest()


def encode(source: bytes, target: bytes, metadata: bytes = b"") -> bytes:
    index: dict[bytes, int] = {}
    for k in range(len(source) // SECTOR):
        index.setdefault(_key(source[k * SECTOR + 16:k * SECTOR + 16 + USER]), k)
    blocks = _blocks(source)
    ops = _Ops()
    zero = bytes(SECTOR)
    o = 0
    while o < len(target):
        n = min(SECTOR, len(target) - o)
        same = o + n <= len(source)
        if same and target[o:o + n] == source[o:o + n]:
            ops.source(o, n)
        elif n == SECTOR and target[o:o + n] == zero:
            ops.zeros(n, o > 0 and target[o - 1] == 0)
        else:
            ref = o if same else None
            if n == SECTOR:
                k = index.get(_key(target[o + 16:o + 16 + USER]))
                if k is not None and source[k * SECTOR + 16:k * SECTOR + 16 + USER] == target[o + 16:o + 16 + USER]:
                    ref = k * SECTOR
            _diff_into(ops, target, o, n, source, ref, o > 0 and target[o - 1] == 0, blocks)
        o += n
    assert ops.o == len(target)

    out = bytearray(b"BPS1")
    out += _num(len(source)) + _num(len(target)) + _num(len(metadata)) + metadata
    o = src_rel = dst_rel = 0
    for op in ops.ops:
        if op[0] == "S":
            _, s, n = op
            if s == o:
                out += _num(((n - 1) << 2) | 0)
            else:
                d = s - src_rel
                out += _num(((n - 1) << 2) | 2) + _num((abs(d) << 1) | (d < 0))
                src_rel = s + n
        elif op[0] == "L":
            n = len(op[1])
            out += _num(((n - 1) << 2) | 1) + op[1]
        else:
            _, s, n = op
            d = s - dst_rel
            out += _num(((n - 1) << 2) | 3) + _num((abs(d) << 1) | (d < 0))
            dst_rel = s + n
        o += op[2] if op[0] != "L" else len(op[1])
    out += struct.pack("<II", crc32(source), crc32(target))
    out += struct.pack("<I", crc32(out))
    return bytes(out)


def header(patch: bytes) -> dict:
    """Bps.Header: sizes, metadata and CRCs; refuses a patch whose own CRC does not match."""
    if len(patch) < 4 + 3 + 12 or patch[:4] != b"BPS1":
        raise PatchError("not a BPS patch")
    pc = struct.unpack_from("<I", patch, len(patch) - 4)[0]
    if crc32(patch[:-4]) != pc:
        raise PatchError("the patch's CRC32 is not %08X" % pc)
    end, at = len(patch) - 12, 4
    src, at = _read_num(patch, at, end)
    dst, at = _read_num(patch, at, end)
    meta, at = _read_num(patch, at, end)
    if meta > end - at:
        raise PatchError("the patch's metadata runs past its end")
    sc, tc = struct.unpack_from("<II", patch, len(patch) - 12)
    return {"source_size": src, "target_size": dst, "metadata": patch[at:at + meta], "source_crc": sc,
            "target_crc": tc, "patch_crc": pc, "actions_at": at + meta}


def apply(source: bytes, patch: bytes) -> bytes:
    """Bps.Apply, check for check."""
    h = header(patch)
    if len(source) != h["source_size"]:
        raise PatchError("the source is %d B, the patch is for %d B" % (len(source), h["source_size"]))
    if crc32(source) != h["source_crc"]:
        raise PatchError("the source's CRC32 is %08X, the patch is for %08X" % (crc32(source), h["source_crc"]))
    end, at = len(patch) - 12, h["actions_at"]
    target = bytearray(h["target_size"])
    o = src_rel = dst_rel = 0
    while at < end:
        n, at = _read_num(patch, at, end)
        ln = (n >> 2) + 1
        if ln > len(target) - o:
            raise PatchError("an action writes past the target's end")
        cmd = n & 3
        if cmd == 0:
            if o + ln > len(source):
                raise PatchError("a SourceRead reads past the source's end")
            target[o:o + ln] = source[o:o + ln]
        elif cmd == 1:
            if ln > end - at:
                raise PatchError("a TargetRead runs past the patch's end")
            target[o:o + ln] = patch[at:at + ln]
            at += ln
        elif cmd == 2:
            d, at = _read_num(patch, at, end)
            src_rel += -(d >> 1) if d & 1 else d >> 1
            if src_rel < 0 or src_rel + ln > len(source):
                raise PatchError("a SourceCopy reads outside the source")
            target[o:o + ln] = source[src_rel:src_rel + ln]
            src_rel += ln
        else:
            d, at = _read_num(patch, at, end)
            dst_rel += -(d >> 1) if d & 1 else d >> 1
            if dst_rel < 0 or dst_rel >= o:
                raise PatchError("a TargetCopy reads outside what is written")
            if dst_rel + ln <= o:
                target[o:o + ln] = target[dst_rel:dst_rel + ln]
            else:                                   # overlapping: Bps.cs copies a byte at a time, which repeats
                p = o - dst_rel                     # the last p bytes
                target[o:o + ln] = (bytes(target[dst_rel:o]) * (ln // p + 1))[:ln]
            dst_rel += ln
        o += ln
    if o != len(target):
        raise PatchError("the patch writes %d B of a %d B target" % (o, len(target)))
    if crc32(target) != h["target_crc"]:
        raise PatchError("the result's CRC32 is %08X, the patch makes %08X" % (crc32(target), h["target_crc"]))
    return bytes(target)


# --- Mode 1 sectors (EDC/ECC: ECM's tables, the CD-ROM standard's polynomials) ---------------------------------------

_ECC_F = [0] * 256
_ECC_B = [0] * 256
_EDC = [0] * 256
for _i in range(256):
    _j = ((_i << 1) ^ (0x11D if _i & 0x80 else 0)) & 0xFF
    _ECC_F[_i] = _j
    _ECC_B[_i ^ _j] = _i
    _e = _i
    for _ in range(8):
        _e = (_e >> 1) ^ (0xD8018001 if _e & 1 else 0)
    _EDC[_i] = _e




def _edc(data) -> int:
    e = 0
    for b in data:
        e = (e >> 8) ^ _EDC[(e ^ b) & 0xFF]
    return e


def _ecc(sec, major_count, minor_count, major_mult, minor_inc, dst):
    size = major_count * minor_count
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        for _ in range(minor_count):
            t = sec[12 + index]
            index += minor_inc
            if index >= size:
                index -= size
            a ^= t
            b ^= t
            a = _ECC_F[a]
        a = _ECC_B[_ECC_F[a] ^ b]
        sec[dst + major] = a
        sec[dst + major + major_count] = a ^ b


def mode1_sector(lba: int, user: bytes) -> bytes:
    def bcd(v):
        return ((v // 10) << 4) | (v % 10)
    sec = bytearray(SECTOR)
    sec[0:12] = b"\x00" + b"\xff" * 10 + b"\x00"
    f = lba + 150
    sec[12:16] = bytes([bcd(f // 4500), bcd((f // 75) % 60), bcd(f % 75), 1])
    sec[16:16 + USER] = user
    sec[2064:2068] = struct.pack("<I", _edc(sec[0:2064]))
    _ecc(sec, 86, 24, 2, 86, 0x81C)
    _ecc(sec, 52, 43, 86, 88, 0x8C8)
    return bytes(sec)


# --- ISO 9660 --------------------------------------------------------------------------------------------------------

def _user(t, lba: int) -> bytes:
    return bytes(t[lba * SECTOR + 16:lba * SECTOR + 16 + USER])


def _extent(t, lba: int, size: int) -> bytes:
    return b"".join(_user(t, lba + k) for k in range(-(-size // USER)))[:size]


def iso_extents(t) -> tuple[dict[str, tuple[int, int]], set[int]]:
    """Every file's (lba, size) by path ('XBAND/XBAND.BIN'), and every sector the volume uses: the system area,
    the volume descriptors, the path tables, the directories and the files."""
    pvd = _user(t, 16)
    if pvd[1:6] != b"CD001":
        raise PatchError("Track 01 is not ISO 9660")
    used = set(range(16))
    lba = 16
    while lba < len(t) // SECTOR:
        used.add(lba)
        if _user(t, lba)[0] == 255:
            break
        lba += 1
    pt_size = struct.unpack_from("<I", pvd, 132)[0]
    for at, fmt in ((140, "<I"), (144, "<I"), (148, ">I"), (152, ">I")):
        p = struct.unpack_from(fmt, pvd, at)[0]
        if p:
            used.update(range(p, p + -(-pt_size // USER)))
    files: dict[str, tuple[int, int]] = {}

    def walk(lba, size, path, depth):
        if depth > 16:
            return
        used.update(range(lba, lba + -(-size // USER)))
        raw = _extent(t, lba, size)
        i = 0
        while i < len(raw):
            n = raw[i]
            if n == 0:
                i = (i // USER + 1) * USER
                continue
            e = raw[i:i + n]
            i += n
            name = e[33:33 + e[32]]
            if name in (b"\x00", b"\x01") or n < 34:
                continue
            name = name.decode("latin-1").split(";")[0].upper()
            el, es = struct.unpack_from("<I", e, 2)[0], struct.unpack_from("<I", e, 10)[0]
            if e[25] & 2:
                walk(el, es, path + name + "/", depth + 1)
            else:
                files[path + name] = (el, es)
                used.update(range(el, el + -(-es // USER)))

    walk(struct.unpack_from("<I", pvd, 158)[0], struct.unpack_from("<I", pvd, 166)[0], "", 0)
    return files, used


def interface_sectors(t) -> dict[int, str]:
    """The sectors of XBAND OS's interface files, and every sector the volume does not use, by what they are."""
    files, used = iso_extents(t)
    out: dict[int, str] = {}
    other: set[int] = set()                 # a sector another file also names is that file's (mkbomb.py puts the
    for path, (lba, size) in files.items():  # library and hook in XBAND/THEME00/XBANDSET.BMP's extent)
        mine = range(lba, lba + -(-size // USER))
        if path in INTERFACE or any(path.startswith(d) for d in INTERFACE_DIRS):
            for k in mine:
                out[k] = path
        else:
            other.update(mine)
    for k in other:
        out.pop(k, None)
    # The old XBAND OS left past XBAND/XBAND.BIN's new end (mkdisc.py writes the front end over its start and
    # shortens the record): the unused sectors right after it.
    if "XBAND/XBAND.BIN" in files:
        lba, size = files["XBAND/XBAND.BIN"]
        k = lba + -(-size // USER)
        while k < len(t) // SECTOR and k not in used:
            out.setdefault(k, "(no file)")
            k += 1
    return out


def interface_added(source: bytes, target: bytes) -> dict[str, int]:
    """Interface sectors of the target that are not zero and whose user data the source does not have: by file."""
    have = {_key(source[k * SECTOR + 16:k * SECTOR + 16 + USER]) for k in range(len(source) // SECTOR)}
    zero = bytes(USER)
    out: dict[str, int] = {}
    for lba, what in sorted(interface_sectors(target).items()):
        u = _user(target, lba)
        if u != zero and _key(u) not in have:
            out[what] = out.get(what, 0) + 1
    return out


def scrub(source: bytes, target: bytes) -> tuple[bytes, dict[str, int]]:
    """The target with every added interface sector's user data zeroed (fresh EDC/ECC)."""
    have = {_key(source[k * SECTOR + 16:k * SECTOR + 16 + USER]) for k in range(len(source) // SECTOR)}
    zero = bytes(USER)
    t = bytearray(target)
    done: dict[str, int] = {}
    for lba, what in sorted(interface_sectors(target).items()):
        u = _user(target, lba)
        if u != zero and _key(u) not in have:
            t[lba * SECTOR:(lba + 1) * SECTOR] = mode1_sector(lba, zero)
            done[what] = done.get(what, 0) + 1
    return bytes(t), done


# --- cues and DATs ---------------------------------------------------------------------------------------------------

_FILE = re.compile(r'^\s*FILE\s+"([^"]+)"', re.I)
_TRACK = re.compile(r"^\s*TRACK\s+(\d+)\s+(\S+)", re.I)
_INDEX = re.compile(r"^\s*INDEX\s+(\d+)\s+(\d+):(\d+):(\d+)", re.I)




# --- the feed --------------------------------------------------------------------------------------------------------

def md5(b):
    return hashlib.md5(b).hexdigest()


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def cue_tracks(cue):
    """[(track number, path)] of a split-track cue (one FILE a track, as Redump and mkonline.py write them)."""
    out, cur, d = [], None, os.path.dirname(os.path.abspath(cue))
    with open(cue, encoding="latin-1") as f:
        for line in f:
            m = re.match(r'\s*FILE\s+"([^"]+)"\s+BINARY', line, re.I)
            if m:
                cur = os.path.join(d, m.group(1))
                continue
            m = re.match(r"\s*TRACK\s+(\d+)\s+", line, re.I)
            if m:
                if cur is None:
                    raise PatchError("%s: TRACK %s with no FILE of its own (not split)" % (cue, m.group(1)))
                out.append((int(m.group(1)), cur))
                cur = None
    if not out or out[0][0] != 1:
        raise PatchError("%s: no Track 01" % cue)
    return out


def read(p):
    with open(p, "rb") as f:
        return f.read()


def sb_games(path=None):
    with open(path or os.path.join(HERE, "games.json"), encoding="utf-8") as f:
        return json.load(f)


def aether_compat(path=None):
    with open(path or os.path.join(HERE, "helper", "sbhelper.py"), encoding="utf-8") as f:
        m = re.search(r"(?m)^AETHER_COMPAT = (\d+)\b", f.read())
    if not m:
        raise PatchError("sbhelper.py has no AETHER_COMPAT")
    return int(m.group(1))


def load_feed(path=None):
    p = path or FEED
    if not os.path.isfile(p):
        return {"format": FORMAT, "games": []}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_feed(doc, path=None):
    doc["games"].sort(key=lambda e: e["disc"])
    data = json.dumps(doc, indent=1, sort_keys=False) + "\n"
    with open(path or FEED, "w", encoding="utf-8", newline="\n") as f:
        f.write(data)


def published(games, disc):
    for e in games["discs"]:
        if e["disc"] == disc:
            return e
    raise PatchError("%s is not in games.json" % disc)


def release(pub):
    """The retail disc the user brings: games.json's source image without its ", Redump" / ", retail" tag."""
    return re.sub(r",\s*(Redump|retail)\s*$", "", pub.get("source", {}).get("image") or pub["name"])


def make(disc, retail, built, hardware, ready=True, notes="", games=None, feed=None, patches=None, compat=None):
    """The entry and patch for one disc; returns the entry."""
    if hardware not in ("proven", "untested"):
        raise PatchError("hardware is proven or untested")
    games = games if games is not None else sb_games()
    pub = published(games, disc)
    rt, bt = cue_tracks(retail), cue_tracks(built)
    if [n for n, _ in rt] != [n for n, _ in bt]:
        raise PatchError("the built disc's tracks are not the retail disc's")
    tracks = []
    for (n, rp), (_, bp) in zip(rt, bt):
        r = read(rp)
        if n > 1 and read(bp) != r:
            raise PatchError("Track %02d differs from the retail disc's: the Card Manager copies the user's" % n)
        tracks.append({"track": n, "md5": md5(r), "size": len(r)})
    source, built1 = read(rt[0][1]), read(bt[0][1])
    target = built1
    if _user(built1, 16)[1:6] == b"CD001":     # Sega's XBAND OS files are never carried by a patch: zeroed
        target, _ = scrub(source, built1)
    patch = encode(source, target)
    if apply(source, patch) != target:
        raise PatchError("the patch does not make the built Track 01")
    pdir = patches or PATCHES
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, disc + ".bps"), "wb") as f:
        f.write(patch)
    entry = {"disc": disc, "title": pub["disc_title"], "match_id": pub["match_id"], "seats": pub["seats"],
             "min_players": pub["min_players"], "players_per_saturn": pub["players_per_saturn"],
             "aether_ready": bool(ready), "aether_compat": compat if compat is not None else aether_compat(),
             "source": {"release": release(pub), "tracks": tracks},
             "target": {"track01_md5": md5(target), "built_track01_md5": md5(built1), "bps": "patches/%s.bps" % disc,
                        "bps_sha256": sha256(patch)},
             "hardware": hardware}
    if hardware == "proven":
        entry["hardware_md5"] = md5(built1)     # the disc that ran: check refuses it unless it is the target
    if notes:
        entry["notes"] = notes
    doc = load_feed(feed)
    doc["games"] = [e for e in doc["games"] if e["disc"] != disc] + [entry]
    save_feed(doc, feed)
    return entry


def check(feed=None, patches=None, games=None, compat=None):
    """[problems]; empty when the feed agrees with its patches, games.json and sbhelper."""
    doc = load_feed(feed)
    games = games if games is not None else sb_games()
    compat = compat if compat is not None else aether_compat()
    pdir = patches or PATCHES
    out = []
    if doc.get("format") != FORMAT:
        out.append("format is not %d" % FORMAT)
    for e in doc["games"]:
        d = e.get("disc", "?")
        try:
            pub = published(games, d)
        except PatchError as x:
            out.append(str(x))
            continue
        for k in ("match_id", "seats", "min_players", "players_per_saturn"):
            if e.get(k) != pub.get(k):
                out.append("%s: %s %r is not games.json's %r" % (d, k, e.get(k), pub.get(k)))
        if e.get("aether_compat") != compat:
            out.append("%s: aether_compat %r is not sbhelper's %d" % (d, e.get("aether_compat"), compat))
        if e.get("hardware") not in ("proven", "untested"):
            out.append("%s: hardware %r" % (d, e.get("hardware")))
        elif e["hardware"] == "proven" and e.get("hardware_md5") != e["target"]["track01_md5"]:
            out.append("%s: proven on %s, but the patch makes %s: prove that disc, or say untested" % (
                d, e.get("hardware_md5"), e["target"]["track01_md5"]))
        t1 = e["source"]["tracks"][0]
        if t1["track"] != 1 or t1["md5"] != pub["source"]["track01_md5"]:
            out.append("%s: source Track 01 %s is not games.json's %s" % (d, t1["md5"], pub["source"]["track01_md5"]))
        ok = {pub.get(k) for k in ("track01_md5", "track01_md5_aether", "track01_md5_probe")} - {None}
        built = e["target"].get("built_track01_md5", e["target"]["track01_md5"])
        if built not in ok:
            out.append("%s: built Track 01 %s is no disc games.json publishes (a stale patch: run make again)" % (
                d, built))
        p = os.path.join(pdir, os.path.basename(e["target"]["bps"]))
        if e["target"]["bps"] != "patches/%s.bps" % d or not os.path.isfile(p):
            out.append("%s: no patch at %s" % (d, e["target"]["bps"]))
            continue
        b = read(p)
        if sha256(b) != e["target"]["bps_sha256"]:
            out.append("%s: %s's sha256 is not the entry's" % (d, e["target"]["bps"]))
            continue
        try:
            h = header(b)
        except PatchError as x:
            out.append("%s: %s" % (d, x))
            continue
        if h["source_size"] != t1["size"]:
            out.append("%s: the patch is for a %d B source, Track 01 is %d B" % (d, h["source_size"], t1["size"]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    m = sub.add_parser("make")
    m.add_argument("disc")
    m.add_argument("retail")
    m.add_argument("built")
    m.add_argument("--hardware", required=True, choices=("proven", "untested"))
    m.add_argument("--not-ready", action="store_true", help="listed, but the Card Manager does not offer it")
    m.add_argument("--notes", default="")
    sub.add_parser("check")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "make":
            e = make(a.disc, a.retail, a.built, a.hardware, not a.not_ready, a.notes)
            print("%s: %s -> %s, %s" % (e["disc"], e["source"]["tracks"][0]["md5"], e["target"]["track01_md5"],
                                       e["target"]["bps"]))
            return 0
        if a.cmd == "check":
            bad = check()
            for b in bad:
                print(b)
            print("aether feed: %s" % ("OK" if not bad else "%d problems" % len(bad)))
            return 1 if bad else 0
    except PatchError as x:
        print("mkaether: %s" % x, file=sys.stderr)
        return 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
