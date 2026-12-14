#!/usr/bin/env python3
"""Build a copy of Saturn Bomberman (USA) with the network pad hook.

  mkbomb.py SRC.cue OUTDIR [--hook build/hook.bin] [--name BM8] [--loader LOADER.BIN]

Appends build/hook.bin to XBAND/H2HLIBUS.BIN (loaded at 0x06002F00; the hook links at 0x06005194) and moves the
file to the extent of XBAND/THEME00/XBANDSET.BMP (an XBAND OS screen the switchboard never shows: H2HLIBUS's own
5 sectors end at 0x06005700), writes the hook's .text2 over 0KRNL.BIN's network-mode round sync (never run in a local game), and points two 0KRNL.BIN literals at it: SBL's per-get in the vblank pad
read, and the input task's per-frame copy; H2HLIBUS's modem power cycle and UART init go through the hook too. The root's first file `0` (the US disc's NetLink launcher) becomes the
XBAND LOADER.BIN of Sega's H2H library, and the IP's first-read address its 0x00280000, as on the other XBAND discs:
with a modem the LOADER boots XBAND/XBAND.BIN (the switchboard after mkdisc.py), without one the game runs locally.
New Track 01 with fresh EDC/ECC, new cue beside the untouched tracks. Never writes to SRC.
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from mkdisc import SECTOR, USER, Track, find, link_or_copy, mode1_sector, parse_cue  # noqa: E402

LIB_BASE = 0x06002F00
HOOK_BASE = 0x06005194
LIB_END = 0x06005FF8             # hook.ld's _hook_max: the switchboard's seeds
LIB_HOME = ("THEME00", "XBANDSET.BMP")
TEXT2, TEXT2_END = 0x060295F4, 0x060296B4      # hook.ld's .text2: 0KRNL.BIN's network-mode round sync body
KRNL_BASE = 0x06006000
KRNL_MD5 = "1838edbb4add33a42f379a8f5e23e1ff"
GETPER = 0x06098EA4
GETPER_LIT = 0x06007514          # literal loaded by the vblank pad read at 0x06007478
STEP = 0x06029364
STEP_LIT = 0x060070D0            # literal loaded by the input task at 0x06007024
SAVE_PREFIX = 0x060B6B58         # "%s%02d"'s prefix for every save file: the online disc's own saves, never retail's
SAVE_NAMES = (b"BOMBERSS_", b"BOMBERSO_")
POWER_CYCLE, UART_INIT = 0x060038C4, 0x06004880
LIB_LITS = ((0x06004B1C, POWER_CYCLE, "_hook_power_cycle"), (0x06004B58, POWER_CYCLE, "_hook_power_cycle"),
            (0x06004634, UART_INIT, "_hook_uart_init"), (0x06004C10, UART_INIT, "_hook_uart_init"))
LOADER = HERE.parent.parent / "lib" / "LOADER.BIN"
LOADER_MD5 = "24302e3f9f63a0dcf94ac76704d980e5"
LOADER_ADDR = 0x00280000
IP_FIRST_READ = 0xF0
IP_JUMP_LIT = 0xE28              # the IP's own code is `jmp` to this literal (the launcher's address)


def symbols(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        w = line.split()
        if len(w) == 3:
            out[w[2]] = int(w[0], 16)
    return out


def rewrite_file(t1, rec, data):
    """Write data over a file's extent (must fit its sectors) and set its directory size."""
    _, _, lba, size, _, rsec, roff = rec
    if len(data) > -(-size // USER) * USER:
        raise SystemExit("%s: %d bytes do not fit the extent" % (rec[1], len(data)))
    padded = data + b"\x00" * (-len(data) % USER)
    for k in range(len(padded) // USER):
        t1.write_user(lba + k, padded[k * USER:(k + 1) * USER])
    sec = bytearray(t1.user(rsec))
    sec[roff + 10:roff + 18] = struct.pack("<I", len(data)) + struct.pack(">I", len(data))
    t1.write_user(rsec, bytes(sec))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"))
    ap.add_argument("--name", default="BM8")
    ap.add_argument("--loader", default=str(LOADER))
    a = ap.parse_args()

    src_cue = Path(a.cue).resolve()
    files = parse_cue(src_cue)
    t1 = Track(src_cue.parent / files[0])
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]

    bom = find(t1, *root, "BOMSS")
    krec = find(t1, bom[2], bom[3], "0KRNL.BIN")
    krnl = bytearray(t1.extent(*krec[2:4]))
    if hashlib.md5(krnl).hexdigest() != KRNL_MD5:
        raise SystemExit("0KRNL.BIN is not the MK-81070 V1.003 one this patch was written for")
    xb = find(t1, *root, "XBAND")
    lrec = find(t1, xb[2], xb[3], "H2HLIBUS.BIN")
    lib = t1.extent(*lrec[2:4])
    if LIB_BASE + len(lib) > HOOK_BASE:
        raise SystemExit("H2HLIBUS.BIN overlaps the hook")

    o = lrec[2] * SECTOR
    if mode1_sector(lrec[2], t1.user(lrec[2])) != bytes(t1.data[o:o + SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    if sym["_hook_getper"] != HOOK_BASE:
        raise SystemExit("hook_getper is not at %08X" % HOOK_BASE)
    hook, text2 = hook[:sym["_hook_end"] - HOOK_BASE], hook[sym["_hook_end"] - HOOK_BASE:]
    if sym.get("_text2", TEXT2) != TEXT2 or TEXT2 + len(text2) > TEXT2_END:
        raise SystemExit("hook .text2 is not at %08X or runs past %08X" % (TEXT2, TEXT2_END))
    lib = bytearray(lib)
    for lit, old, name in LIB_LITS:
        off = lit - LIB_BASE
        if struct.unpack(">I", lib[off:off + 4])[0] != old:
            raise SystemExit("H2HLIBUS.BIN literal at %08X is not %08X" % (lit, old))
        lib[off:off + 4] = struct.pack(">I", sym[name])
    newlib = bytes(lib) + b"\x00" * (HOOK_BASE - LIB_BASE - len(lib)) + hook
    if LIB_BASE + len(newlib) > LIB_END:
        raise SystemExit("hook too big: ends at %08X, past %08X" % (LIB_BASE + len(newlib), LIB_END))
    th = find(t1, xb[2], xb[3], LIB_HOME[0])
    home = find(t1, th[2], th[3], LIB_HOME[1])
    sec = bytearray(t1.user(lrec[5]))
    sec[lrec[6] + 2:lrec[6] + 10] = struct.pack("<I", home[2]) + struct.pack(">I", home[2])
    t1.write_user(lrec[5], bytes(sec))
    lrec = find(t1, xb[2], xb[3], "H2HLIBUS.BIN")
    if lrec[2] != home[2]:
        raise SystemExit("H2HLIBUS.BIN did not move")
    rewrite_file(t1, (None, None, home[2], home[3]) + tuple(lrec[4:]), newlib)

    for lit, old, new in ((GETPER_LIT, GETPER, HOOK_BASE), (STEP_LIT, STEP, sym["_hook_step"])):
        off = lit - KRNL_BASE
        if struct.unpack(">I", krnl[off:off + 4])[0] != old:
            raise SystemExit("literal at %08X is not %08X" % (lit, old))
        krnl[off:off + 4] = struct.pack(">I", new)
    krnl[TEXT2 - KRNL_BASE:TEXT2 - KRNL_BASE + len(text2)] = text2
    off = SAVE_PREFIX - KRNL_BASE
    if krnl[off:off + 9] != SAVE_NAMES[0]:
        raise SystemExit("save name prefix at %08X is not %r" % (SAVE_PREFIX, SAVE_NAMES[0]))
    krnl[off:off + 9] = SAVE_NAMES[1]
    rewrite_file(t1, krec, bytes(krnl))

    loader = Path(a.loader).read_bytes()
    if hashlib.md5(loader).hexdigest() != LOADER_MD5:
        raise SystemExit("%s is not the XBAND LOADER.BIN this was tested with" % a.loader)
    rewrite_file(t1, find(t1, *root, "0"), loader)
    ip = bytearray(t1.user(0) + t1.user(1))
    if struct.unpack(">I", ip[IP_FIRST_READ:IP_FIRST_READ + 4])[0] != 0x06010000:
        raise SystemExit("IP first-read address is not the launcher's 06010000")
    if struct.unpack(">I", ip[IP_JUMP_LIT:IP_JUMP_LIT + 4])[0] != 0x06010000:
        raise SystemExit("IP code does not jump through %X" % IP_JUMP_LIT)
    for off in (IP_FIRST_READ, IP_JUMP_LIT):
        ip[off:off + 4] = struct.pack(">I", LOADER_ADDR)
    t1.write_user(0, bytes(ip[:USER]))
    t1.write_user(1, bytes(ip[USER:]))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    cue_text = src_cue.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1)
    for f in files[1:]:
        if not (out / f).exists():
            link_or_copy(src_cue.parent / f, out / f)
    (out / ("%s.cue" % a.name)).write_text(cue_text)

    check = Track(out / t1_name)
    assert check.extent(*find(check, xb[2], xb[3], "H2HLIBUS.BIN")[2:4]) == newlib, "verify failed (lib)"
    assert check.extent(*find(check, bom[2], bom[3], "0KRNL.BIN")[2:4]) == bytes(krnl), "verify failed (krnl)"
    print("H2HLIBUS.BIN %d -> %d bytes, hook %d bytes at %08X" % (len(lib), len(newlib), len(hook), HOOK_BASE))
    print("H2HLIBUS.BIN modem power cycle and UART init through the hook (%d literals)" % len(LIB_LITS))
    print("0KRNL.BIN    literals %08X -> %08X, %08X -> %08X" % (GETPER_LIT, HOOK_BASE, STEP_LIT, sym["_hook_step"]))
    print("0KRNL.BIN    .text2 %d bytes at %08X" % (len(text2), TEXT2))
    print("0KRNL.BIN    save files %s01.. (retail: %s01..)" % (SAVE_NAMES[1].decode(), SAVE_NAMES[0].decode()))
    print("0            XBAND LOADER.BIN (%d bytes), IP first read %08X" % (len(loader), LOADER_ADDR))
    print("wrote        %s" % (out / ("%s.cue" % a.name)))
    print("track01      md5 %s" % hashlib.md5(t1.data).hexdigest())


if __name__ == "__main__":
    main()
