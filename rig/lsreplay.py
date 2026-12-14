#!/usr/bin/env python3
"""lsreplay.py: a lockstep game recorded and replayed in Beetle (notes/design.md, *Recorded inputs*). One Satiator
console (rig/macemu.py, the kit's fake Satiator, no cartridge) boots a game disc whose session file names only it; the
real helper hosts the session. `record` plays FRAMES runs with a live pad (START, then busy play) and keeps the bundles;
`replay` plays that file with the pad idle. Every phase logs the console's state hashes (the session file's "hashes")
and holds at FRAMES (its .hold), then takes a screenshot and digests work RAM. Offline: rig/fakemm.py, links and
announces on 127.0.0.1 ports of their own.

  /usr/bin/python3 rig/lsreplay.py run OUT --sd SD [--boot SBBOMB] [--game ID] [--frames 1800] [--replays 2]

SD holds <boot>'s folder under AetherOnlineGames/ (mkonline.py's name for it) (hard links to the disc's files are made under OUT, never written). OUT/report.json compares
each replay with the recording: the bundle digests, the state hashes at every run both sent, the screenshot, and work
RAM by 64 KB chunk (reported, not judged: it holds the hook's transport state and the stack, which differ by timing)."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(SWB))
from mkonline import disc_dir  # noqa: E402
KIT = os.environ.get("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/rig-main/netlink/"
                            "beetle-modem")
MM_HTTP, MM_STUN = 18979, 18978
PORTS = "17991,17992,21191,17993,21192"
DL, CTL = 17991, 17992
NAME = "LABBOMB"


def say(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def emu(out, *words):
    r = subprocess.run(["/usr/bin/python3", str(HERE / "macemu.py"), "ctl"] + list(words) +
                       ["--dir", str(out), "--ports", PORTS], stdout=subprocess.PIPE, universal_newlines=True,
                       timeout=180)
    return r.stdout.strip()


def dl(req):
    import socket
    s = socket.create_connection(("127.0.0.1", DL), timeout=120)
    f = s.makefile("rw")
    f.write(json.dumps(req) + "\n")
    f.flush()
    r = json.loads(f.readline())
    s.close()
    return r


def ram_digest():
    """Work RAM high and low, read through the rig's peek (the console is held, so it stands still)."""
    h, parts = hashlib.sha1(), {}
    for base, size in ((0x06000000, 0x100000), (0x00200000, 0x100000)):
        for a in range(base, base + size, 0x10000):
            r = dl({"raw": {"peek": [["m", "%08X" % a, 0x10000]]}})
            data = bytes.fromhex(r["mem"]["m"]) if isinstance(r["mem"]["m"], str) else bytes(r["mem"]["m"])
            h.update(data)
            parts["%08X" % a] = hashlib.sha1(data).hexdigest()[:12]
    return h.hexdigest()[:16], parts


