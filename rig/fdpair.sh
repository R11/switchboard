#!/usr/bin/env bash
# Start two bridges (no navigation). WCUE/DCUE: discs for Wait (7788) and Dial (7789).
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="${LOG:-$HERE/../out/run}"; mkdir -p "$LOG"
RIG="${RIG:-/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/receive-calls/netlink/beetle-modem}"
cd "$RIG"
pkill -f fdbridge.py; sleep 1; pkill -f 'worker.py'; sleep 1
(nohup .venv/bin/python "$HERE/fdbridge.py" "$WCUE" --role wait --control 7788 > "$LOG/wait.out" 2>&1 &)
(nohup .venv/bin/python "$HERE/fdbridge.py" "$DCUE" --role dial --control 7789 ${FORCE:+--force-dial "$FORCE"} > "$LOG/dial.out" 2>&1 &)
sleep 12
