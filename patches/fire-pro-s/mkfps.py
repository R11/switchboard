#!/usr/bin/env python3
"""Build Fire Pro Wrestling S (Aether) from the vanilla Fire Prowrestling S - 6Men Scramble (Japan) (2M), laid out as
an XBAND disc, with kactusken's English translation built in.

  mkfps.py SRC.cue OUTDIR [--name SBFPS] [--lib DIR] [--plain]

SRC is the vanilla Redump image (Track 1 md5 737e83c0..., split tracks; mkonline.py cuts a one-.bin image first) and
nothing else. Track 1 becomes kactusken's v0.1 "(English) (Real Names) (Unlocked)" Track 1 through his xdelta
(kactusken-v0.1-real-names-unlocked.xdelta, MIT, decoded by patches/common/vcdiff.py; the result must be his
release's, CRC32 99059042), then the layout is Sega's (H2H library XBAND.SCR), as mkdh.py and mkgh.py lay out their
retail discs: root `0` = XBAND LOADER.BIN (the IP's first read and its jsr literal 0xE28 now 0x00280000), FLD_KNL.BIN,
FPSIP.BIN (the game's IP, its 0x1000 bytes of code and header in 0x2000), XBMAP.BIN, FPSINFO/{GAMEINFO.BIN,
XBLIBNET.BIN}, XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT}, and FPS/ with the game's files in stock order (1ST.BIN first:
FLD_KNL loads the game directory's first file). The game opens its files by name (1ST.BIN holds "2ND.BIN",
"FPS.STR", ...), so every game file is in the root as well, sharing its extent: whichever directory its GFS reads, it
finds them. No game file moves (FPS.STR stays at LBA 74502); new sectors go after the last one with a fresh postgap.
mkdisc.py then puts the switchboard in XBAND.BIN. Track 2 is the player's own. Never writes to SRC.

--plain: kactusken's English Track 1 as it is (the stock boot), for single-console probes.

The lockstep hook is not here yet: where it lives waits for R11 (switchboard #20), so --hook is refused. HOOK_LITS is
the seam: (file, literal address, stock value, hook symbol), each checked against the stock value before it is written.
"""

import argparse
import hashlib
import struct
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "common"))
sys.path.insert(0, str(HERE.parent / "bomberman"))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, mode1_sector, parse_cue, records  # noqa: E402
from mkgh import LIB, LIB_MD5, dir_record, iso_key, path_table  # noqa: E402
import vcdiff  # noqa: E402

VANILLA_SIZE = 488802048
VANILLA_MD5 = "737e83c03bb52f42a2d1e734cda1117b"        # Redump, T-4308G V1.005 (CRC32 18b025ae)
XDELTA = HERE / "kactusken-v0.1-real-names-unlocked.xdelta"
XDELTA_SHA256 = "a3093ffc0921a0fe7315b7588cb25ae02d16ad3e502afa4d735edac57bb485bf"
ENGLISH_CRC32 = 0x99059042                               # kactusken's README for this patch
ENGLISH_MD5 = "bc7fe293ff37a072a1a4074ac614c472"
LIB_FILES = ("LOADER.BIN", "FLD_KNL.BIN", "XBLIBUS.BIN", "XBAND.BIN", "DRAMDB.BIN", "XBAND.DAT", "GAMEINFO.BIN",
             "XBMAP.BIN")

IP_SIZE = 0x2000                  # FPSIP.BIN: the IP's code and header end at 0xFFF (its header says 0x8000, all zero
GAME_BASE = 0x06004000            # past 0x1000); its tail 0x06003000-0x06003FFF stays zero for the hook
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xE28               # the AIP's jsr to 1ST.BIN (0x06002D7C-0x06002DB3)
IP_SIZE_FIELD = 0xE0
POSTGAP = 150
GAME_DIR, INFO_DIR, IP_NAME = "FPS", "FPSINFO", "FPSIP.BIN"
GAME_FILE = "1ST.BIN"
STR_LBA = 74502                   # FPS.STR, the streamed music: never moves
GAME_ID = 0x00465036              # "FP6"
TITLE = "FIRE PRO WRESTLING S 6P"

# The hook's sites (ledger 2026-12-13, measured in the English 1ST.BIN): the SBL per-get literal 0x06005844
# (-> 0x0602DB24), the BUP boot literal 0x06024EB8 (-> 0x0601A9B8), A+B+C+START 0x06004502-0x0600459E. Empty until
# R11 agrees where the hook lives.
HOOK_LITS = ()


class PatchError(SystemExit):
    pass


