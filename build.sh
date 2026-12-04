#!/usr/bin/env bash
# Builds build/switchboard.bin, the lobby disc and the link test disc in the toolchain image (docker/Dockerfile).
# SATURN_LIBS: a saturn-libs checkout (default: ../saturn-libs or ../../libs beside the main checkout).
# SB_BUILD_IMAGE: the toolchain image (default lobby-saturn-build:latest). FRONT=aether: Aether's look (aether/README.md).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "${SATURN_LIBS:-}" ]; then
    TOP="$(dirname "$(git -C "$HERE" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || echo "$HERE/.git")")"
    for d in "$TOP/../saturn-libs" "$TOP/../../libs"; do
        if [ -d "$d/saturn-io" ]; then SATURN_LIBS="$(cd "$d" && pwd)"; break; fi
    done
fi
if [ ! -d "${SATURN_LIBS:-}/saturn-io" ]; then
    echo "build.sh: set SATURN_LIBS to a saturn-libs checkout (git clone https://github.com/R11/saturn-libs.git)" >&2
    exit 1
fi
export SATURN_LIBS
docker run --rm --platform linux/amd64 -v "$HERE:/workspace" -v "$SATURN_LIBS:/libs:ro" -w /workspace \
    "${SB_BUILD_IMAGE:-lobby-saturn-build:latest}" \
    make clean all FRONT="${FRONT:-switchboard}" LOBBY_VERSION="${LOBBY_VERSION:-$(git -C "$HERE" log -1 --format=%cd --date=format:%y%m%d)}" \
    LT_COMMIT="${LT_COMMIT:-$(git -C "$HERE" rev-parse --short=7 HEAD)}"
ls -l "$HERE/build/switchboard.bin" "$HERE/build/lobby.bin" "$HERE/build/linktest.bin"
python3 -I "$HERE/lobby/mkdisc.py" "$HERE/build/lobby.bin" "$HERE/build/SBLOBBY"
python3 -I "$HERE/lobby/mkdisc.py" "$HERE/build/linktest.bin" "$HERE/build/SBLINK" --name SBLINK \
    --title "LINK TEST" --product SB-LINK --match 4C4E4B54
