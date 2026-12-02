#!/usr/bin/env bash
# Builds GAME_DIR/build/hook.bin in the toolchain image (HARNESS=1: build-harness/; DIAG=1: the bench dump), then
# prints each region's size against the limit its hook.ld asserts. Usage: build-hook.sh GAME_DIR
set -euo pipefail
GAME="$(cd "$1" && pwd)"
PATCHES="$(dirname "$GAME")"
docker run --rm --platform linux/amd64 -v "$PATCHES:/workspace" -w "/workspace/$(basename "$GAME")" \
    "${SB_BUILD_IMAGE:-lobby-saturn-build:latest}" make clean all HARNESS="${HARNESS:-}" DIAG="${DIAG:-}"
B="$GAME/build${HARNESS:+-harness}"
python3 "$PATCHES/common/hooksize.py" "$B/hook.sym"
ls -l "$B/hook.bin"
