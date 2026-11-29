#!/usr/bin/env bash
# Assemble the PATCH-YOUR-OWN kit: mkonline.py and the scripts it runs, the built images, Sega's XBAND files.
# Usage: rig/patchkit.sh OUTDIR   (after ./build.sh and each patches/*/build.sh)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SATURN_LIBS="${SATURN_LIBS:-/Users/r11/Projects/retro/saturn/libs}"
H2H="${H2H_LIB:-/Users/r11/Projects/retro/saturn/reference/docs/SATURN_DOCUMENTATION/NETLINK/H2H/library}"
OUT="$1"
[ ! -e "$OUT" ] || { echo "$OUT exists" >&2; exit 1; }
mkdir -p "$OUT"/{bin,lib,patches/bomberman,patches/guardian-heroes,patches/megamix,patches/die-hard,patches/death-tank,patches/winter-heat,patches/nba-jam}
cp "$HERE/mkonline.py" "$HERE/mkdisc.py" "$HERE/mkdesc.py" "$SATURN_LIBS/saturn-io/examples/netlink-dialtest/mkcue.py" "$OUT/"
cp "$HERE/rig/patchkit-README.txt" "$OUT/README.txt"
cp "$HERE/patches/bomberman/mkbomb.py" "$OUT/patches/bomberman/"
cp "$HERE/patches/guardian-heroes/mkgh.py" "$OUT/patches/guardian-heroes/"
cp "$HERE/patches/megamix/mkfm.py" "$OUT/patches/megamix/"
cp "$HERE/patches/die-hard/mkdh.py" "$OUT/patches/die-hard/"
cp "$HERE/patches/death-tank/mkdt.py" "$OUT/patches/death-tank/"
cp "$HERE/patches/winter-heat/mkwh.py" "$OUT/patches/winter-heat/"
cp "$HERE/patches/nba-jam/mknba.py" "$OUT/patches/nba-jam/"
cp "$HERE/build/switchboard.bin" "$OUT/bin/"
for p in bomberman:bomb guardian-heroes:gh megamix:mega die-hard:dh death-tank:dt winter-heat:wh nba-jam:nba; do
    cp "$HERE/patches/${p%%:*}/build/hook.bin" "$OUT/bin/hook-${p##*:}.bin"
    cp "$HERE/patches/${p%%:*}/build/hook.sym" "$OUT/bin/hook-${p##*:}.sym"
done
for f in LOADER.BIN FLD_KNL.BIN XBLIBUS.BIN XBAND.BIN DRAMDB.BIN XBAND.DAT GAMEINFO.BIN XBMAP.BIN; do
    cp "$H2H/$f" "$OUT/lib/"
done
(cd "$OUT" && find . -type f ! -name MD5SUMS.txt | sort | xargs md5 -r > MD5SUMS.txt)
