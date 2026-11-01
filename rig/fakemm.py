#!/usr/bin/env python3
"""LAN stand-ins for saturn.dreampipe.net and STUN, for bench rehearsals without the public matchmaker.
  /usr/bin/python3 rig/fakemm.py [--host 10.0.0.22] [--http 8779] [--stun 8778] [--public 203.0.113.7]
Helpers then take: --matchmaker http://HOST:HTTP/match_service.php --stun HOST:STUN
--public makes every helper look as if it shared one NAT (the same-NAT path)."""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "helper", "tests"))
import test_e2e  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--http", type=int, default=8779)
    ap.add_argument("--stun", type=int, default=8778)
    ap.add_argument("--public")
    a = ap.parse_args()
    mm = test_e2e.Matchmaker(bind=(a.host, a.http))
    st = test_e2e.Stun(a.public, bind=(a.host, a.stun))
    print("matchmaker %s, STUN %s:%d" % (mm.url, a.host, st.port), flush=True)
    seen = 0
    while True:
        time.sleep(0.5)
        for q in mm.log[seen:]:
            print(time.strftime("%H:%M:%S"), json.dumps(q), flush=True)
        seen = len(mm.log)


if __name__ == "__main__":
    main()
