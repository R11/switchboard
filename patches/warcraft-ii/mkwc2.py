#!/usr/bin/env python3
"""mkwc2.py: the WarCraft II 2P online disc for the Redump image (Track 01 md5 634edb3622c00b75f55bbcf8d377420e), from
LikeAGFeld's XBAND build RC2 of it (xbandpatcher ba6dc0b against that image, Track 01 md5 5c03a0c3...).

  mkwc2.py REDUMP.cue OUTDIR --rc2 RC2.cue [--hook build/hook.bin] [--name SBWC2]   (mkonline.py SBWC2, then mkdisc.py)

1. /RALLY/0's library segment (the 0x21B0 bytes the stub copies to 0x002D0200, XBLIBNET relocated there) becomes
   build/hook.bin (the library image), padded with zeros: the game and RC2's glue are untouched.
2. The stub's zero entry for the LWRAM tail above the glue (0x002E5DB0, 0x1A250) starts 16 bytes later, so the front
   end's mailbox (0x002E5DB8/BC) survives the stub; the library's bss lies above it, still zeroed.
3. GAMEINFO's title becomes WARCRAFT II 2P (the helper and Aether take a game's rules by title) and its text drops
   XBAND's dialing.
4. The system IP is the Redump one with the first read and the AIP's jump literal at LOADER (0x00280000).
Writes OUTDIR/NAME.cue (RC2's Track 1 changed, the Redump image's other tracks linked or copied). mkdisc.py then puts the switchboard in
XBAND/XBAND.BIN with --mailbox 002E5DBC. Every word it changes is checked against RC2's first; every changed sector
gets fresh EDC/ECC (mkcue.py); nothing else on the disc changes. Never writes to the source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
import mkdisc  # noqa: E402
from mkdisc import link_or_copy, mode1_sector  # noqa: E402
RETAIL_MD5 = "634edb3622c00b75f55bbcf8d377420e"   # Redump "WarCraft II - The Dark Saga (USA)" Track 01
RETAIL_IP_MD5 = "6e77fab907ad0fa01a082b9f2d56e69d" # its system IP, sectors 0-15
RC2_MD5 = "5c03a0c3748e338d2cadc5173dd3dbe6"
IP_FIRST_READ, AIP_JUMP_LIT = 0xF0, 0xE28           # the AIP at 0xE20 is mov.l (0xE28),r1; nop; jmp @r1; nop
AIP_JUMP = bytes.fromhex("d1010009412b0009")
EXE_BASE, LOADER_ADDR = 0x06004000, 0x00280000
RC2_R0_MD5 = "af5f3bee79fccf6bfd3a7f7cc46766fe"     # /RALLY/0, 988,876 bytes
RC2_LIB_MD5 = "228799d8f5663950b5b79fc89e26844f"    # its library segment (XBLIBNET relocated to 0x002D0200)
TITLE = b"WARCRAFT II 2P"
TEXT = b"1 VS 1 SKIRMISH. THE ROOM'S HOST HOSTS THE MAP; EACH PLAYER PICKS A RACE."
MAILBOX = 0x002E5DBC                    # START's seed; the session seed at MAILBOX - 4 (hook.c MAILBOX)
LOAD = 0x06009000                       # /RALLY/0's load address
LIB_BASE, LIB_SRC, LIB_SIZE = 0x002D0200, 0x060E4D6C, 0x21B0
BSS_MAX = 0x002F0000

# RC2's /RALLY/0 stub data (measured from the RC2 disc)
NAMES_DEST, REBASE, HDR_DEST, ENTRY, ZERO_N, ZERO = 0x31C, 0x320, 0x324, 0x328, 0x32C, 0x330
COPY_N = 0x360
COPY = COPY_N + 4
RC2_STUB = {NAMES_DEST: 0x002DBD54, REBASE: 1, HDR_DEST: 0x002D0200, ENTRY: 0x002D79D8, ZERO_N: 6, COPY_N: 4}
RC2_ZERO = [(0x00200000, 0xC0000), (0x002C0FC0, 0xC40), (0x002C2000, 0xE200), (0x002D23B0, 0x250),
            (0x002E5DB0, 0x1A250), (0x060D6D6C, 0x29294)]
RC2_COPY = [(0x06002000, 0x060DCD6C, 0x8000), (LIB_BASE, LIB_SRC, LIB_SIZE), (0x002D2600, 0x060E6F1C, 0x137B0),
            (0x06004000, 0x0600A000, 0xD2D6C)]
ZERO_TAIL = 4                           # the entry that starts at the glue's _end
NEW_TAIL = (MAILBOX + 4, 0x00300000 - MAILBOX - 4)
FILES = ("RALLY/0", "GAMEINFO/GAMEINFO.BIN", "GAMEINFO/XBLIBNET.BIN", "RALLY/1.BIN", "RALLY/2.BIN", "FLD_KNL.BIN",
         "RALLY_IP.BIN", "0")


def u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


def put32(b, o, v):
    struct.pack_into(">I", b, o, v)


def symbols(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        p = line.split()
        if len(p) == 3:
            out[p[2]] = int(p[0], 16)
    return out


def patch_files(files, lib, sym):
    """RC2's files (path -> bytes) -> ours. Refuses anything that is not RC2's."""
    b = bytearray(files["RALLY/0"])
    if hashlib.md5(b).hexdigest() != RC2_R0_MD5:
        raise SystemExit("not RC2's /RALLY/0 (md5 %s)" % hashlib.md5(b).hexdigest())
    for off, v in RC2_STUB.items():
        if u32(b, off) != v:
            raise SystemExit("not RC2's /RALLY/0: stub word +%X is %08X, not %08X" % (off, u32(b, off), v))
    zero = [(u32(b, ZERO + 8 * i), u32(b, ZERO + 8 * i + 4)) for i in range(6)]
    copy = [tuple(u32(b, COPY + 12 * i + 4 * j) for j in range(3)) for i in range(4)]
    if zero != RC2_ZERO or copy != RC2_COPY:
        raise SystemExit("not RC2's /RALLY/0: stub tables differ")
    o = LIB_SRC - LOAD
    if hashlib.md5(b[o:o + LIB_SIZE]).hexdigest() != RC2_LIB_MD5:
        raise SystemExit("not RC2's library segment")
    if sym.get("_lib_table") != LIB_BASE + 0x80 or sym.get("_lib_fixed") != LIB_BASE + 0x200:
        raise SystemExit("hook.bin is not linked for %08X (table at +0x80, fixed block at +0x200)" % LIB_BASE)
    if sym.get("_image_end", 1 << 32) > LIB_BASE + LIB_SIZE or len(lib) > LIB_SIZE or \
            len(lib) != sym["_image_end"] - LIB_BASE:
        raise SystemExit("hook.bin does not fit RC2's library copy (%d bytes)" % len(lib))
    bss = [v for k, v in sym.items() if v >= 0x002E0000 and v < 0x00300000]
    if bss and (min(bss) < NEW_TAIL[0] or sym.get("_bss_end", 1 << 32) > BSS_MAX):
        raise SystemExit("hook.bin's bss is not in %08X..%08X" % (NEW_TAIL[0], BSS_MAX))
    b[o:o + LIB_SIZE] = lib + bytes(LIB_SIZE - len(lib))
    put32(b, ZERO + 8 * ZERO_TAIL, NEW_TAIL[0])
    put32(b, ZERO + 8 * ZERO_TAIL + 4, NEW_TAIL[1])
    for i, (a, n) in enumerate(RC2_ZERO):
        if i != ZERO_TAIL and a < MAILBOX + 4 and MAILBOX - 4 < a + n:
            raise SystemExit("a zero range hits the mailbox")
    g = bytearray(files["GAMEINFO/GAMEINFO.BIN"])
    if g[8:8 + 18] != b"WARCRAFT II XBAND\0" or not g[0x48:0xC8].startswith(b"1 VS 1 SKIRMISH. DIALING SATURN"):
        raise SystemExit("not RC2's GAMEINFO")
    g[8:72] = TITLE.ljust(64, b"\0")
    g[0x48:0xC8] = TEXT.ljust(128, b"\0")
    out = dict(files)
    out["RALLY/0"] = bytes(b)
    out["GAMEINFO/GAMEINFO.BIN"] = bytes(g)
    return out




def boot_ip(ip):
    """The Redump system IP (16 sectors of user data) with the first read and the AIP's jump at LOADER."""
    if hashlib.md5(ip).hexdigest() != RETAIL_IP_MD5 or ip[0xE20:0xE28] != AIP_JUMP or             u32(ip, IP_FIRST_READ) != EXE_BASE or u32(ip, AIP_JUMP_LIT) != EXE_BASE:
        raise SystemExit("not the Redump image's system IP")
    b = bytearray(ip)
    put32(b, IP_FIRST_READ, LOADER_ADDR)
    put32(b, AIP_JUMP_LIT, LOADER_ADDR)
    return bytes(b)


