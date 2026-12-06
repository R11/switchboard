#!/usr/bin/env python3
"""Break emu/*.py one way at a time (in a copy) and check the named test fails each time (about 4 minutes).
  python prove_fail.py [LABEL,...]    SBEMU_TEST_NLB=<bridge> also runs the dlink mutations"""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
EMU = os.path.dirname(HERE)
S, D, R = "test_sbemu.Setup.", "test_sbemu.Running.", "test_dlink.Quit."

MUTATIONS = [
    ("checks.py", "bios: any hash passes", "        if got == want:\n", "        if True:\n",
     S + "test_a_bad_bios_hash_fails_and_writes_nothing"),
    ("checks.py", "bios: a misnamed dump not looked for", "        if h == want:", "        if 0:",
     S + "test_a_misnamed_bios_is_named"),
    ("checks.py", "sd: no autoboot.iso passes", "if iso and iso.is_file() else", "if True else",
     S + "test_each_missing_sd_part_is_caught"),
    ("checks.py", "sd: no aether/ passes", "if ae and ae.is_dir() else", "if True else",
     S + "test_each_missing_sd_part_is_caught"),
    ("checks.py", "sd: no games folder passes", "    if not games:\n", "    if False:\n",
     S + "test_each_missing_sd_part_is_caught"),
    ("checks.py", "sd: AetherOnlineGames not read", '(find(sd, "AetherOnlineGames"), find(sd, "online"))',
     '(find(sd, "online"),)', S + "test_aether_online_games_stands_in_for_online"),
    ("checks.py", "ports: every port free", "    lans = (lan,) if lan else ()\n",
     "    return True\n", S + "test_a_busy_port_is_caught"),
    ("checks.py", "ports: the LAN address not probed", "lans = (lan,) if lan else ()", "lans = ()",
     S + "test_a_server_on_the_lan_address_holds_its_port"),
    ("checks.py", "sd: a cue's missing file passes", "                if not (cue.parent / t).is_file():",
     "                if False:", S + "test_a_disc_whose_cue_names_a_missing_file_fails"),
    ("checks.py", "core: a missing one called the wrong core", '"not " + what if p.exists() else',
     '"not " + what if True else', S + "test_a_missing_core_says_missing"),
    ("padserver.py", "discs: the menu named for its folder", 'return "menu" if p.stem.lower() == "autoboot" else',
     "return", D + "test_ctl_speaks_the_pad_protocol"),
    ("checks.py", "stun: the answer ignored", "            if got and got[0] == txid:", "            if False:",
     S + "test_the_stun_probe_reads_the_helpers_answer"),
    ("checks.py", "setup: the line model off by default", 'DEFAULT_LINE = "14400,15"', 'DEFAULT_LINE = "off"',
     S + "test_a_good_kit_passes_and_writes_the_ini"),
    ("sbemu.py", "setup: a BIOS file kept as the folder", '        cfg["bios"] = str(Path(cfg["bios"]).parent)',
     "        pass", S + "test_a_good_kit_passes_and_writes_the_ini"),
    ("sbemu.py", "setup: paths from the ini's folder", "checks.abspath(v, os.getcwd())", "checks.abspath(v)",
     S + "test_relative_paths_are_from_the_cwd_not_the_ini"),
    ("checks.py", "setup: the ini's folder not made", "    Path(path).parent.mkdir(parents=True, exist_ok=True)\n",
     "", S + "test_relative_paths_are_from_the_cwd_not_the_ini"),
    ("sbemu.py", "setup: written despite problems", "    if bad and not a.force:", "    if False:",
     S + "test_a_bad_bios_hash_fails_and_writes_nothing"),
    ("sbemu.py", "run: BIOS folder not passed", 'SIM_BIOS=cfg["bios"], ', "",
     D + "test_the_console_gets_the_configs_bios_sd_line_and_discs"),
    ("sbemu.py", "run: line model dropped", "    if checks.line(cfg):\n        cmd +=", "    if False:\n        cmd +=",
     D + "test_the_console_gets_the_configs_bios_sd_line_and_discs"),
    ("sbemu.py", "run: a second run allowed",
     '        return 1\n    Path(cfg["data"]).mkdir', '        pass\n    Path(cfg["data"]).mkdir',
     D + "test_run_then_stop_round_trips_by_pid_file"),
    ("sbemu.py", "quit: a deaf dlink left running", "waiting\n        procs.end(p)", "waiting\n        pass",
     D + "test_quit_ends_a_console_that_ignores_quit"),
    ("sbemu.py", "stop: unanswering pids ended unasked", "    if left and not (answered or force):",
     "    if False:", D + "test_stop_ends_unanswering_pids_only_when_forced"),
    ("sbemu.py", "status: a stale pid file reads running",
     'alive(pids.get("sbemu")):\n        print("starting', 'alive(1):\n        print("starting',
     D + "test_a_stale_pid_file_reads_as_stopped"),
    ("procs.py", "kill: never kills", "def kill(pid, grace=5.0):\n", "def kill(pid, grace=5.0):\n    return\n",
     D + "test_stop_ends_unanswering_pids_only_when_forced"),
    ("procs.py", "alive: an exited child never reaped", "        if os.waitpid(int(pid), os.WNOHANG)[0]:",
     "        if False:", D + "test_run_then_stop_round_trips_by_pid_file"),
    ("padserver.py", "quit: not a command", 'if line and quit_ok and line[0] == "quit":', "if False:",
     D + "test_run_then_stop_round_trips_by_pid_file"),
    ("padserver.py", "tap: nothing held", "            pad.must(dict(frames=held, buttons=ids))",
     "            pad.must(dict(frames=held, buttons=[]))", D + "test_ctl_speaks_the_pad_protocol"),
    ("padserver.py", "hold: its length ignored", "int(w[2]) if len(w) > 2 else 30", "30",
     D + "test_ctl_speaks_the_pad_protocol"),
    ("padserver.py", "busy: no buttons", "buttons = [BTN[n] for bit, n in PAD_BITS if b & bit]", "buttons = []",
     D + "test_ctl_speaks_the_pad_protocol"),
    ("padserver.py", "ctl: no answer is a traceback", "        except OSError:\n            return BUSY",
     "        except ImportError:\n            return BUSY", D + "test_stop_during_a_long_hold_is_prompt"),
    ("padserver.py", "serve_ctl: quit waits behind a long command",
     "threading.Thread(target=answer, args=(c, pad, ds, stop, quit_ok, one), daemon=True).start()",
     "answer(c, pad, ds, stop, quit_ok, one)", D + "test_stop_during_a_long_hold_is_prompt"),
    ("padserver.py", "handle: the console's error answered ok", "        if box.get(\"error\"):\n            raise",
     "        if False:\n            raise", "test_sbemu.PadErrors"),
    ("dlink.py", "dlink: quit waits for a long hold", "                    if self.quitting.is_set():",
     "                    if False:", R + "test_quit_cuts_a_long_hold_short"),
    ("sbemu.py", "stop --force: the helper and worker left", 'KIDS = ("dlink", "helper", "worker")',
     'KIDS = ("dlink",)', D + "test_a_console_without_its_supervisor_is_seen_and_ended_by_force"),
    ("sbemu.py", "status: a console without its supervisor reads stopped",
     '    if left:\n        print("console left', '    if False:\n        print("console left',
     D + "test_a_console_without_its_supervisor_is_seen_and_ended_by_force"),
    ("sbemu.py", "supervise: dlink's helper and worker not recorded", "procs.write_pids(pf, **dict(base, **got))",
     "pass", D + "test_a_console_without_its_supervisor_is_seen_and_ended_by_force"),
    ("sbemu.py", "stop: old pids killed after a graceful quit", "    if answered and not pf.exists():",
     "    if False:", D + "test_a_graceful_stop_kills_no_pid_it_no_longer_owns"),
    ("sbemu.py", "run: a timed-out start left running", "        halt(cfg, force=True)\n        procs.end(q)",
     "        pass", D + "test_a_run_that_times_out_ends_what_it_started"),
    ("sbemu.py", "run: an old run's log shown", "        f.seek(start)", "        f.seek(0)",
     D + "test_a_run_that_times_out_ends_what_it_started"),
    ("sbemu.py", "quit: a second Ctrl-C escapes", "    except BaseException:", "    except Exception:",
     "test_sbemu.QuitDlink"),
    ("dlink.py", "dlink: its children's pids not written", 'procs.write_pids(self.out / "pids.json", **got)',
     "pass", R + "test_quit_ends_the_worker_and_dlink"),
    ("dlink.py", "dlink: quit ignored", '            elif req.get("quit"):', "            elif False:",
     R + "test_quit_ends_the_worker_and_dlink"),
    ("dlink.py", "dlink: SIM_BIOS ignored", 'os.environ.get("SIM_BIOS") or str(RIG / "local/bios")',
     'str(RIG / "local/bios")', R + "test_quit_ends_the_worker_and_dlink"),
]


