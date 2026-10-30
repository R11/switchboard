#!/usr/bin/env bash
# Stock H7 Wait (7788) vs stock H7 Dial (7789) over upstream netlink.py on localhost.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="${LOG:-$HERE/../out/run}"; mkdir -p "$LOG"
RIG="${RIG:-/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/receive-calls/netlink/beetle-modem}"
cd "$RIG"
WCUE="${WCUE:-local/diehard-h7/Die Hard XBAND H7.cue}"; DCUE="${DCUE:-local/diehard-h7/Die Hard XBAND H7.cue}"
(nohup .venv/bin/python "$HERE/fdbridge.py" "$WCUE" --role wait --control 7788 > "$LOG/wait.out" 2>&1 &)
(nohup .venv/bin/python "$HERE/fdbridge.py" "$DCUE" --role dial --control 7789 --force-dial '#127*0*0*1#' > "$LOG/dial.out" 2>&1 &)
sleep 12
