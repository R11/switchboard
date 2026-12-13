#!/usr/bin/env python3
"""Build Winter Heat (USA) as an XBAND disc with the lockstep hook (2-4 players from the multitap mode).

  mkwh.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBWH4] [--lib DIR] [--plain]

Track 01 keeps every stock sector in place; the stock root (1215 entries) becomes the game directory WH/, and after
the last data sector come a one-sector root (`0` = XBAND LOADER.BIN, FLD_KNL.BIN, WHIP.BIN, XBMAP.BIN, WH/, WHINFO/,
XBAND/), the path tables, WHINFO/{GAMEINFO.BIN, XBLIBNET.BIN} and XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT}. The
track grows, so the audio tracks and the WH/ records that point into them (BGM*, the event themes) move by as many
sectors. WHIP.BIN is the game's IP at 0x2000 bytes with the hook in its tail and the AIP's jump through hook_boot;
00EXEC.EXE (WH/'s first file: FLD_KNL loads it) is patched in place. mkdisc.py --mailbox 06003FFC then puts the
switchboard in XBAND.BIN. --plain: the stock layout, with the hook in the system IP (one-console probes). Never writes
to SRC.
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
from mkdisc import SECTOR, USER, Track, find, link_or_copy, parse_cue, records  # noqa: E402
from mkcue import mode1_sector  # noqa: E402
from mkbomb import symbols  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
import onlinesave  # noqa: E402

T1_MD5 = "3a10f37b8fec880a0981868242809b28"
EXE_MD5 = "402ec3902a283e084ac6f04398f57fb5"
IP_BASE = 0x06002000
IP_SIZE = 0x2000
MAILBOX = 0x06003FF8
HOOK_BASE = 0x06003640
SAVE_ADDR, SAVE_MAX = 0x06002D48, 0x8C8    # hook.c's session save, past Aether's stub (0x06002800-0x06002D47)
SAVE_NAME, RETAIL_SAVE = b"WINTERHT_ON", b"WINTER_HEAT"   # mkdisc.py --save WINTERHT_ON:002FC000:8C8
SAVE_NAME_AT = 0x0605242C         # the name the save code passes to BUP Read, Write and Dir
IGR_STUB_END = 0x06002D48
EXE_BASE = 0x06004000
TEXT2, TEXT2_MAX = 0x06018000, 0x06018D74      # 00EXEC.EXE's "SEGA" fill: no literal points into it
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_SIZE_FIELD = 0xE0
AIP_JUMP_LIT = 0xF7C              # the AIP ends `jsr` through *(this literal): the first-read field 0x060020F0
POSTGAP = 150
GAME_DIR, INFO_DIR = "WH", "WHINFO"
GAME_ID = 0x0057480A
TITLE = "WINTER HEAT 4P"
SYNCH = 0x06010796                # slSynch: its first 10 bytes become mov.l @(4,pc),r0; jmp @r0; nop; .long
SYNCH_STOCK = bytes.fromhex("4f22e000c0a8c0a6c612")
LITS = (                          # (literal, stock value, hook symbol)
    (0x0602559C, 0x060277EC, "_hook_vbl"),           # the game's SGL vblank callback, as it registers it
    (0x0601AA80, 0x06000358, "_hook_bup_init_ptr"),  # BUP_Init, in SBL's BUP wrapper
    (0x0601AA98, 0x06000354, "_hook_bup_tbl"),       # the BIOS backup RAM table, in the wrappers
    (0x0601AC40, 0x06000354, "_hook_bup_tbl"),
    (0x06028990, 0x06027112, "_hook_title"),         # the title's first call after its fade-in: lockstep starts
) + tuple((a, 0x0600FA6C, "_hook_per") for a in (0x06042DA0, 0x0604336C, 0x060437CC, 0x06043D38, 0x0604C840)) + \
    tuple((a, 0x0600FA64, "_hook_stat") for a in (0x06025E44, 0x06025FAC, 0x060268BC, 0x06049CBC, 0x06049DE8, 0x06049F10))
SESSION_LITS = (                  # literals the hook points elsewhere in a session (hook.c lits)
    (0x06027884, 0x06056D13), (0x06027894, 0x0604C774), (0x060278A0, 0x06061DC4), (0x060278A4, 0x06061DD0),
    (0x0602789C, 0x0603D6A6), (0x06027898, 0x06031F74), (0x06028BEC, 0x00100000), (0x06025340, 0x00090700),
)


def u32(b, off):
    return struct.unpack(">I", b[off:off + 4])[0]


def patch_exe(exe, hook, sym):
    """The hook's .text2 into the fill, slSynch's entry and the literals (both layouts)."""
    for addr, stock in SESSION_LITS:
        if u32(exe, addr - EXE_BASE) != stock:
            raise SystemExit("00EXEC.EXE literal %08X does not hold %08X" % (addr, stock))
    for addr, stock, name in LITS:
        off = addr - EXE_BASE
        if u32(exe, off) != stock:
            raise SystemExit("00EXEC.EXE literal %08X does not hold %08X" % (addr, stock))
        exe[off:off + 4] = struct.pack(">I", sym[name])
    off = SYNCH - EXE_BASE
    if bytes(exe[off:off + 10]) != SYNCH_STOCK:
        raise SystemExit("slSynch at %08X is not the stock one" % SYNCH)
    exe[off:off + 10] = bytes.fromhex("d001402b0009") + struct.pack(">I", sym["_hook_synch"])
    t2 = hook[sym["_hook_end"] - HOOK_BASE:]
    if sym["_text2"] != TEXT2 or sym["_text2_end"] > TEXT2_MAX or len(t2) != sym["_text2_end"] - TEXT2:
        raise SystemExit("hook .text2 does not fit the fill (%08X-%08X)" % (TEXT2, sym["_text2_end"]))
    off = TEXT2 - EXE_BASE
    if exe[off:off + len(t2)] != b"SEGA" * (len(t2) // 4) + b"SEGA"[:len(t2) % 4]:
        raise SystemExit("00EXEC.EXE at %08X is not the fill" % TEXT2)
    exe[off:off + len(t2)] = t2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBWH4")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock layout, the hook in the system IP")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    if hashlib.md5(t1.data).hexdigest() != T1_MD5:
        raise SystemExit("Track 01 is not the Winter Heat (USA) V1.001 one this patch was written for")
    old_track = len(t1.data) // SECTOR
    pvd = bytearray(t1.user(16))
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, *root))
    date = bytes(t1.user(root[0])[18:25])
    erec = next(r for r in recs if r[1] == "00EXEC.EXE")
    if erec[0] != 2:
        raise SystemExit("00EXEC.EXE is not the root's first file: FLD_KNL loads the game directory's first file")
    exe = bytearray(t1.extent(*erec[2:4]))
    if hashlib.md5(exe).hexdigest() != EXE_MD5:
        raise SystemExit("00EXEC.EXE is not the MK-81129 V1.001 one this patch was written for")
    if mode1_sector(16, t1.user(16)) != bytes(t1.data[16 * SECTOR:17 * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    if sym["_hook_synch"] != HOOK_BASE or sym["_hook_end"] > (0x06003E00 if "_MB_HARNESS" in sym else MAILBOX) or \
            sym["_bss_end"] > 0x06002800 or SAVE_ADDR < IGR_STUB_END or SAVE_ADDR + 8 + 36 + SAVE_MAX > HOOK_BASE:
        raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
    patch_exe(exe, hook, sym)
    onlinesave.rename(exe, SAVE_NAME_AT - EXE_BASE, RETAIL_SAVE, SAVE_NAME)

    sysip = bytearray(b"".join(t1.user(n) for n in range(16)))
    if u32(sysip, IP_FIRST_READ) != EXE_BASE or u32(sysip, AIP_JUMP_LIT) != IP_BASE + IP_FIRST_READ or \
            u32(sysip, IP_SIZE_FIELD) != 0x1400:
        raise SystemExit("the IP's first read / AIP jump / size are not the ones this patch was written for")
    whip = bytearray(sysip[:IP_SIZE])
    if any(whip[HOOK_BASE - IP_BASE:]):
        raise SystemExit("IP tail is not empty")
    tail = hook[:sym["_hook_end"] - HOOK_BASE]
    whip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(tail)] = tail
    whip[AIP_JUMP_LIT:AIP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_boot_ptr"])
    whip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    if a.plain:
        sysip[:IP_SIZE] = whip
    else:
        sysip[IP_FIRST_READ:IP_FIRST_READ + 4] = struct.pack(">I", LOADER_ADDR)

    out_secs = {}                                   # lba -> user data (2048), on top of the stock track

    def put(lba, data):
        data = bytes(data) + bytes(-len(data) % USER)
        for k in range(max(1, len(data) // USER)):
            out_secs[lba + k] = data[k * USER:(k + 1) * USER]

    put(erec[2], exe)
    for n in range(16):
        put(n, sysip[n * USER:(n + 1) * USER])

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
        for off, s in ((0xC8, "WHIP.BIN"), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
            info[off:off + 16] = s.encode().ljust(16, b"\x00")

        used = max(r[2] + -(-r[3] // USER) for r in recs if not r[4] and r[2] < old_track)
        staff = next(r for r in recs if r[1] == "STAFF")
        used = max(used, max(r[2] + -(-r[3] // USER) for r in records(t1, staff[2], staff[3]) if not r[4]))
        if any(any(t1.user(k)) for k in range(used, old_track)):
            raise SystemExit("Track 01 has data after its last file")
        nxt = [used]

        def alloc(nbytes):
            lba = nxt[0]
            nxt[0] += max(1, -(-nbytes // USER))
            return lba

        lpt, mpt, root_lba = alloc(USER), alloc(USER), alloc(USER)
        info_lba, xb_lba = alloc(USER), alloc(USER)
        where = {}
        files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), ("WHIP.BIN", bytes(whip)),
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

        # The stock root becomes WH/: its own records in place, "..": the new root, records past Track 01: moved.
        wh = bytearray(t1.extent(*root))
        moved = 0
        for r in records(t1, *root):
            o = (r[5] - root[0]) * USER + r[6]
            lba = r[2]
            if r[1] == "..":
                lba, size = root_lba, USER
                wh[o + 10:o + 18] = struct.pack("<I", size) + struct.pack(">I", size)
            elif not r[4] and r[2] >= old_track:
                lba = r[2] + delta
                moved += 1
            wh[o + 2:o + 10] = struct.pack("<I", lba) + struct.pack(">I", lba)
        put(root[0], wh)

        raw = {n: dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_root}
        raw[GAME_DIR] = dir_record(GAME_DIR, root[0], root[1], True, date)
        raw[INFO_DIR] = dir_record(INFO_DIR, info_lba, USER, True, date)
        raw["XBAND"] = dir_record("XBAND", xb_lba, USER, True, date)
        root_recs = [raw["0"]] + [raw[n] for n in sorted((n for n in raw if n != "0"), key=iso_key)]

        def pack_dir(self_lba, size, parent_lba, parent_size, recs_raw):
            out = bytearray()
            for rr in [dir_record("\x00", self_lba, size, True, date),
                       dir_record("\x01", parent_lba, parent_size, True, date)] + recs_raw:
                if len(out) % USER + len(rr) > USER:
                    out += bytes(-len(out) % USER)
                out += rr
            if len(out) > size:
                raise SystemExit("directory needs %d bytes, has %d" % (len(out), size))
            return bytes(out) + bytes(size - len(out))

        put(root_lba, pack_dir(root_lba, USER, root_lba, USER, root_recs))
        put(info_lba, pack_dir(info_lba, USER, root_lba, USER,
                               [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info]))
        put(xb_lba, pack_dir(xb_lba, USER, root_lba, USER,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb]))
        dirs = sorted([(GAME_DIR, root[0]), (INFO_DIR, info_lba), ("XBAND", xb_lba)])
        entries = [("\x00", root_lba, 1)] + [(n, lba, 1) for n, lba in dirs]
        entries.append(("STAFF", staff[2], 1 + 1 + [n for n, _ in dirs].index(GAME_DIR)))
        ptl, ptm = path_table(entries, False), path_table(entries, True)
        put(lpt, ptl)
        put(mpt, ptm)
        space = struct.unpack("<I", pvd[80:84])[0] + delta
        pvd[80:88] = struct.pack("<I", space) + struct.pack(">I", space)
        pvd[132:140] = struct.pack("<I", len(ptl)) + struct.pack(">I", len(ptl))
        pvd[140:148] = struct.pack("<I", lpt) + bytes(4)
        pvd[148:156] = struct.pack(">I", mpt) + bytes(4)
        pvd[156:190] = dir_record("\x00", root_lba, USER, True, date)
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
        assert check.extent(*find(check, *croot, "00EXEC.EXE")[2:4]) == bytes(exe), "verify failed (00EXEC.EXE)"
    else:
        first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
        assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
        g = find(check, *croot, GAME_DIR)
        gfirst = next(r for r in records(check, g[2], g[3]) if r[1] not in (".", ".."))
        assert gfirst[1] == "00EXEC.EXE" and check.extent(*gfirst[2:4]) == bytes(exe), "verify failed (WH/00EXEC.EXE)"
        assert check.extent(*find(check, *croot, "WHIP.BIN")[2:4]) == bytes(whip), "verify failed (WHIP.BIN)"
        bgm = find(check, g[2], g[3], "BGM1ONLY")
        assert bgm[2] == find(t1, *root, "BGM1ONLY")[2] + delta
        print("WH/          %d records past Track 01 moved by %d sectors" % (moved, delta))
    print("WHIP.BIN     hook %d bytes at %08X (to %08X), mailbox %08X, AIP jump -> %08X" % (
        len(tail), HOOK_BASE, sym["_hook_end"], MAILBOX, sym["_hook_boot"]))
    print("00EXEC.EXE   .text2 %d bytes at %08X; slSynch %08X -> %08X" % (
        sym["_text2_end"] - TEXT2, TEXT2, SYNCH, sym["_hook_synch"]))
    for addr, stock, name in LITS:
        print("00EXEC.EXE   literal %08X: %08X -> %08X (%s)" % (addr, stock, sym[name], name[1:]))
    print("save         %s (retail %s)" % (SAVE_NAME.decode(), RETAIL_SAVE.decode()))
    print("layout       %s, %d sectors" % ("plain" if a.plain else "XBAND", total))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(data).hexdigest())


if __name__ == "__main__":
    main()
