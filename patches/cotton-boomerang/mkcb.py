#!/usr/bin/env python3
"""mkcb.py: the Cotton Boomerang online disc from the retail disc, Magical Night Dreams - Cotton Boomerang (Japan)
T-9906G V1.001 as Redump has it (Track 01 md5 b84b0a35d3e4dec786862cb12e7a36bd). No other image is taken.

  mkcb.py RETAIL.cue OUTDIR --lib DIR [--hook build/hook.bin] [--name SBCOTTON]   (mkonline.py SBCOTTON runs it, then
                                                                                mkdisc.py)

The layout is Sega's (H2H library XBAND.SCR), as mkcho.py makes it: root `0` = XBAND LOADER.BIN, COTTON/,
CBINFO/{GAMEINFO.BIN, XBLIBNET.BIN}, CBIP.BIN, FLD_KNL.BIN, XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT}, XBMAP.BIN, then
the game's files.
COTTON/ (the game directory, in the retail root's own sectors) lists the same retail files, A00.BIN first (FLD_KNL loads
the game directory's first file). The game opens its files by name through a GFS directory table of 240 records.
A00.BIN gets the hook appended (it loads at 0x06004000 and its bss ends 0x0604F74C: the hook runs from 0x0604F750),
the online save name and the fresh save's call on hook_fresh, in new sectors; every other retail file is byte for byte
stock. CBIP.BIN is the retail IP grown to 0x2000 bytes (the mailbox is its last 8) with its jsr literal (IP+0xFAC) on
hook_boot. The boot IP (sectors 0-15) is mkker4.system_ip's: every region (JTUBKAEL) into the LOADER. mkdisc.py then
puts the switchboard in XBAND/XBAND.BIN (--mailbox 06003FFC --save COTTONBM_ON:002FC000:658). Track 01 grows, so the
audio track and SEGA_WRN.DA, its record, move by as many sectors. --plain: the stock boot and layout with CBIP.BIN as
the system IP and the grown A00.BIN, for offline probes. Never writes to the source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "common"))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
sys.path.insert(0, str(HERE.parent / "keriotosse"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, parse_cue, records, track01_md5  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
from mkker4 import system_ip  # noqa: E402
import onlinesave  # noqa: E402

RETAIL_MD5 = "b84b0a35d3e4dec786862cb12e7a36bd"     # Redump Magical Night Dreams - Cotton Boomerang (Japan)
EXE_MD5 = "b6a730d87a8aa516704f275189890154"        # A00.BIN (309,072 bytes, at 0x06004000)
EXE, EXE_BASE, EXE_SIZE = "A00.BIN", 0x06004000, 309072
IP_BASE, IP_FILE = 0x06002000, 0x2000
IP_SIZE_FIELD, IP_SIZE_STOCK = 0xE0, 0x1800
IP_FIRST_READ, IP_JUMP_LIT = 0xF0, 0xFAC            # the header's first read; the IP's own jsr literal (0x06002FAC)
HOOK_BASE, HOOK_MAX = 0x0604F750, 0x06058000        # hook.ld: past A00.BIN's bss, below its bss and the save
SAVE_ADDR, SAVE_MAX = 0x06059000, 0x658             # hook.c LS_SAVE_AT, LS_SAVE_MAX: the game's save image
MAILBOX = 0x06003FF8
FRESH_LIT, FRESH = 0x06004300, 0x06018A50           # init's call of the fresh save
SAVE_NAME_AT = 0x06018DD8
RETAIL_SAVE, ONLINE_SAVE = b"COTTONBMDAT", b"COTTONBM_ON"
POSTGAP = 150
GFS_DIR_MAX = 240                                   # the game's GFS directory table (0x06007204 mov.w #0xF0)
GAME_DIR, INFO_DIR, IP_NAME = "COTTON", "CBINFO", "CBIP.BIN"
GAME_ID = 0x00434254
TITLE = "COTTON BOOMERANG"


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
        raise SystemExit("Track 01 md5 %s is not Cotton Boomerang (Japan)'s Redump Track 01 %s" % (md5, RETAIL_MD5))


def cbip(ip, sym):
    """The retail IP grown to 0x2000 bytes (a zero tail: the mailbox), its jsr literal on hook_boot."""
    k = bytearray(ip[:IP_FILE])
    if u32(k, IP_SIZE_FIELD) != IP_SIZE_STOCK or u32(k, IP_FIRST_READ) != EXE_BASE or u32(k, IP_JUMP_LIT) != EXE_BASE:
        raise SystemExit("IP size / first read / jsr literal are not the retail ones")
    if [o for o in range(0x100, IP_SIZE_STOCK, 4) if u32(k, o) == EXE_BASE] != [IP_JUMP_LIT]:
        raise SystemExit("the IP names %08X other than at %X" % (EXE_BASE, IP_JUMP_LIT))
    if any(k[IP_SIZE_STOCK:]):
        raise SystemExit("the IP tail from %X is not empty" % IP_SIZE_STOCK)
    put32(k, IP_JUMP_LIT, sym["_hook_boot"])
    put32(k, IP_SIZE_FIELD, IP_FILE)
    return bytes(k)


def exe(stock, hook, sym):
    """A00.BIN with the online save name, init's fresh save on hook_fresh, and the hook appended."""
    if hashlib.md5(stock).hexdigest() != EXE_MD5:
        raise SystemExit("A00.BIN is not the T-9906G one this patch was written for")
    if sym["_hook_start"] != EXE_BASE + len(stock) or sym["_hook_end"] > HOOK_MAX or \
            len(hook) != sym["_hook_end"] - HOOK_BASE:
        raise SystemExit("hook.bin is not linked for %08X..%08X" % (HOOK_BASE, HOOK_MAX))
    b = bytearray(stock)
    onlinesave.rename(b, SAVE_NAME_AT - EXE_BASE, RETAIL_SAVE, ONLINE_SAVE)
    onlinesave.poke(b, [(FRESH_LIT - EXE_BASE, struct.pack(">I", FRESH), struct.pack(">I", sym["_hook_fresh"]))])
    return bytes(b) + hook


