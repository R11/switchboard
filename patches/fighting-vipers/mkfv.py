#!/usr/bin/env python3
"""Build a copy of Fighting Vipers (USA) laid out the way Sega's H2H library boots a game, with the network pad hook.

  mkfv.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBFV] [--lib DIR] [--plain]

mkfm.py's layout (Sega's H2H XBAND.SCR): root `0` = XBAND LOADER.BIN (the IP's first read and its jmp literal 0xE28
now 0x00280000), XBMAP.BIN, FLD_KNL.BIN, FVIP.BIN (the game's IP, its first 0x2000 bytes, with the hook in its tail
and its jmp to AAFV.BIN through hook_boot), FVINFO/{GAMEINFO.BIN, XBLIBNET.BIN}, XBAND/{XBAND.BIN, DRAMDB.BIN,
XBAND.DAT}; the game's 180 files stay in the root and are listed again in FV/ (the stock root's sectors, AAFV.BIN
first: FLD_KNL loads the game directory's first file), so the game finds them whichever directory its GFS reads.
mkdisc.py --mailbox 06003FFC --save FVIPER_ON:002FC000:C10 then puts the switchboard in XBAND.BIN.
--plain keeps the stock boot (the system IP loads AAFV.BIN itself) with the hook in the system IP's tail: a
disc for single-console probes with no modem; the hook then plays as the stock game.
Never writes to SRC.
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
from mkbomb import rewrite_file, symbols  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
import onlinesave  # noqa: E402

IP_BASE = 0x06002000
IP_SIZE = 0x2000                  # FMIP.BIN: the IP's code ends at 0xE2B; the header says 0x8000, all zero past it
MAILBOX = 0x06003FF8
HOOK_BASE = 0x06002E40
GAME_BASE = 0x06004000
GAME_MD5 = "748be22aa0b78ca23ef05ff3da6a93da"     # AAFV.BIN
GAME_FILE = "AAFV.BIN"
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xE28               # the IP's code ends `jmp` through this literal (AAFV.BIN's entry)
POSTGAP = 150
GAME_DIR, INFO_DIR, IP_FILE = "FV", "FVINFO", "FVIP.BIN"
GAME_ID = 0x00465601
TITLE = "FIGHTING VIPERS"

LITS = (                          # (literal, stock value, hook symbol), in AAFV.BIN
    (0x060226B8, 0x0602BA24, "_hook_pad"),          # the main loop's pad update
    (0x0605F3B0, 0x06028D08, "_hook_title_init"),   # the state table: the title's init
    (0x06030570, 0x06000358, "_hook_bup_init_ptr"),  # BUP_Init, at boot
) + tuple((a, 0x06000354, "_hook_bup_tbl") for a in (   # the BIOS backup RAM table, in the save module and a menu
    0x060306D4, 0x060308B8, 0x06030A7C, 0x06030DA8, 0x06030E10, 0x06030E6C, 0x06030F7C, 0x06030FE8, 0x06031044,
    0x06031098, 0x06031730, 0x0603DBD0))
# What hook.c's patch() changes in a session, with the stock values it puts back (test_mkfv checks hook.c's tables):
# the disc must hold them, in AAFV.BIN or SELEPROG.BIN (at 0x05C78000 from boot on).
SELEPROG, SELEPROG_BASE = "SELEPROG.BIN", 0x05C78000
SESSION_WORDS = ((0x06029112, 0x8B17), (0x060228F2, 0x6441), (0x060228F0, 0xD406), (0x06057C38, 0xB064),
                 (0x0603109E, 0x6110), (0x0603109C, 0xD10B))
SESSION_LITS = tuple((a, 0x060FFC22) for a in (
    0x0601E0A8, 0x0601F570, 0x0601F63C, 0x0602475C, 0x060247D4, 0x0602ED20, 0x06035808, 0x06035AC8, 0x06035C1C,
    0x06036450, 0x060386DC, 0x0603A7E8, 0x060402D0, 0x06042A58,
    0x05C780A4, 0x05C78CD4, 0x05C79888, 0x05C7993C, 0x05C7996C)) + tuple((a, 0x06058C18) for a in (
        0x0602BA70, 0x0602BAD8, 0x0603A138, 0x0603E054, 0x0603ECDC, 0x06042EF4, 0x05C79C24, 0x05C79DC8)) + (
    (0x06037A4C, 0x060956C8), (0x06037A58, 0x060956C8))
SAVE_STAGE, SAVE_MAX = 0x002FC000, 0xC10           # mkdisc.py --save FVIPER_ON:002FC000:C10; hook.c SAVE_STAGE
SAVE_NAME, RETAIL_SAVE = b"FVIPER_ON", b"FVIPER_MAST"
SAVE_NAME_AT = 0x0603049C                          # the save module's name string for the options and unlocks file
DEFAULT_FILE = "BACKUP.BIN"                        # loaded to 0x00200000 at boot: its first 0xC10 bytes are the save
UNLOCKS = (                       # BACKUP.BIN, the boot's save image before any read
    (0x080, bytes.fromhex("00FF"), bytes.fromhex("87FF")),           # fighters: + Mahler, bit 9, Kumachan, B.M.
    (0x048, bytes(4), (200).to_bytes(4, "big")),                     # the count Kumachan (50) and an option (200) need
    (0xAF0, bytes(2), (300).to_bytes(2, "big")),                     # the count another option needs (300)
)


def stock_words(game, seleprog):
    """Each SESSION_WORDS / SESSION_LITS address not holding its stock value (an empty list: the disc is right)."""
    bad = []
    for at, v in SESSION_WORDS + SESSION_LITS:
        blob, base = (seleprog, SELEPROG_BASE) if at < GAME_BASE else (game, GAME_BASE)
        n = 2 if (at, v) in SESSION_WORDS else 4
        if int.from_bytes(blob[at - base:at - base + n], "big") != v:
            bad.append(at)
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBFV")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="stock boot with the hook, no H2H layout")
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

    grec = find(t1, root_lba, root_size, GAME_FILE)
    game = bytearray(t1.extent(*grec[2:4]))
    if hashlib.md5(game).hexdigest() != GAME_MD5:
        raise SystemExit("AAFV.BIN is not the MK-81041 V2.000 one this patch was written for")
    seleprog = t1.extent(*find(t1, root_lba, root_size, SELEPROG)[2:4])
    if stock_words(game, seleprog):
        raise SystemExit("session patch sites do not hold their stock values: %s" %
                         " ".join("%08X" % a for a in stock_words(game, seleprog)))
    if mode1_sector(grec[2], t1.user(grec[2])) != bytes(t1.data[grec[2] * SECTOR:(grec[2] + 1) * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")
    onlinesave.rename(game, SAVE_NAME_AT - GAME_BASE, RETAIL_SAVE, SAVE_NAME)
    brec = find(t1, root_lba, root_size, DEFAULT_FILE)
    bup = bytearray(t1.extent(*brec[2:4]))
    onlinesave.poke(bup, UNLOCKS)
    rewrite_file(t1, brec, bytes(bup))

    sysip = bytearray(b"".join(t1.user(n) for n in range(IP_SIZE // USER)))
    if struct.unpack(">I", sysip[IP_FIRST_READ:IP_FIRST_READ + 4])[0] != GAME_BASE or \
            struct.unpack(">I", sysip[IP_JUMP_LIT:IP_JUMP_LIT + 4])[0] != GAME_BASE:
        raise SystemExit("IP first-read address / jmp literal are not the ones this patch was written for")
    fmip = bytearray(sysip)
    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    if sym["_hook_pad"] != HOOK_BASE or sym["_hook_end"] > MAILBOX:
        raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
    if any(fmip[HOOK_BASE - IP_BASE - 0x10:]):
        raise SystemExit("IP tail is not empty")
    fmip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    fmip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_boot"])
    if a.plain:
        sysip[:] = fmip
    else:
        for off in (IP_FIRST_READ, IP_JUMP_LIT):
            sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)
    for n in range(IP_SIZE // USER):
        t1.write_user(n, bytes(sysip[n * USER:(n + 1) * USER]))

    for lit, old, name in LITS:
        off = lit - GAME_BASE
        if struct.unpack(">I", game[off:off + 4])[0] != old:
            raise SystemExit("literal at %08X is not %08X" % (lit, old))
        game[off:off + 4] = struct.pack(">I", sym[name])
    rewrite_file(t1, grec, bytes(game))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    if a.plain:
        write_out(t1, src_cue, files, out, t1_name, a.name)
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
    for off, s in ((0xC8, IP_FILE), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
        info[off:off + 16] = s.encode().ljust(16, b"\x00")

    last = max(r[2] + max(1, -(-r[3] // USER)) for r in recs if r[1] not in (".", ".."))
    old_end = len(t1.data) // SECTOR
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

    root_secs = -(-(root_size + 8 * 48) // USER)
    root_new = alloc(root_secs * USER)
    info_dir = alloc(USER)
    xb_dir = alloc(USER)
    files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), (IP_FILE, bytes(fmip)),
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

    # Records of the game's files are copied as they are (they share extents).
    recs = list(records(t1, root_lba, root_size))
    raw = {}
    for r in recs:
        if r[1] not in (".", ".."):
            sec = t1.user(r[5])
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])
    stock = [r[1] for r in recs if r[1] not in (".", "..")]
    if stock[0] != GAME_FILE:
        raise SystemExit("%s is not the root's first file" % GAME_FILE)
    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, root_size, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    # `0` first (the BIOS boots the root's first file), the library's entries next (FLD_KNL opens FV/ by fid), then the
    # game's files; the game's GFS_Init table holds 256 records of the 187 here.
    order = ["0"] + sorted([n for n in raw if n not in stock and n != "0"], key=iso_key) + stock
    root_bytes = root_secs * USER
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order])
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])
    fm_dir = pack(root_lba, root_size, root_new, root_bytes, [raw[n] for n in stock])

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
    for k in range(root_size // USER):
        t1.write_user(root_lba + k, fm_dir[k * USER:(k + 1) * USER])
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
    fm = find(check, *croot, GAME_DIR)
    assert next(r for r in records(check, fm[2], fm[3]) if r[1] not in (".", ".."))[1] == GAME_FILE
    assert len([r for r in records(check, fm[2], fm[3]) if r[1] not in (".", "..")]) == len(stock), "verify failed (FV/)"
    assert check.extent(*find(check, fm[2], fm[3], GAME_FILE)[2:4]) == bytes(game), "verify failed (game)"
    assert check.extent(*find(check, *croot, GAME_FILE)[2:4]) == bytes(game), "verify failed (root game)"
    assert check.extent(*find(check, *croot, IP_FILE)[2:4]) == bytes(fmip), "verify failed (FVIP.BIN)"
    assert check.extent(*find(check, *croot, DEFAULT_FILE)[2:4]) == bytes(bup), "verify failed (BACKUP.BIN)"
    print("FVIP.BIN     hook %d bytes at %08X (bss to %08X), mailbox %08X, jmp %08X -> %08X" % (
        len(hook), HOOK_BASE, sym["_hook_end"], MAILBOX, GAME_BASE, sym["_hook_boot"]))
    for lit, old, name in LITS:
        print("AAFV.BIN     literal %08X: %08X -> %08X (%s)" % (lit, old, sym[name], name[1:]))
    print("save         %s (retail %s); BACKUP.BIN unlocked at %s" % (
        SAVE_NAME.decode(), RETAIL_SAVE.decode(), ", ".join("+%03X" % e[0] for e in UNLOCKS)))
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
