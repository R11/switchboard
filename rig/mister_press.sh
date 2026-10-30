#!/usr/bin/env bash
# Load the MGL on the MiSTer, press a pad button, take N screenshots every S seconds.
# The virtual pad stays alive for KEEP seconds: pad.py exiting while the game IP boots
# sent the MiSTer to the BIOS (same ROM boots when the device outlives the boot).
# Usage: mister_press.sh MGL BUTTON N S DEST [BOOT_SECS]
MGL="$1"; BTN="$2"; N="$3"; S="$4"; DEST="$5"; BOOT="${6:-35}"; KEEP="${KEEP:-60}"
mkdir -p "$DEST"
before=$(ssh mister 'ls /media/fat/screenshots/Saturn | wc -l')
ssh mister "printf 'hold $BTN ${HOLD:-3}\nwait $KEEP\n' > /tmp/fdpad.txt; echo 'load_core $MGL' > /dev/MiSTer_cmd; sleep $BOOT; cd /tmp && (PAD_SETTLE=3 python3 pad.py script /tmp/fdpad.txt >/dev/null 2>&1 &); for i in \$(seq $N); do sleep $S; echo screenshot > /dev/MiSTer_cmd; done; sleep 3"
ssh mister "ls -tr /media/fat/screenshots/Saturn | tail -n +$((before + 1))" | while read f; do
  scp -q "mister:/media/fat/screenshots/Saturn/$f" "$DEST/$f" && echo "$DEST/$f"; done
