#!/bin/sh
# Renders the switchboard image's screens on the host (aether/tests/shot.c) as PNGs in OUT (default build/shots).
# SATURN_LIBS: a saturn-libs checkout, as build.sh.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
TOP=$(cd "$HERE/../.." && pwd)
LIBS=${SATURN_LIBS:-$(cd "$(dirname "$(git -C "$TOP" rev-parse --path-format=absolute --git-common-dir)")/../../libs" && pwd)}
OUT=${1:-$TOP/build/shots}
mkdir -p "$OUT" "$TOP/build/host"
cc -std=c99 -Wall -Wextra -Wno-unused-function -Wno-unused-parameter -DSB_FRONT_AETHER \
    -I"$TOP" -I"$TOP/panel" -I"$TOP/panel/tests" -I"$TOP/aether" -I"$LIBS/saturn-vdp1/include" -I"$LIBS/saturn-base/include" \
    -o "$TOP/build/host/shot" "$HERE/shot.c" "$TOP/panel/panel.c" "$TOP/panel/tests/fake_sbc.c" \
    "$TOP/aether/aether_mark.c" "$TOP/aether/aether_icons.c" "$LIBS"/saturn-vdp1/core/*.c "$LIBS/saturn-vdp1/host/saturn_vdp1_host.c" \
    "$LIBS/saturn-base/font.c" "$LIBS/saturn-base/fonts/font_builtin_8x8.c"
"$TOP/build/host/shot" "$OUT"
for f in "$OUT"/*.ppm; do /usr/bin/python3 -I "$HERE/ppm2png.py" "$f" "${f%.ppm}.png" && rm "$f"; done
