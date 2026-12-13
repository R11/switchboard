#!/usr/bin/env python3
"""Build a copy of Radiant Silvergun (Japan) laid out for the switchboard's online boot, with the network pad hook.

  mkrsg.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBRSG] [--lib DIR] [--plain]

The layout is mkdh.py's (Sega's H2H library layout): root `0` = LOADER.BIN (the system IP's first read and its jmp
literal 0xE30 now 0x00280000), XBMAP.BIN, FLD_KNL.BIN, RSIP.BIN, RSGINFO/{GAMEINFO.BIN, XBLIBNET.BIN}, the library's
own directory, and RSG/ = the stock root (0BIOS.BIN first, FUROKU/, SS/, STV/ and the CD-DA entries).
RSIP.BIN is the game's IP grown to 0x2000 bytes: hook.bin from 0xE40 (the entry stub in the IP tail, the hook body in
the second page), the first-read address moved to 0x060E0000 so 0BIOS.BIN cannot overwrite the second page before
the stub copies the body out, and the AIP's jmp literal 0xE30 at the stub. mkdisc.py --mailbox 06002FFC then puts the
switchboard in the library's boot file. --plain keeps the stock boot with RSIP.BIN as the system IP: for
single-console probes with no modem; the hook then plays as the stock game. Never writes to SRC.
In place: 0BIOS.BIN's save name RADIANT_S_G becomes RADIANT_ON, and SS/BACK_CHK.BIN's three BUP table literals point
at the hook's hook_bup_tbl and its fresh save starts unlocked (chk_patches).
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "bomberman"))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
sys.path.insert(0, str(HERE.parent / "common"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, mode1_sector, parse_cue, records  # noqa: E402
from mkbomb import symbols  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
import onlinesave  # noqa: E402

IP_BASE = 0x06002000
IP_SIZE = 0x2000                  # RSIP.BIN: the stock header's 0x1000 becomes 0x2000
MAILBOX = 0x06002FF8
HOOK_OFF = 0xE40                  # hook.bin's first byte in the IP: the stock IP's code ends at 0xE3B
BIOS_BASE = 0x06003000
FLD_TEMP = 0x060E0000             # hook.c FLD_TEMP
BIOS_MD5 = "ba182fead73cc764afc32bb6f2042363"
BIOS_FILE = "0BIOS.BIN"
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xE30               # the AIP: mov.l @(5,pc),r0 (0x06002E30); mov.l @r0,r0; jmp @r0
IP_SIZE_FIELD = 0xE0
POSTGAP = 150
GAME_DIR, INFO_DIR = "RSG", "RSGINFO"
GAME_ID = 0x00525301
TITLE = "RADIANT SILVERGUN"
SAVE_NAME, RETAIL_SAVE = b"RADIANT_ON", b"RADIANT_S_G"
SAVE_NAME_AT = 0x06015C38                   # 0BIOS's BUP name: the save's BupDir and its Verify
CHK_FILE, CHK_MD5, CHK_BASE = "BACK_CHK.BIN", "5b8dcb79428c13462d994f5c15fc0120", 0x06043000
CHK_BUP_LITS = (0x06043D08, 0x06043E30, 0x06043F90)     # *0x06000354 for Stat, Read, Write and Verify -> hook_bup_tbl
UNLOCK_MAX_POINTS = 14000000                # Saturn mode's level 33 (GAME.BIN 0x06075154[32]) for each of A, B, C


def chk_patches():
    """BACK_CHK.BIN's fresh save (0x0604351C), as (address, stock bytes, new bytes): the special options byte +50 all
    five (Stage Select, Game Speed, Look HitArea, Player Speed, INVINCIBLE), and Saturn mode's first weapon slot
    (+88, three longs: points by weapon) at the maximum level, the other two empty (-1) as stock."""
    slot = bytes.fromhex("D607" "61A3" "7158" "2162" "1161" "1162" "E6FF" "1163" "1164" "1165" "1166" "1167" "1168"
                         "A002" "0009") + struct.pack(">I", UNLOCK_MAX_POINTS)
    return ((0x06043564, bytes.fromhex("612371322130"), bytes.fromhex("E032E11F0214")),
            (0x060435FA, bytes.fromhex("e900e502e6ff67a3637373586273725c61737160216222622362790139578ff3770c"), slot))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBRSG")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="stock boot with the hook as the system IP")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    pvd = bytearray(t1.user(16))
    root_lba, root_size = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, root_lba, root_size))
    date = bytes(t1.user(root_lba)[18:25])

    brec = find(t1, root_lba, root_size, BIOS_FILE)
    if brec[0] != 2:
        raise SystemExit("0BIOS.BIN is not the root's first file: FLD_KNL loads the game directory's first file")
    if hashlib.md5(t1.extent(*brec[2:4])).hexdigest() != BIOS_MD5:
        raise SystemExit("0BIOS.BIN is not the T-32902G V1.002 one this patch was written for")
    if brec[3] > 0x13200:
        raise SystemExit("0BIOS.BIN is larger than hook.c FLD_SIZE")
    bios = bytearray(t1.extent(*brec[2:4]))
    onlinesave.rename(bios, SAVE_NAME_AT - BIOS_BASE, RETAIL_SAVE, SAVE_NAME)
    bios_md5 = hashlib.md5(bios).hexdigest()
    k = (SAVE_NAME_AT - BIOS_BASE) // USER
    t1.write_user(brec[2] + k, bytes(bios[k * USER:(k + 1) * USER]))
    if mode1_sector(16, t1.user(16)) != bytes(t1.data[16 * SECTOR:17 * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    ss = find(t1, root_lba, root_size, "SS")
    crec = find(t1, ss[2], ss[3], CHK_FILE)
    chk = bytearray(t1.extent(*crec[2:4]))
    if hashlib.md5(chk).hexdigest() != CHK_MD5:
        raise SystemExit("SS/BACK_CHK.BIN is not the T-32902G V1.002 one this patch was written for")
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    for lit in CHK_BUP_LITS:
        if chk[lit - CHK_BASE:lit - CHK_BASE + 4] != b"\x06\x00\x03\x54":
            raise SystemExit("BACK_CHK.BIN literal %08X is not *0x06000354" % lit)
        chk[lit - CHK_BASE:lit - CHK_BASE + 4] = struct.pack(">I", sym["_hook_bup_tbl"])
    for at, stock, new in chk_patches():
        if chk[at - CHK_BASE:at - CHK_BASE + len(stock)] != stock or len(new) != len(stock):
            raise SystemExit("BACK_CHK.BIN %08X is not the stock fresh-save code" % at)
        chk[at - CHK_BASE:at - CHK_BASE + len(new)] = new
    chk_md5 = hashlib.md5(chk).hexdigest()
    secs = bytearray(t1.extent(crec[2], -(-len(chk) // USER) * USER))
    secs[:len(chk)] = chk
    for k in range(len(secs) // USER):
        if secs[k * USER:(k + 1) * USER] != t1.user(crec[2] + k):
            t1.write_user(crec[2] + k, bytes(secs[k * USER:(k + 1) * USER]))

    sysip = bytearray(b"".join(t1.user(n) for n in range(IP_SIZE // USER)))
    want = ((IP_SIZE_FIELD, 0x1000), (IP_FIRST_READ, BIOS_BASE), (IP_JUMP_LIT, BIOS_BASE), (0xE38, IP_BASE + IP_JUMP_LIT))
    if any(struct.unpack(">I", sysip[o:o + 4])[0] != v for o, v in want):
        raise SystemExit("IP size / first-read address / AIP jmp are not the ones this patch was written for")
    rsip = bytearray(sysip)
    hook = Path(a.hook).read_bytes()
    if sym["_hook_entry"] != IP_BASE + HOOK_OFF or sym["_hook_load"] != BIOS_BASE or \
            sym["_hook_load"] + sym["_hook_end"] - sym["_hook_start"] > MAILBOX + 0x1000 or HOOK_OFF + len(hook) > IP_SIZE:
        raise SystemExit("hook.bin is not laid out for RSIP.BIN (hook.ld)")
    if any(rsip[HOOK_OFF:]):
        raise SystemExit("IP tail is not empty")
    rsip[HOOK_OFF:HOOK_OFF + len(hook)] = hook
    if any(rsip[MAILBOX - IP_BASE:MAILBOX - IP_BASE + 8]):
        raise SystemExit("hook.bin runs into the mailbox")
    rsip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    rsip[IP_FIRST_READ:IP_FIRST_READ + 4] = struct.pack(">I", FLD_TEMP)
    rsip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_entry"])
    if a.plain:
        sysip[:] = rsip
    else:
        for off in (IP_FIRST_READ, IP_JUMP_LIT):
            sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)
    for n in range(IP_SIZE // USER):
        t1.write_user(n, bytes(sysip[n * USER:(n + 1) * USER]))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    if a.plain:
        write_out(t1, src_cue, files, out, t1_name, a.name)
        print("plain        hook %d bytes at %08X in the system IP, jmp -> %08X, first read -> %08X" % (
            len(hook), IP_BASE + HOOK_OFF, sym["_hook_entry"], FLD_TEMP))
        return

    lib = Path(a.lib)
    blobs = {}
    for f in ("LOADER.BIN", "FLD_KNL.BIN", "XBLIBUS.BIN", "XBAND.BIN", "DRAMDB.BIN", "XBAND.DAT", "GAMEINFO.BIN",
              "XBMAP.BIN"):
        blobs[f] = (lib / f).read_bytes()
        if f in LIB_MD5 and hashlib.md5(blobs[f]).hexdigest() != LIB_MD5[f]:
            raise SystemExit("%s is not the library %s this was tested with" % (lib / f, f))
    xbmap = bytearray(68)
    for k, s in enumerate((GAME_DIR, INFO_DIR, "GAMEINFO.BIN")):
        xbmap[4 + 16 * k:4 + 16 * k + len(s)] = s.encode()
    xbmap[0:4] = blobs["XBMAP.BIN"][0:4]
    info = bytearray(blobs["GAMEINFO.BIN"])
    info[0:4] = struct.pack(">I", GAME_ID)
    info[8:72] = TITLE.encode().ljust(64, b"\x00")
    info[0x48:0xC8] = bytes(0x80)
    for off, s in ((0xC8, "RSIP.BIN"), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
        info[off:off + 16] = s.encode().ljust(16, b"\x00")

    # every extent in Track 01, the subdirectories' files included: new sectors go after the last one (the *.CDA
    # entries point into the audio tracks)
    old_end = len(t1.data) // SECTOR

    def extents(lba, size, seen):
        for r in records(t1, lba, size):
            if r[1] in (".", "..") or r[2] >= old_end:
                continue
            yield r[2] + max(1, -(-r[3] // USER))
            if r[4] and r[2] not in seen:
                seen.add(r[2])
                yield from extents(r[2], r[3], seen)
    last = max(extents(root_lba, root_size, set()))
    if any(any(t1.user(n)) for n in range(last, old_end)):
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

    root_secs = 1                                   # the LOADER finds its directory only in the root's first sector
    root_new = alloc(root_secs * USER)
    info_dir = alloc(USER)
    xb_dir = alloc(USER)
    files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), ("RSIP.BIN", bytes(rsip)),
                  ("XBMAP.BIN", bytes(xbmap))]
    files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
    files_xb = [("DRAMDB.BIN", blobs["DRAMDB.BIN"]), ("XBAND.BIN", blobs["XBAND.BIN"]), ("XBAND.DAT", blobs["XBAND.DAT"])]
    where = {}
    for name, data in files_root + files_info + files_xb:
        where[name] = (put(data), len(data))

    def pack(self_lba, size, parent_lba, parent_size, recs_raw):
        out_ = bytearray()
        for r in [dir_record("\x00", self_lba, size, True, date), dir_record("\x01", parent_lba, parent_size, True, date)] + recs_raw:
            if len(out_) % USER + len(r) > USER:
                out_ += bytes(-len(out_) % USER)
            out_ += r
        if len(out_) > size:
            raise SystemExit("directory needs %d bytes, has %d" % (len(out_), size))
        return bytes(out_) + bytes(size - len(out_))

    # The stock root's records are copied as they are (their subdirectories' `..` already point at its extent, now RSG/).
    raw = {}
    for r in recs:
        if r[1] not in (".", ".."):
            sec = t1.user(r[5])
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])
    stock = [r[1] for r in recs if r[1] not in (".", "..")]
    subdirs = [(r[1], r[2]) for r in recs if r[4] and r[1] not in (".", "..")]
    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    game_bytes = -(-root_size // USER) * USER
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, game_bytes, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    order = ["0"] + sorted([n for n in raw if n not in stock and n != "0"], key=iso_key)
    root_bytes = root_secs * USER
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order])
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])
    game_dir = pack(root_lba, game_bytes, root_new, root_bytes, [raw[n] for n in stock])

    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)], key=lambda d: iso_key(d[0]))
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs]
    game_no = 1 + 1 + [n for n, _ in dirs].index(GAME_DIR)
    entries += [(n, lba, game_no) for n, lba in sorted(subdirs, key=lambda d: iso_key(d[0]))]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER:
        raise SystemExit("path table does not fit one sector")

    end = nxt[0]
    data = bytearray(t1.data[:last * SECTOR])
    data += bytes((end + POSTGAP - last) * SECTOR)
    t1.data = data
    for k in range(-(-root_size // USER)):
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

    write_out(t1, src_cue, files, out, t1_name, a.name)
    check = Track(out / t1_name)
    p = check.user(16)
    croot = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
    first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
    assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
    g = find(check, *croot, GAME_DIR)
    assert next(r for r in records(check, g[2], g[3]) if r[1] not in (".", ".."))[1] == BIOS_FILE
    assert hashlib.md5(check.extent(*find(check, g[2], g[3], BIOS_FILE)[2:4])).hexdigest() == bios_md5
    ss = find(check, g[2], g[3], "SS")
    assert [r[2] for r in records(check, ss[2], ss[3]) if r[1] == ".."] == [g[2]], "verify failed (SS/..)"
    assert hashlib.md5(check.extent(*find(check, ss[2], ss[3], CHK_FILE)[2:4])).hexdigest() == chk_md5
    assert check.extent(*find(check, *croot, "RSIP.BIN")[2:4]) == bytes(rsip), "verify failed (RSIP.BIN)"
    print("RSIP.BIN     hook %d bytes at %08X (body %08X-%08X), mailbox %08X, jmp -> %08X, first read -> %08X" % (
        len(hook), IP_BASE + HOOK_OFF, sym["_hook_start"], sym["_hook_end"], MAILBOX, sym["_hook_entry"], FLD_TEMP))
    print("layout       root at %d, %d new sectors from %d, track %d -> %d sectors" % (root_new, end - last, last, old_end, end + POSTGAP))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


def write_out(t1, src_cue, files, out, t1_name, name):
    (out / t1_name).write_bytes(t1.data)
    cue_text = src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src_cue.parent / f, out / f)
    (out / ("%s.cue" % name)).write_text(cue_text)
    print("wrote        %s" % (out / ("%s.cue" % name)))


if __name__ == "__main__":
    main()
