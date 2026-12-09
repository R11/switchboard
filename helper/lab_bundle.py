#!/usr/bin/env python3
"""One command per DreamPi: everything the #20 session left on this machine in one archive, with a file list and
sha256s (data plan item 9). Read-only on everything it collects; it writes only the archive.

  python3 lab_bundle.py --session HEX|latest [--lab-dir DIR ...] [--out FILE.tar.gz]

--session is required: "latest" is the newest session that ended (it has summary.json). --lab-dir may be given more
than once (the live folder, then --lab-keep's, where END moves a session); the first that has the session is used.

What goes in (each missing piece is skipped with a note in MANIFEST.json, never a failure):
  session/    lab mode's logs: events, results, stamps (per hop), probes (H1, gzipped), check (R1), recovery (L8), ntp (R2),
              cpu (R3), seats (W), gate.json (R5), summary.json, and the packet capture (capture.pcap) or its note
  helper/     the helper's journal since the session began (or --helper-log), and its link test CSV
  netlink/    DreamPi's netlink log, copied read-only (--netlink-log; the usual places are tried)
  wrapper/    the answer wrapper's results file (SB_LAB_OUT) and its control file as left
  system/     the journal of dreampi, sbhelper and the lab unit; load and uptime; an NTP reading now
  MANIFEST.json and SHA256SUMS: every file's path, size and sha256
Python 3.7+.
"""

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NETLINK_LOGS = ("/home/pi/dreampi/netlink.log", "/var/log/dreampi.log", "/home/pi/dreampi/dreampi.log",
                "/var/log/syslog")
UNITS = ("sbhelper", "dreampi", "sb-lab-dreampi")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e).encode()


def default_lab_dirs():
    """Where lab mode writes by default (sbhelper-lab in the temp folder), then where END moves a session (lab/ here)."""
    return [os.path.join(tempfile.gettempdir(), "sbhelper-lab"), os.path.join(HERE, "lab")]


def sessions(lab_dirs):
    """Every session folder under lab_dirs: (path, ended), ended = it has summary.json."""
    out = []
    for lab_dir in lab_dirs:
        try:
            names = sorted(os.listdir(lab_dir))
        except OSError:
            continue
        for n in names:
            d = os.path.join(lab_dir, n)
            if n.startswith("S") and os.path.isdir(d):
                out.append((d, os.path.exists(os.path.join(d, "summary.json"))))
    return out


def find_session(lab_dirs, which):
    if isinstance(lab_dirs, str):
        lab_dirs = [lab_dirs]
    if which and which != "latest":
        for lab_dir in lab_dirs:
            d = os.path.join(lab_dir, "S" + which.upper().lstrip("S"))
            if os.path.isdir(d):
                return d
        return None
    done = [d for d, ended in sessions(lab_dirs) if ended]
    return max(done, key=os.path.getmtime) if done else None


def session_start(ses):
    """The session's first wall-clock time (epoch s), from its events, else the folder's time."""
    try:
        with open(os.path.join(ses, "events.jsonl")) as f:
            first = json.loads(f.readline())
        return first["w"] / 1e9
    except (OSError, ValueError, KeyError):
        return os.path.getmtime(ses)


