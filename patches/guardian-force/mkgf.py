#!/usr/bin/env python3
"""Build Guardian Force (Japan) as a lockstep disc with the co-op hook (two players, the kernel's frame function).

  mkgf.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBGFORCE] [--lib DIR] [--plain]

Track 01 keeps every stock sector in place; the stock root becomes the game directory GF/, and after the last data
sector come the path tables, a one-sector root (`0` = LOADER.BIN, FLD_KNL.BIN, GFIP.BIN, XBMAP.BIN, GF/, GFINFO/,
XBAND/), GFINFO/{GAMEINFO.BIN, XBLIBNET.BIN} and XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT}. No record points past
Track 01 (the music is sequenced; track 2 is the data-disc warning), so only the audio track moves. GFIP.BIN is the
game's IP grown to 0x2000 bytes with the hook at 0x06003310 and its jsr to 0.BIN through hook_boot; 0.BIN (GF/'s first
file: FLD_KNL loads it) is stock; KERNEL.BIN is patched in place (it is reloaded at every return to the title, so the
literals live on the disc). mkdisc.py --mailbox 06003FFC --save GUARDF_ON:002FC000:1D0 then puts the switchboard in
XBAND.BIN. --plain: the stock layout with the grown IP as the system IP (one-console probes, no modem). Never writes to
SRC.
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
sys.path.insert(0, str(HERE.parent / "battle-garegga"))
sys.path.insert(0, str(HERE.parent / "common"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, parse_cue, records  # noqa: E402
from mkcue import mode1_sector  # noqa: E402
from mkbomb import symbols  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
from mkbgg import tree_path_table, walk  # noqa: E402
import onlinesave  # noqa: E402

T1_MD5 = "bcfc800d2697f324f4092d0f3c0b1286"
GAME_FILE, GAME_MD5 = "0.BIN", "f453e223e7014ebfb3c56dc66db95fd9"
KERNEL_FILE, KERNEL_MD5 = "KERNEL.BIN", "86247608642fc284b45d8140386500d6"
GAME_BASE = 0x06005000
KERNEL_BASE = 0x06016000
IP_BASE = 0x06002000
IP_SIZE = 0x2000
IP_SIZE_FIELD, IP_SIZE_STOCK = 0xE0, 0x1800
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xFB4               # the IP's own boot code ends `jsr` through this literal (0.BIN's entry)
IP_WORK_END = 0x06003308          # the IP's boot code, then 0.BIN, write the tail to here: the hook starts past it
HOOK_BASE = 0x06003310
MAILBOX = 0x06003FF8
BSS_BASE = 0x06002100
SAVE_ADDR, SAVE_MAX = 0x060025FC, 0x1D0      # hook.c LS_SAVE_AT / LS_SAVE_MAX
SAVE_HEAD = 44                    # magic, len, own, BupDir
SAVE_STAGE = 0x002FC000                                              # mkdisc.py --save GUARDF_ON:002FC000:1D0
AETHER_STUB = 0x06002800          # Aether's in-game-reset stub (to 0x06002D47): the save must end at it
SAVE_NAME, RETAIL_SAVE = b"GUARDF_ON", b"GUARD_FORCE"
SAVE_NAME_AT = 0x060489F0         # the BupDir name the kernel's save code copies (0x060489D8: the save's three parts)
SAVE_PARTS = ((0x0604C300, 4), (0x0604C334, 4), (0x0600406C, 0x1C8))  # 0x060489D8: the save's parts, in order
SCORE_DEFAULT, OPTIONS_DEFAULT = 0x06049718, 0x06049768   # 0x0602FB3C's sources for a fresh block (no save)
SBL_RECS = 0x0600E92C             # 0.BIN: SBL's init points its record pointer 0x0600E6F0 here (literal 0x0600E0B4)
LOADER_ADDR = 0x00280000
POSTGAP = 150
GAME_DIR, INFO_DIR = "GF", "GFINFO"
IP_FILE = "GFIP.BIN"
GAME_ID = 0x00475201
TITLE = "GUARDIAN FORCE"
LITS = (                          # (literal in KERNEL.BIN, stock value, hook symbol)
    (0x06016B68, 0x060108E6, "_hook_step"),         # the frame function's slSynch, before its latch: the step
    (0x06016930, 0x0601E0A8, "_hook_vbl_pad"),      # the vblank handler's pad read
    (0x06016934, 0x0602F1C4, "_hook_vbl_book"),     # ... its credits and coin pulses
    (0x06016944, 0x0601E884, "_hook_vbl_reset"),    # ... its A+B+C+Start check
    (0x0601C594, 0x06000358, "_hook_bup_init_ptr"),  # BUP_Init, in the backup init
    (0x0601C650, 0x06000354, "_hook_bup_tbl"),       # the BIOS backup RAM table: device scan, dir, save, load
    (0x0601C77C, 0x06000354, "_hook_bup_tbl"),
    (0x0601C854, 0x06000354, "_hook_bup_tbl"),
    (0x0601CA34, 0x06000354, "_hook_bup_tbl"),
    (0x0601CADC, 0x06000354, "_hook_bup_tbl"),
)
PER_LITS = (0x0601E14C, 0x0601E194, 0x0601E1C0)   # the kernel's reads of SBL's record pointer 0x0600E6F0 -> hook_per
SBL_PER = 0x0600E6F0


def u32(b, off):
    return struct.unpack(">I", b[off:off + 4])[0]


def patch_kernel(kernel, sym):
    """KERNEL.BIN: the literals to the hook, the online save name; every stock value checked first."""
    if hashlib.md5(kernel).hexdigest() != KERNEL_MD5:
        raise SystemExit("KERNEL.BIN is not the T-9905G V1.002 one this patch was written for")
    edits = [(a, s, sym[n]) for a, s, n in LITS] + [(a, SBL_PER, sym["_hook_per"]) for a in PER_LITS]
    for addr, stock, _ in edits:
        if u32(kernel, addr - KERNEL_BASE) != stock:
            raise SystemExit("KERNEL.BIN literal %08X does not hold %08X" % (addr, stock))
    for addr, _, new in edits:
        kernel[addr - KERNEL_BASE:addr - KERNEL_BASE + 4] = struct.pack(">I", new)
    onlinesave.rename(kernel, SAVE_NAME_AT - KERNEL_BASE, RETAIL_SAVE, SAVE_NAME)


def fresh_block(kernel):
    """The 0x1C8-byte block (0x0600406C) as 0x0602FB3C builds it with no save: the default table (10 entries of 8
    bytes) in each of five 88-byte tables, then the 16 option bytes at +0x1B8."""
    g = lambda a, n: bytes(kernel[a - KERNEL_BASE:a - KERNEL_BASE + n])  # noqa: E731
    b = bytearray(0x1C8)
    for t in range(5):
        b[88 * t:88 * t + 80] = g(SCORE_DEFAULT, 80)
    b[0x1B8:0x1C8] = g(OPTIONS_DEFAULT, 16)
    return bytes(b)


def save_image(block):
    """A save the kernel's load accepts (0x0601CA54): a byte sum of everything past +8 at +0 (0x0601C878), the
    version 1 at +4, then the block; 0x0601CB3C copies the three parts back to SAVE_PARTS."""
    body = bytes(block)
    return struct.pack(">II", sum(body) & 0xFFFFFFFF, 1) + body


def check_game(game):
    """0.BIN is stock: its SBL init points the record pointer at SBL_RECS (hook_boot's starting hook_per)."""
    if hashlib.md5(game).hexdigest() != GAME_MD5:
        raise SystemExit("0.BIN is not the T-9905G V1.002 one this patch was written for")
    if u32(game, 0x0600E0B4 - GAME_BASE) != SBL_RECS or u32(game, 0x0600E2C4 - GAME_BASE) != SBL_PER:
        raise SystemExit("0.BIN's SBL init is not the one hook_boot assumes")


def loader_ip(sysip):
    """The system IP of the lockstep layout: its first read and its own jmp both go to LOADER.BIN."""
    for off in (IP_FIRST_READ, IP_JUMP_LIT):
        sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)


