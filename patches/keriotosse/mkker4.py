#!/usr/bin/env python3
"""mkker4.py: the Keriotosse 4P online disc from the retail disc, Keriotosse! (Japan) T-30306G V1.003 as Redump has it
(Track 01 md5 dbad4a2f0025e096b9b1033c0fe44d8e). No XBAND build is needed or taken.

  mkker4.py RETAIL.cue OUTDIR --lib DIR [--hook build/hook.bin] [--name SBKER4]   (mkonline.py SBKER4 runs it, then
                                                                                  mkdisc.py)

The layout is the user's K10a XBAND port's (Sega's H2H library), from the retail files and lib/'s:
root `0` = XBAND LOADER.BIN, FLD_KNL.BIN, KERIIP.BIN, XBMAP.BIN, GAMEINFO/{GAMEINFO.BIN, XBLIBNET.BIN},
XBAND/{DRAMDB.BIN, XBAND.BIN, XBAND.DAT}, and KERI/ (the game directory, in the retail root's own sectors) with every
retail file at its retail LBA but `0`: the retail kernel with three hook words, the hook image (.text and .data of
build/hook.bin) after it. KERIIP.BIN is the retail IP with hook_boot (.text2) in its zero tail and the AIP's jsr
literal (IP+0xFB4) on it: hook_boot copies the image to 0x060F6000, zeroes the RAM K10a's stub left zero, takes the
shared save (0x06003300) and enters the kernel. The boot IP (sectors 0-15) is K10a's kind: area JTUBKAEL, a jump to
the LOADER. GAMEINFO's title is KERIOTOSSE 4P (the helper and Aether take a game's rules by title). mkdisc.py then puts
the switchboard in XBAND/XBAND.BIN (--mailbox 060F3BFC --save KERIOTOSSO0:06003300:5C). New sectors go after the last
retail file, with a fresh postgap. Every changed sector gets fresh EDC/ECC; the audio tracks are linked or copied.
Never writes to the source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent / "guardian-heroes"))
import mkdisc  # noqa: E402
from mkdisc import SECTOR, USER, Track, link_or_copy, mode1_sector, parse_cue, records, track01_md5  # noqa: E402,F401
from mkgh import dir_record, iso_key, path_table  # noqa: E402

RETAIL_MD5 = "dbad4a2f0025e096b9b1033c0fe44d8e"     # Redump Keriotosse! (Japan), Track 01
KERNEL_MD5 = "daaacf2be6ed894e2746f0a4333a477f"     # its /0 (78,056 bytes)
KERNEL_BASE, KERNEL_SIZE = 0x06004000, 0x130E8
IMAGE_SRC = KERNEL_BASE + KERNEL_SIZE               # where the CD load leaves the hook image (hook.c KER_IMAGE_SRC)
HOOK_BASE, HOOK_MAX = 0x060F6000, 0x060FB790
IP_BASE, IP_FILE = 0x06002000, 0x2000
IP_FIRST_READ, IP_JUMP_LIT = 0xF0, 0xFB4            # the header's first read; the AIP's jsr literal (0x06002F56)
TEXT2 = 0x06003400                                  # hook_boot's home in KERIIP.BIN
SAVE_ADDR, SAVE_MAX = 0x06003300, 0x5C              # the shared save (mkonline.py --save, hook.c SAVE)
LOADER_ADDR = 0x00280000
POSTGAP = 150
GAME_DIR, INFO_DIR, IP_NAME = "KERI", "GAMEINFO", "KERIIP.BIN"
GAME_ID = 0x004B4534
TITLE = b"KERIOTOSSE 4P"
LIB_MD5 = {"LOADER.BIN": "24302e3f9f63a0dcf94ac76704d980e5"}
# kernel pool words -> retail value, hook symbol (the user's K10a yaml ptr_swap sites)
HOOKS = [(0x060040A4, 0x0600B024, "_ker_early_init"), (0x060042E0, 0x06012570, "_ker_main_top"),
         (0x060042FC, 0x0601D000, "_ker_dispatch")]
# Sega's eight area code blocks, JTUBKAEL, as the boot IP of the user's K10a carries them (J is the retail one)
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


def symbols(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        p = line.split()
        if len(p) == 3:
            out[p[2]] = int(p[0], 16)
    return out


def check_source(md5):
    """Only the vanilla Redump Track 01: never K10a, val6 or any other build."""
    if md5 != RETAIL_MD5:
        raise SystemExit("Track 01 md5 %s is not Keriotosse! (Japan)'s Redump Track 01 %s" % (md5, RETAIL_MD5))


def split_hook(hook, sym):
    """build/hook.bin (hook.mk TEXT2) -> (.text+.data, .text2)."""
    n2 = sym["_text2_end"] - sym["_text2"]
    tail = hook[:len(hook) - n2]
    if n2 <= 0 or len(tail) > sym["_image_end"] - sym["_hook_start"] or len(hook) <= n2:
        raise SystemExit("hook.bin does not match its hook.sym (.text2 %d bytes, image %d)" % (
            n2, sym["_image_end"] - sym["_hook_start"]))
    return tail, hook[len(hook) - n2:]


def patch_kernel(k0, tail, sym):
    """The retail /0 -> /KERI/0: three pool words on the hook, the hook image (padded to _image_end) after it."""
    if len(k0) != KERNEL_SIZE:
        raise SystemExit("/0 is %d bytes, not the retail kernel's %d" % (len(k0), KERNEL_SIZE))
    if sym["_hook_start"] != HOOK_BASE or sym["_hook_end"] > HOOK_MAX:
        raise SystemExit("hook.bin is not linked for %08X..%08X" % (HOOK_BASE, HOOK_MAX))
    n = sym["_image_end"] - HOOK_BASE
    if len(tail) > n:
        raise SystemExit("hook image longer than its link map")
    b = bytearray(k0)
    for site, old, name in HOOKS:
        if u32(b, site - KERNEL_BASE) != old:
            raise SystemExit("not the retail kernel: %08X holds %08X, not %08X" % (
                site, u32(b, site - KERNEL_BASE), old))
        put32(b, site - KERNEL_BASE, sym[name])
    return bytes(b) + tail + bytes(n - len(tail))


def keri_ip(ip, text2, sym):
    """The retail IP (0x2000 bytes) the switchboard copies to 0x06002000: hook_boot in its zero tail, the AIP's jsr to
    hook_boot. The shared save's home 0x06003300 stays zero."""
    k = bytearray(ip[:IP_FILE])
    if u32(k, IP_FIRST_READ) != KERNEL_BASE or u32(k, IP_JUMP_LIT) != KERNEL_BASE:
        raise SystemExit("IP first read / AIP jsr literal are not the retail ones (%08X)" % KERNEL_BASE)
    lits = [o for o in range(0x100, SAVE_ADDR - IP_BASE, 4) if u32(k, o) == KERNEL_BASE]
    if lits != [IP_JUMP_LIT]:
        raise SystemExit("the IP names %08X at %s, not at %X alone" % (
            KERNEL_BASE, [hex(x) for x in lits], IP_JUMP_LIT))
    if sym["_text2"] != TEXT2 or not TEXT2 <= sym["_hook_boot"] < sym["_text2_end"] <= KERNEL_BASE or \
            len(text2) != sym["_text2_end"] - TEXT2:
        raise SystemExit("hook .text2 is not linked for %08X..%08X" % (TEXT2, KERNEL_BASE))
    if any(k[SAVE_ADDR - IP_BASE:]):
        raise SystemExit("the IP tail from %08X is not empty" % SAVE_ADDR)
    k[TEXT2 - IP_BASE:TEXT2 - IP_BASE + len(text2)] = text2
    put32(k, IP_JUMP_LIT, sym["_hook_boot"])
    return bytes(k)


