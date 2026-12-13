#!/usr/bin/env bash
# Assemble the PATCH-YOUR-OWN kit: mkonline.py and the scripts it runs, the built images, Sega's XBAND files.
# Usage: rig/patchkit.sh OUTDIR   (after ./build.sh and each patches/*/build.sh)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
H2H="${H2H_LIB:-$HERE/lib}"     # Sega's XBAND H2H library files
OUT="$1"
[ ! -e "$OUT" ] || { echo "$OUT exists" >&2; exit 1; }
mkdir -p "$OUT"/{bin,lib,patches/bomberman,patches/guardian-heroes,patches/megamix,patches/die-hard,patches/death-tank,patches/winter-heat,patches/fighting-vipers,patches/virtua-fighter-2,patches/gungriffon-ii,patches/three-dirty-dwarves,patches/keriotosse,patches/warcraft-ii}
cp "$HERE/mkonline.py" "$HERE/mkdisc.py" "$HERE/mkdesc.py" "$HERE/mkcue.py" "$OUT/"
cp "$HERE/rig/patchkit-README.txt" "$OUT/README.txt"
cp "$HERE/patches/bomberman/mkbomb.py" "$OUT/patches/bomberman/"
cp "$HERE/patches/guardian-heroes/mkgh.py" "$OUT/patches/guardian-heroes/"
cp "$HERE/patches/megamix/mkfm.py" "$OUT/patches/megamix/"
cp "$HERE/patches/die-hard/mkdh.py" "$OUT/patches/die-hard/"
cp "$HERE/patches/death-tank/mkdt.py" "$OUT/patches/death-tank/"
cp "$HERE/patches/winter-heat/mkwh.py" "$OUT/patches/winter-heat/"
cp "$HERE/patches/fighting-vipers/mkfv.py" "$OUT/patches/fighting-vipers/"
cp "$HERE/patches/virtua-fighter-2/mkvf2.py" "$OUT/patches/virtua-fighter-2/"
cp "$HERE/patches/gungriffon-ii/mkg5.py" "$OUT/patches/gungriffon-ii/"
cp "$HERE/patches/three-dirty-dwarves/mk3dd.py" "$OUT/patches/three-dirty-dwarves/"
cp "$HERE/patches/keriotosse/mkker4.py" "$OUT/patches/keriotosse/"
cp "$HERE/patches/warcraft-ii/mkwc2.py" "$OUT/patches/warcraft-ii/"
cp "$HERE/build/switchboard.bin" "$OUT/bin/"
for p in bomberman:bomb guardian-heroes:gh megamix:mega die-hard:dh death-tank:dt winter-heat:wh fighting-vipers:fv virtua-fighter-2:vf2 gungriffon-ii:gg2 three-dirty-dwarves:tdd3 keriotosse:ker4 warcraft-ii:wc2; do
    cp "$HERE/patches/${p%%:*}/build/hook.bin" "$OUT/bin/hook-${p##*:}.bin"
    cp "$HERE/patches/${p%%:*}/build/hook.sym" "$OUT/bin/hook-${p##*:}.sym"
done
for f in LOADER.BIN FLD_KNL.BIN XBLIBUS.BIN XBAND.BIN DRAMDB.BIN XBAND.DAT GAMEINFO.BIN XBMAP.BIN; do
    cp "$H2H/$f" "$OUT/lib/"
done
(cd "$OUT" && find . -type f ! -name MD5SUMS.txt | LC_ALL=C sort | python3 -c '
import hashlib, sys
for f in sys.stdin.read().splitlines():
    print(hashlib.md5(open(f, "rb").read()).hexdigest(), f)' > MD5SUMS.txt)
