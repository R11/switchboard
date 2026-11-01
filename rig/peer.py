#!/usr/bin/env python3
"""A headless player for bench runs: an sbhelper with its own name, ports and state, and a scripted
Saturn on its local side (helper/tests/test_e2e.Saturn) sitting in the switchboard on GAME.

  /usr/bin/python3 rig/peer.py DIR NAME --port 20021 --game lb [--ready R11] [--matchmaker URL] [--stun HOST:PORT]

touch DIR/join: one FIND (join) through the matchmaker, to meet whoever is waiting there now.
--ready: READY for that player whenever it is in this game.
Logs every STATE change, and any START (which would mean this player was given a game)."""

import argparse
import os
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "helper", "tests"))
import test_e2e  # noqa: E402

sb = test_e2e.sb
GAMES = {"dh": (test_e2e.DIE_HARD, b"DIE HARD ARCADE"), "lb": (test_e2e.LAST_BRONX, b"LAST BRONX")}


class Helper:
    def __init__(self, a):
        os.makedirs(a.dir, exist_ok=True)
        self.port = a.port
        self.log_path = os.path.join(a.dir, "sbhelper.log")
        pf = os.path.join(a.dir, "netlink_player.txt")
        with open(pf, "w") as f:
            f.write(a.name + "\n")
        env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(a.port), SBHELPER_PLAYER_FILE=pf,
                   SBHELPER_UDP_PORT=str(a.port), SBHELPER_STATE_FILE=os.path.join(a.dir, "sbhelper_state.json"),
                   PYTHONDONTWRITEBYTECODE="1")
        self.p = subprocess.Popen([sys.executable, test_e2e.SUT, "--matchmaker", a.matchmaker, "--stun", a.stun],
                                  env=env, stdout=open(self.log_path, "a"), stderr=subprocess.STDOUT)

    def log(self):
        with open(self.log_path) as f:
            return f.read()[-4000:]


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("name")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--game", choices=sorted(GAMES), default="lb")
    ap.add_argument("--ready", default="")
    ap.add_argument("--matchmaker", default="http://127.0.0.1:8779/match_service.php")
    ap.add_argument("--stun", default="10.0.0.22:8778")
    a = ap.parse_args()
    h = Helper(a)
    try:
        game, title = GAMES[a.game]
        s = test_e2e.Saturn(h, game, title)
        assert s.my_game(game, title) == sb.T_OK
        last, trigger = None, os.path.join(a.dir, "join")
        say("%s on %s, helper port %d" % (a.name, title.decode(), a.port))
        while True:
            st = s.poll_start()
            if st:
                say("START %r: this player was given a game" % (st,))
                time.sleep(0.5)
                continue
            flags, rows = s.poll()
            view = (flags & sb.F_FINDING, sorted((n, r[1], r[2], s.ready_flags[n]) for n, r in rows.items()))
            if view != last:
                say("flags %02x %s" % (flags, " ".join("%s:w%d:%08X:i%d/t%d" % (n, w, g, rf[0], rf[1])
                                                      for n, w, g, rf in view[1])))
                last = view
            if os.path.exists(trigger):
                os.remove(trigger)
                say("FIND join -> %02x" % s.ask(sb.T_FIND, b"\0\0" + bytes([sb.ROLE_JOIN]))[0])
            r = rows.get(a.ready)
            if r and r[1] == sb.W_SWITCHBOARD and r[2] == game and not s.ready_flags[a.ready][0]:
                s.ask(sb.T_READY, bytes([r[0]]) + struct.pack(">I", game))
                say("READY for %s" % a.ready)
            time.sleep(0.5)
    finally:
        h.p.terminate()


if __name__ == "__main__":
    main()
