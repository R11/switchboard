#!/usr/bin/env python3
"""A headless player for bench runs: an sbhelper with its own name, ports and state, and a scripted version 5
switchboard on its local side (helper/tests/test_e2e.LobbySaturn) sitting in the lobby on GAME.

  /usr/bin/python3 rig/peer.py DIR NAME --port 20012 [--game dh] [--matchmaker URL --stun HOST:PORT] [--real-lan]

The helper's peer links and LAN announces stay on 127.0.0.1 (a Mac-only run with rig/fakemm.py) unless --real-lan.
Without --matchmaker the helper uses saturn.dreampipe.net (room -1) and Google's STUN, as installed: --real-lan only.
Files dropped in DIR are commands, read once a second and removed:
  ask      (holding a player name)  ask that player to play
  accept   (a name, or empty: anyone)  accept the next ask from them; decline (a name): decline it
  offline / online                  GO OFFLINE / GO ONLINE
  quit                              stop the helper (SIGTERM: BYE and a matchmaker timeout), then exit
Logs every change to the players list and the lobby trailer, and any START (which means this player was given a
game; it never answers GO)."""

import argparse
import os
import signal
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "helper", "tests"))
import test_e2e  # noqa: E402

sb = test_e2e.sb
GAMES = {"dh": (test_e2e.DIE_HARD, b"DIE HARD ARCADE"), "lb": (test_e2e.LAST_BRONX, b"LAST BRONX"),
         "touge": (0xACDC7656, b"TOUGE KING")}
WHERE = {0: "joining", 1: "menu", 2: "with-me", 3: "playing", 4: "OFF", 5: "lost", 6: "gone", 7: "switching",
         8: "LOADING", 9: "IDLE"}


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
                   PYTHONDONTWRITEBYTECODE="1", SBHELPER_WEB_PORT="0")
        if not a.real_lan:
            env.update(SBHELPER_UDP_HOST="127.0.0.1", SBHELPER_LAN_ADDR="127.0.0.1")
        args = (["--matchmaker", a.matchmaker] if a.matchmaker else []) + (["--stun", a.stun] if a.stun else [])
        self.p = test_e2e.subprocess.Popen([sys.executable, test_e2e.SUT] + args, env=env,
                                           stdout=open(self.log_path, "a"), stderr=test_e2e.subprocess.STDOUT)

    def log(self):
        with open(self.log_path) as f:
            return f.read()[-4000:]


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def take(d, name):
    path = os.path.join(d, name)
    if not os.path.exists(path):
        return None
    with open(path) as f:
        text = f.read().strip()
    os.remove(path)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("name")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--game", choices=sorted(GAMES), default="dh")
    ap.add_argument("--matchmaker")
    ap.add_argument("--stun")
    ap.add_argument("--real-lan", action="store_true", help="peer links and LAN announces on the real network")
    a = ap.parse_args()
    if not a.real_lan and not (a.matchmaker and a.stun):
        ap.error("off the real LAN the helper needs --matchmaker and --stun (rig/fakemm.py); or give --real-lan")
    h = Helper(a)
    accept, decline = None, None
    try:
        game, title = GAMES[a.game]
        s = test_e2e.LobbySaturn(h, game, title)
        assert s.my_game(game, title) == sb.T_OK
        say("%s on %s, helper port %d" % (a.name, title.decode(), a.port))
        last = None
        while True:
            rows, tr = s.state(touched=True)
            if rows is None:
                say("START %r: this player was given a game" % (tr["start"].hex(),))
                time.sleep(1.0)
                continue
            view = (tr.get("lobby"), tr.get("partner"), tr.get("want"),
                    sorted((n, WHERE.get(r[1], r[1]), r[3], r[4]) for n, r in rows.items()))
            if view != last:
                say("lobby %s partner %s want %08X | %s" % (view[0], view[1], view[2] or 0, " ".join(
                    "%s:%s:%x/%x" % x for x in view[3])))
                last = view
            for n, r in rows.items():
                if r[4] & sb.R_THEY_ASKED and not r[3] & sb.R_PARTNER:
                    if decline is not None and decline in ("", n):
                        say("DECLINE %s -> %02x" % (n, s.req(sb.T_ANSWER, bytes([r[0], 0]))))
                        decline = None
                    elif accept is not None and accept in ("", n):
                        say("ACCEPT %s -> %02x" % (n, s.req(sb.T_ANSWER, bytes([r[0], 1]))))
                        accept = None
            who = take(a.dir, "ask")
            if who and who in rows:
                say("ASK %s -> %02x" % (who, s.req(sb.T_ASK, bytes([rows[who][0]]))))
            got = take(a.dir, "accept")
            accept = got if got is not None else accept
            got = take(a.dir, "decline")
            decline = got if got is not None else decline
            for cmd, on in (("offline", 0), ("online", 1)):
                if take(a.dir, cmd) is not None:
                    say("ONLINE %d -> %02x" % (on, s.req(sb.T_ONLINE, bytes([on]))))
            if take(a.dir, "quit") is not None:
                say("quit: stopping the helper")
                h.p.send_signal(signal.SIGTERM)
                h.p.wait(5)
                return
            time.sleep(0.5)
    finally:
        if h.p.poll() is None:
            h.p.terminate()


if __name__ == "__main__":
    main()
