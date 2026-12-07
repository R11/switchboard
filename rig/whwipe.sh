#!/usr/bin/env bash
# Builds this tree's Winter Heat hook with HARNESS=1 and patches/winter-heat/wipe-cycles.patch into OUT/tree, a plain
# disc OUT/LSH.cue from it, then runs rig/whwipe.py (extra arguments go to it).
#   rig/whwipe.sh "Winter Heat (USA).cue" OUT [--runs 6000] [--spin N]
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: $0 SRC.cue OUT [whwipe.py options]" >&2; exit 2; }
SRC=$1; OUT=$(mkdir -p "$2" && cd "$2" && pwd); shift 2
SWB=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
rm -rf "$OUT/tree" && mkdir -p "$OUT/tree/patches"
cp -R "$SWB/patches/common" "$OUT/tree/patches/"
mkdir -p "$OUT/tree/patches/winter-heat"
cp "$SWB"/patches/winter-heat/{hook.c,hook.ld,Makefile,build.sh} "$OUT/tree/patches/winter-heat/"
patch -d "$OUT/tree" -p1 --quiet < "$SWB/patches/winter-heat/wipe-cycles.patch"
HARNESS=1 "$OUT/tree/patches/winter-heat/build.sh" >/dev/null
B="$OUT/tree/patches/winter-heat/build-harness"
/usr/bin/python3 -I "$SWB/patches/winter-heat/mkwh.py" "$SRC" "$OUT" --name LSH --plain --hook "$B/hook.bin" >/dev/null
RIG=$(/usr/bin/python3 "$SWB/rig/kit.py" 2>/dev/null)
"$RIG/.venv/bin/python" "$SWB/rig/whwipe.py" "$OUT/LSH.cue" "$OUT/run" --build "$B" "$@" 2>&1 | grep -v "^Controller"
