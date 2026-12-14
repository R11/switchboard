#!/usr/bin/env python3
"""mkoasis.py: The Legend of Oasis online disc from the retail disc, Legend of Oasis, The (USA) MK-81302 V1.002 as
Redump has it (Track 01 md5 eb0ba70a984d74fceec62f35b26e999d). No other image is taken.

  mkoasis.py RETAIL.cue OUTDIR --lib DIR [--hook build/hook.bin] [--name SBOASIS]   (mkonline.py SBOASIS runs it,
                                                                                  then mkdisc.py)

The layout is Sega's (H2H library XBAND.SCR), as on the XBAND discs the switchboard runs from: root `0` = XBAND
LOADER.BIN, OASIS/, the game's files, FLD_KNL.BIN, OASINFO/{GAMEINFO.BIN, XBLIBNET.BIN}, OASIP.BIN, XBAND/{XBAND.BIN,
DRAMDB.BIN, XBAND.DAT}, XBMAP.BIN (the game's GFS keeps the root's first 40 records). OASIS/ (the game directory, in
the retail root's own sector) lists the same retail files, 0TH2.BIN first (FLD_KNL loads the game directory's first
file), so the game finds its files in either. OASIP.BIN is the retail IP (0x2000 bytes) with the hook in its zero
tail (0x06003000) and the AIP's jmp literal (IP+0xEE8) on hook_boot. 0TH2.BIN's literals for the vblank-in handler,
the pad step and srand, and TH2.LOW's BUP words point at the hook; TH2.LOW's save names become OASIS2ONSV0-2 and
OASIS2ONSYS. The boot IP (sectors 0-15) boots every region (area JTUBKAEL) into the LOADER. mkdisc.py then puts the
switchboard in XBAND/XBAND.BIN (--mailbox 06003FFC --save OASIS2ONSV0:002FF000:2B8). New sectors go after the last
file, with a fresh postgap; CDDA1 follows the audio track, which is linked or copied. --plain: the stock boot and
layout with OASIP.BIN as the system IP, for offline probes. Never writes to the source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
sys.path.insert(0, str(HERE.parent / "keriotosse"))
sys.path.insert(0, str(HERE.parent / "common"))
sys.path.insert(0, str(HERE.parent / "bomberman"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, parse_cue, records, track01_md5  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
from mkker4 import system_ip  # noqa: E402
import onlinesave  # noqa: E402
from mkbomb import rewrite_file  # noqa: E402

RETAIL_MD5 = "eb0ba70a984d74fceec62f35b26e999d"     # Redump Legend of Oasis, The (USA), Track 01
KRNL_MD5 = "f66eed9285d076cc3828bd8c35085510"       # 0TH2.BIN (535,552 bytes, at 0x06004000)
LOW_MD5 = "a22cec4fc309d67d6c5fbea2a7874e72"        # TH2.LOW (149,504 bytes, at 0x002DA000)
KRNL_BASE, LOW_BASE = 0x06004000, 0x002DA000
IP_BASE, IP_FILE = 0x06002000, 0x2000
IP_FIRST_READ, IP_JUMP_LIT = 0xF0, 0xEE8            # the header's first read; the AIP's jmp literal (0x06002EE0)
HOOK_BASE, MAILBOX = 0x06003000, 0x06003FF8
TEXT2, KRNL_SIZE = 0x06002500, 0x82C00            # hook .text2 rides on 0TH2.BIN's tail; hook_boot copies it
POSTGAP = 150
GFS_DIR_MAX = 40                                    # the game's GFS directory table (0x0600A102 mov #40)
GAME_DIR, INFO_DIR, IP_NAME = "OASIS", "OASINFO", "OASIP.BIN"
GAME_ID = 0x004F4153
TITLE = "THE LEGEND OF OASIS"
KRNL_LITS = (                                       # (literal, stock value, hook symbol)
    (0x06004554, 0x06004B1C, "_hook_vbi"),          # the vblank-in handler, as the boot's 0x060044B0 registers it
    (0x06004CF4, 0x06004CF8, "_hook_pad"),          # the vblank-out's call of the pad step (sole loader 0x06004C6E)
    (0x06004374, 0x06009D72, "_hook_srand"),        # srand(0x12345678) after TH2.LOW loads (0x060042B6)
)
BUP_TBL, BUP_INIT = 0x06000354, 0x06000358          # TH2.LOW's pool words for them -> hook_bup_tbl, hook_bup_init_ptr
SAVES = ((0x002ED284, b"OASIS2__SYS", b"OASIS2ONSYS"),  # config (0x94 bytes)
         (0x002FD4D8, b"OASIS2_SVD0", b"OASIS2ONSV0"))  # play data slots: the digit at +10 is the slot's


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
        raise SystemExit("Track 01 md5 %s is not Legend of Oasis, The (USA)'s Redump Track 01 %s" % (md5, RETAIL_MD5))


def pool_words(code, base, value):
    """Offsets of the 4-byte words holding value that a mov.l @(disp,pc) of code loads."""
    lits = {o for o in range(0, len(code) - 3, 4) if u32(code, o) == value}
    out = set()
    for o in range(0, len(code) - 1, 2):
        op = struct.unpack_from(">H", code, o)[0]
        if op >> 12 == 0xD:
            t = ((o + 4) & ~3) + (op & 0xFF) * 4
            if t in lits:
                out.add(t)
    return sorted(out)


def patch_krnl(krnl, sym):
    if hashlib.md5(krnl).hexdigest() != KRNL_MD5:
        raise SystemExit("0TH2.BIN is not the MK-81302 V1.002 one this patch was written for")
    k = bytearray(krnl)
    for lit, old, name in KRNL_LITS:
        if u32(k, lit - KRNL_BASE) != old:
            raise SystemExit("0TH2.BIN literal %08X is not %08X" % (lit, old))
        if lit - KRNL_BASE not in pool_words(k, KRNL_BASE, old):
            raise SystemExit("0TH2.BIN literal %08X is not a loaded pool word" % lit)
        put32(k, lit - KRNL_BASE, sym[name])
    return bytes(k)


def patch_low(low, sym):
    if hashlib.md5(low).hexdigest() != LOW_MD5:
        raise SystemExit("TH2.LOW is not the MK-81302 V1.002 one this patch was written for")
    k = bytearray(low)
    tbl, init = pool_words(k, LOW_BASE, BUP_TBL), pool_words(k, LOW_BASE, BUP_INIT)
    if len(tbl) != 7 or len(init) != 1:
        raise SystemExit("TH2.LOW's BUP pool words are not the 7 + 1 this patch was written for")
    for o in tbl:
        put32(k, o, sym["_hook_bup_tbl"])
    for o in init:
        put32(k, o, sym["_hook_bup_init_ptr"])
    for at, retail, online in SAVES:
        onlinesave.rename(k, at - LOW_BASE, retail, online)
    if k.count(b"OASIS2_") or k.count(b"OASIS2__"):
        raise SystemExit("TH2.LOW names a retail save elsewhere")
    return bytes(k), tbl, init


def oasip(ip, hook, sym):
    """The retail IP (0x2000 bytes) the switchboard copies to 0x06002000: the hook in its zero tail, the AIP's jmp to
    hook_boot."""
    k = bytearray(ip[:IP_FILE])
    if u32(k, 0xE0) != 0x1000 or u32(k, IP_FIRST_READ) != KRNL_BASE or u32(k, IP_JUMP_LIT) != KRNL_BASE:
        raise SystemExit("IP size / first read / AIP jmp literal are not the retail ones")
    if [o for o in range(0x100, 0x1000, 4) if u32(k, o) == KRNL_BASE] != [IP_JUMP_LIT]:
        raise SystemExit("the IP names %08X other than at %X" % (KRNL_BASE, IP_JUMP_LIT))
    if any(k[HOOK_BASE - IP_BASE:]):
        raise SystemExit("the IP tail from %08X is not empty" % HOOK_BASE)
    hook = hook[:sym["_hook_end"] - HOOK_BASE]
    if sym["_hook_start"] != HOOK_BASE or sym["_hook_end"] > MAILBOX:
        raise SystemExit("hook.bin is not linked for %08X..%08X" % (HOOK_BASE, MAILBOX))
    k[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    put32(k, IP_JUMP_LIT, sym["_hook_boot"])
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
    (out / ("%s.cue" % name)).write_text(cue_text)
    return t1_name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBOASIS")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock boot and layout with OASIP.BIN as the system IP "
                    "(IP size 0x2000): an offline probe disc, never a release disc")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    check_source(track01_md5(src_cue))
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    old_end = len(t1.data) // SECTOR
    pvd = bytearray(t1.user(16))
    root_lba, root_size = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    if root_size != USER:
        raise SystemExit("the retail root is not one sector")
    recs = list(records(t1, root_lba, root_size))
    names = [r[1] for r in recs if r[1] not in (".", "..")]
    if any(r[4] for r in recs if r[1] not in (".", "..")) or names[0] != "0TH2.BIN":
        raise SystemExit("the retail root is not the flat one with 0TH2.BIN first")
    date = bytes(t1.user(root_lba)[18:25])

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    sysip = b"".join(t1.user(n) for n in range(16))
    ip = oasip(sysip, hook, sym)
    boot = system_ip(sysip)
    if a.plain:
        boot = bytearray(ip) + bytearray(sysip[IP_FILE:])
        put32(boot, 0xE0, IP_FILE)
    for n in range(16):
        t1.write_user(n, boot[n * USER:(n + 1) * USER])

    krec = next(r for r in recs if r[1] == "0TH2.BIN")
    krnl = patch_krnl(t1.extent(*krec[2:4]), sym)
    text2 = hook[sym["_hook_end"] - HOOK_BASE:]
    if len(krnl) != KRNL_SIZE or sym["_text2"] != TEXT2 or len(text2) != sym["_text2_end"] - TEXT2:
        raise SystemExit("hook .text2 is not linked for %08X, or 0TH2.BIN is not %X bytes" % (TEXT2, KRNL_SIZE))
    rewrite_file(t1, krec, krnl + text2)
    lrec = next(r for r in recs if r[1] == "TH2.LOW")
    low, tbl, init = patch_low(t1.extent(*lrec[2:4]), sym)
    rewrite_file(t1, lrec, low)

    if a.plain:
        write(t1, src_cue, files, Path(a.outdir), a.name)
        print("plain        hook %d bytes at %08X in the system IP, jmp -> %08X" % (len(hook), HOOK_BASE,
                                                                               sym["_hook_boot"]))
        return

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

    # New sectors go after the last file of Track 01 (CDDA1 names the audio track), in the old postgap's place; its
    # last two sectors are the run-out blocks before the audio track, as the drive read them.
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
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])      # the size fields rewrite_file set (sizes unchanged)
    stock = list(names)
    for n in stock:                     # CDDA1 names the audio track, which moves with Track 01's new length
        lba = struct.unpack("<I", raw[n][2:6])[0]
        if lba >= old_end:
            lba += nxt[0] + POSTGAP - old_end
            raw[n] = raw[n][:2] + struct.pack("<I", lba) + struct.pack(">I", lba) + raw[n][10:]
    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, USER, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    # `0` first (the BIOS boots the root's first file), then OASIS/ (FLD_KNL's directory, fid 3), the retail files in
    # their stock order, the other XBAND entries last: the game's GFS (GFS_Init at 0x0600A0E4) reads the root into a
    # table of GFS_DIR_MAX 40 records, so its 35 files must be within the first 40 (they are 4-38). The LOADER sees
    # all 44 in its first batch.
    order = ["0", GAME_DIR] + stock + sorted([n for n in raw if n not in stock and n not in ("0", GAME_DIR)],
                                            key=iso_key)
    root_bytes = root_secs * USER
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order])
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])
    game_dir = pack(root_lba, USER, root_new, root_bytes, [raw[n] for n in stock])

    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER:
        raise SystemExit("path table does not fit one sector")

    end = nxt[0]
    t1.data = bytearray(t1.data[:last * SECTOR]) + bytes((end + POSTGAP - last) * SECTOR)
    t1.write_user(root_lba, game_dir)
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
    seen = [r[1] for r in records(check, *croot)][:GFS_DIR_MAX]
    assert all(n in seen for n in stock), "verify failed (a game file past the GFS table's %d records)" % GFS_DIR_MAX
    gd = find(check, *croot, GAME_DIR)
    assert next(r for r in records(check, gd[2], gd[3]) if r[1] not in (".", ".."))[1] == "0TH2.BIN"
    for d in (croot, gd[2:4]):
        assert check.extent(*find(check, *d, "0TH2.BIN")[2:4]) == krnl + text2, "verify failed (0TH2.BIN)"
        assert check.extent(*find(check, *d, "TH2.LOW")[2:4]) == low, "verify failed (TH2.LOW)"
    assert check.extent(*find(check, *croot, IP_NAME)[2:4]) == ip, "verify failed (OASIP.BIN)"
    print("OASIP.BIN    hook %d bytes at %08X (to %08X), mailbox %08X, AIP jmp %08X -> %08X" % (
        len(hook), HOOK_BASE, sym["_hook_end"], MAILBOX, KRNL_BASE, sym["_hook_boot"]))
    for lit, old, name in KRNL_LITS:
        print("0TH2.BIN     literal %08X: %08X -> %08X (%s)" % (lit, old, sym[name], name[1:]))
    print("TH2.LOW      BUP table words %s -> %08X, BUP_Init %s -> %08X" % (
        " ".join("%08X" % (LOW_BASE + o) for o in tbl), sym["_hook_bup_tbl"],
        " ".join("%08X" % (LOW_BASE + o) for o in init), sym["_hook_bup_init_ptr"]))
    print("saves        %s" % ", ".join("%s -> %s" % (r.decode(), o.decode()) for _, r, o in SAVES))
    print("layout       root at %d, %d new sectors from %d, track %d -> %d sectors" % (
        root_new, end - last, last, old_end, end + POSTGAP))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
