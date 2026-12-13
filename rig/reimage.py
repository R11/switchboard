#!/usr/bin/env python3
"""reimage.py: put a new switchboard image on a disc mkdisc.py already made, keeping its payload (match id, title,
dial strings, mailbox) and the game's library, IP and kernel that follow it. No source disc needed.

  /usr/bin/python3 -I rig/reimage.py "DISC SWITCHBOARD.cue" OUTDIR [--image build/switchboard.bin]

Writes OUTDIR/<the same Track 01 name> with fresh EDC/ECC; the other tracks and the cue are untouched (copy only
Track 01 back). Refuses if the new XBAND.BIN would run into the next file's sectors."""

import argparse
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mkdisc  # noqa: E402


def pad4(b):
    return b + b"\x00" * (-len(b) % 4)


def extents(t, lba, size, seen=None):
    """Every file and directory extent's start under a directory, recursively."""
    seen = set() if seen is None else seen
    out = []
    for r in mkdisc.records(t, lba, size):
        name, rl, rs, is_dir = r[1], r[2], r[3], r[4]
        if name in ("\0", "\1"):
            continue
        out.append(rl)
        if is_dir and rl not in seen:
            seen.add(rl)
            out += extents(t, rl, rs, seen)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--image", default=str(HERE.parent / "build" / "switchboard.bin"))
    a = ap.parse_args()
    cue = Path(a.cue).resolve()
    t1_name = mkdisc.parse_cue(cue)[0]
    t = mkdisc.Track(cue.parent / t1_name)
    pvd = t.user(16)
    root_lba, root_size = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    xb_dir = mkdisc.find(t, root_lba, root_size, "XBAND")
    _, _, lba, size, _, rec_sector, rec_off = mkdisc.find(t, xb_dir[2], xb_dir[3], "XBAND.BIN")
    old = t.extent(lba, size)
    fmt = struct.calcsize(mkdisc.PAYLOAD_FMT)
    at = None
    for magic in (b"FDP2", b"FDP3", b"FDP4", b"FDP5"):
        k = old.find(magic)
        while k >= 0 and at is None:
            v = struct.unpack(mkdisc.PAYLOAD_FMT, old[k:k + fmt]) if k + fmt <= len(old) else None
            extra = mkdisc.payload_extra(old, k + fmt) if v else None
            if extra is not None and k + fmt + extra + sum(-(-n // 4) * 4 for n in v[-3:]) == len(old):
                at = k
            k = old.find(magic, k + 1)
    if at is None:
        raise SystemExit("no mkdisc payload in XBAND.BIN: not a switchboard disc")
    image = Path(a.image).read_bytes()
    if pad4(old[:at]) == pad4(image) or old[:len(image)] == image:
        print("%s: already this image" % cue.name)
    blob = pad4(image) + old[at:]
    nxt = min((x for x in extents(t, root_lba, root_size) if x > lba), default=None)
    room = (nxt - lba) * mkdisc.USER if nxt is not None else len(t.data) // mkdisc.SECTOR * mkdisc.USER - lba * mkdisc.USER
    if len(blob) > room:
        raise SystemExit("new XBAND.BIN (%d bytes) runs into the next extent (%d bytes free)" % (len(blob), room))
    o = lba * mkdisc.SECTOR
    if mkdisc.mode1_sector(lba, t.user(lba)) != bytes(t.data[o:o + mkdisc.SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the disc's own sector; refusing")
    padded = blob + b"\x00" * (-len(blob) % mkdisc.USER)
    for k in range(len(padded) // mkdisc.USER):
        t.write_user(lba + k, padded[k * mkdisc.USER:(k + 1) * mkdisc.USER])
    sec = bytearray(t.user(rec_sector))
    sec[rec_off + 10:rec_off + 18] = struct.pack("<I", len(blob)) + struct.pack(">I", len(blob))
    t.write_user(rec_sector, bytes(sec))
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / t1_name).write_bytes(t.data)
    print("%s: image %d -> %d bytes, XBAND.BIN %d -> %d of %d free" % (cue.name, at, len(pad4(image)), size, len(blob),
                                                                     room))


if __name__ == "__main__":
    main()
