#!/bin/sh
# Hold a lockstep session at one frame, screenshot the Mac rig and the MiSTer there, compare, and go on.
#   rig/hold.sh SESSION.json OUT AHEAD TAG      (host = the Mac rig's helper; OUT: its dlink --out directory)
#   PATCH=megamix rig/hold.sh ...               (the game whose hook the Mac runs; default guardian-heroes)
# AHEAD (frames past the Mac's run) must cover the 2 s the host takes to read SESSION.json.hold.
HERE="$(cd "$(dirname "$0")" && pwd)"
RIG="${RIG:-$(/usr/bin/python3 "$(dirname "$0")/kit.py")}"
PY="$RIG/.venv/bin/python"
SESSION=$1; OUT=$2; AHEAD=$3; TAG=$4
S=$(awk '$3=="_S"{print $1}' "$HERE/../patches/${PATCH:-guardian-heroes}/build/hook.sym")
run() { "$PY" "$RIG/ctl.py" "{\"raw\":{\"peek\":[[\"s\",\"$S\",4]]}}" 7788 | "$PY" -c "import json,sys; print(int(json.load(sys.stdin)['mem']['s'],16))"; }
H=$(( $(run) + AHEAD )); echo $H > "$SESSION.hold"
until [ "$(run)" = "$H" ]; do sleep 1; done; sleep 3
"$PY" "$RIG/ctl.py" "{\"frames\":2,\"shot\":\"$TAG.png\"}" 7788 >/dev/null
m=$("$HERE/mister.sh" shot "$OUT/mister" | tail -1)
echo "held at run $H (Mac run $(run))"
"$PY" "$HERE/pxdiff.py" "$OUT/sat/$TAG.png" "$m" --out "$OUT/$TAG-diff.png"
"$PY" "$HERE/montage.py" "$OUT/$TAG-pair.png" "$OUT/sat/$TAG.png" "$m"
rm -f "$SESSION.hold"
