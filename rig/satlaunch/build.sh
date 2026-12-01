#!/bin/sh
# Builds build/p<variant>-<target>[-naive]/disc/ (variants: probe.c; target link = /online/SBLINK, bomb = /online/SBBOMB)
# for run.py and a real Satiator; OWNHW: the satiator-menu checkout's ownhw (MIT), read-only.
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
for t in link:/online/SBLINK bomb:/online/SBBOMB; do
  tn=${t%%:*}; dir=${t#*:}
  for v in a b c d e f g h a-naive h-riglid; do
    X="-DVARIANT_$(echo ${v%%-*} | tr a-z A-Z)"; B=""; mode=low; o=build/p$v-$tn
    case $v in *-naive) mode=naive; X="$X -DNAIVE"; B=-DCANARY; o=build/p${v%%-*}-$tn-naive;;
               *-riglid) X="$X -DRIG_LID"; o=build/p${v%%-*}-$tn-riglid;; esac
    mkdir -p $o
    $CC $F $X -DTARGET_DIR="\"$dir\"" -c probe.c -o $o/probe.o
    $CC $F $B -DVARIANT_$(echo ${v%%-*} | tr a-z A-Z) -c boot.c -o $o/boot.o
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
