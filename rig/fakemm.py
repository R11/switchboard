#!/usr/bin/env python3
"""Stand-ins for saturn.dreampipe.net and STUN, for bench rehearsals without the public matchmaker.
  /usr/bin/python3 rig/fakemm.py [--host 10.0.0.22] [--http 8779] [--stun 8778] [--public 203.0.113.7] [--outside 8777]
Helpers then take: --matchmaker http://HOST:HTTP/match_service.php --stun HOST:STUN
HOST is 127.0.0.1 (Mac-only runs) unless given: --host 10.0.0.22 serves a real bench's MiSTer or DreamPi.
--public makes every helper look as if it shared one NAT (the same-NAT path); --outside adds a STUN that does not, for
a player outside that household. The matchmaker keeps one entry per client IP, as saturn.dreampipe.net does."""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "helper", "tests"))
import test_e2e  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--http", type=int, default=8779)
    ap.add_argument("--stun", type=int, default=8778)
    ap.add_argument("--public")
    ap.add_argument("--outside", type=int, help="a second STUN port answering each sender's own address")
    a = ap.parse_args()
    mm = test_e2e.Matchmaker(bind=(a.host, a.http))
    st = test_e2e.Stun(a.public, bind=(a.host, a.stun))
    print("matchmaker %s, STUN %s:%d" % (mm.url, a.host, st.port), flush=True)
    if a.outside:
        print("outside STUN %s:%d" % (a.host, test_e2e.Stun(bind=(a.host, a.outside)).port), flush=True)
    seen = 0
    while True:
        time.sleep(0.5)
        for q in mm.log[seen:]:
            print(time.strftime("%H:%M:%S"), json.dumps(q), flush=True)
        seen = len(mm.log)


if __name__ == "__main__":
    main()
