#!/usr/bin/env python3
"""Break run.h or chan.h one way at a time and check test_wc2.py's cases fail each time (a few minutes); the wire
itself is patches/common/tests/prove_fail.py's. With WC2_CUE (Redump) and WC2_RC2 (RC2): break mkwc2.py's and
mkonline.py's SBWC2 rules too, each checked by a test_wc2 class on a copy of the repository files it reads.

  /usr/bin/python3 prove_fail.py"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_wc2 as t  # noqa: E402

# (file, old text, new text)
MUTATIONS = (
    ("chan.h", "    if (d == 0) {", "    if (d < 0x80u) {"),                          # takes one ahead
    ("chan.h", "        c->nak = 1;", "        c->nak = 0;"),                             # never asks again
    ("chan.h", "    if ((s[5] & CH_NAK) && c->acked < c->next_tx", "    if (0 && c->acked < c->next_tx"),
    ("chan.h", "    if (c->acked < c->next_tx && run - c->tx_run[c->acked & (CH_TX - 1)] > (c->lat << 1) + CH_SLACK &&",
     "    if (0 && run - c->tx_run[c->acked & (CH_TX - 1)] > (c->lat << 1) + CH_SLACK &&"),
    ("chan.h", "        c->acked += d;", "        c->acked += 0;"),
    ("chan.h", "    ch_copy(m, master ? own : peer, CH_W);", "    ch_copy(m, master ? peer : own, CH_W);"),
    ("chan.h", "        p[0] = (ch_u8)(c->exp >> 8);", "        p[0] = 0;"),
    ("chan.h", "    if (!ch_kind_ok(k) && k != CH_HELLO)", "    if (0)"),
    ("chan.h", "        out[0] = (ch_u8)run;", "        out[0] = 0;"),
    ("chan.h", "    out[11] = (ch_u8)c->exp;\n}", "    out[11] = 0;\n}"),
    ("chan.h", "        out[i] = p[i + 1];              /* pad_a, pad_b */", "        out[i] = p[i];"),
    ("run.h", "    return st->seen == 1 ? 1 : 0;", "    return st->seen == 1 ? 0 : 1;"),              # seats swapped
    ("run.h", "    if (st->seen == 3)\n        return SEAT_WATCHER;", "    if (0)\n        return SEAT_WATCHER;"),
    ("run.h", "    ch_slot(c, S.run, S.local.b);", "    ch_slot(c, S.run + 1, S.local.b);"),
    ("run.h", "    while (ls_have()) {", "    while (0) {"),                       # the stop frame waited for
    ("run.h", "    if (stepped || again)\n        ls_send(S.up_pad, 0);",
     "    if (stepped)\n        ls_send(S.up_pad, 0);"),
    ("run.h", "    ch_peer(c, S.run, row[peer].b);", "    ch_peer(c, S.run, row[peer ^ 1].b);"),
    ("run.h", "    return st->masks && !S.q[(S.run - 1) % LS_QN][peer].b[5];", "    return 0;"),
    ("run.h", "    return st->masks && !S.q[(S.run - 1) % LS_QN][peer].b[5];",
     "    return !S.q[(S.run - 1) % LS_QN][peer].b[1];"),
)

# (test_wc2 class, file from the repository root, old text, new text)
SOURCE_MUTATIONS = (
    ("Inputs", "patches/warcraft-ii/mkwc2.py", "    put32(b, AIP_JUMP_LIT, LOADER_ADDR)\n", ""),
    ("Inputs", "patches/warcraft-ii/mkwc2.py", "    put32(b, IP_FIRST_READ, LOADER_ADDR)\n", ""),
    ("Inputs", "patches/warcraft-ii/mkwc2.py", "LOADER_ADDR = 0x06004000, 0x00280000",
     "LOADER_ADDR = 0x06004000, 0x00280004"),
    ("Inputs", "patches/warcraft-ii/mkwc2.py", "if hashlib.md5(ip).hexdigest() != RETAIL_IP_MD5 or ", "if "),
    ("Inputs", "patches/warcraft-ii/mkwc2.py", "    if md5 != RETAIL_MD5:\n", "    if 0:\n"),
    ("Inputs", "patches/warcraft-ii/mkwc2.py", "    if md5 != RC2_MD5:\n", "    if 0:\n"),
    ("Online", "patches/warcraft-ii/mkwc2.py", 'RETAIL_MD5 = "634edb36', 'RETAIL_MD5 = "634edb37'),
    ("Online", "mkonline.py", 'for k in ("--lib", "--rc2"))', 'for k in ("--lib",))'),
    ("Online", "mkonline.py", '("warcraft-ii/mkwc2.py", "wc2", ["--rc2", "{rc2}"])', '("warcraft-ii/mkwc2.py", "wc2", [])'),
)
REPO_FILES = ("mkdisc.py", "mkcue.py", "mkdesc.py", "mkonline.py", "mkaether.py", "helper/sbhelper.py",
              "patches/common", "patches/warcraft-ii")


def class_passes(cls, f=None, old=None, new=None):
    """test_wc2.<cls> passes on a copy of the repository files it reads (f with the one change)."""
    tmp = Path(tempfile.mkdtemp(prefix="wc2-src-"))
    try:
        repo = tmp / "repo"
        for q in REPO_FILES:
            src, dst = t.REPO / q, repo / q
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(str(src), str(dst), ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy(str(src), str(dst))
        if f:
            text = (repo / f).read_text()
            assert text.count(old) == 1, (f, old)
            with open(str(repo / f), "w", newline="\n") as fh:
                fh.write(text.replace(old, new))
        env = dict(os.environ, WC2_REPO=str(repo))
        env.pop("WC2_DISC", None)
        r = subprocess.run([sys.executable, "-m", "unittest", "test_wc2." + cls], cwd=str(repo / "patches" / HERE.name),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        return r.returncode == 0
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def source_mutations():
    """[survivors] of SOURCE_MUTATIONS (each class must pass on the unchanged copy first)."""
    survived = []
    for cls in sorted({m[0] for m in SOURCE_MUTATIONS}):
        if not class_passes(cls):
            raise SystemExit("test_wc2.%s fails on the unchanged copy" % cls)
    for cls, f, old, new in SOURCE_MUTATIONS:
        caught = not class_passes(cls, f, old, new)
        print("%-60s %s" % ((cls + " " + f.split("/")[-1] + ": " + " ".join(old.split()))[:60],
                            "caught" if caught else "SURVIVED"), flush=True)
        if not caught:
            survived.append(old)
    return survived


def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    H = t.Host()
    try:
        if t.run_cases(H):
            raise SystemExit("test_wc2's cases fail on the unchanged source")
    finally:
        H.close()
    survived = []
    if os.environ.get("WC2_CUE") and os.environ.get("WC2_RC2"):
        survived += source_mutations()
    else:
        print("mkwc2.py / mkonline.py mutations not run: set WC2_CUE (Redump) and WC2_RC2 (RC2)")
    for m in MUTATIONS:
        H = t.Host(m)
        try:
            failed = t.run_cases(H, first=True)
        finally:
            H.close()
        print("%-60s %s" % ((m[0] + ": " + " ".join(m[1].split()))[:60],
                            "caught by " + ",".join(f[0] for f in failed) if failed else "SURVIVED"), flush=True)
        if not failed:
            survived.append(m[1])
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
