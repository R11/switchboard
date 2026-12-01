#!/usr/bin/env bash
# Builds build/hook.bin in the lobby-saturn-build image (HARNESS=1: build-harness/hook.bin, for harness.py).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
B="$HERE/build${HARNESS:+-harness}"
docker run --rm --platform linux/amd64 -v "$HERE:/workspace" -w /workspace "${SB_BUILD_IMAGE:-lobby-saturn-build:latest}" make clean all ${DIAG:+DIAG=1} ${HARNESS:+HARNESS=1}
cat "$B/hook.sym"
ls -l "$B/hook.bin"
