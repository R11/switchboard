#!/usr/bin/env python3
"""sbemu: a Saturn online in the emulator. Beetle with the NetLink modem (the kit's core and worker), the MiSTer
daemon behind its UART, the switchboard helper on your network, and Aether booted from an SD card folder.

  python sbemu.py setup --name NAME --sd SD --bios BIOSDIR --worker KIT/beetle-modem [--stun]
  python sbemu.py run [--fg]          start (--fg: stay in this window; Ctrl-C stops)
  python sbemu.py stop | status | page
  python sbemu.py ctl tap A | hold DOWN 9 | shot [LABEL] | busy | idle | status

setup checks the BIOS (by MD5), the SD layout (autoboot.iso, aether/, online/ or AetherOnlineGames/), free ports, the
core and Python (Pillow), and with --stun what the internet sees; it writes sbemu.ini (--config, default ./sbemu.ini)
only when nothing failed. Run setup with no options to check an existing sbemu.ini again. See docs/emulator.md.
"""

import argparse
import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import checks  # noqa: E402
import padserver  # noqa: E402
import procs  # noqa: E402

LEVEL = {"ok": "  ok ", "warn": "WARN ", "error": "FAIL "}


def config_path(a):
    return Path(a.config or os.environ.get("SBEMU_INI") or "sbemu.ini").resolve()


def setup(a):
    path = config_path(a)
    cfg = {}
    if path.exists():
        cfg = checks.load(path)
    given = dict(name=a.name, sd=a.sd, bios=a.bios, worker=a.worker, core=a.core, bridge=a.bridge, probe=a.probe,
                 helper=a.helper, python=a.python, data=a.data, ports=a.ports, line=a.line, dll_dir=a.dll_dir,
                 helper_args=a.helper_args)
    for k, v in given.items():
        if v is None:
            continue
        if k in checks.PATH_KEYS:
            v = checks.abspath(v, os.getcwd())
        cfg[k] = v
    if cfg.get("bios") and Path(cfg["bios"]).is_file():
        cfg["bios"] = str(Path(cfg["bios"]).parent)
    cfg.setdefault("data", str(path.parent / "sbemu-data"))
    for k in ("core", "bridge", "probe"):
        if a.worker and getattr(a, k) is None:
            cfg.pop(k, None)            # a new kit: its own core, bridge and probe
    cfg = checks.defaults(cfg)
    running = procs.alive(procs.read_pids(pidfile(cfg)).get("sbemu"))
    found = checks.check_all(cfg, deep=not a.quick, stun=a.stun)
    if running:                         # its own ports are busy
        found = [f for f in found if f[1] != "ports"] + [("warn", "ports", "sbemu is running: ports not checked")]
    for level, area, msg in found:
        print("%s %-7s %s" % (LEVEL[level], area, msg))
    bad = [f for f in found if f[0] == "error"]
    if bad and not a.force:
        print("%d problem%s; %s not written" % (len(bad), "" if len(bad) == 1 else "s", path))
        return 1
    checks.save(path, cfg)
    if a.name:
        player = Path(cfg["data"]) / "state" / "netlink_player.txt"
        player.parent.mkdir(parents=True, exist_ok=True)
        player.write_text(cfg["name"] + "\n")
    print("wrote %s" % path)
    return 0


def pidfile(cfg):
    return Path(cfg["data"]) / "sbemu.pid"


def prepare(cfg):
    """The run folder, disc list, daemon ini, environment and dlink command for one run."""
    data = Path(cfg["data"])
    state = data / "state"
    state.mkdir(parents=True, exist_ok=True)
    run = data / ("run-" + time.strftime("%Y%m%d-%H%M%S"))
    mac = run / "mac"
    mac.mkdir(parents=True, exist_ok=True)
    (data / "current.txt").write_text(str(run) + "\n")
    player = state / "netlink_player.txt"
    if not player.exists():
        player.write_text(cfg["name"] + "\n")
    (mac / "netlink_player.txt").write_text(player.read_text())
    sd = Path(cfg["sd"])
    menu = checks.find(sd, "autoboot.cue")
    if not menu:
        menu = data / "autoboot.cue"
        menu.write_text('FILE "%s" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'
                        % checks.find(sd, "autoboot.iso"))
    ds = [menu]
    for name in ("AetherOnlineGames", "online"):
        g = checks.find(sd, name)
        if g and g.is_dir():
            ds += checks.disc_cues(g)
    m3u = data / "discs.m3u"
    m3u.write_text("".join("%s\n" % d for d in ds))
    ps = checks.ports(cfg)
    ini = run / "netlink.ini"
    ini.write_text("[helper]\ncode = 7926\nport = %d\npath = %s\nargs = %s\n" % (ps["call"], cfg["helper"],
                                                                                 cfg.get("helper_args", "")))
    env = dict(os.environ, RIG=cfg["worker"], NLB=cfg["bridge"], PROBE_SRC=cfg["probe"], SIM_CORE=cfg["core"],
               SIM_BIOS=cfg["bios"], SS_SATIATOR_DIR=str(sd), SBHELPER_PLAYER_FILE=str(player),
               SBHELPER_STATE_FILE=str(state / "sbhelper_state.json"), SBHELPER_UDP_PORT=str(ps["udp"]),
               SBHELPER_WEB_PORT=str(ps["page"]), PYTHONDONTWRITEBYTECODE="1")
    if cfg.get("dll_dir"):
        env["SIM_DLL_DIR"] = cfg["dll_dir"]
    cmd = [cfg["python"], cfg.get("dlink") or str(HERE / "dlink.py"), str(m3u), "--out", str(mac), "--control",
           str(ps["dlink"]), "--ini", str(ini), "--real-lan"]
    if checks.line(cfg):
        cmd += ["--line", checks.line(cfg)]
    return dict(run=run, mac=mac, ds=[str(d) for d in ds], sd=sd, env=env, cmd=cmd, ports=ps)


