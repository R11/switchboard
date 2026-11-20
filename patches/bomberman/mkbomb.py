#!/usr/bin/env python3
"""Build a copy of Saturn Bomberman (USA) with the 8-pad hook.

  mkbomb.py SRC.cue OUTDIR [--hook build/hook.bin]

Appends build/hook.bin to XBAND/H2HLIBUS.BIN (loaded at 0x06002F00; the hook links at 0x060051A0) inside
that file's existing sector extent, and points 0KRNL.BIN's literal for SBL's per-get at the hook. New Track 01
with fresh EDC/ECC, new cue beside the untouched tracks. Never writes to SRC.
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, mode1_sector, parse_cue  # noqa: E402

LIB_BASE = 0x06002F00
HOOK_BASE = 0x060051A0
KRNL_BASE = 0x06006000
KRNL_MD5 = "1838edbb4add33a42f379a8f5e23e1ff"
GETPER = 0x06098EA4
GETPER_LIT = 0x06007514          # literal loaded by the vblank pad read at 0x06007478


def rewrite_file(t1, rec, data):
    """Write data over a file's extent (must fit its sectors) and set its directory size."""
    _, _, lba, size, _, rsec, roff = rec
    if len(data) > -(-size // USER) * USER:
        raise SystemExit("%s: %d bytes do not fit the extent" % (rec[1], len(data)))
    padded = data + b"\x00" * (-len(data) % USER)
    for k in range(len(padded) // USER):
        t1.write_user(lba + k, padded[k * USER:(k + 1) * USER])
    sec = bytearray(t1.user(rsec))
    sec[roff + 10:roff + 18] = struct.pack("<I", len(data)) + struct.pack(">I", len(data))
    t1.write_user(rsec, bytes(sec))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="BM8")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]

    bom = find(t1, *root, "BOMSS")
    krec = find(t1, bom[2], bom[3], "0KRNL.BIN")
    krnl = bytearray(t1.extent(*krec[2:4]))
    if hashlib.md5(krnl).hexdigest() != KRNL_MD5:
        raise SystemExit("0KRNL.BIN is not the MK-81070 V1.003 one this patch was written for")
    xb = find(t1, *root, "XBAND")
    lrec = find(t1, xb[2], xb[3], "H2HLIBUS.BIN")
    lib = t1.extent(*lrec[2:4])
    if LIB_BASE + len(lib) > HOOK_BASE:
        raise SystemExit("H2HLIBUS.BIN overlaps the hook")

    o = lrec[2] * SECTOR
    if mode1_sector(lrec[2], t1.user(lrec[2])) != bytes(t1.data[o:o + SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    hook = Path(a.hook).read_bytes()
    newlib = lib + b"\x00" * (HOOK_BASE - LIB_BASE - len(lib)) + hook
    rewrite_file(t1, lrec, newlib)

    off = GETPER_LIT - KRNL_BASE
    if struct.unpack(">I", krnl[off:off + 4])[0] != GETPER:
        raise SystemExit("literal at %08X is not the per-get" % GETPER_LIT)
    krnl[off:off + 4] = struct.pack(">I", HOOK_BASE)
    rewrite_file(t1, krec, bytes(krnl))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    cue_text = src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src_cue.parent / f, out / f)
    (out / ("%s.cue" % a.name)).write_text(cue_text)

    check = Track(out / t1_name)
    assert check.extent(*find(check, xb[2], xb[3], "H2HLIBUS.BIN")[2:4]) == newlib, "verify failed (lib)"
    assert check.extent(*find(check, bom[2], bom[3], "0KRNL.BIN")[2:4]) == bytes(krnl), "verify failed (krnl)"
    print("H2HLIBUS.BIN %d -> %d bytes, hook %d bytes at %08X" % (len(lib), len(newlib), len(hook), HOOK_BASE))
    print("0KRNL.BIN    literal %08X: %08X -> %08X" % (GETPER_LIT, GETPER, HOOK_BASE))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