def check_vanilla(track1):
    """Refuses any Track 1 but the vanilla Redump one (an English or otherwise patched image included)."""
    track1 = Path(track1)
    size = track1.stat().st_size
    if size != VANILLA_SIZE:
        raise PatchError("%s: %d bytes, not the vanilla Fire Prowrestling S - 6Men Scramble (Japan) (2M) Track 1 "
                         "(%d bytes, md5 %s)" % (track1, size, VANILLA_SIZE, VANILLA_MD5))
    h = hashlib.md5()
    with open(str(track1), "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    if h.hexdigest() != VANILLA_MD5:
        raise PatchError("%s: md5 %s, not the vanilla Redump Track 1 (md5 %s); only the unmodified (Japan) (2M) "
                         "image is supported" % (track1, h.hexdigest(), VANILLA_MD5))


def english_track1(track1, outdir):
    """kactusken's English (Real Names) (Unlocked) Track 1 from the vanilla one, at outdir/english.bin."""
    check_vanilla(track1)
    delta = XDELTA.read_bytes()
    if hashlib.sha256(delta).hexdigest() != XDELTA_SHA256:
        raise PatchError("%s is not kactusken's v0.1 Real Names (Unlocked) xdelta" % XDELTA)
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    en = out / "english.bin"
    try:
        r = vcdiff.decode_file(str(track1), str(XDELTA), str(en))
    except vcdiff.VcdiffError as e:
        raise PatchError("the English patch did not apply: %s" % e)
    if r.crc32 != ENGLISH_CRC32 or r.md5 != ENGLISH_MD5:
        en.unlink()
        raise PatchError("the English Track 1 is CRC32 %08x md5 %s, not kactusken's %08x %s" % (
            r.crc32, r.md5, ENGLISH_CRC32, ENGLISH_MD5))
    return en


def write_out(t1, src_cue, files, out, name):
    t1_name = "%s (Track 01).bin" % name
    (out / t1_name).write_bytes(t1.data)
    cue_text = src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src_cue.parent / f, out / f)
    with open(str(out / ("%s.cue" % name)), "w", newline="\n") as f:
        f.write("\n".join(cue_text.splitlines()) + "\n")
    print("wrote        %s" % (out / ("%s.cue" % name)))
    return out / t1_name


