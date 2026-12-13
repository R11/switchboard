#!/usr/bin/env python3
"""mk3dd.py: the Three Dirty Dwarves 3P online disc from the retail disc, Three Dirty Dwarves (USA) T-30401H V1.011 as
Redump has it (Track 01 md5 14aad12cee42a5d1119cf3c8560e7d3a). No XBAND build is needed or taken.

  mk3dd.py RETAIL.cue OUTDIR --lib DIR [--hook build/hook.bin] [--name SBTDD3]   (mkonline.py SBTDD3 runs it, then
                                                                                mkdisc.py)

The game's code changes are the user's Three Dirty Dwarves XBAND port's (val12) hook sites, on the retail files: 46
pool words (SITES) of 0BOOT.DAT, LOGO.OVL, DUKSEGA.BIN and STAGE2/7/10/13/14.OVL, each checked against its retail
word, and the online save's name in LOGO.OVL (3DWARVES_ON). The layout is Sega's H2H one, from the retail files and
lib/'s: root `0` = XBAND LOADER.BIN, FLD_KNL.BIN, TDDIP.BIN, XBMAP.BIN, GAMEINFO/{GAMEINFO.BIN, XBLIBNET.BIN},
XBAND/{DRAMDB.BIN, XBAND.BIN, XBAND.DAT}, and TDD/ (the game directory: the retail root's own sectors, with its 19
directories and every retail file at its retail LBA but 0BOOT.DAT, which moves past the last file and carries the hook
image (.text and .data of build/hook.bin) after it). The seven other patched files keep their LBAs and sizes.
TDDIP.BIN is the retail IP with hook_boot (.text2) in its zero tail and the AIP's jmp literal (IP+0xE48) on it:
hook_boot copies the image to 0x060FC100, zeroes the RAM val12's stub left zero and enters 0BOOT. The boot IP
(sectors 0-15): the retail header with area JTUBKAEL and a jump to the LOADER (every region boots). GAMEINFO's title
is THREE DIRTY DWARVES 3P (the helper and Aether take a game's rules by title). mkdisc.py then puts the switchboard in
XBAND/XBAND.BIN (--mailbox 060FC0FC --save 3DWARVES_ON:060FC000:10). New sectors go after the last retail file, with a
fresh postgap. Every changed sector gets fresh EDC/ECC; the audio tracks are linked or copied. Never writes to the
source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
sys.path.insert(0, str(HERE.parent / "common"))
import mkdisc  # noqa: E402
from mkdisc import SECTOR, USER, Track, link_or_copy, mode1_sector, parse_cue, records, track01_md5  # noqa: E402,F401
from mkgh import dir_record, iso_key, path_table  # noqa: E402
import onlinesave  # noqa: E402

RETAIL_MD5 = "14aad12cee42a5d1119cf3c8560e7d3a"     # Redump Three Dirty Dwarves (USA), Track 01
BOOT_MD5 = "77b65382a708c5f6814fda1a4f608041"       # its /0BOOT.DAT
EXE, BOOT_SIZE = 0x06010000, 243464                 # 0BOOT.DAT's load address and size
OVL = 0x06060000                                    # DUKSEGA.BIN and every .OVL
IMAGE_SRC = EXE + BOOT_SIZE                         # where the CD load leaves the hook image (hook.c TDD_IMAGE_SRC)
HOOK_BASE, HOOK_MAX = 0x060FC100, 0x06100000
IP_BASE, IP_FILE = 0x06002000, 0x2000
IP_FIRST_READ, IP_JUMP_LIT, IP_TAIL = 0xF0, 0xE48, 0xE4C    # the header's first read; the AIP's jmp literal
TEXT2 = 0x06003400                                  # hook_boot's home in TDDIP.BIN
SAVE_ADDR, SAVE_MAX = 0x060FC000, 0x10              # the session's save (mkonline.py --save, hook.c LS_SAVE_AT)
SAVE_NAME_AT, RETAIL_SAVE, SAVE_NAME = 0x060632D4, b"THREE_DIRTY", b"3DWARVES_ON"   # LOGO.OVL's BUP name
LOADER_ADDR = 0x00280000
POSTGAP = 150
GAME_DIR, INFO_DIR, IP_NAME = "TDD", "GAMEINFO", "TDDIP.BIN"
GAME_ID = 0x00010004                                # val12's GAMEINFO
TITLE = b"THREE DIRTY DWARVES 3P"
LIB_MD5 = {"LOADER.BIN": "24302e3f9f63a0dcf94ac76704d980e5"}

# (file, pool word, retail word, new: a hook symbol, a value, or None to leave it): the user's val12 ptr_swap sites
# (all 45 of them, each sole loader in the user's NOTES) and the sync read loop's (0x06037818, not a val12 site).
SITES = [
    ("0BOOT.DAT", 0x0602E8F4, 0x06040AAC, "_tdd_frame"),
    ("0BOOT.DAT", 0x0602904C, 0x0602E910, "_tdd_vbl"),
    ("0BOOT.DAT", 0x0602EC0C, 0x0602EC14, "_tdd_parse"),
    ("0BOOT.DAT", 0x06028E54, 0x06034624, "_tdd_fsinit"),
    ("0BOOT.DAT", 0x060289E4, 0x060347FC, "_tdd_load"),
    ("0BOOT.DAT", 0x06029F18, 0x060347FC, "_tdd_load"),
    ("0BOOT.DAT", 0x06035414, 0x060347FC, "_tdd_load"),
    ("0BOOT.DAT", 0x06028E7C, 0x060347FC, "_tdd_logo_load"),
    ("0BOOT.DAT", 0x06028B94, 0x060347FC, "_tdd_duk_load"),
    ("0BOOT.DAT", 0x06028BB4, 0x060315D4, "_tdd_post_video"),
    ("0BOOT.DAT", 0x0602A47C, 0x060351CC, "_tdd_pause_tick"),
    ("0BOOT.DAT", 0x06028E9C, 0x0602AD80, "_tdd_continue"),
    ("0BOOT.DAT", 0x0602953C, 0x0602A4FC, "_tdd_exitreq"),
    ("0BOOT.DAT", 0x06029208, 0x060346A0, None),            # val12 name barriers: no barrier in lockstep
    ("0BOOT.DAT", 0x0603498C, 0x060346A0, None),
    ("0BOOT.DAT", 0x06034E38, 0x060346A0, None),
    ("0BOOT.DAT", 0x06021874, 0x06037AFC, "_tdd_nwexec_c"),
    ("0BOOT.DAT", 0x06021848, 0x06034CA0, "_tdd_strstop_c"),
    ("0BOOT.DAT", 0x0602E950, 0x06040B38, "_tdd_fchg"),
    ("0BOOT.DAT", 0x0602E954, 0x0602F4F8, "_tdd_fstep"),
    ("0BOOT.DAT", 0x06029F24, 0x060FFFFC, 0x060FBFFC),      # heap carve (16 KB): the hook lives above it
    ("0BOOT.DAT", 0x06037818, 0x06037AFC, "_tdd_ldexec"),   # the sync read loop (not a val12 site): masked loads
    ("LOGO/LOGO.OVL", 0x060619F0, 0x060347FC, "_tdd_load"),
    ("LOGO/LOGO.OVL", 0x06061B0C, 0x060347FC, "_tdd_load"),
    ("LOGO/LOGO.OVL", 0x06061648, 0x060FFFFC, 0x060FBFFC),
    ("LOGO/LOGO.OVL", 0x060616A8, 0x0602E9B0, "_tdd_padreset"),
    ("LOGO/LOGO.OVL", 0x060618D0, 0x0600026C, "_tdd_softreset_vec"),
    ("LOGO/LOGO.OVL", 0x060601D4, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x06060344, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x060604AC, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x06061E60, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x0606226C, 0x06000354, "_tdd_bup_vec"),
    ("STAGE2/STAGE2.OVL", 0x060604D4, 0x060347FC, "_tdd_load"),
    ("STAGE7/STAGE7.OVL", 0x06060340, 0x060347FC, "_tdd_load"),
    ("STAGE10/STAGE10.OVL", 0x0606033C, 0x060347FC, "_tdd_load"),
    ("STAGE13/STAGE13.OVL", 0x06060328, 0x060347FC, "_tdd_load"),
    ("STAGE14/STAGE14.OVL", 0x0606321C, 0x06037AFC, "_tdd_nwexec_c"),
    ("DUKSEGA.BIN", 0x060605EC, 0x060604E0, "_tdd_duk_vbl"),
    ("DUKSEGA.BIN", 0x060605F4, 0x0602E9B0, "_tdd_padreset"),
    ("DUKSEGA.BIN", 0x06060A04, 0x0606D770, None),          # val12 video keepalives: the VBL keeps the line
    ("DUKSEGA.BIN", 0x06060F04, 0x0606D770, None),
    ("DUKSEGA.BIN", 0x060610AC, 0x0606D770, None),
    ("DUKSEGA.BIN", 0x060610A4, 0x06068F60, None),
    ("DUKSEGA.BIN", 0x060600C8, 0x06100000, 0x060FC000),
    ("DUKSEGA.BIN", 0x06061858, 0x06041F84, "_tdd_duk_malloc"),   # the allocation guard (the user's fix round 2)
    ("DUKSEGA.BIN", 0x060618A0, 0x06041F84, "_tdd_duk_calloc"),
]
FILES = sorted({e[0] for e in SITES})
# Sega's eight area code blocks, JTUBKAEL, as the user's XBAND ports' boot IPs carry them (U and T are the retail ones)
AREAS = bytes.fromhex(
    "a00e0009466f72204a4150414e2e202020202020202020202020202020202020"
    "a00e0009466f722054414957414e20616e64205048494c4950494e45532e2020"
    "a00e0009466f722055534120616e642043414e4144412e202020202020202020"
    "a00e0009466f72204252415a494c2e2020202020202020202020202020202020"
    "a00e0009466f72204b4f5245412e202020202020202020202020202020202020"
    "a00e0009466f7220415349412050414c20617265612e20202020202020202020"
    "a00e0009466f72204555524f50452e2020202020202020202020202020202020"
    "a00e0009466f72204c4154494e20414d45524943412e20202020202020202020")
BOOT_AIP = bytes.fromhex("d001402b0009000900280000")    # mov.l @(L,pc),r0; jmp @r0; nop; nop; L: .long LOADER


def u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


def put32(b, o, v):
    struct.pack_into(">I", b, o, v)


def site_off(fname, site):
    return site - (EXE if fname == "0BOOT.DAT" else OVL)


def symbols(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        p = line.split()
        if len(p) == 3:
            out[p[2]] = int(p[0], 16)
    return out


def check_source(md5):
    """Only the vanilla Redump Track 01: never val12, a region-patched copy or any other build."""
    if md5 != RETAIL_MD5:
        raise SystemExit("Track 01 md5 %s is not Three Dirty Dwarves (USA)'s Redump Track 01 %s" % (md5, RETAIL_MD5))


def new_word(entry, sym):
    _, _, old, new = entry
    return sym[new] if isinstance(new, str) else old if new is None else new


def patch_files(files, sym):
    """The retail files (name -> bytes) -> ours: every site checked against its retail word first, then written; the
    online save's name. Refuses anything that is not the retail files."""
    if len(files["0BOOT.DAT"]) != BOOT_SIZE:
        raise SystemExit("0BOOT.DAT is %d bytes, not the retail %d" % (len(files["0BOOT.DAT"]), BOOT_SIZE))
    out = {k: bytearray(v) for k, v in files.items()}
    for f, site, old, _ in SITES:
        if u32(out[f], site_off(f, site)) != old:
            raise SystemExit("not the retail %s: %08X holds %08X, not %08X" % (
                f, site, u32(out[f], site_off(f, site)), old))
    for e in SITES:
        put32(out[e[0]], site_off(e[0], e[1]), new_word(e, sym))
    onlinesave.rename(out["LOGO/LOGO.OVL"], SAVE_NAME_AT - OVL, RETAIL_SAVE, SAVE_NAME)
    return {k: bytes(v) for k, v in out.items()}


