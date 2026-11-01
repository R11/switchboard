#!/usr/bin/env bash
# Builds build/frontdoor.bin in the lobby-saturn-build image.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIBS="$(cd "$HERE/../.." && pwd)"
REL="${HERE#"$LIBS"/}"
docker run --rm --platform linux/amd64 -v "$LIBS:/workspace" -w "/workspace/$REL" \
    lobby-saturn-build:latest make clean all
ls -l "$HERE/build/frontdoor.bin"
