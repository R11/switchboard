#!/usr/bin/env python3
"""helper/lab/sbtest.sh, the tester kit's one command on a DreamPi, run with sh against a fake root (SBTEST_ROOT) and
stand-ins for systemctl, systemd-run, journalctl, curl, pgrep, ss, id, chown and the two pythons (SHIM_DIR keeps their
state: units/<unit> active|inactive, log, stoppost/<unit>). What must hold: nothing persistent outside the results
changes, units are only stopped and started (never enabled, disabled or edited), DreamPi and any installed helper come
back exactly as they were however the run ends (stop, the time limit, a crash, a reboot), and only the pinned files run.
python3 -m unittest -v test_sbtest"""

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.dirname(HERE)
SCRIPT = os.path.join(HELPER, "lab", "sbtest.sh")
MKMANIFEST = os.path.join(HELPER, "lab", "mkmanifest_testkit.py")
SH = shutil.which("sh")
FILES = ["helper/sbhelper.py", "helper/themes/aether.json", "helper/dreampi_answer.py", "helper/dreampi_lab.py",
         "helper/dreampi_testkit.py"]

SHIMS = {
    # like systemd: a stop runs the unit's ExecStopPost (a "+" prefix runs it privileged) and only then is the unit
    # inactive; --no-block returns at once and does that in the background. stuck_<unit>: the stop hangs until a kill;
    # stuck_forever_<unit>: even a kill does not end it.
    "systemctl": r'''#!/bin/sh
D="$SHIM_DIR"; echo "systemctl $*" >> "$D/log"
nb=""; [ "$1" = --no-block ] && { nb=1; shift; }
verb="$1"; shift
st() { cat "$D/units/$1" 2>/dev/null || echo inactive; }
set_st() {
    echo "$2" > "$D/units/$1"; echo "state $1 $2" >> "$D/log"
    if [ "$2" = inactive ]; then
        for b in "$D"/bindsto_*; do
            [ -f "$b" ] || continue
            [ "$(cat "$b")" = "$1" ] || continue
            u="${b##*/bindsto_}"
            case "$(st "$u")" in active)
                set_st "$u" deactivating
                [ -f "$D/stuck_$u" ] || [ -f "$D/stuck_forever_$u" ] || post "$u" ;;
            esac
        done
    fi
}
post() {
    if [ -f "$D/stoppost/$1" ]; then p=$(cat "$D/stoppost/$1"); rm -f "$D/stoppost/$1"; sh -c "${p#+}"; fi
    set_st "$1" inactive
}
case "$verb" in
--version) echo "systemd 241 (241)" ;;
is-active) [ "$1" = --quiet ] && shift; [ "$(st "$1")" = active ] ;;
is-enabled) [ "$1" = --quiet ] && shift; [ -f "$D/enabled_$1" ] ;;
show) case "$2" in
      ActiveState) st "$4" ;;
      MainPID) if [ "$(st "$4")" = active ]; then echo 4242; else echo 0; fi ;;
      Environment) cat "$D/env_$4" 2>/dev/null; echo ;;
      ExecStart) cat "$D/execstart_$4" 2>/dev/null; echo ;;
      *) echo ;;
      esac ;;
stop) u="$1"; [ -f "$D/fail_stop_$u" ] && exit 1
      case "$(st "$u")" in active|deactivating) ;; *) exit 0 ;; esac
      set_st "$u" deactivating
      if [ -f "$D/stuck_$u" ] || [ -f "$D/stuck_forever_$u" ]; then [ -n "$nb" ] && exit 0; exit 124; fi
      if [ -n "$nb" ]; then (post "$u") >/dev/null 2>&1 & else post "$u"; fi ;;
kill) u="$3"; [ -f "$D/stuck_forever_$u" ] && exit 0
      rm -f "$D/stuck_$u"; [ "$(st "$u")" = deactivating ] && post "$u"; exit 0 ;;
start) u="$1"; [ -f "$D/fail_start_$u" ] && exit 1; set_st "$u" active ;;
status|reset-failed) : ;;
*) : ;;
esac
''',
    "systemd-run": r'''#!/bin/sh
D="$SHIM_DIR"; echo "systemd-run $*" >> "$D/log"
unit=""; post=""; binds=""
while [ $# -gt 0 ]; do
    case "$1" in
    --unit=*) unit="${1#--unit=}" ;;
    -p) shift; case "$1" in ExecStopPost=*) post="${1#ExecStopPost=}" ;; BindsTo=*) binds="${1#BindsTo=}" ;; esac ;;
    --setenv=*|--collect|--quiet|--timer-property=*) ;;
    --on-active=*) timer=1 ;;
    *) break ;;
    esac
    shift
done
[ -f "$D/fail_run_$unit" ] && exit 1
case "$post" in +*|!*) echo "Sorry, but +, ! and !! are currently not supported for transient services." >&2; exit 1 ;; esac
[ -n "${binds:-}" ] && printf '%s' "${binds%.service}" > "$D/bindsto_$unit"
echo "$*" > "$D/cmd_$unit"
[ -n "$post" ] && printf '%s' "$post" > "$D/stoppost/$unit"
if [ -n "${timer:-}" ]; then echo active > "$D/units/$unit.timer"; else echo active > "$D/units/$unit"; fi
''',
    "journalctl": r'''#!/bin/sh
echo "journalctl $*" >> "$SHIM_DIR/log"
cat "$SHIM_DIR/journal" 2>/dev/null
''',
    "curl": r'''#!/bin/sh
D="$SHIM_DIR"; echo "curl $*" >> "$D/log"
out=""; url=""
while [ $# -gt 0 ]; do case "$1" in -o) shift; out="$1" ;; -*) ;; *) url="$1" ;; esac; shift; done
src="$D/web/${url#https://}"
[ -f "$src" ] || exit 22
cp "$src" "$out"
''',
    "pgrep": '#!/bin/sh\n[ -f "$SHIM_DIR/pppd" ]\n',
    "ss": '#!/bin/sh\ncat "$SHIM_DIR/ss" 2>/dev/null\nexit 0\n',
    "id": '#!/bin/sh\nif [ "$1" = -u ] && [ -n "$2" ]; then echo 1000; else echo 0; fi\n',
    "chown": '#!/bin/sh\necho "chown $*" >> "$SHIM_DIR/log"\n',
    "sudo": '#!/bin/sh\necho "sudo $*" >> "$SHIM_DIR/log"\nexit 99\n',
    "python": r'''#!/bin/sh
echo "python $*" >> "$SHIM_DIR/log"
case "$*" in *--check*) rc=$(cat "$SHIM_DIR/check_rc" 2>/dev/null || echo 0)
    [ "$rc" = 0 ] || echo "sbtest: netlink.Netlink has no read_config; DreamPi is unchanged" >&2; exit "$rc" ;; esac
''',
    "python3": '#!/bin/sh\necho "python3 $*" >> "$SHIM_DIR/log"\n[ "$1" = --version ] && echo "Python 3.7.3"\nexit 0\n',
    "python2.7": '#!/bin/sh\necho "python2.7 $*" >> "$SHIM_DIR/log"\nexit 0\n',
}
STOCK_EXECSTART = ("{ path=%s ; argv[]=%s --no-daemon ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; "
                   "pid=0 ; code=(null) ; status=0/0 }")