def run(tmp, test):
    env = dict(os.environ, SBEMU_UNDER_TEST=tmp, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-m", "unittest"] + test.split(), cwd=HERE, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300).returncode


def copy():
    tmp = tempfile.mkdtemp(prefix="sbemu-mut-")
    for f in os.listdir(EMU):
        if f.endswith(".py"):
            shutil.copy(os.path.join(EMU, f), tmp)
    return tmp


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    caught = total = 0
    tmp = copy()
    try:
        if run(tmp, "test_sbemu test_dlink"):
            print("the unbroken copy fails its tests: nothing to prove")
            return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for name, what, old, new, test in MUTATIONS:
        if only and not any(o in what for o in only.split(",")):
            continue
        if test.startswith("test_dlink") and not os.environ.get("SBEMU_TEST_NLB"):
            print("SKIP   %s (no SBEMU_TEST_NLB)" % what)
            continue
        total += 1
        src = open(os.path.join(EMU, name)).read()
        if src.count(old) != 1:
            print("STALE  %s: pattern found %d times" % (what, src.count(old)))
            continue
        tmp = copy()
        try:
            with open(os.path.join(tmp, name), "w") as f:
                f.write(src.replace(old, new))
            rc = run(tmp, test)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        caught += rc != 0
        print("%s  %s" % ("caught" if rc else "MISSED", what))
    print("%d of %d mutations caught" % (caught, total))
    return 0 if caught == total else 1


if __name__ == "__main__":
    sys.exit(main())
