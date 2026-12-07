#!/usr/bin/env bash
# The phase test's failing half: 8257e3d's hook (frame work in the vblank-in callback) with the HARNESS blocks
# patches/winter-heat/phase-8257e3d.patch adds, built into OUT/tree and on a plain disc OUT/LSH.cue.
#   rig/whphase-8257e3d.sh "Winter Heat (USA).cue" OUT    (then the whphase.py lines it prints)
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: $0 SRC.cue OUT" >&2; exit 2; }
SRC=$1; OUT=$(mkdir -p "$2" && cd "$2" && pwd)
SWB=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
rm -rf "$OUT/tree" && mkdir -p "$OUT/tree"
git -C "$SWB" archive 8257e3d patches/winter-heat patches/common | tar -x -C "$OUT/tree"
patch -d "$OUT/tree" -p1 --quiet < "$SWB/patches/winter-heat/phase-8257e3d.patch"
HARNESS=1 "$OUT/tree/patches/winter-heat/build.sh"
B="$OUT/tree/patches/winter-heat/build-harness"
/usr/bin/python3 -I "$SWB/patches/winter-heat/mkwh.py" "$SRC" "$OUT" --name LSH --plain --hook "$B/hook.bin" >/dev/null
RIG=$(/usr/bin/python3 "$SWB/rig/kit.py" 2>/dev/null)
cat <<MSG
$OUT/LSH.cue
  $RIG/.venv/bin/python $SWB/rig/whphase.py $OUT/LSH.cue $OUT/spin0 --build $B
  $RIG/.venv/bin/python $SWB/rig/whphase.py $OUT/LSH.cue $OUT/spin300k --build $B --spin 300000
  /usr/bin/python3 $SWB/rig/whphase.py --compare $OUT/spin0 $OUT/spin300k      # 8257e3d: steps differ (exit 1)
MSG
