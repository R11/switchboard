#!/usr/bin/env bash
# Builds build/hook.bin in the lobby-saturn-build image.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
docker run --rm --platform linux/amd64 -v "$HERE:/workspace" -w /workspace "${SB_BUILD_IMAGE:-lobby-saturn-build:latest}" make clean all HARNESS=${HARNESS:-} DIAG=${DIAG:-}
B="$HERE/build${HARNESS:+-harness}"
cat "$B/hook.sym"
ls -l "$B/hook.bin"
