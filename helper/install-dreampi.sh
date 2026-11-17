#!/bin/bash
# Install (or remove) the switchboard helper on a DreamPi. Idempotent; safe to re-run.
#   helper/install-dreampi.sh [--uninstall] [--purge] [--no-restart] [SSH_HOST]
# With SSH_HOST (e.g. pi@dreampi.local) it copies itself and sbhelper.py there and runs with sudo.
set -eu

UNINSTALL=0 PURGE=0 RESTART=1 HOST=""
for a in "$@"; do
    case "$a" in
        --uninstall) UNINSTALL=1 ;;
        --purge) PURGE=1 ;;
        --no-restart) RESTART=0 ;;
        -h|--help) sed -n 2,4p "$0"; exit 0 ;;
        -*) echo "unknown option $a" >&2; exit 2 ;;
        *) HOST="$a" ;;
    esac
done
HERE=$(cd "$(dirname "$0")" && pwd)

if [ -n "$HOST" ]; then
    flags=()
    [ $UNINSTALL = 1 ] && flags+=(--uninstall)
    [ $PURGE = 1 ] && flags+=(--purge)
    [ $RESTART = 0 ] && flags+=(--no-restart)
    ssh "$HOST" 'rm -rf /tmp/sbhelper-install && mkdir /tmp/sbhelper-install'
    scp -q "$HERE/install-dreampi.sh" "$HERE/sbhelper.py" "$HOST:/tmp/sbhelper-install/"
    exec ssh "$HOST" "sudo bash /tmp/sbhelper-install/install-dreampi.sh ${flags[*]-}; rc=\$?; rm -rf /tmp/sbhelper-install; exit \$rc"
fi

[ "$(id -u)" = 0 ] || exec sudo bash "$0" "$@"

SB_USER=${SB_USER:-${SUDO_USER:-pi}}
[ "$SB_USER" = root ] && SB_USER=pi
SB_HOME=$(getent passwd "$SB_USER" | cut -d: -f6)
DEST="$SB_HOME/sbhelper"
DREAMPI="$SB_HOME/dreampi"
CODE=${SB_CODE:-7926}
PORT=${SB_PORT:-20011}
NAME="Switchboard helper"
UNIT=/etc/systemd/system/sbhelper.service
STAMP=$(date +%Y%m%d-%H%M%S)
# netlink.py reads /boot's copy in preference to its own folder's
CONFIG="$DREAMPI/netlink_config.ini"
[ -f /boot/netlink_config.ini ] && CONFIG=/boot/netlink_config.ini

say() { echo "sbhelper-install: $*"; }

backup() {
    [ -f "$1" ] || return 0
    cp -p "$1" "$1.bak-$STAMP"
    say "backed up $1 -> $1.bak-$STAMP"
}

# Prints the [server:CODE] section's "host:port:name", or nothing.
section() {
    python3 - "$CONFIG" "$CODE" <<'EOF'
import configparser, sys
c = configparser.ConfigParser()
c.read(sys.argv[1])
s = "server:" + sys.argv[2]
if c.has_section(s):
    print("%s:%s:%s" % (c.get(s, "host", fallback=""), c.get(s, "port", fallback=""), c.get(s, "name", fallback="")))
EOF
}

# A call in progress: pppd, or the dreampi process holding a TCP connection or a netlink UDP socket.
dreampi_busy() {
    pgrep -x pppd >/dev/null && return 0
    local pid
    pid=$(systemctl show -p MainPID --value dreampi 2>/dev/null || echo 0)
    [ "${pid:-0}" != 0 ] || return 1
    ss -Htnp state established 2>/dev/null | grep -q "pid=$pid," && return 0
    ss -Hunp 2>/dev/null | grep -q "pid=$pid," && return 0
    return 1
}

# netlink.py reads its config only when dreampi starts.
reload_dreampi() {
    systemctl is-active -q dreampi || { say "dreampi is not running; the route applies when it starts"; return 0; }
    if [ $RESTART = 0 ]; then
        say "not restarting dreampi (--no-restart): the change applies at its next start or a reboot"
    elif dreampi_busy; then
        say "dreampi has a call up: NOT restarting it. Re-run this script when it is idle, or reboot later"
    else
        say "restarting dreampi (idle) so netlink.py reads the config"
        systemctl restart dreampi
    fi
}