class Bundle:
    def __init__(self, prefix):
        self.prefix = prefix
        self.files = []             # (archive path, bytes)
        self.notes = []

    def add_bytes(self, path, data):
        self.files.append((path, bytes(data)))

    def add_file(self, path, src, limit=None):
        try:
            with open(src, "rb") as f:
                if limit:
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(max(0, size - limit))
                    if size > limit:
                        self.notes.append("%s: the last %d bytes of %d" % (src, limit, size))
                data = f.read()
        except OSError as e:
            self.notes.append("%s: not read (%s)" % (src, e.strerror or e))
            return False
        self.add_bytes(path, data)
        return True

    def write(self, out):
        listing = [dict(path=p, bytes=len(d), sha256=_sha256(d)) for p, d in self.files]
        man = dict(created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), host=platform.node(),
                   files=listing, notes=self.notes)
        man_b = (json.dumps(man, indent=1) + "\n").encode()
        sums = "".join("%s  %s\n" % (f["sha256"], f["path"]) for f in listing).encode()
        tmp = out + ".tmp"
        with tarfile.open(tmp, "w:gz") as t:
            for p, d in self.files + [("MANIFEST.json", man_b), ("SHA256SUMS", sums)]:
                info = tarfile.TarInfo(self.prefix + "/" + p)        # a tar's names use "/" on any OS (N13)
                info.size, info.mtime, info.mode = len(d), int(time.time()), 0o644
                t.addfile(info, io.BytesIO(d))
        os.replace(tmp, out)
        return man


def trace_paths(ses):
    """The line trace files S5 used, from the seats log's start records."""
    out = []
    try:
        with open(os.path.join(ses, "seats.jsonl")) as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("ev") == "start":
                    for t in (rec.get("traces") or {}).values():
                        if t.get("path") and t["path"] not in out:
                            out.append(t["path"])
    except OSError:
        pass
    return out


