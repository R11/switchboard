#!/bin/sh
# The Saturn online test kit, DreamPi side: a temporary switchboard helper for a test session. Nothing is installed.
#   sudo sh sbtest.sh start [HOURS] [ROOM]   HOURS 0.5-12 (default 4): it stops by itself after that, or when the Pi
#                                     restarts; ROOM: the matchmaker room, two digits (default 98)
#   sudo sh sbtest.sh stop [--force]  stops it now; DreamPi and anything paused come back exactly as they were. It
#                                     refuses while a game is up (exit 7) unless --force. At the time limit the kit
#                                     waits for a game to end (at most SBTEST_GAME_GRACE s, default 1800), then stops.
#   SBTEST_UDP_PORT (default 20011): the helper's peer link port (--udp-port), e.g. 20012 for a second DreamPi behind
#   the same public address (with its own UDP port-forward); peers learn it by STUN.
#   SBTEST_SYNC=host|edge (default host) and SBTEST_PROBE=none|wh|bomb (default none) set the helper's lockstep mode
#   and lag benchmark (SBHELPER_SYNC / SBHELPER_LAG_PROBE), e.g. sudo SBTEST_SYNC=edge sh sbtest.sh start 4 97. The
#   helper keeps one identity across runs (/var/tmp/sbtest/.identity), so peers know it again.
#   sudo sh sbtest.sh status          running or not (exit 0 running, 3 not running)
#   sudo sh sbtest.sh forget          stop, then delete the results and this script
# While it runs, DreamPi's own service is stopped and DreamPi runs unchanged under helper/dreampi_testkit.py, which routes
# dial code 7926 to the kit's helper in memory only. dreampi.py and its python come from dreampi.service's own
# ExecStart. No DreamPi file (dreampi.py, netlink.py, netlink_config.ini, its service) is written by the kit, no unit is
# enabled, disabled or edited, and no other dial code reaches the kit. Code runs from /run/sbtest (memory), downloaded
# at the pinned commits below and checked by md5; the only things left on the SD card are the results
# (~pi/sbtest-results) and this script.
# Exit codes: 0 ok, 1 failed (put back as far as possible; says what is left), 2 usage, 3 this DreamPi can't run it,
# 4 a download or md5 mismatch, 5 already running, 6 a call is up, 7 a game is up (stop without --force).
set -eu

HELPER_ARGS="--debug-remote --keep-line 60"
ROOM_DEFAULT=98
PORT=20011
RAW="https://raw.githubusercontent.com/R11/switchboard"
UNITS="sbtest-helper sbtest-dreampi"
PAUSABLE="sbhelper.service aether-sbhelper.service"

# --- manifest (helper/lab/mkmanifest_testkit.py writes this block) ---
SBTEST_PIN=UNPINNED
SBTEST_MANIFEST='
'
# --- end manifest ---

USER_="${SBTEST_USER:-pi}"
STOP_S="${SBTEST_STOP_S:-30}"
WAIT_S="${SBTEST_WAIT:-30}"
R="${SBTEST_ROOT:-}"
GAME_GRACE="${SBTEST_GAME_GRACE:-1800}"
POLL_S="${SBTEST_POLL_S:-5}"
SYNC="${SBTEST_SYNC:-host}"
UDP_PORT="${SBTEST_UDP_PORT-20011}"
PROBE="${SBTEST_PROBE:-none}"
# The restore (a kit unit's ExecStopPost) waits for the other kit unit (killed at KILL_AT, given up at GIVE_UP), then
# packs the results, each part bounded by PACK_S. TSTOP, the units' TimeoutStopSec, covers all of it with room to
# spare, and a client stop waits longer still, so nothing is ever cut off mid-restore.
PACK_S=20
timings() {     # from STOP_S: again after a run's record is read, so a restore uses the timings its run started with
    KILL_AT=$((STOP_S * 2))
    GIVE_UP=$((KILL_AT + 10))
    TSTOP=$((GIVE_UP + PACK_S * 2 + 30))
}
timings

say() { echo "sbtest: $*"; }
die() { rc="$1"; shift; echo "sbtest: $*" >&2; exit "$rc"; }
active() { systemctl is-active --quiet "$1"; }
state_of() { systemctl show -p ActiveState --value "$1" 2>/dev/null || echo unknown; }
busy() { case "$(state_of "$1")" in active|activating|deactivating|reloading) return 0 ;; esac; return 1; }
any_busy() { for u in $UNITS; do busy "$u" && return 0; done; return 1; }

