/* panel.c - the online panel (panel.h). Layout and wording follow the Satiator menu's Online panel. */

#include <string.h>

#include "panel.h"

/* ---- text ---- */

typedef struct { char* b; int n, max; } pb_t;

static void pb(pb_t* s, char* buf, int size) { s->b = buf; s->n = 0; s->max = size - 1; buf[0] = '\0'; }
static void pc(pb_t* s, char c) { if (s->n < s->max) { s->b[s->n++] = c; s->b[s->n] = '\0'; } }
static void ps(pb_t* s, const char* t) { while (*t) pc(s, *t++); }
static void psn(pb_t* s, const char* t, int k) { while (k-- > 0 && *t) pc(s, *t++); }
static void pto(pb_t* s, int col) { while (s->n < col && s->n < s->max) pc(s, ' '); }
static void pnum(pb_t* s, unsigned v)
{
    char d[10];
    int n = 0;
    do d[n++] = (char)('0' + v % 10); while ((v /= 10) && n < 10);
    while (n) pc(s, d[--n]);
}

enum { R_INFO, R_PEER, R_GAME, R_ONLINE, R_RESCAN, R_CALL, R_LEAVE, R_ACCEPT, R_DECLINE, R_ASK, R_UNASK, R_BACK,
       R_LOBBY, R_RENAME, R_EXIT, R_PLAYERS, R_GAMES, R_MORE, R_LINKTEST, R_OFFLINE, R_DIAL,
       R_ROOM, R_CREATE, R_RGAME, R_RPRIV, R_SEAT, R_MEMBER, R_START, R_RINVITE, R_WATCH, R_RLEAVE, R_JOIN, R_JWATCH,
       R_RACCEPT, R_RDECLINE, R_INVITEE, R_RPICK, R_MOVE, R_UNSEAT, R_GIVE, R_IGNORE, R_DGO, R_DWAIT, R_DCANCEL,
       R_OPEN, R_SEATOWN, R_END, R_KICK, R_SITOUT, R_TAKE, R_CYES, R_CNO, R_RDELAY, R_LWAIT, R_LINV };

#define LINK_TEST 0x4C4E4B54u          /* the link test disc (linktest/): it needs no other players, so no room */

static const char* pname(const sb_peer_t* p) { return p->name[0] ? p->name : "PLAYER"; }
static int listed(const sb_peer_t* p) { return p->idx && p->where != SB_W_GONE; }

static uint32_t peer_game(const sb_peer_t* p)
{
    switch (p->where) {
    case SB_W_MENU: case SB_W_WITH_ME: case SB_W_WITH_OTHER: case SB_W_SWITCHING: case SB_W_LOADING:
        return p->game;
    }
    return 0;
}

static const sb_peer_t* find_peer(const panel_t* p, uint8_t idx)
{
    for (int i = 0; p->have_st && i < p->st.n; i++)
        if (p->st.peer[i].idx == idx && listed(&p->st.peer[i])) return &p->st.peer[i];
    return 0;
}

static const sb_peer_t* partner(const panel_t* p) { return p->have_st && p->st.partner ? find_peer(p, p->st.partner) : 0; }

/* ---- rooms ---- */

static int my_room(const panel_t* p) { return p->rooms_on && p->have_room && p->room.handle; }
static int lite(const panel_t* p) { return p->host->only_game != 0; }
static int i_host(const panel_t* p) { return my_room(p) && (p->room.flags & SB_RF_HOST); }
static int starting(const panel_t* p)
{
    return my_room(p) && (p->room.phase == SB_PH_LOADING || p->room.phase == SB_PH_WAITING);
}

/* The host's Start counts down before the load (the helper's STATE seconds while the room is still idle). */
static int counting(const panel_t* p)
{
    return my_room(p) && p->room.phase == SB_PH_IDLE && !(p->room.flags & SB_RF_PLAYING) && sbc_room_secs != 0xFF;
}

/* panel_start_only: the start this disc was booted for was cancelled, or we are out of the room. */
static int start_over(const panel_t* p)
{
    return p->have_room && (!p->room.handle || (p->room.phase == SB_PH_IDLE && !counting(p)));
}

static const sb_room_entry_t* room_entry(const panel_t* p, uint8_t handle)
{
    for (int i = 0; p->have_rooms && i < p->rooms.n; i++)
        if (p->rooms.room[i].handle == handle) return &p->rooms.room[i];
    return 0;
}

static int in_a_room(const panel_t* p, uint8_t idx)
{
    for (int i = 0; p->rooms_on && p->have_rooms && i < p->rooms.n; i++)
        for (int k = 0; k < p->rooms.room[i].n_idx; k++)
            if (p->rooms.room[i].idx[k] == idx) return 1;
    return 0;
}

static const sb_member_t* member(const panel_t* p, uint8_t idx)
{
    for (int i = 0; my_room(p) && i < p->room.n; i++)
        if (p->room.row[i].idx == idx && p->room.row[i].seat != SB_SEAT_INVITED) return &p->room.row[i];
    return 0;
}

static const sb_member_t* seated(const panel_t* p, int seat)
{
    for (int i = 0; my_room(p) && i < p->room.n; i++)
        if (p->room.row[i].seat == seat) return &p->room.row[i];
    return 0;
}

/* The member a room row shows (R_SEAT, R_MEMBER) as idx + 1, else 0. */
static int row_member(const panel_t* p, int i)
{
    if (i < 0 || i >= p->n) return 0;
    if (p->row[i].kind == R_SEAT) { const sb_member_t* m = seated(p, (int)p->row[i].arg); return m ? m->idx + 1 : 0; }
    return p->row[i].kind == R_MEMBER ? (int)p->row[i].arg + 1 : 0;
}

static const char* mname(const panel_t* p, const sb_member_t* m)
{
    return m->idx == 0 && p->me[0] ? p->me : m->name[0] ? m->name : "PLAYER";
}

static const char* host_name(const panel_t* p)
{
    for (int i = 0; my_room(p) && i < p->room.n; i++)
        if (p->room.row[i].flags & SB_M_HOST) return mname(p, &p->room.row[i]);
    return "PLAYER";
}

const char* panel_title(panel_t* p, uint32_t id)
{
    static char unknown[16];
    const char* t = p->host->title ? p->host->title(p->host->user, id) : 0;
    if (t) return t;
    for (int i = 0; i < p->games.n; i++)
        if (p->games.game[i].id == id && p->games.game[i].title[0]) return p->games.game[i].title;
    for (int i = 0; i < p->n_learnt; i++)
        if (p->learnt[i].id == id && p->learnt[i].title[0]) return p->learnt[i].title;
    pb_t s;
    pb(&s, unknown, sizeof(unknown));
    ps(&s, "GAME ");
    for (int k = 28; k >= 0; k -= 4) pc(&s, "0123456789ABCDEF"[(id >> k) & 15]);
    return unknown;
}

static void learn_titles(panel_t* p)
{
    for (int i = 0; p->have_st && i < p->st.n; i++) {
        uint32_t id = peer_game(&p->st.peer[i]);
        int known = !id || (p->host->title && p->host->title(p->host->user, id));
        for (int j = 0; j < p->n_learnt; j++) known |= p->learnt[j].id == id;
        for (int j = 0; j < p->games.n; j++) known |= p->games.game[j].id == id;
        if (known || p->n_learnt == 8) continue;
        p->learnt[p->n_learnt].id = id;
        if (!sbc_title(id, p->learnt[p->n_learnt].title)) p->learnt[p->n_learnt].title[0] = '\0';
        p->n_learnt++;
    }
}

static void where_text(panel_t* p, pb_t* s, const sb_peer_t* q)
{
    switch (q->where) {
    case SB_W_MENU:       ps(s, q->game ? panel_title(p, q->game) : "In lobby"); break;
    case SB_W_WITH_ME:    ps(s, "Playing with you"); break;
    case SB_W_WITH_OTHER: ps(s, "Playing "); if (q->game) ps(s, panel_title(p, q->game)); break;
    case SB_W_AWAY:       ps(s, "Off"); break;
    case SB_W_SWITCHING:  ps(s, "Picked "); ps(s, panel_title(p, q->game)); break;
    case SB_W_LOADING:    ps(s, "Loading "); if (q->game) ps(s, panel_title(p, q->game)); break;
    case SB_W_IDLE:       ps(s, "Idle"); break;
    case SB_W_RETURNING:  ps(s, "Returning"); break;
    case SB_W_LOST:       ps(s, "Lost"); break;
    default:              ps(s, "Joining"); break;
    }
}

static int invited_here(const panel_t* p, uint8_t idx)
{
    for (int i = 0; my_room(p) && i < p->room.n; i++)
        if (p->room.row[i].idx == idx && p->room.row[i].seat == SB_SEAT_INVITED) return 1;
    return 0;
}

static const char* mark_text(const panel_t* p, const sb_peer_t* q)
{
    if (invited_here(p, q->idx)) return "INVITED";
    if (q->i_ready & SB_R_PARTNER) return "PARTNER";
    if (q->they_ready & SB_R_THEY_ASKED) return "ASKED YOU";
    if (q->i_ready & SB_R_ASKED) return "ASKED";
    if (q->they_ready & SB_R_DECLINED) return "SAID NO";
    return "";
}

/* Why the pair cannot play a game; NULL when both can. */
static const char* why_text(uint8_t fl)
{
    if (fl & SB_GAME_PLAYABLE) return 0;
    if (fl & SB_GAME_OTHER_VERSION) return "different version";
    if (fl & SB_GAME_HERE) return "they don't have it";
    return "you don't have it";
}

static uint8_t game_flags(const panel_t* p, uint32_t id, int* found)
{
    for (int i = 0; i < p->games.n; i++)
        if (p->games.game[i].id == id) { *found = 1; return p->games.game[i].flags; }
    *found = 0;
    return 0;
}

/* ---- rows ---- */

static pb_t add(panel_t* p, int kind, uint32_t arg)
{
    static char spill[PANEL_ROW_W + 1];
    pb_t s;
    if (p->n == PANEL_MAX_ROWS) { pb(&s, spill, sizeof(spill)); return s; }
    panel_row_t* r = &p->row[p->n++];
    r->kind = (uint8_t)kind;
    r->arg = arg;
    r->grey = 0;
#ifdef SB_FRONT_AETHER
    r->mark = r->dot = 0;
    r->ping = SB_PING_NONE;
#endif
    pb(&s, r->text, sizeof(r->text));
    return s;
}

static void line(panel_t* p, int kind, uint32_t arg, const char* t) { pb_t s = add(p, kind, arg); ps(&s, t); }
static void grey_last(panel_t* p) { if (p->n) p->row[p->n - 1].grey = 1; }

static int players_on(const panel_t* p, uint32_t id)
{
    int n = 0;
    for (int i = 0; p->have_st && i < p->st.n; i++)
        n += listed(&p->st.peer[i]) && peer_game(&p->st.peer[i]) == id;
    return n;
}

/* How a player comes back from a game to the room, on this console. */
static const char* back_text(const panel_t* p)
{
    if (lite(p)) return "To come back: A+B+C+Start";
    if (sbc_helper_caps & SB_CAP_LAUNCH) return "To come back: OSD > Reset";
    return "To come back: press Reset";
}

static int lobby_off(const panel_t* p) { return p->st.lobby == SB_LB_OFFLINE || p->st.lobby == SB_LB_IDLE_LEFT; }

static int news_up(const panel_t* p) { return p->rooms_on && p->have_room && p->room.news_seq && p->room.news[0]; }

/* The room's news in place of a status row: one row, or two cut at a space. */
static void news_rows(panel_t* p)
{
    const char* t = p->room.news;
    int len = (int)strlen(t), cut = len;
    if (len > PANEL_ROW_W) {
        cut = PANEL_ROW_W;
        while (cut > 0 && t[cut] != ' ') cut--;
        if (!cut) cut = PANEL_ROW_W;
    }
    pb_t s = add(p, R_INFO, 0);
    psn(&s, t, cut);
    while (t[cut] == ' ') cut++;
    if (t[cut]) { s = add(p, R_INFO, 0); ps(&s, " "); ps(&s, t + cut); }
}

static void lobby_text(panel_t* p, pb_t* s)
{
    const sb_peer_t* pt = partner(p);
    if (!p->online) { ps(s, p->status ? p->status : "Not connected"); return; }
    if (!p->have_st) { ps(s, "Joining the lobby"); return; }
    switch (p->st.lobby) {
    case SB_LB_IDLE_LEFT: ps(s, "Left the lobby: idle"); return;
    case SB_LB_OFFLINE:   ps(s, "Offline. Go online to play"); return;
    case SB_LB_FULL:      ps(s, "The lobby is full"); return;
    case SB_LB_GONE_LEFT: ps(s, "Left the lobby"); return;
    }
    if (p->st.want && (pt || my_room(p))) {
        ps(s, p->host->loads_discs ? "Starting " : (p->st.want_flags & 1) ? "Loading " : "Put in ");
        ps(s, panel_title(p, p->st.want));
        return;
    }
    if (pt) { ps(s, "Pick a game with "); ps(s, pname(pt)); return; }
    for (int i = 0; i < p->st.n; i++)
        if (listed(&p->st.peer[i]) && (p->st.peer[i].they_ready & SB_R_THEY_ASKED)) {
            ps(s, pname(&p->st.peer[i])); ps(s, " asked you to play"); return;
        }
    for (int i = 0; i < p->st.n; i++)
        if (listed(&p->st.peer[i]) && (p->st.peer[i].i_ready & SB_R_ASKED)) {
            ps(s, "Waiting for "); ps(s, pname(&p->st.peer[i])); return;
        }
    if (p->put_in) { ps(s, "Put in "); ps(s, panel_title(p, p->put_in)); return; }
    if (i_host(p)) { ps(s, "In your room"); return; }
    if (my_room(p)) { ps(s, "In "); ps(s, host_name(p)); ps(s, "'s room"); return; }
    ps(s, p->st.lobby == SB_LB_LOOKING ? "Looking for players..." : "In the lobby");
}

static const char* room_mark(const sb_room_entry_t* e)
{
    if (e->flags & SB_RF_MINE) return "YOURS";
    if (e->flags & SB_RF_INVITED) return "INVITED";
    if (e->flags & SB_RF_PLAYING) return "PLAYING";
    return "";
}

static const char* room_host(const panel_t* p, const sb_room_entry_t* e)
{
    return e->host == 0 && p->me[0] ? p->me : e->host_name[0] ? e->host_name : "PLAYER";
}

/* A label with its count in the right-hand column. */
static void count_row(panel_t* p, int kind, const char* label, unsigned n)
{
    char num[8];
    pb_t t, s = add(p, kind, 0);
    pb(&t, num, sizeof(num));
    pnum(&t, n);
    psn(&s, label, PANEL_ROW_W - 1 - t.n);
    pto(&s, PANEL_ROW_W - t.n);
    ps(&s, num);
}

static int room_rank(const sb_room_entry_t* e)
{
    return (e->flags & SB_RF_MINE) ? 0 : (e->flags & SB_RF_INVITED) ? 1 : 2;
}

/* Two rows a room, ours first: " HOST's room   3/12 PUBLIC", then its game and what the room is to us. */
static int room_listed(const panel_t* p, const sb_room_entry_t* e)
{
    return !lite(p) || e->game == p->host->only_game || (e->flags & SB_RF_MINE);
}

static void room_list_rows(panel_t* p)
{
    pb_t s;
    int n = 0;
    for (int i = 0; i < p->rooms.n; i++) n += room_listed(p, &p->rooms.room[i]);
    count_row(p, R_INFO, "Rooms", (unsigned)n);
    if (!n) { line(p, R_INFO, 0, " None yet"); grey_last(p); return; }
    for (int rank = 0; rank < 3; rank++)
        for (int i = 0; i < p->rooms.n; i++) {
            const sb_room_entry_t* e = &p->rooms.room[i];
            if (room_rank(e) != rank || !room_listed(p, e)) continue;
            char tail[16];
            pb_t t;
            pb(&t, tail, sizeof(tail));
            pnum(&t, e->taken);
            pc(&t, '/');
            pnum(&t, e->seats);
            ps(&t, e->flags & SB_RF_PRIVATE ? " PRIVATE" : " PUBLIC");
            s = add(p, R_ROOM, e->handle);
            pc(&s, ' ');
            psn(&s, room_host(p, e), PANEL_ROW_W - 9 - t.n);
            ps(&s, "'s room");
            pto(&s, PANEL_ROW_W - t.n);
            ps(&s, tail);
            const char* mark = room_mark(e);
            s = add(p, R_INFO, 0);
            ps(&s, "   ");
            psn(&s, e->game ? panel_title(p, e->game) : "No game yet", mark[0] ? PANEL_ROW_W - 4 - (int)strlen(mark) : 28);
            if (mark[0]) { pto(&s, PANEL_ROW_W - (int)strlen(mark)); ps(&s, mark); }
        }
}

