"""Census of the code that calls the CD library's asynchronous-read polls, in every image of a game.

    python3 poll_census.py --names EXE.tsv [--sym NAME=HEX ...] [--func NAME ...] IMAGE@BASE [IMAGE@BASE ...]

Names come from flirt_scan.py's TSV of the image that holds the library (usually the main executable) and from
--sym. For each image (the executable and every overlay), every aligned word whose value is one of the named
functions' addresses is listed with each mov.l @(disp,PC) that loads it. A pool word is one call site (or one
group of them). A word nobody loads is listed too, marked "no PC-relative load": it may be a jump table entry or
data.

Default functions: SBL/SGL GFS_NwExecOne, GFS_NwGetStat, GFS_NwIsComplete and GFS_NwExecServer. A game that polls
one of these once per tick can finish a read on different ticks on two consoles. Each site still needs a person
to decide whether its result reaches game logic; the census only makes sure none is missed.

Aether's (BSD-3-Clause, Aether's notice in docs/licences.md).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sh2pool as sp  # noqa: E402

POLLS = ['GFS_NwExecOne', 'GFS_NwGetStat', 'GFS_NwIsComplete', 'GFS_NwExecServer']


def targets(names, funcs):
    """{address (and its mirror): function name}; complains about names the TSVs lack."""
    out, missing = {}, []
    for f in funcs:
        addrs = names.get(sp.bare(f))
        if not addrs:
            missing.append(f)
            continue
        for a in addrs:
            for m in sp.aliases(a):
                out[m] = sp.bare(f)
    return out, missing


def census(images, tgt):
    """[(image path, pool address, value, name, [loader pcs])], in image order then address."""
    rows = []
    for img in images:
        loads = sp.loaders_by_pool(img)
        for la, v in sorted(sp.words_equal(img, tgt).items()):
            rows.append((img.path, la, v, tgt[v], sorted(pc for pc, _ in loads.get(la, []))))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description='List every pool word that holds a CD poll function, per image.')
    ap.add_argument('images', nargs='+', help='FILE@BASE (hex), the executable and each overlay')
    ap.add_argument('--names', action='append', default=[], help="flirt_scan.py's TSV (repeatable)")
    ap.add_argument('--sym', action='append', default=[], help='NAME=HEX, for a function the sigs miss')
    ap.add_argument('--func', action='append', help='a function to census instead of the defaults (repeatable)')
    a = ap.parse_args(argv)
    tgt, missing = targets(sp.read_names(a.names, a.sym), a.func or POLLS)
    for f in missing:
        print('# not named in the TSVs: %s' % f, file=sys.stderr)
    if not tgt:
        sys.exit('poll_census: none of the functions is named; scan the image that holds the library first')
    imgs = [sp.parse_image_arg(s) for s in a.images]
    rows = census(imgs, tgt)
    for path, la, v, n, ld in rows:
        print('%s\tpool %08X = %08X\t%s\t%s' % (path, la, v, n,
              ' '.join('%08X' % pc for pc in ld) if ld else 'no PC-relative load'))
    print('# %d pool words, %d with loaders, in %d images' % (len(rows), sum(1 for r in rows if r[4]), len(imgs)))


if __name__ == '__main__':
    main()
