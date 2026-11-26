#!/usr/bin/env python3
"""mkdesc.py CUE OUT: the Satiator .desc for a cue sheet (seg_desc_t, public-domain libsatiator/satiator.h).

FILE/TRACK/INDEX only, every file BINARY with 2352-byte sectors or MODE1/2048; the program area starts at FAD 150.
--check DESC: exit 1 unless OUT equals DESC byte for byte (one the Satiator menu wrote)."""
import argparse, os, re, struct, sys
from pathlib import Path


def msf(s):
    m, sec, f = (int(x) for x in s.split(":"))
    return (m * 60 + sec) * 75 + f


def segments(cue):
    files, cur = [], None
    for line in Path(cue).read_text(errors="replace").splitlines():
        w = line.strip()
        m = re.match(r'FILE\s+"(.*)"\s+\w+', w) or re.match(r'FILE\s+(\S+)\s+\w+', w)
        if m:
            cur = dict(name=m.group(1), tracks=[])
            files.append(cur)
            continue
        m = re.match(r"TRACK\s+(\d+)\s+(\S+)", w)
        if m:
            mode = m.group(2).upper()
            cur["tracks"].append(dict(no=int(m.group(1)), audio=mode == "AUDIO",
                                      secsize=2048 if mode == "MODE1/2048" else 2352, idx=[]))
            continue
        m = re.match(r"INDEX\s+(\d+)\s+(\S+)", w)
        if m:
            cur["tracks"][-1]["idx"].append((int(m.group(1)), msf(m.group(2))))
    segs, fad = [], 150
    for f in files:
        size = os.path.getsize(Path(cue).parent / f["name"])
        marks = [(t, i, at) for t in f["tracks"] for i, at in t["idx"]]
        for k, (t, i, at) in enumerate(marks):
            end = marks[k + 1][2] if k + 1 < len(marks) else size // t["secsize"]
            segs.append(dict(start=fad, length=end - at, foff=at * t["secsize"], name=f["name"], secsize=t["secsize"],
                             track=t["no"], index=i, q=0x01 if t["audio"] else 0x41))
            fad += end - at
    return segs


def desc(cue):
    segs = segments(cue)
    names, blob = {}, b""
    base = 2 + 23 * len(segs)
    for s in segs:
        if s["name"] not in names:
            names[s["name"]] = base + len(blob)
            n = s["name"].encode("latin-1")
            blob += bytes([len(n)]) + n
    out = struct.pack("<H", len(segs))
    for s in segs:
        out += struct.pack("<IIIIHHBBB", s["start"], s["length"], s["foff"], names[s["name"]], 0, s["secsize"],
                           s["track"], s["index"], s["q"])
    return out + blob


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--check")
    a = ap.parse_args()
    d = desc(a.cue)
    Path(a.out).write_bytes(d)
    if a.check:
        ref = Path(a.check).read_bytes()
        print("desc %s: %d bytes, %s the menu's" % (a.out, len(d), "equals" if ref == d else "DIFFERS from"))
        return 0 if ref == d else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
