#!/usr/bin/env python3
"""mksfa.py: the Street Fighter Alpha online disc from the retail disc, Street Fighter Alpha - Warriors' Dreams (USA)
T-1206H V1.000 as Redump has it (Track 01 md5 bdc3ac318f0b249b07399d7a7c4eeea4). No other image is taken.

  mksfa.py RETAIL.cue OUTDIR --lib DIR [--hook build/hook.bin] [--name SBSFA]   (mkonline.py SBSFA runs it, then
                                                                              mkdisc.py)

The layout is Sega's (H2H library XBAND.SCR), as mkcb.py makes it: root `0` = XBAND LOADER.BIN, SFA/, SFAINFO/
{GAMEINFO.BIN, XBLIBNET.BIN}, SFAIP.BIN, FLD_KNL.BIN, XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT}, XBMAP.BIN, then the
game's records (its files and ENDING/). SFA/ (the game directory, in the retail root's own sectors) lists the same
records, 1STREAD.PRG first (FLD_KNL loads the game directory's first file); ENDING/ keeps its sectors, its parent SFA/.
The game opens its files by name through a GFS directory table of 255 records. 1STREAD.PRG gets the hook appended (it
loads at 0x06008000 and ends 0x060567DB: the hook runs from 0x060567E0), in new sectors. BACKUP.Z, in its own sectors,
gets the online save name, its BUP table and BUP_Init literals on the hook's, and its no-save defaults' tail call on
hook_fresh (every unlock on). Every other retail file is byte for
byte stock. SFAIP.BIN is the retail IP grown to 0x2000 bytes (the mailbox is its last 8) with its jmp literal
(IP+0xF64) on hook_boot. The boot IP (sectors 0-15) carries every region (JTUBKAEL) into the LOADER. mkdisc.py then puts
the switchboard in XBAND/XBAND.BIN (--mailbox 06003FFC --save SF_ALPHA_ON:002FC000:7D4). Track 01 grows, so the audio
tracks move by as many sectors. --plain: the stock boot and layout with SFAIP.BIN as the system IP, the grown
1STREAD.PRG and the patched BACKUP.Z, for offline probes. Never writes to the source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "common"))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
sys.path.insert(0, str(HERE.parent / "three-dirty-dwarves"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, parse_cue, records, track01_md5  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
from mk3dd import AREAS, BOOT_AIP, LOADER_ADDR  # noqa: E402
import onlinesave  # noqa: E402

RETAIL_MD5 = "bdc3ac318f0b249b07399d7a7c4eeea4"     # Redump Street Fighter Alpha - Warriors' Dreams (USA)
EXE_MD5 = "9c2314abf1266f6143fd9ca5e82b160c"        # 1STREAD.PRG (321,499 bytes, at 0x06008000)
EXE, EXE_BASE, EXE_SIZE = "1STREAD.PRG", 0x06008000, 321499
BACKUP, BACKUP_MD5, BACKUP_BASE = "BACKUP.Z", "a0d267536f3079b2e471e7917aaa34a8", 0x06070000
IP_BASE, IP_FILE = 0x06002000, 0x2000
IP_SIZE_FIELD, IP_SIZE_STOCK = 0xE0, 0x1800
IP_FIRST_READ, IP_JUMP_LIT = 0xF0, 0xF64            # the header's first read; the IP's own jmp literal (0x06002F64)
GAME_ENTRY = 0x0600D000
HOOK_BASE, HOOK_MAX = 0x060567E0, 0x06057500        # hook.ld: past 1STREAD.PRG, below its bss and the save
SAVE_ADDR, SAVE_MAX = 0x06057800, 0x7D4             # hook.c LS_SAVE_AT, LS_SAVE_MAX: the game's save image
MAILBOX = 0x06003FF8
SAVE_NAME_AT = 0x060720C8                           # BACKUP.Z's save name, read by its Read and Write
RETAIL_SAVE, ONLINE_SAVE = b"SF_ALPHA_00", b"SF_ALPHA_ON"
BUP_TBL_LITS = (0x060700A8, 0x060705E0, 0x060707D8, 0x06070A3C, 0x06071BA8)     # 0x06000354 in BACKUP.Z's pools
BUP_INIT_LITS = (0x060700C8, 0x06070A2C, 0x06071B98)                            # 0x06000358
FRESH_LIT, FRESH_NEXT = 0x060702CC, 0x0601507C      # the no-save defaults' tail call (mov.l at 0x060702B6 only)
POSTGAP = 150
GFS_DIR_MAX = 255                                   # the game's GFS directory table (0x06053EBC: 0xFF records)
GAME_DIR, INFO_DIR, IP_NAME = "SFA", "SFAINFO", "SFAIP.BIN"
SUBDIR = "ENDING"
GAME_ID = 0x00534641
TITLE = "STREET FIGHTER ALPHA"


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
        raise SystemExit("Track 01 md5 %s is not Street Fighter Alpha (USA)'s Redump Track 01 %s" % (md5, RETAIL_MD5))


def sfaip(ip, sym):
    """The retail IP grown to 0x2000 bytes (a zero tail: the mailbox), its jmp literal on hook_boot."""
    k = bytearray(ip[:IP_FILE])
    if u32(k, IP_SIZE_FIELD) != IP_SIZE_STOCK or u32(k, IP_FIRST_READ) != EXE_BASE or u32(k, IP_JUMP_LIT) != GAME_ENTRY:
        raise SystemExit("IP size / first read / jmp literal are not the retail ones")
    if [o for o in range(0x100, IP_SIZE_STOCK, 4) if u32(k, o) == GAME_ENTRY] != [IP_JUMP_LIT]:
        raise SystemExit("the IP names %08X other than at %X" % (GAME_ENTRY, IP_JUMP_LIT))
    if any(k[IP_SIZE_STOCK:]):
        raise SystemExit("the IP tail from %X is not empty" % IP_SIZE_STOCK)
    put32(k, IP_JUMP_LIT, sym["_hook_boot"])
    put32(k, IP_SIZE_FIELD, IP_FILE)
    return bytes(k)


def system_ip(ip):
    """Sectors 0-15: the retail header with area JTUBKAEL, IP size 0x1000 and first read the LOADER's, the retail
    security code, Sega's eight area codes, a jump to the XBAND LOADER (mk3dd.py's, for a USA-only IP)."""
    if ip[0xE00:0xE20] != AREAS[0x40:0x60]:
        raise SystemExit("the IP's area code is not the retail USA one")
    s = bytearray(0x8000)
    s[0:0xE00] = ip[0:0xE00]
    s[0x40:0x50] = b"JTUBKAEL".ljust(16)
    put32(s, 0xE0, 0x1000)
    put32(s, IP_FIRST_READ, LOADER_ADDR)
    s[0xE00:0xF00] = AREAS
    s[0xF00:0xF00 + len(BOOT_AIP)] = BOOT_AIP
    return bytes(s)


def exe(stock, hook, sym):
    """1STREAD.PRG with the hook appended at HOOK_BASE."""
    if hashlib.md5(stock).hexdigest() != EXE_MD5:
        raise SystemExit("1STREAD.PRG is not the T-1206H one this patch was written for")
    pad = HOOK_BASE - EXE_BASE - len(stock)
    if sym["_hook_start"] != HOOK_BASE or sym["_hook_end"] > HOOK_MAX or len(hook) != sym["_hook_end"] - HOOK_BASE \
            or not 0 <= pad < 8:
        raise SystemExit("hook.bin is not linked for %08X..%08X" % (HOOK_BASE, HOOK_MAX))
    return stock + bytes(pad) + hook


def backup(stock, sym):
    """BACKUP.Z with the online save name and every literal of the BIOS's BUP table and BUP_Init on the hook's."""
    if hashlib.md5(stock).hexdigest() != BACKUP_MD5:
        raise SystemExit("BACKUP.Z is not the T-1206H one this patch was written for")
    b = bytearray(stock)
    for v, want in ((0x06000354, BUP_TBL_LITS), (0x06000358, BUP_INIT_LITS)):
        found = tuple(BACKUP_BASE + o for o in range(0, len(b) - 3, 2) if u32(b, o) == v)
        if found != want:
            raise SystemExit("BACKUP.Z names %08X at %s" % (v, [hex(x) for x in found]))
    onlinesave.rename(b, SAVE_NAME_AT - BACKUP_BASE, RETAIL_SAVE, ONLINE_SAVE)
    edits = [(a - BACKUP_BASE, struct.pack(">I", 0x06000354), struct.pack(">I", sym["_hook_bup_tbl"]))
             for a in BUP_TBL_LITS]
    edits += [(a - BACKUP_BASE, struct.pack(">I", 0x06000358), struct.pack(">I", sym["_hook_bup_init_ptr"]))
              for a in BUP_INIT_LITS]
    readers = [BACKUP_BASE + o for o in range(0, len(b) - 1, 2) if b[o] >> 4 == 0xD and
               ((BACKUP_BASE + o) & ~3) + 4 + b[o + 1] * 4 == FRESH_LIT]
    if readers != [0x060702B6]:
        raise SystemExit("BACKUP.Z reads %08X at %s" % (FRESH_LIT, [hex(x) for x in readers]))
    edits.append((FRESH_LIT - BACKUP_BASE, struct.pack(">I", FRESH_NEXT), struct.pack(">I", sym["_hook_fresh"])))
    onlinesave.poke(b, edits)
    return bytes(b)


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
    ap.add_argument("--name", default="SBSFA")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock boot and layout with SFAIP.BIN as the system IP, "
                    "the grown 1STREAD.PRG and the patched BACKUP.Z: an offline probe disc, never a release disc")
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
    dirs = [r for r in recs if r[1] not in (".", "..") and r[4]]
    if names[0] != EXE or [r[1] for r in dirs] != [SUBDIR]:
        raise SystemExit("the retail root is not the one with %s first and %s/ its one directory" % (EXE, SUBDIR))
    sub = dirs[0]
    sub_recs = [r for r in records(t1, sub[2], sub[3]) if r[1] not in (".", "..")]
    if any(r[4] for r in sub_recs):
        raise SystemExit("%s/ holds a directory" % SUBDIR)
    every = [r for r in recs if r[1] not in (".", "..")] + sub_recs
    if any(r[2] + max(1, -(-r[3] // USER)) > old_end for r in every):
        raise SystemExit("a record lies past Track 01")
    date = bytes(t1.user(root_lba)[18:25])

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    sysip = b"".join(t1.user(n) for n in range(16))
    ip = sfaip(sysip, sym)
    erec = next(r for r in recs if r[1] == EXE)
    stock_exe = t1.extent(*erec[2:4])
    if len(stock_exe) != EXE_SIZE:
        raise SystemExit("1STREAD.PRG is %d bytes, not %d" % (len(stock_exe), EXE_SIZE))
    grown = exe(stock_exe, hook, sym)
    brec = next(r for r in recs if r[1] == BACKUP)
    bk = backup(t1.extent(*brec[2:4]), sym)

    # New sectors go after the last file of Track 01, in the old postgap's place; its last two sectors are the
    # run-out blocks before the audio track, as the drive read them.
    last = max(r[2] + max(1, -(-r[3] // USER)) for r in every)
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
    content[brec[2]] = bk                       # the same size, in its own sectors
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
        print("plain        1STREAD.PRG %d bytes at sector %d, hook %d bytes at %08X, jmp -> %08X" % (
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

    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, root_size, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    # `0` first (the BIOS boots the root's first file), then SFA/ (FLD_KNL's directory) and the other XBAND entries,
    # in the root's first sector (the LOADER finds XBAND/ there), then the retail records in their stock order; all
    # within the game's GFS table.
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

    top = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in top]
    entries.append((SUBDIR, sub[2], 2 + [n for n, _ in top].index(GAME_DIR)))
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
            assert r and r[2:4] == want, "verify failed (%s)" % n
        assert check.extent(*find(check, *d, EXE)[2:4]) == grown, "verify failed (1STREAD.PRG)"
        assert check.extent(*find(check, *d, BACKUP)[2:4]) == bk, "verify failed (BACKUP.Z)"
    assert check.extent(*find(check, *croot, IP_NAME)[2:4]) == ip, "verify failed (SFAIP.BIN)"
    print("SFAIP.BIN    the retail IP grown to %X, mailbox %08X, jmp %08X -> %08X" % (
        IP_FILE, MAILBOX, GAME_ENTRY, sym["_hook_boot"]))
    print("1STREAD.PRG  hook %d bytes at %08X (to %08X); BACKUP.Z save %s" % (
        len(hook), HOOK_BASE, sym["_hook_end"], ONLINE_SAVE.decode()))
    print("layout       root at %d (%d sectors), %d new sectors from %d, track %d -> %d sectors (+%d)" % (
        root_new, root_secs, end - last, last, old_end, end + POSTGAP, delta))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