static void player_where(panel_t* p, pb_t* s, const sb_peer_t* q);
static void players_text(panel_t* p, pb_t* s);

/* "Players here", then everyone with where they are (with rooms: which room). */
static void peer_rows(panel_t* p)
{
    int namew = 6;
    for (int i = 0; p->have_st && i < p->st.n; i++)
        if (listed(&p->st.peer[i])) {
            int w = (int)strlen(pname(&p->st.peer[i])) + 1;
            if (w > namew) namew = w;
        }
    pb_t s = add(p, R_INFO, 0);
    players_text(p, &s);
    for (int i = 0; p->have_st && i < p->st.n; i++) {
        const sb_peer_t* q = &p->st.peer[i];
        if (!listed(q)) continue;
        const char* mark = mark_text(p, q);
        int room = PANEL_ROW_W - 1 - namew - (mark[0] ? (int)strlen(mark) + 1 : 0);
        char where[32];
        pb_t w;
        pb(&w, where, room > 0 ? (room < (int)sizeof(where) ? room + 1 : (int)sizeof(where)) : 1);
        player_where(p, &w, q);
        s = add(p, R_PEER, q->idx);
        pc(&s, ' ');
        ps(&s, pname(q));
        pto(&s, 1 + namew);
        ps(&s, where);
        if (mark[0]) { pto(&s, 1 + namew + (room > 0 ? room : 0)); pc(&s, ' '); ps(&s, mark); }
    }
}

static void game_rows(panel_t* p)
{
    static const char* const reasons[] = { 0, "they don't have it", "you don't have it", "different version" };
    const sb_peer_t* pt = partner(p);
    pb_t s = add(p, R_INFO, 0);
    if (pt) { ps(&s, "Games with "); ps(&s, pname(pt)); }
    else ps(&s, "Your online games");
    int shown = 0;
    for (int i = 0; !pt && i < p->games.n; i++, shown++) {
        uint32_t id = p->games.game[i].id;
        int k = players_on(p, id);
        s = add(p, R_GAME, id);
        pc(&s, ' ');
        psn(&s, panel_title(p, id), k ? 24 : PANEL_ROW_W);
        if (k) { pto(&s, 26); pnum(&s, (unsigned)k); }
    }
    /* playable first; the rest greyed, under a header that gives the reason */
    for (int k = 0; pt && k < 4; k++) {
        int head = 0;
        for (int i = 0; i < p->games.n; i++) {
            const sb_game_t* g = &p->games.game[i];
            const char* why = why_text(g->flags);
            if (k ? !why || strcmp(why, reasons[k]) : why != 0) continue;
            if (k && !head++) {
                s = add(p, R_INFO, 0);
                ps(&s, " ");
                pc(&s, (char)(reasons[k][0] - 'a' + 'A'));
                ps(&s, reasons[k] + 1);
                pc(&s, ':');
                grey_last(p);
            }
            s = add(p, R_GAME, g->id);
            ps(&s, "  ");
            psn(&s, panel_title(p, g->id), g->id == p->st.want ? 22 : 24);
            if (g->id == p->st.want) { pto(&s, 24); ps(&s, " picked"); }
            if (k) grey_last(p);
            shown++;
        }
    }
    if (!shown) line(p, R_INFO, 0, pt ? " None" : p->host->no_games ? p->host->no_games : " None");
}

static void exit_row(panel_t* p)
{
    if (p->host->exit_row && !lite(p) && !(sbc_helper_caps & SB_CAP_LAUNCH)) line(p, R_EXIT, 0, p->host->exit_row);
}

/* The ways out: the lobby disc (from a game disc's panel), then the program's own exit. */
static void exit_rows(panel_t* p)
{
    if (p->host->back_to_lobby && (sbc_helper_caps & SB_CAP_LOBBY_DISC)) line(p, R_LOBBY, 0, "Load the lobby disc");
    exit_row(p);
}

static void home_rows(panel_t* p);
static int more_count(const panel_t* p);

static void lobby_rows(panel_t* p)
{
    int off = p->online && lobby_off(p);
    if (p->online && !off && news_up(p) && !p->st.want) news_rows(p);
    else { pb_t s = add(p, R_INFO, 0); lobby_text(p, &s); }
    if (!p->online) {
        line(p, R_CALL, 0, "Call the helper again");
        for (int i = 0; i < p->host->n_offline_rows; i++) line(p, R_DIAL, (uint32_t)i, p->host->offline_rows[i]);
        exit_row(p);
        if (p->host->can_leave) line(p, R_LEAVE, 0, "Back");
        return;
    }
    if (off) line(p, R_ONLINE, 0, "Go online");
    if (p->rooms_on) {                      /* rooms first: players, games and settings are a screen each */
        if (!off) home_rows(p);
        exit_rows(p);
        if (more_count(p)) {
            pb_t s = add(p, R_MORE, 0);
            ps(&s, "More");
            if (p->host->can_rename) ps(&s, ": your name");
            if (!off) ps(&s, p->host->can_rename ? ", go offline" : ": go offline");
        }
        if (p->host->can_leave) line(p, R_LEAVE, 0, "Back");
        return;
    }
    if (!off) {                             /* offline: nobody is listed, and nobody sees us */
        peer_rows(p);
        game_rows(p);
    }
    if (p->host->can_rename) line(p, R_RENAME, 0, "Change your name");
    exit_rows(p);
    if (p->host->rescan) line(p, R_RESCAN, 0, "Look for games again");
    if (p->host->can_leave) line(p, R_LEAVE, 0, "Back");
    if (!off) line(p, R_OFFLINE, 0, "Go offline");
}

static void player_rows(panel_t* p)
{
    const sb_peer_t* q = find_peer(p, p->peer);
    if (!q) { line(p, R_BACK, 0, "Back"); return; }
    if ((q->they_ready & SB_R_THEY_ASKED) && !(q->i_ready & SB_R_PARTNER)) {
        line(p, R_ACCEPT, q->idx, "Accept");
        line(p, R_DECLINE, q->idx, "Decline");
    } else if (q->i_ready & SB_R_PARTNER) {
        line(p, R_UNASK, q->idx, "Stop playing together");
    } else if (q->i_ready & SB_R_ASKED) {
        line(p, R_UNASK, q->idx, "Cancel the ask");
    } else if (p->rooms_on && member(p, q->idx)) {
        line(p, R_INFO, 0, "In your room");
    } else if (p->rooms_on) {
        line(p, R_INVITEE, q->idx, "Invite to play");
    } else {
        line(p, R_ASK, q->idx, "Ask to play");
    }
    line(p, R_BACK, 0, "Back");
}

static const char* member_mark(const panel_t* p, const sb_member_t* m, char* buf, int size)
{
    pb_t s;
    pb(&s, buf, size);
    if (m->flags & SB_M_LOADING) ps(&s, "LOADING");
    else if (m->flags & SB_M_LOADED) ps(&s, "READY");
    else if (m->flags & SB_M_HOST) ps(&s, "HOST");
    else if (m->flags & SB_M_NO_GAME) ps(&s, "NO GAME");
    else if (m->flags & SB_M_LOST) ps(&s, "LOST");
    else if ((m->flags & SB_M_WANTS) && m->req != SB_SEAT_NONE) { ps(&s, "WANTS P"); pnum(&s, m->req + 1u); }
    else if (m->idx == p->room.next) ps(&s, "NEXT HOST");
    return buf;
}

#ifdef SB_FRONT_AETHER
static int room_playing(const panel_t* p);
static int used_seats(const panel_t* p);

/* m's state dot, as Aether's seat_dot: the host gold, ready green, playing amber, out dim */
static uint8_t mdot(const panel_t* p, const sb_member_t* m, int out)
{
    const sb_peer_t* q = m->idx ? find_peer(p, m->idx) : 0;
    if (m->flags & SB_M_HOST) return PANEL_DOT_HOST;
    if (out || (m->flags & (SB_M_NO_GAME | SB_M_LOST))) return PANEL_DOT_OUT;
    if (room_playing(p) && m->seat < used_seats(p) && q && (q->where == SB_W_WITH_ME || q->where == SB_W_WITH_OTHER))
        return PANEL_DOT_PLAYING;
    if ((m->flags & SB_M_LOADED) || (p->room.n_ready && m->ready && p->room.phase == SB_PH_IDLE)) return PANEL_DOT_READY;
    return PANEL_DOT_PLAIN;
}

/* the last row is m's: its mark's column (mark_at 0: none), its state dot and its ping */
static void decor(panel_t* p, const sb_member_t* m, int mark_at, int out)
{
    panel_row_t* r = &p->row[p->n - 1];
    r->mark = (uint8_t)mark_at;
    r->ping = m->ping;
    r->dot = mdot(p, m, out);
}
#else
#define decor(p, m, mark_at, out) ((void)(mark_at))
#endif

static void member_row(panel_t* p, int kind, uint32_t arg, const char* lead, const sb_member_t* m)
{
    char mark[16];
    int at = 0;
    pb_t s = add(p, kind, arg);
    ps(&s, lead);
    if (!m) { pc(&s, '-'); return; }
    ps(&s, mname(p, m));
    if (member_mark(p, m, mark, sizeof(mark))[0]) { pto(&s, PANEL_ROW_W - (int)strlen(mark)); at = s.n; ps(&s, mark); }
    decor(p, m, at, 0);
    if (m->flags & SB_M_NO_GAME) grey_last(p);
}

/* A seat past the game's count: whoever is in it stays in the room and is not in the game. */
static void sit_out_row(panel_t* p, uint32_t arg, const char* lead, const sb_member_t* m)
{
    const char* why = m && (m->flags & SB_M_NO_GAME) ? "NO GAME" : "SITS OUT";
    pb_t s = add(p, R_SEAT, arg);
    ps(&s, lead);
    psn(&s, m ? mname(p, m) : "-", PANEL_ROW_W - 9 - s.n);
    pto(&s, PANEL_ROW_W - (int)strlen(why));
    int at = s.n;
    ps(&s, why);
    if (m) decor(p, m, at, 1);
    grey_last(p);
}

/* "lead" then the names of the consoles in the start that have not loaded, cut with "..." to one row. */
static int not_loaded(panel_t* p, const char* lead)
{
    pb_t s;
    int n = 0, cut = 0;
    if (lead) { s = add(p, R_INFO, 0); ps(&s, lead); }
    for (int i = 0; i < p->room.n; i++) {
        const sb_member_t* m = &p->room.row[i];
        if (m->seat == SB_SEAT_INVITED || !(m->flags & SB_M_LOADING)) continue;
        if (lead && !cut) {
            const char* nm = mname(p, m);
            if (s.n + (n ? 2 : 0) + (int)strlen(nm) > PANEL_ROW_W - 4) { ps(&s, " ..."); cut = 1; }
            else { if (n) ps(&s, ", "); ps(&s, nm); }
        }
        n++;
    }
    return n;
}

/* Our room's start while consoles load: what it waits for. */
static void start_rows(panel_t* p, int host)
{
    const sb_room_t* r = &p->room;
    int n = not_loaded(p, 0);
    pb_t s = add(p, R_INFO, 0);
    if (r->phase == SB_PH_WAITING) {
        if (host) { pnum(&s, (unsigned)n); ps(&s, n == 1 ? " player did not load" : " players did not load"); }
        else ps(&s, "Waiting for the host");
    } else {
        ps(&s, "Starting ");
        ps(&s, panel_title(p, r->game));
    }
    s = add(p, R_INFO, 0);
    if (!n) ps(&s, "Everyone is in");
    else if (r->phase == SB_PH_LOADING) {
        ps(&s, "Waiting for ");
        pnum(&s, (unsigned)n);
        ps(&s, " to load");
    } else ps(&s, host ? "Wait, or start without them?" : "Some players did not load");
    if (sbc_room_secs != 0xFF && n) { ps(&s, "  "); pnum(&s, sbc_room_secs); ps(&s, " s"); }
    if (n) not_loaded(p, " ");
    if (!p->host->loads_discs && p->st.want == r->game && !(p->st.want_flags & 1) &&
        !(p->host->title && p->host->title(p->host->user, r->game))) {
        s = add(p, R_INFO, 0);
        ps(&s, "Put in ");
        ps(&s, panel_title(p, r->game));
    }
    line(p, R_INFO, 0, back_text(p));
}

/* The host's choices while the start waits, where Start was. */
static void start_choices(panel_t* p)
{
    if (p->room.phase == SB_PH_WAITING) {
        line(p, R_DWAIT, 0, "Wait for them");
        line(p, R_DGO, 0, "Start without them");
    }
    line(p, R_DCANCEL, 0, "Cancel the start");
}

static void want_text(panel_t* p, pb_t* s)
{
    ps(s, p->host->loads_discs ? "Starting " : (p->st.want_flags & 1) ? "Loading " : "Put in ");
    ps(s, panel_title(p, p->st.want));
}

static int room_playing(const panel_t* p) { return p->room.phase == SB_PH_PLAYING || (p->room.flags & SB_RF_PLAYING); }

static int used_seats(const panel_t* p) { return p->room.used && p->room.used < p->room.seats ? p->room.used : p->room.seats; }

/* The game plays without this console (it is showing the panel): who is still in it. */
static void playing_rows(panel_t* p)
{
    pb_t s = add(p, R_INFO, 0);
    ps(&s, "Playing ");
    ps(&s, p->room.game ? panel_title(p, p->room.game) : "");
    s = add(p, R_INFO, 0);
    int n = 0, cut = 0;
    for (int i = 0; i < p->room.n && !cut; i++) {
        const sb_member_t* m = &p->room.row[i];
        const sb_peer_t* q = m->idx ? find_peer(p, m->idx) : 0;
        if (m->seat == SB_SEAT_INVITED || !q || (q->where != SB_W_WITH_ME && q->where != SB_W_WITH_OTHER)) continue;
        const char* nm = mname(p, m);
        if (n && s.n + 2 + (int)strlen(nm) > PANEL_ROW_W - 4) { ps(&s, " ..."); cut = 1; continue; }
        ps(&s, n ? ", " : "Waiting for ");
        ps(&s, nm);
        n++;
    }
    if (!n) ps(&s, "Waiting for the game to end");
    s = add(p, R_INFO, 0);
    if (n) ps(&s, " to come back");
    if (sbc_room_secs != 0xFF) { ps(&s, " ("); pnum(&s, sbc_room_secs); ps(&s, " s)"); }
}

/* An owner sitting out and a seat of the game it could have: "Seat MACEMU in P2" (the host's offer). */
static void owner_offer(panel_t* p)
{
    int used = used_seats(p), seat = -1;
    for (int i = 0; i < used && seat < 0; i++) {
        const sb_member_t* m = seated(p, i);
        if (!m || (m->flags & SB_M_NO_GAME)) seat = i;
    }
    if (seat < 0 || !p->room.game) return;
    for (int i = 0; i < p->room.n; i++) {
        const sb_member_t* m = &p->room.row[i];
        if (m->seat == SB_SEAT_INVITED || m->seat < used || (m->flags & (SB_M_NO_GAME | SB_M_LOST))) continue;
        if (m->seat == SB_SEAT_NONE && (m->flags & SB_M_DETACHED)) continue;
        pb_t s = add(p, R_SEATOWN, (uint32_t)m->idx << 8 | (uint32_t)seat);
        ps(&s, "Seat ");
        psn(&s, mname(p, m), 12);
        ps(&s, " in P");
        pnum(&s, (unsigned)seat + 1);
        return;
    }
}

static void lite_room_rows(panel_t* p);

