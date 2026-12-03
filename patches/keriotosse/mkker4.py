#!/usr/bin/env python3
"""mkker4.py: the Keriotosse 4P online disc from Aether's K10a XBAND build (Keriotosse! XBAND K10a, Track 01 md5
d0fc4bbcf3741c69739ef2a160dfa4fd).

  mkker4.py K10A.cue OUTDIR [--hook build/hook.bin] [--name SBKER4]     (mkonline.py SBKER4 runs it, then mkdisc.py)

1. /KERI/0 (K10a's stub, kernel, IP tail, XBLIBNET and glue) gets build/hook.bin in the glue's place, the kernel's
   three hook words point at the hook, and two stub data words change: no name copy into the old glue
   (rebase off) and the zero pass keeps 0x060F3BF0-0x060F3BFF, the lockstep mailbox. Same size, same extent.
2. GAMEINFO's title becomes KERIOTOSSE 4P (the helper and Aether take a game's rules by title).
Writes OUTDIR/NAME.cue (Track 01 changed, the audio tracks linked or copied). mkdisc.py then puts the switchboard in
XBAND/XBAND.BIN with --mailbox 060F3BFC. Every changed sector is written with fresh EDC/ECC (mkcue.py); nothing else
on the disc changes. Never writes to the source."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
import mkdisc  # noqa: E402
from mkdisc import link_or_copy, mode1_sector  # noqa: E402
K10A_MD5 = "d0fc4bbcf3741c69739ef2a160dfa4fd"
TITLE = b"KERIOTOSSE 4P"
MAILBOX = 0x060F3BFC                    # START's seed; the session seed at MAILBOX - 4 (hook.c MAILBOX)
LOAD = 0x06009000                       # /KERI/0's load address (RALLY_IP first read)

# K10a's /KERI/0 stub data (measured from the K10a disc): offset -> value
STUB_NAMES_DEST, STUB_REBASE, STUB_HDR_DEST, STUB_ENTRY = 0x248, 0x24C, 0x250, 0x254
STUB_ZERO_N, STUB_ZERO = 0x258, 0x25C   # 6 x {addr, size}
STUB_COPY_N, STUB_COPY = 0x28C, 0x290   # 4 x {dst, src, size}
K10A_STUB = {STUB_NAMES_DEST: 0x060FA9A0, STUB_REBASE: 1, STUB_HDR_DEST: 0x060F3C00, STUB_ENTRY: 0x06004000,
             STUB_ZERO_N: 6, STUB_COPY_N: 4}
K10A_ZERO = [(0x00200000, 0x100000), (0x060170E8, 0xCAF18), (0x060E2FC0, 0xBC40), (0x060EF000, 0x4C00),
             (0x060F5DB0, 0x250), (0x060FB790, 0x4870)]
K10A_COPY = [(0x06002000, 0x0601D0E8, 0x8000), (0x060F3C00, 0x060250E8, 0x21B0), (0x060F6000, 0x06027298, 0x5790),
             (0x06004000, 0x0600A000, 0x130E8)]
GLUE_ENTRY, KERNEL_ENTRY = 2, 3
ZERO_BELOW_LIB = 3                      # 0x060EF000-0x060F3C00: the mailbox's 16 bytes come off its end
MAILBOX_KEEP = 0x10
# kernel hook words (pool literals in /0, K10a yaml ptr_swap sites) -> K10a glue value, hook symbol
HOOKS = [(0x060040A4, 0x060F9384, "_ker_early_init"), (0x060042E0, 0x060F93C8, "_ker_main_top"),
         (0x060042FC, 0x060F9468, "_ker_dispatch")]
KERNEL_ORIG = [(0x060040A4, 0x0600B024), (0x060042E0, 0x06012570), (0x060042FC, 0x0601D000)]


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


def patch_keri0(k0, hook, sym):
    """K10a's /KERI/0 -> ours. Refuses anything that is not K10a's layout."""
    b = bytearray(k0)
    for off, v in K10A_STUB.items():
        if u32(b, off) != v:
            raise SystemExit("not K10a's /KERI/0: stub word +%X is %08X, not %08X" % (off, u32(b, off), v))
    zero = [(u32(b, STUB_ZERO + 8 * i), u32(b, STUB_ZERO + 8 * i + 4)) for i in range(6)]
    copy = [tuple(u32(b, STUB_COPY + 12 * i + 4 * j) for j in range(3)) for i in range(4)]
    if zero != K10A_ZERO or copy != K10A_COPY:
        raise SystemExit("not K10a's /KERI/0: stub tables differ")
    kdst, ksrc, _ = copy[KERNEL_ENTRY]
    for site, old, name in HOOKS:
        o = ksrc - LOAD + site - kdst
        if u32(b, o) != old:
            raise SystemExit("not K10a's kernel: %08X holds %08X" % (site, u32(b, o)))
        put32(b, o, sym[name])
    gdst, gsrc, gsize = copy[GLUE_ENTRY]
    end = sym["_hook_end"]
    if sym["_ker_vbl_isr"] != gdst or end > gdst + gsize:
        raise SystemExit("hook.bin is not linked for %08X..%08X (ends %08X)" % (gdst, gdst + gsize, end))
    if len(hook) > end - gdst:
        raise SystemExit("hook.bin longer than its own link map")
    o = gsrc - LOAD
    b[o:o + gsize] = hook + bytes(gsize - len(hook))        # bss included: the stub copies zeros over it
    put32(b, STUB_REBASE, 0)                                # no name copy (it would land in the hook at 0x060FA9A0)
    za, zs = zero[ZERO_BELOW_LIB]
    if not za + zs - MAILBOX_KEEP <= MAILBOX - 4 < MAILBOX + 4 <= za + zs:
        raise SystemExit("mailbox outside the zero range it is cut from")
    put32(b, STUB_ZERO + 8 * ZERO_BELOW_LIB + 4, zs - MAILBOX_KEEP)
    assert len(b) == len(k0)
    return bytes(b)


def rec(t1, path):
    """The directory record of a '/'-separated path under the disc's root."""
    pvd = t1.user(16)
    d = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    parts = path.split("/")
    for p in parts[:-1]:
        r = mkdisc.find(t1, d[0], d[1], p)
        d = r[2], r[3]
    return mkdisc.find(t1, d[0], d[1], parts[-1])


