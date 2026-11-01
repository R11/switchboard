#!/usr/bin/env python3
"""A phone-line glitch on the Mac rig's local call: sits between the daemon's helper route and sbhelper,
and on SIGUSR1 cuts the call in progress (the daemon then drops carrier, as a modem would).
  /usr/bin/python3 rig/linedrop.py --listen 20012 --to 20011     ([helper] port = 20012, args --port 20011)"""

import argparse
import signal
import socket
import threading
import time

pairs, lock = [], threading.Lock()


def log(msg):
    print("%s %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def pump(src, dst):
    try:
        while True:
            data = src.recv(4096)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    for s in (src, dst):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    with lock:
        pairs[:] = [p for p in pairs if src not in p]


def cut(*_):
    with lock:
        live, pairs[:] = list(pairs), []
    for a, b in live:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    log("line cut (%d call%s)" % (len(live), "" if len(live) == 1 else "s"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", type=int, default=20012)
    ap.add_argument("--to", type=int, default=20011)
    a = ap.parse_args()
    signal.signal(signal.SIGUSR1, cut)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", a.listen))
    srv.listen(4)
    log("listening on %d -> %d" % (a.listen, a.to))
    while True:
        c, _ = srv.accept()
        try:
            h = socket.create_connection(("127.0.0.1", a.to), timeout=5)
        except OSError as e:
            log("helper not answering: %s" % e)
            c.close()
            continue
        h.settimeout(None)
        with lock:
            pairs.append((c, h))
        log("call open")
        threading.Thread(target=pump, args=(c, h), daemon=True).start()
        threading.Thread(target=pump, args=(h, c), daemon=True).start()


if __name__ == "__main__":
    main()
