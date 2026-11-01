#!/usr/bin/env bash
# The Mac side for the menu bench: dlink.py (Beetle + daemon copy).  mac.sh start DISC OUT [dlink args] | ctl JSON | stop
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RIG="${RIG:-/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/receive-calls/netlink/beetle-modem}"
export RIG NLB="${NLB:-/tmp/fdm/nlb/netlink/bridge}" PYTHONDONTWRITEBYTECODE=1
case "$1" in
  start) pkill -f rig/dlink.py; sleep 1; pkill -f worker_probe.py; sleep 1; mkdir -p "$3"
         (nohup "$RIG/.venv/bin/python" "$HERE/dlink.py" "$2" --out "$3" "${@:4}" > "$3/stdout.log" 2>&1 &)
         sleep 14; grep running "$3/stdout.log" ;;
  ctl)   "$RIG/.venv/bin/python" "$RIG/ctl.py" "$2" 7788 ;;
  stop)  pkill -f rig/dlink.py; sleep 1; pkill -f worker_probe.py ;;
esac
