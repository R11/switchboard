#!/usr/bin/env python3
"""prove_fail.py: each mutation of panel.c must make test_panel fail (run.sh with PANEL_SRC = the mutant)."""
import os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = (HERE.parent / "panel.c").read_text()

MUTANTS = [
    ("greyed rows are not greyed", "if (p->n) p->row[p->n - 1].grey = 1;", "(void)p;"),
    ("the reasons are swapped", 'if (fl & SB_GAME_HERE) return "they don\'t have it";',
     'if (fl & SB_GAME_HERE) return "you don\'t have it";'),
    ("unplayable games are listed with the playable", "if (k ? !why || strcmp(why, reasons[k]) : why != 0) continue;",
     "if (k ? !why || strcmp(why, reasons[k]) : 0) continue;"),
    ("a greyed game can be picked", "if (pt && !(fl & SB_GAME_PLAYABLE)) {", "if (pt && !(fl & SB_GAME_PLAYABLE) && 0) {"),
    ("an ask pops up on every poll", "p->asked |= bit;", ""),
    ("Accept answers no", "int yes = r->kind == R_ACCEPT,", "int yes = r->kind == R_DECLINE,"),
    ("B does not decline", "return select_row(p, &r);\n        }", "(void)r; return PANEL_EV_NONE;\n        }"),
    ("a withdrawn ask stays up", "if (p->screen == PANEL_S_ASK && !ask_stands(p, p->ask_peer)) back(p);", ""),
    ("only the first STATE page is read", "} while (p->page && ++pages < SB_MAX_PEERS);", "} while (p->page && ++pages < 1);"),
    ("the touched bit is sent on every poll", "if (r) p->touched = 0;", ""),
    ("a helper's load is shown as put it in", "if (r == 1) { loading(p, id); return PANEL_EV_LOADING; }", ""),
    ("the partner's pick is loaded twice", "p->st.want != p->loaded &&", "1 &&"),
    ("asks pop up only on the lobby screen", "if ((p->asked & bit) || p->screen == PANEL_S_ASK || p->screen == PANEL_S_BUSY) continue;",
     "if ((p->asked & bit) || p->screen != PANEL_S_LOBBY) continue;"),
    ("the cursor forgets its row", "p->row[i].arg == p->want_arg ||", "0 ||"),
]


def run(src):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "panel.c"
        f.write_text(src)
        env = dict(os.environ, PANEL_SRC=str(f), OUT=d)
        return subprocess.run([str(HERE / "run.sh")], env=env, capture_output=True, text=True)


def main():
    r = run(SRC)
    if r.returncode:
        sys.exit("the unmutated panel fails:\n" + r.stdout + r.stderr)
    missed = 0
    for name, old, new in MUTANTS:
        if SRC.count(old) != 1:
            sys.exit("mutation '%s': %d matches" % (name, SRC.count(old)))
        r = run(SRC.replace(old, new))
        last = (r.stdout.strip().splitlines() or ["(build failed)"])[-1]
        caught = r.returncode != 0 and "checks," in last      # a mutant that does not build proves nothing
        missed += not caught
        print("%s  %s  (%s)" % ("caught" if caught else "MISSED", name, last))
    print("%d mutations, %d missed" % (len(MUTANTS), missed))
    sys.exit(1 if missed else 0)


if __name__ == "__main__":
    main()
