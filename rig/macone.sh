#!/usr/bin/env bash
# One Beetle switchboard on the Mac: ROLE (wait|dial), BTN (libretro id) pressed at the menu.
# Usage: macone.sh CUE ROLE BTN TAG
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="${LOG:-$HERE/../out/run}"; mkdir -p "$LOG"
RIG="${RIG:-/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/receive-calls/netlink/beetle-modem}"
cd "$RIG"
pkill -f fdbridge.py; sleep 1; pkill -f 'worker.py'; sleep 1
(nohup .venv/bin/python "$HERE/fdbridge.py" "$1" --role "$2" --control 7788 > "$LOG/$4-$2.out" 2>&1 &)
sleep 12
.venv/bin/python ctl.py '{"frames":900}' 7788 >/dev/null
.venv/bin/python ctl.py "{\"frames\":10,\"buttons\":[$3]}" 7788 >/dev/null
echo "$LOG/$4-$2.out"
