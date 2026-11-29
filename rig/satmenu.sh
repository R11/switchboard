#!/usr/bin/env bash
# Builds the Satiator menu test disc the realsat rigs boot into out/satmenu/menutest.cue (the rigs' default; SB_MENU_CUE
# overrides it). Builds from a scratch copy of SATMENU (default the satiator-menu checkout) against this switchboard; its
# empty iapetus/ and libsatiator/ come from SATMENU_SUBS (default: the first of its worktrees that has them).
#   rig/satmenu.sh [SATMENU]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SWB="$(cd "$HERE/.." && pwd)"
SRC="${1:-${SATMENU:-/Users/r11/Projects/retro/saturn/apps/satiator-menu}}"
OUT="$SWB/out/satmenu"
WORK="$SWB/out/satmenu-src"
rm -rf "$WORK"
git clone -q --shared "$SRC" "$WORK"
SUBS="${SATMENU_SUBS:-$(for d in "$SRC" "$SRC"/.claude/worktrees/*; do [ -f "$d/iapetus/CMakeLists.txt" ] && echo "$d" && break; done)}"
[ -n "$SUBS" ] || { echo "no satiator-menu checkout with iapetus/ found; set SATMENU_SUBS"; exit 1; }
for m in iapetus libsatiator; do rm -rf "${WORK:?}/$m"; cp -R "$SUBS/$m" "$WORK/$m"; rm -rf "$WORK/$m/build" "$WORK/$m/.git"; done
SWITCHBOARD="$SWB" VERSION="$(git -C "$SRC" describe --always --dirty --match aotsrintsoierats)" \
  "$WORK/tools/testdisc/build.sh" >"$SWB/out/satmenu-build.log" 2>&1 || { tail -20 "$SWB/out/satmenu-build.log"; exit 1; }
mkdir -p "$OUT"
cp "$WORK/tools/testdisc/build/menutest.cue" "$WORK/tools/testdisc/build/menutest.iso" "$OUT/"
rm -rf "$WORK"
echo "$OUT/menutest.cue ($(git -C "$SRC" rev-parse --short HEAD))"