def split_hook(hook, sym):
    """build/hook.bin (hook.mk TEXT2) -> (.text+.data, .text2)."""
    n2 = sym["_text2_end"] - sym["_text2"]
    tail = hook[:len(hook) - n2]
    if n2 <= 0 or len(tail) > sym["_image_end"] - sym["_hook_start"] or len(hook) <= n2:
        raise SystemExit("hook.bin does not match its hook.sym (.text2 %d bytes, image %d)" % (
            n2, sym["_image_end"] - sym["_hook_start"]))
    return tail, hook[len(hook) - n2:]


def boot_image(b0, tail, sym):
    """The patched 0BOOT.DAT with the hook image (padded to _image_end) after it, where hook_boot copies it from."""
    if len(b0) != BOOT_SIZE:
        raise SystemExit("0BOOT.DAT is %d bytes, not the retail %d" % (len(b0), BOOT_SIZE))
    if sym["_hook_start"] != HOOK_BASE or sym["_hook_end"] > HOOK_MAX:
        raise SystemExit("hook.bin is not linked for %08X..%08X" % (HOOK_BASE, HOOK_MAX))
    n = sym["_image_end"] - HOOK_BASE
    if len(tail) > n:
        raise SystemExit("hook image longer than its link map")
    return bytes(b0) + tail + bytes(n - len(tail))


