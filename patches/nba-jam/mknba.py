#!/usr/bin/env python3
"""Build NBA Jam Tournament Edition (USA) as an XBAND disc with the lockstep hook (2-4 players, a multitap's mode).

  mknba.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBNBA] [--lib DIR] [--plain]

The game's GFS reads the root from the PVD, so the root stays the root, rewritten in its own sector: `0` becomes XBAND
LOADER.BIN, and FLD_KNL.BIN, NBAIP.BIN, XBMAP.BIN, NBA/ (the game binary, the stock `0`'s extent), NBAINFO/ and XBAND/
join the stock records. Every stock sector of Track 01 stays; the new files follow the last data sector, so the track
grows and the audio tracks and the root's CDDA1-7 records move by as many sectors. NBAIP.BIN is the game's IP at
0x2000 bytes with the hook in its tail and its jump through hook_boot; the game binary is patched in place.
mkdisc.py --mailbox 06003FFC then puts the switchboard in XBAND.BIN. --plain: the stock layout, the hook in the system
IP (one-console probes). Never writes to SRC.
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
from mkdisc import SECTOR, USER, Track, find, link_or_copy, parse_cue, records  # noqa: E402
from mkcue import mode1_sector  # noqa: E402
from mkbomb import symbols  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402

T1_MD5 = "0b0d85c3ede75eb4409619d3af26368f"
GAME_MD5 = "b9baa0b52cb2df32d16157b6f664f013"
IP_BASE = 0x06002000
IP_SIZE = 0x2000
MAILBOX = 0x06003FF8
HOOK_BASE = 0x06002F10
GAME_BASE = 0x06010000
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_SIZE_FIELD = 0xE0
IP_JUMP_LIT = 0xF08               # the IP's code ends `jmp` through this literal (the game's entry 0x0604A910)
POSTGAP = 150
GAME_DIR, INFO_DIR, GAME_FILE = "NBA", "NBAINFO", "NBA.BIN"
GAME_ID = 0x004E420A
TITLE = "NBA JAM TE"
LITS = (                          # (literal, stock value, hook symbol)
    (0x06017A3C, 0x06018894, "_hook_latch"),         # frame end A's call of the pad latch
    (0x0603F1DC, 0x06018894, "_hook_latch"),         # frame end B's
    (0x06019C80, 0x06019AD4, "_hook_vbi"),           # the vblank-in's INTBACK parse
    (0x060158C4, 0x06000358, "_hook_bup_init_ptr"),  # BUP_Init, in the save module (read, then write)
    (0x06015AAC, 0x06000358, "_hook_bup_init_ptr"),
    (0x060158D4, 0x06000354, "_hook_bup_tbl"),       # the BIOS backup RAM table
    (0x06015ABC, 0x06000354, "_hook_bup_tbl"),
)


def u32(b, off):
    return struct.unpack(">I", b[off:off + 4])[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBNBA")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock layout, the hook in the system IP")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    if hashlib.md5(t1.data).hexdigest() != T1_MD5:
        raise SystemExit("Track 01 is not the NBA Jam TE (USA) T-8102H V1.000 one this patch was written for")
    old_track = len(t1.data) // SECTOR
    pvd = bytearray(t1.user(16))
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, *root))
    if root[1] != USER:
        raise SystemExit("the root is not one sector")
    date = bytes(t1.user(root[0])[18:25])
    grec = next(r for r in recs if r[1] == "0")
    game = bytearray(t1.extent(*grec[2:4]))
    if hashlib.md5(game).hexdigest() != GAME_MD5:
        raise SystemExit("`0` is not the game binary this patch was written for")
    if mode1_sector(16, t1.user(16)) != bytes(t1.data[16 * SECTOR:17 * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    if sym["_hook_latch"] != HOOK_BASE or sym["_hook_end"] > MAILBOX or sym["_bss_end"] > 0x06002800:
        raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
    for addr, stock, name in LITS:
        off = addr - GAME_BASE
        if u32(game, off) != stock:
            raise SystemExit("`0` literal %08X does not hold %08X" % (addr, stock))
        game[off:off + 4] = struct.pack(">I", sym[name])

    sysip = bytearray(b"".join(t1.user(n) for n in range(16)))
    if u32(sysip, IP_FIRST_READ) != GAME_BASE or u32(sysip, IP_JUMP_LIT) != 0x0604A910 or \
            u32(sysip, IP_SIZE_FIELD) != 0xF0C:
        raise SystemExit("the IP's first read / jump / size are not the ones this patch was written for")
    nip = bytearray(sysip[:IP_SIZE])
    if any(nip[0xF0C:]):
        raise SystemExit("IP tail is not empty")
    nip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    nip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_boot"])
    nip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    if a.plain:
        sysip[:IP_SIZE] = nip
    else:
        for off in (IP_FIRST_READ, IP_JUMP_LIT):
            sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)

    out_secs = {}                                   # lba -> user data (2048), on top of the stock track

    def put(lba, data):
        data = bytes(data) + bytes(-len(data) % USER)
        for k in range(max(1, len(data) // USER)):
            out_secs[lba + k] = data[k * USER:(k + 1) * USER]

    put(grec[2], game)
    for n in range(16):
        put(n, sysip[n * USER:(n + 1) * USER])
    delta = moved = 0

    if a.plain:
        end = old_track
    else:
        lib = Path(a.lib)
        blobs = {}
        for f in ("LOADER.BIN", "FLD_KNL.BIN", "XBLIBUS.BIN", "XBAND.BIN", "DRAMDB.BIN", "XBAND.DAT", "GAMEINFO.BIN",
                  "XBMAP.BIN"):
            blobs[f] = (lib / f).read_bytes()
            if f in LIB_MD5 and hashlib.md5(blobs[f]).hexdigest() != LIB_MD5[f]:
                raise SystemExit("%s is not the XBAND %s this was tested with" % (lib / f, f))
        xbmap = bytearray(68)
        xbmap[0:4] = blobs["XBMAP.BIN"][0:4]
        for k, s in enumerate((GAME_DIR, INFO_DIR, "GAMEINFO.BIN")):
            xbmap[4 + 16 * k:4 + 16 * k + len(s)] = s.encode()
        info = bytearray(blobs["GAMEINFO.BIN"])
        info[0:4] = struct.pack(">I", GAME_ID)
        info[8:72] = TITLE.encode().ljust(64, b"\x00")
        info[0x48:0xC8] = bytes(0x80)
        for off, s in ((0xC8, "NBAIP.BIN"), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
            info[off:off + 16] = s.encode().ljust(16, b"\x00")

        def last(lba, size):
            m = 0
            for r in records(t1, lba, size):
                if r[1] in (".", ".."):
                    continue
                if r[4]:
                    m = max(m, last(r[2], r[3]))
                elif r[2] < old_track:
                    m = max(m, r[2] + -(-r[3] // USER))
            return m
        used = last(*root)
        if any(any(t1.user(k)) for k in range(used, old_track)):
            raise SystemExit("Track 01 has data after its last file")
        nxt = [used]

        def alloc(nbytes):
            lba = nxt[0]
            nxt[0] += max(1, -(-nbytes // USER))
            return lba

        game_lba, info_lba, xb_lba = alloc(USER), alloc(USER), alloc(USER)
        where = {}
        files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), ("NBAIP.BIN", bytes(nip)),
                      ("XBMAP.BIN", bytes(xbmap))]
        files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
        files_xb = [("DRAMDB.BIN", blobs["DRAMDB.BIN"]), ("XBAND.BIN", blobs["XBAND.BIN"]),
                    ("XBAND.DAT", blobs["XBAND.DAT"])]
        for n, d in files_root + files_info + files_xb:
            lba = alloc(len(d))
            put(lba, d)
            where[n] = (lba, len(d))
        end = nxt[0]
        delta = end + POSTGAP - old_track

        # The root keeps its stock records (CDDA1-7, past Track 01, moved), loses `0` to NBA/ and gains XBAND's.
        raw_root = t1.extent(*root)
        rr = {}
        for r in recs:
            if r[1] in (".", "..", "0"):
                continue
            o = (r[5] - root[0]) * USER + r[6]
            rec = bytearray(raw_root[o:o + raw_root[o]])
            if not r[4] and r[2] >= old_track:
                rec[2:10] = struct.pack("<I", r[2] + delta) + struct.pack(">I", r[2] + delta)
                moved += 1
            rr[r[1]] = bytes(rec)
        for n, _ in files_root[1:]:
            rr[n] = dir_record(n, where[n][0], where[n][1], False, date)
        for n, lba in ((GAME_DIR, game_lba), (INFO_DIR, info_lba), ("XBAND", xb_lba)):
            rr[n] = dir_record(n, lba, USER, True, date)
        root_recs = [dir_record("0", where["0"][0], where["0"][1], False, date)] + [rr[n] for n in sorted(rr, key=iso_key)]

        def pack_dir(self_lba, size, recs_raw, head=None):
            out = bytearray(head or b"")
            if head is None:
                for rec in (dir_record("\x00", self_lba, size, True, date),
                            dir_record("\x01", root[0], root[1], True, date)):
                    out += rec
            for rec in recs_raw:
                if len(out) % USER + len(rec) > USER:
                    out += bytes(-len(out) % USER)
                out += rec
            if len(out) > size:
                raise SystemExit("directory needs %d bytes, has %d" % (len(out), size))
            return bytes(out) + bytes(size - len(out))

        dots = b"".join(bytes(raw_root[(r[5] - root[0]) * USER + r[6]:][:raw_root[(r[5] - root[0]) * USER + r[6]]])
                        for r in recs[:2])
        put(root[0], pack_dir(root[0], USER, root_recs, dots))
        put(game_lba, pack_dir(game_lba, USER, [dir_record(GAME_FILE, grec[2], grec[3], False, date)]))
        put(info_lba, pack_dir(info_lba, USER,
                               [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info]))
        put(xb_lba, pack_dir(xb_lba, USER, [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb]))
        stock_dirs = [(r[1], r[2]) for r in recs if r[4] and r[1] not in (".", "..")]
        dirs = sorted(stock_dirs + [(GAME_DIR, game_lba), (INFO_DIR, info_lba), ("XBAND", xb_lba)])
        entries = [("\x00", root[0], 1)] + [(n, lba, 1) for n, lba in dirs]
        ptl, ptm = path_table(entries, False), path_table(entries, True)
        lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
        if len(ptl) > USER:
            raise SystemExit("path table over a sector")
        put(lpt, ptl)
        put(mpt, ptm)
        space = struct.unpack("<I", pvd[80:84])[0] + delta
        pvd[80:88] = struct.pack("<I", space) + struct.pack(">I", space)
        pvd[132:140] = struct.pack("<I", len(ptl)) + struct.pack(">I", len(ptl))
        put(16, pvd)
        end += POSTGAP

    total = max(end, old_track)
    data = bytearray(t1.data[:old_track * SECTOR]) + bytearray((total - old_track) * SECTOR)
    for lba, user in out_secs.items():
        data[lba * SECTOR:(lba + 1) * SECTOR] = mode1_sector(lba, user)
    for lba in range(old_track, total):
        if lba not in out_secs:
            data[lba * SECTOR:(lba + 1) * SECTOR] = mode1_sector(lba, bytes(USER))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    (out / t1_name).write_bytes(data)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src_cue.parent / f, out / f)
    (out / ("%s.cue" % a.name)).write_text(src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1))

    check = Track(out / t1_name)
    p = check.user(16)
    croot = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
    if a.plain:
        assert check.extent(*find(check, *croot, "0")[2:4]) == bytes(game), "verify failed (0)"
    else:
        names = [r[1] for r in records(check, croot[0], USER)]
        assert names[2] == "0" and check.extent(*find(check, *croot, "0")[2:4]) == blobs["LOADER.BIN"], "LOADER first"
        assert "XBAND" in names, "XBAND/ in the root's first sector"
        g = find(check, *croot, GAME_DIR)
        gfirst = next(r for r in records(check, g[2], g[3]) if r[1] not in (".", ".."))
        assert gfirst[1] == GAME_FILE and check.extent(*gfirst[2:4]) == bytes(game), "verify failed (NBA/NBA.BIN)"
        assert check.extent(*find(check, *croot, "NBAIP.BIN")[2:4]) == bytes(nip), "verify failed (NBAIP.BIN)"
        assert find(check, *croot, "CDDA1")[2] == find(t1, *root, "CDDA1")[2] + delta
        for r in recs:
            if r[1] not in (".", "..", "0") and not r[4] and r[2] < old_track:
                assert find(check, *croot, r[1])[2:4] == r[2:4], r[1]
        print("root         %d records, %d bytes; %d past Track 01 moved by %d sectors" % (
            len(names), sum(len(x) for x in root_recs) + len(dots), moved, delta))
    print("NBAIP.BIN    hook %d bytes at %08X (to %08X), mailbox %08X, jmp -> %08X" % (
        len(hook), HOOK_BASE, sym["_hook_end"], MAILBOX, sym["_hook_boot"]))
    for addr, stock, name in LITS:
        print("0            literal %08X: %08X -> %08X (%s)" % (addr, stock, sym[name], name[1:]))
    print("layout       %s, %d sectors" % ("plain" if a.plain else "XBAND", total))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(data).hexdigest())


if __name__ == "__main__":
    main()