paths() {
    if [ -n "$R" ]; then PIHOME="$R/home/$USER_"; else PIHOME=$(getent passwd "$USER_" | cut -d: -f6); fi
    RUN="$R/run/sbtest"
    VAR="$R/var/tmp/sbtest"
    IDENT="$VAR/.identity"
    RESULTS="$PIHOME/sbtest-results"
}

# A game is up: the kit's helper runs and its own status file (sbhelper.py _write_status, beside its state file) says so.
game_up() {
    active sbtest-helper && [ -f "$IDENT/sbhelper_status.json" ] &&
        grep -q '"state": "in game"' "$IDENT/sbhelper_status.json"
}

# A stop that hangs (a DreamPi holding a call) is killed, then stopped again; nothing waits without a bound. A kit
# unit's stop includes its ExecStopPost (the restore), so the client waits longer than TSTOP for those.
stop_unit() {
    s="$STOP_S"
    case "$1" in sbtest-*) s=$((TSTOP + 30)) ;; esac
    timeout "$s" systemctl stop "$1" && return 0
    echo "sbtest: $1 did not stop in $s s; killing it" >&2
    systemctl kill -s KILL "$1" || true
    timeout "$s" systemctl stop "$1"
}

# install-dreampi.sh's test: pppd, or DreamPi holding a TCP connection or a UDP socket.
dreampi_busy() {
    pgrep -x pppd >/dev/null 2>&1 && return 0
    pid=$(systemctl show -p MainPID --value dreampi.service 2>/dev/null || echo 0)
    [ "${pid:-0}" != 0 ] || return 1
    ss -Htnp state established 2>/dev/null | grep -q "pid=$pid," && return 0
    ss -Hunp 2>/dev/null | grep -q "pid=$pid," && return 0
    return 1
}

is_python() { head -n 1 "$1" 2>/dev/null | grep -q '^#!.*python'; }

# dreampi.py and the python that runs it, as dreampi.service starts it: its SB_DREAMPI (an installed switchboard
# drop-in), else its ExecStart's program followed through symlinks (stock: /usr/local/bin/dreampi --no-daemon), else
# an argument naming dreampi.py, else DreamPi's own folder. The python is dreampi.py's own #! line.
find_dreampi() {
    DREAMPI=""
    for kv in $(systemctl show -p Environment --value dreampi.service 2>/dev/null); do
        case "$kv" in SB_DREAMPI=*) DREAMPI="$R${kv#SB_DREAMPI=}" ;; esac
    done
    argv=$(systemctl show -p ExecStart --value dreampi.service 2>/dev/null | sed -n 's/.*argv\[\]=\([^;]*\);.*/\1/p')
    set -f
    # shellcheck disable=SC2086
    set -- $argv
    set +f
    if [ -z "$DREAMPI" ] && [ $# -gt 0 ] && [ -e "$R$1" ]; then
        f=$(readlink -f "$R$1" 2>/dev/null || echo "$R$1")
        is_python "$f" && DREAMPI="$f"
    fi
    if [ -z "$DREAMPI" ]; then
        for a; do case "$a" in */dreampi.py) DREAMPI="$R$a" ;; esac; done
    fi
    if [ -z "$DREAMPI" ]; then
        DREAMPI="$PIHOME/dreampi/dreampi.py"
        echo "sbtest: dreampi.service's ExecStart ($argv) does not lead to dreampi.py; using $DREAMPI" >&2
    fi
    [ -f "$DREAMPI" ] || die 3 "DreamPi's dreampi.py is not at $DREAMPI; nothing was changed"
    if is_python "$DREAMPI"; then
        DPY=$(head -n 1 "$DREAMPI" | sed 's/^#![[:space:]]*//' | tr -d '\r')
    else
        DPY="/usr/bin/env python"
    fi
}

pack() {    # pack DIR: its folder into the results, then remove it (bounded: never holds up a stop)
    d="$1"
    [ -d "$d" ] || return 0
    mkdir -p "$RESULTS"
    if timeout "$PACK_S" tar -czf - -C "$(dirname "$d")" "$(basename "$d")" > "$RESULTS/sbtest-$(basename "$d").tar.gz"
    then
        rm -rf "$d"
    fi
    chown -R "$USER_" "$RESULTS" 2>/dev/null || true
}

