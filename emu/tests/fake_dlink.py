"""A stand-in for emu/dlink.py: takes its arguments, answers its control protocol on --control, and logs every request
to OUT/requests.jsonl (its arguments and environment to OUT/fake.json). Its helper and worker are sleepers, named in
OUT/pids.json as dlink names them and ended on quit. FAKE_DLINK_DEAF=1: it ignores quit."""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("SBEMU_UNDER_TEST") or str(Path(__file__).resolve().parent.parent))
from padserver import listen  # noqa: E402
import procs  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("disc")
ap.add_argument("--out", required=True)
ap.add_argument("--control", type=int, required=True)
ap.add_argument("--ini")
ap.add_argument("--real-lan", action="store_true")
ap.add_argument("--line")
a = ap.parse_args()
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
keys = ("RIG", "NLB", "PROBE_SRC", "SIM_CORE", "SIM_BIOS", "SS_SATIATOR_DIR", "SBHELPER_PLAYER_FILE",
        "SBHELPER_STATE_FILE", "SBHELPER_UDP_PORT", "SBHELPER_WEB_PORT")
(out / "fake.json").write_text(json.dumps(dict(argv=sys.argv[1:], env={k: os.environ.get(k) for k in keys},
                                               discs=Path(a.disc).read_text().splitlines(), pid=os.getpid())))
kids = {k: subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"]) for k in ("helper", "worker")}
procs.write_pids(out / "pids.json", **{k: p.pid for k, p in kids.items()})
log = open(out / "requests.jsonl", "a", buffering=1)
lock = threading.Lock()
threading.Timer(300, os._exit, (1,)).start()       # never outlive a broken test run


def client(c):
    f = c.makefile("rw")
    try:
        for line in f:
            req = json.loads(line)
            with lock:
                log.write(json.dumps(req) + "\n")
            if req.get("quit") and not os.environ.get("FAKE_DLINK_DEAF"):
                f.write('{"quit": true}\n')
                f.flush()
                for p in kids.values():
                    p.kill()
                os._exit(0)
            if req.get("status"):
                r = dict(dcd=False, name="FAKE", game="00000000", mode=0, status="")
            elif "raw" in req:
                r = {}
            else:
                time.sleep(int(req.get("frames", 1)) / 600.0)
                r = dict(shot=str(out / "sat" / req["shot"]) if req.get("shot") else None, t=time.time())
            f.write(json.dumps(r) + "\n")
            f.flush()
    except (OSError, ValueError):
        pass
    c.close()


srv = listen(a.control)
print("running; control on 127.0.0.1:%d" % a.control, flush=True)
while True:
    c, _ = srv.accept()
    threading.Thread(target=client, args=(c,), daemon=True).start()