def quit_dlink(port, p, wait=15.0):
    """dlink's quit (it stops its helper and worker), then Popen.terminate/kill if it is still up."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(b'{"quit":true}\n')
            s.recv(256)
    except OSError:
        pass
    try:
        p.wait(wait)
    except BaseException:      # TimeoutExpired, or a second Ctrl-C while waiting
        procs.end(p)


def track(pf, base, kids, stop, lock):
    """Copies dlink's helper and worker pids (`kids`, its pids.json) into the pid file until `stop`."""
    seen = {}
    while not stop.wait(1):
        got = procs.read_pids(kids)
        with lock:
            if got != seen and not stop.is_set():
                seen = got
                procs.write_pids(pf, **dict(base, **got))


def supervise(cfg):
    """run --fg: dlink as a child, the pad server here, until quit, Ctrl-C or dlink's exit."""
    pf = pidfile(cfg)
    if procs.alive(procs.read_pids(pf).get("sbemu")):
        print("already running (sbemu.py status)")
        return 1
    bad = [f for f in checks.check_files(cfg) + checks.check_sd(cfg["sd"]) + checks.check_ports(cfg)
           if f[0] == "error"]
    if bad:
        for f in bad:
            print("FAIL  %-7s %s" % f[1:])
        return 1
    r = prepare(cfg)
    ps = r["ports"]
    stop, lock = threading.Event(), threading.Lock()
    if os.name == "posix":
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    p = procs.spawn(r["cmd"], r["mac"] / "stdout.log", env=r["env"])
    base = dict(sbemu=os.getpid(), dlink=p.pid, run=str(r["run"]))
    procs.write_pids(pf, **base)
    threading.Thread(target=track, args=(pf, base, r["mac"] / "pids.json", stop, lock), daemon=True).start()
    padserver.say("dlink %d; discs: %s" % (p.pid, ", ".join(Path(d).parent.name for d in r["ds"])))
    try:
        if not padserver.wait_port(ps["dlink"], 120, alive=lambda: p.poll() is None and not stop.is_set()):
            padserver.say("the console did not come up; see %s" % (r["mac"] / "stdout.log"))
            return 1
        pad = padserver.Pad(ps["dlink"])
        srv = padserver.listen(ps["pad"])
        threading.Thread(target=pad.run, daemon=True).start()
        threading.Thread(target=padserver.lid, args=(pad, r["mac"] / "worker-stderr.log", r["ds"], r["sd"]),
                         daemon=True).start()
        threading.Thread(target=lambda: (p.wait(), stop.set()), daemon=True).start()
        padserver.say("running; pad server on %d" % ps["pad"])
        try:
            padserver.serve_ctl(srv, pad, r["ds"], stop, quit_ok=True)
        finally:
            srv.close()
    except KeyboardInterrupt:
        pass
    finally:
        with lock:
            stop.set()
        quit_dlink(ps["dlink"], p)
        try:
            pf.unlink()
        except OSError:
            pass
        padserver.say("stopped (dlink exit %s)" % p.returncode)
    return 0


def run(a, cfg):
    if a.fg:
        return supervise(cfg)
    pf = pidfile(cfg)
    if procs.alive(procs.read_pids(pf).get("sbemu")):
        print("already running (sbemu.py status)")
        return 1
    Path(cfg["data"]).mkdir(parents=True, exist_ok=True)
    log = Path(cfg["data"]) / "sbemu.log"
    start = log.stat().st_size if log.exists() else 0
    q = procs.spawn([sys.executable, str(Path(__file__).resolve()), "--config", str(config_path(a)), "run", "--fg"],
                    log, detach=True)
    pad = checks.ports(cfg)["pad"]
    end = time.monotonic() + a.wait
    while time.monotonic() < end and q.poll() is None:
        if padserver.ctl(pad, ["discs"], timeout=5) is not None:
            print("running (log %s); stop with: sbemu.py stop" % log)
            return 0
        time.sleep(0.5)
    print("did not start in %g s (exit %s); this run's end of %s:" % (a.wait, q.poll(), log))
    with open(log, "rb") as f:
        f.seek(start)
        print("".join(f.read().decode(errors="replace").splitlines(True)[-15:]))
    if q.poll() is None:
        halt(cfg, force=True)
        procs.end(q)
    return 1


