#!/usr/bin/env bash
# Swap the Mac Beetle's disc to m3u index N (tray open, change, close, reset).
M="$(dirname "$0")/mac.sh"
"$M" ctl '{"raw":{"eject":true}}' >/dev/null; "$M" ctl '{"frames":30}' >/dev/null
"$M" ctl "{\"raw\":{\"disc\":$1}}" >/dev/null; "$M" ctl '{"raw":{"eject":false}}' >/dev/null
"$M" ctl '{"frames":30}' >/dev/null; "$M" ctl '{"raw":{"reset":true}}' >/dev/null
date -u '+%T swapped to disc '"$1"