static void room_rows(panel_t* p)
{
    const sb_room_t* r = &p->room;
    int host = i_host(p);
    pb_t s;
    if (!my_room(p)) { line(p, R_INFO, 0, "Not in a room"); line(p, R_BACK, 0, "Back"); return; }
    if (lite(p)) { lite_room_rows(p); return; }
    int taken = 0, watching = 0, invited = 0;
    for (int i = 0; i < r->n; i++) {
        taken += r->row[i].seat < r->seats;
        watching += r->row[i].seat == SB_SEAT_NONE;
        invited += r->row[i].seat == SB_SEAT_INVITED;
    }
    int alone = taken + watching < 2, used = used_seats(p), playing = room_playing(p);
    if (starting(p)) start_rows(p, host);
    else if (playing) playing_rows(p);
    else if (counting(p)) { s = add(p, R_INFO, 0); ps(&s, "Starting in "); pnum(&s, sbc_room_secs); ps(&s, " s"); }
    else if (news_up(p)) news_rows(p);
    else {
        const sb_member_t* me = member(p, 0);
        s = add(p, R_INFO, 0);
        if (p->st.want) want_text(p, &s);
        else if (me && (me->flags & SB_M_WANTS) && me->req != SB_SEAT_NONE) {
            ps(&s, "Asked the host for P");
            pnum(&s, me->req + 1u);
        }
        else if (host && alone) ps(&s, "Waiting for players");
        else if (host) ps(&s, "You are the host");
        else { ps(&s, "Host: "); ps(&s, host_name(p)); }
    }
    s = add(p, host ? R_RGAME : R_INFO, 0);
    ps(&s, "Game: ");
    ps(&s, r->game ? panel_title(p, r->game) : "none yet");
    if (!host) grey_last(p);
    line(p, host ? R_RPRIV : R_INFO, 0, r->flags & SB_RF_PRIVATE ? "Private room" : "Public room");
    if (!host) grey_last(p);
    line(p, R_INFO, 0, r->flags & SB_RF_PRIVATE ? "  Only invited players join" : "  Anyone in the lobby can join");
    grey_last(p);
    if (r->dmode < SB_DM_COUNT) {
        static const char* const name[SB_DM_COUNT] = { "Delay: Adaptive", "Delay: Fixed", "Delay: At breaks" };
        static const char* const help[SB_DM_COUNT] = { "  Follows the line up and down",
                                                       "  Set at start; may slow down",
                                                       "  Changes only in pauses" };
        line(p, host ? R_RDELAY : R_INFO, 0, name[r->dmode]);
        if (!host) grey_last(p);
        line(p, R_INFO, 0, help[r->dmode]);
        grey_last(p);
    }
    s = add(p, R_INFO, 0);
    ps(&s, "Seats ");
    pnum(&s, (unsigned)taken);
    pc(&s, '/');
    pnum(&s, r->seats);
    int open = 0, hidden = 0;
    for (int i = 0; i < r->seats; i++) {
        const sb_member_t* m = seated(p, i);
        char lead[8];
        pb_t l;
        pb(&l, lead, sizeof(lead));
        ps(&l, " P");
        pnum(&l, (unsigned)i + 1);
        pto(&l, r->seats > 9 ? 5 : 4);
        if (!m && !p->expand) { open += i < used; hidden++; continue; }
        if (i >= used) sit_out_row(p, (uint32_t)i, lead, m);
        else member_row(p, R_SEAT, (uint32_t)i, lead, m);
    }
    int guest_out = !host && (r->my_seat == SB_SEAT_NONE || r->my_seat >= used);
    if (p->expand) line(p, R_OPEN, 0, " - Fewer rows");
    else if (open && guest_out && !playing && !starting(p)) {
        s = add(p, R_TAKE, 0);              /* a guest without a seat in the game: one press takes one */
        ps(&s, " + Take a seat (");
        pnum(&s, (unsigned)open);
        ps(&s, " open)");
        line(p, R_OPEN, 0, " + Show every seat");
    } else if (open) {
        s = add(p, R_OPEN, 0);
        ps(&s, " + ");
        pnum(&s, (unsigned)open);
        ps(&s, open == 1 ? " open seat" : " open seats");
    } else if (hidden) {
        line(p, R_OPEN, 0, " + Show every seat");
    }
    if (used < r->seats && !p->expand) {
        s = add(p, R_INFO, 0);
        ps(&s, " P");
        pnum(&s, (unsigned)used + 1);
        ps(&s, "-P");
        pnum(&s, r->seats);
        ps(&s, " sit out in this game");
        grey_last(p);
    }
    if (watching) {
        s = add(p, R_INFO, 0);
        ps(&s, "Watching ");
        pnum(&s, (unsigned)watching);
        for (int i = 0; i < r->n; i++)
            if (r->row[i].seat == SB_SEAT_NONE) member_row(p, host ? R_MEMBER : R_INFO, r->row[i].idx, "    ", &r->row[i]);
    }
    if (invited) {
        line(p, R_INFO, 0, "Invited");
        for (int i = 0; i < r->n; i++)
            if (r->row[i].seat == SB_SEAT_INVITED) { member_row(p, R_INFO, 0, "    ", &r->row[i]); grey_last(p); }
    }
    if (host) {
        if (starting(p)) start_choices(p);
        else if (playing) line(p, R_END, 0, "End the game for everyone");
        else if (counting(p)) line(p, R_DCANCEL, 0, "Cancel the start");
        else {
            owner_offer(p);
            line(p, alone || !r->game ? R_INFO : R_START, 0, "Start the game");
            if (alone || !r->game) grey_last(p);
        }
        line(p, R_RINVITE, 0, "Invite a player");
    } else if (r->my_seat != SB_SEAT_NONE) {
        line(p, R_WATCH, 0, "Watch only");
    }
    line(p, R_RLEAVE, 0, "Leave the room");
    line(p, R_BACK, 0, "Back");
}

/* ---- a Lite disc's room: Aether's room screen (its menu/src/onui.c and onhint.c), every place a row ---- */

enum { LA_TAKE, LA_WATCH, LA_WAIT, LA_UNWAIT, LA_MOVE, LA_BENCH, LA_KICK, LA_CARD };

static int lite_room(const panel_t* p) { return lite(p) && p->screen == PANEL_S_ROOM && my_room(p); }
static int lseats(const panel_t* p) { return p->room.seats > PANEL_LSEATS ? PANEL_LSEATS : p->room.seats; }
static int lplayer(const sb_member_t* m) { return m->seat != SB_SEAT_NONE && m->seat != SB_SEAT_INVITED; }

static const sb_member_t* invitee(const panel_t* p, uint8_t idx)
{
    for (int i = 0; my_room(p) && i < p->room.n; i++)
        if (p->room.row[i].idx == idx && p->room.row[i].seat == SB_SEAT_INVITED) return &p->room.row[i];
    return 0;
}

/* The waiting area's button: where A takes us (Aether's om_onui_wait_label); NULL: none. */
static const char* lwait_label(const panel_t* p)
{
    const sb_member_t* me = member(p, 0);
    if (!me) return 0;
    return lplayer(me) ? "Watch" : me->line ? "Leave the wait line" : "Join the wait line";
}

/* The places after the seats: the wait line in its order, those watching, the invited. */
static int lplaces(const panel_t* p, const sb_member_t** out)
{
    int n = 0;
    for (int k = 1; k <= SB_ROOM_ROWS; k++)
        for (int i = 0; i < p->room.n; i++)
            if (p->room.row[i].seat == SB_SEAT_NONE && p->room.row[i].line == k) out[n++] = &p->room.row[i];
    for (int i = 0; i < p->room.n; i++)
        if (p->room.row[i].seat == SB_SEAT_NONE && !p->room.row[i].line) out[n++] = &p->room.row[i];
    for (int i = 0; i < p->room.n; i++)
        if (p->room.row[i].seat == SB_SEAT_INVITED) out[n++] = &p->room.row[i];
    return n;
}

static int lstartable(const panel_t* p)
{
    int in = 0;
    for (int i = 0; i < p->room.n; i++) in += p->room.row[i].seat != SB_SEAT_INVITED;
    return i_host(p) && in > 1 && p->room.game && !room_playing(p) && !starting(p) && !counting(p);
}

static int lready_on(const panel_t* p)
{
    const sb_member_t* me = member(p, 0);
    return p->room.n_ready && me && me->seat < used_seats(p) && !room_playing(p) && !starting(p) && !counting(p);
}

/* The line under the room's chips: a seat being picked, the start, a game on, the room's news; "" for the YOU chip. */
static void lite_news(panel_t* p, char* out, int size)
{
    pb_t s;
    const sb_member_t* me = member(p, 0);
    pb(&s, out, size);
    if (p->lmove) {
        const sb_member_t* m = member(p, (uint8_t)(p->lmove - 1));
        ps(&s, "Pick a seat for ");
        ps(&s, m ? mname(p, m) : "them");
    } else if (starting(p)) {
        int n = not_loaded(p, 0);
        if (p->room.phase == SB_PH_WAITING) {
            if (i_host(p)) { pnum(&s, (unsigned)n); ps(&s, n == 1 ? " player did not load" : " players did not load"); }
            else ps(&s, "Waiting for the host");
        } else if (n) { ps(&s, "Waiting for "); pnum(&s, (unsigned)n); ps(&s, " to load"); }
        else { ps(&s, "Starting "); ps(&s, panel_title(p, p->room.game)); }
    } else if (room_playing(p)) {
        ps(&s, me && me->seat < used_seats(p) ? "Waiting for the game to end" : "A game is on: you watch, then play");
        if (sbc_room_secs != 0xFF) { ps(&s, " ("); pnum(&s, sbc_room_secs); ps(&s, " s)"); }
    } else if (news_up(p)) {
        ps(&s, p->room.news);
    }
}

/* Every place a row, in Aether's order: the seats, the waiting area's button, the places, the host's settings. */
static void lite_room_rows(panel_t* p)
{
    const sb_room_t* r = &p->room;
    const sb_member_t* pl[SB_ROOM_ROWS];
    char news[48];
    int n = lplaces(p, pl);
    lite_news(p, news, sizeof(news));
    line(p, R_INFO, 0, news);
    for (int i = 0; i < lseats(p); i++) {
        const sb_member_t* m = seated(p, i);
        pb_t s = add(p, R_SEAT, (uint32_t)i);
        ps(&s, "P");
        pnum(&s, (unsigned)i + 1);
        ps(&s, i < 9 ? "  " : " ");
        ps(&s, m ? mname(p, m) : "Open");
        if (m) decor(p, m, 0, i >= used_seats(p));
        if (!m) grey_last(p);
    }
    const char* w = lwait_label(p);
    if (w) line(p, R_LWAIT, 0, w);
    for (int k = 0, at = 0; k < n; k++) {
        pb_t s = add(p, pl[k]->seat == SB_SEAT_INVITED ? R_LINV : R_MEMBER, pl[k]->idx);
        if (pl[k]->line) { pnum(&s, (unsigned)++at); ps(&s, "   "); }
        ps(&s, mname(p, pl[k]));
        decor(p, pl[k], 0, 0);
    }
    if (i_host(p)) {
        line(p, R_RPRIV, 0, r->flags & SB_RF_PRIVATE ? "ROOM Private" : "ROOM Public");
        if (r->dmode < SB_DM_COUNT) {
            static const char* const name[SB_DM_COUNT] = { "DELAY Adaptive", "DELAY Fixed", "DELAY At breaks" };
            line(p, R_RDELAY, 0, name[r->dmode]);
        }
    }
}

/* Aether's join choice: Play (a seat, or the wait line), Watch, Cancel. */
static void lite_join_rows(panel_t* p, const sb_room_entry_t* e)
{
    pb_t s;
    if (e->flags & SB_RF_INVITED) {
        line(p, R_RACCEPT, e->handle, "Accept the invite");
        line(p, R_RDECLINE, e->handle, "Decline");
    } else if (e->flags & SB_RF_PRIVATE) {
        line(p, R_INFO, 0, "Private: by invite only");
    } else {
        line(p, R_JOIN, e->handle, "Play");
        s = add(p, R_INFO, 0);
        if (e->flags & SB_RF_PLAYING) ps(&s, "  Game on: watch, then play");
        else if (e->taken >= e->seats) ps(&s, "  Waits in line for next game");
        else { ps(&s, "  Takes an open seat - "); pnum(&s, (unsigned)(e->seats - e->taken)); ps(&s, " free"); }
        grey_last(p);
        line(p, R_JWATCH, e->handle, "Watch");
        line(p, R_INFO, 0, "  No seat: you see the game");
        grey_last(p);
    }
    line(p, R_BACK, 0, "Cancel");
}

static void join_rows(panel_t* p)
{
    const sb_room_entry_t* e = room_entry(p, p->sel_room);
    if (!e) { line(p, R_INFO, 0, "That room is gone"); line(p, R_BACK, 0, "Back"); return; }
    pb_t s = add(p, R_INFO, 0);
    ps(&s, "Game: ");
    ps(&s, e->game ? panel_title(p, e->game) : "none yet");
    s = add(p, R_INFO, 0);
    ps(&s, "Seats ");
    pnum(&s, e->taken);
    pc(&s, '/');
    pnum(&s, e->seats);
    if (e->n_idx) { s = add(p, R_INFO, 0); ps(&s, "In it:"); }      /* who is in it, a few names a row */
    for (int i = 0, rows = 1; i < e->n_idx; i++) {
        const sb_peer_t* q = e->idx[i] ? find_peer(p, e->idx[i]) : 0;
        const char* nm = e->idx[i] == 0 ? (p->me[0] ? p->me : "you") : q ? pname(q) : "PLAYER";
        if (s.n + 2 + (int)strlen(nm) > PANEL_ROW_W) {
            if (rows == 3) { ps(&s, " ..."); break; }
            s = add(p, R_INFO, 0);
            ps(&s, "      ");
            rows++;
        } else if (i) pc(&s, ',');
        pc(&s, ' ');
        ps(&s, nm);
    }
    if (lite(p)) {
        lite_join_rows(p, e);
        return;
    }
    if (e->flags & SB_RF_PLAYING) {
        line(p, R_INFO, 0, "Playing: join after the game");
    } else if (e->flags & SB_RF_INVITED) {
        line(p, R_RACCEPT, e->handle, "Accept the invite");
        line(p, R_RDECLINE, e->handle, "Decline");
    } else if (e->flags & SB_RF_PRIVATE) {
        line(p, R_INFO, 0, "Private: by invite only");
    } else {
        line(p, R_JOIN, e->handle, "Join");
        line(p, R_JWATCH, e->handle, "Join to watch");
    }
    line(p, R_BACK, 0, "Back");
}

/* Our games but the link test, in title order (a row never moves with who has what); the count. */
static int games_in_order(panel_t* p, int* order)
{
    int n = 0;
    for (int i = 0; i < p->games.n && n < SB_MAX_GAMES; i++) {
        if (!(p->games.game[i].flags & SB_GAME_HERE) || p->games.game[i].id == LINK_TEST) continue;
        int k = n++;
        while (k && strcmp(panel_title(p, p->games.game[order[k - 1]].id), panel_title(p, p->games.game[i].id)) > 0) {
            order[k] = order[k - 1];
            k--;
        }
        order[k] = i;
    }
    return n;
}

/* Grey: not everyone in the room has it. */
static void rgame_rows(panel_t* p)
{
    int order[SB_MAX_GAMES], n = games_in_order(p, order), grey = 0;
    for (int k = 0; k < n; k++) grey |= !(p->games.game[order[k]].flags & SB_GAME_PLAYABLE);
    line(p, R_INFO, 0, "The room's game");
    for (int k = 0; k < n; k++) {
        const sb_game_t* g = &p->games.game[order[k]];
        pb_t s = add(p, R_RPICK, g->id);
        ps(&s, g->id == p->room.game ? "> " : "  ");
        psn(&s, panel_title(p, g->id), 24);
        if (!(g->flags & SB_GAME_PLAYABLE)) grey_last(p);
    }
    if (grey) { line(p, R_INFO, 0, " Grey: not everyone has it"); grey_last(p); }
    line(p, R_BACK, 0, "Back");
}

static void member_rows(panel_t* p)
{
    const sb_member_t* m = member(p, p->sel_member);
    if (!m || !i_host(p)) { line(p, R_BACK, 0, "Back"); return; }
    char t[PANEL_ROW_W + 1];
    pb_t s;
    int used = used_seats(p), out = -1;
    if ((m->flags & SB_M_WANTS) && m->req < p->room.seats) {
        s = add(p, R_GIVE, m->idx);
        ps(&s, "Give P");
        pnum(&s, m->req + 1u);
        ps(&s, " to ");
        ps(&s, mname(p, m));
        line(p, R_IGNORE, m->idx, "Ignore the request");
    }
    for (int i = 0; i < p->room.seats; i++) {
        if (i == m->seat) continue;
        const sb_member_t* o = seated(p, i);
        if (i >= used) { if (!o && out < 0 && m->seat < used) out = i; continue; }
        pb(&s, t, sizeof(t));
        ps(&s, "Move to P");
        pnum(&s, (unsigned)i + 1);
        if (o) { ps(&s, " (swap with "); psn(&s, mname(p, o), 8); pc(&s, ')'); }
        line(p, R_MOVE, (uint32_t)i, t);
    }
    if (out >= 0) line(p, R_SITOUT, (uint32_t)out, "Sit out this game");
    if (m->seat != SB_SEAT_NONE) line(p, R_UNSEAT, 0, "Watch only");
    if (m->idx != 0) line(p, R_KICK, m->idx, "Remove from the room");
    line(p, R_BACK, 0, "Back");
}

