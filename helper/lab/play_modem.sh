#!/bin/sh
# The answering modem's setting for normal play (as root), on the lab's wrapper unit (dreampi_lab.sh):
#   sh play_modem.sh default|ec_off|v32b|report|v34|v34_ecoff|v34_only [max_seconds] | off | status
# A setting while the wrapper runs is only a new control file (next call); starting or stopping the wrapper restarts
# DreamPi and is refused with a call up unless SB_PLAY_FORCE=1. Every switch is logged to the journal as sb-play-modem.
set -eu
LAB="$(cd "$(dirname "$0")" && pwd)"
HERE="$(cd "$LAB/.." && pwd)"
DIR="${SB_LAB_DIR:-/run/sb-lab}"
USER_="${SB_LAB_USER:-pi}"
PY="${SB_PLAY_PYTHON:-/usr/bin/python3}"
UNIT=sb-lab-dreampi.service

say() { echo "play_modem: $*"; logger -t sb-play-modem -- "$*" || true; }
# a Saturn call reaches the helper as a TCP connection on its port; a PPP call runs pppd
call_up() {
    [ "${SB_PLAY_FORCE:-0}" != 1 ] || return 1
    pgrep -x pppd >/dev/null 2>&1 && return 0
    [ -n "$(ss -Htn state established "( sport = :${SB_PLAY_PORT:-20011} )" 2>/dev/null)" ]
}
wait_listening() {
    "$PY" "$HERE/play_modem.py" listening "$1" "$2" && say "$1 listening" || say "WARNING: $1 not listening yet"
}

[ "$(id -u)" = 0 ] || { echo "play_modem: run as root (sudo)" >&2; exit 1; }
case "${1:-}" in
status)
    SB_LAB_UID="$(id -u "$USER_")" "$PY" "$HERE/play_modem.py" show "$DIR/ctl.json"
    echo "wrapper $(systemctl is-active $UNIT || true), dreampi $(systemctl is-active dreampi.service || true)"
    [ -f "$DIR/out.jsonl" ] && tail -n 2 "$DIR/out.jsonl" || true ;;
off)
    if systemctl is-active --quiet $UNIT; then
        if call_up; then echo "play_modem: a call is up; hang up first or SB_PLAY_FORCE=1" >&2; exit 1; fi
        rm -f "$DIR/ctl.json"
        since="$(date +%s)"
        sh "$LAB/dreampi_lab.sh" stop
        say "modem setting off (DreamPi alone)"
        wait_listening dreampi "$since"
    else
        rm -f "$DIR/ctl.json"
        say "modem setting off (DreamPi alone; the wrapper was not running)"
    fi ;;
""|-*)
    echo "usage: $0 default|ec_off|v32b|report|v34|v34_ecoff|v34_only [max_seconds] | off | status" >&2; exit 2 ;;
*)
    set_="$1" max="${2:-21600}"
    running=0
    systemctl is-active --quiet $UNIT && running=1
    if [ $running = 0 ] && call_up; then
        echo "play_modem: a call is up; hang up first or SB_PLAY_FORCE=1" >&2; exit 1
    fi
    mkdir -p "$DIR"
    chmod 0700 "$DIR"
    chown "$USER_" "$DIR"
    "$PY" "$HERE/play_modem.py" write "$set_" "$DIR/ctl.json" "$max"
    if [ $running = 1 ]; then
        say "modem setting $set_ (from the next call; the wrapper was running)"
    else
        since="$(date +%s)"
        sh "$LAB/dreampi_lab.sh" start "$max"
        say "modem setting $set_ (wrapper started for $max s)"
        wait_listening sb-lab-dreampi "$since"
    fi ;;
esac
