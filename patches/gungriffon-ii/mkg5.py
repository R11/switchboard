#!/usr/bin/env python3
"""mkg5.py: the Gungriffon II 2P online disc (the lockstep wire) from eaudunord's Gungriffon II XBAND build G5 (Track 01
md5 3525980b0686cd79bc37107a49f887ed).

  mkg5.py G5.cue OUTDIR [--hook build/hook.bin] [--name SBGG2]     (mkonline.py SBGG2 runs it, then mkdisc.py)

1. /GAME2/0 (G5's stub, retail /0 and its glue, which the stub copies to 0x002EC000): the stub's record-check call
   and the glue game layer's 11 pool words into its modem transport (exchange x3, connect, open x4, pump x2, VBL
   service) are checked against G5's words and pointed at this hook's entries; the hook replaces its transport's code
   (0x002EC400-0x002EE1FF, file 0x4400-0x61FF), zeros after it; the IP block's CD wait (0x060037BC, file 0x97BC, 12
   bytes) jumps to the hook. Nothing else in the file changes.
2. The game's own A+B+C+Start soft resets off (HALFWORDS): ROBSYS.BIN's 4 detector stores become nop, the pad
   routine's branch past the soft-reset jump in /2 and /1 becomes unconditional.
3. GAMEINFO's title becomes GUNGRIFFON II 2P (the helper and Aether take a game's rules by title).
Writes OUTDIR/NAME.cue (Track 01 changed, the audio tracks linked or copied). mkdisc.py then puts the switchboard in
XBAND/XBAND.BIN with --mailbox 06005FFC (the default address; the hook reads it in the stub's record check, before the
stub's IP copy wipes it). Every changed sector is written with fresh EDC/ECC (R11's mkcue.py); nothing else on the disc changes. Never writes
to the source. verify() is the read-back (test_g5.py runs it on the built disc)."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
import mkdisc  # noqa: E402
from mkdisc import link_or_copy, mode1_sector  # noqa: E402
G5_MD5 = "3525980b0686cd79bc37107a49f887ed"
TITLE = b"GUNGRIFFON II 2P"
MAILBOX = 0x06005FFC     # mkdisc.py's default; mkonline.py passes it anyway
GLUE, GLUE_OFF, GLUE_LEN = 0x002EC000, 0x4000, 0x4000      # the stub copies file 0x4000-0x7FFF here
HOOK_BASE, HOOK_END = 0x002EC400, 0x002EE200               # G5's transport code; the game layer starts at 0x002EE200
STUB_LOAD = 0x06009000                                      # FLD_KNL loads /GAME2/0 here (stub pools are PC-relative)

# (address, G5's word, the hook entry). Address: 0x0600xxxx = the stub (file +addr-0x06009000), 0x002Exxxx = glue.
SITES = [
    (0x060090EC, 0x002EE9B8, "_g5_record"),     # the stub's call of the record check, before its IP copy
    (0x002EE610, 0x002ED4F0, "_g5_xbattle"),    # 0x002EE498's exchange (ROBSYS frame)
    (0x002EE830, 0x002ED4F0, "_g5_xmenu"),      # 0x002EE6D8's exchange (/2 pad read)
    (0x002EE99C, 0x002ED4F0, "_g5_xconfig"),    # 0x002EE83C's exchange (versus start)
    (0x002EE480, 0x002ED9C8, "_g5_conn"),       # 0x002EE3E0's connect (masked)
    (0x002EE488, 0x002ED44C, "_g5_open"),
    (0x002EE5F0, 0x002ED44C, "_g5_open"),
    (0x002EE818, 0x002ED44C, "_g5_open"),
    (0x002EE990, 0x002ED44C, "_g5_open"),
    (0x002EE9AC, 0x002EDD80, "_g5_pump"),       # the config loop
    (0x002EEBC0, 0x002EDD80, "_g5_pump"),       # the barrier loop (0x002EEB6C)
    (0x002EE3D8, 0x002EDCB4, "_g5_vbl"),        # G5's VBL chain (0x002EE380)
]
# The IP's CD wait (retail IP code in /GAME2/0's IP block, file 0x8000 -> 0x06002000): its first 12 bytes become
# mov.l @(4,pc),r0 / jmp @r0 / nop / nop / .long _g5_cdwait (the caller's PR is kept, so the hook returns to it).
IP_BASE, IP_OFF = 0x06002000, 0x8000
CDWAIT = 0x060037BC
CDWAIT_OLD = bytes.fromhex("4F22E300D43C7FFC2F320002")
ENTRIES = sorted({s[2] for s in SITES} | {"_g5_cdwait"})
# The game's own A+B+C+Start soft reset is off online (the helper's leave replaces it): ROBSYS's four flag stores
# become nop, and /2's and /1's soft-reset branch (bf over the jump) becomes bra.
ROBSYS, ROBSYS_LOAD = "GAME2/ROBSYS.BIN", 0x0600E800
SOFTRESET = [0x0600FE36, 0x0600FF58, 0x06010044, 0x060101D6]
# (file, load address, address, G5's halfword, ours)
HALFWORDS = [(ROBSYS, ROBSYS_LOAD, a, 0x2ED0, 0x0009) for a in SOFTRESET] + [
    ("GAME2/2", 0x0600E800, 0x06023B20, 0x8B07, 0xA007),
    ("GAME2/1", 0x0600E800, 0x060106EC, 0x8B07, 0xA007)]
HW_FILES = sorted({h[0] for h in HALFWORDS})


def cdwait_bytes(sym):
    return bytes.fromhex("D001402B00090009") + struct.pack(">I", sym["_g5_cdwait"])
# G5's own words that point into the hook's range and are not calls (measured: G5 /GAME2/0): bytes that decode as a
# branch, and one pool word of a transport routine only G5's dispatch table (0x002EC080) reaches, which nothing
# kept loads. They stay as G5 has them.
KNOWN = [(0x002EC002, 0x002ECAB0),      # the record area's file bytes (the record is written over them at boot)
         (0x002EC3A0, 0x002ECBB4),      # dispatch entry 8 (0x002EC38C)'s pool: the table has no caller left
         (0x002EE36A, 0x002ED64E),      # 0x002EE27C's pool word 0x0604A970, as a bra
         (0x002EE37E, 0x002ED70A)]      # 0x002EE27C's pool word 0x0604A9C4, as a bra


def u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


def put32(b, o, v):
    struct.pack_into(">I", b, o, v)


def file_off(addr):
    return addr - STUB_LOAD if addr >= STUB_LOAD else GLUE_OFF + addr - GLUE


def symbols(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        p = line.split()
        if len(p) == 3:
            out[p[2]] = int(p[0], 16)
    return out


def patch_files(files, hook, sym):
    """G5's files ({"GAME2/0": bytes, "GAMEINFO/GAMEINFO.BIN": bytes}) -> ours. Refuses anything that is not G5's."""
    b = bytearray(files["GAME2/0"])
    if len(b) != 0x10000:
        raise SystemExit("not G5's /GAME2/0: %d bytes" % len(b))
    for addr, old, entry in SITES:
        o = file_off(addr)
        if u32(b, o) != old:
            raise SystemExit("not G5's /GAME2/0: %08X holds %08X, not %08X" % (addr, u32(b, o), old))
    co = IP_OFF + CDWAIT - IP_BASE
    if bytes(b[co:co + 12]) != CDWAIT_OLD:
        raise SystemExit("not G5's /GAME2/0: the IP's CD wait at %08X is %s" % (CDWAIT, bytes(b[co:co + 12]).hex()))
    hw = {f: bytearray(files[f]) for f in HW_FILES}
    for f, load, a, old, new in HALFWORDS:
        if struct.unpack_from(">H", hw[f], a - load)[0] != old:
            raise SystemExit("not G5's %s: %08X is not %04X" % (f, a, old))
        struct.pack_into(">H", hw[f], a - load, new)
    if "_g5_hold" in sym:
        raise SystemExit("hook.bin is a DIAG build (its fatal holds): make clean all first")
    end = sym["_hook_end"]
    if min(sym[e] for e in ENTRIES) < HOOK_BASE or end > HOOK_END:
        raise SystemExit("hook.bin is not linked for %08X..%08X (ends %08X)" % (HOOK_BASE, HOOK_END, end))
    if len(hook) > end - HOOK_BASE:
        raise SystemExit("hook.bin longer than its own link map")
    for addr, _, entry in SITES:
        put32(b, file_off(addr), sym[entry])
    b[co:co + 12] = cdwait_bytes(sym)
    o = file_off(HOOK_BASE)
    b[o:file_off(HOOK_END)] = hook + bytes(HOOK_END - HOOK_BASE - len(hook))   # bss ships as zeros
    g = bytearray(files["GAMEINFO/GAMEINFO.BIN"])
    g[8:72] = TITLE.ljust(64, b"\x00")
    out = {"GAME2/0": bytes(b), "GAMEINFO/GAMEINFO.BIN": bytes(g)}
    out.update({f: bytes(v) for f, v in hw.items()})
    return out


def kept_refs(b):
    """What the stub (file 0x0000-0x0FFF) and the glue outside the hook point into the hook's range: every pool word a
    mov.l loads, as (pool word address, value), and every bra/bsr/bcc target, as (instruction address, target)."""
    out = []

    def s12(x):
        return x - 4096 if x & 0x800 else x

    def s8(x):
        return x - 256 if x & 0x80 else x
    for lo, hi in ((0, 0x1000), (file_off(GLUE), file_off(HOOK_BASE)), (file_off(HOOK_END), GLUE_OFF + GLUE_LEN)):
        for o in range(lo, hi, 2):
            op = struct.unpack_from(">H", b, o)[0]
            pc = STUB_LOAD + o if o < 0x1000 else GLUE + o - GLUE_OFF
            if op >> 12 == 0xD:
                a = ((pc + 4) & ~3) + (op & 0xFF) * 4
                if lo <= file_off(a) <= hi - 4 and HOOK_BASE <= u32(b, file_off(a)) & 0xDFFFFFFF < HOOK_END:
                    out.append((a, u32(b, file_off(a))))
            elif op >> 12 in (0xA, 0xB) and HOOK_BASE <= pc + 4 + s12(op & 0xFFF) * 2 < HOOK_END:
                out.append((pc, pc + 4 + s12(op & 0xFFF) * 2))
            elif op >> 12 == 8 and (op >> 8) & 15 in (9, 0xB, 0xD, 0xF) and HOOK_BASE <= pc + 4 + s8(op & 0xFF) * 2 < HOOK_END:
                out.append((pc, pc + 4 + s8(op & 0xFF) * 2))
    return sorted(set(out))


def verify(old, new, hook, sym):
    """The read-back: [] when GREEN, else what failed."""
    fails = []
    a, b = old["GAME2/0"], new["GAME2/0"]
    sites = {file_off(s[0]) for s in SITES}
    for i in range(len(a)):
        co = IP_OFF + CDWAIT - IP_BASE
        if a[i] != b[i] and (i & ~3) not in sites and not file_off(HOOK_BASE) <= i < file_off(HOOK_END) and \
                not co <= i < co + 12:
            fails.append("/GAME2/0 +%X changed outside the sites and the hook" % i)
            break
    for addr, _, entry in SITES:
        if u32(b, file_off(addr)) != sym[entry]:
            fails.append("%08X does not hold %s" % (addr, entry))
    co = IP_OFF + CDWAIT - IP_BASE
    if b[co:co + 12] != cdwait_bytes(sym):
        fails.append("the IP's CD wait does not jump to _g5_cdwait")
    o = file_off(HOOK_BASE)
    if b[o:o + len(hook)] != hook or any(b[o + len(hook):file_off(HOOK_END)]):
        fails.append("hook image or its zero tail differs")
    # the ledger: what still points into the hook's range is exactly the sites, each at its entry
    got, want = kept_refs(b), sorted([(s[0], sym[s[2]]) for s in SITES] + KNOWN)
    if got != want:
        fails.append("references into the hook's range %s, not the sites %s" % (
            " ".join("%08X->%08X" % r for r in got if r not in want) or "-",
            " ".join("%08X->%08X" % r for r in want if r not in got) or "-"))
    for f in HW_FILES:
        fa, fb = old[f], new[f]
        want = {a - load: v for g, load, a, _, v in HALFWORDS if g == f}
        diff = {i & ~1 for i in range(len(fa)) if fa[i] != fb[i]}
        if len(fa) != len(fb) or diff != set(want) or \
                any(struct.unpack_from(">H", fb, o)[0] != v for o, v in want.items()):
            fails.append("%s: changed at %s, not only its soft-reset edits" % (
                f, " ".join("+%X" % o for o in sorted(diff ^ set(want))) or "the right places, to other values"))
    if new["GAMEINFO/GAMEINFO.BIN"][8:8 + len(TITLE) + 1] != TITLE + b"\x00":
        fails.append("GAMEINFO title")
    ga, gb = old["GAMEINFO/GAMEINFO.BIN"], new["GAMEINFO/GAMEINFO.BIN"]
    if ga[:8] != gb[:8] or ga[72:] != gb[72:]:
        fails.append("GAMEINFO changed outside the title")
    return fails


def track(cue):
    cue = Path(cue).resolve()
    files = mkdisc.parse_cue(cue)
    return files, mkdisc.Track(cue.parent / files[0])


def find_rec(t1, path):
    pvd = t1.user(16)
    d = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    parts = path.split("/")
    for p in parts[:-1]:
        r = mkdisc.find(t1, d[0], d[1], p)
        d = r[2], r[3]
    return mkdisc.find(t1, d[0], d[1], parts[-1])


def read_files(cue):
    _, t1 = track(cue)
    out = {}
    for p in ["GAME2/0", "GAMEINFO/GAMEINFO.BIN"] + HW_FILES:
        r = find_rec(t1, p)
        out[p] = t1.extent(r[2], r[3])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue", help="the G5 disc's .cue")
    ap.add_argument("outdir")
    ap.add_argument("--hook", default=str(HERE / "build" / "hook.bin"), help="the hook (hook.sym beside it)")
    ap.add_argument("--name", default="SBGG2")
    ap.add_argument("--force", action="store_true", help="a Track 01 that is not G5's")
    a = ap.parse_args()

    src = Path(a.cue).resolve()
    files, t1 = track(src)
    md5 = hashlib.md5(t1.data).hexdigest()
    if md5 != G5_MD5 and not a.force:
        raise SystemExit("Track 01 md5 %s is not G5's %s (--force to try)" % (md5, G5_MD5))
    hook = Path(a.hook).read_bytes()
    sym = symbols(Path(a.hook).with_suffix(".sym"))
    recs = {p: find_rec(t1, p) for p in ["GAME2/0", "GAMEINFO/GAMEINFO.BIN"] + HW_FILES}
    old = {p: t1.extent(r[2], r[3]) for p, r in recs.items()}
    o = recs["GAME2/0"][2] * mkdisc.SECTOR
    if mode1_sector(recs["GAME2/0"][2], t1.user(recs["GAME2/0"][2])) != bytes(t1.data[o:o + mkdisc.SECTOR]):
        raise SystemExit("EDC/ECC rebuild does not reproduce the original sector; refusing")
    new = patch_files(old, hook, sym)
    bad = verify(old, new, hook, sym)
    if bad:
        raise SystemExit("read-back RED: " + "; ".join(bad))

    def write_file(lba, data):
        tail = t1.extent(lba, len(data) + (-len(data) % mkdisc.USER))[len(data):]   # keep the last sector's tail
        padded = data + tail
        for k in range(len(padded) // mkdisc.USER):
            t1.data[(lba + k) * mkdisc.SECTOR:(lba + k + 1) * mkdisc.SECTOR] = \
                mode1_sector(lba + k, padded[k * mkdisc.USER:(k + 1) * mkdisc.USER])

    for p, r in recs.items():
        write_file(r[2], new[p])
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    t1_name = "%s (Track 01).bin" % a.name
    (out / t1_name).write_bytes(t1.data)
    for f in files[1:]:
        link_or_copy(src.parent / f, out / f)
    cue = out / (a.name + ".cue")
    with open(cue, "w", newline="\n") as f:
        f.write(src.read_text().replace('"%s"' % files[0], '"%s"' % t1_name, 1))
    print("%s: /GAME2/0 (%d sites, hook %d B), the soft resets off, GAMEINFO %s" % (cue, len(SITES), len(hook),
                                                                                  TITLE.decode()))


if __name__ == "__main__":
    main()
