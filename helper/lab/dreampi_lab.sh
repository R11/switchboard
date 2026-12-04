#!/bin/sh
# The #20 lab run on a DreamPi: DreamPi's own service is stopped, and dreampi_lab.py (DreamPi unchanged, the lab wraps
# in memory) runs as a transient unit that ends after max_seconds and always starts dreampi.service again.
#   sh dreampi_lab.sh start [max_seconds] | stop | status        (as root; dreampi_lab.py sits in the folder above)
set -eu
HERE="$(cd "$(dirname "$0")/.." && pwd)"
case "${1:-}" in
start)
    max="${2:-7200}"
    systemctl stop dreampi.service
    systemd-run --unit=sb-lab-dreampi --collect -p "RuntimeMaxSec=$max" \
        -p "ExecStopPost=/bin/systemctl start dreampi.service" \
        --setenv=SB_LAB_CTL=/tmp/sb_lab_ctl.json --setenv=SB_LAB_OUT=/tmp/sb_lab_out.jsonl \
        /usr/bin/env python "$HERE/dreampi_lab.py" --no-daemon \
        || { echo "lab: the lab unit did not start; starting dreampi.service again" >&2
             systemctl start dreampi.service; exit 1; } ;;
stop)   systemctl stop sb-lab-dreampi.service ;;
status) systemctl --no-pager status sb-lab-dreampi.service dreampi.service || true ;;
*)      echo "usage: $0 start [max_seconds] | stop | status" >&2; exit 2 ;;
esac
