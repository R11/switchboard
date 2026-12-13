#!/usr/bin/env python3
"""Build Death Tank Zwei (DUKE/BONUS.BIN on Duke Nukem 3D (USA)) as its own XBAND disc, with the lockstep hook.

  mkdt.py SRC.cue OUTDIR [--hook build/hook.bin] [--name SBTANK] [--lib DIR] [--plain] [--no-hook]

A new, small Track 01 (ISO9660) holds only Death Tank: root `0` = XBAND LOADER.BIN (the IP's first read and its jsr
literal 0xE28 now 0x00280000), FLD_KNL.BIN, TANKIP.BIN (Duke's IP, 0x2000 bytes, first read 0x06004000, the hook in
its tail and its jsr through hook_boot), XBMAP.BIN, TANKINFO/{GAMEINFO.BIN, XBLIBNET.BIN}, XBAND/{XBAND.BIN,
DRAMDB.BIN, XBAND.DAT} and TANK/{BONUS.BIN, BONUS.DAT, BONUS2.DAT} (BONUS.BIN first: FLD_KNL loads the game
directory's first file; the game's GFS reads the boot directory). Duke and its unlock are not on the disc; the audio
tracks stay (a round starts only once track 21 plays). mkdisc.py --mailbox 06003FFC then puts the switchboard in
XBAND.BIN. --plain: the system IP is TANKIP.BIN and the root holds the game's three files (a stock-like boot for
one-console probes); --no-hook: TANKIP.BIN enters the game directly. Never writes to SRC.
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

IP_BASE = 0x06002000
IP_SIZE = 0x2000
MAILBOX = 0x06003FF8
HOOK_BASE = 0x06002E40
GAME_BASE = 0x06004000
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xE28               # the IP's code ends `jmp` through this literal (the first read's address)
IP_SIZE_FIELD = 0xE0
POSTGAP = 150
GAME_DIR, INFO_DIR = "TANK", "TANKINFO"
GAME_ID = 0x0044540A
TITLE = "DEATH TANK ZWEI"
FILES_MD5 = {"BONUS.BIN": "bc10816032c43dc65f393bfa45c6ceac", "BONUS.DAT": "8f3948a1a539fdbd2c5274d1cf8bbd5b",
             "BONUS2.DAT": "d86b64d8cfb783999026cec13b994146"}
DUKEIP_MD5 = "eb188d9c33d31116fe7d2fcf57c9530b"
GAME_FILES = ("BONUS.BIN", "BONUS.DAT", "BONUS2.DAT")
SAVE_NAME, RETAIL_SAVE = b"DEATHTNK_ON", b"_DEATHTANK_"   # mkdisc.py --save DEATHTNK_ON:060FE000:C80
SAVE_NAME_AT = 0x06018AC0         # the one name string: the save writer's and the boot's Read and Delete
LITS = (                          # (literal, stock value, hook symbol)
    (0x06004368, 0x06004020, "_hook_vbo"),           # the vblank-out's call of the pad read
    (0x06004174, 0x06026910, "_hook_getper"),        # the pad read's SBL per-get
    (0x0600C6F4, 0x06018DFC, "_hook_title"),         # main's call of the title, after the boot's loads
    (0x060191B4, 0x060175F8, "_hook_title_cd"),      # the title's CD status read
    (0x06018BA0, 0x06000354, "_hook_bup_tbl"),       # the BIOS backup RAM table, in the save module
    (0x06018D10, 0x06000354, "_hook_bup_tbl"),
    (0x06018D04, 0x06000358, "_hook_bup_init_ptr"),  # BUP_Init
    (0x06018DA0, 0x06000358, "_hook_bup_init_ptr"),
)
WAIT = 0x06025DD0                 # the frame wait: its first 12 bytes become mov.l @(4,pc),r0; jmp @r0; nop; nop; .long
WAIT_STOCK = bytes.fromhex("2fe6d10961122118" "8d0a6ef3")


class Image:
    """A fresh Mode 1 track, filled sector by sector."""

    def __init__(self):
        self.secs = {}
        self.next = 0

    def alloc(self, nbytes):
        lba = self.next
        self.next += max(1, -(-nbytes // USER))
        return lba

    def put(self, lba, data):
        data = data + bytes(-len(data) % USER)
        for k in range(max(1, len(data) // USER)):
            self.secs[lba + k] = data[k * USER:(k + 1) * USER] if data else bytes(USER)

    def bytes(self, total):
        return b"".join(mode1_sector(n, self.secs.get(n, bytes(USER))) for n in range(total))


def pack_dir(self_lba, size, parent_lba, parent_size, recs_raw, date):
    out = bytearray()
    for r in [dir_record("\x00", self_lba, size, True, date), dir_record("\x01", parent_lba, parent_size, True, date)] + \
            recs_raw:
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
    ap.add_argument("--name", default="SBTANK")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="the game boots from the system IP, no XBAND layout")
    ap.add_argument("--no-hook", action="store_true", help="the IP enters the game directly (no hook)")
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    pvd = bytearray(t1.user(16))
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    date = bytes(t1.user(root[0])[18:25])
    duke = find(t1, *root, "DUKE")
    game = {}
    for n in GAME_FILES:
        r = find(t1, duke[2], duke[3], n)
        game[n] = bytearray(t1.extent(r[2], r[3]))
        if hashlib.md5(game[n]).hexdigest() != FILES_MD5[n]:
            raise SystemExit("DUKE/%s is not the Duke Nukem 3D (USA) V1.018 one this patch was written for" % n)
    dukeip = t1.extent(*find(t1, *root, "DUKEIP.BIN")[2:4])
    if hashlib.md5(dukeip).hexdigest() != DUKEIP_MD5:
        raise SystemExit("DUKEIP.BIN is not the one this patch was written for")
    if mode1_sector(16, t1.user(16)) != bytes(t1.data[16 * SECTOR:17 * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    tip = bytearray(dukeip) + bytes(IP_SIZE - len(dukeip))
    if struct.unpack(">I", tip[IP_FIRST_READ:IP_FIRST_READ + 4])[0] != 0x0600A300 or \
            struct.unpack(">I", tip[IP_JUMP_LIT:IP_JUMP_LIT + 4])[0] != 0x0600A300:
        raise SystemExit("DUKEIP.BIN's first read / jmp literal are not the ones this patch was written for")
    tip[IP_FIRST_READ:IP_FIRST_READ + 4] = struct.pack(">I", GAME_BASE)
    tip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", GAME_BASE)
    tip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    onlinesave.rename(game["BONUS.BIN"], SAVE_NAME_AT - GAME_BASE, RETAIL_SAVE, SAVE_NAME)
    hook = sym = None
    if not a.no_hook:
        hook = Path(a.hook).read_bytes()
        sym = symbols(Path(a.hook).with_suffix(".sym"))
        if sym["_hook_boot"] < HOOK_BASE or sym["_hook_end"] > MAILBOX or sym["_bss_end"] > IP_BASE + 0xC00:
            raise SystemExit("hook does not sit in the IP tail (%08X-%08X)" % (HOOK_BASE, sym["_hook_end"]))
        tip[HOOK_BASE - IP_BASE:HOOK_BASE - IP_BASE + len(hook)] = hook
        tip[IP_JUMP_LIT:IP_JUMP_LIT + 4] = struct.pack(">I", sym["_hook_boot"])
        bonus = game["BONUS.BIN"]
        for addr, stock, name in LITS:
            off = addr - GAME_BASE
            if struct.unpack(">I", bonus[off:off + 4])[0] != stock:
                raise SystemExit("BONUS.BIN literal %08X does not hold %08X" % (addr, stock))
            bonus[off:off + 4] = struct.pack(">I", sym[name])
        off = WAIT - GAME_BASE
        if bytes(bonus[off:off + 12]) != WAIT_STOCK:
            raise SystemExit("the frame wait at %08X is not the stock one" % WAIT)
        bonus[off:off + 12] = bytes.fromhex("d001402b00090009") + struct.pack(">I", sym["_hook_wait"])
    sysip = bytearray(b"".join(t1.user(n) for n in range(16)))
    if a.plain:
        sysip[:IP_SIZE] = tip
    else:
        for off in (IP_FIRST_READ, IP_JUMP_LIT):
            sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)

    lib = Path(a.lib)
    blobs = {}
    if not a.plain:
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
        for off, s in ((0xC8, "TANKIP.BIN"), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
            info[off:off + 16] = s.encode().ljust(16, b"\x00")

    img = Image()
    img.next = 18
    lpt, mpt = img.alloc(USER), img.alloc(USER)
    root_lba = img.alloc(USER)                      # XBAND LOADER.BIN finds XBAND/ only in the root's first sector
    where = {}

    def place(name, data):
        lba = img.alloc(len(data))
        img.put(lba, bytes(data))
        where[name] = (lba, len(data))

    if a.plain:
        for n in GAME_FILES:
            place(n, game[n])
        root_recs = [dir_record(n, where[n][0], where[n][1], False, date) for n in GAME_FILES]
        dirs = []
    else:
        tank_lba, info_lba, xb_lba = img.alloc(USER), img.alloc(USER), img.alloc(USER)
        files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), ("TANKIP.BIN", bytes(tip)),
                      ("XBMAP.BIN", bytes(xbmap))]
        files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
        files_xb = [("DRAMDB.BIN", blobs["DRAMDB.BIN"]), ("XBAND.BIN", blobs["XBAND.BIN"]),
                    ("XBAND.DAT", blobs["XBAND.DAT"])]
        for n, d in files_root + files_info + files_xb:
            place(n, d)
        for n in GAME_FILES:
            place(n, game[n])
        raw = {n: dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_root}
        raw[GAME_DIR] = dir_record(GAME_DIR, tank_lba, USER, True, date)
        raw[INFO_DIR] = dir_record(INFO_DIR, info_lba, USER, True, date)
        raw["XBAND"] = dir_record("XBAND", xb_lba, USER, True, date)
        root_recs = [raw["0"]] + [raw[n] for n in sorted((n for n in raw if n != "0"), key=iso_key)]

        def sub(lba, names):
            img.put(lba, pack_dir(lba, USER, root_lba, USER,
                                  [dir_record(n, where[n][0], where[n][1], False, date) for n in names], date))

        sub(tank_lba, GAME_FILES)
        sub(info_lba, [n for n, _ in files_info])
        sub(xb_lba, [n for n, _ in files_xb])
        dirs = sorted([(GAME_DIR, tank_lba), (INFO_DIR, info_lba), ("XBAND", xb_lba)])
    img.put(root_lba, pack_dir(root_lba, USER, root_lba, USER, root_recs, date))
    entries = [("\x00", root_lba, 1)] + [(n, lba, 1) for n, lba in dirs]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    img.put(lpt, ptl)
    img.put(mpt, ptm)

    end = img.next
    old_track = len(t1.data) // SECTOR
    space = struct.unpack("<I", pvd[80:84])[0] - old_track + end + POSTGAP
    pvd[80:88] = struct.pack("<I", space) + struct.pack(">I", space)
    pvd[132:140] = struct.pack("<I", len(ptl)) + struct.pack(">I", len(ptl))
    pvd[140:148] = struct.pack("<I", lpt) + bytes(4)
    pvd[148:156] = struct.pack(">I", mpt) + bytes(4)
    pvd[156:190] = dir_record("\x00", root_lba, USER, True, date)
    for n in range(16):
        img.put(n, bytes(sysip[n * USER:(n + 1) * USER]))
    img.put(16, bytes(pvd))
    img.put(17, t1.user(17))
    data = img.bytes(end + POSTGAP)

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
    first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
    if a.plain:
        assert check.extent(*first[2:4]) == bytes(game["BONUS.BIN"]), "verify failed (BONUS.BIN first)"
    else:
        assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
        tk = find(check, *croot, GAME_DIR)
        assert next(r for r in records(check, tk[2], tk[3]) if r[1] not in (".", ".."))[1] == "BONUS.BIN"
        assert check.extent(*find(check, *croot, "TANKIP.BIN")[2:4]) == bytes(tip), "verify failed (TANKIP.BIN)"
    if hook:
        print("TANKIP.BIN   hook %d bytes at %08X (to %08X), mailbox %08X, jmp %08X -> %08X" % (
            len(hook), HOOK_BASE, sym["_hook_end"], MAILBOX, GAME_BASE, sym["_hook_boot"]))
        for addr, stock, name in LITS:
            print("BONUS.BIN    literal %08X: %08X -> %08X (%s)" % (addr, stock, sym[name], name[1:]))
        print("BONUS.BIN    frame wait %08X -> %08X" % (WAIT, sym["_hook_wait"]))
    print("save         %s (retail %s)" % (SAVE_NAME.decode(), RETAIL_SAVE.decode()))
    print("layout       %s, %d sectors" % ("plain" if a.plain else "XBAND", end + POSTGAP))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(data).hexdigest())


if __name__ == "__main__":
    main()