/* Where a player is, for the invite list. */
static void player_where(panel_t* p, pb_t* s, const sb_peer_t* q)
{
    for (int i = 0; p->rooms_on && p->have_rooms && i < p->rooms.n; i++)
        for (int k = 0; k < p->rooms.room[i].n_idx; k++)
            if (p->rooms.room[i].idx[k] == q->idx) {
                ps(s, "In ");
                ps(s, room_host(p, &p->rooms.room[i]));
                ps(s, "'s room");
                return;
            }
    where_text(p, s, q);
}

static int free_player(const panel_t* p, const sb_peer_t* q)
{
    return (q->where == SB_W_MENU || q->where == SB_W_IDLE) && !in_a_room(p, q->idx);
}

static void invite_rows(panel_t* p)
{
    int n = 0, members = 0;
    line(p, R_INFO, 0, "Invite a player");
    for (int pass = 0; pass < 2; pass++)            /* players in no room and in no game first */
        for (int i = 0; p->have_st && i < p->st.n; i++) {
            const sb_peer_t* q = &p->st.peer[i];
            if (!listed(q) || q->where == SB_W_LOST) continue;
            if (member(p, q->idx)) { members += !pass; continue; }
            if (free_player(p, q) == pass) continue;
            int invited = 0;
            for (int k = 0; k < p->room.n; k++) invited |= p->room.row[k].idx == q->idx;
            pb_t s = add(p, invited ? R_INFO : R_INVITEE, q->idx);
            pc(&s, ' ');
            psn(&s, pname(q), 12);
            pto(&s, 14);
            if (invited) { ps(&s, "INVITED"); grey_last(p); }
            else player_where(p, &s, q);
            n++;
        }
    if (!n) line(p, R_INFO, 0, members ? " Everyone here is in your room" : " Nobody else here yet");
    line(p, R_BACK, 0, "Back");
}

static int have_game(const panel_t* p, uint32_t id)
{
    for (int i = 0; i < p->games.n; i++)
        if (p->games.game[i].id == id && (p->games.game[i].flags & SB_GAME_HERE)) return 1;
    return p->host->missing && !p->host->missing(p->host->user, id);
}

static int peers_here(const panel_t* p)
{
    int n = 0;
    for (int i = 0; p->have_st && i < p->st.n; i++) n += listed(&p->st.peer[i]);
    return n;
}

static void players_text(panel_t* p, pb_t* s)
{
    int all = peers_here(p);
    ps(s, "Players here: ");
    if (all) { ps(s, "you + "); pnum(s, (unsigned)all); }
    else ps(s, "just you");
}

/* The first screen with rooms: Create, the rooms, then a row each for the players, the games and the link test. */
static void home_rows(panel_t* p)
{
    if (!my_room(p)) line(p, R_CREATE, 0, "Create a room");
    room_list_rows(p);
    count_row(p, R_PLAYERS, "Players", (unsigned)peers_here(p));
    if (lite(p)) return;                        /* the game is this disc's */
    int order[SB_MAX_GAMES], n = games_in_order(p, order);
    const sb_peer_t* pt = partner(p);
    char label[24];
    pb_t s;
    pb(&s, label, sizeof(label));
    ps(&s, "Games");
    if (pt) {                                   /* the pair's list: the ones both can play */
        n = 0;
        for (int i = 0; i < p->games.n; i++) n += (p->games.game[i].flags & SB_GAME_PLAYABLE) != 0;
        ps(&s, " with ");
        ps(&s, pname(pt));
    }
    count_row(p, R_GAMES, label, (unsigned)n);
    if (have_game(p, LINK_TEST)) line(p, R_LINKTEST, 0, "Link test (no players needed)");
}

static void players_rows(panel_t* p)
{
    peer_rows(p);
    if (!peers_here(p)) { line(p, R_INFO, 0, " Nobody else here yet"); grey_last(p); }
    line(p, R_BACK, 0, "Back");
}

/* Our games: picked alone, one opens a room for it; in a room, the host's pick is the room's game. */
static void games_rows(panel_t* p)
{
    int mine = my_room(p), host = i_host(p), order[SB_MAX_GAMES], n = games_in_order(p, order), grey = 0;
    if (!mine && partner(p)) { game_rows(p); line(p, R_BACK, 0, "Back"); return; }     /* a 1:1 ask from an older client */
    line(p, R_INFO, 0, !mine ? "Your online games" : host ? "Pick the room's game" : "Games in this room");
    for (int k = 0; k < n; k++) {
        const sb_game_t* g = &p->games.game[order[k]];
        int on = mine ? 0 : players_on(p, g->id);
        pb_t s = add(p, !mine ? R_GAME : host ? R_RPICK : R_INFO, g->id);
        ps(&s, mine && g->id == p->room.game ? "> " : " ");
        psn(&s, panel_title(p, g->id), on ? 22 : 26);
        if (on) { pto(&s, 24); pnum(&s, (unsigned)on); ps(&s, " on it"); }
        if (mine && !(g->flags & SB_GAME_PLAYABLE)) { grey_last(p); grey = 1; }
    }
    if (!n) line(p, R_INFO, 0, p->host->no_games ? p->host->no_games : " None");
    else if (!mine) { line(p, R_INFO, 0, " Pick one to open a room for it"); grey_last(p); }
    if (grey) { line(p, R_INFO, 0, " Grey: not everyone has it"); grey_last(p); }
    line(p, R_BACK, 0, "Back");
}

static int more_count(const panel_t* p)
{
    return (p->host->can_rename != 0) + (p->host->rescan != 0) + (p->online && !lobby_off(p));
}

static void more_rows(panel_t* p)
{
    if (p->host->can_rename) line(p, R_RENAME, 0, "Change your name");
    if (p->host->rescan) line(p, R_RESCAN, 0, "Look for games again");
    if (p->online && !lobby_off(p)) line(p, R_OFFLINE, 0, "Go offline");
    line(p, R_BACK, 0, "Back");
}

static void caption(panel_t* p, const char* a, const char* b)
{
    pb_t s;
    pb(&s, p->caption, sizeof(p->caption));
    ps(&s, a);
    ps(&s, b);
}

/* ---- the cursor: it only stops on rows that do something (never a heading or an R_INFO line) ---- */

static int selectable(const panel_t* p, int i) { return i >= 0 && i < p->n && p->row[i].kind != R_INFO; }

static int find_row(const panel_t* p, int kind)
{
    for (int i = 0; i < p->n; i++)
        if (p->row[i].kind == kind) return i;
    return -1;
}

/* Rows a cursor must never land on by itself. */
static int risky(int kind)
{
    return kind == R_DCANCEL || kind == R_DGO || kind == R_RLEAVE || kind == R_ONLINE || kind == R_OFFLINE || kind == R_END ||
           kind == R_KICK || kind == R_RGAME || kind == R_RPRIV || kind == R_RDELAY;
}

static int seek(const panel_t* p, int i, int d)
{
    for (; i >= 0 && i < p->n; i += d)
        if (selectable(p, i)) return i;
    return -1;
}

/* The first row that does something harmless (a row that went away does not hand the cursor to Cancel). */
static void place_safe(panel_t* p)
{
    for (int i = 0; i < p->n; i++)
        if (selectable(p, i) && !risky(p->row[i].kind)) { p->sel = i; return; }
    p->sel = 0;
}

static void place(panel_t* p, int i)
{
    if (i >= p->n) i = p->n - 1;
    if (i < 0) i = 0;
    int s = seek(p, i, 1);
    if (s < 0) s = seek(p, i, -1);
    p->sel = s >= 0 ? s : i;
}

/* Rebuilds the screen's rows; the lobby keeps the cursor on the same row by kind and argument. */
static void build(panel_t* p)
{
    p->n = 0;
    switch (p->screen) {
    case PANEL_S_LOBBY:
        caption(p, "Online - ", p->me[0] ? p->me : "no name");
        lobby_rows(p);
        {
            int was = p->sel;
            p->sel = -1;
            for (int i = 0; i < p->n && p->sel < 0; i++)
                if (p->row[i].kind == p->want_kind &&
                    (p->row[i].arg == p->want_arg || (p->want_kind == R_GAME && !p->want_arg)))
                    p->sel = i;
            if (p->sel < 0 && (p->want_kind == R_CREATE || p->want_kind == R_ROOM || p->want_kind == R_ONLINE ||
                               p->want_kind == R_OFFLINE || find_row(p, R_ONLINE) >= 0)) {
                for (int i = 0; i < p->n && p->sel < 0; i++) {  /* the default: our room, else Create */
                    const sb_room_entry_t* e = p->row[i].kind == R_ROOM ? room_entry(p, (uint8_t)p->row[i].arg) : 0;
                    if (e && (e->flags & SB_RF_MINE)) p->sel = i;
                }
                if (p->sel < 0) p->sel = find_row(p, R_CREATE);
                if (p->sel < 0) p->sel = find_row(p, R_ONLINE);
                if (p->sel < 0) p->sel = find_row(p, R_GAME);
                if (p->sel < 0) place_safe(p);
            }
            if (p->sel < 0) p->sel = was;
        }
        break;
    case PANEL_S_PLAYER: {
        const sb_peer_t* q = find_peer(p, p->peer);
        caption(p, "Online - ", q ? pname(q) : "PLAYER");
        player_rows(p);
        break;
    }
    case PANEL_S_ASK:
        if (p->prompt == PANEL_P_INVITE) {
            const sb_room_entry_t* e = room_entry(p, p->prompt_arg);
            caption(p, e && e->host_name[0] ? e->host_name : "PLAYER", " invites you");
            pb_t s = add(p, R_INFO, 0);
            ps(&s, "To play ");
            ps(&s, e && e->game ? panel_title(p, e->game) : "(no game yet)");
            if (my_room(p)) {
                s = add(p, R_INFO, 0);
                ps(&s, "You'll leave ");
                if (i_host(p)) ps(&s, "your room");
                else { ps(&s, host_name(p)); ps(&s, "'s room"); }
            }
            line(p, R_RACCEPT, p->prompt_arg, "Accept");
            line(p, R_RDECLINE, p->prompt_arg, "Decline");
        } else if (p->prompt == PANEL_P_REQUEST) {
            const sb_member_t* m = member(p, p->prompt_arg);
            char t[24];
            pb_t s;
            pb(&s, t, sizeof(t));
            ps(&s, " wants P");
            pnum(&s, m && m->req != SB_SEAT_NONE ? m->req + 1u : 0);
            caption(p, m ? mname(p, m) : "PLAYER", t);
            line(p, R_GIVE, p->prompt_arg, "Give it");
            line(p, R_IGNORE, p->prompt_arg, "Ignore");
        } else if (p->prompt == PANEL_P_STUCK) {
            int n = not_loaded(p, 0);
            char t[24];
            pb_t s;
            pb(&s, t, sizeof(t));
            pnum(&s, (unsigned)n);
            ps(&s, n == 1 ? " player" : " players");
            caption(p, t, " did not load");
            not_loaded(p, "");
            line(p, R_DWAIT, 0, "Wait for them");
            line(p, R_DGO, 0, "Start without them");
            line(p, R_DCANCEL, 0, "Cancel the start");
        } else {
            const sb_peer_t* q = find_peer(p, p->ask_peer);
            caption(p, q ? pname(q) : "PLAYER", " wants to play");
            line(p, R_ACCEPT, p->ask_peer, "Accept");
            line(p, R_DECLINE, p->ask_peer, "Decline");
        }
        break;
    case PANEL_S_ROOM:
        caption(p, "Room - ", my_room(p) ? host_name(p) : "none");
        room_rows(p);
        break;
    case PANEL_S_RJOIN: {
        const sb_room_entry_t* e = room_entry(p, p->sel_room);
        caption(p, "Room - ", e && e->host_name[0] ? e->host_name : "PLAYER");
        join_rows(p);
        break;
    }
    case PANEL_S_RGAMES:
        caption(p, "Room - ", "pick a game");
        rgame_rows(p);
        break;
    case PANEL_S_MEMBER: {
        const sb_member_t* m = member(p, p->sel_member);
        caption(p, "Room - ", m ? mname(p, m) : "PLAYER");
        member_rows(p);
        break;
    }
    case PANEL_S_INVITE:
        caption(p, "Room - ", "invite");
        invite_rows(p);
        break;
    case PANEL_S_PLAYERS:
        caption(p, "Online - ", "players");
        players_rows(p);
        break;
    case PANEL_S_GAMES:
        caption(p, "Online - ", "games");
        games_rows(p);
        break;
    case PANEL_S_MORE:
        caption(p, "Online - ", "more");
        more_rows(p);
        break;
    case PANEL_S_CONFIRM:
        caption(p, p->cf_q, "");
        for (int k = 0; k < 2; k++)
            if (p->cf_info[k][0]) line(p, R_INFO, 0, p->cf_info[k]);
        line(p, R_CYES, 0, p->cf_yes);
        line(p, R_CNO, 0, "Cancel");
        break;
    case PANEL_S_NAME: {
        caption(p, "Change your name", "");
        line(p, R_INFO, 0, "Up/Down: a letter");
        line(p, R_INFO, 0, "Left/Right: next one");
        line(p, R_INFO, 0, "A: done  B: cancel");
        line(p, R_INFO, 0, "");
        pb_t s = add(p, R_INFO, 0);
        ps(&s, "   ");
        int len = (int)strlen(p->edit);
        for (int i = 0; i < 12 && (i < len || i <= p->edit_pos); i++) pc(&s, i < len && p->edit[i] != ' ' ? p->edit[i] : '_');
        s = add(p, R_INFO, 0);
        ps(&s, "   ");
        pto(&s, 3 + p->edit_pos);
        pc(&s, '^');
        break;
    }
    }
    place(p, p->sel);
    p->dirty = 1;
}

/* ---- screens ---- */

static void go(panel_t* p, int screen)
{
    if (p->depth < 4) {
        int k = p->depth++;
        p->stack[k] = p->screen;
        p->stack_sel[k] = p->sel;
        p->stack_kind[k] = p->sel >= 0 && p->sel < p->n ? p->row[p->sel].kind : -1;
        p->stack_arg[k] = p->sel >= 0 && p->sel < p->n ? p->row[p->sel].arg : 0;
    }
    if (screen == PANEL_S_ROOM && p->screen != PANEL_S_ROOM) p->expand = p->ldl = p->lmove = 0;
    p->screen = screen;
    p->sel = p->top = 0;
    build(p);
}

/* Back to the screen below, the cursor on the row it left (by what the row does: rows may have come and gone). */
static void back(panel_t* p)
{
    int sel = 0, kind = -1;
    uint32_t arg = 0;
    if (p->depth) {
        p->depth--;
        p->screen = p->stack[p->depth];
        sel = p->stack_sel[p->depth];
        kind = p->stack_kind[p->depth];
        arg = p->stack_arg[p->depth];
    } else p->screen = PANEL_S_LOBBY;
    p->sel = sel;
    p->top = 0;
    build(p);
    if (p->screen == PANEL_S_LOBBY || kind < 0) return;
    for (int i = 0; i < p->n; i++)
        if (p->row[i].kind == kind && p->row[i].arg == arg) { p->sel = i; return; }
    place_safe(p);
}

void panel_message(panel_t* p, const char* title, const char* msg)
{
    pb_t s;
    pb(&s, p->msg_title, sizeof(p->msg_title));
    ps(&s, title);
    pb(&s, p->msg, sizeof(p->msg));
    ps(&s, msg);
    if (p->screen != PANEL_S_MESSAGE) go(p, PANEL_S_MESSAGE);
    p->dirty = 1;
}

void panel_busy(panel_t* p, const char* cap)
{
    if (!cap) {
        p->loading = 0;
        while (p->screen == PANEL_S_BUSY) back(p);
        return;
    }
    caption(p, cap, "");
    if (p->screen != PANEL_S_BUSY) go(p, PANEL_S_BUSY);
    p->dirty = 1;
}