def _track(cue):
    files = mkdisc.parse_cue(cue)
    return files, mkdisc.Track(cue.parent / files[0])


def _recs(t1):
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]

    def rec(path):
        d = root
        parts = path.split("/")
        for p in parts[:-1]:
            r = mkdisc.find(t1, d[0], d[1], p)
            d = r[2], r[3]
        return mkdisc.find(t1, d[0], d[1], parts[-1])
    return {n: rec(n) for n in FILES}


def read_files(cue):
    """FILES of a disc (path -> bytes), for the layout tests."""
    _, t1 = _track(Path(cue).resolve())
    return {n: t1.extent(r[2], r[3]) for n, r in _recs(t1).items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue", help="the Redump image's .cue")
    ap.add_argument("outdir")
    ap.add_argument("--rc2", required=True, help="the RC2 disc's .cue (built from that Redump image)")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"), help="the library image (hook.sym beside it)")
    ap.add_argument("--name", default="SBWC2")
    a = ap.parse_args()

    src = Path(a.cue).resolve()
    files, ret = _track(src)
    md5 = hashlib.md5(ret.data).hexdigest()
    if md5 != RETAIL_MD5:
        raise SystemExit("Track 01 md5 %s is not the Redump image's %s" % (md5, RETAIL_MD5))
    rc2_files, t1 = _track(Path(a.rc2).resolve())
    md5 = hashlib.md5(t1.data).hexdigest()
    if md5 != RC2_MD5:
        raise SystemExit("RC2 Track 01 md5 %s is not RC2's %s" % (md5, RC2_MD5))
    if len(rc2_files) != len(files):
        raise SystemExit("RC2 and the Redump image have different tracks")
    ip = boot_ip(b"".join(ret.user(n) for n in range(16)))
    lib = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    recs = _recs(t1)
    for lba in (0, recs["RALLY/0"][2]):
        if mode1_sector(lba, t1.user(lba)) != bytes(t1.data[lba * mkdisc.SECTOR:(lba + 1) * mkdisc.SECTOR]):
            raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    def write_file(lba, data):
        tail = t1.extent(lba, len(data) + (-len(data) % mkdisc.USER))[len(data):]   # keep the last sector's tail
        padded = data + tail
        for k in range(len(padded) // mkdisc.USER):
            t1.data[(lba + k) * mkdisc.SECTOR:(lba + k + 1) * mkdisc.SECTOR] = \
                mode1_sector(lba + k, padded[k * mkdisc.USER:(k + 1) * mkdisc.USER])

    old = {n: t1.extent(r[2], r[3]) for n, r in recs.items()}
    new = patch_files(old, lib, sym)
    ipo = RC2_COPY[0][1] - LOAD                     # the stub copies the system IP's copy to 0x06002000
    if old["RALLY/0"][ipo:ipo + RC2_COPY[0][2]] != b"".join(ret.user(n) for n in range(16)):
        raise SystemExit("RC2's copy of the system IP is not the Redump image's: not built from it")
    for n in ("RALLY/0", "GAMEINFO/GAMEINFO.BIN"):
        assert len(new[n]) == len(old[n])
        write_file(recs[n][2], new[n])
    write_file(0, ip)

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 1).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    for f in files[1:]:
        link_or_copy(src.parent / f, out / f)
    cue = out / (a.name + ".cue")
    with open(cue, "w", newline="\n") as f:
        f.write(src.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1))
    print("%s: /RALLY/0 (library %d bytes, mailbox %08X), GAMEINFO title %s" % (cue, len(lib), MAILBOX, TITLE.decode()))


if __name__ == "__main__":
    main()