def layout(t1, lib):
    """Lays the English Track 1 (a Track, changed in place) out as an XBAND disc; returns what the check needs."""
    pvd = bytearray(t1.user(16))
    root_lba, root_size = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    recs = list(records(t1, root_lba, root_size))
    if any(r[4] for r in recs if r[1] not in (".", "..")):
        raise PatchError("the source root has directories; this layout expects the flat stock disc")
    stock = [r[1] for r in recs if r[1] not in (".", "..")]
    if stock[0] != GAME_FILE:
        raise PatchError("%s is not the root's first file" % GAME_FILE)
    if find(t1, root_lba, root_size, "FPS.STR")[2] != STR_LBA:
        raise PatchError("FPS.STR is not at LBA %d" % STR_LBA)
    date = bytes(t1.user(root_lba)[18:25])
    g = find(t1, root_lba, root_size, GAME_FILE)
    if mode1_sector(g[2], t1.user(g[2])) != bytes(t1.data[g[2] * SECTOR:(g[2] + 1) * SECTOR]):
        raise PatchError("EDC/ECC rebuild does not reproduce the original sector; refusing")

    sysip = bytearray(b"".join(t1.user(n) for n in range(IP_SIZE // USER)))
    for off in (IP_FIRST_READ, IP_JUMP_LIT):
        if struct.unpack(">I", sysip[off:off + 4])[0] != GAME_BASE:
            raise PatchError("IP word +%X is not %08X (first read / the AIP's jsr literal)" % (off, GAME_BASE))
    if any(sysip[0x1000:]):
        raise PatchError("the IP's tail 0x1000-0x1FFF is not empty")
    fpsip = bytearray(sysip)
    fpsip[IP_SIZE_FIELD:IP_SIZE_FIELD + 4] = struct.pack(">I", IP_SIZE)
    for off in (IP_FIRST_READ, IP_JUMP_LIT):
        sysip[off:off + 4] = struct.pack(">I", LOADER_ADDR)
    for n in range(IP_SIZE // USER):
        t1.write_user(n, bytes(sysip[n * USER:(n + 1) * USER]))

    lib = Path(lib)
    blobs = {}
    for f in LIB_FILES:
        if not (lib / f).is_file():
            raise PatchError("missing %s: Sega's XBAND files go in %s (--lib DIR)" % (lib / f, lib))
        blobs[f] = (lib / f).read_bytes()
        if f in LIB_MD5 and hashlib.md5(blobs[f]).hexdigest() != LIB_MD5[f]:
            raise PatchError("%s is not the XBAND %s this was tested with" % (lib / f, f))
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

    last = max(r[2] + max(1, -(-r[3] // USER)) for r in recs if r[1] not in (".", ".."))
    old_end = len(t1.data) // SECTOR
    if any(any(t1.user(n)) for n in range(last, old_end)):
        raise PatchError("sectors after the last file are not empty")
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

    root_bytes = USER                               # XBAND LOADER.BIN finds XBAND/ only in the root's first sector
    root_new = alloc(root_bytes)
    info_dir = alloc(USER)
    xb_dir = alloc(USER)
    files_root = [("0", blobs["LOADER.BIN"]), ("FLD_KNL.BIN", blobs["FLD_KNL.BIN"]), (IP_NAME, bytes(fpsip)),
                  ("XBMAP.BIN", bytes(xbmap))]
    files_info = [("GAMEINFO.BIN", bytes(info)), ("XBLIBNET.BIN", blobs["XBLIBUS.BIN"])]
    files_xb = [("DRAMDB.BIN", blobs["DRAMDB.BIN"]), ("XBAND.BIN", blobs["XBAND.BIN"]), ("XBAND.DAT", blobs["XBAND.DAT"])]
    where = {}
    for name, data in files_root + files_info + files_xb:
        where[name] = (put(data), len(data))

    def pack(self_lba, size, parent_lba, parent_size, recs_raw):
        out_ = bytearray()
        for r in [dir_record("\x00", self_lba, size, True, date),
                  dir_record("\x01", parent_lba, parent_size, True, date)] + recs_raw:
            if len(out_) % USER + len(r) > USER:
                out_ += bytes(-len(out_) % USER)
            out_ += r
        if len(out_) > size:
            raise PatchError("directory needs %d bytes, has %d" % (len(out_), size))
        return bytes(out_) + bytes(size - len(out_))

    raw = {}                                        # the game files' records as they are (they share extents)
    for r in recs:
        if r[1] not in (".", ".."):
            sec = t1.user(r[5])
            raw[r[1]] = bytes(sec[r[6]:r[6] + sec[r[6]]])
    for n, _ in files_root:
        raw[n] = dir_record(n, where[n][0], where[n][1], False, date)
    game_bytes = -(-root_size // USER) * USER       # FPS/ takes the stock root's extent
    raw[GAME_DIR] = dir_record(GAME_DIR, root_lba, game_bytes, True, date)
    raw[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raw["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    order = sorted(raw, key=iso_key)                # "0" first: the BIOS boots the root's first file
    if order[0] != "0":
        raise PatchError("`0` does not sort first in the root")
    content[root_new] = pack(root_new, root_bytes, root_new, root_bytes, [raw[n] for n in order])
    content[info_dir] = pack(info_dir, USER, root_new, root_bytes,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, root_bytes,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])
    fps_dir = pack(root_lba, game_bytes, root_new, root_bytes, [raw[n] for n in stock])

    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER:
        raise PatchError("path table does not fit one sector")

    end = nxt[0]
    del t1.data[last * SECTOR:]
    t1.data += bytes((end + POSTGAP - last) * SECTOR)
    for k in range(game_bytes // USER):
        t1.write_user(root_lba + k, fps_dir[k * USER:(k + 1) * USER])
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
    print("layout       root at %d, %d new sectors from %d, track %d -> %d sectors" % (
        root_new, end - last, last, old_end, end + POSTGAP))
    return blobs["LOADER.BIN"], bytes(fpsip), stock


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", help="not yet: the hook's placement waits for R11")
    ap.add_argument("--name", default="SBFPS")
    ap.add_argument("--lib", default=str(LIB), help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--plain", action="store_true", help="kactusken's English Track 1 with the stock boot")
    a = ap.parse_args()
    if a.hook:
        raise PatchError("--hook: the Fire Pro Wrestling S hook's placement is not agreed with R11 yet "
                         "(switchboard #20); this build has no hook")

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(out)) as tmp:
        en = english_track1(src_cue.parent / files[0], tmp)
        print("english      kactusken v0.1 Real Names (Unlocked): CRC32 %08x, md5 %s" % (ENGLISH_CRC32, ENGLISH_MD5))
        t1 = Track(en)
    if a.plain:
        write_out(t1, src_cue, files, out, a.name)
        print("track01      md5 %s (plain: the English Track 1, stock boot)" % hashlib.md5(t1.data).hexdigest())
        return
    loader, fpsip, stock = layout(t1, a.lib)
    t1_path = write_out(t1, src_cue, files, out, a.name)

    check = Track(t1_path)
    p = check.user(16)
    croot = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
    first = next(r for r in records(check, *croot) if r[1] not in (".", ".."))
    assert first[1] == "0" and check.extent(*first[2:4]) == loader, "verify failed (LOADER first)"
    game = find(check, *croot, GAME_DIR)
    assert [r[1] for r in records(check, game[2], game[3]) if r[1] not in (".", "..")] == stock, "verify failed (FPS/)"
    assert check.extent(*find(check, *croot, IP_NAME)[2:4]) == fpsip, "verify failed (FPSIP.BIN)"
    assert find(check, *croot, "FPS.STR")[2] == find(check, game[2], game[3], "FPS.STR")[2] == STR_LBA
    print("FPSIP.BIN    the game's IP, %d bytes, AIP jsr %08X; no hook (its placement waits for R11)" % (
        IP_SIZE, GAME_BASE))
    print("track01      md5 %s, CRC32 %08x" % (hashlib.md5(check.data).hexdigest(), zlib.crc32(check.data) & 0xFFFFFFFF))


if __name__ == "__main__":
    main()