if [ $UNINSTALL = 1 ]; then
    if [ -f "$UNIT" ]; then
        systemctl disable --now sbhelper 2>/dev/null || true
        rm -f "$UNIT"
        systemctl daemon-reload
        say "removed $UNIT"
    fi
    cur=$(section)
    if [ -n "$cur" ]; then
        case "$cur" in
            *":$NAME") ;;
            *) say "[server:$CODE] in $CONFIG is not ours ($cur); left as is"; cur="" ;;
        esac
    fi
    if [ -n "$cur" ]; then
        backup "$CONFIG"
        python3 - "$CONFIG" "$CODE" <<'EOF'
import sys
path, head = sys.argv[1], "[server:%s]" % sys.argv[2]
out, skip = [], False
with open(path) as f:
    for line in f:
        s = line.strip()
        if s.startswith("["):
            skip = s == head
            if skip and out and not out[-1].strip():
                out.pop()           # the blank line the install put before it
        if not skip:
            out.append(line)
with open(path, "w") as f:
    f.writelines(out)
EOF
        say "removed [server:$CODE] from $CONFIG"
        reload_dreampi
    fi
    if [ $PURGE = 1 ]; then
        rm -rf "$DEST"
        say "removed $DEST"
    elif [ -d "$DEST" ]; then
        say "kept $DEST (player name and links; --purge removes it)"
    fi
    say "uninstalled"
    exit 0
fi

[ -f "$HERE/sbhelper.py" ] || { echo "no sbhelper.py beside $0" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 5))' || { echo "needs python3 >= 3.5" >&2; exit 1; }
[ -f "$DREAMPI/netlink.py" ] || { echo "no $DREAMPI/netlink.py: not a DreamPi with netlink support" >&2; exit 1; }
if [ -f /boot/noautoupdates.txt ]; then
    echo "/boot/noautoupdates.txt exists: netlink.py then skips its config entirely, so dial $CODE cannot" >&2
    echo "reach the helper. Remove that file (or ask upstream to parse the config anyway) and re-run." >&2
    exit 1
fi

install -d -o "$SB_USER" -g "$(id -gn "$SB_USER")" "$DEST"
changed=0
if ! cmp -s "$HERE/sbhelper.py" "$DEST/sbhelper.py"; then
    backup "$DEST/sbhelper.py"
    install -m 644 -o "$SB_USER" -g "$(id -gn "$SB_USER")" "$HERE/sbhelper.py" "$DEST/sbhelper.py"
    say "installed $DEST/sbhelper.py"
    changed=1
fi

unit="[Unit]
Description=Saturn switchboard helper (dial $CODE)
After=network-online.target
Wants=network-online.target

[Service]
User=$SB_USER
WorkingDirectory=$DEST
ExecStart=/usr/bin/python3 -u $DEST/sbhelper.py --host 127.0.0.1 --port $PORT
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target"
if [ "$(cat "$UNIT" 2>/dev/null)" != "$unit" ]; then
    backup "$UNIT"
    printf '%s\n' "$unit" > "$UNIT"
    systemctl daemon-reload
    say "wrote $UNIT"
    changed=1
fi
systemctl enable -q sbhelper
if [ $changed = 1 ]; then systemctl restart sbhelper; else systemctl start sbhelper; fi
say "sbhelper service $(systemctl is-active sbhelper); log: journalctl -u sbhelper"

cur=$(section)
want="127.0.0.1:$PORT:$NAME"
if [ "$cur" = "$want" ]; then
    say "[server:$CODE] already in $CONFIG"
elif [ -n "$cur" ]; then
    echo "[server:$CODE] in $CONFIG points elsewhere ($cur); not changing it" >&2
    exit 1
else
    backup "$CONFIG"
    [ -z "$(tail -c1 "$CONFIG")" ] || echo >> "$CONFIG"
    printf '\n[server:%s]\nname = %s\nhost = 127.0.0.1\nport = %s\nhandler = transparent\n' \
        "$CODE" "$NAME" "$PORT" >> "$CONFIG"
    say "added [server:$CODE] -> 127.0.0.1:$PORT to $CONFIG"
    reload_dreampi
fi
say "installed"
