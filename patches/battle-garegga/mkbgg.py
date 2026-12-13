#!/usr/bin/env python3
"""Build Battle Garegga (Japan) as a lockstep disc with the co-op hook (two players, the shell's pad decode).

  mkbgg.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBGAREG] [--lib DIR] [--plain]

Track 01 keeps every stock sector in place; the stock root becomes the game directory GR/ (its CG/, OMAKE/, REP/ and
SND/ stay under it), and after the last data sector come the path tables, a one-sector root (`0` = LOADER.BIN,
FLD_KNL.BIN, GRIP.BIN, XBMAP.BIN, GR/, GRINFO/, XBAND/), GRINFO/{GAMEINFO.BIN, XBLIBNET.BIN} and XBAND/{XBAND.BIN,
DRAMDB.BIN, XBAND.DAT}. The track grows, so the audio tracks and the 32 GR/ records that point into them (BGM_*.DA,
BGM_*.ADA) move by as many sectors. GRIP.BIN is the game's IP grown to 0x2000 bytes with the hook at 0x06003200 and
its jmp to 00GR.BIN through hook_entry (which moves the body to low RAM); 00GR.BIN (GR/'s first file: FLD_KNL loads
it) is patched in place, its fresh save unlocked. mkdisc.py --mailbox 06003FFC --save GAREGGA_ON:002FC000:14D0 then puts the switchboard in XBAND.BIN.
--plain: the stock layout with the grown IP as the system IP (one-console probes, no modem). Never writes to SRC.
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

T1_MD5 = "b0c6d96fe425ac8468f9ea0eff44143d"
GAME_MD5 = "99a9e7ee30985008fd22417b9488af2c"
GAME_FILE = "00GR.BIN"
GAME_BASE = 0x06004000
IP_BASE = 0x06002000
IP_SIZE = 0x2000
IP_SIZE_FIELD, IP_SIZE_STOCK = 0xE0, 0x1180
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xFB8               # the IP's own boot code ends `jmp` through this literal (00GR.BIN's entry)
IP_WORK_END = 0x060031E6          # that code's work RAM (0x06003174-0x060031E5): the hook starts past it
HOOK_BASE = 0x06003200
MAILBOX = 0x06003FF8
BSS_BASE = 0x06002100
SAVE_ADDR, SAVE_MAX = 0x06002700, 0x14D0    # hook.c LS_SAVE_AT (the header) / LS_SAVE_MAX
SAVE_HEAD = 44                    # magic, len, own, BupDir: what the hook keeps at SAVE_ADDR
SAVE_STAGE = 0x002FC000                                             # mkdisc.py --save GAREGGA_ON:002FC000:14D0
BODY_LO, BODY_HI = 0x002FD800, 0x00300000  # the hook body's low RAM: past the boot logos and the option screens' work
AETHER_STUB = 0x06002800          # Aether's in-game-reset stub (to 0x06002D47): the header must end before it
SAVE_NAME, RETAIL_SAVE = b"GAREGGA_ON", b"B_GAREGGA__"
SAVE_NAME_AT = 0x0601BD18         # the BupDir the save code passes to BUP Read and Write
OPTIONS_DEFAULT = 0x06020424      # the fresh save's options (0x5D longs), copied to the image's +0x1330 (0x0601BED0)
UNLOCKS = (                       # (option index, stock, unlocked): the fresh save starts with every unlock
    (23, 0xFFFFFFFF, 0),          # BLAST CHIP: -1 shows ????? until a score-attack clear (0x06042940)
    (24, 0xFFFFFFFF, 0),          # WAIT CONTROL: until a clear with 89 set (0x060429A0)
    (88, 0, 0xFFFFFFFF),          # the title's input code (sequence 0x06040B9C), read at plane select (0x0602B940)
    (89, 0, 0xFFFFFFFF),          # a clear (0x06043D60): the title's SUPER PLAY entry
)
LOADER_ADDR = 0x00280000
POSTGAP = 150
GAME_DIR, INFO_DIR = "GR", "GRINFO"
IP_FILE = "GRIP.BIN"
GAME_ID = 0x00475201
TITLE = "BATTLE GAREGGA"
LITS = (                          # (literal in 00GR.BIN, stock value, hook symbol)
    (0x0601C71C, 0x0601CA54, "_hook_pad_entry"),    # 0x0601C690's call of the two-player read: the step
    (0x0601CAF0, 0x0601CB00, "_hook_rec"),          # the read's record conversion, both players
    (0x0601B300, 0x060292AC, "_hook_arcade_entry"),  # the shell's main loop entering the arcade program: lockstep starts
    (0x0600F608, 0x06000358, "_hook_bup_init_ptr"),  # BUP_Init, in the BUP wrapper
    (0x0600F654, 0x06000354, "_hook_bup_tbl"),       # the BIOS backup RAM table: Stat, Read, Write (with SetDate)
    (0x0600F66C, 0x06000354, "_hook_bup_tbl"),
    (0x0600F734, 0x06000354, "_hook_bup_tbl"),
)
SESSION_CODE = (                  # what hook.c's patch() changes in a session: (address, stock bytes)
    (0x0601C6E4, bytes.fromhex("0601ca14")),         # the A+B+C+Start reset check, called from 0x0601C690
    (0x0601BAF4, bytes.fromhex("0514")),             # the vblank wait's timing stir of the random pool
    (0x0602A100, bytes.fromhex("0601bc10")),         # the frame-time burner's missed-vblank byte
)


def u32(b, off):
    return struct.unpack(">I", b[off:off + 4])[0]


def unlock_edits():
    """onlinesave.poke edits for 00GR.BIN: the fresh save's options with every unlock set."""
    return [(OPTIONS_DEFAULT - GAME_BASE + 4 * i, struct.pack(">I", old), struct.pack(">I", new))
            for i, old, new in UNLOCKS]