void panel_start_only(panel_t* p, int on)
{
    p->start_only = (uint8_t)(on ? 1 : 0);
    p->dirty = 1;
}

int panel_asking(const panel_t* p) { return p->screen == PANEL_S_ASK; }
uint32_t panel_loading(const panel_t* p) { return p->loading; }
const char* panel_name(const panel_t* p) { return p->edit; }

static void set_text(char* out, int size, const char* a, const char* b)
{
    pb_t s;
    pb(&s, out, size);
    if (a) ps(&s, a);
    if (b) ps(&s, b);
}

void panel_rename(panel_t* p)
{
    set_text(p->edit, sizeof(p->edit), p->me, 0);
#ifdef SB_FRONT_AETHER
    p->edit_pos = (uint8_t)strlen(p->edit);
    p->key = 10;
#else
    p->edit_pos = (uint8_t)(strlen(p->edit) < 12 ? strlen(p->edit) : 11);
#endif
    go(p, PANEL_S_NAME);
}

/* "question" with up to two info rows, then yes_label / Cancel; yes does row (kind, arg, arg2). */
static void confirm(panel_t* p, int kind, uint32_t arg, uint32_t arg2, const char* q, const char* info0, const char* info1,
                    const char* yes_label, int cancel_first)
{
    set_text(p->cf_q, sizeof(p->cf_q), q, 0);
    set_text(p->cf_yes, sizeof(p->cf_yes), yes_label, 0);
    set_text(p->cf_info[0], sizeof(p->cf_info[0]), info0, 0);
    set_text(p->cf_info[1], sizeof(p->cf_info[1]), info1, 0);
    p->cf_kind = (uint8_t)kind;
    p->cf_arg = arg;
    p->cf_arg2 = arg2;
    p->cf_cancel = (uint8_t)cancel_first;
    go(p, PANEL_S_CONFIRM);
    if (cancel_first) place(p, find_row(p, R_CNO));
}

static void loading(panel_t* p, uint32_t id)
{
    char cap[PANEL_CAPTION_MAX];
    pb_t s;
    pb(&s, cap, sizeof(cap));
    ps(&s, "Loading ");
    ps(&s, id == SB_PICK_LOBBY ? "the lobby" : panel_title(p, id));
    p->loading = id;
    p->put_in = 0;
    panel_busy(p, cap);
}

void panel_init(panel_t* p, const panel_host_t* host)
{
    memset(p, 0, sizeof(*p));
    p->host = host;
    p->want_kind = R_CREATE;
    build(p);
}

void panel_set_online(panel_t* p, int online, const char* status, const char* my_name)
{
    if (online && !p->online) p->opening = 2;     /* back on the call (a reset): straight to our room, if any */
    p->online = online;
    p->status = status;
    if (my_name) { memcpy(p->me, my_name, 12); p->me[12] = '\0'; }
    if (!online) {
        p->have_st = p->have_games = p->have_rooms = p->have_room = 0;
        p->page = 0;
        p->opening = 0;
        while (p->screen != PANEL_S_LOBBY && p->screen != PANEL_S_MESSAGE && p->screen != PANEL_S_BUSY && p->depth)
            back(p);
    }
    if (p->screen == PANEL_S_LOBBY) build(p);
    p->dirty = 1;
}

/* An ask pops up over whatever is up, once, until they ask again. */
static int ask_stands(const panel_t* p, uint8_t idx)
{
    const sb_peer_t* q = find_peer(p, idx);
    return p->online && q && (q->they_ready & SB_R_THEY_ASKED) && !(q->i_ready & SB_R_PARTNER);
}

static int prompt_stands(const panel_t* p)
{
    if (p->prompt == PANEL_P_INVITE) {
        const sb_room_entry_t* e = room_entry(p, p->prompt_arg);
        return p->online && e && (e->flags & SB_RF_INVITED);
    }
    if (p->prompt == PANEL_P_REQUEST) {
        const sb_member_t* m = member(p, p->prompt_arg);
        return p->online && i_host(p) && m && (m->flags & SB_M_WANTS);
    }
    if (p->prompt == PANEL_P_STUCK) return p->online && i_host(p) && p->room.phase == SB_PH_WAITING;
    return ask_stands(p, p->ask_peer);
}

static int can_prompt(const panel_t* p) { return p->screen != PANEL_S_ASK && p->screen != PANEL_S_BUSY; }

static void prompt(panel_t* p, int kind, uint8_t arg)
{
    p->prompt = (uint8_t)kind;
    p->prompt_arg = arg;
    go(p, PANEL_S_ASK);
}

static void raise_asks(panel_t* p)
{
    if (p->screen == PANEL_S_ASK && !prompt_stands(p)) back(p);
    if (lobby_off(p)) return;     /* nobody reaches us offline */
    for (int i = 0; p->have_st && i < p->st.n; i++) {
        const sb_peer_t* q = &p->st.peer[i];
        uint32_t bit = 1u << (q->idx & 31);
        if (!q->idx) continue;
        if (!ask_stands(p, q->idx)) { p->asked &= ~bit; continue; }
        if ((p->asked & bit) || !can_prompt(p)) continue;
        p->asked |= bit;
        p->ask_peer = q->idx;
        prompt(p, PANEL_P_ASK, q->idx);
    }
    for (int i = 0; p->rooms_on && p->have_rooms && i < p->rooms.n; i++) {
        const sb_room_entry_t* e = &p->rooms.room[i];
        uint32_t bit = 1u << (e->handle & 31);
        if (!(e->flags & SB_RF_INVITED)) { p->invited &= ~bit; continue; }
        if ((p->invited & bit) || !can_prompt(p)) continue;
        p->invited |= bit;
        prompt(p, PANEL_P_INVITE, e->handle);
    }
    if (i_host(p) && p->room.phase == SB_PH_WAITING) {
        if (!p->stuck_asked && can_prompt(p)) { p->stuck_asked = 1; prompt(p, PANEL_P_STUCK, 0); }
    } else {
        p->stuck_asked = 0;
    }
    for (int i = 0; i_host(p) && i < p->room.n; i++) {
        const sb_member_t* m = &p->room.row[i];
        uint32_t bit = 1u << (m->idx & 31);
        if (m->seat == SB_SEAT_INVITED) continue;
        if (!(m->flags & SB_M_WANTS)) { p->requested &= ~bit; continue; }
        if ((p->requested & bit) || !can_prompt(p)) continue;
        p->requested |= bit;
        prompt(p, PANEL_P_REQUEST, m->idx);
    }
}

static int room_screen(int screen)
{
    return screen == PANEL_S_ROOM || screen == PANEL_S_RGAMES || screen == PANEL_S_MEMBER || screen == PANEL_S_INVITE;
}

static void poll_rooms(panel_t* p)
{
    p->rooms_on = (sbc_helper_caps & SB_CAP_ROOMS) != 0;
    if (!p->rooms_on) { p->have_rooms = p->have_room = 0; return; }
    if (!p->have_rooms || sbc_rooms_gen != p->rooms.gen) {
        sb_rooms_t r;
        if (sbc_rooms(&r)) { p->rooms = r; p->have_rooms = 1; p->dirty = 1; }
    }
    if (!p->have_room || sbc_room_gen != p->room.gen) {
        sb_room_t r;
        if (sbc_room(&r)) { p->room = r; p->have_room = 1; p->dirty = 1; }
    }
    if (!p->have_room) return;
    if (p->opening && p->room.handle) {
        p->opening = 0;
        if (p->screen != PANEL_S_ROOM && p->screen != PANEL_S_ASK) go(p, PANEL_S_ROOM);
    } else if (p->opening == 2) {
        p->opening = 0;                     /* booted outside a room: nothing to open */
    } else if (p->opening && p->room.note) {
        p->opening = 0;
        panel_message(p, "Online", p->room.note == SB_E_PRIVATE ? "That room is by invite only." :
                                   p->room.note == SB_E_PLAYING ? "That room is playing. Join after the game." :
                                   p->room.note == SB_E_STARTING ? "That room is starting a game. Join after it." :
                                   p->room.note == SB_E_FULL ? "That room is full." : "The host did not take it.");
    }
    if (!p->room.handle && room_screen(p->screen)) {
        while (p->depth && p->screen != PANEL_S_LOBBY) back(p);
    }
}

int panel_poll(panel_t* p)
{
    int who = p->follow ? p->follow : row_member(p, p->sel) == 1 ? 1 : 0;   /* our own row follows us */
    sb_state_t now = p->st;
    uint8_t next = 0;
    int r, pages = 0;
    p->page = 0;
    do {
        r = sbc_poll_menu(&now, &p->start, &p->load, p->page, p->touched != 0, &next);
        if (r) p->touched = 0;
        if (r != 1) break;
        p->page = next;
    } while (p->page && ++pages < SB_MAX_PEERS);
    if (r != 1) return r;
    if (!p->have_st || memcmp(&now, &p->st, sizeof(now))) p->dirty = 1;
    p->st = now;
    p->have_st = 1;
    if (!p->have_games || p->st.games_gen != p->games.gen || (p->games.flags & SB_F_GAMES_BUSY)) {
        sb_games_t g;
        if (sbc_games(&g)) {
            p->games = g;
            p->have_games = 1;
            p->dirty = 1;
        }
    }
    poll_rooms(p);
    learn_titles(p);
    if (p->start_only) {
        if (start_over(p)) p->start_only = 2;
        return 1;
    }
    if (!p->host->loads_discs && (partner(p) || my_room(p)) && p->st.want && (p->st.want_flags & 1) &&
        p->st.want != p->loaded && p->screen != PANEL_S_BUSY) {
        p->loaded = p->st.want;          /* the partner's pick: the helper is loading it here */
        loading(p, p->st.want);
    }
    raise_asks(p);
    if (p->screen == PANEL_S_LOBBY || p->screen == PANEL_S_PLAYER || p->screen == PANEL_S_ASK ||
        p->screen == PANEL_S_RJOIN || p->screen == PANEL_S_PLAYERS || p->screen == PANEL_S_GAMES ||
        p->screen == PANEL_S_MORE || room_screen(p->screen)) {
        int sel = p->sel, kind = sel < p->n ? p->row[sel].kind : -1;
        uint32_t arg = sel < p->n ? p->row[sel].arg : 0;
        build(p);
        if (p->screen != PANEL_S_LOBBY) {   /* the cursor stays on its row (a member we moved: on them) */
            int at = -1;
            for (int i = 0; i < p->n && at < 0; i++)
                if (p->row[i].kind == kind && p->row[i].arg == arg) at = i;
            if (who && (at < 0 || row_member(p, at) != who))
                for (int i = 0; i < p->n; i++)
                    if (row_member(p, i) == who) { at = i; break; }
            if (at >= 0) place(p, at);
            else if (selectable(p, sel < p->n ? sel : p->n - 1) && !risky(p->row[sel < p->n ? sel : p->n - 1].kind))
                p->sel = sel < p->n ? sel : p->n - 1;      /* a row that went: where it was, if harmless */
            else place_safe(p);
        }
    }
    return 1;
}

/* ---- input ---- */

/* panel_start_only: A+B+C+Start cancels the start for everyone (the host) or leaves the room; then back to the menu. */
static int start_only_input(panel_t* p, unsigned pressed)
{
    if (pressed) p->touched = 1;
    if (p->start_only == 1 && (pressed & PANEL_QUIT)) {
        (void)sbc_room_do(i_host(p) ? SB_RO_END : SB_RO_LEAVE, 0, 0);
        p->start_only = 2;
    }
    if (p->start_only != 2) return PANEL_EV_NONE;
    p->start_only = 0;
    p->dirty = 1;
    return PANEL_EV_RETURN;
}

static int helper_refused(panel_t* p)
{
    panel_message(p, "Online", "The helper did not take it.");
    return PANEL_EV_POLL;
}

static int room_do(panel_t* p, uint8_t op, uint8_t a, uint32_t b);

static int pick(panel_t* p, uint32_t id)
{
    char msg[64];
    pb_t s;
    pb(&s, msg, sizeof(msg));
    const sb_peer_t* pt = partner(p);
    int found;
    uint8_t fl = game_flags(p, id, &found);
    if (pt && !(fl & SB_GAME_PLAYABLE)) {
        ps(&s, panel_title(p, id));
        ps(&s, ": ");
        ps(&s, found && why_text(fl) ? why_text(fl) : "not in the list");
        pc(&s, '.');
        panel_message(p, "Can't play that together", msg);
        return PANEL_EV_NONE;
    }
    const char* why = p->host->missing ? p->host->missing(p->host->user, id) : 0;
    if (why) { panel_message(p, "Online", why); return PANEL_EV_NONE; }
    if (!pt && p->rooms_on && !my_room(p) && id != LINK_TEST) {     /* alone: open a room for it and wait there */
        if (room_do(p, SB_RO_CREATE, 0, 0) >= 0 && room_do(p, SB_RO_GAME, 0, id) >= 0) p->opening = 1;
        return PANEL_EV_POLL;
    }
    int r = sbc_pick(id);
    if (r < 0) {
        panel_message(p, "Online", sbc_error == SB_E_NOT_PLAYABLE ? "You can't both play that game." :
                                   sbc_error == SB_E_LAUNCH ? "The helper could not load it." :
                                                              "The helper did not take the pick.");
        return PANEL_EV_POLL;
    }
    if (r == 1) { loading(p, id); return PANEL_EV_LOADING; }
    if (r == 0) {
        p->put_in = id;
        ps(&s, "Put in ");
        ps(&s, panel_title(p, id));
        pc(&s, '.');
        panel_message(p, "Online", msg);
    }
    return PANEL_EV_POLL;           /* 3: the LOAD the helper answers with; 2: the start follows */
}

static int room_do(panel_t* p, uint8_t op, uint8_t a, uint32_t b)
{
    int r = sbc_room_do(op, a, b);
    if (r >= 0) return r;
    panel_message(p, "Online", sbc_error == SB_E_NOT_HOST ? "Only the host can do that." :
                               sbc_error == SB_E_NO_GAME ? "Pick the room's game first." :
                               sbc_error == SB_E_NOBODY ? "Not enough players have that game." :
                               sbc_error == SB_E_PLAYING ? "Not while the room is playing." :
                               sbc_error == SB_E_STARTING ? "The game is starting. Cancel the start first." :
                               sbc_error == SB_E_PRIVATE ? "That room is by invite only." :
                               sbc_error == SB_E_SEAT ? "That seat is taken." : "The helper did not take it.");
    return -1;
}

static int s_confirmed;              /* select_row runs a row the player already confirmed */