def tdd_ip(ip, text2, sym):
    """The retail IP (0x2000 bytes) the switchboard copies to 0x06002000: hook_boot in its zero tail, the AIP's jmp
    literal on hook_boot."""
    k = bytearray(ip[:IP_FILE])
    if u32(k, IP_FIRST_READ) != EXE or u32(k, IP_JUMP_LIT) != EXE:
        raise SystemExit("IP first read / AIP jmp literal are not the retail ones (%08X)" % EXE)
    lits = [o for o in range(0x100, IP_FILE, 4) if u32(k, o) == EXE]
    if lits != [IP_JUMP_LIT]:
        raise SystemExit("the IP names %08X at %s, not at %X alone" % (EXE, [hex(x) for x in lits], IP_JUMP_LIT))
    if sym["_text2"] != TEXT2 or not TEXT2 <= sym["_hook_boot"] < sym["_text2_end"] <= IP_BASE + IP_FILE or \
            len(text2) != sym["_text2_end"] - TEXT2:
        raise SystemExit("hook .text2 is not linked for %08X..%08X" % (TEXT2, IP_BASE + IP_FILE))
    if any(k[IP_TAIL:]):
        raise SystemExit("the IP tail from %08X is not empty" % (IP_BASE + IP_TAIL))
    k[TEXT2 - IP_BASE:TEXT2 - IP_BASE + len(text2)] = text2
    put32(k, IP_JUMP_LIT, sym["_hook_boot"])
    return bytes(k)


