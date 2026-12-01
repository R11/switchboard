#!/usr/bin/env python3
"""mkdisc.py PROGRAM OUTDIR [--name SBLOBBY] [--product SB-LOBBY] [--match HEX]: a disc whose program is PROGRAM,
OUTDIR/NAME.bin + NAME.cue (one MODE1/2352 track).

The IP.BIN is saturn-io's netlink-dialtest one (it boots on the MiSTer and in Beetle) with this disc's
product number and title; its 1st read file, loaded to 0x06010000, is PROGRAM (build/lobby.bin, build/linktest.bin).
--match: also an XBAND/XBAND.BIN holding only a switchboard payload (mkdisc.py's FDP2, no image) with that match id and
the title, so the helper and the Satiator menu list the disc as an online game (the link test disc)."""
import argparse, os, struct, sys
from pathlib import Path

if "SATURN_LIBS" not in os.environ:
    sys.exit("set SATURN_LIBS to a saturn-libs checkout (build.sh does)")
DIALTEST = Path(os.environ["SATURN_LIBS"]) / "saturn-io" / "examples" / "netlink-dialtest"   # its IP.BIN
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mkcue import mode1_sector  # noqa: E402

USER = 2048
FIRST_READ = 0x06010000


PAYLOAD_FMT = ">4sIIHBB32s24s24s96s12sIII"     # ../mkdisc.py's


def ip_bin(title, product="SB-LOBBY"):
    ip = bytearray((DIALTEST / "IP.BIN").read_bytes())
    assert ip[:16] == b"SEGA SEGASATURN " and struct.unpack_from(">I", ip, 0xF0)[0] == FIRST_READ
    ip[0x20:0x2A] = product.encode().ljust(10)[:10]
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


def path_entry(lba, parent, name, order):
    return bytes([len(name), 0]) + struct.pack(order + "I", lba) + struct.pack(order + "H", parent) + name + \
        (b"\0" if len(name) % 2 else b"")


def iso(ip, program, volid, xband=None):
    """IP.BIN in the system area, then ISO9660: PVD 16, terminator 17, path tables 18/19, root 20, the program from
    21; with xband (XBAND.BIN's bytes) the XBAND directory and its file follow the program."""
    root, data = 20, 21
    nfile = (len(program) + USER - 1) // USER
    xdir, xbin = data + nfile, data + nfile + 1
    total = data + nfile + (2 if xband is not None else 0)
    recs = record(root, USER, 2, b"\0") + record(root, USER, 2, b"\1") + record(data, len(program), 0, b"0.BIN;1")
    if xband is not None:
        recs += record(xdir, USER, 2, b"XBAND")
    root_dir = recs.ljust(USER, b"\0")
    pvd = bytearray(USER)
    pvd[0:7] = b"\x01CD001\x01"
    pvd[8:40] = b"SEGA SATURN".ljust(32)
    pvd[40:72] = volid.encode().ljust(32)
    pvd[80:88] = both32(total)
    pvd[120:124] = both16(1)
    pvd[124:128] = both16(1)
    pvd[128:132] = both16(USER)
    lpath = path_entry(root, 1, b"\0", "<") + (path_entry(xdir, 1, b"XBAND", "<") if xband is not None else b"")
    mpath = path_entry(root, 1, b"\0", ">") + (path_entry(xdir, 1, b"XBAND", ">") if xband is not None else b"")
    pvd[132:140] = both32(len(lpath))
    struct.pack_into("<I", pvd, 140, 18)
    struct.pack_into(">I", pvd, 148, 19)
    pvd[156:190] = record(root, USER, 2, b"\0")
    pvd[190:813] = b" " * (813 - 190)
    for o in (813, 830, 847, 864):
        pvd[o:o + 17] = b"0" * 16 + b"\0"
    pvd[881] = 1
    term = b"\xffCD001\x01".ljust(USER, b"\0")
    image = ip.ljust(16 * USER, b"\0") + bytes(pvd) + term + lpath.ljust(USER, b"\0") + mpath.ljust(USER, b"\0") + \
        root_dir + program.ljust(nfile * USER, b"\0")
    if xband is not None:
        xd = (record(xdir, USER, 2, b"\0") + record(root, USER, 2, b"\1") +
              record(xbin, len(xband), 0, b"XBAND.BIN;1")).ljust(USER, b"\0")
        image += xd + xband.ljust(USER, b"\0")
    return image


def payload(match, title):
    """A switchboard payload with no image after it: what the scanners read (match id, title), nothing to boot."""
    return struct.pack(PAYLOAD_FMT, b"FDP2", 0, match, 0, 0, 0, title.encode("ascii")[:31], b"", b"", b"",
                       title.encode("ascii")[:12], 0, 0, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("program")
    ap.add_argument("outdir")
    ap.add_argument("--name", default="SBLOBBY")
    ap.add_argument("--title", default="SATURN ONLINE")
    ap.add_argument("--product", default="SB-LOBBY", help="IP.BIN product number (the helper knows SB-LOBBY)")
    ap.add_argument("--match", help="match id (hex): add XBAND/XBAND.BIN with a payload listing the disc as a game")
    a = ap.parse_args()
    xband = payload(int(a.match, 16), a.title) if a.match else None
    image = iso(ip_bin(a.title, a.product), Path(a.program).read_bytes(), a.name, xband)
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / (a.name + ".bin"), "wb") as f:
        for lba in range(len(image) // USER):
            f.write(mode1_sector(lba, image[lba * USER:(lba + 1) * USER]))
    (out / (a.name + ".cue")).write_text('FILE "%s.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n' % a.name)
    print(out / (a.name + ".cue"))


if __name__ == "__main__":
    main()
