"""Census of the places that can install code to run per VBL (or per interrupt), in every image of a game.

    python3 vbl_census.py --names EXE.tsv [--sym NAME=HEX ...] [--gbr HEX] [--slot HEX] IMAGE@BASE [IMAGE@BASE ...]

Four lists, one row per site:

  call     a pool word holding a registration function (SGL slIntFunction and slSynchFunction, SBL
           INT_SetScuFunc, or --func), with each mov.l that loads it, and a guess at the constant passed in r4
           (the callback) from a nearby mov.l @(disp,PC),r4. The guess is not data flow; check it.
  bios     a pool word in 0x06000300-0x06000317 (the BIOS interrupt vector calls; 0x06000300 is SYS_SETUINT),
           with its loaders.
  gbr      a mov.b/w/l r0,@(disp,GBR) that writes GBR+slot (default 0x14, SGL's slIntFunction slot). Decoded at
           every 2-byte offset: data, and functions that load their own GBR, give false hits.
  slot     a pool word equal to the slot's absolute address (GBR base + slot, default 0x060FFC14), with loaders.

A game is only safe to freeze while waiting when every callback these lists lead to is accounted for, in the
executable and every overlay. The census lists; deciding each callback is still a person's job.

Aether's (BSD-3-Clause, Aether's notice in docs/licences.md).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sh2pool as sp  # noqa: E402

REGISTRARS = ['slIntFunction', 'slSynchFunction', 'INT_SetScuFunc']
BIOS_LO, BIOS_HI = 0x06000300, 0x06000318
BIOS_NAMES = {0x06000300: 'SYS_SETUINT'}
SGL_GBR = 0x060FFC00


def census(images, names, funcs=REGISTRARS, gbr=SGL_GBR, slot=0x14):
    """[(kind, image path, site address, detail, [loader pcs])]."""
    reg = {}
    for f in funcs:
        for a in names.get(sp.bare(f), ()):
            for m in sp.aliases(a):
                reg[m] = sp.bare(f)
    bios = {}
    for a in range(BIOS_LO, BIOS_HI):
        for m in sp.aliases(a):
            bios[m] = BIOS_NAMES.get(a, 'BIOS %08X' % a)
    abs_slot = {m: 'GBR+%X' % slot for m in sp.aliases(gbr + slot)}
    rows = []
    for img in images:
        loads = sp.loaders_by_pool(img)
        for la, v in sorted(sp.words_equal(img, set(reg)).items()):
            ld = sorted(pc for pc, _ in loads.get(la, []))
            guesses = []
            for pc in ld:
                g = sp.arg_guess(img, pc)
                guesses.append('r4=%08X?' % g[0] if g else 'r4=?')
            rows.append(('call', img.path, la, '%s %s' % (reg[v], ' '.join(guesses)), ld))
        for la, v in sorted(sp.words_equal(img, set(bios)).items()):
            rows.append(('bios', img.path, la, bios[v], sorted(pc for pc, _ in loads.get(la, []))))
        for pc, rw, sz in sp.gbr_ops(img, slot, 'W'):
            rows.append(('gbr', img.path, pc, 'mov.%s r0,@(0x%X,gbr)' % ({1: 'b', 2: 'w', 4: 'l'}[sz], slot), []))
        for la, v in sorted(sp.words_equal(img, set(abs_slot)).items()):
            rows.append(('slot', img.path, la, '%08X' % v, sorted(pc for pc, _ in loads.get(la, []))))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description='List every site that can install a per-VBL or interrupt callback.')
    ap.add_argument('images', nargs='+', help='FILE@BASE (hex), the executable and each overlay')
    ap.add_argument('--names', action='append', default=[], help="flirt_scan.py's TSV (repeatable)")
    ap.add_argument('--sym', action='append', default=[], help='NAME=HEX, for a function the sigs miss')
    ap.add_argument('--func', action='append', help='a registration function instead of the defaults (repeatable)')
    ap.add_argument('--gbr', default='%08X' % SGL_GBR, help='GBR base, hex (default SGL SystemWork 060FFC00)')
    ap.add_argument('--slot', default='14', help='GBR offset of the callback slot, hex (default 14)')
    a = ap.parse_args(argv)
    names = sp.read_names(a.names, a.sym)
    funcs = a.func or REGISTRARS
    for f in funcs:
        if sp.bare(f) not in names:
            print('# not named in the TSVs: %s' % f, file=sys.stderr)
    imgs = [sp.parse_image_arg(s) for s in a.images]
    rows = census(imgs, names, funcs, int(a.gbr, 16), int(a.slot, 16))
    for kind, path, at, det, ld in rows:
        print('%s\t%s\t%08X\t%s\t%s' % (kind, path, at, det,
              ' '.join('%08X' % pc for pc in ld) if ld else ('' if kind == 'gbr' else 'no PC-relative load')))
    counts = {}
    for r in rows:
        counts[r[0]] = counts.get(r[0], 0) + 1
    print('# ' + ', '.join('%s %d' % (k, counts.get(k, 0)) for k in ('call', 'bios', 'gbr', 'slot'))
          + ' in %d images' % len(imgs))


if __name__ == '__main__':
    main()