def read_files(cue, paths):
    """The named files of a cue's Track 01 (test_k4p.py reads the source and the built disc with it)."""
    cue = Path(cue).resolve()
    t1 = mkdisc.Track(cue.parent / mkdisc.parse_cue(cue)[0])
    return {p: t1.extent(*rec(t1, p)[2:4]) for p in paths}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue", help="the K10a disc's .cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"), help="the hook (hook.sym beside it)")
    ap.add_argument("--name", default="SBKER4")
    ap.add_argument("--force", action="store_true", help="a Track 01 that is not K10a's")
    a = ap.parse_args()

    src = Path(a.cue).resolve()
    files = mkdisc.parse_cue(src)
    t1 = mkdisc.Track(src.parent / files[0])
    md5 = hashlib.md5(t1.data).hexdigest()
    if md5 != K10A_MD5 and not a.force:
        raise SystemExit("Track 01 md5 %s is not K10a's %s (--force to try)" % (md5, K10A_MD5))
    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    k0 = rec(t1, "KERI/0")
    gi = rec(t1, "GAMEINFO/GAMEINFO.BIN")

    o = k0[2] * mkdisc.SECTOR
    if mode1_sector(k0[2], t1.user(k0[2])) != bytes(t1.data[o:o + mkdisc.SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    def write_file(lba, data):
        padded = data + bytes(-len(data) % mkdisc.USER)
        tail = t1.extent(lba, len(padded))[len(data):]            # keep what the last sector held past the file
        padded = data + tail
        for k in range(len(padded) // mkdisc.USER):
            t1.data[(lba + k) * mkdisc.SECTOR:(lba + k + 1) * mkdisc.SECTOR] = \
                mode1_sector(lba + k, padded[k * mkdisc.USER:(k + 1) * mkdisc.USER])

    new0 = patch_keri0(t1.extent(k0[2], k0[3]), hook, sym)
    write_file(k0[2], new0)
    g = bytearray(t1.extent(gi[2], gi[3]))
    g[8:72] = TITLE.ljust(64, b"\x00")
    write_file(gi[2], bytes(g))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    for f in files[1:]:
        link_or_copy(src.parent / f, out / f)
    cue = out / (a.name + ".cue")
    with open(cue, "w", newline="\n") as f:
        f.write(src.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1))
    print("%s: /KERI/0 lba %d (%d B), GAMEINFO title %s" % (cue, k0[2], len(new0), TITLE.decode()))


if __name__ == "__main__":
    main()