KIDS = ("dlink", "helper", "worker")


def halt(cfg, force=False):
    """quit through the pad server; with force, or no answer, the pid file's processes by pid."""
    pf = pidfile(cfg)
    pids = procs.read_pids(pf)
    if not pids:
        print("not running")
        return 0
    r = padserver.ctl(checks.ports(cfg)["pad"], ["quit"], timeout=10)
    answered = r not in (None, padserver.BUSY)
    end = time.monotonic() + 30
    while answered and procs.alive(pids.get("sbemu")) and time.monotonic() < end:
        time.sleep(0.2)
    if answered and not pf.exists():    # the supervisor ended its own; old pids may be reused by now
        print("stopped")
        return 0
    left = [k for k in KIDS + ("sbemu",) if procs.alive(pids.get(k))]
    if left and not (answered or force):
        print("pid file %s names live pids %s but %s; if they are sbemu's, run stop --force"
              % (pf, ", ".join("%s %s" % (k, pids[k]) for k in left),
                 "the pad server is busy and did not answer quit" if r == padserver.BUSY else
                 "nothing answers on the pad port"))
        return 1
    for k in left:
        procs.kill(pids[k])
    try:
        pf.unlink()
    except OSError:
        pass
    print("stopped")
    return 0


def status(cfg):
    pids = procs.read_pids(pidfile(cfg))
    r = padserver.ctl(checks.ports(cfg)["pad"], ["status"], timeout=10)
    if r is not None:
        print("running (sbemu %s, dlink %s, %s)" % (pids.get("sbemu"), pids.get("dlink"), pids.get("run")))
        try:
            print(json.dumps(json.loads(r), indent=1))
        except ValueError:
            print(r)
        return 0
    if procs.alive(pids.get("sbemu")):
        print("starting, or not answering (sbemu pid %s)" % pids["sbemu"])
        return 1
    left = ["%s %s" % (k, pids[k]) for k in KIDS if procs.alive(pids.get(k))]
    if left:
        print("console left running without its supervisor (%s); end it with: sbemu.py stop --force" % ", ".join(left))
        return 1
    print("not running")
    return 3


def page(cfg):
    sb = checks.helper_module(cfg["helper"])
    ip = sb.lan_address()
    if not ip:
        print("no home-network address on this computer: the page is off")
        return 1
    print("http://%s:%d/" % (ip, checks.ports(cfg)["page"]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="sbemu.ini (default $SBEMU_INI, else ./sbemu.ini)")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("setup", help="check and write sbemu.ini")
    for k in ("name", "sd", "bios", "worker", "core", "bridge", "probe", "helper", "python", "data", "ports", "line",
              "dll-dir", "helper-args"):
        s.add_argument("--" + k)
    s.add_argument("--stun", nargs="?", const=True, metavar="HOST:PORT",
                   help="ask a STUN server what the internet sees")
    s.add_argument("--quick", action="store_true", help="skip loading the core and Python checks")
    s.add_argument("--force", action="store_true", help="write sbemu.ini even with problems")
    r = sub.add_parser("run", help="start the console")
    r.add_argument("--fg", action="store_true", help="stay in this window; Ctrl-C stops")
    r.add_argument("--wait", type=float, default=150, help="seconds to wait for the console (default 150)")
    t = sub.add_parser("stop")
    t.add_argument("--force", action="store_true", help="end the pids in the pid file even if they do not answer")
    sub.add_parser("status")
    sub.add_parser("page", help="the companion page's address")
    c = sub.add_parser("ctl", help="the pad: tap A | hold DOWN 9 | shot LABEL | busy | idle | status | discs")
    c.add_argument("words", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "setup":
        return setup(a)
    if not a.cmd:
        ap.print_help()
        return 2
    cfg = checks.load(config_path(a))
    if a.cmd == "run":
        return run(a, cfg)
    if a.cmd == "stop":
        return halt(cfg, a.force)
    if a.cmd == "status":
        return status(cfg)
    if a.cmd == "page":
        return page(cfg)
    got = padserver.ctl(checks.ports(cfg)["pad"], a.words)
    print("not running" if got is None else got)
    return 1 if got in (None, padserver.BUSY) or got.startswith("error") else 0


if __name__ == "__main__":
    sys.exit(main())
