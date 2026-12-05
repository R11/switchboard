"""Name library functions in a raw SH-2 image with FLIRT .sig files.

    python3 flirt_scan.py IMAGE BASE [-o OUT.tsv] [--sigs DIR] [--sig NAME ...]

IMAGE is the file as it sits in memory (no header), BASE its load address in hex. Every 2-byte-aligned offset is
tried against every signature. Output, one row per public name: address, sig, name, module length (tab separated,
sorted). DIR defaults to $SATURN_FLIRT_SIGS; every *.sig in it is used unless --sig names some.

LGPL-3.0, like flirt_parse.py: its matcher (node_match, module_match, walk) follows ApplySig's match_node_pattern,
match_module and match_node. Licence texts: tools/LICENSE-LGPL-3.0 and tools/LICENSE-GPL-3.0.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flirt_parse as fp  # noqa: E402

SIG_ENV = 'SATURN_FLIRT_SIGS'


def node_match(node, buf, off):
    if len(buf) < off + len(node.pattern):
        return False
    for i, (p, v) in enumerate(zip(node.pattern, node.variant_mask)):
        if not v and buf[off + i] != p:
            return False
    return True


def module_match(m, buf, off):
    if off + m.crc_length > len(buf):
        return False
    if m.crc_length and m.crc16 != fp.crc16(buf[off:off + m.crc_length]):
        return False
    for tb in m.tail_bytes:
        o = off + m.crc_length + tb.offset
        if o >= len(buf) or buf[o] != tb.value:
            return False
    return True


def walk(node, buf, off, hits):
    if not node_match(node, buf, off):
        return False
    for c in node.children:
        if walk(c, buf, off + node.length, hits):
            return True
    for m in node.modules:
        if module_match(m, buf, off + node.length):
            hits.append(m)
            return True
    return False


def scan(buf, base, sig):
    """[(address, name, module length)] for one parsed .sig over one image."""
    out = []
    for a in range(0, len(buf) - 32, 2):
        hits = []
        for c in sig.root.children:
            if walk(c, buf, a, hits):
                break
        for m in hits:
            for fn in m.public_functions:
                if fn.name != '?':
                    out.append((base + a + fn.offset, fn.name, m.length))
    return out


def sig_dir(arg):
    d = arg or os.environ.get(SIG_ENV)
    if not d:
        sys.exit('flirt_scan: give --sigs DIR or set %s to the folder holding the .sig files' % SIG_ENV)
    if not os.path.isdir(d):
        sys.exit('flirt_scan: %s is not a folder' % d)
    return d


def load_sigs(d, names=None):
    """[(name, parsed sig)]: the named ones, else every *.sig in d (sorted)."""
    if not names:
        names = sorted(f[:-4] for f in os.listdir(d) if f.lower().endswith('.sig'))
        if not names:
            sys.exit('flirt_scan: no .sig files in %s' % d)
    out = []
    for n in names:
        with open(os.path.join(d, n if n.lower().endswith('.sig') else n + '.sig'), 'rb') as f:
            out.append((n[:-4] if n.lower().endswith('.sig') else n, fp.parse_flirt_file(f)))
    return out


def scan_image(buf, base, sigs):
    """Sorted rows (address, sig, name, length) for every sig in sigs."""
    rows = []
    for s, sig in sigs:
        rows += [(a, s, n, l) for a, n, l in scan(buf, base, sig)]
    rows.sort()
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description='Name library functions in a raw SH-2 image with FLIRT .sig files.')
    ap.add_argument('image')
    ap.add_argument('base', help='load address, hex')
    ap.add_argument('-o', '--out', help='write the TSV here (default: stdout)')
    ap.add_argument('--sigs', help='folder of .sig files (default: $%s)' % SIG_ENV)
    ap.add_argument('--sig', action='append', help='use only this .sig (repeatable; name with or without .sig)')
    a = ap.parse_args(argv)
    sigs = load_sigs(sig_dir(a.sigs), a.sig)
    with open(a.image, 'rb') as f:
        buf = f.read()
    rows = scan_image(buf, int(a.base, 16), sigs)
    for s, _ in sigs:
        print('%s hits %d' % (s, sum(1 for r in rows if r[1] == s)), file=sys.stderr)
    out = open(a.out, 'w', newline='\n') if a.out else sys.stdout
    try:
        for r in rows:
            out.write('%08X\t%s\t%s\t%d\n' % r)
    finally:
        if a.out:
            out.close()


if __name__ == '__main__':
    main()