static int room_select(panel_t* p, const panel_row_t* r)
{
    char msg[64];
    pb_t s;
    pb(&s, msg, sizeof(msg));
    int was = p->screen, got;
    switch (r->kind) {
    case R_ROOM: {
        const sb_room_entry_t* e = room_entry(p, (uint8_t)r->arg);
        if (e && (e->flags & SB_RF_MINE)) go(p, PANEL_S_ROOM);
        else { p->sel_room = (uint8_t)r->arg; go(p, PANEL_S_RJOIN); }
        return PANEL_EV_NONE;
    }
    case R_CREATE:
        if (room_do(p, SB_RO_CREATE, 0, 0) >= 0 && (!lite(p) || room_do(p, SB_RO_GAME, 0, p->host->only_game) >= 0))
            p->opening = 1;
        return PANEL_EV_POLL;
    case R_RGAME:
        if (i_host(p)) go(p, PANEL_S_RGAMES);
        return PANEL_EV_NONE;
    case R_RPRIV:
        if (i_host(p)) (void)room_do(p, SB_RO_PRIVATE, !(p->room.flags & SB_RF_PRIVATE), 0);
        return PANEL_EV_POLL;
    case R_RDELAY:
        if (i_host(p) && p->room.dmode < SB_DM_COUNT)
            (void)room_do(p, SB_RO_DELAY, (uint8_t)((p->room.dmode + 1) % SB_DM_COUNT), 0);
        return PANEL_EV_POLL;
    case R_SEAT: {
        const sb_member_t* m = seated(p, (int)r->arg);
        if (i_host(p) && m) { p->sel_member = m->idx; go(p, PANEL_S_MEMBER); return PANEL_EV_NONE; }
        if (!m && !s_confirmed && (int)r->arg >= used_seats(p)) {     /* a seat that sits out: asked first */
            char q[24], info[PANEL_ROW_W + 1];
            pb(&s, q, sizeof(q));
            ps(&s, "Move to P");
            pnum(&s, r->arg + 1u);
            pc(&s, '?');
            pb(&s, info, sizeof(info));
            ps(&s, "P");
            pnum(&s, r->arg + 1u);
            ps(&s, " sits out: no game for you");
            confirm(p, R_SEAT, r->arg, 0, q, info, 0, "Move here", 0);
            return PANEL_EV_NONE;
        }
        if (!m) { p->follow = 1; (void)room_do(p, SB_RO_SEAT, (uint8_t)r->arg, 0); return PANEL_EV_POLL; }
        if (m->idx == 0) return PANEL_EV_NONE;
        (void)room_do(p, SB_RO_REQUEST, (uint8_t)r->arg, 0);     /* the room's status row says so */
        return PANEL_EV_POLL;
    }
    case R_MEMBER:
        if (i_host(p)) { p->sel_member = (uint8_t)r->arg; go(p, PANEL_S_MEMBER); }
        return PANEL_EV_NONE;
    case R_START:
        (void)room_do(p, SB_RO_START, 0, 0);
        return PANEL_EV_POLL;
    case R_RINVITE:
        go(p, PANEL_S_INVITE);
        return PANEL_EV_NONE;
    case R_WATCH:
        p->follow = 1;
        (void)room_do(p, SB_RO_SEAT, SB_SEAT_NONE, 0);
        return PANEL_EV_POLL;
    case R_RLEAVE:
        if (!s_confirmed && i_host(p) && p->room.n > 1) {
            confirm(p, R_RLEAVE, 0, 0, "Leave your room?", "Another player becomes the host", 0, "Leave the room", 1);
            return PANEL_EV_NONE;
        }
        (void)room_do(p, SB_RO_LEAVE, 0, 0);
        while (p->depth && p->screen != PANEL_S_LOBBY) back(p);
        p->want_kind = R_CREATE;
        p->want_arg = 0;
        return PANEL_EV_POLL;
    case R_OPEN:
        p->expand = !p->expand;
        build(p);
        if (p->expand)
            for (int i = 0; i < p->n; i++)
                if (p->row[i].kind == R_SEAT && !seated(p, (int)p->row[i].arg)) { p->sel = i; break; }
        if (!p->expand) place(p, find_row(p, R_OPEN) >= 0 ? find_row(p, R_OPEN) : find_row(p, R_SEAT));
        return PANEL_EV_NONE;
    case R_TAKE:
        for (int i = 0; i < used_seats(p); i++)
            if (!seated(p, i)) { p->follow = 1; (void)room_do(p, SB_RO_SEAT, (uint8_t)i, 0); break; }
        return PANEL_EV_POLL;
    case R_SEATOWN:
        p->follow = (uint8_t)((r->arg >> 8) + 1);
        (void)room_do(p, SB_RO_SEAT, (uint8_t)(r->arg & 0xFF), r->arg >> 8);
        return PANEL_EV_POLL;
    case R_END:
        if (!s_confirmed) {
            confirm(p, R_END, 0, 0, "End the game for everyone?", "Everyone goes back to the room", 0, "End the game", 1);
            return PANEL_EV_NONE;
        }
        (void)room_do(p, SB_RO_END, 0, 0);
        return PANEL_EV_POLL;
    case R_KICK:
        if (!s_confirmed) {
            const sb_member_t* m = member(p, (uint8_t)r->arg);
            char q[40];
            set_text(q, sizeof(q) - 1, "Remove ", m ? mname(p, m) : "them");
            strcat(q, "?");
            confirm(p, R_KICK, r->arg, 0, q, "They can join again later", 0, "Remove", 1);
            return PANEL_EV_NONE;
        }
        back(p);
        (void)room_do(p, SB_RO_KICK, (uint8_t)r->arg, 0);
        return PANEL_EV_POLL;
    case R_SITOUT:
        if (!s_confirmed && p->sel_member == 0) {
            confirm(p, R_SITOUT, r->arg, 0, "Sit out this game?", "You stay in the room and", "do not play", "Sit out", 1);
            return PANEL_EV_NONE;
        }
        back(p);
        p->follow = (uint8_t)(p->sel_member + 1);
        (void)room_do(p, SB_RO_SEAT, (uint8_t)r->arg, p->sel_member);
        return PANEL_EV_POLL;
    case R_JOIN:
    case R_JWATCH: {
        const sb_room_entry_t* e = room_entry(p, (uint8_t)r->arg);
        int line_up = lite(p) && r->kind == R_JOIN && e && ((e->flags & SB_RF_PLAYING) || e->taken >= e->seats);
        back(p);
        if (room_do(p, SB_RO_JOIN, (uint8_t)r->arg, r->kind == R_JWATCH) >= 0) {
            p->opening = 1;
            if (line_up) (void)room_do(p, SB_RO_WAIT, 0, 0);    /* Aether's Play on a full or playing room */
        }
        return PANEL_EV_POLL;
    }
    case R_RACCEPT:
    case R_RDECLINE:
        back(p);
        got = room_do(p, SB_RO_ANSWER, (uint8_t)r->arg, r->kind == R_RACCEPT);
        if (got >= 0 && r->kind == R_RACCEPT) p->opening = 1;
        return got >= 0 && r->kind == R_RACCEPT && was == PANEL_S_ASK ? PANEL_EV_ACCEPTED : PANEL_EV_POLL;
    case R_INVITEE: {
        const sb_peer_t* q = find_peer(p, (uint8_t)r->arg);
        int had = my_room(p);
        back(p);
        got = room_do(p, SB_RO_INVITE, (uint8_t)r->arg, 0);
        if (got == 0 && !had)                       /* the new room opens over the first screen */
            while (p->depth && p->screen != PANEL_S_LOBBY) back(p);
        if (got == 1) {                 /* their screen shows no rooms: a 1:1 ask instead */
            ps(&s, "Asked ");
            ps(&s, q ? pname(q) : "them");
            ps(&s, " to play.");
            panel_message(p, "Online", msg);
        } else if (got == 0 && !had) {
            p->opening = 1;
        }
        return PANEL_EV_POLL;
    }
    case R_RPICK:
        back(p);
        got = room_do(p, SB_RO_GAME, 0, r->arg);
        if (was == PANEL_S_GAMES && got >= 0) go(p, PANEL_S_ROOM);
        if (got > 0) {
            pnum(&s, (unsigned)got);
            ps(&s, got == 1 ? " player doesn't have " : " players don't have ");
            ps(&s, panel_title(p, r->arg));
            ps(&s, ". They won't be in it.");
            panel_message(p, "Not everyone has it", msg);
        }
        return PANEL_EV_POLL;
    case R_MOVE:
    case R_UNSEAT:
        back(p);
        p->follow = (uint8_t)(p->sel_member + 1);
        (void)room_do(p, SB_RO_SEAT, r->kind == R_MOVE ? (uint8_t)r->arg : SB_SEAT_NONE, p->sel_member);
        return PANEL_EV_POLL;
    case R_GIVE:
    case R_IGNORE:
        if (was == PANEL_S_MEMBER || was == PANEL_S_ASK) back(p);
        (void)room_do(p, SB_RO_GRANT, (uint8_t)r->arg, r->kind == R_GIVE);
        return PANEL_EV_POLL;
    case R_DGO:
    case R_DWAIT:
    case R_DCANCEL:
        if (was == PANEL_S_ASK) back(p);
        (void)room_do(p, SB_RO_DECIDE, r->kind == R_DGO ? SB_DEC_GO : r->kind == R_DWAIT ? SB_DEC_WAIT : SB_DEC_CANCEL, 0);
        return PANEL_EV_POLL;
    }
    return PANEL_EV_NONE;
}

/* ---- a Lite room's buttons: Aether's onui.c (press_room, room_acts, room_act, om_onui_room_nav) ---- */

static int lrow(const panel_t* p, int kind, uint32_t arg)
{
    for (int i = 0; i < p->n; i++)
        if (p->row[i].kind == kind && p->row[i].arg == arg) return i;
    return -1;
}

static int lfirst_place(const panel_t* p)
{
    for (int i = 0; i < p->n; i++)
        if (p->row[i].kind == R_MEMBER || p->row[i].kind == R_LINV) return i;
    return -1;
}

static int lplace_row(const panel_t* p, int i) { return i >= 0 && i < p->n && (p->row[i].kind == R_MEMBER || p->row[i].kind == R_LINV); }

/* The row the d-pad moves to from the cursor's, or -1: the seats in Aether's grid (two columns past five seats). */
static int lite_nav(const panel_t* p, unsigned pk)
{
    const panel_row_t* r = &p->row[p->sel];
    int st = lseats(p), cols = st > 5 ? 2 : 1, x = (int)r->arg, host = i_host(p);
    int last = lrow(p, R_SEAT, (uint32_t)(st ? st - 1 : 0)), wait = find_row(p, R_LWAIT), first = lfirst_place(p);
    int priv = find_row(p, R_RPRIV), delay = find_row(p, R_RDELAY), top = delay >= 0 ? delay : priv;
    int below = wait >= 0 ? wait : first;
    switch (r->kind) {
    case R_RPRIV:
        return (pk & PANEL_DOWN) ? (delay >= 0 ? delay : lrow(p, R_SEAT, 0)) : -1;
    case R_RDELAY:
        return (pk & PANEL_UP) ? priv : (pk & PANEL_DOWN) ? lrow(p, R_SEAT, 0) : -1;
    case R_LWAIT:
        if ((pk & PANEL_UP) && host) return top;
        if (pk & PANEL_DOWN) return first;
        return (pk & PANEL_LEFT) ? last : -1;
    case R_SEAT:
        if (pk & PANEL_UP) return x >= cols ? lrow(p, R_SEAT, (uint32_t)(x - cols)) : host ? top : -1;
        if (pk & PANEL_DOWN) return x + cols < st ? lrow(p, R_SEAT, (uint32_t)(x + cols)) : below;
        if ((pk & PANEL_LEFT) && cols == 2 && (x & 1)) return lrow(p, R_SEAT, (uint32_t)(x - 1));
        if ((pk & PANEL_RIGHT) && cols == 2 && !(x & 1) && x + 1 < st) return lrow(p, R_SEAT, (uint32_t)(x + 1));
        return (pk & PANEL_RIGHT) ? below : -1;
    }
    if (!lplace_row(p, p->sel)) return -1;
    if ((pk & PANEL_UP) && p->sel == first) return wait >= 0 ? wait : last;
    if (pk & (PANEL_UP | PANEL_LEFT)) return p->sel > first ? p->sel - 1 : last;
    if ((pk & (PANEL_DOWN | PANEL_RIGHT)) && lplace_row(p, p->sel + 1)) return p->sel + 1;
    return -1;
}

static int lite_act(panel_t* p, int a)
{
    p->ldl = PANEL_LDL_NONE;
    p->dirty = 1;
    switch (a) {
    case LA_TAKE: (void)room_do(p, SB_RO_SEAT, p->lact_seat, 0); break;
    case LA_WATCH: (void)room_do(p, SB_RO_SEAT, SB_SEAT_NONE, 0); break;
    case LA_WAIT:
    case LA_UNWAIT:
        p->follow = 1;                                   /* into the line or out of it: the cursor follows us */
        (void)room_do(p, a == LA_WAIT ? SB_RO_WAIT : SB_RO_UNWAIT, 0, 0);
        break;
    case LA_MOVE: p->lmove = (uint8_t)(p->lact_idx + 1); build(p); return PANEL_EV_NONE;
    case LA_BENCH: (void)room_do(p, SB_RO_SEAT, SB_SEAT_NONE, p->lact_idx); break;
    case LA_KICK: (void)room_do(p, SB_RO_KICK, p->lact_idx, 0); break;
    case LA_CARD: p->peer = p->lact_idx; go(p, PANEL_S_PLAYER); return PANEL_EV_NONE;
    }
    return PANEL_EV_POLL;
}

/* A on a place: its actions; one is done at once, more open the popup. */
static int lite_acts(panel_t* p)
{
    const panel_row_t* r = &p->row[p->sel];
    const sb_member_t* x = r->kind == R_SEAT ? seated(p, (int)r->arg) : r->kind == R_MEMBER ? member(p, (uint8_t)r->arg) :
                           r->kind == R_LINV ? invitee(p, (uint8_t)r->arg) : 0;
    int n = 0, host = i_host(p);
    if (p->lmove) {                                      /* "Move to a seat": this seat, if it is open */
        uint8_t who = (uint8_t)(p->lmove - 1), seat = (uint8_t)r->arg;
        int open = r->kind == R_SEAT && !x;
        p->lmove = 0;
        build(p);
        if (!open) return PANEL_EV_NONE;
        p->follow = (uint8_t)(who + 1);
        (void)room_do(p, SB_RO_SEAT, seat, who);
        return PANEL_EV_POLL;
    }
    if (!x) { if (r->kind == R_SEAT) p->lact[n++] = LA_TAKE; }
    else if (x->idx == 0 && lplayer(x)) p->lact[n++] = LA_WATCH;
    else if (x->idx == 0) p->lact[n++] = x->line ? LA_UNWAIT : LA_WAIT;
    else {
        if (host && lplayer(x)) { p->lact[n++] = LA_MOVE; p->lact[n++] = LA_BENCH; }
        if (host && x->seat != SB_SEAT_INVITED) p->lact[n++] = LA_KICK;
        p->lact[n++] = LA_CARD;
    }
    if (!n) return PANEL_EV_NONE;
    p->n_lact = (uint8_t)n;
    p->lact_idx = x ? x->idx : 0;
    p->lact_seat = r->kind == R_SEAT ? (uint8_t)r->arg : SB_SEAT_NONE;
    if (n == 1) return lite_act(p, p->lact[0]);
    p->ldl = PANEL_LDL_ACTS;
    p->ldl_sel = 0;
    p->dirty = 1;
    return PANEL_EV_NONE;
}

static int lite_leave(panel_t* p)
{
    p->ldl = PANEL_LDL_NONE;
    (void)room_do(p, SB_RO_LEAVE, 0, 0);
    while (p->depth && p->screen != PANEL_S_LOBBY) back(p);
    p->want_kind = R_CREATE;
    p->want_arg = 0;
    build(p);
    return PANEL_EV_POLL;
}

static int lite_input(panel_t* p, unsigned pk)
{
    const panel_row_t* r = &p->row[p->sel];
    p->dirty = 1;
    if (counting(p)) {                                   /* the start's countdown: B cancels it, or leaves */
        if (!(pk & PANEL_B)) return PANEL_EV_NONE;
        if (i_host(p)) { (void)room_do(p, SB_RO_DECIDE, SB_DEC_CANCEL, 0); return PANEL_EV_POLL; }
        p->ldl = PANEL_LDL_LEAVE;
        p->ldl_sel = 1;
        return PANEL_EV_NONE;
    }
    if (p->ldl == PANEL_LDL_LEAVE) {                     /* Leave / Stay */
        if (pk & (PANEL_LEFT | PANEL_RIGHT)) p->ldl_sel ^= 1;
        if (pk & PANEL_B) p->ldl = PANEL_LDL_NONE;
        else if ((pk & PANEL_A) && !p->ldl_sel) return lite_leave(p);
        else if (pk & PANEL_A) p->ldl = PANEL_LDL_NONE;
        return PANEL_EV_NONE;
    }
    if (p->ldl == PANEL_LDL_ACTS) {
        if (pk & PANEL_UP) p->ldl_sel = (uint8_t)(p->ldl_sel ? p->ldl_sel - 1 : p->n_lact - 1);
        if (pk & PANEL_DOWN) p->ldl_sel = (uint8_t)(p->ldl_sel + 1 < p->n_lact ? p->ldl_sel + 1 : 0);
        if (pk & PANEL_B) p->ldl = PANEL_LDL_NONE;
        else if (pk & PANEL_A) return lite_act(p, p->lact[p->ldl_sel]);
        return PANEL_EV_NONE;
    }
    if ((pk & PANEL_B) && p->lmove) { p->lmove = 0; build(p); return PANEL_EV_NONE; }
    if (pk & (PANEL_UP | PANEL_DOWN | PANEL_LEFT | PANEL_RIGHT)) {
        int to = lite_nav(p, pk);
        if (to >= 0 && to < p->n) p->sel = to;
        return PANEL_EV_NONE;
    }
    if (i_host(p) && !p->lmove && (r->kind == R_RPRIV || r->kind == R_RDELAY) && (pk & PANEL_A)) {
        panel_row_t c = *r;
        return room_select(p, &c);
    }
    if (r->kind == R_LWAIT && !p->lmove && (pk & PANEL_A)) {   /* the waiting area's button: the cursor stays on it */
        const char* w = lwait_label(p);
        if (!w) return PANEL_EV_NONE;
        (void)room_do(p, *w == 'W' ? SB_RO_SEAT : *w == 'J' ? SB_RO_WAIT : SB_RO_UNWAIT, *w == 'W' ? SB_SEAT_NONE : 0, 0);
        return PANEL_EV_POLL;
    }
    if (pk & PANEL_B) { p->ldl = PANEL_LDL_LEAVE; p->ldl_sel = 1; return PANEL_EV_NONE; }
    if (pk & PANEL_A) return lite_acts(p);
    const sb_member_t* me = member(p, 0);
    if ((pk & PANEL_Y) && me && lready_on(p)) {
        (void)room_do(p, me->ready ? SB_RO_UNREADY : SB_RO_READY, 0, 0);
        return PANEL_EV_POLL;
    }
    if (!i_host(p)) return PANEL_EV_NONE;
    if (pk & PANEL_X) { go(p, PANEL_S_INVITE); return PANEL_EV_NONE; }
    if ((pk & PANEL_START) && lstartable(p)) { (void)room_do(p, SB_RO_START, 0, 0); return PANEL_EV_POLL; }
    return PANEL_EV_NONE;
}

