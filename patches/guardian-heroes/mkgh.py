#!/usr/bin/env python3
"""Build a copy of Guardian Heroes (USA) with the pad hook.

  mkgh.py SRC.cue OUTDIR [--hook build/hook.bin] [--name GH6]

Writes build/hook.bin into the IP's unused tail (the BIOS loads the IP's 0x2000 bytes at 0x06002000; the hook
links at 0x06003400) and points four 0KRNL.BIN literals at it: SBL's per-get in the vblank-out pad read, the
vblank-in call of the game's per-frame pad step, the boot's srand(RTC), and the overlay dispatcher's file load.
New Track 01 with fresh EDC/ECC, new cue beside the untouched audio tracks. Never writes to SRC.
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "bomberman"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, mode1_sector, parse_cue  # noqa: E402
from mkbomb import rewrite_file, symbols  # noqa: E402

IP_BASE = 0x06002000
IP_SIZE = 0x2000
HOOK_BASE = 0x06003400
KRNL_BASE = 0x06004000
KRNL_MD5 = "ca391411fb206128c13a1840deaf06b3"
GETPER = 0x060155C2
GETPER_LIT = 0x06007374          # loaded by the vblank-out pad read 0x060072F4
STEP = 0x0600731A
STEP_LIT = 0x060043B4            # loaded by the gameplay vblank-in handler 0x060042DA
SRAND = 0x06012330
SRAND_LIT = 0x06004110           # the boot's srand(RTC) call at 0x06004094
LOAD = 0x06009124
LOAD_LIT = 0x0600447C            # the overlay dispatcher's file load (every overlay, to 0x06060000)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="GH6")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]

    krec = find(t1, *root, "0KRNL.BIN")
    krnl = bytearray(t1.extent(*krec[2:4]))
    if hashlib.md5(krnl).hexdigest() != KRNL_MD5:
        raise SystemExit("0KRNL.BIN is not the MK-81035 V1.002 one this patch was written for")
    if mode1_sector(krec[2], t1.user(krec[2])) != bytes(t1.data[krec[2] * SECTOR:(krec[2] + 1) * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    ip = bytearray(b"".join(t1.user(n) for n in range(IP_SIZE // USER)))
    if struct.unpack(">I", ip[0xE0:0xE4])[0] != IP_SIZE or struct.unpack(">I", ip[0xF0:0xF4])[0] != KRNL_BASE:
        raise SystemExit("IP size / first-read address are not the ones this patch was written for")
    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    if sym["_hook_getper"] != HOOK_BASE or sym["_hook_end"] > sym["_sched"] or sym["_sched_end"] > IP_BASE + IP_SIZE:
        raise SystemExit("hook does not sit in the IP tail")
    lo, hi = HOOK_BASE - IP_BASE, sym["_sched_end"] - IP_BASE
    if any(ip[lo:hi]):
        raise SystemExit("IP tail is not empty")
    ip[lo:lo + len(hook)] = hook
    for n in range(IP_SIZE // USER):
        t1.write_user(n, bytes(ip[n * USER:(n + 1) * USER]))

    lits = ((GETPER_LIT, GETPER, HOOK_BASE), (STEP_LIT, STEP, sym["_hook_step"]), (SRAND_LIT, SRAND, sym["_hook_srand"]),
            (LOAD_LIT, LOAD, sym["_hook_ovl"]))
    for lit, old, new in lits:
        off = lit - KRNL_BASE
        if struct.unpack(">I", krnl[off:off + 4])[0] != old:
            raise SystemExit("literal at %08X is not %08X" % (lit, old))
        krnl[off:off + 4] = struct.pack(">I", new)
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
    assert check.extent(*find(check, *root, "0KRNL.BIN")[2:4]) == bytes(krnl), "verify failed (krnl)"
    assert b"".join(check.user(n) for n in range(IP_SIZE // USER)) == bytes(ip), "verify failed (ip)"
    print("IP           hook %d bytes at %08X (bss to %08X, schedule to %08X)" % (len(hook), HOOK_BASE, sym["_hook_end"], sym["_sched_end"]))
    for lit, old, new in lits:
        print("0KRNL.BIN    literal %08X: %08X -> %08X" % (lit, old, new))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
