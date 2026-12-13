#!/usr/bin/env python3
"""Build a copy of an XBAND disc with the switchboard in place of XBAND/XBAND.BIN.

  mkdisc.py SRC.cue OUTDIR [--dial '#123#' --wait '#023#'] [--direct '#127*0*0*1#' ...]
            [--name SATURN-IO] [--game-id HEX] [--image build/switchboard.bin]

Reads XBMAP.BIN and the game's GAMEINFO.BIN from the source image, appends the
payload (record inputs, library, game IP, FLD_KNL) to the switchboard, writes it
over XBAND.BIN's extent in a new Track 01 with fresh EDC/ECC, and points a new
cue at the untouched tracks (hard links where possible). Never writes to SRC.
"""

import argparse
import hashlib
import os
import re
import shutil
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))           # mkcue.py, a copy of saturn-io examples/netlink-dialtest/mkcue.py
from mkcue import mode1_sector  # noqa: E402

SECTOR = 2352
USER = 2048
PAYLOAD_FMT = ">4sIIHBB32s24s24s96s12sIII"


class Track:
    def __init__(self, path):
        self.path = path
        self.data = bytearray(Path(path).read_bytes())

    def user(self, lba):
        o = lba * SECTOR + 16
        return bytes(self.data[o:o + USER])

    def extent(self, lba, size):
        out = bytearray()
        n = lba
        while len(out) < size:
            out += self.user(n)
            n += 1
        return bytes(out[:size])

    def write_user(self, lba, user):
        assert len(user) == USER
        self.data[lba * SECTOR:(lba + 1) * SECTOR] = mode1_sector(lba, user)


