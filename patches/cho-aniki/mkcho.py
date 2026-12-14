#!/usr/bin/env python3
"""mkcho.py: the Cho Aniki online disc from the retail disc, Chou Aniki - Kyuukyoku... Otoko no Gyakushuu (Japan)
T-2503G V1.000 as Redump has it (Track 01 md5 4cfc765d24e06db5872f599c05d7d7bd). No other image is taken.

  mkcho.py RETAIL.cue OUTDIR --lib DIR [--hook build/hook.bin] [--name SBCHO]   (mkonline.py SBCHO runs it, then
                                                                               mkdisc.py)

The layout is Sega's (H2H library XBAND.SCR), as mkoasis.py makes it: root `0` = XBAND LOADER.BIN, CHOANIKI/, the
game's files, FLD_KNL.BIN, CHOINFO/{GAMEINFO.BIN, XBLIBNET.BIN}, CHOIP.BIN, XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT},
XBMAP.BIN. CHOANIKI/ (the game directory, in the retail root's own sectors) lists the same retail files, 0KRNL.BIN
first (FLD_KNL loads the game directory's first file). The game opens its files by name through a GFS directory table
of 96 records. CHOIP.BIN is the retail IP grown to 0x2000 bytes with the hook in its zero tail (0x06003200) and the
IP's own jmp literal (IP+0xF64) on hook_boot; 0KRNL.BIN stays byte for byte stock (the hook patches it in RAM, in a
session only). The boot IP (sectors 0-15) is mkker4.system_ip's: every region (JTUBKAEL) into the LOADER. mkdisc.py
then puts the switchboard in XBAND/XBAND.BIN (--mailbox 06003FFC; no save). New sectors go after the last file, with a
fresh postgap; the audio tracks are linked or copied (the game plays them by track number). --plain: the stock boot
and layout with CHOIP.BIN as the system IP, for offline probes. Never writes to the source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
sys.path.insert(0, str(HERE.parent / "keriotosse"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, parse_cue, records, track01_md5  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
from mkker4 import system_ip  # noqa: E402

RETAIL_MD5 = "4cfc765d24e06db5872f599c05d7d7bd"     # Redump Chou Aniki - Kyuukyoku... Otoko no Gyakushuu (Japan)
KRNL_MD5 = "86eeb0991304a1682d84820264f4f642"       # 0KRNL.BIN (478,618 bytes, at 0x06010000)
KRNL, KRNL_BASE = "0KRNL.BIN", 0x06010000
IP_BASE, IP_FILE = 0x06002000, 0x2000
IP_SIZE_FIELD, IP_SIZE_STOCK = 0xE0, 0x1190
IP_FIRST_READ, IP_JUMP_LIT = 0xF0, 0xF64            # the header's first read; the IP's own jmp literal (0x06002F64)
IP_WORK_END = 0x06003200                            # the IP's boot code uses 0x06003184-0x060031F3
HOOK_BASE, MAILBOX = 0x06003200, 0x06003FF8
POSTGAP = 150
GFS_DIR_MAX = 96                                    # the game's GFS directory table (0x060117B8 mov #96)
GAME_DIR, INFO_DIR, IP_NAME = "CHOANIKI", "CHOINFO", "CHOIP.BIN"
GAME_ID = 0x00434841
TITLE = "CHO ANIKI"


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


def check_source(md5):
    """Only the vanilla Redump Track 01."""
    if md5 != RETAIL_MD5:
        raise SystemExit("Track 01 md5 %s is not Chou Aniki (Japan)'s Redump Track 01 %s" % (md5, RETAIL_MD5))


def choip(ip, hook, sym):
    """The retail IP grown to 0x2000 bytes: the hook in its zero tail, the IP's jmp to hook_boot, size field 0x2000."""
    k = bytearray(ip[:IP_FILE])
    if u32(k, IP_SIZE_FIELD) != IP_SIZE_STOCK or u32(k, IP_FIRST_READ) != KRNL_BASE or \
            u32(k, IP_JUMP_LIT) != KRNL_BASE:
        raise SystemExit("IP size / first read / jmp literal are not the retail ones")
    if [o for o in range(0x100, IP_SIZE_STOCK, 4) if u32(k, o) == KRNL_BASE] != [IP_JUMP_LIT]:
        raise SystemExit("the IP names %08X other than at %X" % (KRNL_BASE, IP_JUMP_LIT))
    if any(k[IP_SIZE_STOCK:]):
        raise SystemExit("the IP tail from %X is not empty" % IP_SIZE_STOCK)
    if sym["_hook_start"] != HOOK_BASE or sym["_hook_end"] > MAILBOX or len(hook) != sym["_hook_end"] - HOOK_BASE:
        raise SystemExit("hook.bin is not linked for %08X..%08X" % (HOOK_BASE, MAILBOX))
    k[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    put32(k, IP_JUMP_LIT, sym["_hook_boot"])
    put32(k, IP_SIZE_FIELD, IP_FILE)
    return bytes(k)


def write(t1, src_cue, files, out, name):
    """OUT/NAME.cue with the new Track 01 and the source's other tracks (linked or copied); the Track 01 file name."""
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % name
    (out / t1_name).write_bytes(t1.data)
    cue_text = src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src_cue.parent / f, out / f)
    with open(str(out / ("%s.cue" % name)), "w", newline="\n") as f:
        f.write(cue_text)
    return t1_name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBCHO")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock boot and layout with CHOIP.BIN as the system IP "
                    "(IP size 0x2000): an offline probe disc, never a release disc")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    check_source(track01_md5(src_cue))
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    old_end = len(t1.data) // SECTOR
    pvd = bytearray(t1.user(16))
    root_lba, root_size = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, root_lba, root_size))
    names = [r[1] for r in recs if r[1] not in (".", "..")]
    if any(r[4] for r in recs if r[1] not in (".", "..")) or names[0] != KRNL:
        raise SystemExit("the retail root is not the flat one with %s first" % KRNL)
    if any(r[2] >= old_end for r in recs if r[1] not in (".", "..")):
        raise SystemExit("a retail file points past Track 01")
    date = bytes(t1.user(root_lba)[18:25])

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    sysip = b"".join(t1.user(n) for n in range(16))
    ip = choip(sysip, hook, sym)
    krec = next(r for r in recs if r[1] == KRNL)
    krnl = t1.extent(*krec[2:4])
    if hashlib.md5(krnl).hexdigest() != KRNL_MD5:
        raise SystemExit("0KRNL.BIN is not the T-2503G V1.000 one this patch was written for")

    if a.plain:
        boot = bytearray(ip) + bytearray(sysip[IP_FILE:])
        for n in range(16):
            t1.write_user(n, bytes(boot[n * USER:(n + 1) * USER]))
        write(t1, src_cue, files, Path(a.outdir), a.name)
        print("plain        hook %d bytes at %08X in the system IP, jmp -> %08X" % (len(hook), HOOK_BASE,
                                                                               sym["_hook_boot"]))
        print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())
        return

    boot = system_ip(sysip)
    for n in range(16):
        t1.write_user(n, boot[n * USER:(n + 1) * USER])

    lib = Path(a.lib)
    blobs = {}
    for f in ("LOADER.BIN", "FLD_KNL.BIN", "XBLIBUS.BIN", "XBAND.BIN", "DRAMDB.BIN", "XBAND.DAT", "GAMEINFO.BIN",
              "XBMAP.BIN"):
        blobs[f] = (lib / f).read_bytes()
        if f in LIB_MD5 and hashlib.md5(blobs[f]).hexdigest() != LIB_MD5[f]:
            raise SystemExit("%s is not the XBAND %s this was tested with" % (lib / f, f))
    xbmap = bytearray(68)
    for k, s in enumerate((GAME_DIR, INFO_DIR, "GAMEINFO.BIN")):
        xbmap[4 + 16 * k:4 + 16 * k + len(s)] = s.encode()
    xbmap[0:4] = blobs["XBMAP.BIN"][0:4]
    info = bytearray(blobs["GAMEINFO.BIN"])
    info[0:4] = struct.pack(">I", GAME_ID)
    info[8:72] = TITLE.encode().ljust(64, b"\x00")
    info[0x48:0xC8] = bytes(0x80)
    for off, s in ((0xC8, IP_NAME), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
        info[off:off + 16] = s.encode().ljust(16, b"\x00")

    # New sectors go after the last file of Track 01, in the old postgap's place; its last two sectors are the
    # run-out blocks before the audio track, as the drive read them.
    last = max(r[2] + max(1, -(-r[3] // USER)) for r in recs if r[1] not in (".", ".."))
    if any(any(t1.user(n)) for n in range(last, old_end - 2)):
        raise SystemExit("sectors after the last file are not empty")
    nxt = [last]
    content = {}

    def alloc(nbytes):
        lba = nxt[0]
        nxt[0] += max(1, -(-nbytes // USER))
        return lba

    def put(data):
        lba = alloc(len(data))
        content[lba] = data
        return lba

    root_secs = -(-(root_size + 8 * 48) // USER)
    root_new = alloc(root_secs * USER)
    info_dir = alloc(USER)
    xb_dir = alloc(USER)
    files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), (IP_NAME, ip),
                  ("XBMAP.BIN", bytes(xbmap))]
    files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
    files_xb = [(n, blobs[n]) for n in ("DRAMDB.BIN", "XBAND.BIN", "XBAND.DAT")]
    where = {}
    for name, data in files_root + files_info + files_xb:
        where[name] = (put(data), len(data))

    def pack(self_lba, size, parent_lba, parent_size, recs_raw):
        out = bytearray()
        head = [dir_record("\x00", self_lba, size, True, date), dir_record("\x01", parent_lba, parent_size, True, date)]
        for r in head + recs_raw:
            if len(out) % USER + len(r) > USER:
                out += bytes(-len(out) % USER)
            out += r
        if len(out) > size:
            raise SystemExit("directory needs %d bytes, has %d" % (len(out), size))
        return bytes(out) + bytes(size - len(out))

    raw = {}
    for r in recs:
        if r[1] not in (".", ".."):
            sec = t1.user(r[5])
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])
    stock = list(names)
    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, root_size, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    # `0` first (the BIOS boots the root's first file), then CHOANIKI/ (FLD_KNL's directory), the retail files in their
    # stock order, the other XBAND entries last; all within the game's 96-record GFS table.
    order = ["0", GAME_DIR] + stock + sorted([n for n in raw if n not in stock and n not in ("0", GAME_DIR)],
                                            key=iso_key)
    if len(order) + 2 > GFS_DIR_MAX:
        raise SystemExit("the root has %d records, the game's GFS table %d" % (len(order) + 2, GFS_DIR_MAX))
    root_bytes = root_secs * USER
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order])
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])
    game_dir = pack(root_lba, root_size, root_new, root_bytes, [raw[n] for n in stock])

    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER:
        raise SystemExit("path table does not fit one sector")

    end = nxt[0]
    t1.data = bytearray(t1.data[:last * SECTOR]) + bytes((end + POSTGAP - last) * SECTOR)
    for k in range(root_size // USER):
        t1.write_user(root_lba + k, game_dir[k * USER:(k + 1) * USER])
    for lba, blob in content.items():
        padded = blob + bytes(-len(blob) % USER)
        for k in range(len(padded) // USER):
            t1.write_user(lba + k, padded[k * USER:(k + 1) * USER])
    for n in range(end, end + POSTGAP):
        t1.write_user(n, bytes(USER))
    t1.write_user(lpt, ptl + bytes(USER - len(ptl)))
    t1.write_user(mpt, ptm + bytes(USER - len(ptm)))
    pvd[132:140] = struct.pack("<I", len(ptl)) + struct.pack(">I", len(ptl))
    pvd[156:156 + 34] = dir_record("\x00", root_new, root_bytes, True, date)
    space = struct.unpack("<I", pvd[80:84])[0] + (end + POSTGAP - old_end)
    pvd[80:88] = struct.pack("<I", space) + struct.pack(">I", space)
    t1.write_user(16, bytes(pvd))

    out = Path(a.outdir)
    t1_name = write(t1, src_cue, files, out, a.name)

    check = Track(out / t1_name)
    p = check.user(16)
    croot = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
    first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
    assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
    gd = find(check, *croot, GAME_DIR)
    assert next(r for r in records(check, gd[2], gd[3]) if r[1] not in (".", ".."))[1] == KRNL
    for d in (croot, gd[2:4]):
        for n in stock:
            r = find(check, *d, n)
            assert r and r[2:4] == next(x for x in recs if x[1] == n)[2:4], "verify failed (%s)" % n
        assert check.extent(*find(check, *d, KRNL)[2:4]) == krnl, "verify failed (0KRNL.BIN)"
    assert check.extent(*find(check, *croot, IP_NAME)[2:4]) == ip, "verify failed (CHOIP.BIN)"
    print("CHOIP.BIN    hook %d bytes at %08X (to %08X), mailbox %08X, jmp %08X -> %08X" % (
        len(hook), HOOK_BASE, sym["_hook_end"], MAILBOX, KRNL_BASE, sym["_hook_boot"]))
    print("layout       root at %d (%d sectors), %d new sectors from %d, track %d -> %d sectors" % (
        root_new, root_secs, end - last, last, old_end, end + POSTGAP))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