def system_ip(ip):
    """Sectors 0-15, as the user's K10a boot IP: the retail header with area JTUBKAEL, IP size 0x1000 and first read
    0x00280000, the retail security code, Sega's eight area codes, a jump to the XBAND LOADER."""
    if ip[0xE00:0xE20] != AREAS[:0x20]:
        raise SystemExit("the IP's area code is not the retail JAPAN one")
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
    """The named files of a cue's Track 01 (test_k4p.py reads the source and the built disc with it)."""
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    return {p: t1.extent(*rec(t1, p)[2:4]) for p in paths}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue", help="the retail disc's .cue (Redump)")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"), help="the hook (hook.sym beside it)")
    ap.add_argument("--lib", required=True, help="Sega's H2H library directory (LOADER.BIN, FLD_KNL.BIN, ...)")
    ap.add_argument("--name", default="SBKER4")
    a = ap.parse_args()

    src = Path(a.cue).resolve()
    files = parse_cue(src)
    t1 = Track(src.parent / files[0])
    check_source(hashlib.md5(t1.data).hexdigest())
    root_lba, root_size = _root(t1)
    recs = list(records(t1, root_lba, root_size))
    if any(r[4] for r in recs if r[1] not in (".", "..")):
        raise SystemExit("the source root has directories; this layout expects the flat retail disc")
    date = bytes(t1.user(root_lba)[18:25])
    krec = next(r for r in recs if r[1] == "0")
    if krec[0] != 2:
        raise SystemExit("/0 is not the root's first file: FLD_KNL loads the game directory's first file")
    k0 = t1.extent(*krec[2:4])
    if hashlib.md5(k0).hexdigest() != KERNEL_MD5:
        raise SystemExit("/0 is not the retail kernel")
    if mode1_sector(krec[2], t1.user(krec[2])) != bytes(t1.data[krec[2] * SECTOR:(krec[2] + 1) * SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    tail, text2 = split_hook(hook, sym)
    new0 = patch_kernel(k0, tail, sym)
    sysip = b"".join(t1.user(n) for n in range(16))
    kip = keri_ip(sysip, text2, sym)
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

    # New sectors after the last retail file, in the old postgap's place; a fresh postgap after them.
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
    k0_lba = put(new0)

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

    # KERI/: the retail root's records in its own sectors, `0` on the new kernel; the game reads them by its boot
    # directory (the switchboard's dir_fid).
    keri = []
    for r in recs:
        if r[1] in (".", ".."):
            continue
        sec = t1.user(r[5])
        raw = bytearray(sec[r[6]:r[6] + sec[r[6]]])
        if r[1] == "0":
            raw[2:10] = struct.pack("<I", k0_lba) + struct.pack(">I", k0_lba)
            raw[10:18] = struct.pack("<I", len(new0)) + struct.pack(">I", len(new0))
        keri.append(bytes(raw))
    content_keri = pack(root_lba, root_size, root_new, USER, keri)
    raws = {n: dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_root}
    raws[GAME_DIR] = dir_record(GAME_DIR, root_lba, root_size, True, date)
    raws[INFO_DIR] = dir_record(INFO_DIR, info_dir, USER, True, date)
    raws["XBAND"] = dir_record("XBAND", xb_dir, USER, True, date)
    content[root_new] = pack(root_new, USER, root_new, USER, [raws[n] for n in sorted(raws, key=iso_key)])
    content[info_dir] = pack(info_dir, USER, root_new, USER,
                             [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_info])
    content[xb_dir] = pack(xb_dir, USER, root_new, USER,
                           [dir_record(n, where[n][0], where[n][1], False, date) for n, _ in files_xb])

    pvd = bytearray(t1.user(16))
    dirs = sorted([(GAME_DIR, root_lba), (INFO_DIR, info_dir), ("XBAND", xb_dir)])
    entries = [("\x00", root_new, 1)] + [(n, lba, 1) for n, lba in dirs]
    ptl, ptm = path_table(entries, False), path_table(entries, True)
    lpt, mpt = struct.unpack("<I", pvd[140:144])[0], struct.unpack(">I", pvd[148:152])[0]
    if len(ptl) > USER or struct.unpack("<I", pvd[132:136])[0] > USER:
        raise SystemExit("path table does not fit one sector")

    end = nxt[0]
    t1.data = bytearray(t1.data[:last * SECTOR]) + bytearray((end + POSTGAP - last) * SECTOR)
    for n in range(16):
        t1.write_user(n, boot[n * USER:(n + 1) * USER])
    for k in range(root_size // USER):
        t1.write_user(root_lba + k, content_keri[k * USER:(k + 1) * USER])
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
    kd = mkdisc.find(check, *croot, GAME_DIR)
    kfirst = next(r for r in records(check, kd[2], kd[3]) if r[1] not in (".", ".."))
    assert kfirst[1] == "0" and check.extent(*kfirst[2:4]) == new0, "verify failed (KERI/0)"
    assert check.extent(*mkdisc.find(check, *croot, IP_NAME)[2:4]) == kip, "verify failed (KERIIP.BIN)"
    print("KERIIP.BIN   hook_boot %d bytes at %08X, AIP jsr %08X -> %08X; shared save %08X" % (
        len(text2), TEXT2, KERNEL_BASE, sym["_hook_boot"], SAVE_ADDR))
    print("KERI/0       retail kernel + hook image %d bytes (to %08X at %08X); lba %d" % (
        len(new0) - KERNEL_SIZE, sym["_image_end"], HOOK_BASE, k0_lba))
    for site, old, name in HOOKS:
        print("KERI/0       pool %08X: %08X -> %08X (%s)" % (site, old, sym[name], name[1:]))
    print("layout       root at %d, %d new sectors from %d, track %d -> %d sectors" % (
        root_new, end - last, last, old_end, end + POSTGAP))
    print("wrote        %s" % (out / (a.name + ".cue")))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