def records(track, lba, size):
    """Directory records in on-disc order: (index, name, lba, size, is_dir, sector, offset)."""
    raw = track.extent(lba, size)
    i = idx = 0
    while i < len(raw):
        n = raw[i]
        if n == 0:
            i = (i // USER + 1) * USER
            continue
        e = raw[i:i + n]
        name = e[33:33 + e[32]]
        name = {b"\x00": ".", b"\x01": ".."}.get(name, name.decode("ascii", "replace").split(";")[0])
        yield (idx, name, struct.unpack("<I", e[2:6])[0], struct.unpack("<I", e[10:14])[0],
               bool(e[25] & 2), lba + i // USER, i % USER)
        idx += 1
        i += n


def find(track, dlba, dsize, name):
    for r in records(track, dlba, dsize):
        if r[1].upper() == name.upper():
            return r
    raise SystemExit("not found on disc: %s" % name)


# Library data only Sega's own front end reads; the switchboard replaces it, so a disc built from retail need not carry it.
UNREAD = ("XBAND/XBAND.DAT", "XBAND/DRAMDB.BIN")
UNREAD_DIRS = ("XBAND/THEME",)


def _user(t, lba):
    return bytes(t[lba * SECTOR + 16:lba * SECTOR + 16 + USER])


def iso_extents(t):
    """({path: (lba, size)} of every file, {every sector the volume uses}) of a Track 01's bytes."""
    pvd = _user(t, 16)
    if pvd[1:6] != b"CD001":
        raise SystemExit("Track 01 is not ISO 9660")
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
    files = {}

    def walk(lba, size, path, depth):
        if depth > 16:
            return
        used.update(range(lba, lba + -(-size // USER)))
        raw = b"".join(_user(t, lba + k) for k in range(-(-size // USER)))[:size]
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


def unread_sectors(t):
    """{lba: what} of the sectors nothing on a switchboard disc reads: UNREAD's files and the old XBAND.BIN contents
    left past its record, never a sector another file also names (mkbomb.py moves H2HLIBUS.BIN into a THEME file)."""
    files, used = iso_extents(t)
    out, other = {}, set()
    for path, (lba, size) in files.items():
        mine = range(lba, lba + -(-size // USER))
        if path in UNREAD or any(path.startswith(d) for d in UNREAD_DIRS):
            out.update((k, path) for k in mine)
        else:
            other.update(mine)
    for k in other:
        out.pop(k, None)
    if "XBAND/XBAND.BIN" in files:
        lba, size = files["XBAND/XBAND.BIN"]
        k = lba + -(-size // USER)
        while k < len(t) // SECTOR and k not in used:
            out.setdefault(k, "(past XBAND.BIN)")
            k += 1
    return out


def cstr(b):
    return b.split(b"\x00", 1)[0].decode("ascii")


def parse_cue(cue):
    files = re.findall(r'FILE\s+"([^"]+)"', Path(cue).read_text())
    if not files:
        raise SystemExit("no FILE lines in %s" % cue)
    return files


def link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def cue_sheet(cue):
    """(lines before the first FILE, files): each file {name, tracks}, each track {no, mode, size, idx, other}."""
    head, files = [], []
    for line in Path(cue).read_text(errors="replace").splitlines():
        w = line.strip()
        if not w:
            continue
        m = re.match(r'FILE\s+"([^"]+)"', w) or re.match(r"FILE\s+(\S+)", w)
        if m:
            files.append(dict(name=m.group(1), tracks=[]))
            continue
        if not files:
            head.append(w)
            continue
        m = re.match(r"TRACK\s+(\d+)\s+(\S+)", w)
        if m:
            mode = m.group(2).upper()
            files[-1]["tracks"].append(dict(no=int(m.group(1)), mode=mode, idx=[], other=[],
                                            size=2048 if mode in ("MODE1/2048", "MODE2/2048") else SECTOR))
            continue
        if not files[-1]["tracks"]:
            raise SystemExit("%s: %r before the file's first TRACK" % (cue, w))
        m = re.match(r"INDEX\s+(\d+)\s+(\d+):(\d+):(\d+)", w)
        if m:
            mm, ss, ff = (int(x) for x in m.groups()[1:])
            files[-1]["tracks"][-1]["idx"].append((int(m.group(1)), (mm * 60 + ss) * 75 + ff))
        else:
            files[-1]["tracks"][-1]["other"].append(w)
    if not files or not files[0]["tracks"]:
        raise SystemExit("no FILE/TRACK lines in %s" % cue)
    return head, files


def _cuts(cue, f):
    """[(track, first byte, end byte)] of each track in file f, cut the way Redump's per-track files cut a disc."""
    size = (Path(cue).parent / f["name"]).stat().st_size
    out = []
    for k, t in enumerate(f["tracks"]):
        if not t["idx"]:
            raise SystemExit("%s: track %d has no INDEX" % (cue, t["no"]))
        start = t["idx"][0][1] * t["size"]
        end = f["tracks"][k + 1]["idx"][0][1] * t["size"] if k + 1 < len(f["tracks"]) and f["tracks"][k + 1]["idx"] \
            else size
        if not 0 <= start < end <= size:
            raise SystemExit("%s: track %d's INDEX lines do not fit %s" % (cue, t["no"], f["name"]))
        out.append((t, start, end))
    if out[0][1]:
        raise SystemExit("%s: %s has %d bytes before track %d's first INDEX" % (cue, f["name"], out[0][1],
                                                                                 out[0][0]["no"]))
    return out


def track01(cue):
    """(path, first byte, length) of Track 01's bytes, the same as Redump's (Track 01).bin."""
    _, files = cue_sheet(cue)
    t, start, end = _cuts(cue, files[0])[0]
    return Path(cue).parent / files[0]["name"], start, end - start


def track01_md5(cue):
    path, start, n = track01(cue)
    h = hashlib.md5()
    with open(str(path), "rb") as f:
        f.seek(start)
        while n:
            b = f.read(min(n, 1 << 20))
            if not b:
                raise SystemExit("%s: ends inside Track 01" % path)
            h.update(b)
            n -= len(b)
    return h.hexdigest()


def needs_split(cue):
    """True for a cue with a FILE holding more than one track (one .bin for the whole disc)."""
    return any(len(f["tracks"]) > 1 for f in cue_sheet(cue)[1])


def split_cue(cue, outdir):
    """Write cue's disc to outdir as Redump lays it out (one .bin per track); returns the new cue."""
    head, files = cue_sheet(cue)
    parts = [p for f in files for p in ((f, t, a, b) for t, a, b in _cuts(cue, f))]
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(cue).stem
    width = 2 if len(parts) >= 10 else 1
    lines = list(head)
    for f, t, a, b in parts:
        name = "%s (Track %0*d).bin" % (stem, width, t["no"])
        src, dst = Path(cue).parent / f["name"], out / name
        if a == 0 and b == src.stat().st_size:
            link_or_copy(src, dst)
        else:
            with open(str(src), "rb") as i, open(str(dst), "wb") as o:
                i.seek(a)
                n = b - a
                while n:
                    chunk = i.read(min(n, 1 << 20))
                    if not chunk:
                        raise SystemExit("%s: ends inside track %d" % (src, t["no"]))
                    o.write(chunk)
                    n -= len(chunk)
        base = a // t["size"]
        lines += ['FILE "%s" BINARY' % name, "  TRACK %02d %s" % (t["no"], t["mode"])]
        lines += ["    " + o for o in t["other"]]
        lines += ["    INDEX %02d %02d:%02d:%02d" % (i, (s - base) // 4500, (s - base) // 75 % 60, (s - base) % 75)
                  for i, s in t["idx"]]
    new = out / Path(cue).name
    with open(str(new), "w", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")
    return new


def payload_extra(blob, end):
    """Bytes of a payload past PAYLOAD_FMT (which ends at end): FDP3 the mailbox, FDP4 then save_tail, FDP5 with its
    default; None if it runs past the blob (helper/sbhelper.py's payload_extra is the same)."""
    magic = blob[end - struct.calcsize(PAYLOAD_FMT):][:4]
    if magic == b"FDP5":
        if end + 24 > len(blob):
            return None
        return 24 + -(-struct.unpack(">H", blob[end + 22:end + 24])[0] // 4) * 4
    return {b"FDP2": 0, b"FDP3": 4, b"FDP4": 24}.get(magic)

def bup_dir(name, comment, data, language=0, date=0):
    """An SBL BupDir (name 12, comment 11, language, date, datasize, blocksize, pad) for data, as bupraw.c reads one."""
    return (name.encode("ascii")[:11].ljust(12, b"\0") + comment.encode("ascii")[:10].ljust(11, b"\0") +
            struct.pack(">BIIHH", language, date, len(data), 0, 0))


def save_tail(spec, default=None):
    """The payload's save block after the mailbox: NAME 12, ADDR u32, MAX u16, the default's length u16, then the
    default (a BupDir and data, FDP5) padded to 4."""
    name, addr, smax = spec.split(":")
    name, addr, smax = name.encode("ascii"), int(addr, 16), int(smax, 16)
    if not 0 < len(name) <= 11:
        raise SystemExit("save name must be 1-11 characters: %r" % name)
    default = default or b""
    if default:
        if not 36 <= len(default) <= 36 + smax:
            raise SystemExit("the save's default is %d bytes: a 36-byte BupDir and at most %d data bytes" % (len(default), smax))
        if default[:12] != name.ljust(12, b"\0"):
            raise SystemExit("the save's default is named %r, not %r" % (default[:11].rstrip(b"\0"), name))
        if struct.unpack(">I", default[28:32])[0] != len(default) - 36:
            raise SystemExit("the save's default BupDir gives a data size other than its own")
    return name.ljust(12, b"\0") + struct.pack(">IHH", addr, smax, len(default)) + default + b"\0" * (-len(default) % 4)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--dial", help="matchmaking dial number (default: XBAND.BIN's #1nn#)")
    ap.add_argument("--wait", help="matchmaking wait number (default: #0nn# for that route)")
    ap.add_argument("--direct", action="append", default=[], help="extra dial numbers (C, X, Y, Z)")
    ap.add_argument("--name", default="SATURN-IO")
    ap.add_argument("--title", help="the title players see and the helper matches on (at most 24 characters; default: "
                    "GAMEINFO's)")
    ap.add_argument("--game-id", help="hex ID that SIOF and AT*NLG= carry (default: CRC32 of the game's files)")
    ap.add_argument("--image", default=str(HERE / "build" / "switchboard.bin"))
    ap.add_argument("--mailbox", help="hex address where a lockstep launch leaves START's seed for the game's hook "
                                      "(default 06005FFC; the session seed goes in the word before it)")
    ap.add_argument("--zero-unread", action="store_true", help="zero the sectors nothing reads (unread_sectors): for a "
                                                                  "disc laid out from retail with lib/'s files")
    ap.add_argument("--save", help="NAME:ADDR:MAX (hex): a lockstep session shares the host's backup RAM save NAME; "
                                   "the switchboard leaves it at ADDR for the game's hook, at most MAX data bytes "
                                   "(needs --mailbox)")
    ap.add_argument("--save-default", help="FILE: a BupDir (36 bytes) and data the host shares when it has no save "
                                           "NAME (bup_dir() makes one; needs --save)")
    a = ap.parse_args()
    if len(a.direct) > 4:
        raise SystemExit("at most four --direct numbers")

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])

    pvd = t1.user(16)
    assert pvd[1:6] == b"CD001", "track 1 is not ISO9660"
    root_lba, root_size = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]

    xbmap = t1.extent(*find(t1, root_lba, root_size, "XBMAP.BIN")[2:4])
    game_dir, info_dir, info_file = (cstr(xbmap[4 + 16 * k:20 + 16 * k]) for k in range(3))
    track_no = xbmap[52]

    info_rec = find(t1, root_lba, root_size, info_dir)
    gameinfo = t1.extent(*find(t1, info_rec[2], info_rec[3], info_file)[2:4])
    assert len(gameinfo) == 288, "GAMEINFO must be 288 bytes"
    game_id = struct.unpack(">I", gameinfo[0:4])[0]
    title = cstr(gameinfo[8:72])
    if a.title is not None:
        if not 0 < len(a.title) <= 24 or not all(" " <= c <= "~" for c in a.title):
            raise SystemExit("--title is 1-24 printable ASCII characters: %r" % a.title)
        title = a.title
    ip_name, lib_name = cstr(gameinfo[0xC8:0xD8]), cstr(gameinfo[0xD8:0xE8])

    lib = t1.extent(*find(t1, info_rec[2], info_rec[3], lib_name)[2:4])
    ip = t1.extent(*find(t1, root_lba, root_size, ip_name)[2:4])
    fld = t1.extent(*find(t1, root_lba, root_size, "FLD_KNL.BIN")[2:4])
    game_rec = find(t1, root_lba, root_size, game_dir)
    dir_fid = game_rec[0]
    first = next(r for r in records(t1, game_rec[2], game_rec[3]) if not r[4])
    # GAMEINFO's ID is shared between titles (H7 and H9 both say 00010004), so match on the files.
    match_id = int(a.game_id, 16) if a.game_id else zlib.crc32(gameinfo + ip + lib + t1.extent(*first[2:4]))
    if not 0 < match_id <= 0xFFFFFFFF:
        raise SystemExit("game ID must be 1..FFFFFFFF")

    xb_dir = find(t1, root_lba, root_size, "XBAND")
    xb = find(t1, xb_dir[2], xb_dir[3], "XBAND.BIN")
    _, _, xb_lba, xb_size, _, xb_rec_sector, xb_rec_off = xb
    if not (a.dial and a.wait):
        # XBAND OS dials #1nn# and waits on #0nn#; the patched XBAND.BIN holds only the dial string.
        routes = set(re.findall(rb"#1([0-9]{2})#\x00", t1.extent(xb_lba, xb_size)))
        if len(routes) != 1:
            raise SystemExit("XBAND.BIN route not found (%r); pass --dial and --wait" % routes)
        nn = routes.pop().decode()
        a.dial, a.wait = a.dial or "#1%s#" % nn, a.wait or "#0%s#" % nn

    def pad4(b):
        return b + b"\x00" * (-len(b) % 4)

    def field(s, n):
        b = s.encode("ascii")
        if len(b) >= n:
            raise SystemExit("too long: %r" % s)
        return b

    direct = [field(d, 24) for d in a.direct] + [b""] * (4 - len(a.direct))
    if a.save and not a.mailbox:
        raise SystemExit("--save needs --mailbox")
    if a.save_default and not a.save:
        raise SystemExit("--save-default needs --save")
    default = Path(a.save_default).read_bytes() if a.save_default else None
    payload = struct.pack(PAYLOAD_FMT, b"FDP5" if default is not None else b"FDP4" if a.save else b"FDP3" if a.mailbox else b"FDP2",
                          game_id, match_id, dir_fid, track_no,
                          len(a.direct), title.encode("ascii")[:31], field(a.dial, 24), field(a.wait, 24),
                          b"".join(d.ljust(24, b"\x00") for d in direct),
                          field(a.name.upper(), 13)[:12], len(lib), len(ip), len(fld))
    if a.mailbox:
        payload += struct.pack(">I", int(a.mailbox, 16))
    if a.save:
        payload += save_tail(a.save, default)
    image = Path(a.image).read_bytes()
    blob = pad4(image) + payload + pad4(lib) + pad4(ip) + pad4(fld)
    if len(blob) > xb_size:
        raise SystemExit("switchboard (%d bytes) larger than XBAND.BIN's extent (%d)" % (len(blob), xb_size))

    # Sanity check of the sector writer against an untouched sector of the original.
    o = xb_lba * SECTOR
    if mode1_sector(xb_lba, t1.user(xb_lba)) != bytes(t1.data[o:o + SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    padded = blob + b"\x00" * (-len(blob) % USER)
    for k in range(len(padded) // USER):
        t1.write_user(xb_lba + k, padded[k * USER:(k + 1) * USER])

    # Directory record: data length (both-endian) = switchboard size.
    sec = bytearray(t1.user(xb_rec_sector))
    sec[xb_rec_off + 10:xb_rec_off + 18] = struct.pack("<I", len(blob)) + struct.pack(">I", len(blob))
    t1.write_user(xb_rec_sector, bytes(sec))

    zeroed = 0
    if a.zero_unread:
        for lba in sorted(unread_sectors(t1.data)):
            if any(t1.user(lba)):
                t1.write_user(lba, bytes(USER))
                zeroed += 1

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    stem = src_cue.stem + " SWITCHBOARD"
    t1_name = stem + " (Track 01).bin"
    (out / t1_name).write_bytes(t1.data)
    cue_text = src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1)
    for f in files[1:]:
        dst = out / f
        if not dst.exists():
            link_or_copy(src_cue.parent / f, dst)
    with open(str(out / (stem + ".cue")), "w", newline="\n") as f:     # LF on Windows too: same bytes everywhere
        f.write(cue_text)

    check = Track(out / t1_name)
    got = find(check, xb_dir[2], xb_dir[3], "XBAND.BIN")
    assert got[3] == len(blob) and check.extent(got[2], got[3]) == blob, "verify failed"
    print("game     %s (id %08X), dir %s fid %d, track %d" % (title, game_id, game_dir, dir_fid, track_no))
    print("route    dial %s, wait %s" % (a.dial, a.wait))
    print("match id %08X (first game file %s)" % (match_id, first[1]))
    if a.mailbox:
        print("mailbox  %08X" % int(a.mailbox, 16))
    if a.save:
        print("save     %s%s" % (a.save, ", default %d B" % len(default) if default is not None else ""))
    print("files    %s %d B, %s %d B, FLD_KNL.BIN %d B" % (lib_name, len(lib), ip_name, len(ip), len(fld)))
    print("XBAND.BIN lba %d: %d -> %d bytes" % (xb_lba, xb_size, len(blob)))
    if a.zero_unread:
        print("zeroed   %d sectors nothing reads" % zeroed)
    print("wrote    %s" % (out / (stem + ".cue")))
    print("track01  md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
