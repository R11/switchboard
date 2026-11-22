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
    ("a withdrawn ask stays up", "if (p->screen == PANEL_S_ASK && !prompt_stands(p)) back(p);", "if (0 && !prompt_stands(p)) back(p);"),
    ("only the first STATE page is read", "} while (p->page && ++pages < SB_MAX_PEERS);", "} while (p->page && ++pages < 1);"),
    ("the touched bit is sent on every poll", "if (r) p->touched = 0;", ""),
    ("a helper's load is shown as put it in", "if (r == 1) { loading(p, id); return PANEL_EV_LOADING; }", ""),
    ("the partner's pick is loaded twice", "p->st.want != p->loaded &&", "1 &&"),
    ("asks pop up only on the lobby screen", "if ((p->asked & bit) || !can_prompt(p)) continue;",
     "if ((p->asked & bit) || p->screen != PANEL_S_LOBBY) continue;"),
    ("the cursor forgets its row", "p->row[i].arg == p->want_arg ||", "0 ||"),
    ("the cursor stops on headings", "p->n && p->row[i].kind != R_INFO; }", "p->n; }"),
    ("a page up lands on a heading", "sel - PANEL_LIST_ROWS, 1)) >= 0) sel = s;", "sel - PANEL_LIST_ROWS, -1)) >= 0) sel = s;"),
    ("the status line scrolls away above the first stop", "p->sel < rows - SCROLL_OFF) p->top = 0;",
     "p->sel < 0) p->top = 0;"),
    ("rooms: a member's Game row is a stop", "s = add(p, host ? R_RGAME : R_INFO, 0);", "s = add(p, R_RGAME, 0);"),
    ("rooms: a member stops on watchers", "member_row(p, host ? R_MEMBER : R_INFO,", "member_row(p, R_MEMBER,"),
    ("rooms: a lone host can start", "line(p, alone || playing ? R_INFO : R_START, 0,", "line(p, playing ? R_INFO : R_START, 0,"),
    ("Back to lobby shown without the helper's lobby disc", "(sbc_helper_caps & SB_CAP_LOBBY_DISC)) line(p, R_LOBBY",
     "1) line(p, R_LOBBY"),
    ("Back to lobby is not a load", "        loading(p, SB_PICK_LOBBY);\n        return PANEL_EV_LOADING;",
     "        return PANEL_EV_POLL;"),
    ("a game picked alone loads its disc", "if (!pt && p->rooms_on && !my_room(p)) {", "if (0) {"),
    ("rooms: players in a room are listed with the rest", "if (!listed(q) || in_a_room(p, q->idx)) continue;",
     "if (!listed(q)) continue;"),
    ("rooms: an invite pops up on every poll", "p->invited |= bit;", ""),
    ("rooms: a request never pops up", "        prompt(p, PANEL_P_REQUEST, m->idx);", ""),
    ("rooms: Accept on an invite declines", "got = room_do(p, SB_RO_ANSWER, (uint8_t)r->arg, r->kind == R_RACCEPT);",
     "got = room_do(p, SB_RO_ANSWER, (uint8_t)r->arg, r->kind == R_RDECLINE);"),
    ("rooms: an occupied seat is taken, not asked for", "if (!m) { (void)room_do(p, SB_RO_SEAT", "if (1) { (void)room_do(p, SB_RO_SEAT"),
    ("rooms: ROOMS? is read once", "if (!p->have_rooms || sbc_rooms_gen != p->rooms.gen) {", "if (!p->have_rooms) {"),
    ("rooms: the room does not open after a join", "if (p->opening && p->room.handle) {", "if (0) {"),
    ("rooms: no missing-game warning", "if (got > 0) {\n            pnum", "if (0) {\n            pnum"),
    ("rooms: a room start is not loaded", "(partner(p) || my_room(p)) && p->st.want", "partner(p) && p->st.want"),
    ("rooms: a move seats the host", "SB_SEAT_NONE, p->sel_member);", "SB_SEAT_NONE, 0);"),
    ("rooms: a non-host's game row is not greyed", "    if (!host) grey_last(p);\n    line(p, host ? R_RPRIV",
     "    line(p, host ? R_RPRIV"),
    ("start: no status while it starts", "    if (starting(p)) start_rows(p, host);", "    if (0) start_rows(p, host);"),
    ("start: Start offered again while it starts", "        if (!starting(p)) {\n            int playing", "        if (1) {\n            int playing"),
    ("start: no countdown", 'if (sbc_room_secs != 0xFF && n) {', "if (0) {"),
    ("start: nobody named", "if (n) not_loaded(p, \" \");", "(void)0;"),
    ("start: no loading marks", '    if (m->flags & SB_M_LOADING) ps(&s, "LOADING");\n    else if', "    if"),
    ("start: the host is not asked", "if (!p->stuck_asked && can_prompt(p)) { p->stuck_asked = 1; prompt(p, PANEL_P_STUCK, 0); }",
     "(void)0;"),
    ("start: the host is asked on every poll", "{ p->stuck_asked = 1; prompt(p, PANEL_P_STUCK, 0); }", "{ prompt(p, PANEL_P_STUCK, 0); }"),
    ("start: B starts without them", "for (k = 0; k < p->n - 1 && p->row[k].kind != R_DWAIT; k++) {}",
     "for (k = 0; k < p->n - 1 && p->row[k].kind != R_DGO; k++) {}"),
    ("start: go and wait swapped", "r->kind == R_DGO ? SB_DEC_GO : r->kind == R_DWAIT ? SB_DEC_WAIT",
     "r->kind == R_DGO ? SB_DEC_WAIT : r->kind == R_DWAIT ? SB_DEC_GO"),
    ("start: no host cancel", '    line(p, R_DCANCEL, 0, "Cancel the start");\n}', "}"),
    ("start: seats past the game play", "        if (i >= used) sit_out_row", "        if (i >= used + 12) sit_out_row"),
    ("start: no starting message", 'sbc_error == SB_E_STARTING ? "The game is starting. Cancel the start first." :', ""),
    ("cursor: Back forgets the row", "sel = p->stack_sel[p->depth]; }", "sel = 0; }"),
    ("cursor: a rebuilt room keeps the index", "place(p, at >= 0 ? at : 0);", "place(p, sel);"),
    ("boot: our room does not open", "if (online && !p->online) p->opening = 2;", "if (0) p->opening = 2;"),
    ("rooms: no Invite to play", "    } else if (p->rooms_on) {\n        line(p, R_INVITEE", "    } else if (0) {\n        line(p, R_INVITEE"),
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