static int select_row(panel_t* p, const panel_row_t* r)
{
    if (r->kind == R_CYES) {
        panel_row_t c;
        memset(&c, 0, sizeof(c));
        c.kind = p->cf_kind;
        c.arg = p->cf_arg;
        back(p);
        s_confirmed = 1;
        int ev = select_row(p, &c);
        s_confirmed = 0;
        return ev;
    }
    if (r->kind == R_CNO) {
        int kind = p->cf_kind;
        back(p);
        if (kind == R_SITOUT && p->screen == PANEL_S_MEMBER) back(p);     /* asked from the seat menu: the room */
        return PANEL_EV_NONE;
    }
    if (r->kind >= R_ROOM) return room_select(p, r);
    switch (r->kind) {
    case R_PEER:
        p->peer = (uint8_t)r->arg;
        go(p, PANEL_S_PLAYER);
        return PANEL_EV_NONE;
    case R_GAME:
        if (p->screen == PANEL_S_GAMES) back(p);    /* the room it opens sits over the first screen */
        return pick(p, r->arg);
    case R_LINKTEST:
        return pick(p, LINK_TEST);
    case R_PLAYERS:
        go(p, PANEL_S_PLAYERS);
        return PANEL_EV_NONE;
    case R_GAMES:
        go(p, PANEL_S_GAMES);
        return PANEL_EV_NONE;
    case R_MORE:
        go(p, PANEL_S_MORE);
        return PANEL_EV_NONE;
    case R_ONLINE:
    case R_OFFLINE: {
        int on = r->kind == R_ONLINE;
        if (!on && !s_confirmed) {
            confirm(p, R_OFFLINE, 0, 0, "Go offline?", "You leave the lobby", my_room(p) ? "and your room" : 0,
                    "Go offline", 1);
            return PANEL_EV_NONE;
        }
        while (p->depth && p->screen != PANEL_S_LOBBY) back(p);
        p->want_kind = on ? R_CREATE : R_ONLINE;
        p->want_arg = 0;
        build(p);
        return sbc_online(on) ? PANEL_EV_POLL : helper_refused(p);
    }
    case R_RESCAN:
        if (!p->host->rescan(p->host->user)) panel_message(p, "Online", "The helper did not take the game list.");
        return PANEL_EV_POLL;
    case R_CALL:
        return PANEL_EV_CALL;
    case R_DIAL:
        p->offline_pick = (uint8_t)r->arg;
        return PANEL_EV_OFFLINE;
    case R_LEAVE:
        return PANEL_EV_LEAVE;
    case R_EXIT:
        return PANEL_EV_EXIT;
    case R_RENAME:
        if (p->host->can_rename != 2) return PANEL_EV_RENAME;
        panel_rename(p);
        return PANEL_EV_NONE;
    case R_LOBBY:
        if (sbc_pick(SB_PICK_LOBBY) != 1) {
            panel_message(p, "Online", "The helper could not load the lobby.");
            return PANEL_EV_POLL;
        }
        loading(p, SB_PICK_LOBBY);
        return PANEL_EV_LOADING;
    case R_ACCEPT:
    case R_DECLINE: {
        int yes = r->kind == R_ACCEPT, was = p->screen;
        uint8_t idx = (uint8_t)r->arg;
        back(p);
        if (!sbc_answer(idx, yes)) return helper_refused(p);
        return yes && was == PANEL_S_ASK ? PANEL_EV_ACCEPTED : PANEL_EV_POLL;
    }
    case R_ASK:
        back(p);
        return sbc_ask((uint8_t)r->arg) ? PANEL_EV_POLL : helper_refused(p);
    case R_UNASK:
        back(p);
        return sbc_unready() ? PANEL_EV_POLL : helper_refused(p);
    case R_BACK:
        back(p);
        return PANEL_EV_NONE;
    }
    return PANEL_EV_NONE;
}

#ifdef SB_FRONT_AETHER
/* ---- the name keyboard: Aether's (menu/src/onui.c key_move, press_name) ---- */

const char panel_keys[] = "1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ_";
static const uint8_t k_row0[5] = { 0, 10, 20, 30, PANEL_KEY_LT };

static int name_valid(const char* s)
{
    int i = 0;
    for (; s[i]; i++)
        if (i >= 12 || !((s[i] >= 'A' && s[i] <= 'Z') || (s[i] >= '0' && s[i] <= '9') || s[i] == '_')) return 0;
    return i > 0;
}

/* the d-pad over the rows (no wrap); < > under 1 2, Delete under 3-6, Done under 7-0 */
static void key_move(panel_t* p, unsigned pk)
{
    int r = 0, c, n;
    while (r < 4 && p->key >= k_row0[r + 1]) r++;
    c = p->key - k_row0[r];
    n = (r < 4 ? k_row0[r + 1] : PANEL_KEY_N) - k_row0[r];
    if (r == 4) c = c < 2 ? c : c == 2 ? 2 : 6;
    if ((pk & PANEL_LEFT) && p->key > k_row0[r]) p->key--;
    else if ((pk & PANEL_RIGHT) && p->key + 1 < k_row0[r] + n) p->key++;
    else if ((pk & PANEL_UP) && r) {
        r--;
        n = k_row0[r + 1] - k_row0[r];
        p->key = (uint8_t)(k_row0[r] + (c < n ? c : n - 1));
    } else if ((pk & PANEL_DOWN) && r < 4)
        p->key = (uint8_t)(r < 3 ? k_row0[r + 1] + (c < (r < 2 ? 10 : 7) ? c : 6) : PANEL_KEY_LT + (c < 2 ? c : c < 6 ? 2 : 3));
}

static int name_input(panel_t* p, unsigned pk)
{
    int n = (int)strlen(p->edit), k = p->key;
    p->dirty = 1;
    if (p->edit_pos > n) p->edit_pos = (uint8_t)n;
    if (pk & (PANEL_UP | PANEL_DOWN | PANEL_LEFT | PANEL_RIGHT)) { key_move(p, pk); return PANEL_EV_NONE; }
    if ((pk & PANEL_X) || ((pk & PANEL_B) && !n)) { back(p); return PANEL_EV_NONE; }
    if (pk & PANEL_B) k = PANEL_KEY_DEL;                 /* the letter before the cursor */
    else if (pk & PANEL_START) k = PANEL_KEY_DONE;
    else if (!(pk & PANEL_A)) return PANEL_EV_NONE;
    if (k < PANEL_KEY_LT) {
        if (n >= 12) return PANEL_EV_NONE;
        memmove(p->edit + p->edit_pos + 1, p->edit + p->edit_pos, (size_t)(n - p->edit_pos + 1));
        p->edit[p->edit_pos++] = panel_keys[k];
    } else if (k == PANEL_KEY_LT) { if (p->edit_pos) p->edit_pos--; }
    else if (k == PANEL_KEY_GT) { if (p->edit_pos < n) p->edit_pos++; }
    else if (k == PANEL_KEY_DEL) {
        if (!p->edit_pos) return PANEL_EV_NONE;
        memmove(p->edit + p->edit_pos - 1, p->edit + p->edit_pos, (size_t)(n - p->edit_pos + 1));
        p->edit_pos--;
    } else if (name_valid(p->edit)) {                    /* Done: only a name it takes */
        back(p);
        return PANEL_EV_NAMED;
    }
    return PANEL_EV_NONE;
}
#else
static const char k_letters[] = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.!?_-";

static int name_input(panel_t* p, unsigned pressed)
{
    int len = (int)strlen(p->edit), pos = p->edit_pos;
    if (pressed & (PANEL_UP | PANEL_DOWN)) {
        while (len <= pos) p->edit[len++] = ' ';
        p->edit[len] = '\0';
        const char* at = strchr(k_letters, p->edit[pos]);
        int k = at && *at ? (int)(at - k_letters) : 0, n = (int)sizeof(k_letters) - 1;
        k = (k + ((pressed & PANEL_UP) ? n - 1 : 1)) % n;
        p->edit[pos] = k_letters[k];
    }
    if ((pressed & PANEL_LEFT) && pos > 0) p->edit_pos--;
    if ((pressed & PANEL_RIGHT) && pos < 11) p->edit_pos++;
    if (pressed & PANEL_B) { back(p); return PANEL_EV_NONE; }
    if (pressed & (PANEL_A | PANEL_C | PANEL_START)) {
        while (len && p->edit[len - 1] == ' ') p->edit[--len] = '\0';
        int start = 0;
        while (p->edit[start] == ' ') start++;
        memmove(p->edit, p->edit + start, strlen(p->edit + start) + 1);
        back(p);
        return p->edit[0] ? PANEL_EV_NAMED : PANEL_EV_NONE;
    }
    build(p);
    return PANEL_EV_NONE;
}

#endif

int panel_input(panel_t* p, unsigned pressed)
{
    if (p->start_only) return start_only_input(p, pressed);
    if (!pressed) return PANEL_EV_NONE;
    p->touched = 1;
    p->follow = 0;
    if (p->screen == PANEL_S_BUSY) return PANEL_EV_NONE;
    if (p->screen == PANEL_S_MESSAGE) { back(p); return PANEL_EV_NONE; }
    if (p->screen == PANEL_S_NAME) return name_input(p, pressed);
    if (lite_room(p)) return lite_input(p, pressed);
    if ((pressed & PANEL_START) && p->screen == PANEL_S_ROOM) {     /* START starts the game for the host */
        int k = find_row(p, R_START);
        if (k >= 0) { panel_row_t r = p->row[k]; p->sel = k; p->dirty = 1; return select_row(p, &r); }
    }
    int sel = p->sel, s;
    if (pressed & PANEL_UP) {               /* the cursor wraps */
        if ((s = seek(p, sel - 1, -1)) < 0) s = seek(p, p->n - 1, -1);
        if (s >= 0) sel = s;
    }
    if (pressed & PANEL_DOWN) {
        if ((s = seek(p, sel + 1, 1)) < 0) s = seek(p, 0, 1);
        if (s >= 0) sel = s;
    }
    if ((pressed & PANEL_LEFT) && (s = seek(p, sel - PANEL_LIST_ROWS < 0 ? 0 : sel - PANEL_LIST_ROWS, 1)) >= 0) sel = s;
    if ((pressed & PANEL_RIGHT) && (s = seek(p, sel + PANEL_LIST_ROWS >= p->n ? p->n - 1 : sel + PANEL_LIST_ROWS, -1)) >= 0)
        sel = s;
    if (sel != p->sel && selectable(p, sel)) {
        p->sel = sel;
        if (p->screen == PANEL_S_LOBBY) { p->want_kind = p->row[sel].kind; p->want_arg = p->row[sel].arg; }
        p->dirty = 1;
    }
    if ((pressed & (PANEL_A | PANEL_C)) && selectable(p, p->sel)) {
        panel_row_t r = p->row[p->sel];
        if (p->screen == PANEL_S_LOBBY) { p->want_kind = r.kind; p->want_arg = r.arg; }
        int ev = select_row(p, &r);
        p->dirty = 1;
        return ev;
    }
    if (pressed & PANEL_B) {
        if (p->screen == PANEL_S_ASK) {
            int k = 0;                                    /* B declines, as the menu's picklist does */
            for (; k < p->n - 1; k++) {
                int kind = p->row[k].kind;
                if (p->prompt == PANEL_P_STUCK ? kind == R_DWAIT : kind == R_DECLINE || kind == R_RDECLINE || kind == R_IGNORE)
                    break;
            }
            panel_row_t r = p->row[k];
            return select_row(p, &r);
        }
        if (p->screen != PANEL_S_LOBBY) { back(p); return PANEL_EV_NONE; }
        return p->host->can_leave ? PANEL_EV_LEAVE : PANEL_EV_NONE;
    }
    return PANEL_EV_NONE;
}

/* ---- drawing: the Satiator menu's picklist, error box and progress box ---- */

#define SCROLL_OFF 3

/* A long room keeps its status line (and a news line's second row) on screen above the scrolled rows. */
static int pinned(const panel_t* p)
{
    if (p->screen != PANEL_S_ROOM || p->n <= PANEL_LIST_ROWS || p->row[0].kind != R_INFO) return 0;
    return p->n > 1 && p->row[1].kind == R_INFO && p->row[1].text[0] == ' ' ? 2 : 1;
}

static void scroll(panel_t* p)
{
    int pin = pinned(p), rows = PANEL_LIST_ROWS - pin;
    if (p->sel - p->top < SCROLL_OFF) p->top = p->sel - SCROLL_OFF;
    if (p->top + rows - p->sel < SCROLL_OFF) p->top = p->sel - rows + SCROLL_OFF;
    if (seek(p, p->sel + 1, 1) < 0) p->top = p->n - rows;
    if (seek(p, p->sel - 1, -1) < 0 && p->sel < rows - SCROLL_OFF) p->top = 0;
    if (p->top > p->n - rows) p->top = p->n - rows;
    if (p->top < pin) p->top = pin ? pin : 0;
}

static void draw_message(panel_t* p, const panel_draw_t* d)
{
    char lines[8][26];
    int n = 0, w = 0;
    const char* m = p->msg;
    while (*m && n < 8) {               /* wrap at 24 on spaces */
        int len = (int)strlen(m), cut = len;
        if (len > 24) {
            cut = 24;
            while (cut > 0 && m[cut] != ' ') cut--;
            if (!cut) cut = 24;
        }
        memcpy(lines[n], m, (size_t)cut);
        lines[n][cut] = '\0';
        if (cut > w) w = cut;
        n++;
        m += cut;
        while (*m == ' ') m++;
    }
    w += 2;
    if ((int)strlen(p->msg_title) > w) w = (int)strlen(p->msg_title);
    if (w < 8) w = 8;
    int h = n + 4;
    int x0 = (320 - 8 * w) / 2, y0 = (224 - 8 * h) / 2;
    d->window(d->user, x0 - 6, y0 - 4, 8 * w + 12, 8 * h + 12);
    d->text(d->user, x0, y0, PANEL_CAPTION, p->msg_title);
    for (int i = 0; i < n; i++) d->text(d->user, x0 + 8, y0 + 16 + 8 * i, PANEL_INK, lines[i]);
    d->text(d->user, x0 + 8 * (w - 5), y0 + 16 + 8 * (n + 1), PANEL_GREY, "A: OK");
}

/* The buttons this screen takes, for the footer. */
static const char* hints(const panel_t* p)
{
    switch (p->screen) {
    case PANEL_S_NAME:    return "U/D letter  L/R move  A done";
    case PANEL_S_ASK:     return "A: OK  B: No";
    case PANEL_S_CONFIRM: return "A: OK  B: Cancel";
    case PANEL_S_ROOM:    return find_row(p, R_START) >= 0 ? "A: OK  B: Back  START: Start" : "A: OK  B: Back";
    case PANEL_S_LOBBY:   return p->host->can_leave ? "A: OK  B: Back" : "A: OK";
    }
    return "A: OK  B: Back";
}