def system_ip(ip):
    """Sectors 0-15, as the user's XBAND ports' boot IPs: the retail header with area JTUBKAEL, IP size 0x1000 and
    first read 0x00280000, the retail security code, Sega's eight area codes, a jump to the XBAND LOADER."""
    if ip[0xE00:0xE20] != AREAS[0x40:0x60] or ip[0xE20:0xE40] != AREAS[0x20:0x40]:
        raise SystemExit("the IP's area codes are not the retail USA and TAIWAN ones")
    s = bytearray(0x8000)
    s[0:0xE00] = ip[0:0xE00]
    s[0x40:0x50] = b"JTUBKAEL".ljust(16)
    put32(s, 0xE0, 0x1000)
    put32(s, IP_FIRST_READ, LOADER_ADDR)
    s[0xE00:0xF00] = AREAS
    s[0xF00:0xF00 + len(BOOT_AIP)] = BOOT_AIP
    return bytes(s)


def system_area(cue):
    """Sectors 0-15 of a cue's Track 01."""
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    return b"".join(t1.user(n) for n in range(16))


def _root(t1):
    pvd = t1.user(16)
    return struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]


def listing(cue):
    """{path: (lba, size, index in its directory)} of every file and directory under a cue's Track 01 root."""
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    out = {}

    def walk(lba, size, path):
        for r in records(t1, lba, size):
            if r[1] in (".", ".."):
                continue
            out[path + r[1]] = (r[2], r[3], r[0])
            if r[4]:
                walk(r[2], r[3], path + r[1] + "/")
    walk(*_root(t1), "")
    return out


def rec(t1, path):
    d = _root(t1)
    parts = path.split("/")
    for p in parts[:-1]:
        r = mkdisc.find(t1, d[0], d[1], p)
        d = r[2], r[3]
    return mkdisc.find(t1, d[0], d[1], parts[-1])


