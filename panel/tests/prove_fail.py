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
    ("rooms: a lone host can start", "line(p, alone || !r->game ? R_INFO : R_START, 0,", "line(p, !r->game ? R_INFO : R_START, 0,"),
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
    ("rooms: an occupied seat is taken, not asked for", "if (!m) { p->follow = 1; (void)room_do(p, SB_RO_SEAT", "if (1) { p->follow = 1; (void)room_do(p, SB_RO_SEAT"),
    ("rooms: ROOMS? is read once", "if (!p->have_rooms || sbc_rooms_gen != p->rooms.gen) {", "if (!p->have_rooms) {"),
    ("rooms: the room does not open after a join", "if (p->opening && p->room.handle) {", "if (0) {"),
    ("rooms: no missing-game warning", "if (got > 0) {\n            pnum", "if (0) {\n            pnum"),
    ("rooms: a room start is not loaded", "(partner(p) || my_room(p)) && p->st.want", "partner(p) && p->st.want"),
    ("rooms: a move seats the host", "SB_SEAT_NONE, p->sel_member);", "SB_SEAT_NONE, 0);"),
    ("rooms: a non-host's game row is not greyed", "    if (!host) grey_last(p);\n    line(p, host ? R_RPRIV",
     "    line(p, host ? R_RPRIV"),
    ("start: no status while it starts", "    if (starting(p)) start_rows(p, host);", "    if (0) start_rows(p, host);"),
    ("start: Start offered again while it starts", "        if (starting(p)) start_choices(p);", "        if (starting(p)) { start_choices(p); line(p, R_START, 0, \"Start the game\"); }"),
    ("start: no countdown", 'if (sbc_room_secs != 0xFF && n) {', "if (0) {"),
    ("start: nobody named", "if (n) not_loaded(p, \" \");", "(void)0;"),
    ("start: no loading marks", '    if (m->flags & SB_M_LOADING) ps(&s, "LOADING");\n    else if', "    if"),
    ("start: the host is not asked", "if (!p->stuck_asked && can_prompt(p)) { p->stuck_asked = 1; prompt(p, PANEL_P_STUCK, 0); }",
     "(void)0;"),
    ("start: the host is asked on every poll", "{ p->stuck_asked = 1; prompt(p, PANEL_P_STUCK, 0); }", "{ prompt(p, PANEL_P_STUCK, 0); }"),
    ("start: B starts without them", "if (p->prompt == PANEL_P_STUCK ? kind == R_DWAIT :",
     "if (p->prompt == PANEL_P_STUCK ? kind == R_DGO :"),
    ("start: go and wait swapped", "r->kind == R_DGO ? SB_DEC_GO : r->kind == R_DWAIT ? SB_DEC_WAIT",
     "r->kind == R_DGO ? SB_DEC_WAIT : r->kind == R_DWAIT ? SB_DEC_GO"),
    ("start: no host cancel", '    line(p, R_DCANCEL, 0, "Cancel the start");\n}', "}"),
    ("start: seats past the game play", "        if (i >= used) sit_out_row", "        if (i >= used + 12) sit_out_row"),
    ("start: no starting message", 'sbc_error == SB_E_STARTING ? "The game is starting. Cancel the start first." :', ""),
    ("cursor: Back keeps the index after rows moved", "        if (p->row[i].kind == kind && p->row[i].arg == arg) { p->sel = i; return; }\n    place_safe(p);",
     "        if (p->row[i].kind == kind && p->row[i].arg == arg && i == sel) { p->sel = i; return; }"),
    ("cursor: a rebuilt room keeps the index", "            if (at >= 0) place(p, at);", "            if (at >= 0) place(p, sel);"),
    ("boot: our room does not open", "if (online && !p->online) p->opening = 2;", "if (0) p->opening = 2;"),
    ("rooms: no Invite to play", "    } else if (p->rooms_on) {\n        line(p, R_INVITEE", "    } else if (0) {\n        line(p, R_INVITEE"),
    ("compact: every open seat is a row", "        if (!m && !p->expand) { open += i < used; hidden++; continue; }",
     "        if (0) { open += i < used; hidden++; continue; }"),
    ("compact: no way to the seats that sit out", '''    } else if (hidden) {\n        line(p, R_OPEN, 0, " + Show every seat");''',
     "    } else if (hidden && 0) {\n        line(p, R_OPEN, 0, \" + Show every seat\");"),
    ("compact: sit-outs not said once", "    if (used < r->seats && !p->expand) {", "    if (0) {"),
    ("compact: the cursor does not wrap", "if ((s = seek(p, sel - 1, -1)) < 0) s = seek(p, p->n - 1, -1);",
     "s = seek(p, sel - 1, -1);"),
    ("compact: START does not start", "        if (k >= 0) { panel_row_t r = p->row[k]; p->sel = k; p->dirty = 1; return select_row(p, &r); }",
     "        (void)k;"),
    ("confirm: a move into a seat that sits out is not asked", "        if (!m && !s_confirmed && (int)r->arg >= used_seats(p)) {",
     "        if (0) {"),
    ("confirm: a seat of the game is asked too", "        if (!m && !s_confirmed && (int)r->arg >= used_seats(p)) {",
     "        if (!m && !s_confirmed) {"),
    ("confirm: Cancel does the thing", "        if (kind == R_SITOUT && p->screen == PANEL_S_MEMBER) back(p);",
     "        if (kind == R_SITOUT) { panel_row_t c = { 0, 0, 0, \"\" }; c.kind = p->cf_kind; c.arg = p->cf_arg; "
     "s_confirmed = 1; int ev = select_row(p, &c); s_confirmed = 0; return ev; }"),
    ("confirm: Cancel on a sit-out is back on the seat menu", "        if (kind == R_SITOUT && p->screen == PANEL_S_MEMBER) back(p);",
     "        (void)kind;"),
    ("confirm: go offline is not asked", "        if (!on && !s_confirmed) {", "        if (0) {"),
    ("confirm: the cursor starts on yes", "    if (cancel_first) place(p, find_row(p, R_CNO));", "    (void)cancel_first;"),
    ("confirm: the host leaves unasked", "        if (!s_confirmed && i_host(p) && p->room.n > 1) {", "        if (0) {"),
    ("confirm: kick unasked", "            confirm(p, R_KICK, r->arg, 0, q,", "            s_confirmed = 1; (void)q; return room_select(p, r); confirm(p, R_KICK, r->arg, 0, q,"),
    ("news: not shown", "    else if (news_up(p)) news_rows(p);", "    else if (0) news_rows(p);"),
    ("news: a box to dismiss", "    raise_asks(p);\n", "    raise_asks(p);\n    if (news_up(p) && p->screen == PANEL_S_ROOM) panel_message(p, \"Room\", p->room.news);\n"),
    ("news: cut, not wrapped", "    if (t[cut]) { s = add(p, R_INFO, 0); ps(&s, \" \"); ps(&s, t + cut); }", ""),
    ("cursor: Go online stays on its row", "        p->want_kind = on ? R_CREATE : R_ONLINE;", "        p->want_kind = R_ONLINE;"),
    ("offline: the cursor is not on Go online", "        p->want_kind = on ? R_CREATE : R_ONLINE;", "        p->want_kind = R_CREATE;"),
    ("offline: the lobby still lists players", "    if (!off) {                             /* offline", "    if (1) {                             /* offline"),
    ("invite: in list order", "            if (free_player(p, q) == pass) continue;", "            if (pass && free_player(p, q) >= 0) continue;"),
    ("invite: everyone in is nobody here", 'members ? " Everyone here is in your room" : " Nobody else here yet"',
     'members * 0 ? "" : " Nobody else here yet"'),
    ("take: a guest has to open every seat", "    else if (open && guest_out && !playing && !starting(p)) {", "    else if (open && guest_out && 0) {"),
    ("take: the seat taken is a sit-out", "        for (int i = 0; i < used_seats(p); i++)\n            if (!seated(p, i))",
     "        for (int i = used_seats(p); i < p->room.seats; i++)\n            if (!seated(p, i))"),
    ("picker: playable first", "        while (k && strcmp(", "        while (0 && strcmp("),
    ("picker: not-everyone games are not greyed", "        if (!(g->flags & SB_GAME_PLAYABLE)) grey_last(p);\n    }", "    }"),
    ("preview: nobody named", "        pc(&s, ' ');\n        ps(&s, nm);\n    }", "        (void)nm;\n    }"),
    ("privacy: not explained", '    line(p, R_INFO, 0, r->flags & SB_RF_PRIVATE ? "  Only invited players join" : "  Anyone in the lobby can join");',
     ""),
    ("back: a MiSTer told to press Reset", '    if (sbc_helper_caps & SB_CAP_LAUNCH) return "To come back: OSD > Reset";', ""),
    ("labels: IN MENU", 'ps(s, q->game ? panel_title(p, q->game) : "In lobby");', 'ps(s, q->game ? panel_title(p, q->game) : "IN MENU");'),
    ("labels: no game shown as sits out", '    const char* why = m && (m->flags & SB_M_NO_GAME) ? "NO GAME" : "SITS OUT";',
     '    const char* why = "SITS OUT";'),
    ("labels: Players 0", '    if (all) { ps(&s, "you + "); pnum(&s, (unsigned)all); }\n    else ps(&s, "just you");',
     '    pnum(&s, (unsigned)all);'),
    ("cursor: the lobby opens on a game", "            if (p->sel < 0 && (p->want_kind == R_CREATE || p->want_kind == R_ROOM)) {",
     "            if (p->sel < 0 && 0) {"),
    ("cursor: Go offline is not last", "    if (!off) line(p, R_ONLINE, 0, \"Go offline\");\n}",
     "}"),
    ("cursor: a vanished row lands on Cancel", "            else place_safe(p);\n        }\n    }\n    return 1;",
     "            else place(p, 0);\n        }\n    }\n    return 1;"),
    ("round 5: a moved member is not followed", "    case R_UNSEAT:\n        back(p);\n        p->follow = (uint8_t)(p->sel_member + 1);\n",
     "    case R_UNSEAT:\n        back(p);\n"),
    ("round 5: our own row does not follow us", "row_member(p, p->sel) == 1 ? 1 : 0;   /* our own row follows us */", "0;"),
    ("round 5: a one-press take does not follow us", "if (!seated(p, i)) { p->follow = 1; ", "if (!seated(p, i)) { "),
    ("round 5: a press does not end the follow", "    p->touched = 1;\n    p->follow = 0;", "    p->touched = 1;"),
    ("round 5: a row that went sends a guest to P1", "            else if (selectable(p, sel < p->n", "            else if (0 && selectable(p, sel < p->n"),
    ("round 5: the status line scrolls away",
     "    if (p->screen != PANEL_S_ROOM || p->n <= PANEL_LIST_ROWS || p->row[0].kind != R_INFO) return 0;", "    return 0;"),
    ("round 5: the pinned status is shown twice", "    if (p->top < pin) p->top = pin ? pin : 0;", "    if (p->top < 0) p->top = 0;"),
    ("round 5: Start offered without a game", "line(p, alone || !r->game ? R_INFO : R_START", "line(p, alone ? R_INFO : R_START"),
    ("round 5: Back to lobby under In the lobby", 'line(p, R_LOBBY, 0, "Load the lobby disc");', 'line(p, R_LOBBY, 0, "Back to lobby");'),
    ("prompts: no button hint in a message", '    d->text(d->user, x0 + 8 * (w - 5), y0 + 16 + 8 * (n + 1), PANEL_GREY, "A: OK");', ""),
    ("prompts: the invite does not say we leave", "            if (my_room(p)) {\n                s = add(p, R_INFO, 0);",
     "            if (0) {\n                s = add(p, R_INFO, 0);"),
    ("prompts: our own room is someone's", '                if (i_host(p)) ps(&s, "your room");', '                if (0) ps(&s, "your room");'),
    ("prompts: the invite list does not say where", "        else player_where(p, &s, q);", "        else if (0) player_where(p, &s, q);"),
    ("prompts: no wait for the players still in it", '    if (n) ps(&s, " to come back");', "    (void)0;"),
    ("prompts: no reset hint while it loads", '            d->text(d->user, 52, 112, PANEL_INK, back_text());', "            (void)0;"),
    ("polish: no end for the host", '        else if (playing) line(p, R_END, 0, "End the game for everyone");', "        else if (playing) (void)0;"),
    ("polish: no remove", '    if (m->idx != 0) line(p, R_KICK, m->idx, "Remove from the room");', ""),
    ("polish: no owner offer", "            owner_offer(p);\n", "            if (0) owner_offer(p);\n"),
    ("polish: the name editor keeps blanks", "        while (len && p->edit[len - 1] == ' ') p->edit[--len] = '\\0';", ""),
    ("polish: no version in the footer", "        if (p->host->footer) {\n            int room", "        if (0) {\n            int room"),
    ("round 6: an offline console is invited", "    if (p->st.lobby == SB_LB_OFFLINE || p->st.lobby == SB_LB_IDLE_LEFT) return;", ""),
    ("round 6: no next host mark", "    else if (m->idx == p->room.next)", "    else if (0 && m->idx == p->room.next)"),
    ("round 6: invited players are not tagged", "    if (invited_here(p, q->idx))", "    if (0 && invited_here(p, q->idx))"),
    ("round 6: the room does not say what we asked for", "        else if (me && (me->flags & SB_M_WANTS) && me->req != SB_SEAT_NONE) {",
     "        else if (0) {"),
    ("polish: the room's game cut short", '        ps(&s, e->game ? panel_title(p, e->game) : "No game yet");', '        psn(&s, e->game ? panel_title(p, e->game) : "No game yet", 13);'),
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