/* panel_start_only's screen: the game, who it waits for, and the way out. */
static void draw_start_only(panel_t* p, const panel_draw_t* d)
{
    char a[PANEL_ROW_W + 4];
    pb_t s;
    const sb_member_t* late = 0;
    int n = 0;
    for (int i = 0; my_room(p) && i < p->room.n; i++) {
        const sb_member_t* m = &p->room.row[i];
        if (m->idx && m->seat != SB_SEAT_INVITED && (m->flags & SB_M_LOADING)) { late = m; n++; }
    }
    uint32_t game = my_room(p) ? p->room.game : p->st.want;
#ifdef SB_FRONT_AETHER
    if (d->card) {                          /* the same lines as the box below, on the status card */
        pb(&s, a, sizeof(a));
        int waiting = my_room(p) && p->room.phase == SB_PH_WAITING;
        if (!n) ps(&s, my_room(p) ? "Everyone is in - starting" : "Joining the start...");
        else if (!waiting) ps(&s, "Waiting for ");
        if (n == 1) ps(&s, mname(p, late));
        else if (n) { pnum(&s, (unsigned)n); ps(&s, " players"); }
        if (n) ps(&s, waiting ? " did not load" : " to load");
        panel_card_t c = { PANEL_CARD_START, game ? panel_title(p, game) : "Online", a, 0,
                           i_host(p) ? "A+B+C+Start: cancel the start" : "A+B+C+Start: leave" };
        d->card(d->user, &c);
        return;
    }
#endif
    d->window(d->user, 24, 88, 272, 48);
    d->text(d->user, 30, 92, PANEL_CAPTION, game ? panel_title(p, game) : "Online");
    pb(&s, a, sizeof(a));
    int waiting = my_room(p) && p->room.phase == SB_PH_WAITING;
    if (!n) ps(&s, my_room(p) ? "Everyone is in - starting" : "Joining the start...");
    else if (!waiting) ps(&s, "Waiting for ");
    if (n == 1) ps(&s, mname(p, late));
    else if (n) { pnum(&s, (unsigned)n); ps(&s, " players"); }
    if (n) ps(&s, waiting ? " did not load" : " to load");
    d->text(d->user, 36, 102, PANEL_INK, a);
    d->text(d->user, 36, 112, PANEL_GREY, i_host(p) ? "A+B+C+Start: cancel the start" : "A+B+C+Start: leave");
}

/* The progress box's title bar holds BUSY_W characters: a longer caption breaks at a space, the rest below the bar. */
#define BUSY_W 29

static const char* busy_split(const char* cap, char bar[BUSY_W + 1])
{
    int len = (int)strlen(cap), cut = len;
    if (len > BUSY_W) {
        cut = BUSY_W;
        while (cut > 0 && cap[cut] != ' ') cut--;
        if (!cut) cut = BUSY_W;
    }
    memcpy(bar, cap, (size_t)cut);
    bar[cut] = '\0';
    cap += cut;
    while (*cap == ' ') cap++;
    return cap;
}

#ifdef SB_FRONT_AETHER
static const char* const k_lact[] = { "Take this seat", "Watch", "Join the wait line", "Watch instead", "Move to a seat",
                                      "Move to watching", "Remove from room", "Player card" };

/* "A\0Take seat P3\0..." as the bar's items; a leading + green, ! red, - dim (Aether's onhint.c) */
static uint8_t hint_bar(panel_hint_t* o, uint8_t n, const char* t, int cap)
{
    static const char k[] = "ABCXYZRS";
    while (*t && n < cap) {
        uint8_t tone = *t == '+' ? PANEL_TONE_GREEN : *t == '!' ? PANEL_TONE_RED : *t == '-' ? PANEL_TONE_DIM : PANEL_TONE_PLAIN;
        if (tone) t++;
        o[n].key = (uint8_t)(strchr(k, *t++) - k);
        o[n].tone = tone;
        set_text(o[n].label, sizeof(o[n].label), t, 0);
        n++;
        t += strlen(t) + 1;
    }
    return n;
}

static uint8_t lite_hints(const panel_t* p, panel_hint_t* o)
{
    const panel_row_t* r = &p->row[p->sel];
    const sb_member_t* x = r->kind == R_SEAT ? seated(p, (int)r->arg) : r->kind == R_MEMBER ? member(p, (uint8_t)r->arg) :
                           r->kind == R_LINV ? invitee(p, (uint8_t)r->arg) : 0;
    int host = i_host(p), me = x && x->idx == 0;
    uint8_t n = 0;
    char t[20];
    if (counting(p)) return hint_bar(o, 0, host ? "BCancel start\0" : "BLeave room\0", PANEL_HINTS);
    if (p->ldl == PANEL_LDL_ACTS) return hint_bar(o, 0, "AOK\0BCancel\0", PANEL_HINTS);
    if (p->ldl) return hint_bar(o, 0, "AOK\0", PANEL_HINTS);
    if (p->lmove) return hint_bar(o, 0, "AMove here\0BCancel\0", PANEL_HINTS);
    if (host) n = hint_bar(o, n, lstartable(p) ? "+SStart\0" : "-SStart\0", PANEL_HINTS);
    if (host && (r->kind == R_RPRIV || r->kind == R_RDELAY)) n = hint_bar(o, n, "AChange\0", PANEL_HINTS);
    else if (r->kind == R_LWAIT) {
        const char* w = lwait_label(p);
        if (w) n = hint_bar(o, n, *w == 'W' ? "AWatch\0" : *w == 'J' ? "AJoin the line\0" : "ALeave the line\0", PANEL_HINTS);
    } else if (!x && r->kind == R_SEAT) {
        pb_t s;
        pb(&s, t, sizeof(t) - 1);
        ps(&s, "ATake seat P");
        pnum(&s, r->arg + 1u);
        t[s.n + 1] = '\0';
        n = hint_bar(o, n, t, PANEL_HINTS);
    } else if (me && !lplayer(x)) n = hint_bar(o, n, x->line ? "AWatch instead\0" : "AJoin the line\0", PANEL_HINTS);
    else if (x && !me && !host) n = hint_bar(o, n, "APlayer card\0", PANEL_HINTS);
    else if (me) n = hint_bar(o, n, "AWatch\0", PANEL_HINTS);
    else if (x) n = hint_bar(o, n, lplayer(x) ? "AMove\x80\0" : "AChoose\0", PANEL_HINTS);
    const sb_member_t* mine = member(p, 0);
    if (mine && lready_on(p)) n = hint_bar(o, n, mine->ready ? "YNot ready\0" : "YReady\0", PANEL_HINTS);
    return hint_bar(o, n, host ? "XInvite\0BLeave\0" : "BLeave\0", PANEL_HINTS);
}

static void lite_view(panel_t* p, panel_lroom_t* v)
{
    const sb_room_t* r = &p->room;
    const sb_member_t* pl[SB_ROOM_ROWS];
    const sb_member_t* me = member(p, 0);
    const panel_row_t* cur = &p->row[p->sel];
    int n = lplaces(p, pl);
    pb_t s;
    memset(v, 0, sizeof(*v));
    v->game = panel_title(p, r->game ? r->game : p->host->only_game);
    set_text(v->host, sizeof(v->host), host_name(p), 0);
    v->seats = (uint8_t)lseats(p);
    v->priv = (r->flags & SB_RF_PRIVATE) != 0;
    v->dmode = r->dmode;
    v->is_host = (uint8_t)i_host(p);
    for (int i = 0; i < r->n; i++) {
        v->in_room += r->row[i].seat != SB_SEAT_INVITED;
        v->players += lplayer(&r->row[i]) && r->row[i].seat < v->seats;
    }
    lite_news(p, v->news, sizeof(v->news));
    pb(&s, v->you, sizeof(v->you));
    if (me && lplayer(me)) { pc(&s, 'P'); pnum(&s, me->seat + 1u); }
    else if (me && me->line == 1) ps(&s, "Next up");
    else if (me && me->line) {
        pnum(&s, me->line);
        ps(&s, me->line == 2 ? "nd in line" : me->line == 3 ? "rd in line" : "th in line");
    } else if (me) ps(&s, "Watching");
    for (int i = 0; i < v->seats; i++) {
        const sb_member_t* m = seated(p, i);
        if (!m) continue;
        v->seat[i].taken = 1;
        set_text(v->seat[i].name, sizeof(v->seat[i].name), mname(p, m), 0);
        v->seat[i].dot = mdot(p, m, i >= used_seats(p));
        v->seat[i].mine = m->idx == 0;
        v->seat[i].ping = m->ping;
    }
    for (int k = 0; k < n; k++) {
        panel_lplace_t* q = &v->place[v->n_place++];
        set_text(q->name, sizeof(q->name), mname(p, pl[k]), 0);
        q->group = pl[k]->seat == SB_SEAT_INVITED ? PANEL_LG_INVITED : pl[k]->line ? PANEL_LG_NEXT : PANEL_LG_WATCH;
        q->mine = pl[k]->idx == 0;
        q->ping = pl[k]->ping;
    }
    v->wait = lwait_label(p);
    v->cur = cur->kind == R_SEAT ? PANEL_LC_SEAT : cur->kind == R_LWAIT ? PANEL_LC_WAIT : cur->kind == R_RPRIV ? PANEL_LC_PRIV :
             cur->kind == R_RDELAY ? PANEL_LC_DELAY : lplace_row(p, p->sel) ? PANEL_LC_PLACE : PANEL_LC_NONE;
    v->cur_arg = (uint8_t)(cur->kind == R_SEAT ? cur->arg : lplace_row(p, p->sel) ? (uint32_t)(p->sel - lfirst_place(p)) : 0);
    if (counting(p)) {
        v->dl = PANEL_LDL_COUNT;
        pb(&s, v->dl_line, sizeof(v->dl_line));
        ps(&s, "Starting in ");
        pnum(&s, sbc_room_secs);
        for (int i = 0, l = 0; i < v->seats; i++) {
            if (!v->seat[i].taken) continue;
            char t[20];
            pb_t q;
            pb(&q, t, sizeof(t));
            pc(&q, 'P');
            pnum(&q, (unsigned)i + 1);
            pc(&q, ' ');
            ps(&q, v->seat[i].name);
            if (l == 0 && (int)(strlen(v->count[0]) + strlen(t) + 3) > 34) l = 1;
            if ((int)(strlen(v->count[l]) + strlen(t) + 3) > 34) continue;
            if (v->count[l][0]) strcat(v->count[l], " \x7F ");
            strcat(v->count[l], t);
        }
        v->watching = me && !lplayer(me);
    } else if (p->ldl == PANEL_LDL_ACTS) {
        const sb_member_t* x = member(p, p->lact_idx);
        v->dl = PANEL_LDL_ACTS;
        set_text(v->dl_title, sizeof(v->dl_title), p->lact_seat != SB_SEAT_NONE && !seated(p, p->lact_seat) ? "Open seat" :
                                                   x ? mname(p, x) : "", 0);
        v->n_opt = p->n_lact;
        for (int i = 0; i < p->n_lact; i++) v->opt[i] = k_lact[p->lact[i]];
        v->dl_sel = p->ldl_sel;
    } else if (p->ldl == PANEL_LDL_LEAVE) {
        v->dl = PANEL_LDL_LEAVE;
        set_text(v->dl_title, sizeof(v->dl_title), i_host(p) ? "Leave your room?" : "Leave the room?", 0);
        if (i_host(p))
            for (int i = 0; i < r->n && !v->dl_line[0]; i++)
                if (r->row[i].idx && lplayer(&r->row[i]) && (r->row[i].idx == r->next || r->next == 0xFF))
                    set_text(v->dl_line, sizeof(v->dl_line), mname(p, &r->row[i]), " becomes host.");
        v->opt[0] = "Leave";
        v->opt[1] = "Stay";
        v->n_opt = 2;
        v->dl_sel = p->ldl_sel;
    }
    v->n_hint = lite_hints(p, v->hint);
}

/* Aether's name screen: a renaming on the call, or the first name before it. */
static void name_view(panel_t* p, panel_lname_t* v)
{
    memset(v, 0, sizeof(*v));
    v->crumb = p->online ? "Online" : "Online \x7F first time";
    v->title = p->online ? "Your name" : "Pick a name";
    set_text(v->edit, sizeof(v->edit), p->edit, 0);
    v->cur = p->edit_pos;
    v->key = p->key;
    v->valid = (uint8_t)name_valid(p->edit);
    v->n_hint = hint_bar(v->hint, 0, "AType\0BDelete\0XCancel\0SDone\0", 4);
}
#endif

void panel_draw(panel_t* p, const panel_draw_t* d)
{
    p->dirty = 0;
    d->begin(d->user);
    if (p->start_only && p->screen != PANEL_S_BUSY) {
        draw_start_only(p, d);
#ifdef SB_FRONT_AETHER
    } else if (p->screen == PANEL_S_MESSAGE && d->card) {
        panel_card_t c = { PANEL_CARD_MESSAGE, p->msg_title, p->msg, 0, "A: OK" };
        d->card(d->user, &c);
    } else if (p->screen == PANEL_S_BUSY && d->card) {
        panel_card_t c = { PANEL_CARD_BUSY, 0, p->caption,
                           p->loading && p->loading != SB_PICK_LOBBY && my_room(p) ? back_text(p) : 0, 0 };
        d->card(d->user, &c);
    } else if (lite_room(p) && d->lroom) {
        static panel_lroom_t v;
        lite_view(p, &v);
        d->lroom(d->user, &v);
    } else if (p->screen == PANEL_S_NAME && d->lname) {
        panel_lname_t v;
        name_view(p, &v);
        d->lname(d->user, &v);
#endif
    } else if (p->screen == PANEL_S_MESSAGE) {
        draw_message(p, d);
    } else if (p->screen == PANEL_S_BUSY) {
        char bar[BUSY_W + 1];
        const char* rest = busy_split(p->caption, bar);
        d->window(d->user, 40, 88, 240, 48);
        d->text(d->user, 46, 92, PANEL_CAPTION, bar);
        if (*rest) d->text(d->user, 52, 102, PANEL_INK, rest);
        if (p->loading && p->loading != SB_PICK_LOBBY && my_room(p))
            d->text(d->user, 52, 112, PANEL_INK, back_text(p));
    } else {
        scroll(p);
        int pin = pinned(p), n = p->n - p->top;
        if (n > PANEL_LIST_ROWS - pin) n = PANEL_LIST_ROWS - pin;
        memcpy(p->view, p->row, sizeof(p->view[0]) * (size_t)pin);
        memcpy(p->view + pin, p->row + p->top, sizeof(p->view[0]) * (size_t)n);
#ifndef SB_FRONT_AETHER
        d->window(d->user, 8, 8, 304, 208);
        d->text(d->user, 14, 12, PANEL_CAPTION, p->caption);
        const char* h = hints(p);
        d->text(d->user, 16, 216, PANEL_CAPTION, h);
        if (p->host->footer) {
            int room = 36 - (int)strlen(h) - 2, len = (int)strlen(p->host->footer);
            if (room > 0) d->text(d->user, 304 - 8 * (len < room ? len : room), 216, PANEL_CAPTION,
                                  len <= room ? p->host->footer : p->host->footer + len - room);
        }
#else   /* the window inside the title-safe area; the hints on its last row */
        int fy = PANEL_WIN_Y + PANEL_WIN_H - 12, right = PANEL_WIN_X + PANEL_WIN_W - 8;
        d->window(d->user, PANEL_WIN_X, PANEL_WIN_Y, PANEL_WIN_W, PANEL_WIN_H);
        d->text(d->user, PANEL_WIN_X + 6, PANEL_WIN_Y + 4, PANEL_CAPTION, p->caption);
        const char* h = hints(p);
        d->text(d->user, PANEL_WIN_X + 8, fy, PANEL_GREY, h);
        const char* ft = p->host->footer;
        if (ft) {
            int room = (PANEL_WIN_W - 16) / 8 - (int)strlen(h) - 2, len = (int)strlen(ft);
            if (room > 0) d->text(d->user, right - 8 * (len < room ? len : room), fy, PANEL_GREY,
                                  len <= room ? ft : ft + len - room);
        }
#endif
#ifdef SB_FRONT_AETHER
        if (p->screen == PANEL_S_ROOM && my_room(p) && d->room) {
            char who[PANEL_ROW_W + 1];
            pb_t s;
            pb(&s, who, sizeof(who));
            ps(&s, host_name(p));
            ps(&s, "'s room");
            d->room(d->user, p->room.game ? panel_title(p, p->room.game) : "Online", who);
        }
#endif
        d->list(d->user, PANEL_LIST_X, PANEL_LIST_Y, p->view, pin + n, selectable(p, p->sel) ? pin + p->sel - p->top : -1);
    }
    d->end(d->user);
}
