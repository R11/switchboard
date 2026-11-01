#!/usr/bin/env bash
# Builds build/switchboard.bin in the lobby-saturn-build image.
# SATURN_LIBS: a saturn-libs checkout carrying the XBAND-profile saturn-io (see notes/saturn-io-dependencies.md).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SATURN_LIBS="${SATURN_LIBS:-/Users/r11/Projects/retro/saturn/libs/.claude/worktrees/front-door-menu}"
docker run --rm --platform linux/amd64 -v "$HERE:/workspace" -v "$SATURN_LIBS:/libs:ro" -w /workspace \
    lobby-saturn-build:latest make clean all
ls -l "$HERE/build/switchboard.bin"