# The helper unit runs as the lab user and has no ExecStopPost (systemd 241 refuses "+" on a transient unit, and the
# restore needs root): the root DreamPi unit is bound to it (BindsTo=), so the helper ending for any reason stops
# that unit too, and its ExecStopPost restores.
# Puts everything back, once (a lock), from whichever kit unit ends first (its ExecStopPost), or from start/stop:
# the other kit unit stopped and waited for; DreamPi started (only if it was running, and never while the kit's
# DreamPi still holds the modem); the paused helpers started; then the results packed. state.env becomes
# restored.env. /run/sbtest itself stays: a client stop or start clears it once no kit unit is busy.
restore() {
    self="$1"
    [ -f "$RUN/state.env" ] || return 0
    . "$RUN/state.env"
    timings
    mkdir "$RUN/restore.lock" 2>/dev/null || return 0
    systemctl --no-block stop sbtest-deadline.timer >/dev/null 2>&1 || true
    for u in $UNITS; do
        [ "$u" = "$self" ] && continue
        case "$(state_of "$u")" in active|activating|reloading) systemctl --no-block stop "$u" || true ;; esac
    done
    for u in $UNITS; do
        [ "$u" = "$self" ] && continue
        i=0
        while busy "$u"; do
            i=$((i + 1))
            if [ "$i" -eq "$KILL_AT" ]; then systemctl kill -s KILL "$u" || true; fi
            [ "$i" -ge "$GIVE_UP" ] && break
            sleep 1
        done
    done
    if [ "$DREAMPI_WAS" = active ]; then
        if [ "$self" != sbtest-dreampi ] && busy sbtest-dreampi; then
            echo "sbtest: sbtest-dreampi still holds the modem: dreampi.service not started; sudo sh sbtest.sh stop" \
                 "finishes the job" >&2
        else
            systemctl --no-block start dreampi.service || echo "sbtest: could not start dreampi.service" >&2
        fi
    fi
    for u in $PAUSED; do
        systemctl --no-block start "$u" || echo "sbtest: could not start $u" >&2
    done
    mv "$RUN/state.env" "$RUN/restored.env"
    d="$VAR/$STAMP"
    if [ -d "$d" ]; then
        timeout "$PACK_S" journalctl -u sbtest-helper -u sbtest-dreampi -u dreampi.service --since "@$START" \
            -o short-iso --no-pager > "$d/journal.txt" 2>&1 || true
        [ -f "$RUN/lab/out.jsonl" ] && cp "$RUN/lab/out.jsonl" "$d/" || true
        cp "$RUN/restored.env" "$d/state.env"
    fi
    pack "$d"
}

# What restore could not do (DreamPi held back while the kit's DreamPi was stuck), done now that no kit unit is busy;
# then DreamPi and the paused services as they were before start: 0, or 1 with what to type.
finish() {
    if [ "$DREAMPI_WAS" = active ] && ! active dreampi.service && ! busy sbtest-dreampi; then
        systemctl --no-block start dreampi.service || true
    fi
    i=0
    while :; do
        bad=0
        if [ "$DREAMPI_WAS" = active ] && ! active dreampi.service; then bad=1; fi
        for u in $PAUSED; do active "$u" || bad=1; done
        [ "$bad" = 0 ] && return 0
        i=$((i + 1))
        [ "$i" -gt "$WAIT_S" ] && break
        sleep 1
    done
    if [ "$DREAMPI_WAS" = active ] && ! active dreampi.service; then
        echo "sbtest: dreampi.service did not come back; type:  sudo systemctl start dreampi.service" >&2
    fi
    for u in $PAUSED; do
        active "$u" || echo "sbtest: $u did not come back; type:  sudo systemctl start $u" >&2
    done
    return 1
}