PERSISTENT = ["home/pi/dreampi", "boot", "etc", "usr/local"]


def posix(p):
    return p.replace("\\", "/")


def tree(root, subs):
    """path -> sha256 for every file under root/sub, for each sub."""
    out = {}
    for sub in subs:
        for d, _, files in os.walk(os.path.join(root, sub)):
            for f in files:
                p = os.path.join(d, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return out


@unittest.skipUnless(SH, "needs a POSIX sh")
class Kit(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.root, self.shim = os.path.join(self.t, "root"), os.path.join(self.t, "shim")
        for d in ("bin", "units", "stoppost", "web"):
            os.makedirs(os.path.join(self.shim, d))
        for name, body in SHIMS.items():
            p = os.path.join(self.shim, "bin", name)
            with open(p, "w", newline="\n") as f:
                f.write(body)
            os.chmod(p, 0o755)
        for p, body in (("home/pi/dreampi/dreampi.py", "#!/usr/bin/env python\n# DreamPi\n"),
                        ("home/pi/dreampi/netlink.py", "# netlink\n"),
                        ("home/pi/dreampi/netlink_config.ini", "[server:199410]\nhost = x\n"),
                        ("boot/cmdline.txt", "console=tty1\n"), ("etc/systemd/system/dreampi.service", "[Service]\n"),
                        ("usr/local/bin/dreampi", "#!/bin/sh\n")):
            self.write(os.path.join(self.root, p), body)
        self.bundle = os.path.join(self.t, "bundle")
        for p in FILES:
            self.write(os.path.join(self.bundle, p), "# %s\n" % p)
        self.script = os.path.join(self.t, "sbtest.sh")
        shutil.copy(SCRIPT, self.script)
        self.manifest("--dir", self.bundle, "--commit", "abc1234")
        self.set_unit("dreampi.service", "active")
        self.flag("enabled_dreampi.service")
        self.flag("execstart_dreampi.service", STOCK_EXECSTART % ("/home/pi/dreampi/dreampi.py",
                                                                    "/home/pi/dreampi/dreampi.py"))
        self.write(os.path.join(self.shim, "journal"), "sbhelper INFO version 9 listening on 127.0.0.1:20011\n")
        self.before = tree(self.root, PERSISTENT)

    # -- helpers --
    def write(self, p, body):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", newline="\n") as f:
            f.write(body)

    def manifest(self, *args):
        r = subprocess.run([sys.executable, MKMANIFEST, self.script] + list(args), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def set_unit(self, unit, state):
        self.write(os.path.join(self.shim, "units", unit), state + "\n")

    def unit(self, unit):
        try:
            with open(os.path.join(self.shim, "units", unit)) as f:
                return f.read().strip()
        except OSError:
            return "inactive"

    def flag(self, name, body=""):
        self.write(os.path.join(self.shim, name), body)

    def log(self):
        try:
            with open(os.path.join(self.shim, "log")) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def run_kit(self, *args, **env):
        e = dict(os.environ, SBTEST_ROOT=posix(self.root), SBTEST_BUNDLE=posix(self.bundle), SHIM_DIR=posix(self.shim),
                 SBTEST_WAIT="2", SBTEST_STOP_S="5")
        e["PATH"] = os.path.join(self.shim, "bin") + os.pathsep + e["PATH"]
        e.update(env)
        e = dict((k, v) for k, v in e.items() if v is not None)
        return subprocess.run([SH, posix(self.script)] + list(args), env=e, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=120)

    def timeout(self, unit):
        """What systemd does at RuntimeMaxSec: the unit stops and its ExecStopPost runs."""
        r = subprocess.run([SH, "-c", "systemctl stop %s" % unit],
                           env=dict(os.environ, SHIM_DIR=posix(self.shim),
                                    PATH=os.path.join(self.shim, "bin") + os.pathsep + os.environ["PATH"]),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def results(self):
        d = os.path.join(self.root, "home", "pi", "sbtest-results")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def assertRestored(self, dreampi="active", by_client=True):
        """by_client: a stop/forget ran (it clears /run/sbtest once no kit unit is busy); after a unit ended on its
        own the folder stays (in memory) with the restore recorded, and the next stop/start/reboot clears it."""
        self.assertEqual(self.unit("dreampi.service"), dreampi)
        self.assertEqual(self.unit("sbtest-helper"), "inactive")
        self.assertEqual(self.unit("sbtest-dreampi"), "inactive")
        run = os.path.join(self.root, "run", "sbtest")
        self.assertFalse(os.path.exists(os.path.join(run, "state.env")))
        if by_client:
            self.assertFalse(os.path.exists(run))
        self.assertEqual(tree(self.root, PERSISTENT), self.before)

    def where(self, needle, after=0):
        """Index of the first log line containing needle (from after), or -1."""
        for i, line in enumerate(self.log()[after:], after):
            if needle in line:
                return i
        return -1

    def assertStarted(self, r):
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.unit("sbtest-helper"), "active")
        self.assertEqual(self.unit("sbtest-dreampi"), "active")
        self.assertEqual(self.unit("dreampi.service"), "inactive")

    # -- start and stop --
    def test_start_runs_the_helper_and_dreampi_as_temporary_units(self):
        r = self.run_kit("start", "2")
        self.assertStarted(r)
        self.assertIn("running until", r.stdout)
        with open(os.path.join(self.shim, "cmd_sbtest-helper")) as f:
            helper = f.read()
        self.assertIn("sbhelper.py --host 127.0.0.1 --port 20011 --room 98 --udp-port 20011 --debug-remote --keep-line 60", helper)
        self.assertNotIn("--lab", helper)
        with open(os.path.join(self.shim, "cmd_sbtest-dreampi")) as f:
            self.assertIn("dreampi_testkit.py --no-daemon", f.read())
        runs = [line for line in self.log() if line.startswith("systemd-run")]
        self.assertEqual(len(runs), 3)
        kit = [line for line in runs if "--on-active" not in line]
        self.assertEqual(len(kit), 2)
        for line in kit:
            self.assertIn("RuntimeMaxSec=%d" % (7200 + 1800 + 120), line)     # the backstop after a game's grace
            self.assertIn("TimeoutStopSec=", line)
        runs = kit
        self.assertIn("-p User=pi", runs[0])
        self.assertIn("--setenv=SB_TESTKIT_PORT=20011", runs[1])
        self.assertIn("/run/sbtest/code/", runs[1])

    def test_start_then_stop_leaves_everything_as_it_was(self):
        self.assertStarted(self.run_kit("start"))
        r = self.run_kit("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRestored()
        self.assertEqual(len(self.results()), 1)

    def test_units_are_never_enabled_disabled_masked_or_edited(self):
        self.run_kit("start")
        self.run_kit("status")
        self.run_kit("stop")
        bad = ("enable", "disable", "mask", "unmask", "edit", "daemon-reload", "set-property", "revert", "link")
        for line in self.log():
            if line.startswith("systemctl"):
                self.assertFalse(set(line.split()[1:3]) & set(bad), line)

    def test_dreampi_comes_back_only_if_it_was_running(self):
        self.set_unit("dreampi.service", "inactive")
        self.assertEqual(self.run_kit("start").returncode, 0)
        self.assertEqual(self.run_kit("stop").returncode, 0)
        self.assertRestored(dreampi="inactive")
        self.assertNotIn("systemctl --no-block start dreampi.service", self.log())

    def test_an_installed_helper_is_paused_and_comes_back(self):
        self.set_unit("sbhelper.service", "active")
        self.assertStarted(self.run_kit("start"))
        self.assertEqual(self.unit("sbhelper.service"), "inactive")
        self.assertEqual(self.unit("aether-sbhelper.service"), "inactive")
        self.run_kit("stop")
        self.assertEqual(self.unit("sbhelper.service"), "active")
        self.assertEqual(self.unit("aether-sbhelper.service"), "inactive")      # never touched: it was not running
        self.assertFalse([line for line in self.log() if "aether-sbhelper" in line and "start" in line])

    # -- however it ends --
    def test_the_time_limit_restores_everything(self):
        self.set_unit("aether-sbhelper.service", "active")
        self.assertStarted(self.run_kit("start", "1"))
        self.timeout("sbtest-dreampi")
        self.assertRestored(by_client=False)
        self.assertEqual(self.unit("aether-sbhelper.service"), "active")
        self.assertEqual(len(self.results()), 1)

    def test_the_helper_ending_on_its_own_still_restores_as_root(self):
        # systemd 241 refuses "+" on a transient ExecStopPost, so the unprivileged helper unit carries none: the root
        # DreamPi unit is bound to it (BindsTo=), and its ExecStopPost runs the restore
        self.assertStarted(self.run_kit("start"))
        runs = self.kit_runs()
        self.assertNotIn("ExecStopPost", runs[0])
        self.assertIn("-p BindsTo=sbtest-helper.service", runs[1])
        self.timeout("sbtest-helper")
        self.assertRestored(by_client=False)

    def test_one_unit_ending_stops_the_other_and_restores_once(self):
        self.assertStarted(self.run_kit("start"))
        self.timeout("sbtest-helper")
        self.assertRestored(by_client=False)
        starts = [line for line in self.log() if line.endswith("start dreampi.service")]
        self.assertEqual(len(starts), 1, starts)
        # DreamPi starts only after the helper is gone and the kit's DreamPi has stopped (its ExecStopPost runs the
        # restore once its main process has ended: the modem is free)
        start = self.where("start dreampi.service")
        self.assertLess(self.where("state sbtest-helper inactive"), start)
        self.assertLess(self.where("state sbtest-dreampi deactivating"), start)

    def test_stop_after_the_time_limit_is_a_no_op(self):
        self.assertStarted(self.run_kit("start"))
        self.timeout("sbtest-helper")
        r = self.run_kit("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRestored()
        self.assertEqual(self.run_kit("stop").returncode, 0)

    def test_a_reboot_leaves_nothing_but_the_results(self):
        self.set_unit("sbhelper.service", "active")
        self.assertStarted(self.run_kit("start"))
        # a reboot: /run is gone, transient units are gone, enabled units start again
        shutil.rmtree(os.path.join(self.root, "run"))
        for u in ("sbtest-helper", "sbtest-dreampi"):
            for d in ("units", "stoppost"):
                if os.path.exists(os.path.join(self.shim, d, u)):
                    os.remove(os.path.join(self.shim, d, u))
        self.set_unit("dreampi.service", "active")
        self.set_unit("sbhelper.service", "active")
        self.assertEqual(tree(self.root, PERSISTENT), self.before)
        s = self.run_kit("status")
        self.assertEqual(s.returncode, 3)
        self.assertIn("not running", s.stdout)
        self.assertIn("results", s.stdout)
        r = self.run_kit("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.results()), 1)
        # only the helper's identity stays (by design, P1); no run folder is left unpacked
        self.assertEqual(os.listdir(os.path.join(self.root, "var", "tmp", "sbtest")), [".identity"])

    def test_a_restore_that_cannot_start_dreampi_says_how(self):
        self.assertStarted(self.run_kit("start"))
        self.flag("fail_start_dreampi.service")
        r = self.run_kit("stop")
        self.assertEqual(r.returncode, 1)
        self.assertIn("sudo systemctl start dreampi.service", r.stdout + r.stderr)

    # -- refusals: nothing changes --
    def assertNothingChanged(self):
        self.assertEqual(self.unit("dreampi.service"), "active")
        self.assertFalse([line for line in self.log() if line.startswith(("systemd-run", "systemctl stop",
                                                                          "systemctl --no-block stop"))])
        self.assertFalse(os.path.exists(os.path.join(self.root, "run", "sbtest")))
        self.assertEqual(tree(self.root, PERSISTENT), self.before)

    def test_a_file_that_does_not_match_the_manifest_is_refused(self):
        self.write(os.path.join(self.bundle, "helper/sbhelper.py"), "# changed\n")
        r = self.run_kit("start")
        self.assertEqual(r.returncode, 4)
        self.assertIn("sbhelper.py", r.stderr)
        self.assertNothingChanged()

    def test_files_are_downloaded_at_their_pinned_commit(self):
        for p in FILES:
            self.write(os.path.join(self.shim, "web", "raw.githubusercontent.com/R11/switchboard/abc1234", p),
                       "# %s\n" % p)
        self.assertStarted(self.run_kit("start", SBTEST_BUNDLE=None))
        curls = [line for line in self.log() if line.startswith("curl")]
        self.assertEqual(len(curls), len(FILES))
        self.assertTrue(all("https://raw.githubusercontent.com/R11/switchboard/abc1234/helper/" in c for c in curls))

    def test_an_unpinned_script_refuses_to_download(self):
        shutil.copy(SCRIPT, self.script)
        r = self.run_kit("start", SBTEST_BUNDLE=None)
        self.assertEqual(r.returncode, 4)
        self.assertIn("not pinned", r.stderr)
        self.assertNothingChanged()

    def test_a_netlink_the_kit_cannot_patch_is_refused(self):
        self.flag("check_rc", "3")
        r = self.run_kit("start")
        self.assertEqual(r.returncode, 3)
        self.assertIn("read_config", r.stderr)
        self.assertNothingChanged()

    def test_a_second_start_is_refused(self):
        self.assertStarted(self.run_kit("start"))
        r = self.run_kit("start")
        self.assertEqual(r.returncode, 5)
        self.set_unit("sbtest-helper", "inactive")
        self.set_unit("sbtest-dreampi", "inactive")
        self.set_unit("sb-lab-dreampi", "active")
        self.assertEqual(self.run_kit("start").returncode, 5)

    def test_a_call_in_progress_is_never_cut(self):
        self.flag("pppd")
        r = self.run_kit("start")
        self.assertEqual(r.returncode, 6)
        self.assertNothingChanged()

    def test_hours_out_of_range_are_refused(self):
        for h in ("0", "-1", "13", "abc", "0.2"):
            with self.subTest(hours=h):
                self.assertEqual(self.run_kit("start", h).returncode, 2)
        self.assertNothingChanged()
        self.assertEqual(self.run_kit("bogus").returncode, 2)

    def test_a_helper_that_never_listens_is_stopped_and_restored(self):
        self.flag("journal", "sbhelper ERROR cannot listen on 127.0.0.1:20011\n")
        r = self.run_kit("start")
        self.assertEqual(r.returncode, 1)
        self.assertRestored()

    def test_a_unit_that_does_not_start_restores_dreampi(self):
        self.flag("fail_run_sbtest-dreampi")
        r = self.run_kit("start")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.unit("dreampi.service"), "active")
        self.assertEqual(self.unit("sbtest-helper"), "inactive")
        self.assertFalse(os.path.exists(os.path.join(self.root, "run", "sbtest")))   # nothing left behind

    def test_a_helper_unit_that_does_not_start_leaves_nothing_behind(self):
        self.flag("fail_run_sbtest-helper")
        r = self.run_kit("start")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.unit("dreampi.service"), "active")
        self.assertFalse(os.path.exists(os.path.join(self.root, "run", "sbtest")))

    # -- DreamPi as its unit starts it --
    def test_dreampi_py_and_its_python_come_from_the_units_execstart(self):
        self.write(os.path.join(self.root, "opt/dp/dreampi.py"), "#!/usr/bin/env python2.7\n# DreamPi\n")
        self.flag("execstart_dreampi.service", STOCK_EXECSTART % ("/opt/dp/dreampi.py", "/opt/dp/dreampi.py"))
        self.assertStarted(self.run_kit("start"))
        dp = posix(os.path.join(self.root, "opt", "dp"))
        with open(os.path.join(self.shim, "cmd_sbtest-dreampi")) as f:
            self.assertIn("/usr/bin/env python2.7 ", f.read())
        runs = [line for line in self.log() if line.startswith("systemd-run")]
        self.assertIn("--setenv=SB_DREAMPI=%s/dreampi.py" % dp, runs[1])
        # never SBHELPER_NETLINK: the helper would import DreamPi's netlink.py under python3, whose top level runs
        # pip install pystun3 when stun is missing (netlink.py:45-49); the helper calls the matchmaker URL itself
        self.assertNotIn("SBHELPER_NETLINK", runs[0])
        self.assertTrue([line for line in self.log() if line.startswith("python2.7") and "--check" in line])

    def test_the_stock_dreampi_link_is_followed_to_dreampi_py(self):
        link = os.path.join(self.root, "usr", "local", "bin", "dreampi2")
        try:
            os.symlink(os.path.join(self.root, "home", "pi", "dreampi", "dreampi.py"), link)
        except (OSError, NotImplementedError):
            self.skipTest("no symlinks here")
        self.before = tree(self.root, PERSISTENT)
        self.flag("execstart_dreampi.service", STOCK_EXECSTART % ("/usr/local/bin/dreampi2", "/usr/local/bin/dreampi2"))
        r = self.run_kit("start")
        self.assertStarted(r)
        self.assertNotIn("using", r.stderr)          # found through the link, not by the fallback to DreamPi's folder
        runs = [line for line in self.log() if line.startswith("systemd-run")]
        self.assertIn("--setenv=SB_DREAMPI=%s" % posix(os.path.join(self.root, "home/pi/dreampi/dreampi.py")), runs[1])

    def test_execstarts_program_is_used_when_it_is_python_whatever_its_name(self):
        # the stock /usr/local/bin/dreampi, as a copy rather than a link (runs where links need privileges)
        self.write(os.path.join(self.root, "opt/dp2/dreampi-run"), "#!/usr/bin/env python2.7\n# DreamPi\n")
        self.flag("execstart_dreampi.service", STOCK_EXECSTART % ("/opt/dp2/dreampi-run", "/opt/dp2/dreampi-run"))
        r = self.run_kit("start")
        self.assertStarted(r)
        self.assertNotIn("using", r.stderr)
        runs = [line for line in self.log() if line.startswith("systemd-run")]
        self.assertIn("--setenv=SB_DREAMPI=%s" % posix(os.path.join(self.root, "opt/dp2/dreampi-run")), runs[1])

    def test_an_execstart_that_does_not_name_dreampi_py_falls_back_to_its_folder(self):
        self.flag("execstart_dreampi.service", STOCK_EXECSTART % ("/usr/local/bin/dreampi", "/usr/local/bin/dreampi"))
        r = self.run_kit("start")
        self.assertStarted(r)
        self.assertIn("using", r.stderr)
        runs = [line for line in self.log() if line.startswith("systemd-run")]
        self.assertIn("--setenv=SB_DREAMPI=%s" % posix(os.path.join(self.root, "home/pi/dreampi/dreampi.py")), runs[1])

    # -- decided from the units, not from a file --
    def test_status_and_stop_follow_the_units_even_without_the_state_file(self):
        self.assertStarted(self.run_kit("start"))
        os.remove(os.path.join(self.root, "run", "sbtest", "state.env"))
        self.assertEqual(self.run_kit("status").returncode, 0)
        r = self.run_kit("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.unit("sbtest-helper"), "inactive")
        self.assertEqual(self.unit("sbtest-dreampi"), "inactive")
        self.assertEqual(self.unit("dreampi.service"), "active")      # unknown state: an enabled DreamPi comes back

    def test_dreampi_is_back_before_the_results_are_packed(self):
        self.assertStarted(self.run_kit("start"))
        self.run_kit("stop")
        start = self.where("start dreampi.service")
        self.assertGreater(start, 0)
        self.assertGreater(self.where("short-iso", start), start)

    def test_dreampi_never_starts_while_the_kits_dreampi_still_holds_the_modem(self):
        self.assertStarted(self.run_kit("start", SBTEST_STOP_S="1"))
        self.flag("stuck_forever_sbtest-dreampi")
        self.timeout("sbtest-helper")                    # its restore waits, kills, gives up on the sibling
        self.assertEqual(self.unit("sbtest-dreampi"), "deactivating")
        self.assertEqual(self.unit("dreampi.service"), "inactive")
        self.assertTrue(os.path.isdir(os.path.join(self.root, "run", "sbtest", "code")))   # never removed under it
        os.remove(os.path.join(self.shim, "stuck_forever_sbtest-dreampi"))
        r = self.run_kit("stop", SBTEST_STOP_S="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRestored()

    def test_a_unit_stop_has_time_for_the_whole_restore(self):
        self.assertStarted(self.run_kit("start", SBTEST_STOP_S="5"))
        for line in self.kit_runs():                     # the two kit units (the deadline timer has no stop phase)
            t = int(line.split("TimeoutStopSec=")[1].split()[0])
            self.assertGreaterEqual(t, 2 * 5 + 10 + 40)   # the sibling's kill + wait, then the bounded packing

    # -- the room, and a bundle beside the script --
    def test_the_room_is_a_start_option(self):
        self.assertStarted(self.run_kit("start", "2", "97"))
        with open(os.path.join(self.shim, "cmd_sbtest-helper")) as f:
            self.assertIn("--port 20011 --room 97 --udp-port 20011 --debug-remote --keep-line 60", f.read())
        self.assertIn("room 97", self.run_kit("status").stdout)

    def test_a_room_that_is_not_two_digits_is_refused(self):
        for room in ("9", "123", "ab", "-2"):
            with self.subTest(room=room):
                self.assertEqual(self.run_kit("start", "2", room).returncode, 2)
        self.assertNothingChanged()

    def test_a_bundle_beside_the_script_is_used_without_downloading(self):
        shutil.copytree(self.bundle, os.path.join(self.t, "sbtest-bundle"))
        self.assertStarted(self.run_kit("start", SBTEST_BUNDLE=None))
        self.assertFalse([line for line in self.log() if line.startswith("curl")])

    # -- sync mode, lag probe, identity, games and the deadline (RUNBOOK2 P1) --
    def kit_runs(self):
        return [line for line in self.log() if line.startswith("systemd-run") and "--on-active" not in line]

    def status_file(self, state):
        self.write(os.path.join(self.root, "var", "tmp", "sbtest", ".identity", "sbhelper_status.json"),
                   '{"state": "%s", "version": 9, "pid": 4242, "t": 0}' % state)

    def deadline(self, **env):
        """What the deadline timer runs: sbtest.sh _deadline, from the copy in /run/sbtest/code."""
        e = dict(os.environ, SHIM_DIR=posix(self.shim), SBTEST_POLL_S="1")
        e["PATH"] = os.path.join(self.shim, "bin") + os.pathsep + e["PATH"]
        e.update(env)
        return subprocess.run([SH, posix(os.path.join(self.root, "run", "sbtest", "code", "sbtest.sh")), "_deadline"],
                              env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                              timeout=120)

    def test_sync_and_probe_reach_the_helper(self):
        self.assertStarted(self.run_kit("start", SBTEST_SYNC="edge", SBTEST_PROBE="wh"))
        helper = self.kit_runs()[0]
        self.assertIn("--setenv=SBHELPER_SYNC=edge", helper)
        self.assertIn("--setenv=SBHELPER_LAG_PROBE=wh", helper)
        self.assertIn("sync edge, probe wh", self.run_kit("status").stdout)

    def test_the_defaults_are_host_sync_and_no_probe(self):
        self.assertStarted(self.run_kit("start"))
        helper = self.kit_runs()[0]
        self.assertIn("--setenv=SBHELPER_SYNC=host", helper)
        self.assertNotIn("SBHELPER_LAG_PROBE", helper)

    def test_the_link_port_is_an_option(self):
        self.assertStarted(self.run_kit("start", SBTEST_UDP_PORT="20012"))
        self.assertIn("--udp-port 20012", self.kit_runs()[0])
        self.assertIn("link port 20012", self.run_kit("status").stdout)

    def test_the_link_port_defaults_to_20011(self):
        self.assertStarted(self.run_kit("start"))
        self.assertIn("--udp-port 20011", self.kit_runs()[0])

    def test_a_link_port_out_of_range_is_refused(self):
        for port in ("80", "1023", "65536", "abc", ""):
            with self.subTest(port=port):
                self.assertEqual(self.run_kit("start", SBTEST_UDP_PORT=port).returncode, 2)
        self.assertNothingChanged()

    def test_an_unknown_sync_or_probe_is_refused(self):
        self.assertEqual(self.run_kit("start", SBTEST_SYNC="fast").returncode, 2)
        self.assertEqual(self.run_kit("start", SBTEST_PROBE="dh").returncode, 2)
        self.assertNothingChanged()

    def test_the_players_name_persists_across_runs(self):
        name = os.path.join(self.root, "var", "tmp", "sbtest", ".identity", "netlink_player.txt")
        self.assertStarted(self.run_kit("start"))
        self.assertIn("--setenv=SBHELPER_PLAYER_FILE=%s" % posix(name), self.kit_runs()[0])
        self.write(name, "FARKUS2\n")                          # what the helper's SET_NAME stores
        self.assertEqual(self.run_kit("stop").returncode, 0)
        self.assertStarted(self.run_kit("start"))
        with open(name) as f:
            self.assertEqual(f.read(), "FARKUS2\n")
        second = [line for line in self.kit_runs() if "--unit=sbtest-helper" in line][-1]
        self.assertIn("--setenv=SBHELPER_PLAYER_FILE=%s" % posix(name), second)

    def test_the_helper_keeps_its_identity_across_runs(self):
        ident = os.path.join(self.root, "var", "tmp", "sbtest", ".identity", "sbhelper_state.json")
        self.assertStarted(self.run_kit("start"))
        self.assertIn("--setenv=SBHELPER_STATE_FILE=%s" % posix(ident), self.kit_runs()[0])
        self.write(ident, '{"id": "d526a396ce0a2494"}')
        self.assertEqual(self.run_kit("stop").returncode, 0)
        self.assertStarted(self.run_kit("start"))
        with open(ident) as f:
            self.assertIn("d526a396ce0a2494", f.read())
        self.assertEqual(self.run_kit("forget").returncode, 0)
        self.assertFalse(os.path.exists(ident))

    def test_stop_refuses_while_a_game_is_up_unless_forced(self):
        self.assertStarted(self.run_kit("start"))
        self.status_file("in game")
        r = self.run_kit("stop")
        self.assertEqual(r.returncode, 7)
        self.assertIn("--force", r.stderr)
        self.assertEqual(self.unit("sbtest-helper"), "active")
        r = self.run_kit("stop", "--force")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRestored()

    def test_start_arms_a_deadline_timer_that_stop_disarms(self):
        self.assertStarted(self.run_kit("start", "2"))
        timer = [line for line in self.log() if "--on-active" in line]
        self.assertEqual(len(timer), 1)
        self.assertIn("--unit=sbtest-deadline", timer[0])
        self.assertIn("--on-active=7200", timer[0])
        self.assertIn("_deadline", timer[0])
        self.assertEqual(self.run_kit("stop").returncode, 0)
        self.assertEqual(self.unit("sbtest-deadline.timer"), "inactive")

    def test_the_deadline_stops_at_once_when_no_game_is_up(self):
        self.assertStarted(self.run_kit("start", SBTEST_GAME_GRACE="30"))
        self.status_file("idle")
        r = self.deadline()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRestored()
        self.assertNotIn("waiting", r.stdout)

    def test_the_deadline_waits_for_the_game_but_not_forever(self):
        self.assertStarted(self.run_kit("start", SBTEST_GAME_GRACE="3"))
        self.status_file("in game")
        t0 = time.time()
        r = self.deadline()
        self.assertGreaterEqual(time.time() - t0, 3)                 # it did wait, for the grace
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("waiting", r.stdout)
        self.assertRestored()

    def test_the_deadline_never_cuts_a_game_that_ends_within_the_grace(self):
        self.assertStarted(self.run_kit("start", SBTEST_GAME_GRACE="60"))
        self.status_file("in game")
        e = dict(os.environ, SHIM_DIR=posix(self.shim), SBTEST_POLL_S="1")
        e["PATH"] = os.path.join(self.shim, "bin") + os.pathsep + e["PATH"]
        d = subprocess.Popen([SH, posix(os.path.join(self.root, "run", "sbtest", "code", "sbtest.sh")), "_deadline"],
                             env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        try:
            self.assertIn("waiting", d.stdout.readline())
            time.sleep(4)                                             # the game is still up: nothing is stopped
            during = (self.unit("sbtest-helper"), self.unit("sbtest-dreampi"))
            self.status_file("idle")                                  # the game ends
            out = d.communicate(timeout=120)[0]
        finally:
            if d.poll() is None:
                d.kill()
        self.assertEqual(during, ("active", "active"))
        self.assertEqual(d.returncode, 0, out)
        self.assertRestored()

    def test_a_stale_game_status_from_an_earlier_run_is_never_this_runs(self):
        self.status_file("in game")                                   # left by a run that ended mid-game
        self.assertStarted(self.run_kit("start"))
        r = self.run_kit("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # -- status, results, forget --
    def test_status_says_running_or_not(self):
        s = self.run_kit("status")
        self.assertEqual(s.returncode, 3)
        self.assertStarted(self.run_kit("start"))
        s = self.run_kit("status")
        self.assertEqual(s.returncode, 0)
        self.assertIn("running until", s.stdout)
        self.assertIn("abc1234", s.stdout)

    def test_the_results_hold_the_journal(self):
        self.assertStarted(self.run_kit("start"))
        self.run_kit("stop")
        (name,) = self.results()
        with tarfile.open(os.path.join(self.root, "home", "pi", "sbtest-results", name)) as t:
            names = t.getnames()
            journal = [n for n in names if n.endswith("journal.txt")]
            self.assertTrue(journal, names)
            self.assertIn(b"listening", t.extractfile(journal[0]).read())

    def test_forget_also_removes_a_bundle_beside_the_script(self):
        shutil.copytree(self.bundle, os.path.join(self.t, "sbtest-bundle"))
        self.assertStarted(self.run_kit("start", SBTEST_BUNDLE=None))
        self.assertEqual(self.run_kit("forget", SBTEST_BUNDLE=None).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.t, "sbtest-bundle")))
        self.assertFalse(os.path.exists(self.script))

    def test_forget_removes_the_results_and_the_script(self):
        self.assertStarted(self.run_kit("start"))
        self.assertEqual(self.run_kit("forget").returncode, 0)
        self.assertRestored()
        self.assertEqual(self.results(), [])
        self.assertFalse(os.path.exists(self.script))

    # -- the manifest --
    def test_the_manifest_matches_what_the_generator_writes(self):
        self.manifest("--dir", self.bundle, "--commit", "abc1234", "--check")
        self.write(os.path.join(self.bundle, "helper/dreampi_lab.py"), "# other\n")
        r = subprocess.run([sys.executable, MKMANIFEST, self.script, "--dir", self.bundle, "--commit", "abc1234",
                            "--check"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
