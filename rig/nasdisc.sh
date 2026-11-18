#!/usr/bin/env bash
# Rebuild the bench disc and put it on the NAS: online/<NAME>/<NAME>.cue (the folder the helper reads) with the other
# tracks hard-linked from the NAS's own copy of the source disc and only Track 01 + cue uploaded.
# Usage: nasdisc.sh SRC_CUE NAS_SRC_DIR NAME mkdisc-args...
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$1"; NSRC="$2"; NAME="$3"; shift 3
OUT="$HERE/../out/$NAME"
"$HERE/../build.sh" >/dev/null
/usr/bin/python3 -I "$HERE/../mkdisc.py" "$SRC" "$OUT" "$@"
FIRST="$(sed -n 's/^ *FILE "\(.*\)".*/\1/p' "$SRC" | head -1)"
T="/volume1/games/mister/Saturn/online/$NAME"
ssh nas "mkdir -p '$T' && for f in '$NSRC'/*.bin; do [ \"\${f##*/}\" = \"$FIRST\" ] && continue; ln -f \"\$f\" '$T/' 2>/dev/null || cp \"\$f\" '$T/'; done"
cd "$OUT"
COPYFILE_DISABLE=1 tar cf - *"SWITCHBOARD (Track 01).bin" | ssh nas "cd '$T' && tar xf - 2>/dev/null; md5sum *SWITCHBOARD*"
ssh nas "cat > '$T/$NAME.cue'" < "$OUT"/*" SWITCHBOARD.cue"
md5 -q "$OUT"/*SWITCHBOARD*"(Track 01).bin"
