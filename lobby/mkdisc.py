#!/usr/bin/env python3
"""mkdisc.py PROGRAM OUTDIR [--name SBLOBBY]: the lobby disc, OUTDIR/NAME.bin + NAME.cue (one MODE1/2352 track).

The IP.BIN is saturn-io's netlink-dialtest one (it boots on the MiSTer and in Beetle) with this disc's
product number and title; its 1st read file, loaded to 0x06010000, is PROGRAM (build/lobby.bin)."""
import argparse, os, struct, sys
from pathlib import Path

SATURN_LIBS = Path(os.environ.get("SATURN_LIBS", "/Users/r11/Projects/retro/saturn/libs"))
DIALTEST = SATURN_LIBS / "saturn-io" / "examples" / "netlink-dialtest"
sys.path.insert(0, str(DIALTEST))
from mkcue import mode1_sector  # noqa: E402

USER = 2048
FIRST_READ = 0x06010000


def ip_bin(title):
    ip = bytearray((DIALTEST / "IP.BIN").read_bytes())
    assert ip[:16] == b"SEGA SEGASATURN " and struct.unpack_from(">I", ip, 0xF0)[0] == FIRST_READ
    ip[0x20:0x2A] = b"SB-LOBBY  "
    ip[0x60:0xD0] = title.encode().ljust(0x70)
    return bytes(ip)


def both16(v):
    return struct.pack("<H", v) + struct.pack(">H", v)


def both32(v):
    return struct.pack("<I", v) + struct.pack(">I", v)


def record(lba, size, flags, name):
    r = bytes([0, 0]) + both32(lba) + both32(size) + bytes([126, 11, 21, 12, 0, 0, 0]) + bytes([flags, 0, 0]) + \
        both16(1) + bytes([len(name)]) + name
    if len(r) % 2:
        r += b"\0"
    return bytes([len(r)]) + r[1:]


def iso(ip, program, volid):
    """IP.BIN in the system area, then a one-file ISO9660: PVD 16, terminator 17, path tables 18/19, root 20."""
    root, data = 20, 21
    nfile = (len(program) + USER - 1) // USER
    total = data + nfile
    root_dir = (record(root, USER, 2, b"\0") + record(root, USER, 2, b"\1") +
                record(data, len(program), 0, b"0.BIN;1")).ljust(USER, b"\0")
    pvd = bytearray(USER)
    pvd[0:7] = b"\x01CD001\x01"
    pvd[8:40] = b"SEGA SATURN".ljust(32)
    pvd[40:72] = volid.encode().ljust(32)
    pvd[80:88] = both32(total)
    pvd[120:124] = both16(1)
    pvd[124:128] = both16(1)
    pvd[128:132] = both16(USER)
    pvd[132:140] = both32(10)
    struct.pack_into("<I", pvd, 140, 18)
    struct.pack_into(">I", pvd, 148, 19)
    pvd[156:190] = record(root, USER, 2, b"\0")
    pvd[190:813] = b" " * (813 - 190)
    for o in (813, 830, 847, 864):
        pvd[o:o + 17] = b"0" * 16 + b"\0"
    pvd[881] = 1
    term = b"\xffCD001\x01".ljust(USER, b"\0")
    lpath = (bytes([1, 0]) + struct.pack("<I", root) + struct.pack("<H", 1) + b"\0\0").ljust(USER, b"\0")
    mpath = (bytes([1, 0]) + struct.pack(">I", root) + struct.pack(">H", 1) + b"\0\0").ljust(USER, b"\0")
    image = ip.ljust(16 * USER, b"\0") + bytes(pvd) + term + lpath + mpath + root_dir
    return image + program.ljust(nfile * USER, b"\0")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("program")
    ap.add_argument("outdir")
    ap.add_argument("--name", default="SBLOBBY")
    ap.add_argument("--title", default="SATURN ONLINE")
    a = ap.parse_args()
    image = iso(ip_bin(a.title), Path(a.program).read_bytes(), a.name)
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / (a.name + ".bin"), "wb") as f:
        for lba in range(len(image) // USER):
            f.write(mode1_sector(lba, image[lba * USER:(lba + 1) * USER]))
    (out / (a.name + ".cue")).write_text('FILE "%s.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n' % a.name)
    print(out / (a.name + ".cue"))


if __name__ == "__main__":
    main()
