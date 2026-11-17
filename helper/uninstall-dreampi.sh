#!/bin/sh
# Remove the switchboard helper from a DreamPi: helper/uninstall-dreampi.sh [--purge] [--no-restart] [SSH_HOST]
exec "$(dirname "$0")/install-dreampi.sh" --uninstall "$@"
