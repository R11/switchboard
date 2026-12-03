#!/usr/bin/env python3
"""mk3dd.py: the Three Dirty Dwarves 3P online disc from the XBAND build val12 (build_id 3DD1000C; Track 01 md5
d90aadb743651196713b5780a5bb7639).

  mk3dd.py VAL12.cue OUTDIR [--hook build/hook.bin] [--name SBTDD3]     (mkonline.py SBTDD3 runs it, then mkdisc.py)

1. Every one of val12's 45 changed words (its yaml's ptr_swap sites in /RALLY/0's exe payload, LOGO.OVL, DUKSEGA.BIN,
   STAGE2/7/10/13/14.OVL) is checked against val12's value, then pointed at this hook's entry, kept (the heap carve)
   or put back to the original game's word (hooks the lockstep needs no longer: name barriers, video keepalives, the
   video player's allocation guard).
2. /RALLY/0's stub data: the hook goes where val12's XBLIBNET and halter segment were (one copy, 0x3868 bytes at
   0x060FC100), the zero pass keeps 0x060FC0F0-0x060FC0FF (the lockstep mailbox) and zeroes past the hook, the XOS
   header goes to 0x060FC000 (zeroed after) and no frontend names are copied (rebase off). Same size, same extent.
3. GAMEINFO's title becomes THREE DIRTY DWARVES 3P (the helper and Aether take a game's rules by title).
Writes OUTDIR/NAME.cue (Track 1 changed, the audio tracks linked or copied). mkdisc.py then puts the switchboard in
XBAND/XBAND.BIN with --mailbox 060FC0FC. Every changed sector is written with fresh EDC/ECC (mkcue.py); nothing else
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
VAL12_MD5 = "d90aadb743651196713b5780a5bb7639"
TITLE = b"THREE DIRTY DWARVES 3P"
MAILBOX = 0x060FC0FC                    # START's seed; the session seed at MAILBOX - 4 (hook.c MAILBOX)
LOAD = 0x06009000                       # /RALLY/0's load address (exe src 0x0600A000 = file +0x1000)
EXE = 0x06010000
OVL = 0x06060000

# val12's /RALLY/0 stub data (measured from the val12 disc): offset -> value
NAMES_DEST, REBASE, HDR_DEST, ENTRY, ZERO_N, ZERO, COPY_N, COPY = 0x31C, 0x320, 0x324, 0x328, 0x32C, 0x330, 0x368, 0x36C
VAL12_STUB = {NAMES_DEST: 0x0605F464, REBASE: 1, HDR_DEST: 0x060FC100, ENTRY: 0x06010000, ZERO_N: 7, COPY_N: 4}
VAL12_ZERO = [(0x00200000, 0x100000), (0x06004000, 0xC000), (0x0605FFC8, 0x82038), (0x060E2FC0, 0xBC40),
              (0x060EF000, 0xD100), (0x060FE2B0, 0x250), (0x060FFBB8, 0x448)]
VAL12_COPY = [(0x06002000, 0x06059FC8, 0x8000), (0x060FC100, 0x06061FC8, 0x21B0), (0x060FE500, 0x06064178, 0x16B8),
              (0x06010000, 0x0600A000, 0x4FFC8)]
HOOK_BASE, HOOK_SPAN = 0x060FC100, 0x21B0 + 0x16B8           # val12's lib + halter file area, contiguous in the file
NEW_ZERO = [(0x00200000, 0x100000), (0x06004000, 0xC000), (0x0605FFC8, 0x82038), (0x060E2FC0, 0xBC40),
            (0x060EF000, 0xD0F0), (0x060FE2B0, 0), (HOOK_BASE + HOOK_SPAN, 0x06100000 - HOOK_BASE - HOOK_SPAN)]
NEW_COPY = [(0x06002000, 0x06059FC8, 0x8000), (HOOK_BASE, 0x06061FC8, HOOK_SPAN), (0x060FE500, 0x06064178, 0),
            (0x06010000, 0x0600A000, 0x4FFC8)]
NEW_HDR_DEST = 0x060FC000               # restored there, then zeroed by the pass after it

# (file, site, val12 word, original game word, new: hook symbol / "keep" / "orig")
SITES = [
    ("0", 0x0602E8F4, 0x0605E568, 0x06040AAC, "_tdd_frame"),
    ("0", 0x0602904C, 0x0605E580, 0x0602E910, "_tdd_vbl"),
    ("0", 0x0602EC0C, 0x0605E598, 0x0602EC14, "_tdd_parse"),
    ("0", 0x06028E54, 0x0605E574, 0x06034624, "_tdd_fsinit"),
    ("0", 0x060289E4, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("0", 0x06029F18, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("0", 0x06035414, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("0", 0x06028E7C, 0x0605E61C, 0x060347FC, "_tdd_logo_load"),
    ("0", 0x06028B94, 0x0605E634, 0x060347FC, "_tdd_duk_load"),
    ("0", 0x06028BB4, 0x0605E640, 0x060315D4, "_tdd_post_video"),
    ("0", 0x0602A47C, 0x0605E5E0, 0x060351CC, "_tdd_pause_tick"),
    ("0", 0x06028E9C, 0x0605E604, 0x0602AD80, "_tdd_continue"),
    ("0", 0x0602953C, 0x0605E610, 0x0602A4FC, "_tdd_exitreq"),
    ("0", 0x06029208, 0x0605E628, 0x060346A0, "orig"),          # val12 name barriers: no barrier in lockstep
    ("0", 0x0603498C, 0x0605E628, 0x060346A0, "orig"),
    ("0", 0x06034E38, 0x0605E628, 0x060346A0, "orig"),
    ("0", 0x06021874, 0x0605EC3C, 0x06037AFC, "_tdd_nwexec_c"),
    ("0", 0x06021848, 0x0605ED3C, 0x06034CA0, "_tdd_strstop_c"),
    ("0", 0x0602E950, 0x0605E508, 0x06040B38, "_tdd_fchg"),
    ("0", 0x0602E954, 0x0605E51E, 0x0602F4F8, "_tdd_fstep"),
    ("0", 0x06029F24, 0x060FBFFC, 0x060FFFFC, "keep"),          # heap carve: the hook lives above it
    ("0", 0x06037818, 0x06037AFC, 0x06037AFC, "_tdd_ldexec"),   # the sync read loop (not a val12 site): masked loads
    ("LOGO/LOGO.OVL", 0x060619F0, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("LOGO/LOGO.OVL", 0x06061B0C, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("LOGO/LOGO.OVL", 0x06061648, 0x060FBFFC, 0x060FFFFC, "keep"),
    ("LOGO/LOGO.OVL", 0x060616A8, 0x0605E5B0, 0x0602E9B0, "_tdd_padreset"),
    ("LOGO/LOGO.OVL", 0x060618D0, 0x0605F104, 0x0600026C, "_tdd_softreset_vec"),
    ("LOGO/LOGO.OVL", 0x060601D4, 0x0605F108, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x06060344, 0x0605F108, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x060604AC, 0x0605F108, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x06061E60, 0x0605F108, 0x06000354, "_tdd_bup_vec"),
    ("LOGO/LOGO.OVL", 0x0606226C, 0x0605F108, 0x06000354, "_tdd_bup_vec"),
    ("STAGE2/STAGE2.OVL", 0x060604D4, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("STAGE7/STAGE7.OVL", 0x06060340, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("STAGE10/STAGE10.OVL", 0x0606033C, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("STAGE13/STAGE13.OVL", 0x06060328, 0x0605E5A4, 0x060347FC, "_tdd_load"),
    ("STAGE14/STAGE14.OVL", 0x0606321C, 0x0605EC3C, 0x06037AFC, "_tdd_nwexec_c"),
    ("DUKSEGA.BIN", 0x060605EC, 0x0605E58C, 0x060604E0, "_tdd_duk_vbl"),
    ("DUKSEGA.BIN", 0x060605F4, 0x0605E5B0, 0x0602E9B0, "_tdd_padreset"),
    ("DUKSEGA.BIN", 0x06060A04, 0x0605E5EC, 0x0606D770, "orig"),   # val12 video keepalives: the VBL keeps the line
    ("DUKSEGA.BIN", 0x06060F04, 0x0605E5EC, 0x0606D770, "orig"),
    ("DUKSEGA.BIN", 0x060610AC, 0x0605E5EC, 0x0606D770, "orig"),
    ("DUKSEGA.BIN", 0x060610A4, 0x0605E5F8, 0x06068F60, "orig"),
    ("DUKSEGA.BIN", 0x060600C8, 0x060FC000, 0x06100000, "keep"),
    ("DUKSEGA.BIN", 0x06061858, 0x0605E5BC, 0x06041F84, "orig"),   # val12 allocation guard (it halted to its halter)
    ("DUKSEGA.BIN", 0x060618A0, 0x0605E5C8, 0x06041F84, "orig"),
]


def u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


def put32(b, o, v):
    struct.pack_into(">I", b, o, v)


def site_off(fname, site):
    return 0x1000 + site - EXE if fname == "0" else site - OVL


def symbols(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        p = line.split()
        if len(p) == 3:
            out[p[2]] = int(p[0], 16)
    return out


def new_word(entry, sym):
    _, _, val12, orig, new = entry
    return val12 if new == "keep" else orig if new == "orig" else sym[new]


def patch_files(files, hook, sym):
    """val12's files (name -> bytes) -> ours. Refuses anything that is not val12's."""
    out = {k: bytearray(v) for k, v in files.items()}
    for e in SITES:
        f, site, val12 = e[:3]
        o = site_off(f, site)
        if u32(out[f], o) != val12:
            raise SystemExit("not val12's %s: %08X holds %08X, not %08X" % (f, site, u32(out[f], o), val12))
        put32(out[f], o, new_word(e, sym))
    b = out["0"]
    for off, v in VAL12_STUB.items():
        if u32(b, off) != v:
            raise SystemExit("not val12's /RALLY/0: stub word +%X is %08X, not %08X" % (off, u32(b, off), v))
    zero = [(u32(b, ZERO + 8 * i), u32(b, ZERO + 8 * i + 4)) for i in range(7)]
    copy = [tuple(u32(b, COPY + 12 * i + 4 * j) for j in range(3)) for i in range(4)]
    if zero != VAL12_ZERO or copy != VAL12_COPY:
        raise SystemExit("not val12's /RALLY/0: stub tables differ")
    end = sym["_hook_end"]
    if min(v for k, v in sym.items() if k.startswith("_tdd")) < HOOK_BASE or end > HOOK_BASE + HOOK_SPAN:
        raise SystemExit("hook.bin is not linked for %08X..%08X (ends %08X)" % (HOOK_BASE, HOOK_BASE + HOOK_SPAN, end))
    if len(hook) > end - HOOK_BASE:
        raise SystemExit("hook.bin longer than its own link map")
    o = 0x06061FC8 - LOAD
    b[o:o + HOOK_SPAN] = hook + bytes(HOOK_SPAN - len(hook))     # bss included: the stub copies zeros over it
    for i, (a, n) in enumerate(NEW_ZERO):
        put32(b, ZERO + 8 * i, a)
        put32(b, ZERO + 8 * i + 4, n)
    for i, t in enumerate(NEW_COPY):
        for j in range(3):
            put32(b, COPY + 12 * i + 4 * j, t[j])
    put32(b, REBASE, 0)
    put32(b, HDR_DEST, NEW_HDR_DEST)
    for a, n in NEW_ZERO:
        if a < MAILBOX + 4 and MAILBOX - 4 < a + n:
            raise SystemExit("a zero range hits the mailbox")
    for k in out:
        assert len(out[k]) == len(files[k])
    return {k: bytes(v) for k, v in out.items()}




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
    """The named files of a cue's Track 1 (test_tdd3.py reads the source and the built disc with it)."""
    cue = Path(cue).resolve()
    t1 = mkdisc.Track(cue.parent / mkdisc.parse_cue(cue)[0])
    return {p: t1.extent(*rec(t1, p)[2:4]) for p in paths}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue", help="the val12 disc's .cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"), help="the hook (hook.sym beside it)")
    ap.add_argument("--name", default="SBTDD3")
    ap.add_argument("--force", action="store_true", help="a Track 01 that is not val12's")
    a = ap.parse_args()

    src = Path(a.cue).resolve()
    files = mkdisc.parse_cue(src)
    t1 = mkdisc.Track(src.parent / files[0])
    md5 = hashlib.md5(t1.data).hexdigest()
    if md5 != VAL12_MD5 and not a.force:
        raise SystemExit("Track 01 md5 %s is not val12's %s (--force to try)" % (md5, VAL12_MD5))
    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))

    names = sorted({e[0] for e in SITES})
    recs = {n: rec(t1, "RALLY/" + n) for n in names}
    recs["GAMEINFO"] = rec(t1, "GAMEINFO/GAMEINFO.BIN")
    o = recs["0"][2] * mkdisc.SECTOR
    if mode1_sector(recs["0"][2], t1.user(recs["0"][2])) != bytes(t1.data[o:o + mkdisc.SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")

    def write_file(lba, data):
        tail = t1.extent(lba, len(data) + (-len(data) % mkdisc.USER))[len(data):]   # keep the last sector's tail
        padded = data + tail
        for k in range(len(padded) // mkdisc.USER):
            t1.data[(lba + k) * mkdisc.SECTOR:(lba + k + 1) * mkdisc.SECTOR] = \
                mode1_sector(lba + k, padded[k * mkdisc.USER:(k + 1) * mkdisc.USER])

    new = patch_files({n: t1.extent(recs[n][2], recs[n][3]) for n in names}, hook, sym)
    for n in names:
        write_file(recs[n][2], new[n])
    g = bytearray(t1.extent(recs["GAMEINFO"][2], recs["GAMEINFO"][3]))
    g[8:72] = TITLE.ljust(64, b"\x00")
    write_file(recs["GAMEINFO"][2], bytes(g))

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 1).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    for f in files[1:]:
        link_or_copy(src.parent / f, out / f)
    cue = out / (a.name + ".cue")
    with open(cue, "w", newline="\n") as f:
        f.write(src.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1))
    print("%s: %d files changed, GAMEINFO title %s" % (cue, len(names) + 1, TITLE.decode()))


if __name__ == "__main__":
    main()
