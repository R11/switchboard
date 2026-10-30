#!/usr/bin/env bash
# MiSTer side of the menu bench.
#   mister.sh load MGL            load_core /media/fat/MGL
#   mister.sh pad SCRIPT [KEEP]   run a pad.py script (local file) as P1; the device then lives KEEP s more
#   mister.sh shot DEST           screenshot, copied to DEST/ (MiSTer names it by UTC time)
#   mister.sh log [N]             last N daemon log lines
case "$1" in
  load) ssh mister "echo 'load_core /media/fat/$2' > /dev/MiSTer_cmd" ;;
  pad)  scp -q "$2" mister:/tmp/fdpad.txt
        ssh mister "printf 'wait ${3:-1}\n' >> /tmp/fdpad.txt; cd /tmp && PAD_SETTLE=3 python3 pad.py script /tmp/fdpad.txt" ;;
  shot) mkdir -p "$2"
        f=$(ssh mister 'echo screenshot > /dev/MiSTer_cmd; sleep 2; ls -t /media/fat/screenshots/Saturn | head -1')
        scp -q "mister:/media/fat/screenshots/Saturn/$f" "$2/$f" && echo "$2/$f" ;;
  log)  ssh mister "tail -n ${2:-20} /media/fat/Scripts/.netlink/netlink.log" ;;
esac
