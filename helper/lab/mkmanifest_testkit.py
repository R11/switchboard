#!/usr/bin/env python3
"""Writes (or checks) the pinned-files block in helper/lab/sbtest.sh: the pin, then one "md5 commit path" line per
file the kit runs. The helper files come from the session's pin; dreampi_testkit.py may come from another commit
(the kit's own, until both are on one).
  mkmanifest_testkit.py SCRIPT --repo DIR --pin SHA [--kit-pin SHA] [--check]     from git, at those commits
  mkmanifest_testkit.py SCRIPT --dir DIR --commit LABEL [--check]                 from a folder laid out as the repo
--check exits 1 (and changes nothing) when the block differs from what would be written.
Pinning: dreampi_answer.py and dreampi_lab.py always come from the same --pin, because they are a pair (PR #44's
V32B answer must meet a dreampi_lab.py that sets _sb_lab_setup, or a live lab setup gets AT+MS appended). Before
publishing a pin, copy that pin's two files over a checkout of --kit-pin and run helper/tests/test_dreampi_testkit.py
(and helper/tests/py27_testkit.sh against a DreamPi's netlink.py)."""

import argparse
import hashlib
import re
import subprocess
import sys

FILES = ["helper/sbhelper.py", "helper/themes/aether.json", "helper/dreampi_answer.py", "helper/dreampi_lab.py",
         "helper/dreampi_testkit.py"]
KIT_FILES = {"helper/dreampi_testkit.py"}
BEGIN = "# --- manifest (helper/lab/mkmanifest_testkit.py writes this block) ---"
END = "# --- end manifest ---"


def block(pin, rows):
    lines = [BEGIN, "SBTEST_PIN=%s" % pin, "SBTEST_MANIFEST='"]
    lines += ["%s %s %s" % row for row in rows]
    lines += ["'", END]
    return "\n".join(lines)


def from_git(repo, pin, kit_pin):
    rows = []
    for path in FILES:
        commit = kit_pin if path in KIT_FILES else pin
        data = subprocess.check_output(["git", "-C", repo, "show", "%s:%s" % (commit, path)])
        full = subprocess.check_output(["git", "-C", repo, "rev-parse", commit]).decode().strip()
        rows.append((hashlib.md5(data).hexdigest(), full, path))
    return rows


def from_dir(d, commit):
    rows = []
    for path in FILES:
        with open("%s/%s" % (d, path), "rb") as f:
            rows.append((hashlib.md5(f.read()).hexdigest(), commit, path))
    return rows


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("script")
    ap.add_argument("--repo")
    ap.add_argument("--pin")
    ap.add_argument("--kit-pin")
    ap.add_argument("--dir")
    ap.add_argument("--commit")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    if a.dir and a.commit:
        rows, pin = from_dir(a.dir, a.commit), a.commit
    elif a.repo and a.pin:
        rows = from_git(a.repo, a.pin, a.kit_pin or a.pin)
        pin = rows[0][1]
    else:
        ap.error("give --dir and --commit, or --repo and --pin")
    with open(a.script, newline="") as f:
        text = f.read()
    pat = re.compile(re.escape(BEGIN) + ".*?" + re.escape(END), re.S)
    if len(pat.findall(text)) != 1:
        sys.exit("%s: no manifest block (%s ... %s)" % (a.script, BEGIN, END))
    new = pat.sub(lambda m: block(pin, rows), text)
    if a.check:
        if new != text:
            print("%s: the manifest is not what the files say" % a.script)
            return 1
        print("%s: manifest OK (%d files, pin %s)" % (a.script, len(rows), pin))
        return 0
    with open(a.script, "w", newline="\n") as f:
        f.write(new)
    print("%s: manifest written (%d files, pin %s)" % (a.script, len(rows), pin))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