def moved(raw, lba, size):
    """A directory record's bytes with a new extent."""
    r = bytearray(raw)
    r[2:10] = struct.pack("<I", lba) + struct.pack(">I", lba)
    r[10:18] = struct.pack("<I", size) + struct.pack(">I", size)
    return bytes(r)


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


def pack(self_lba, size, parent_lba, parent_size, recs_raw, date):
    out = bytearray()
    head = [dir_record("\x00", self_lba, size, True, date), dir_record("\x01", parent_lba, parent_size, True, date)]
    for r in head + recs_raw:
        if len(out) % USER + len(r) > USER:
            out += bytes(-len(out) % USER)
        out += r
    if len(out) > size:
        raise SystemExit("directory needs %d bytes, has %d" % (len(out), size))
    return bytes(out) + bytes(size - len(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBCOTTON")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock boot and layout with CBIP.BIN as the system IP "
                    "and the grown A00.BIN: an offline probe disc, never a release disc")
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
    if any(r[4] for r in recs if r[1] not in (".", "..")) or names[0] != EXE:
        raise SystemExit("the retail root is not the flat one with %s first" % EXE)
    past = [r[1] for r in recs if r[1] not in (".", "..") and r[2] >= old_end]
    if past != ["SEGA_WRN.DA"]:
        raise SystemExit("records past Track 01 are %s, not SEGA_WRN.DA alone" % past)
    date = bytes(t1.user(root_lba)[18:25])

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    sysip = b"".join(t1.user(n) for n in range(16))
    ip = cbip(sysip, sym)
    erec = next(r for r in recs if r[1] == EXE)
    stock_exe = t1.extent(*erec[2:4])
    if len(stock_exe) != EXE_SIZE:
        raise SystemExit("A00.BIN is %d bytes, not %d" % (len(stock_exe), EXE_SIZE))
    grown = exe(stock_exe, hook, sym)

    # New sectors go after the last file of Track 01, in the old postgap's place; its last two sectors are the
    # run-out blocks before the audio track, as the drive read them.
    last = max(r[2] + max(1, -(-r[3] // USER)) for r in recs if r[1] not in (".", "..") and r[2] < old_end)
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

    exe_lba = put(grown)
    raw = {}
    for r in recs:
        if r[1] not in (".", ".."):
            sec = t1.user(r[5])
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])
    raw[EXE] = moved(raw[EXE], exe_lba, len(grown))
    stock = list(names)

    lib = Path(a.lib)
    if a.plain:
        boot = bytearray(ip) + bytearray(sysip[IP_FILE:])
        for n in range(16):
            t1.write_user(n, bytes(boot[n * USER:(n + 1) * USER]))
        end = nxt[0]
        delta = end + POSTGAP - old_end
        wrn = next(r for r in recs if r[1] == "SEGA_WRN.DA")
        raw["SEGA_WRN.DA"] = moved(raw["SEGA_WRN.DA"], wrn[2] + delta, wrn[3])
        parent = next(r for r in recs if r[1] == "..")
        root = pack(root_lba, root_size, parent[2], parent[3], [raw[n] for n in stock], date)
        t1.data = bytearray(t1.data[:last * SECTOR]) + bytes((end + POSTGAP - last) * SECTOR)
        for k in range(root_size // USER):
            t1.write_user(root_lba + k, root[k * USER:(k + 1) * USER])
        for lba, blob in content.items():
            padded = blob + bytes(-len(blob) % USER)
            for k in range(len(padded) // USER):
                t1.write_user(lba + k, padded[k * USER:(k + 1) * USER])
        for n in range(end, end + POSTGAP):
            t1.write_user(n, bytes(USER))
        space = struct.unpack("<I", pvd[80:84])[0] + delta
        pvd[80:88] = struct.pack("<I", space) + struct.pack(">I", space)
        t1.write_user(16, bytes(pvd))
        write(t1, src_cue, files, Path(a.outdir), a.name)
        print("plain        A00.BIN %d bytes at sector %d, hook %d bytes at %08X, jsr -> %08X" % (
            len(grown), exe_lba, len(hook), HOOK_BASE, sym["_hook_boot"]))
        print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())
        return

    boot = system_ip(sysip)
    for n in range(16):
        t1.write_user(n, boot[n * USER:(n + 1) * USER])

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
    end = nxt[0]
    delta = end + POSTGAP - old_end
    wrn = next(r for r in recs if r[1] == "SEGA_WRN.DA")
    raw["SEGA_WRN.DA"] = moved(raw["SEGA_WRN.DA"], wrn[2] + delta, wrn[3])

    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, root_size, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    # `0` first (the BIOS boots the root's first file), then COTTON/ (FLD_KNL's directory) and the other XBAND entries,
    # in the root's first sector (the LOADER finds XBAND/ there, not past the 224 retail files), then the retail files
    # in their stock order; all within the game's GFS table.
    order = ["0", GAME_DIR] + sorted([n for n in raw if n not in stock and n not in ("0", GAME_DIR)],
                                     key=iso_key) + stock
    if len(order) + 2 > GFS_DIR_MAX:
        raise SystemExit("the root has %d records, the game's GFS table %d" % (len(order) + 2, GFS_DIR_MAX))
    root_bytes = root_secs * USER
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order], date)
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info], date)
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb], date)
    game_dir = pack(root_lba, root_size, root_new, root_bytes, [raw[n] for n in stock], date)

    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER:
        raise SystemExit("path table does not fit one sector")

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
    space = struct.unpack("<I", pvd[80:84])[0] + delta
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
    assert next(r for r in records(check, gd[2], gd[3]) if r[1] not in (".", ".."))[1] == EXE
    for d in (croot, gd[2:4]):
        for n in stock:
            r = find(check, *d, n)
            want = next(x for x in recs if x[1] == n)[2:4]
            if n == EXE:
                want = (exe_lba, len(grown))
            elif n == "SEGA_WRN.DA":
                want = (want[0] + delta, want[1])
            assert r and r[2:4] == want, "verify failed (%s)" % n
        assert check.extent(*find(check, *d, EXE)[2:4]) == grown, "verify failed (A00.BIN)"
    assert check.extent(*find(check, *croot, IP_NAME)[2:4]) == ip, "verify failed (CBIP.BIN)"
    print("CBIP.BIN     the retail IP grown to %X, mailbox %08X, jsr %08X -> %08X" % (
        IP_FILE, MAILBOX, EXE_BASE, sym["_hook_boot"]))
    print("A00.BIN      hook %d bytes at %08X (to %08X), save %s, fresh save -> %08X" % (
        len(hook), HOOK_BASE, sym["_hook_end"], ONLINE_SAVE.decode(), sym["_hook_fresh"]))
    print("layout       root at %d (%d sectors), %d new sectors from %d, track %d -> %d sectors (+%d)" % (
        root_new, root_secs, end - last, last, old_end, end + POSTGAP, delta))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
