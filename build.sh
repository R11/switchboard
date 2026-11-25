#!/usr/bin/env bash
# Builds build/switchboard.bin in the lobby-saturn-build image.
# SATURN_LIBS: a saturn-libs checkout carrying the XBAND-profile saturn-io (see notes/saturn-io-dependencies.md).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SATURN_LIBS="${SATURN_LIBS:-/Users/r11/Projects/retro/saturn/libs}"
docker run --rm --platform linux/amd64 -v "$HERE:/workspace" -v "$SATURN_LIBS:/libs:ro" -w /workspace \
    lobby-saturn-build:latest make clean all LOBBY_VERSION="${LOBBY_VERSION:-$(git -C "$HERE" log -1 --format=%cd --date=format:%y%m%d)}"
ls -l "$HERE/build/switchboard.bin" "$HERE/build/lobby.bin" "$HERE/build/linktest.bin"
/usr/bin/python3 -I "$HERE/lobby/mkdisc.py" "$HERE/build/lobby.bin" "$HERE/build/SBLOBBY"
/usr/bin/python3 -I "$HERE/lobby/mkdisc.py" "$HERE/build/linktest.bin" "$HERE/build/SBLINK" --name SBLINK \
    --title "LINK TEST" --product SB-LINK --match 4C4E4B54