def grow_ip(sysip, hook, sym):
    """The IP at 0x2000 bytes: the hook in its tail, the jsr through hook_boot, the size field 0x2000."""
    if u32(sysip, IP_FIRST_READ) != GAME_BASE or u32(sysip, IP_JUMP_LIT) != GAME_BASE or \
            u32(sysip, IP_SIZE_FIELD) != IP_SIZE_STOCK:
        raise SystemExit("the IP's first read / jsr literal / size are not the ones this patch was written for")
    if sym["_hook_start"] != HOOK_BASE or sym["_hook_end"] > MAILBOX or HOOK_BASE < IP_WORK_END or \
            len(hook) != sym["_hook_end"] - HOOK_BASE:
        raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
    if sym["_bss_start"] < BSS_BASE or sym["_bss_end"] > SAVE_ADDR or SAVE_ADDR + SAVE_HEAD + SAVE_MAX > AETHER_STUB:
        raise SystemExit("hook bss / shared save overlap (%08X-%08X, save %08X)" % (
            sym["_bss_start"], sym["_bss_end"], SAVE_ADDR))
    ip = bytearray(sysip[:IP_SIZE])
    if any(ip[IP_SIZE_STOCK:]):
        raise SystemExit("IP tail is not empty")
    if any(ip[IP_WORK_END - IP_BASE:IP_SIZE_STOCK]):
        raise SystemExit("IP has bytes past its boot code's work RAM")
    ip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
    ip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_boot"])
    ip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    return ip


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="SBGFORCE")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the stock layout, the grown IP as the system IP")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    if hashlib.md5(t1.data).hexdigest() != T1_MD5:
        raise SystemExit("Track 01 is not the Guardian Force (Japan) V1.002 one this patch was written for")
    if mode1_sector(16, t1.user(16)) != bytes(t1.data[16 * SECTOR:17 * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")
    old_track = len(t1.data) // SECTOR
    pvd = bytearray(t1.user(16))
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, *root))
    date = bytes(t1.user(root[0])[18:25])
    grec = next(r for r in recs if r[1] == GAME_FILE)
    if grec[0] != 2:
        raise SystemExit("0.BIN is not the root's first file: FLD_KNL loads the game directory's first file")
    check_game(t1.extent(*grec[2:4]))
    krec = next(r for r in recs if r[1] == KERNEL_FILE)
    kernel = bytearray(t1.extent(*krec[2:4]))

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    patch_kernel(kernel, sym)
    sysip = bytearray(b"".join(t1.user(n) for n in range(16)))
    gfip = grow_ip(sysip, hook, sym)
    if a.plain:
        sysip[:IP_SIZE] = gfip
    else:
        loader_ip(sysip)

    out_secs = {}                                   # lba -> user data (2048), on top of the stock track

    def put(lba, data):
        data = bytes(data) + bytes(-len(data) % USER)
        for k in range(max(1, len(data) // USER)):
            out_secs[lba + k] = data[k * USER:(k + 1) * USER]

    put(krec[2], kernel)
    for n in range(16):
        put(n, sysip[n * USER:(n + 1) * USER])

    tree = list(walk(t1, *root))
    for _, dlba, dsize in tree:
        for r in records(t1, dlba, dsize):
            if not r[4] and r[2] >= old_track:
                raise SystemExit("%s points past Track 01: this layout moves the audio" % r[1])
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
                if not r[4]:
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
        files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), (IP_FILE, bytes(gfip)),
                      ("XBMAP.BIN", bytes(xbmap))]
        files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
        files_xb = [("DRAMDB.BIN", blobs["DRAMDB.BIN"]), ("XBAND.BIN", blobs["XBAND.BIN"]),
                    ("XBAND.DAT", blobs["XBAND.DAT"])]
        for n, d in files_root + files_info + files_xb:
            lba = alloc(len(d))
            put(lba, d)
            where[n] = (lba, len(d))
        end = nxt[0]

        # Every stock directory keeps its sectors; the stock root becomes GF/ (its "..": the new root).
        rd = bytearray(t1.extent(*root))
        for r in records(t1, *root):
            if r[1] == "..":
                o = (r[5] - root[0]) * USER + r[6]
                rd[o + 2:o + 10] = struct.pack("<I", root_lba) + struct.pack(">I", root_lba)
                rd[o + 10:o + 18] = struct.pack("<I", USER) + struct.pack(">I", USER)
        put(root[0], rd)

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
        space = struct.unpack("<I", pvd[80:84])[0] + (end + POSTGAP - old_track)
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
        assert check.extent(*find(check, *croot, KERNEL_FILE)[2:4]) == bytes(kernel), "verify failed (KERNEL.BIN)"
        assert b"".join(check.user(n) for n in range(4)) == bytes(gfip), "verify failed (system IP)"
    else:
        first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
        assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
        g = find(check, *croot, GAME_DIR)
        gfirst = next(r for r in records(check, g[2], g[3]) if r[1] not in (".", ".."))
        assert gfirst[1] == GAME_FILE and check.extent(*gfirst[2:4]) == t1.extent(*grec[2:4]), "verify (GF/0.BIN)"
        assert check.extent(*find(check, g[2], g[3], KERNEL_FILE)[2:4]) == bytes(kernel), "verify (GF/KERNEL.BIN)"
        assert check.extent(*find(check, *croot, IP_FILE)[2:4]) == bytes(gfip), "verify failed (GFIP.BIN)"
    print("%-12s hook %d bytes at %08X (to %08X), bss %08X-%08X, save %08X, mailbox %08X, jsr -> %08X" % (
        "system IP" if a.plain else IP_FILE, len(hook), HOOK_BASE, sym["_hook_end"], sym["_bss_start"],
        sym["_bss_end"], SAVE_ADDR, MAILBOX, sym["_hook_boot"]))
    for addr, stock, name in LITS:
        print("KERNEL.BIN   literal %08X: %08X -> %08X (%s)" % (addr, stock, sym[name], name[1:]))
    for addr in PER_LITS:
        print("KERNEL.BIN   literal %08X: %08X -> %08X (hook_per)" % (addr, SBL_PER, sym["_hook_per"]))
    print("save         %s (retail %s)" % (SAVE_NAME.decode(), RETAIL_SAVE.decode()))
    print("layout       %s, %d sectors" % ("plain" if a.plain else "lockstep", total))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(data).hexdigest())


if __name__ == "__main__":
    main()