def patch_game(game, sym):
    """00GR.BIN: the literals to the hook, the online save name, the fresh save unlocked; every stock value checked
    first."""
    if hashlib.md5(game).hexdigest() != GAME_MD5:
        raise SystemExit("00GR.BIN is not the T-10627G V1.000 one this patch was written for")
    for addr, stock in SESSION_CODE:
        if bytes(game[addr - GAME_BASE:addr - GAME_BASE + len(stock)]) != stock:
            raise SystemExit("00GR.BIN at %08X is not %s" % (addr, stock.hex()))
    for addr, stock, name in LITS:
        if u32(game, addr - GAME_BASE) != stock:
            raise SystemExit("00GR.BIN literal %08X does not hold %08X" % (addr, stock))
    for addr, _, name in LITS:
        game[addr - GAME_BASE:addr - GAME_BASE + 4] = struct.pack(">I", sym[name])
    onlinesave.rename(game, SAVE_NAME_AT - GAME_BASE, RETAIL_SAVE, SAVE_NAME)
    onlinesave.poke(game, unlock_edits())


def fresh_image(game):
    """The save image a console with no file builds and writes (0x0601BE28, then 0x0601BE80's sums): from game's own
    tables, so a patched 00GR.BIN gives the unlocked one. 0x14D0 bytes."""
    g = lambda a, n: bytes(game[a - GAME_BASE:a - GAME_BASE + n])  # noqa: E731
    img = bytearray(0x1500)
    img[4:11] = b"GAREGGA"
    o = 0x10
    for k in range(24):                                 # 4 x 6 score tables of 10 (0x0601BF3C), the date word 0
        t = u32(game, 0x0601BF8C + 4 * k - GAME_BASE)
        score, step = struct.unpack(">II", g(t, 8))
        w0, w1 = g(t + 8, 2), g(t + 10, 2)
        for _ in range(10):
            img[o:o + 12] = struct.pack(">I", score) + w0 + w0 + w1 + bytes(2)
            score, o = (score - step) & 0xFFFFFFFF, o + 12
    w0, w1 = g(0x0601BF88, 2), g(0x0601BF8A, 2)
    for _ in range(56):                                 # the score-attack tables of 3 (100000 down by 10000)
        score = 100000
        for _ in range(3):
            img[o:o + 12] = struct.pack(">I", score) + w0 + w0 + w1 + bytes(2)
            score, o = score - 10000, o + 12
    assert o == 0x1330
    img[0x1330:0x1330 + 0x5D * 4] = g(OPTIONS_DEFAULT, 0x5D * 4)
    s = sum(b - 256 if b & 0x80 else b for b in img[0x10:0x14C0]) & 0xFFFF     # mov.b: signed bytes
    img[2:4] = img[0x14CC:0x14CE] = struct.pack(">H", s)
    img[0:2] = img[0x14CE:0x14D0] = struct.pack(">H", 1)
    return bytes(img[:SAVE_MAX])


