#!/bin/sh
# Builds build/PROBE<variant>/ discs (rig/satlaunch/run.py); OWNHW: the satiator-menu checkout's ownhw (MIT), read-only.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SWB=$(cd "$HERE/../.." && pwd)
OWNHW=${OWNHW:-/Users/r11/Projects/retro/saturn/apps/satiator-menu/ownhw}
docker run --rm --platform linux/amd64 -v "$HERE:/p" -v "$SWB/crt0.S:/crt0.S:ro" -v "$OWNHW:/ownhw:ro" -w /p \
    lobby-saturn-build:latest sh -c '
set -e
SDK=/opt/saturn-sdk; CC=$SDK/bin/sh-elf-gcc; OC=$SDK/bin/sh-elf-objcopy
F="-m2 -O2 -ffreestanding -fno-common -Wall -I/ownhw/include -I."
mkdir -p build
for v in sblink:/online/SBLINK sbbomb:/online/SBBOMB; do
  n=${v%%:*}; dir=${v#*:}
  for mode in low naive; do
    o=build/$n-$mode; mkdir -p $o
    X=""; B=""
    [ $mode != low ] && X=-DNAIVE
    [ $mode = naive ] && B=-DCANARY
    $CC $F $X -DTARGET_DIR="\"$dir\"" -c probe.c -o $o/probe.o
    $CC $F $B -c boot.c -o $o/boot.o
    $CC $F -c /ownhw/src/cdb.c -o $o/cdb.o
    $CC -m2 -c /crt0.S -o $o/crt0.o
    LD=probe.ld
    [ $mode != low ] && { sed -e "/\.low 0x002F0000/,/^    }/d" -e "s/EXCLUDE_FILE(\*cdb.o \*boot.o) //" -e "/___low_load/d" probe.ld > $o/naive.ld; LD=$o/naive.ld; }
    $CC -m2 -nostartfiles -nostdlib -T $LD -Wl,-Map,$o/probe.map $o/crt0.o $o/probe.o $o/boot.o $o/cdb.o -lgcc -o $o/probe.elf
    $OC -O binary $o/probe.elf $o/probe.bin
  done
done
'
for b in "$HERE"/build/*/probe.bin; do
  d=$(dirname "$b"); n=$(basename "$d" | tr a-z A-Z | tr -d -)
  /usr/bin/python3 -I "$SWB/lobby/mkdisc.py" "$b" "$d/disc" --name "$n" --title "SATLAUNCH PROBE" --product SB-PROBE >/dev/null
  ls -l "$b"
done
