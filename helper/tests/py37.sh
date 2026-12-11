#!/bin/sh
# The helper's suites under Python 3.7 (a DreamPi's python3) in a python:3.7-slim container.
# usage: helper/tests/py37.sh [unittest module ...]   (default: test_sbhelper test_games test_links test_lobby test_e2e test_lockstep test_rooms test_web test_room_rules test_status test_switch test_leave test_notes test_agent_notes test_aether_compat)
set -eu
REPO=$(cd "$(dirname "$0")/../.." && pwd)
MODS=${*:-test_sbhelper test_games test_links test_lobby test_e2e test_lockstep test_rooms test_web test_room_rules test_status test_switch test_leave test_notes test_agent_notes test_aether_compat}
exec docker run --rm -v "$REPO/helper:/src/helper:ro" python:3.7-slim sh -c \
    "python -V && mkdir -p /tmp/r && cp -r /src/helper /tmp/r/ && cd /tmp/r/helper/tests && \
     PYTHONDONTWRITEBYTECODE=1 python -m unittest $MODS"
