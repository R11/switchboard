#!/usr/bin/env python3
"""Build a copy of Die Hard Arcade (USA) laid out as an XBAND disc, with the network pad hook.

  mkdh.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBDHL] [--lib DIR] [--plain]

The layout is the one mkfm.py builds for Fighters Megamix (Sega's H2H XBAND.SCR): root `0` = XBAND LOADER.BIN (the
IP's first read and its jmp literal 0xE2C now 0x00280000), XBMAP.BIN, FLD_KNL.BIN, DHIP.BIN (the game's IP, 0x2000
bytes, with the hook in its tail and its jsr to 0.BIN through hook_boot), DHINFO/{GAMEINFO.BIN, XBLIBNET.BIN},
XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT}; the game's files stay in the root and are listed again in DH/ (0.BIN
first: FLD_KNL loads the game directory's first file). mkdisc.py --mailbox 06003FFC then puts the switchboard in
XBAND.BIN. --plain keeps the stock boot with the hook in the system IP's tail: for single-console probes with no
modem; the hook then plays as the stock game. Never writes to SRC.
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
from mkdisc import SECTOR, USER, Track, find, link_or_copy, mode1_sector, parse_cue, records  # noqa: E402
from mkbomb import rewrite_file, symbols  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402

IP_BASE = 0x06002000
IP_SIZE = 0x2000                  # DHIP.BIN: the IP's code ends at 0xE2F; the header's 0x1000 becomes 0x2000
MAILBOX = 0x06003FF8
HOOK_BASE = 0x06002E40
GAME_BASE = 0x06004000
GAME_MD5 = "a61f8d27fcf808efa87812f8c0878ebd"
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xE2C               # the IP's code ends `jsr` through this literal (0.BIN's entry)
IP_SIZE_FIELD = 0xE0
POSTGAP = 150
GAME_DIR, INFO_DIR = "DH", "DHINFO"
GAME_ID = 0x00444801
TITLE = "DIE HARD ARCADE 2P"
GAME_FILE = "0.BIN"
GFS_NDIR = 200                    # the game's GFS_LoadDir table (0x06009DAE)

REL = (                           # (offset literal, the address it is added to, stock target, hook symbol)
    (0x0602A028, 0x06029FC4, 0x060158C8, "_hook_vbo_pad"),   # the vblank-out's call of the pad read
    (0x0601597C, 0x060158E6, 0x0604F114, "_hook_getper"),    # the pad read's SBL per-get
)
WAIT = 0x06029E24                 # the frame wait: its first 12 bytes become mov.l @(4,pc),r0; jmp @r0; nop; nop; .long
WAIT_STOCK = bytes.fromhex("2fe6e500d215e301d4156753")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBDHL")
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

    grec = find(t1, root_lba, root_size, GAME_FILE)
    game = bytearray(t1.extent(*grec[2:4]))
    if hashlib.md5(game).hexdigest() != GAME_MD5:
        raise SystemExit("0.BIN is not the MK-81057 V1.001 one this patch was written for")
    if mode1_sector(grec[2], t1.user(grec[2])) != bytes(t1.data[grec[2] * SECTOR:(grec[2] + 1) * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    sysip = bytearray(b"".join(t1.user(n) for n in range(IP_SIZE // USER)))
    if struct.unpack(">I", sysip[IP_FIRST_READ:IP_FIRST_READ + 4])[0] != GAME_BASE or \
            struct.unpack(">I", sysip[IP_JUMP_LIT:IP_JUMP_LIT + 4])[0] != GAME_BASE:
        raise SystemExit("IP first-read address / jmp literal are not the ones this patch was written for")
    dhip = bytearray(sysip)
    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    if sym["_hook_wait"] != HOOK_BASE or sym["_hook_end"] > MAILBOX or sym["_bss_end"] > IP_BASE + 0x800:
        raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
    if any(dhip[HOOK_BASE - IP_BASE - 0x10:]):
        raise SystemExit("IP tail is not empty")
    dhip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    dhip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_boot"])
    dhip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    if a.plain:
        sysip[:] = dhip
    else:
        for off in (IP_FIRST_READ, IP_JUMP_LIT):
            sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)
    for n in range(IP_SIZE // USER):
        t1.write_user(n, bytes(sysip[n * USER:(n + 1) * USER]))

    for lit, pc4, old, name in REL:
        off = lit - GAME_BASE
        if (pc4 + struct.unpack(">i", game[off:off + 4])[0]) & 0xFFFFFFFF != old:
            raise SystemExit("bsrf literal at %08X does not reach %08X" % (lit, old))
        game[off:off + 4] = struct.pack(">i", sym[name] - pc4)
    off = WAIT - GAME_BASE
    if game[off:off + 12] != WAIT_STOCK:
        raise SystemExit("the frame wait at %08X is not the stock one" % WAIT)
    game[off:off + 12] = bytes.fromhex("d001402b00090009") + struct.pack(">I", sym["_hook_wait"])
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
    for off, s in ((0xC8, "DHIP.BIN"), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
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
    files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), ("DHIP.BIN", bytes(dhip)),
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

    # Records of the game's files are copied as they are (they share extents); 0.BIN's has its new size.
    recs = list(records(t1, root_lba, root_size))
    raw = {}
    for r in recs:
        if r[1] not in (".", ".."):
            sec = t1.user(r[5])
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])
    stock = [r[1] for r in recs if r[1] not in (".", "..")]
    if stock[0] != GAME_FILE:
        raise SystemExit("0.BIN is not the root's first file")
    if 3 + len(stock) > GFS_NDIR:
        raise SystemExit("the game's files would not all fit the game's directory table")
    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    game_bytes = -(-root_size // USER) * USER          # DH/ takes the stock root's extent, all of its sectors
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, game_bytes, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    # The game's GFS reads at most GFS_NDIR records, so its files follow `0` (which the BIOS boots: the root's first
    # file) and the XBAND entries come after them.
    order = ["0"] + stock + sorted([n for n in raw if n not in stock and n != "0"], key=iso_key)
    root_bytes = root_secs * USER
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order])
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])
    fm_dir = pack(root_lba, game_bytes, root_new, root_bytes, [raw[n] for n in stock])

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
    assert check.extent(*find(check, fm[2], fm[3], GAME_FILE)[2:4]) == bytes(game), "verify failed (game)"
    assert check.extent(*find(check, *croot, GAME_FILE)[2:4]) == bytes(game), "verify failed (root game)"
    assert check.extent(*find(check, *croot, "DHIP.BIN")[2:4]) == bytes(dhip), "verify failed (FMIP.BIN)"
    print("DHIP.BIN     hook %d bytes at %08X (to %08X), mailbox %08X, jmp %08X -> %08X" % (
        len(hook), HOOK_BASE, sym["_hook_end"], MAILBOX, GAME_BASE, sym["_hook_boot"]))
    for lit, pc4, old, name in REL:
        print("0.BIN        bsrf literal %08X: %08X -> %08X (%s)" % (lit, old, sym[name], name[1:]))
    print("0.BIN        frame wait %08X -> %08X" % (WAIT, sym["_hook_wait"]))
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