def loader_ip(sysip):
    """The system IP of the lockstep layout: its first read and its own jmp both go to LOADER.BIN."""
    for off in (IP_FIRST_READ, IP_JUMP_LIT):
        sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)


def grow_ip(sysip, hook, sym):
    """The IP at 0x2000 bytes: the hook in its tail, the jmp through hook_entry, the size field 0x2000."""
    if u32(sysip, IP_FIRST_READ) != GAME_BASE or u32(sysip, IP_JUMP_LIT) != GAME_BASE or \
            u32(sysip, IP_SIZE_FIELD) != IP_SIZE_STOCK:
        raise SystemExit("the IP's first read / jmp literal / size are not the ones this patch was written for")
    if sym["_hook_start"] != HOOK_BASE or sym["_hook_end"] > MAILBOX or HOOK_BASE < IP_WORK_END or \
            len(hook) != sym["_hook_end"] - HOOK_BASE or sym["_hook_entry"] != HOOK_BASE:
        raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
    if sym["_body_start"] < BODY_LO or sym["_body_end"] > BODY_HI:
        raise SystemExit("hook body is not in its low RAM (%08X-%08X)" % (sym["_body_start"], sym["_body_end"]))
    if sym["_bss_start"] < BSS_BASE or sym["_bss_end"] > SAVE_ADDR or SAVE_ADDR + SAVE_HEAD > AETHER_STUB or \
            SAVE_STAGE + SAVE_HEAD + SAVE_MAX > BODY_LO:
        raise SystemExit("hook bss / shared save overlap (%08X-%08X, save %08X)" % (
            sym["_bss_start"], sym["_bss_end"], SAVE_ADDR))
    ip = bytearray(sysip[:IP_SIZE])
    if any(ip[IP_SIZE_STOCK:]):
        raise SystemExit("IP tail is not empty")
    ip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    ip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_entry"])
    ip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    return ip


def walk(t1, lba, size, path=""):
    """Every directory under (lba, size): (path, lba, size), depth first, the directory itself first."""
    yield path, lba, size
    for r in records(t1, lba, size):
        if r[4] and r[1] not in (".", ".."):
            yield from walk(t1, r[2], r[3], path + "/" + r[1])