def dreampi(b, a, since):
    """On a DreamPi (its folder there): the dreampi and sb-lab-dreampi journals for the session, each on its own
    (short-iso), and the md5 of its dreampi.py and netlink.py (step 4, #20: the slow connects need DreamPi's side
    of each call). Anywhere else: a note."""
    if not os.path.isdir(a.dreampi_dir):
        b.notes.append("not a DreamPi (no %s): no DreamPi journals or script md5s" % a.dreampi_dir)
        return
    md5 = {}
    for n in ("dreampi.py", "netlink.py"):
        p = os.path.join(a.dreampi_dir, n)
        try:
            with open(p, "rb") as f:
                md5[n] = hashlib.md5(f.read()).hexdigest()
        except OSError:
            md5[n] = None
    b.add_bytes("system/dreampi_md5.json", (json.dumps(md5, sort_keys=True) + "\n").encode())
    if a.no_journal or not shutil.which("journalctl"):
        return
    for u in ("dreampi", "sb-lab-dreampi"):
        rc, out = _run(["journalctl", "--no-pager", "-o", "short-iso", "--since", "@%d" % int(since - 60), "-u", u],
                       timeout=60)
        b.add_bytes("system/journal-%s.txt" % u, out)
        if rc:
            b.notes.append("journalctl -u %s exited %s" % (u, rc))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--lab-dir", action="append", help="a folder of sessions (repeatable; default: lab mode's)")
    ap.add_argument("--session", help="the session id in hex, or latest (the newest that ended)")
    ap.add_argument("--out", help="the archive (default: lab-<host>-S<session>-<utc>.tar.gz in the lab folder)")
    ap.add_argument("--helper-log", help="the helper's log file, if it does not log to the journal")
    ap.add_argument("--linktest-csv", default=os.path.join(HERE, "sbhelper_linktest.csv"))
    ap.add_argument("--netlink-log", help="DreamPi's netlink log (default: the usual places)")
    ap.add_argument("--wrapper-out", default=os.environ.get("SB_LAB_OUT", "/run/sb-lab/out.jsonl"))
    ap.add_argument("--wrapper-ctl", default=os.environ.get("SB_LAB_CTL", "/run/sb-lab/ctl.json"))
    ap.add_argument("--no-journal", action="store_true", help="skip journalctl (tests, or no systemd)")
    ap.add_argument("--dreampi-dir", default="/home/pi/dreampi", help="DreamPi's folder (its dreampi.py, netlink.py)")
    ap.add_argument("--no-system", action="store_true", help="skip load, uptime and the NTP reading now")
    a = ap.parse_args(argv)
    env = os.environ.get("SBHELPER_LAB_DIR")
    dirs = a.lab_dir or ([env] if env else default_lab_dirs())

    ses = find_session(dirs, a.session) if a.session else None
    if ses is None:
        found = ", ".join("%s (%s)" % (d, "ended" if e else "no summary.json") for d, e in sessions(dirs)) or "none"
        sys.stderr.write("lab_bundle: %s under %s; sessions: %s\n" % (
            "name one with --session HEX (or latest)" if not a.session else "no session %s" % a.session,
            ", ".join(dirs), found))
        return 2
    name = os.path.basename(ses)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    b = Bundle("lab-%s-%s-%s" % (platform.node() or "host", name, stamp))
    since = session_start(ses)

    for root, _, files in os.walk(ses):
        for n in sorted(files):
            src = os.path.join(root, n)
            b.add_file(os.path.join("session", os.path.relpath(src, ses)).replace(os.sep, "/"), src)
    for path in trace_paths(ses):           # S5's line traces: its virtual seats replay from the bundle alone
        if os.path.exists(path):
            b.add_file("traces/" + os.path.basename(path), path)
        else:
            b.notes.append("S5 trace %s: gone" % path)
    if not os.path.exists(os.path.join(ses, "capture.pcap")):
        b.notes.append("capture: no capture.pcap (tcpdump absent or --lab-capture off)%s" % (
            "; see session/capture.note" if os.path.exists(os.path.join(ses, "capture.note")) else ""))

    if a.helper_log:
        b.add_file("helper/sbhelper.log", a.helper_log, limit=64 << 20)
    if os.path.exists(a.linktest_csv):
        b.add_file("helper/sbhelper_linktest.csv", a.linktest_csv)
    else:
        b.notes.append("helper: no link test CSV at %s" % a.linktest_csv)

    nl = [a.netlink_log] if a.netlink_log else [p for p in NETLINK_LOGS if os.path.exists(p)]
    if nl and os.path.exists(nl[0]):
        b.add_file("netlink/" + os.path.basename(nl[0]), nl[0], limit=64 << 20)
    else:
        b.notes.append("netlink log: not found (%s)" % ", ".join(nl or NETLINK_LOGS))

    for src, dst, what in ((a.wrapper_out, "wrapper/sb_lab_out.jsonl", "wrapper results"),
                           (a.wrapper_ctl, "wrapper/sb_lab_ctl.json", "wrapper control file")):
        if os.path.exists(src):
            b.add_file(dst, src)
        else:
            b.notes.append("%s: absent (%s)" % (what, src))

    if not a.no_journal:
        if shutil.which("journalctl"):
            cmd = ["journalctl", "--no-pager", "-o", "short-iso-precise", "--since", "@%d" % int(since - 60)]
            for u in UNITS:
                cmd += ["-u", u]
            rc, out = _run(cmd, timeout=60)
            b.add_bytes("system/journal.txt", out)
            if rc:
                b.notes.append("journalctl exited %s" % rc)
        else:
            b.notes.append("journal: no journalctl")
    dreampi(b, a, since)
    if not a.no_system:
        for path, dst in (("/proc/loadavg", "system/loadavg.txt"), ("/proc/uptime", "system/uptime.txt")):
            if os.path.exists(path):
                b.add_file(dst, path)
        try:
            sys.path.insert(0, HERE)
            import lab_stamps
            got = lab_stamps.read_ntp()
        except ImportError:
            got = None
        b.add_bytes("system/ntp_now.json", (json.dumps(dict(
            offset_ms=None if got is None else got[0] * 1e3, root_distance_ms=None if got is None else got[1] * 1e3,
            jitter_ms=None if got is None or got[3] is None else got[3] * 1e3,
            source=None if got is None else got[2], w=time.time())) + "\n").encode())

    out = a.out or os.path.join(os.path.dirname(ses), b.prefix + ".tar.gz")
    man = b.write(out)
    print("%s: %d files%s" % (out, len(man["files"]), "; notes: " + "; ".join(man["notes"]) if man["notes"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