def read_files(cue, paths):
    """The named files of a cue's Track 01 (test_tdd3.py reads the source and the built disc with it)."""
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    return {p: t1.extent(*rec(t1, p)[2:4]) for p in paths}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue", help="the retail disc's .cue (Redump)")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"), help="the hook (hook.sym beside it)")
    ap.add_argument("--lib", required=True, help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--name", default="SBTDD3")
    a = ap.parse_args()

    src = Path(a.cue).resolve()
    files = parse_cue(src)
    t1 = Track(src.parent / files[0])
    check_source(hashlib.md5(t1.data).hexdigest())
    root_lba, root_size = _root(t1)
    recs = list(records(t1, root_lba, root_size))
    date = bytes(t1.user(root_lba)[18:25])
    brec = next(r for r in recs if r[1] == "0BOOT.DAT")
    if brec[0] != 2:
        raise SystemExit("0BOOT.DAT is not the root's first record: FLD_KNL loads the game directory's first file")
    b0 = t1.extent(*brec[2:4])
    if hashlib.md5(b0).hexdigest() != BOOT_MD5:
        raise SystemExit("0BOOT.DAT is not the retail one")
    if mode1_sector(brec[2], t1.user(brec[2])) != bytes(t1.data[brec[2] * SECTOR:(brec[2] + 1) * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")
    subdirs = [r for r in recs if r[4] and r[1] not in (".", "..")]
    for r in subdirs:                       # their ".." names the retail root, which becomes TDD/ in place
        parent = next(x for x in records(t1, r[2], r[3]) if x[1] == "..")
        if parent[2:4] != (root_lba, root_size) or any(x[4] for x in records(t1, r[2], r[3]) if x[0] > 1):
            raise SystemExit("%s is not one level below the root" % r[1])

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    tail, text2 = split_hook(hook, sym)
    paths = {f: rec(t1, f) for f in FILES}
    new = patch_files({f: t1.extent(*r[2:4]) for f, r in paths.items()}, sym)
    new0 = boot_image(new["0BOOT.DAT"], tail, sym)
    sysip = b"".join(t1.user(n) for n in range(16))
    kip = tdd_ip(sysip, text2, sym)
    boot = system_ip(sysip)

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
    info[8:72] = TITLE.ljust(64, b"\x00")
    info[0x48:0xC8] = bytes(0x80)
    for off, s in ((0xC8, IP_NAME), (0xD8, "XBLIBNET.BIN"), (0xE8, "XBLIBNET.BIN")):
        info[off:off + 16] = s.encode().ljust(16, b"\x00")

    # Every file under the root, its directories' files included: new sectors go after the last one, in the old
    # postgap's place; a fresh postgap after them.
    every = [r for d in [(root_lba, root_size)] + [(r[2], r[3]) for r in subdirs]
             for r in records(t1, *d) if r[1] not in (".", "..") and not r[4]]
    last = max(r[2] + max(1, -(-r[3] // USER)) for r in every)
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

    root_new = alloc(USER)
    info_dir = alloc(USER)
    xb_dir = alloc(USER)
    files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), (IP_NAME, kip),
                  ("XBMAP.BIN", bytes(xbmap))]
    files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
    files_xb = [("DRAMDB.BIN", blobs["DRAMDB.BIN"]), ("XBAND.BIN", blobs["XBAND.BIN"]), ("XBAND.DAT", blobs["XBAND.DAT"])]
    where = {}
    for name, data in files_root + files_info + files_xb:
        where[name] = (put(data), len(data))
    b0_lba = put(new0)

    def pack(self_lba, size, parent_lba, parent_size, raws):
        """Directory records in sectors (none straddles a boundary), `.` and `..` first."""
        out = bytearray()
        for r in [dir_record("\x00", self_lba, size, True, date), dir_record("\x01", parent_lba, parent_size, True, date)] + raws:
            if len(out) % USER + len(r) > USER:
                out += bytes(-len(out) % USER)
            out += r
        if len(out) > size:
            raise SystemExit("directory needs %d bytes, has %d" % (len(out), size))
        return bytes(out) + bytes(size - len(out))

    # TDD/: the retail root's records in its own sectors, 0BOOT.DAT on the new extent; the game reads them by its boot
    # directory (the switchboard's dir_fid), its 19 directories through their own ".." (the retail root's LBA).
    tdd = []
    for r in recs:
        if r[1] in (".", ".."):
            continue
        sec = t1.user(r[5])
        raw = bytearray(sec[r[6]:r[6] + sec[r[6]]])
        if r[1] == "0BOOT.DAT":
            raw[2:10] = struct.pack("<I", b0_lba) + struct.pack(">I", b0_lba)
            raw[10:18] = struct.pack("<I", len(new0)) + struct.pack(">I", len(new0))
        tdd.append(bytes(raw))
    content_tdd = pack(root_lba, root_size, root_new, USER, tdd)
    raws = {n: dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_root}
    raws[GAME_DIR] = dir_record(GAME_DIR, root_lba, root_size, True, date)
    raws[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raws["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    content[root_new] = pack(root_new, USER, root_new, USER, [raws[n] for n in sorted(raws, key=iso_key)])
    content[info_dir] = pack(info_dir, USER, root_new, USER,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, USER,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])

    # Path tables: the root, its three directories (in name order), then TDD's 19 (in name order, parent TDD).
    pvd = bytearray(t1.user(16))
    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    tdd_no = 2 + [n for n, _ in dirs].index(GAME_DIR)
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs] + \
        [(r[1], r[2], tdd_no) for r in sorted(subdirs, key=lambda r: r[1])]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER or any(pvd[144:148]) or any(pvd[152:156]):
        raise SystemExit("path table does not fit one sector, or the disc has optional path tables")

    # The patched game files in place (same LBA, same size; the last sector's tail kept), 0BOOT.DAT on its new extent.
    def write_file(lba, data):
        tail_ = t1.extent(lba, len(data) + (-len(data) % USER))[len(data):]
        padded = data + tail_
        for k in range(len(padded) // USER):
            t1.write_user(lba + k, padded[k * USER:(k + 1) * USER])

    for f in FILES:
        if f != "0BOOT.DAT":
            if len(new[f]) != paths[f][3]:
                raise SystemExit("%s changed size" % f)
            write_file(paths[f][2], new[f])

    end = nxt[0]
    t1.data = bytearray(t1.data[:last * SECTOR]) + bytearray((end + POSTGAP - last) * SECTOR)
    for n in range(16):
        t1.write_user(n, boot[n * USER:(n + 1) * USER])
    for k in range(root_size // USER):
        t1.write_user(root_lba + k, content_tdd[k * USER:(k + 1) * USER])
    for lba, blob in content.items():
        padded = blob + bytes(-len(blob) % USER)
        for k in range(len(padded) // USER):
            t1.write_user(lba + k, padded[k * USER:(k + 1) * USER])
    for n in range(end, end + POSTGAP):
        t1.write_user(n, bytes(USER))
    t1.write_user(lpt, ptl + bytes(USER - len(ptl)))
    t1.write_user(mpt, ptm + bytes(USER - len(ptm)))
    pvd[132:140] = struct.pack("<I", len(ptl)) + struct.pack(">I", len(ptl))
    pvd[156:156 + 34] = dir_record("\x00", root_new, USER, True, date)
    space = struct.unpack("<I", pvd[80:84])[0] + (end + POSTGAP - old_end)
    pvd[80:88] = struct.pack("<I", space) + struct.pack(">I", space)
    t1.write_user(16, bytes(pvd))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src.parent / f, out / f)
    with open(str(out / (a.name + ".cue")), "w", newline="\n") as f:
        f.write(src.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1))

    check = Track(out / t1_name)
    croot = _root(check)
    first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
    assert first[1] == "0" and check.extent(*first[2:4]) == blobs["LOADER.BIN"], "verify failed (LOADER first)"
    td = mkdisc.find(check, *croot, GAME_DIR)
    tfirst = next(r for r in records(check, td[2], td[3]) if r[1] not in (".", ".."))
    assert tfirst[1] == "0BOOT.DAT" and check.extent(*tfirst[2:4]) == new0, "verify failed (TDD/0BOOT.DAT)"
    assert check.extent(*mkdisc.find(check, *croot, IP_NAME)[2:4]) == kip, "verify failed (TDDIP.BIN)"
    for f in FILES:
        assert check.extent(*rec(check, GAME_DIR + "/" + f)[2:4]) == (new0 if f == "0BOOT.DAT" else new[f]), f
    print("TDDIP.BIN    hook_boot %d bytes at %08X, AIP jmp %08X -> %08X" % (
        len(text2), TEXT2, EXE, sym["_hook_boot"]))
    print("0BOOT.DAT    retail + hook image %d bytes (to %08X at %08X); lba %d" % (
        len(new0) - BOOT_SIZE, sym["_image_end"], HOOK_BASE, b0_lba))
    print("sites        %d of %d written in %d files; save name %s" % (
        sum(1 for e in SITES if new_word(e, sym) != e[2]), len(SITES), len(FILES), SAVE_NAME.decode()))
    print("layout       root at %d, %d new sectors from %d, track %d -> %d sectors" % (
        root_new, end - last, last, old_end, end + POSTGAP))
    print("wrote        %s" % (out / (a.name + ".cue")))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
