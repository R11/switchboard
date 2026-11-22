#!/usr/bin/env bash
# Builds build/hook.bin in the lobby-saturn-build image.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
docker run --rm --platform linux/amd64 -v "$HERE:/workspace" -w /workspace lobby-saturn-build:latest make clean all ${DIAG:+DIAG=1}
cat "$HERE/build/hook.sym"
ls -l "$HERE/build/hook.bin"