def tree_path_table(dirs):
    """dirs: (path, lba) with "" the root: ISO 9660 path-table entries (name, lba, parent number), by level, then
    parent number, then name."""
    order, num = [], {}
    by_depth = sorted(dirs, key=lambda d: d[0].count("/") if d[0] else 0)
    for depth in range(0, max(d[0].count("/") for d in dirs) + 1):
        level = [d for d in by_depth if (d[0].count("/") if d[0] else 0) == depth]
        level.sort(key=lambda d: (num.get(d[0].rsplit("/", 1)[0], 0), iso_key(d[0].rsplit("/", 1)[-1])))
        for p, lba in level:
            order.append((p, lba))
            num[p] = len(order)
    out = []
    for p, lba in order:
        if not p:
            out.append(("\x00", lba, 1))
        else:
            parent, name = p.rsplit("/", 1)
            out.append((name, lba, num[parent]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBGAREG")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock layout, the grown IP as the system IP")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    if hashlib.md5(t1.data).hexdigest() != T1_MD5:
        raise SystemExit("Track 01 is not the Battle Garegga (Japan) V1.000 one this patch was written for")
    if mode1_sector(16, t1.user(16)) != bytes(t1.data[16 * SECTOR:17 * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")
    old_track = len(t1.data) // SECTOR
    pvd = bytearray(t1.user(16))
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, *root))
    date = bytes(t1.user(root[0])[18:25])
    grec = next(r for r in recs if r[1] == GAME_FILE)
    if grec[0] != 2:
        raise SystemExit("00GR.BIN is not the root's first file: FLD_KNL loads the game directory's first file")
    game = bytearray(t1.extent(*grec[2:4]))

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    patch_game(game, sym)
    sysip = bytearray(b"".join(t1.user(n) for n in range(16)))
    grip = grow_ip(sysip, hook, sym)
    if a.plain:
        sysip[:IP_SIZE] = grip
    else:
        loader_ip(sysip)

    out_secs = {}                                   # lba -> user data (2048), on top of the stock track

    def put(lba, data):
        data = bytes(data) + bytes(-len(data) % USER)
        for k in range(max(1, len(data) // USER)):
            out_secs[lba + k] = data[k * USER:(k + 1) * USER]

    put(grec[2], game)
    for n in range(16):
        put(n, sysip[n * USER:(n + 1) * USER])

    tree = list(walk(t1, *root))
    moved, delta = 0, 0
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
        for off, s in ((0xC8, IP_FILE), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
            info[off:off + 16] = s.encode().ljust(16, b"\x00")

        used = 0
        for _, dlba, dsize in tree:
            used = max(used, dlba + -(-dsize // USER))
            for r in records(t1, dlba, dsize):
                if not r[4] and r[2] < old_track:
                    used = max(used, r[2] + -(-r[3] // USER))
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
        files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), (IP_FILE, bytes(grip)),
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

        # Every stock directory keeps its sectors; the stock root becomes GR/ (its "..": the new root), and records
        # past Track 01 (the CD-DA BGM files) move with the audio tracks.
        for path, dlba, dsize in tree:
            d = bytearray(t1.extent(dlba, dsize))
            for r in records(t1, dlba, dsize):
                o = (r[5] - dlba) * USER + r[6]
                lba, size = r[2], r[3]
                if not path and r[1] == "..":
                    lba, size = root_lba, USER
                elif not r[4] and r[2] >= old_track:
                    lba += delta
                    moved += 1
                else:
                    continue
                d[o + 2:o + 10] = struct.pack("<I", lba) + struct.pack(">I", lba)
                d[o + 10:o + 18] = struct.pack("<I", size) + struct.pack(">I", size)
            put(dlba, d)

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
        dirs = [("", root_lba), ("/" + INFO_DIR, info_lba), ("/XBAND", xb_lba)] + \
            [("/" + GAME_DIR + p, dlba) for p, dlba, _ in tree]
        entries = tree_path_table(dirs)
        ptl, ptm = path_table(entries, False), path_table(entries, True)
        if len(ptl) > USER:
            raise SystemExit("path table does not fit one sector")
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
        assert check.extent(*find(check, *croot, GAME_FILE)[2:4]) == bytes(game), "verify failed (00GR.BIN)"
        assert b"".join(check.user(n) for n in range(4)) == bytes(grip), "verify failed (system IP)"
    else:
        first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
        assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
        g = find(check, *croot, GAME_DIR)
        gfirst = next(r for r in records(check, g[2], g[3]) if r[1] not in (".", ".."))
        assert gfirst[1] == GAME_FILE and check.extent(*gfirst[2:4]) == bytes(game), "verify failed (GR/00GR.BIN)"
        assert check.extent(*find(check, *croot, IP_FILE)[2:4]) == bytes(grip), "verify failed (GRIP.BIN)"
        bgm = find(check, g[2], g[3], "BGM_01.DA")
        assert bgm[2] == find(t1, *root, "BGM_01.DA")[2] + delta
        print("GR/          %d records past Track 01 moved by %d sectors" % (moved, delta))
    print("%-12s hook %d bytes at %08X (to %08X; body %08X-%08X), bss %08X-%08X, save %08X, mailbox %08X, "
          "jmp -> %08X" % ("system IP" if a.plain else IP_FILE, len(hook), HOOK_BASE, sym["_hook_end"],
                           sym["_body_start"], sym["_body_end"], sym["_bss_start"], sym["_bss_end"], SAVE_ADDR, MAILBOX,
                           sym["_hook_entry"]))
    for addr, stock, name in LITS:
        print("00GR.BIN     literal %08X: %08X -> %08X (%s)" % (addr, stock, sym[name], name[1:]))
    print("save         %s (retail %s), fresh save unlocked (options %s)" % (
        SAVE_NAME.decode(), RETAIL_SAVE.decode(), ", ".join(str(i) for i, _, _ in UNLOCKS)))
    print("layout       %s, %d sectors" % ("plain" if a.plain else "lockstep", total))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(data).hexdigest())


if __name__ == "__main__":
    main()