pack_leftovers() {
    found=""
    for d in "$VAR"/*; do [ -d "$d" ] && { pack "$d"; found=1; }; done
    [ -n "$found" ] && say "packed the results of an earlier run into $RESULTS"
    return 0
}

# Decided by the kit's units, not by a file: whatever is busy is stopped (its ExecStopPost restores), a restore no
# unit got to run is run here, and DreamPi is checked against how it was before start. If no record survived at all,
# an enabled DreamPi is started (that is how the Pi boots). /run/sbtest goes once no kit unit is busy.
do_stop() {
    if [ "${1:-}" != --force ] && game_up; then
        die 7 "a game is up: stop when it ends (status shows it), or sudo sh sbtest.sh stop --force to end it now"
    fi
    systemctl --no-block stop sbtest-deadline.timer >/dev/null 2>&1 || true
    was_busy=""
    for u in $UNITS; do
        if busy "$u"; then was_busy=1; stop_unit "$u" || echo "sbtest: $u did not stop" >&2; fi
    done
    restore ""
    rc=0
    if [ -f "$RUN/restored.env" ]; then
        . "$RUN/restored.env"
        finish || rc=1
        [ "$rc" = 0 ] && say "stopped; DreamPi is as it was. Results: $RESULTS/sbtest-$STAMP.tar.gz"
    elif [ -n "$was_busy" ]; then
        if systemctl is-enabled --quiet dreampi.service && ! active dreampi.service && ! busy sbtest-dreampi; then
            say "the kit's record was lost; starting dreampi.service (it is enabled)"
            systemctl --no-block start dreampi.service || rc=1
        fi
    else
        say "not running"
    fi
    pack_leftovers
    if any_busy; then
        echo "sbtest: a kit unit is still busy; /run/sbtest kept. Run stop again, or restart the Pi" >&2
        rc=1
    else
        rm -rf "$RUN"
    fi
    return "$rc"
}

# A start that fails after changing things: everything put back, and /run/sbtest cleared once no kit unit is busy.
fail_start() {
    restore ""
    any_busy || rm -rf "$RUN"
    die 1 "$1"
}

hours_to_s() {
    awk -v h="$1" 'BEGIN { if (h ~ /^[0-9]+(\.[0-9]+)?$/ && h + 0 >= 0.5 && h + 0 <= 12) printf "%d\n", h * 3600;
                           else exit 1 }'
}

# The pinned files come from SBTEST_BUNDLE, else a sbtest-bundle folder beside this script (laid out as the repo:
# helper/...), else GitHub at each file's pinned commit. Either way each one is checked by md5.
fetch() {   # the pinned files into $1
    dst="$1"
    if [ -z "${SBTEST_BUNDLE:-}" ] && [ -d "$(dirname "$0")/sbtest-bundle" ]; then
        SBTEST_BUNDLE="$(cd "$(dirname "$0")/sbtest-bundle" && pwd)"
    fi
    rows=$(printf '%s\n' "$SBTEST_MANIFEST" | grep -c . || true)
    if [ "$rows" = 0 ] || { [ "$SBTEST_PIN" = UNPINNED ] && [ -z "${SBTEST_BUNDLE:-}" ]; }; then
        die 4 "this sbtest.sh is not pinned yet (helper/lab/mkmanifest_testkit.py writes its pins); nothing was changed"
    fi
    mkdir -p "$dst"
    printf '%s\n' "$SBTEST_MANIFEST" | while read -r md5 commit path; do
        [ -n "$md5" ] || continue
        out="$dst/${path#helper/}"
        mkdir -p "$(dirname "$out")"
        if [ -n "${SBTEST_BUNDLE:-}" ]; then
            cp "$SBTEST_BUNDLE/$path" "$out" || { echo "sbtest: $path is missing from $SBTEST_BUNDLE" >&2; exit 4; }
        else
            curl -fsSL -o "$out" "$RAW/$commit/$path" || { echo "sbtest: could not download $path at $commit" >&2; exit 4; }
        fi
        got=$(md5sum < "$out" | cut -d' ' -f1)
        if [ "$got" != "$md5" ]; then
            echo "sbtest: $path has md5 $got, not the pinned $md5; nothing was changed" >&2
            exit 4
        fi
    done
}

do_start() {
    secs=$(hours_to_s "$1") || die 2 "hours must be 0.5 to 12, not '$1'"
    ROOM="$2"
    case "$ROOM" in [0-9][0-9]) ;; *) die 2 "the room must be two digits, not '$ROOM'" ;; esac
    case "$SYNC" in host|edge) ;; *) die 2 "SBTEST_SYNC must be host or edge, not '$SYNC'" ;; esac
    case "$UDP_PORT" in ''|*[!0-9]*) die 2 "SBTEST_UDP_PORT must be a port 1024-65535, not '$UDP_PORT'" ;; esac
    [ "$UDP_PORT" -ge 1024 ] && [ "$UDP_PORT" -le 65535 ] ||
        die 2 "SBTEST_UDP_PORT must be a port 1024-65535, not '$UDP_PORT'"
    case "$PROBE" in none|wh|bomb) ;; *) die 2 "SBTEST_PROBE must be none, wh or bomb, not '$PROBE'" ;; esac
    case "$GAME_GRACE" in ''|*[!0-9]*) die 2 "SBTEST_GAME_GRACE must be seconds, not '$GAME_GRACE'" ;; esac
    for u in $UNITS sb-lab-dreampi; do
        busy "$u" && die 5 "$u is already running (sudo sh sbtest.sh status); not starting a second one"
    done
    dreampi_busy && die 6 "DreamPi has a call up; start again when it is idle"
    v=$(systemctl --version | awk 'NR == 1 { print $2 }')
    [ "${v:-0}" -ge 236 ] 2>/dev/null || die 3 "systemd $v is too old (236 or newer is needed)"
    pv=$(python3 --version 2>&1 | awk '{ print $2 }')
    case "$pv" in 3.[5-9]*|3.[1-9][0-9]*) ;; *) die 3 "python3 3.5 or newer is needed (found '$pv')" ;; esac
    find_dreampi

    rm -rf "$RUN"                     # a folder from an earlier run (no kit unit is busy: checked above)
    if ! (fetch "$RUN/code"); then rm -rf "$RUN"; exit 4; fi
    cp "$0" "$RUN/code/sbtest.sh"
    # shellcheck disable=SC2086
    if ! SB_DREAMPI="$DREAMPI" $DPY "$RUN/code/dreampi_testkit.py" --check >/dev/null; then
        rm -rf "$RUN"
        die 3 "this DreamPi's netlink.py can't take the kit (above); nothing was changed"
    fi

    STAMP=$(date +%Y%m%d-%H%M%S)
    START=$(date +%s)
    DEADLINE=$((START + secs))
    if active dreampi.service; then DREAMPI_WAS=active; else DREAMPI_WAS=inactive; fi
    PAUSED=""
    for u in $PAUSABLE; do active "$u" && PAUSED="$PAUSED $u"; done
    mkdir -p "$RUN/lab" "$VAR/$STAMP" "$IDENT"
    chmod 0700 "$RUN/lab"
    chown "$USER_" "$RUN/lab" "$VAR/$STAMP" "$IDENT"
    rm -f "$IDENT/sbhelper_status.json"           # the last run's: never read as this run's game
    cat > "$RUN/state.env" <<EOF
STAMP='$STAMP'
START='$START'
DEADLINE='$DEADLINE'
PIN='$SBTEST_PIN'
ROOM='$ROOM'
SYNC='$SYNC'
UDP_PORT='$UDP_PORT'
PROBE='$PROBE'
GAME_GRACE='$GAME_GRACE'
IDENT='$IDENT'
DREAMPI_WAS='$DREAMPI_WAS'
PAUSED='$PAUSED'
USER_='$USER_'
STOP_S='$STOP_S'
VAR='$VAR'
RESULTS='$RESULTS'
EOF

    for u in $PAUSED; do
        stop_unit "$u" || fail_start "$u did not stop; everything is put back"
    done
    if [ "$DREAMPI_WAS" = active ]; then
        stop_unit dreampi.service || fail_start "dreampi.service did not stop; everything is put back"
    fi
    uid=$(id -u "$USER_")
    hard=$((secs + GAME_GRACE + 120))             # the backstop: the deadline timer normally stops it first
    probe_env=""
    [ "$PROBE" = none ] || probe_env="--setenv=SBHELPER_LAG_PROBE=$PROBE"
    # shellcheck disable=SC2086
    if ! systemd-run --unit=sbtest-helper --collect -p "RuntimeMaxSec=$hard" -p "TimeoutStopSec=$TSTOP" \
            -p "User=$USER_" -p "WorkingDirectory=$VAR/$STAMP" \
            --setenv="SBHELPER_PLAYER_FILE=$IDENT/netlink_player.txt" \
            --setenv="SBHELPER_NETLINK=$(dirname "$DREAMPI")" \
            --setenv="SBHELPER_STATE_FILE=$IDENT/sbhelper_state.json" --setenv="SBHELPER_SYNC=$SYNC" $probe_env \
            python3 -u "$RUN/code/sbhelper.py" --host 127.0.0.1 --port "$PORT" --room "$ROOM" --udp-port "$UDP_PORT" $HELPER_ARGS; then
        fail_start "the helper unit did not start; everything is put back"
    fi
    # shellcheck disable=SC2086
    if ! systemd-run --unit=sbtest-dreampi --collect -p "RuntimeMaxSec=$hard" -p "TimeoutStopSec=$TSTOP" \
            -p "BindsTo=sbtest-helper.service" -p "After=sbtest-helper.service" \
            -p "ExecStopPost=/bin/sh $RUN/code/sbtest.sh _restore sbtest-dreampi" \
            --setenv="SB_DREAMPI=$DREAMPI" --setenv="SB_TESTKIT_PORT=$PORT" \
            --setenv="SB_LAB_CTL=$RUN/lab/ctl.json" --setenv="SB_LAB_OUT=$RUN/lab/out.jsonl" --setenv="SB_LAB_UID=$uid" \
            $DPY "$RUN/code/dreampi_testkit.py" --no-daemon; then
        stop_unit sbtest-helper || true
        fail_start "the DreamPi unit did not start; everything is put back"
    fi
    systemd-run --unit=sbtest-deadline --on-active="$secs" --timer-property=AccuracySec=1s \
        /bin/sh "$RUN/code/sbtest.sh" _deadline ||
        echo "sbtest: the time-limit timer did not start; the units still end at $hard s" >&2
    i=0
    until journalctl -u sbtest-helper --since "@$START" -o cat --no-pager 2>/dev/null | grep -q "listening on" &&
            active sbtest-helper && active sbtest-dreampi; do
        i=$((i + 1))
        if [ "$i" -gt "$WAIT_S" ]; then
            echo "sbtest: the helper did not start listening in $WAIT_S s (journalctl -u sbtest-helper); stopping" >&2
            do_stop --force || true
            exit 1
        fi
        sleep 1
    done
    say "running until $(date -d "@$DEADLINE" +%H:%M) ($1 h), room $ROOM, sync $SYNC, probe $PROBE, pin $SBTEST_PIN;" \
        "stop early: sudo sh $0 stop"
}

do_status() {
    if any_busy; then
        if [ -f "$RUN/state.env" ]; then
            . "$RUN/state.env"
            say "running until $(date -d "@$DEADLINE" +%H:%M), room ${ROOM:-?}, sync ${SYNC:-host}, probe ${PROBE:-none}," \
                "link port ${UDP_PORT:-20011}, pin $PIN"
            game_up && say "  a game is up: stop waits for it (or stop --force)"
        else
            say "running (its record in $RUN is missing; sudo sh $0 stop still stops it)"
        fi
        for u in $UNITS dreampi.service ${PAUSED:-}; do say "  $u: $(state_of "$u")"; done
        v=$(journalctl -u sbtest-helper --since "@${START:-0}" -o cat --no-pager 2>/dev/null | grep "listening on" |
            tail -n 1)
        [ -n "$v" ] && say "  helper: $v"
        return 0
    fi
    say "not running"
    for d in "$VAR"/*; do
        [ -d "$d" ] && { say "results of an earlier run are waiting: sudo sh $0 stop packs them"; break; }
    done
    return 3
}

[ "$(id -u)" = 0 ] || exec sudo sh "$0" "$@"
case "${1:-}" in
_deadline)                           # the time-limit timer: let a game end (bounded), then stop
    RUN=$(cd "$(dirname "$0")/.." && pwd)
    [ -f "$RUN/state.env" ] || exit 0
    . "$RUN/state.env"
    waited=0
    if game_up; then
        say "the time is up; waiting for the game to end (at most $GAME_GRACE s)"
        while game_up && [ "$waited" -lt "$GAME_GRACE" ]; do sleep "$POLL_S"; waited=$((waited + POLL_S)); done
    fi
    do_stop --force
    exit $? ;;
_restore)                            # a kit unit's ExecStopPost: this copy lives in /run/sbtest/code
    RUN=$(cd "$(dirname "$0")/.." && pwd)
    [ -f "$RUN/state.env" ] || exit 0
    . "$RUN/state.env"
    restore "${2:-}"
    exit 0 ;;
start)
    [ $# -le 3 ] || die 2 "usage: sbtest.sh start [HOURS] [ROOM]"
    paths
    do_start "${2:-4}" "${3:-$ROOM_DEFAULT}" ;;
stop)
    case "${2:-}" in ''|--force) ;; *) die 2 "usage: sbtest.sh stop [--force]" ;; esac
    paths; do_stop "${2:-}" ;;
status) paths; do_status ;;
forget)
    paths
    do_stop --force || true
    rm -rf "$RESULTS" "$VAR"
    case "$0" in
    */sbtest.sh|sbtest.sh) rm -rf "$(dirname "$0")/sbtest-bundle"; rm -f "$0" ;;
    esac
    say "removed the results and this script (and its sbtest-bundle)" ;;
*)  die 2 "usage: sudo sh sbtest.sh start [HOURS] [ROOM] | stop [--force] | status | forget" ;;
esac
