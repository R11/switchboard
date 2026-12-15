#!/usr/bin/env python3
"""mkaether.py: the Aether Card Manager's game feed (#20, the patch feed: aether/games.json and aether/patches/<DISC>.bps).

    python3 mkaether.py make DISC RETAIL.cue BUILT.cue --hardware proven|untested [--not-ready] [--notes TEXT]
                             [--version vN.N --changes TEXT]   (needed when the disc changed; asked on a terminal)
    python3 mkaether.py source DISC RETAIL.cue    the entry's source.product and source.region from the retail IP.BIN
    python3 mkaether.py ready                     every entry's aether_ready and lite from AETHER_READY / AETHER_LITE
    python3 mkaether.py names                     every entry's display_name from DISPLAY_NAMES (metadata only: no version bump)
    python3 mkaether.py check                     every entry against its patch, games.json and sbhelper (also a test)

make: RETAIL.cue is the unmodified Redump dump (split tracks), BUILT.cue the disc mkonline.py made from it. Every track
after Track 01 must be the retail one byte for byte (the Card Manager copies the user's own), and Track 01 must carry
none of Sega's library data the retail disc lacks (mkdisc.py --zero-unread zeroed it). Track 01's BPS against the
Redump Track 01 goes to aether/patches/<DISC>.bps, applied back and compared before it is kept, and the entry to
aether/games.json (replaced if there): disc, title, display_name (DISPLAY_NAMES: "<plain retail title> (Aether)", no player-count tag), match_id, seats, min_players, players_per_saturn (games.json's),
aether_ready (AETHER_READY), lite (AETHER_LITE), aether_compat (helper/sbhelper.py AETHER_COMPAT), source {release (games.json's source
image), product and region (the retail IP.BIN's product number and area codes), tracks: [{track, md5, size}]}, target {track01_md5 (the built disc's), bps, bps_sha256}, hardware (proven | untested), notes, version and changes (mandatory: a new entry is v0.1,
"Initial Release"; a changed disc needs a higher version and what changed).
Deterministic: the same discs make the same files.

check: for each entry, the patch is there with its sha256 and its BPS header says the listed source Track 01 size;
the source Track 01 md5 is games.json's for that disc; the target Track 01 md5 is one games.json lists for it
(track01_md5 or track01_md5_probe); aether_compat is sbhelper's; the match id and seats are
games.json's; aether_ready is true exactly for AETHER_READY and lite for AETHER_LITE; source.product and source.region are there; version and changes are there,
and an entry whose target md5 differs from the committed feed's (git HEAD) has a higher version. So a disc rebuilt without its patch, or a patch for a disc that is no longer published, fails.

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
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mkdisc import unread_sectors  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FEED = os.path.join(HERE, "aether", "games.json")
PATCHES = os.path.join(HERE, "aether", "patches")
SECTOR, USER = 2352, 2048
FORMAT = 1
AREAS = "JTUBKAEL"

# The discs the Card Manager offers. Ready means the user has passed it; SBMEGA waits on a verified dump.
AETHER_READY = frozenset({"SBBOMB", "SBDHL", "SBWH4", "SBGH", "SBKER4", "SBFPS", "SBWC2", "SBTDD3", "SBRSG", "SBTANK", "SBMEGA"})
# Lite: the disc shows its own rooms and reboots itself back to them when no Aether guard is installed
AETHER_LITE = frozenset({"SBBOMB"})
# What a person sees: the plain retail title plus " (Aether)", never a player count or tag. Reviewed by the user.
DISPLAY_NAMES = {
    "SBBOMB": "Saturn Bomberman (Aether)",
    "SBDAY": "Daytona USA Circuit Edition (Aether)",
    "SBDEC": "Decathlete (Aether)",
    "SBDHL": "Die Hard Arcade (Aether)",
    "SBGH": "Guardian Heroes (Aether)",
    "SBKER4": "Keriotosse (Aether)",
    "SBMEGA": "Fighters Megamix (Aether)",
    "SBPB3": "Puzzle Bobble 3 (Aether)",
    "SBPUYO": "Puyo Puyo Sun (Aether)",
    "SBRALJ": "Sega Rally Championship Plus (Aether)",
    "SBTANK": "Death Tank Zwei (Aether)",
    "SBTUSK": "Shadows of the Tusk (Aether)",
    "SBVFR": "Virtua Fighter Remix (Aether)",
    "SBVON": "Virtual-On (Aether)",
    "SBWC2": "WarCraft II (Aether)",
    "SBWH4": "Winter Heat (Aether)",
    "SBWWS": "Sega Worldwide Soccer 98 (Aether)",
    "SBLOBBY": "Switchboard Lobby (Aether)",
    "SBLINK": "Link Test (Aether)",
    "SBRSG": "Radiant Silvergun (Aether)",
    "SBBATS": "Batsugun (Aether)",
    "SBGAREG": "Battle Garegga (Aether)",
    "SBDDP": "DoDonPachi (Aether)",
    "SBFV": "Fighting Vipers (Aether)",
    "SBVF2": "Virtua Fighter 2 (Aether)",
    "SBGFORCE": "Guardian Force (Aether)",
    "SBFPS": "Fire Pro Wrestling S (Aether)",
    "SBTDD3": "Three Dirty Dwarves (Aether)",
    "SBOASIS": "The Legend of Oasis (Aether)",
    "SBCHO": "Cho Aniki (Aether)",
    "SBCOTTON": "Cotton Boomerang (Aether)",
    "SBSFA": "Street Fighter Alpha (Aether)",
}
NAME_RE = re.compile(r"^(?=\S)[^()]*[^()\s] \(Aether\)$")
TAG_RE = re.compile(r"(?<![A-Za-z0-9])\d+\s?P(?![A-Za-z0-9])", re.I)
FIRST_VERSION, FIRST_CHANGES = "v0.1", "Initial Release"     # a new entry's version and changes (both mandatory)
VERSION_RE = re.compile(r"^v(\d+)(?:\.(\d+))?(?:\.(\d+))?$")


def version_key(v):
    m = VERSION_RE.match(v or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def _tty_ask(prompt):
    return input(prompt) if sys.stdin.isatty() else None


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


# --- Track 01 --------------------------------------------------------------------------------------------------------

def _user(t, lba: int) -> bytes:
    return bytes(t[lba * SECTOR + 16:lba * SECTOR + 16 + USER])


def unread_added(source: bytes, target: bytes) -> dict[str, int]:
    """The target's unread sectors that are not zero and not in the source, counted by file."""
    have = {_key(_user(source, k)) for k in range(len(source) // SECTOR)}
    out: dict[str, int] = {}
    for lba, what in sorted(unread_sectors(target).items()):
        u = _user(target, lba)
        if any(u) and _key(u) not in have:
            out[what] = out.get(what, 0) + 1
    return out


def ip_bin(track01) -> tuple[str, str]:
    """(product number, area codes) from a raw Track 01's IP.BIN."""
    ip = _user(track01, 0)
    if ip[:16] != b"SEGA SEGASATURN ":
        raise PatchError("Track 01 does not start with a Saturn IP.BIN")
    product = ip[0x20:0x2A].decode("ascii").strip()
    region = ip[0x40:0x50].decode("ascii").strip()
    if not product or not region or set(region) - set(AREAS):
        raise PatchError("IP.BIN product %r, area codes %r" % (product, region))
    return product, region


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


def name_problem(name):
    """Why `name` is not "<plain retail title> (Aether)", or None."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        return "display_name %r is not '<title> (Aether)'" % (name,)
    if TAG_RE.search(name):
        return "display_name %r carries a player-count tag" % (name,)
    return None


def make(disc, retail, built, hardware, ready=None, notes="", games=None, feed=None, patches=None, compat=None,
         ready_set=AETHER_READY, version=None, changes=None, ask=_tty_ask, display_name=None, lite_set=AETHER_LITE):
    """The entry and patch for one disc; returns the entry. ready None: in ready_set. A new entry is FIRST_VERSION /
    FIRST_CHANGES (unless given); an entry whose target md5 changes needs a higher version and its changes: given, or
    asked (ask(prompt), on a terminal), else PatchError; an unchanged one keeps its own."""
    if hardware not in ("proven", "untested"):
        raise PatchError("hardware is proven or untested")
    games = games if games is not None else sb_games()
    pub = published(games, disc)
    display_name = display_name or DISPLAY_NAMES.get(disc)
    bad = name_problem(display_name)
    if bad:
        raise PatchError("%s: %s (add it to DISPLAY_NAMES)" % (disc, bad))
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
    product, region = ip_bin(source)
    target = built1
    if _user(built1, 16)[1:6] == b"CD001":
        extra = unread_added(source, built1)
        if extra:
            raise PatchError("the built Track 01 carries library data the retail disc lacks (%s): build it with "
                             "mkonline.py, whose mkdisc.py --zero-unread zeroes it" % ", ".join(
                                 "%s %d sectors" % kv for kv in sorted(extra.items())))
    patch = encode(source, target)
    if apply(source, patch) != target:
        raise PatchError("the patch does not make the built Track 01")
    pdir = patches or PATCHES
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, disc + ".bps"), "wb") as f:
        f.write(patch)
    entry = {"disc": disc, "title": pub["disc_title"], "display_name": display_name, "match_id": pub["match_id"], "seats": pub["seats"],
             "min_players": pub["min_players"], "players_per_saturn": pub["players_per_saturn"],
             "aether_ready": disc in ready_set if ready is None else bool(ready), "lite": disc in lite_set, "aether_compat": compat if compat is not None else aether_compat(),
             "source": {"release": release(pub), "product": product, "region": region, "tracks": tracks},
             "target": {"track01_md5": md5(target), "bps": "patches/%s.bps" % disc, "bps_sha256": sha256(patch)},
             "hardware": hardware}
    doc = load_feed(feed)
    old = next((e for e in doc["games"] if e["disc"] == disc), None)
    if old is None:
        version, changes = version or FIRST_VERSION, changes or FIRST_CHANGES
    elif old["target"]["track01_md5"] == entry["target"]["track01_md5"]:
        version, changes = version or old.get("version", FIRST_VERSION), changes or old.get("changes", FIRST_CHANGES)
    else:
        was = old.get("version", FIRST_VERSION)
        while version_key(version) is None or version_key(version) <= version_key(was):
            if version is not None and ask is None:
                raise PatchError("%s: version %r is not higher than %s" % (disc, version, was))
            got = ask("%s changed: its new version (higher than %s): " % (disc, was)) if ask else None
            if got is None:
                raise PatchError("%s's disc changed: give --version (higher than %s) and --changes" % (disc, was))
            version = got.strip()
        while not changes:
            got = ask("%s %s: what changed? " % (disc, version)) if ask else None
            if got is None:
                raise PatchError("%s's disc changed: give --changes" % disc)
            changes = got.strip()
    entry["version"], entry["changes"] = version, changes
    if notes:
        entry["notes"] = notes
    doc["games"] = [e for e in doc["games"] if e["disc"] != disc] + [entry]
    save_feed(doc, feed)
    return entry


def set_source(disc, retail, feed=None):
    """source.product and source.region of disc's entry from the retail Track 01 the entry was made from."""
    doc = load_feed(feed)
    e = next((e for e in doc["games"] if e["disc"] == disc), None)
    if e is None:
        raise PatchError("%s is not in the feed" % disc)
    t1 = read(cue_tracks(retail)[0][1])
    if md5(t1) != e["source"]["tracks"][0]["md5"]:
        raise PatchError("%s: %s's Track 01 is not the entry's source" % (disc, retail))
    product, region = ip_bin(t1)
    src = e["source"]
    e["source"] = {"release": src["release"], "product": product, "region": region, "tracks": src["tracks"]}
    save_feed(doc, feed)
    return e


def set_names(feed=None, names=None):
    """Every entry's display_name from DISPLAY_NAMES (metadata only: patches and versions are untouched)."""
    names = names if names is not None else DISPLAY_NAMES
    doc = load_feed(feed)
    out = []
    for i, e in enumerate(doc["games"]):
        if e["disc"] not in names:
            raise PatchError("%s has no DISPLAY_NAMES entry" % e["disc"])
        new = {}
        for k, v in e.items():
            if k != "display_name":
                new[k] = v
            if k == "title":
                new["display_name"] = names[e["disc"]]
        doc["games"][i] = new
        out.append(e["disc"])
    save_feed(doc, feed)
    return out


def set_ready(feed=None, ready_set=AETHER_READY, lite_set=AETHER_LITE):
    doc = load_feed(feed)
    for e in doc["games"]:
        e["aether_ready"] = e["disc"] in ready_set
        e["lite"] = e["disc"] in lite_set
    save_feed(doc, feed)
    return sorted(e["disc"] for e in doc["games"] if e["aether_ready"])


def _committed(feed=None):
    """The feed as last committed (git HEAD), or None outside a repository."""
    path = os.path.abspath(feed or FEED)
    try:
        rel = os.path.relpath(path, os.path.dirname(os.path.abspath(__file__))).replace(os.sep, "/")
        out = subprocess.run(["git", "show", "HEAD:" + rel], cwd=os.path.dirname(os.path.abspath(__file__)),
                             capture_output=True, timeout=30)
        return json.loads(out.stdout) if out.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def check(feed=None, patches=None, games=None, compat=None, ready_set=AETHER_READY, before="git", lite_set=AETHER_LITE):
    """[problems]; empty when the feed agrees with its patches, games.json, sbhelper and AETHER_READY, every entry has a
    version (vN[.N[.N]]) and its changes, and an entry whose target md5 differs from `before` (default: the feed as
    committed) has a higher version."""
    doc = load_feed(feed)
    if before == "git":
        before = _committed(feed) if feed is None else None
    was = {e.get("disc"): e for e in (before or {}).get("games", [])}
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
        bad = name_problem(e.get("display_name"))
        if bad:
            out.append("%s: %s" % (d, bad))
        elif DISPLAY_NAMES.get(d, e["display_name"]) != e["display_name"]:
            out.append("%s: display_name %r is not DISPLAY_NAMES' %r" % (d, e["display_name"], DISPLAY_NAMES[d]))
        if version_key(e.get("version")) is None:
            out.append("%s: version %r (vN, vN.N or vN.N.N)" % (d, e.get("version")))
        if not e.get("changes"):
            out.append("%s: no changes" % d)
        p0 = was.get(d)
        if p0 and p0["target"]["track01_md5"] != e["target"]["track01_md5"] and                 (version_key(e.get("version")) or ()) <= (version_key(p0.get("version", FIRST_VERSION)) or ()):
            out.append("%s: the disc changed without a version bump (still %s)" % (d, e.get("version")))
        if e.get("hardware") not in ("proven", "untested"):
            out.append("%s: hardware %r" % (d, e.get("hardware")))
        if e.get("aether_ready") is not (d in ready_set):
            out.append("%s: aether_ready %r, but it is %sin AETHER_READY" % (d, e.get("aether_ready"),
                                                                        "" if d in ready_set else "not "))
        if e.get("lite") is not (d in lite_set):
            out.append("%s: lite %r, but it is %sin AETHER_LITE" % (d, e.get("lite"), "" if d in lite_set else "not "))
        r = e["source"].get("region")
        if not e["source"].get("product") or not r or set(r) - set(AREAS):
            out.append("%s: source product %r, region %r" % (d, e["source"].get("product"), r))
        t1 = e["source"]["tracks"][0]
        if t1["track"] != 1 or t1["md5"] != pub["source"]["track01_md5"]:
            out.append("%s: source Track 01 %s is not games.json's %s" % (d, t1["md5"], pub["source"]["track01_md5"]))
        ok = {pub.get(k) for k in ("track01_md5", "track01_md5_probe")} - {None}
        if e["target"]["track01_md5"] not in ok:
            out.append("%s: target Track 01 %s is no disc games.json publishes (a stale patch: run make again)" % (
                d, e["target"]["track01_md5"]))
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
    m.add_argument("--not-ready", action="store_true", help="not offered even if in AETHER_READY")
    m.add_argument("--notes", default="")
    m.add_argument("--version", help="the new version when the disc changed (higher than the entry's)")
    m.add_argument("--changes", help="what changed, when the disc changed")
    s = sub.add_parser("source")
    s.add_argument("disc")
    s.add_argument("retail")
    sub.add_parser("ready")
    sub.add_parser("names")
    sub.add_parser("check")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "make":
            e = make(a.disc, a.retail, a.built, a.hardware, False if a.not_ready else None, a.notes,
                     version=a.version, changes=a.changes)
            print("%s: %s -> %s, %s" % (e["disc"], e["source"]["tracks"][0]["md5"], e["target"]["track01_md5"],
                                       e["target"]["bps"]))
            return 0
        if a.cmd == "source":
            e = set_source(a.disc, a.retail)
            print("%s: %s %s" % (e["disc"], e["source"]["product"], e["source"]["region"]))
            return 0
        if a.cmd == "ready":
            print("ready: %s" % " ".join(set_ready()))
            return 0
        if a.cmd == "names":
            print("names: %s" % " ".join(set_names()))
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