def wait_log(path, pattern, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        try:
            text = path.read_text(errors="replace")
        except OSError:
            text = ""
        m = re.search(pattern, text)
        if m:
            return m
        time.sleep(1)
    raise SystemExit("%s: no %r in %.0f s" % (path, pattern, secs))


def phase(out, name, a, session):
    d = out / name
    d.mkdir()
    sfile = d / "session.json"
    Path(str(sfile) + ".hold").write_text("%d\n" % a.frames)
    args = "--session %s --matchmaker http://127.0.0.1:%d/match_service.php --stun 127.0.0.1:%d --lan-addr 127.0.0.1 " \
           "--lan-ports 21191 --lobby off" % (sfile, MM_HTTP, MM_STUN)
    subprocess.run(["/usr/bin/python3", str(HERE / "macemu.py"), "start", "--dir", str(d), "--name", NAME, "--satiator",
                    str(out / "sd"), "--boot", a.boot, "--kit", KIT, "--ports", PORTS, "--helper-args", args],
                   check=True, stdout=open(d / "macemu.log", "w"), stderr=subprocess.STDOUT)
    log = d / "current" / "mac" / "sbhelper.log"
    try:
        game = a.game or wait_log(log, r"HELLO ver \d+ caps \w+ game (\w{8})", 240).group(1)
        sfile.write_text(json.dumps(dict(session, game=game, hashes=str(d / "hashes.txt"))))  # read within 2 s
        wait_log(log, r"our Saturn said GO", 240)
        say("%s: lockstep started" % name)
        if "record" in session:             # the title takes START from run ~650 (~32 s here); then the menus
            time.sleep(32)
            for _ in range(3):
                emu(d, "tap", "START")
                time.sleep(3)
            emu(d, "busy")                  # a busy player: directions, and C, which confirms
        last = a.frames - 1
        wait_log(log, r"bundles 0-%d digest" % last, a.frames / 50.0 + 240)
        time.sleep(4)
        emu(d, "idle")
        shot = emu(d, "shot", name)
        ram, parts = ram_digest()
        text = log.read_text(errors="replace")
        hashes = dict(l.split() for l in (d / "hashes.txt").read_text().split("\n") if l)
        res = dict(bundles=re.findall(r"bundles 0-(\d+) digest (\w+)", text), hashes=hashes, ram=ram,
                   ram_parts=parts, shot=shot.split()[-1] if shot else None, log=str(log))
        res["shot_sha1"] = hashlib.sha1(Path(res["shot"]).read_bytes()).hexdigest()[:16] if res["shot"] and \
            Path(res["shot"]).exists() else None
        say("%s: bundles %s, %d state hashes, ram %s, shot %s" % (name, res["bundles"][-1:], len(hashes), ram,
                                                                 res["shot_sha1"]))
        return res
    finally:
        subprocess.run(["/usr/bin/python3", str(HERE / "macemu.py"), "stop", "--dir", str(d)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)


def run(a):
    out = Path(a.out).resolve()
    out.mkdir(parents=True)
    src = disc_dir(Path(a.sd) / "AetherOnlineGames", a.boot)
    dst = out / "sd" / "AetherOnlineGames" / src.name
    dst.mkdir(parents=True)
    for f in src.iterdir():
        os.link(f, dst / f.name)
    mm = subprocess.Popen(["/usr/bin/python3", str(HERE / "fakemm.py"), "--http", str(MM_HTTP), "--stun", str(MM_STUN)],
                          stdout=open(out / "fakemm.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    rep = dict(frames=a.frames, boot=a.boot, game=a.game)
    try:
        time.sleep(1)
        rec = out / "match.lsrec"
        base = {"seats": [NAME], "delay": 4, "pad": a.pad, "mode": "fixed"}
        rep["record"] = phase(out, "record", a, dict(base, record=str(rec)))
        rep["replays"] = [phase(out, "replay%d" % (i + 1), a, dict(base, replay=str(rec))) for i in range(a.replays)]
    finally:
        os.killpg(mm.pid, signal.SIGTERM)
    phases = [rep["record"]] + rep["replays"]
    common = sorted(set.intersection(*(set(p["hashes"]) for p in phases)), key=int)
    diff = [r for r in common if len({p["hashes"][r] for p in phases}) > 1]
    rep["state_hashes"] = dict(runs_in_every_phase=len(common), last=common[-1] if common else None,
                               differing=len(diff), first_differing=diff[0] if diff else None,
                               per_phase=[len(p["hashes"]) for p in phases])
    rep["same"] = dict(bundles=len({json.dumps(p["bundles"]) for p in phases}) == 1,
                       shot=len({p["shot_sha1"] for p in phases}) == 1, ram=len({p["ram"] for p in phases}) == 1,
                       ram_chunks_differing=sorted(k for k in phases[0]["ram_parts"]
                                                   if len({p["ram_parts"][k] for p in phases}) > 1))
    rep["ok"] = rep["same"]["bundles"] and rep["same"]["shot"] and len(common) > a.frames // 8 and not diff
    for p in phases:
        p.pop("hashes")
    (out / "report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(dict(ok=rep["ok"], same=rep["same"], state_hashes=rep["state_hashes"],
                          report=str(out / "report.json"))))
    return 0 if rep["ok"] else 1


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run",))
    ap.add_argument("out")
    ap.add_argument("--sd", default="/tmp/aether-live/sd")
    ap.add_argument("--boot", default="SBBOMB")
    ap.add_argument("--game", help="the session's match id (default: the one the disc's HELLO says)")
    ap.add_argument("--pad", type=int, default=1)
    ap.add_argument("--frames", type=int, default=1800)
    ap.add_argument("--replays", type=int, default=2)
    return run(ap.parse_args())


if __name__ == "__main__":
    sys.exit(main())
