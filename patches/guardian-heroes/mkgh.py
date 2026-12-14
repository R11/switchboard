#!/usr/bin/env python3
"""Build a copy of Guardian Heroes (USA) laid out as an XBAND disc, with the network pad hook.

  mkgh.py SRC.cue OUTDIR [--hook build/hook.bin] [--name GH6] [--lib DIR] [--plain]

The layout is Sega's (H2H library XBAND.SCR), as on the XBAND discs the switchboard already runs from:
root `0` = XBAND LOADER.BIN (the IP's first read, 0x00280000), XBMAP.BIN, FLD_KNL.BIN, GHIP.BIN (the game's own IP
with the hook in its tail and its jsr to 0KRNL.BIN through the hook's RAM clear), GHINFO/{GAMEINFO.BIN, XBLIBNET.BIN},
XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT} and the game's files, still in the root (its GFS reads the root); GH/ holds
0KRNL.BIN alone (FLD_KNL loads the game directory's first file). mkdisc.py --mailbox 06003FFC --save
GUARDIAN_ON:002FC000:488 then puts the switchboard in XBAND.BIN. New files and the new root go after the last game
file; the postgap is rebuilt after them. Eleven 0KRNL.BIN literals and two of BUP_CHK.BIN's point at the hook and both
vblank-in handlers stop counting 0x0601D6B8. Never writes to SRC.
--plain keeps the stock boot and layout with the hook in the system IP's tail: for single-console probes.
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "bomberman"))
sys.path.insert(0, str(HERE.parent / "common"))
from mkdisc import SECTOR, USER, Track, link_or_copy, mode1_sector, parse_cue, records  # noqa: E402
from mkbomb import rewrite_file, symbols  # noqa: E402
import onlinesave  # noqa: E402

LIB = HERE.parent.parent / "lib"     # Sega's XBAND H2H library files; never committed
LIB_MD5 = {"LOADER.BIN": "24302e3f9f63a0dcf94ac76704d980e5"}
IP_BASE = 0x06002000
IP_SIZE = 0x2000
MAILBOX = 0x06003FF8              # session seed + START seed, written by the switchboard after it copies GHIP.BIN
HOOK_BASE = 0x06003320              # the IP code (0x060030E2) clears 0x060032BC-0x0600331B before its jsr
KRNL_BASE = 0x06004000
KRNL_MD5 = "ca391411fb206128c13a1840deaf06b3"
BUPCHK_MD5 = "5e78d7ec2e61de6f9fd7d8c70f44f4d8"
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xF98               # the AIP's jsr to the first-read address
POSTGAP = 150
GAME_DIR, INFO_DIR = "GH", "GHINFO"
GAME_ID = 0x00474801
TITLE = "GUARDIAN HEROES"

LITS = (                          # (literal, stock value, hook symbol)
    (0x06007374, 0x060155C2, "_hook_getper"),   # SBL per-get, from the vblank-out pad read 0x060072F4
    (0x060043B4, 0x0600731A, "_hook_step"),     # the pad step, from the gameplay vblank-in handler 0x060042DA
    (0x06004110, 0x06012330, "_hook_srand"),    # srand(RTC) at boot, 0x06004094
    (0x0600447C, 0x06009124, "_hook_ovl"),      # file load in the overlay dispatcher 0x0600443C
    (0x06009384, 0x06012B94, "_hook_nwfread"),  # GFS_NwFread in the background read 0x06009262
    (0x0600439C, 0x060042DA, "_hook_vbi"),      # the gameplay vblank-in handler, as 0x060042B0 installs it
    (0x060043A0, 0x0600432E, "_hook_vbo"),      # the gameplay vblank-out handler
    (0x06009E68, 0x06000358, "_hook_bup_init_ptr"),     # BUP_Init's vector, in the save's Read 0x06009DCC
    (0x06009E74, 0x06000354, "_hook_bup_tbl"),          # the BUP table's, there
    (0x06009FD0, 0x06000358, "_hook_bup_init_ptr"),     # and in its Write 0x06009E40
    (0x06009FE4, 0x06000354, "_hook_bup_tbl"),
)
BUPCHK_LITS = ((0x168, 0x06000358, "_hook_bup_init_ptr"), (0x178, 0x06000354, "_hook_bup_tbl"))
                                                # BUP_CHK.BIN (file offsets): its device check, before the Read
BUPCHK_SIZE = 0x1508                            # the hook's .text2 follows (hook_ovl copies it from 0x06061508)
TEXT2 = 0x06002E00
DEMO_MD5 = "7524d341fc89933414d9948adf7a903e"
DEMO_LITS = ((0x53C, 0x0600731A, "_hook_step"),)    # DEMO.BIN (file offset): the pad step in its vblank-in
VBL_ADDS = (0x060041AC, 0x060042E0)             # `add #1,r3` on 0x0601D6B8 in both vblank-in handlers: the hook counts
SAVE_NAME, RETAIL_SAVE = b"GUARDIAN_ON", b"GUARDIAN_HE"
SAVE_NAME_AT = 0x0601D5F0                       # the save's name, for BUP_CHK.BIN's boot check and 0KRNL's Read/Write
FRESH_FILL = tuple((a, b"\x25\x40", b"\x25\xE0") for a in (0x06004B60, 0x06004B68, 0x06004B6E, 0x06004B88,
                                                         0x06004B90, 0x06004BA0)) + \
    ((0x06004B52, b"\x21\x40", b"\x21\xE0"),)
                                                # the fresh save's roster, versus stages, endings seen and option tier:
                                                # mov.b r4 (0) -> r14 (1)
OVERLAY_BASE = 0x06060000
UNLOCK_READS = {                                # (md5, [(address, stock, new)]): a lock byte read becomes mov #1
    "VSTART.BIN": ("b07a3d3f9540287c33c222103f60e33c",          # the versus stage select's left and right steps
                   [(0x06064946, b"\x60\xC0", b"\xE0\x01"), (0x06064970, b"\x60\xC0", b"\xE0\x01")]),
    "OPTION.BIN": ("c6bdea38e80638ffa0e2ba793b569008",          # the option tier an ending unlocks (0x0601D7CE)
                   [(0x060607F8, b"\x61\x30", b"\xE1\x01")]),
}


def dir_record(name, lba, size, is_dir, date):
    ident = name.encode() if name in ("\x00", "\x01") else (name + ("" if is_dir else ";1")).encode()
    n = 33 + len(ident)
    n += n & 1
    rec = bytearray(n)
    rec[0] = n
    rec[2:10] = struct.pack("<I", lba) + struct.pack(">I", lba)
    rec[10:18] = struct.pack("<I", size) + struct.pack(">I", size)
    rec[18:25] = date
    rec[25] = 2 if is_dir else 0
    rec[28:32] = struct.pack("<H", 1) + struct.pack(">H", 1)
    rec[32] = len(ident)
    rec[33:33 + len(ident)] = ident
    return bytes(rec)


def iso_key(name):
    base, _, ext = name.partition(".")
    return base.encode().ljust(32, b" "), ext.encode().ljust(32, b" ")


def path_table(entries, big):
    """entries: (name, lba, parent number) in path-table order."""
    out = bytearray()
    for name, lba, parent in entries:
        ident = name.encode()
        out += bytes([len(ident), 0]) + struct.pack(">I" if big else "<I", lba) + \
            struct.pack(">H" if big else "<H", parent) + ident + (b"\x00" if len(ident) & 1 else b"")
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="GH6")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="stock boot with the hook, no XBAND layout")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    pvd = bytearray(t1.user(16))
    root_lba, root_size = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, root_lba, root_size))
    if any(r[4] for r in recs if r[1] not in (".", "..")):
        raise SystemExit("the source root has directories; this layout expects the flat stock disc")
    date = bytes(t1.user(root_lba)[18:25])

    krec = next(r for r in recs if r[1] == "0KRNL.BIN")
    if krec[0] != 2:
        raise SystemExit("0KRNL.BIN is not the root's first file: FLD_KNL loads the game directory's first file")
    krnl = bytearray(t1.extent(*krec[2:4]))
    if hashlib.md5(krnl).hexdigest() != KRNL_MD5:
        raise SystemExit("0KRNL.BIN is not the MK-81035 V1.002 one this patch was written for")
    if mode1_sector(krec[2], t1.user(krec[2])) != bytes(t1.data[krec[2] * SECTOR:(krec[2] + 1) * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    # The hook: in GHIP.BIN's tail (what the switchboard and the LOADER copy to 0x06002000), not the system area.
    sysip = bytearray(b"".join(t1.user(n) for n in range(IP_SIZE // USER)))
    if struct.unpack(">I", sysip[0xE0:0xE4])[0] != IP_SIZE or struct.unpack(">I", sysip[IP_FIRST_READ:IP_FIRST_READ + 4])[0] != KRNL_BASE:
        raise SystemExit("IP size / first-read address are not the ones this patch was written for")
    if struct.unpack(">I", sysip[IP_JUMP_LIT:IP_JUMP_LIT + 4])[0] != KRNL_BASE:
        raise SystemExit("IP code does not jump through %X" % IP_JUMP_LIT)
    ghip = bytearray(sysip)
    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    if sym["_hook_getper"] != HOOK_BASE or sym["_hook_end"] > MAILBOX:
        raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
    hook, text2 = hook[:sym["_hook_end"] - HOOK_BASE], hook[sym["_hook_end"] - HOOK_BASE:]
    if sym["_text2"] != TEXT2 or len(text2) != sym["_text2_end"] - TEXT2:
        raise SystemExit("hook .text2 is not at %08X" % TEXT2)
    if any(ghip[HOOK_BASE - IP_BASE:]):
        raise SystemExit("IP tail is not empty")
    ghip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    ghip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_boot"])     # the AIP's jsr to 0KRNL.BIN
    if a.plain:
        sysip[:] = ghip
    else:
        for off in (IP_FIRST_READ, IP_JUMP_LIT):
            sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)
    for n in range(IP_SIZE // USER):
        t1.write_user(n, bytes(sysip[n * USER:(n + 1) * USER]))

    for lit, old, name in LITS:
        off = lit - KRNL_BASE
        if struct.unpack(">I", krnl[off:off + 4])[0] != old:
            raise SystemExit("literal at %08X is not %08X" % (lit, old))
        krnl[off:off + 4] = struct.pack(">I", sym[name])
    for at in VBL_ADDS:
        off = at - KRNL_BASE
        if krnl[off:off + 2] != b"\x73\x01":
            raise SystemExit("%08X is not add #1,r3" % at)
        krnl[off + 1] = 0
    onlinesave.rename(krnl, SAVE_NAME_AT - KRNL_BASE, RETAIL_SAVE, SAVE_NAME)
    onlinesave.poke(krnl, [(a - KRNL_BASE, old, new) for a, old, new in FRESH_FILL])
    rewrite_file(t1, krec, bytes(krnl))
    for name, (md5, edits) in UNLOCK_READS.items():
        orec = next(r for r in recs if r[1] == name)
        ovl = bytearray(t1.extent(*orec[2:4]))
        if hashlib.md5(ovl).hexdigest() != md5:
            raise SystemExit("%s is not the MK-81035 V1.002 one this patch was written for" % name)
        onlinesave.poke(ovl, [(a - OVERLAY_BASE, old, new) for a, old, new in edits])
        rewrite_file(t1, orec, bytes(ovl))
    brec = next(r for r in recs if r[1] == "BUP_CHK.BIN")
    bupchk = bytearray(t1.extent(*brec[2:4]))
    if hashlib.md5(bupchk).hexdigest() != BUPCHK_MD5:
        raise SystemExit("BUP_CHK.BIN is not the MK-81035 V1.002 one this patch was written for")
    for off, old, name in BUPCHK_LITS:
        if struct.unpack(">I", bupchk[off:off + 4])[0] != old:
            raise SystemExit("BUP_CHK.BIN +%X is not %08X" % (off, old))
        bupchk[off:off + 4] = struct.pack(">I", sym[name])
    if len(bupchk) != BUPCHK_SIZE:
        raise SystemExit("BUP_CHK.BIN is not %X bytes" % BUPCHK_SIZE)
    rewrite_file(t1, brec, bytes(bupchk) + text2)
    drec = next(r for r in recs if r[1] == "DEMO.BIN")
    demo = bytearray(t1.extent(*drec[2:4]))
    if hashlib.md5(demo).hexdigest() != DEMO_MD5:
        raise SystemExit("DEMO.BIN is not the MK-81035 V1.002 one this patch was written for")
    for off, old, name in DEMO_LITS:
        if struct.unpack(">I", demo[off:off + 4])[0] != old:
            raise SystemExit("DEMO.BIN +%X is not %08X" % (off, old))
        demo[off:off + 4] = struct.pack(">I", sym[name])
    rewrite_file(t1, drec, bytes(demo))
    if a.plain:
        out = Path(a.outdir)
        out.mkdir(parents=True, exist_ok=True)
        t1_name = "%s (Track 01).bin" % a.name
        (out / t1_name).write_bytes(t1.data)
        for f in files[1:]:
            if not (out / f).exists():
                link_or_copy(src_cue.parent / f, out / f)
        (out / ("%s.cue" % a.name)).write_text(src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1))
        print("plain        hook %d bytes at %08X in the system IP, jsr -> %08X" % (len(hook), HOOK_BASE, sym["_hook_boot"]))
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
    for off, s in ((0xC8, "GHIP.BIN"), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
        info[off:off + 16] = s.encode().ljust(16, b"\x00")

    # New sectors go after the last game file, in the old postgap's place; a fresh postgap follows them.
    last = max(r[2] + max(1, -(-r[3] // USER)) for r in recs if r[1] not in (".", ".."))
    old_end = len(t1.data) // SECTOR
    if any(any(t1.user(n)) for n in range(last, old_end)):
        raise SystemExit("sectors after the last file are not empty")
    nxt = [last]

    def alloc(nbytes):
        lba = nxt[0]
        nxt[0] += max(1, -(-nbytes // USER))
        return lba

    content = {}

    def put(data):
        lba = alloc(len(data))
        content[lba] = data
        return lba

    root_secs = -(-(root_size + 8 * 48) // USER)
    root_new = alloc(root_secs * USER)
    info_dir = alloc(USER)
    xb_dir = alloc(USER)
    files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), ("GHIP.BIN", bytes(ghip)),
                  ("XBMAP.BIN", bytes(xbmap))]
    files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
    files_xb = [("DRAMDB.BIN", blobs["DRAMDB.BIN"]), ("XBAND.BIN", blobs["XBAND.BIN"]), ("XBAND.DAT", blobs["XBAND.DAT"])]
    where = {}
    for name, data in files_root + files_info + files_xb:
        where[name] = (put(data), len(data))

    def pack(self_lba, size, parent_lba, parent_size, recs_raw):
        """Directory records in sectors (none straddles a boundary), `.` and `..` first."""
        out = bytearray()
        for r in [dir_record("\x00", self_lba, size, True, date), dir_record("\x01", parent_lba, parent_size, True, date)] + recs_raw:
            if len(out) % USER + len(r) > USER:
                out += bytes(-len(out) % USER)
            out += r
        if len(out) > size:
            raise SystemExit("directory needs %d bytes, has %d" % (len(out), size))
        return bytes(out) + bytes(size - len(out))

    # GFS in this game reads the root (it predates the DDS boot-directory field), so every game file stays there and
    # GH/ holds only 0KRNL.BIN, the first file FLD_KNL loads. Records share extents; game files keep their names.
    raw = {}
    for r in recs:
        if r[1] not in (".", ".."):
            sec = t1.user(r[5])
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])
    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, USER, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    # The XBAND entries go first, out of ISO order: the CD block's directory reads see 254 records at a time and the
    # LOADER looks for XBAND in the first batch only. Game files keep their stock order behind them.
    stock = [r[1] for r in recs if r[1] not in (".", "..")]
    order = sorted([n for n in raw if n not in stock], key=iso_key) + stock
    root_bytes = root_secs * USER
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order])
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])
    gh_dir = pack(root_lba, USER, root_new, root_bytes, [raw["0KRNL.BIN"]])

    # Path tables: root, then its three directories by name.
    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER:
        raise SystemExit("path table does not fit one sector")

    end = nxt[0]
    data = bytearray(t1.data[:last * SECTOR])
    data += bytes((end + POSTGAP - last) * SECTOR)
    t1.data = data
    for k in range(-(-root_size // USER)):
        t1.write_user(root_lba + k, gh_dir if k == 0 else bytes(USER))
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
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    cue_text = src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src_cue.parent / f, out / f)
    (out / ("%s.cue" % a.name)).write_text(cue_text)

    from mkdisc import find
    check = Track(out / t1_name)
    p = check.user(16)
    croot = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
    first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
    assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
    gh = find(check, *croot, GAME_DIR)
    assert next(r for r in records(check, gh[2], gh[3]) if r[1] not in (".", ".."))[1] == "0KRNL.BIN"
    assert check.extent(*find(check, gh[2], gh[3], "0KRNL.BIN")[2:4]) == bytes(krnl), "verify failed (krnl)"
    assert check.extent(*find(check, *croot, "GHIP.BIN")[2:4]) == bytes(ghip), "verify failed (GHIP.BIN)"
    assert check.extent(*find(check, *croot, "BUP_CHK.BIN")[2:4]) == bytes(bupchk) + text2, "verify failed (BUP_CHK.BIN)"
    assert check.extent(*find(check, *croot, "DEMO.BIN")[2:4]) == bytes(demo), "verify failed (DEMO.BIN)"
    print("GHIP.BIN     hook %d bytes at %08X (to %08X), mailbox %08X, AIP jsr %08X -> %08X" % (
        len(hook), HOOK_BASE, sym["_hook_end"], MAILBOX, KRNL_BASE, sym["_hook_boot"]))
    for lit, old, name in LITS:
        print("0KRNL.BIN    literal %08X: %08X -> %08X (%s)" % (lit, old, sym[name], name[1:]))
    for off, old, name in BUPCHK_LITS:
        print("BUP_CHK.BIN  literal +%X: %08X -> %08X (%s)" % (off, old, sym[name], name[1:]))
    print("0KRNL.BIN    add #1 -> add #0 at %s" % " ".join("%08X" % x for x in VBL_ADDS))
    print("save         %s (retail %s); the fresh save unlocked at %s" % (
        SAVE_NAME.decode(), RETAIL_SAVE.decode(), " ".join("%08X" % e[0] for e in FRESH_FILL)))
    for name, (_, edits) in UNLOCK_READS.items():
        print("%-12s unlock read -> mov #1 at %s" % (name, " ".join("%08X" % e[0] for e in edits)))
    print("layout       root at %d, %d new sectors from %d, track %d -> %d sectors" % (root_new, end - last, last, old_end, end + POSTGAP))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
