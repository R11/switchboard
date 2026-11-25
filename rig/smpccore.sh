#!/usr/bin/env bash
# smpccore.sh OUTDIR: the kit's Beetle core with every SMPC command passed to the modem callback (op 5), so the rig's
# NetLink model sees NETLINKON/NETLINKOFF (0x0A/0x0B). Builds a copy in OUTDIR; the kit is never written.
# Use: SIM_CORE=OUTDIR/mednafen_saturn_libretro.dylib for dlink.py / realsat.py.
set -euo pipefail
OUT="$(mkdir -p "$1" && cd "$1" && pwd)"
SRC="${CORE_SRC:-$(RIG= /usr/bin/python3 "$(dirname "$0")/kit.py" 2>/dev/null)/core-source}"
rsync -a --exclude '*.o' --exclude '*.dylib' "$SRC/" "$OUT/"
CART="$OUT/mednafen/ss/cart.c" SMPC="$OUT/mednafen/ss/smpc.c"
grep -q 'winter_smpc_command' "$CART" || cat >> "$CART" <<'EOF'

void winter_smpc_command(uint8_t c) { if(winter_cb) winter_cb(c,5,0,SH7095_mem_timestamp); }
EOF
if ! grep -q 'winter_smpc_command' "$SMPC"; then
  [ "$(grep -c '	PendingCommand = V;' "$SMPC")" = 1 ] || { echo "smpc.c changed: no single PendingCommand write" >&2; exit 1; }
  sed -i '' 's/^	PendingCommand = V;$/	PendingCommand = V; winter_smpc_command(V);/' "$SMPC"
  sed -i '' 's/^#include "smpc.h"$/#include "smpc.h"\
void winter_smpc_command(uint8_t c);/' "$SMPC"
fi
CFLAGS=-fdeclspec CXXFLAGS=-fdeclspec make -C "$OUT" -j8 >"$OUT/build.log" 2>&1 || { tail -30 "$OUT/build.log"; exit 1; }
ls -l "$OUT/mednafen_saturn_libretro.dylib"
