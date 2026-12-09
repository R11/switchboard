#!/bin/sh
# The #20 lab run on a DreamPi: DreamPi's own service is stopped, and dreampi_lab.py (DreamPi unchanged, the lab wraps
# in memory) runs as a transient unit that ends after max_seconds and always starts dreampi.service again.
#   sh dreampi_lab.sh start [max_seconds] | stop | status        (as root; dreampi_lab.py sits in the folder above)
# The control and results files live in SB_LAB_DIR (default /run/sb-lab), mode 0700, owned by SB_LAB_USER (default
# pi, the lab helper's user). The wrapper trusts a control file only from root or that user, never group or world
# writable. dreampi.service's own SB_DREAMPI and SB_ANSWER_CODES are passed through to the lab unit.
set -eu
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DIR="${SB_LAB_DIR:-/run/sb-lab}"
USER_="${SB_LAB_USER:-pi}"
STOP_S="${SB_LAB_STOP_S:-30}"
# A stop that hangs (dreampi with a call up held one for 72 min) is killed and stopped again; nothing waits unbounded.
stop_unit() {
    timeout "$STOP_S" systemctl stop "$1" && return 0
    echo "lab: $1 did not stop in $STOP_S s; killing it" >&2
    systemctl kill -s KILL "$1" || true
    timeout "$STOP_S" systemctl stop "$1"
}
case "${1:-}" in
start)
    max="${2:-7200}"
    if systemctl is-active --quiet sb-lab-dreampi.service; then
        echo "lab: sb-lab-dreampi is already running; not starting a second DreamPi on the modem" >&2
        exit 1
    fi
    mkdir -p "$DIR"
    chmod 0700 "$DIR"
    chown "$USER_" "$DIR"
    uid="$(id -u "$USER_")"
    passed=""
    for kv in $(systemctl show -p Environment --value dreampi.service); do
        case "$kv" in SB_DREAMPI=*|SB_ANSWER_CODES=*) passed="$passed --setenv=$kv" ;; esac
    done
    stop_unit dreampi.service || { echo "lab: dreampi.service did not stop; not starting the lab" >&2; exit 1; }
    # shellcheck disable=SC2086
    systemd-run --unit=sb-lab-dreampi --collect -p "RuntimeMaxSec=$max" -p "TimeoutStopSec=$STOP_S" \
        -p "ExecStopPost=/bin/systemctl --no-block start dreampi.service" \
        --setenv="SB_LAB_CTL=$DIR/ctl.json" --setenv="SB_LAB_OUT=$DIR/out.jsonl" --setenv="SB_LAB_UID=$uid" $passed \
        /usr/bin/env python "$HERE/dreampi_lab.py" --no-daemon \
        || { echo "lab: the lab unit did not start; starting dreampi.service again" >&2
             systemctl --no-block start dreampi.service; exit 1; } ;;
stop)   stop_unit sb-lab-dreampi.service ;;
status) systemctl --no-pager status sb-lab-dreampi.service dreampi.service || true ;;
*)      echo "usage: $0 start [max_seconds] | stop | status" >&2; exit 2 ;;
esac
