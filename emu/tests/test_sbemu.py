#!/usr/bin/env python3
"""emu/sbemu.py against fakes: setup's checks, run/stop by pid file, and the pad protocol (fake_dlink.py stands in for
the console). SBEMU_UNDER_TEST: another emu folder (prove_fail.py's mutants).  python -m unittest -v test_sbemu"""

import hashlib
import importlib
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent.parent
EMU = Path(os.environ.get("SBEMU_UNDER_TEST") or TESTS.parent)
HELPER = REPO / "helper" / "sbhelper.py"
sys.path.insert(0, str(EMU))
sys.path.insert(0, str(REPO / "helper" / "tests"))
checks = importlib.import_module("checks")
procs = importlib.import_module("procs")
sbemu = importlib.import_module("sbemu")
padserver = importlib.import_module("padserver")


def free_ports(n):
    socks, out = [], []
    for _ in range(n):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        socks.append(s)
        out.append(s.getsockname()[1])
    for s in socks:
        s.close()
    return out


def cli(*argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = sbemu.main(list(argv))
    return rc, buf.getvalue()


class Kit:
    """A fake kit, BIOS folder and SD card in a temp folder; the BIOS dump's MD5 is made the known one."""

    def __init__(self, root):
        self.root = Path(root)
        self.bios = self.root / "bios"
        self.bios.mkdir()
        self.dump = os.urandom(checks.BIOS_SIZE)
        (self.bios / "mpr-17933.bin").write_bytes(self.dump)
        self.sd = self.root / "sd"
        (self.sd / "aether").mkdir(parents=True)
        (self.sd / "autoboot.iso").write_bytes(b"\0" * 2048)
        for g in ("SBBOMB", "SBDHL"):
            (self.sd / "online" / g).mkdir(parents=True)
            (self.sd / "online" / g / (g + ".cue")).write_text('FILE "x.bin" BINARY\n')
            (self.sd / "online" / g / "x.bin").write_bytes(b"")
        w = self.root / "kit" / "beetle-modem"
        (w / "core-source").mkdir(parents=True)
        (w / "modem.py").write_text("")
        (w / checks.core_name()).parent.mkdir(parents=True, exist_ok=True)
        (w / checks.core_name()).write_bytes(b"not a core")
        (self.root / "kit" / "bridge").mkdir()
        (self.root / "kit" / "bridge" / "at_modem.py").write_text("")
        (self.root / "kit" / "scripts" / "link-probe").mkdir(parents=True)
        (self.root / "kit" / "scripts" / "link-probe" / "worker_probe.py").write_text("")
        self.worker = w
        self.ini = self.root / "sbemu.ini"
        self.ports = free_ports(5)

    def args(self, *more):
        return ["--config", str(self.ini), "setup", "--quick", "--name", "EMU-TEST", "--sd", str(self.sd), "--bios",
                str(self.bios), "--worker", str(self.worker), "--helper", str(HELPER), "--ports",
                ",".join(map(str, self.ports))] + list(more)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sbemu-test-")
        self.kit = Kit(self.tmp)
        self.saved = dict(checks.BIOS)
        checks.BIOS["mpr-17933.bin"] = hashlib.md5(self.kit.dump).hexdigest()

    def tearDown(self):
        checks.BIOS.clear()
        checks.BIOS.update(self.saved)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def errors(self, found, area):
        return [m for level, a, m in found if a == area and level == "error"]


class Setup(Base):
    def test_a_good_kit_passes_and_writes_the_ini(self):
        args = self.kit.args()
        args[args.index("--bios") + 1] = str(self.kit.bios / "mpr-17933.bin")     # the file stands for its folder
        rc, out = cli(*args)
        self.assertEqual(rc, 0, out)
        cfg = checks.load(self.kit.ini)
        self.assertEqual(cfg["name"], "EMU-TEST")
        self.assertEqual(cfg["line"], "14400,15")
        self.assertTrue(os.path.samefile(cfg["bios"], self.kit.bios))
        self.assertTrue(os.path.samefile(cfg["core"], self.kit.worker / checks.core_name()))

    def test_relative_paths_are_from_the_cwd_not_the_ini(self):
        rel = ["--config", "sp ace/rel.ini", "setup", "--quick"]
        cwd = os.getcwd()
        os.chdir(self.kit.root)
        try:
            args = self.kit.args()[3:]
            for k, v in (("--sd", "sd"), ("--bios", "bios"), ("--worker", "kit/beetle-modem")):
                args[args.index(k) + 1] = v
            rc, out = cli(*rel + args)
            self.assertEqual(rc, 0, out)
            rc, out = cli(*rel)                         # the written ini checks again
            self.assertEqual(rc, 0, out)
        finally:
            os.chdir(cwd)
        self.assertTrue(os.path.samefile(checks.load(self.kit.root / "sp ace" / "rel.ini")["sd"], self.kit.sd))

    def test_a_bad_bios_hash_fails_and_writes_nothing(self):
        (self.kit.bios / "mpr-17933.bin").write_bytes(os.urandom(checks.BIOS_SIZE))
        bios = self.errors(checks.check_bios(self.kit.bios), "bios")
        self.assertTrue(bios and "expected" in bios[0], bios)
        rc, out = cli(*self.kit.args())
        self.assertEqual(rc, 1, out)
        self.assertFalse(self.kit.ini.exists())

    def test_a_misnamed_bios_is_named(self):
        (self.kit.bios / "mpr-17933.bin").rename(self.kit.bios / "us.bin")
        bios = self.errors(checks.check_bios(self.kit.bios), "bios")
        self.assertTrue(bios and "us.bin" in bios[0] and "rename" in bios[0], bios)

    def test_each_missing_sd_part_is_caught(self):
        self.assertEqual(self.errors(checks.check_sd(self.kit.sd), "sd"), [])
        for part, word in (("autoboot.iso", "autoboot.iso"), ("aether", "aether"), ("online", "online")):
            p = self.kit.sd / part
            hide = self.kit.root / ("hidden-" + part)
            p.rename(hide)
            try:
                errs = self.errors(checks.check_sd(self.kit.sd), "sd")
                self.assertTrue(any(word in e for e in errs), (part, errs))
            finally:
                hide.rename(p)

    def test_a_disc_whose_cue_names_a_missing_file_fails(self):
        (self.kit.sd / "online" / "SBDHL" / "SBDHL.cue").write_text('FILE "x.bin" BINARY\nFILE y.raw BINARY\n')
        errs = self.errors(checks.check_sd(self.kit.sd), "sd")
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("SBDHL", errs[0])
        self.assertIn("y.raw", errs[0])

    def test_a_missing_core_says_missing(self):
        cfg = checks.defaults(dict(worker=str(self.kit.worker), helper=str(HELPER)))
        (self.kit.worker / checks.core_name()).unlink()
        errs = self.errors(checks.check_files(cfg), "core")
        self.assertTrue(errs and "missing" in errs[0], errs)

    def test_a_server_on_the_lan_address_holds_its_port(self):
        cfg = checks.defaults(dict(ports=",".join(map(str, self.kit.ports)), helper=str(HELPER)))
        lan = checks.lan_address(cfg)
        if not lan or lan.startswith("127."):
            self.skipTest("no home-network address")
        srv = socket.socket()
        srv.bind((lan, self.kit.ports[3]))
        srv.listen(1)
        try:
            errs = self.errors(checks.check_ports(cfg), "ports")
            self.assertTrue(any(str(self.kit.ports[3]) in e for e in errs), errs)
        finally:
            srv.close()

    def test_aether_online_games_stands_in_for_online(self):
        (self.kit.sd / "online").rename(self.kit.sd / "AetherOnlineGames")
        self.assertEqual(self.errors(checks.check_sd(self.kit.sd), "sd"), [])

    def test_a_busy_port_is_caught(self):
        cfg = checks.defaults(dict(ports=",".join(map(str, self.kit.ports))))
        self.assertEqual(self.errors(checks.check_ports(cfg), "ports"), [])
        tcp = socket.socket()
        tcp.bind(("127.0.0.1", self.kit.ports[1]))
        tcp.listen(1)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind(("0.0.0.0", self.kit.ports[2]))
        try:
            errs = self.errors(checks.check_ports(cfg), "ports")
            self.assertTrue(any(str(self.kit.ports[1]) in e for e in errs), errs)
            self.assertTrue(any(str(self.kit.ports[2]) in e for e in errs), errs)
            rc, out = cli(*self.kit.args())
            self.assertEqual(rc, 1, out)
        finally:
            tcp.close()
            udp.close()

    def test_the_stun_probe_reads_the_helpers_answer(self):
        import test_e2e
        st = test_e2e.Stun("203.0.113.9")
        try:
            sb = checks.helper_module(HELPER)
            got = checks.stun_probe(sb, ("127.0.0.1", st.port), 0)
        finally:
            st.close()
        self.assertEqual(got[0], "203.0.113.9")


class QuitDlink(unittest.TestCase):
    def test_a_second_ctrl_c_still_ends_dlink(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        waits = []

        def wait(timeout=None):
            waits.append(timeout)
            if len(waits) == 1:
                raise KeyboardInterrupt
            return subprocess.Popen.wait(p, timeout)
        p.wait = wait
        try:
            try:
                sbemu.quit_dlink(free_ports(1)[0], p, wait=5)
            except KeyboardInterrupt:
                self.fail("the second Ctrl-C escaped quit_dlink")
            self.assertIsNotNone(p.poll())
        finally:
            procs.end(p)


class Lid(unittest.TestCase):
    def test_the_menu_comes_back_with_a_reset_and_a_game_without(self):
        """Step 4 (#20, F5C2E51, S6): SBLINK's EXIT is satret.c's s_emulate("") then SYSRES, after which a real
        Satiator boots its menu. lid() put the menu disc in with no reset, and the SYSRES had already run with the tray
        open, so Beetle sat in the BIOS CD player. The menu's disc now comes back with a reset (as `ctl disc` does); a
        card menu's own launch (s_emulate of an image) still gets no reset: the menu boots that disc itself."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        sd = tmp / "sd"
        (sd / "AetherOnlineGames" / "SBLINK").mkdir(parents=True)
        ds = [str(tmp / "data" / "autoboot.cue"), str(sd / "AetherOnlineGames" / "SBLINK" / "SBLINK.cue")]
        log = tmp / "worker-stderr.log"
        log.write_text("")
        calls = []

        class FakePad:
            def do(self, req):
                calls.append(req)
                return {}
        threading.Thread(target=padserver.lid, args=(FakePad(), str(log), ds, str(sd)), daemon=True).start()
        time.sleep(0.5)

        def said(line, n):
            with open(log, "a") as f:
                f.write(line + "\n")
            end = time.time() + 5
            while len(calls) < n and time.time() < end:
                time.sleep(0.05)
            time.sleep(0.3)
            got = [c.get("raw") for c in calls if "raw" in c]
            del calls[:]
            return got
        game = said("[satiator] emulate '/AetherOnlineGames/SBLINK/out.desc'", 6)
        self.assertEqual(game, [dict(eject=True), dict(disc=1), dict(eject=False)])
        menu = said("[satiator] emulate ''", 8)
        self.assertEqual(menu, [dict(eject=True), dict(disc=0), dict(eject=False), dict(reset=True)])


class PadErrors(unittest.TestCase):
    def test_a_console_that_is_gone_answers_error_not_ok(self):
        dl, port = free_ports(2)                        # nothing listens on dl: dlink is gone
        pad = padserver.Pad(dl)
        threading.Thread(target=pad.run, daemon=True).start()
        srv, stop = padserver.listen(port), threading.Event()
        serve = threading.Thread(target=padserver.serve_ctl, args=(srv, pad, ["a/x.cue"], stop), daemon=True)
        serve.start()
        try:
            for w in (["tap", "A"], ["hold", "A", "3"], ["disc", "0"], ["shot"], ["status"]):
                got = padserver.ctl(port, w, timeout=30)
                self.assertTrue(got.startswith("error"), (w, got))
        finally:
            stop.set()
            serve.join(5)
            srv.close()
            pad.ask = lambda req: time.sleep(3600)      # park the pad thread


class Running(Base):
    def setUp(self):
        super().setUp()
        rc, out = cli(*self.kit.args())
        self.assertEqual(rc, 0, out)
        with open(self.kit.ini, "a") as f:
            f.write("dlink = %s\n" % (TESTS / "fake_dlink.py"))
        self.cfg = checks.load(self.kit.ini)
        self.pad = checks.ports(self.cfg)["pad"]

    def tearDown(self):
        pids = procs.read_pids(sbemu.pidfile(self.cfg))
        cli("--config", str(self.kit.ini), "stop", "--force")
        left = [pids.get(k) for k in ("sbemu", "dlink", "helper", "worker")]   # killed without the code under test
        for f in Path(self.cfg["data"]).glob("run-*/mac/*.json"):
            got = procs.read_pids(f)
            left += [got.get("pid"), got.get("helper"), got.get("worker")]
        for pid in {int(p) for p in left if p} - {os.getpid()}:
            try:
                os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
                if os.name == "posix":
                    os.waitpid(pid, os.WNOHANG)
            except (OSError, ChildProcessError):
                pass
        os.environ.pop("FAKE_DLINK_DEAF", None)
        super().tearDown()

    def start(self):
        rc, out = cli("--config", str(self.kit.ini), "run", "--wait", "30")
        self.assertEqual(rc, 0, out)
        return procs.read_pids(sbemu.pidfile(self.cfg))

    def fake(self):
        run = Path(procs.read_pids(sbemu.pidfile(self.cfg))["run"])
        return json.loads((run / "mac" / "fake.json").read_text())

    def requests(self):
        run = Path(procs.read_pids(sbemu.pidfile(self.cfg))["run"])
        return [json.loads(x) for x in (run / "mac" / "requests.jsonl").read_text().splitlines()]

    def kids(self):
        """The fake's helper and worker, once the supervisor has them in the pid file."""
        end = time.monotonic() + 10
        while "worker" not in procs.read_pids(sbemu.pidfile(self.cfg)):
            self.assertLess(time.monotonic(), end, "the pid file never named the helper and worker")
            time.sleep(0.1)
        pids = procs.read_pids(sbemu.pidfile(self.cfg))
        self.assertTrue(procs.alive(pids["helper"]) and procs.alive(pids["worker"]), pids)
        return pids

    def wait_dead(self, *pids, secs=20):
        end = time.monotonic() + secs
        while time.monotonic() < end and any(procs.alive(p) for p in pids):
            time.sleep(0.2)
        return not any(procs.alive(p) for p in pids)

    def test_run_then_stop_round_trips_by_pid_file(self):
        self.start()
        pids = self.kids()
        self.assertTrue(procs.alive(pids["sbemu"]) and procs.alive(pids["dlink"]), pids)
        self.assertEqual(cli("--config", str(self.kit.ini), "run")[0], 1)       # one at a time
        rc, out = cli("--config", str(self.kit.ini), "status")
        self.assertEqual(rc, 0, out)
        t = time.monotonic()
        rc, out = cli("--config", str(self.kit.ini), "stop")
        self.assertEqual(rc, 0, out)
        self.assertLess(time.monotonic() - t, 10, "quit is not graceful")
        self.assertTrue(self.wait_dead(pids["sbemu"], pids["dlink"], pids["helper"], pids["worker"]), pids)
        self.assertFalse(sbemu.pidfile(self.cfg).exists())
        self.assertEqual(cli("--config", str(self.kit.ini), "status")[0], 3)
        self.assertEqual(self.errors(checks.check_ports(self.cfg), "ports"), [])     # free again at once

    def test_the_console_gets_the_configs_bios_sd_line_and_discs(self):
        self.start()
        f = self.fake()
        self.assertTrue(os.path.samefile(f["env"]["SIM_BIOS"], self.kit.bios))
        self.assertTrue(os.path.samefile(f["env"]["SS_SATIATOR_DIR"], self.kit.sd))
        self.assertEqual(f["env"]["SBHELPER_WEB_PORT"], str(self.kit.ports[3]))
        self.assertIn("--line", f["argv"])
        self.assertEqual(f["argv"][f["argv"].index("--line") + 1], "14400,15")
        self.assertEqual([Path(d).parent.name for d in f["discs"][1:]], ["SBBOMB", "SBDHL"])
        iso = Path(f["discs"][0]).read_text().split('"')[1]
        self.assertTrue(os.path.samefile(iso, self.kit.sd / "autoboot.iso"))

    def test_quit_ends_a_console_that_ignores_quit(self):
        os.environ["FAKE_DLINK_DEAF"] = "1"
        pids = self.start()
        rc, out = cli("--config", str(self.kit.ini), "ctl", "quit")       # as Ctrl-C does, without stop's own kill
        self.assertEqual((rc, out.strip()), (0, "stopping"))
        self.assertTrue(self.wait_dead(pids["sbemu"], pids["dlink"], secs=40), pids)

    def test_a_stale_pid_file_reads_as_stopped(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        Path(self.cfg["data"]).mkdir(parents=True, exist_ok=True)
        procs.write_pids(sbemu.pidfile(self.cfg), sbemu=p.pid, dlink=p.pid, run="")
        self.assertEqual(cli("--config", str(self.kit.ini), "status")[0], 3)
        self.assertEqual(cli("--config", str(self.kit.ini), "stop")[0], 0)
        self.assertFalse(sbemu.pidfile(self.cfg).exists())

    def test_stop_ends_unanswering_pids_only_when_forced(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            Path(self.cfg["data"]).mkdir(parents=True, exist_ok=True)
            procs.write_pids(sbemu.pidfile(self.cfg), sbemu=p.pid, dlink=p.pid, run="")
            self.assertEqual(cli("--config", str(self.kit.ini), "stop")[0], 1)
            self.assertIsNone(p.poll())
            self.assertEqual(cli("--config", str(self.kit.ini), "stop", "--force")[0], 0)
            self.assertTrue(self.wait_dead(p.pid, secs=10))
        finally:
            procs.end(p)

    def test_a_console_without_its_supervisor_is_seen_and_ended_by_force(self):
        self.start()
        pids = self.kids()
        os.kill(pids["sbemu"], getattr(signal, "SIGKILL", signal.SIGTERM))   # as taskkill /F: no cleanup
        self.assertTrue(self.wait_dead(pids["sbemu"], secs=5))
        rc, out = cli("--config", str(self.kit.ini), "status")
        self.assertEqual(rc, 1, out)
        self.assertIn("without its supervisor", out)
        self.assertEqual(cli("--config", str(self.kit.ini), "stop")[0], 1)
        rc, out = cli("--config", str(self.kit.ini), "stop", "--force")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.wait_dead(pids["dlink"], pids["helper"], pids["worker"], secs=10), pids)

    def test_a_graceful_stop_kills_no_pid_it_no_longer_owns(self):
        self.start()
        pids = self.kids()
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:            # the pid file's worker pid, reused by an unrelated process
            procs.write_pids(sbemu.pidfile(self.cfg), **dict(pids, worker=other.pid))
            rc, out = cli("--config", str(self.kit.ini), "stop")
            self.assertEqual(rc, 0, out)
            self.assertTrue(self.wait_dead(pids["sbemu"], pids["dlink"], pids["helper"], pids["worker"]), pids)
            self.assertIsNone(other.poll())
        finally:
            procs.end(other)

    def test_a_run_that_times_out_ends_what_it_started(self):
        Path(self.cfg["data"]).mkdir(parents=True, exist_ok=True)
        (Path(self.cfg["data"]) / "sbemu.log").write_text("A-PREVIOUS-RUN\n")
        rc, out = cli("--config", str(self.kit.ini), "run", "--wait", "0")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("A-PREVIOUS-RUN", out)
        time.sleep(3)                                   # the fake console is up within a second when left alone
        self.assertEqual(cli("--config", str(self.kit.ini), "status")[0], 3)
        fakes = [procs.read_pids(f) for f in Path(self.cfg["data"]).glob("run-*/mac/*.json")]
        self.assertTrue(self.wait_dead(*[f.get(k) for f in fakes for k in ("pid", "helper", "worker")], secs=10),
                        fakes)

    def test_stop_during_a_long_hold_is_prompt(self):
        pids = self.start()
        held = []
        t = threading.Thread(target=lambda: held.append(padserver.ctl(self.pad, ["hold", "A", "12000"])))
        t.start()                                       # 20 s in the fake
        end = time.monotonic() + 10
        while not any(r.get("frames") == 12000 for r in self.requests()):
            self.assertLess(time.monotonic(), end, "the hold never reached the console")
            time.sleep(0.1)
        rc, out = cli("--config", str(self.kit.ini), "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("busy", out)
        t0 = time.monotonic()
        rc, out = cli("--config", str(self.kit.ini), "stop")
        self.assertEqual(rc, 0, out)
        self.assertLess(time.monotonic() - t0, 5, out)
        self.assertTrue(self.wait_dead(pids["sbemu"], pids["dlink"], secs=5), pids)
        t.join(30)

    def test_ctl_speaks_the_pad_protocol(self):
        self.start()
        rc, out = cli("--config", str(self.kit.ini), "ctl", "tap", "A")
        self.assertEqual((rc, out.strip()), (0, "tapped A"))
        rc, out = cli("--config", str(self.kit.ini), "ctl", "hold", "DOWN+C", "9")
        self.assertEqual((rc, out.strip()), (0, "held DOWN+C"))
        rc, out = cli("--config", str(self.kit.ini), "ctl", "shot", "menu")
        self.assertTrue(out.strip().endswith("_menu.png"), out)
        reqs = [r for r in self.requests() if r.get("buttons") or r.get("shot") or r.get("frames") in (9, 14)]
        self.assertIn(dict(frames=14, buttons=[0]), reqs)
        self.assertIn(dict(frames=9, buttons=[5, 11]), reqs)
        self.assertTrue(any(r.get("shot", "").endswith("_menu.png") and r["frames"] == 1 for r in reqs), reqs)
        self.assertEqual(cli("--config", str(self.kit.ini), "ctl", "busy")[1].strip(), "mode busy")
        time.sleep(1.5)
        n = len(self.requests())
        self.assertEqual(cli("--config", str(self.kit.ini), "ctl", "idle")[1].strip(), "mode idle")
        busy = [r for r in self.requests()[:n] if r.get("frames") == 2]
        self.assertTrue(any(r["buttons"] for r in busy[-40:]), busy[-40:])
        rc, out = cli("--config", str(self.kit.ini), "ctl", "status")
        self.assertEqual(json.loads(out)["name"], "FAKE")
        self.assertEqual(cli("--config", str(self.kit.ini), "ctl", "discs")[1].strip(), "0:menu 1:SBBOMB 2:SBDHL")


if __name__ == "__main__":
    unittest.main()
