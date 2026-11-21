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

enum { R_INFO, R_PEER, R_GAME, R_ONLINE, R_RESCAN, R_CALL, R_LEAVE, R_ACCEPT, R_DECLINE, R_ASK, R_UNASK, R_BACK };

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
    case SB_W_MENU:       ps(s, q->game ? panel_title(p, q->game) : "IN MENU"); break;
    case SB_W_WITH_ME:    ps(s, "PLAYING WITH YOU"); break;
    case SB_W_WITH_OTHER: ps(s, "PLAYING "); if (q->game) ps(s, panel_title(p, q->game)); break;
    case SB_W_AWAY:       ps(s, "OFF"); break;
    case SB_W_SWITCHING:  ps(s, "PICKED "); ps(s, panel_title(p, q->game)); break;
    case SB_W_LOADING:    ps(s, "LOADING "); if (q->game) ps(s, panel_title(p, q->game)); break;
    case SB_W_IDLE:       ps(s, "IDLE"); break;
    case SB_W_LOST:       ps(s, "LOST"); break;
    default:              ps(s, "JOINING"); break;
    }
}

static const char* mark_text(const sb_peer_t* q)
{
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
    if (pt && p->st.want) {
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
    ps(s, p->st.lobby == SB_LB_LOOKING ? "Looking for players..." : "In the lobby");
}

static void peer_rows(panel_t* p)
{
    int n = 0, namew = 6;
    for (int i = 0; p->have_st && i < p->st.n; i++)
        if (listed(&p->st.peer[i])) {
            int w = (int)strlen(pname(&p->st.peer[i])) + 1;
            if (w > namew) namew = w;
            n++;
        }
    pb_t s = add(p, R_INFO, 0);
    ps(&s, "Players ");
    pnum(&s, (unsigned)n);
    for (int i = 0; p->have_st && i < p->st.n; i++) {
        const sb_peer_t* q = &p->st.peer[i];
        if (!listed(q)) continue;
        const char* mark = mark_text(q);
        int room = PANEL_ROW_W - 1 - namew - (mark[0] ? (int)strlen(mark) + 1 : 0);
        char where[32];
        pb_t w;
        pb(&w, where, room > 0 ? (room < (int)sizeof(where) ? room + 1 : (int)sizeof(where)) : 1);
        where_text(p, &w, q);
        s = add(p, R_PEER, q->idx);
        pc(&s, ' ');
        ps(&s, pname(q));
        pto(&s, 1 + namew);
        ps(&s, where);
        if (mark[0]) { pto(&s, 1 + namew + (room > 0 ? room : 0)); pc(&s, ' '); ps(&s, mark); }
    }
    if (!n) line(p, R_INFO, 0, " Nobody else yet");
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

static void lobby_rows(panel_t* p)
{
    pb_t s = add(p, R_INFO, 0);
    lobby_text(p, &s);
    if (!p->online) {
        line(p, R_CALL, 0, "Call the helper again");
        if (p->host->can_leave) line(p, R_LEAVE, 0, "Back");
        return;
    }
    peer_rows(p);
    game_rows(p);
    line(p, R_ONLINE, 0, p->st.lobby == SB_LB_OFFLINE || p->st.lobby == SB_LB_IDLE_LEFT ? "Go online" : "Go offline");
    if (p->host->rescan) line(p, R_RESCAN, 0, "Look for games again");
    if (p->host->can_leave) line(p, R_LEAVE, 0, "Back");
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
    } else {
        line(p, R_ASK, q->idx, "Ask to play");
    }
    line(p, R_BACK, 0, "Back");
}

static void caption(panel_t* p, const char* a, const char* b)
{
    pb_t s;
    pb(&s, p->caption, sizeof(p->caption));
    ps(&s, a);
    ps(&s, b);
}

/* Rebuilds the screen's rows; the lobby keeps the cursor on the same row by kind and argument. */
static void build(panel_t* p)
{
    p->n = 0;
    switch (p->screen) {
    case PANEL_S_LOBBY:
        caption(p, "Online - ", p->me[0] ? p->me : "no name");
        lobby_rows(p);
        p->sel = -1;
        for (int i = 0; i < p->n && p->sel < 0; i++)
            if (p->row[i].kind == p->want_kind &&
                (p->row[i].arg == p->want_arg || (p->want_kind == R_GAME && !p->want_arg)))
                p->sel = i;
        if (p->sel < 0) p->sel = 0;
        break;
    case PANEL_S_PLAYER: {
        const sb_peer_t* q = find_peer(p, p->peer);
        caption(p, "Online - ", q ? pname(q) : "PLAYER");
        player_rows(p);
        break;
    }
    case PANEL_S_ASK: {
        const sb_peer_t* q = find_peer(p, p->ask_peer);
        caption(p, q ? pname(q) : "PLAYER", " wants to play");
        line(p, R_ACCEPT, p->ask_peer, "Accept");
        line(p, R_DECLINE, p->ask_peer, "Decline");
        break;
    }
    }
    if (p->sel >= p->n) p->sel = p->n - 1;
    if (p->sel < 0) p->sel = 0;
    p->dirty = 1;
}

/* ---- screens ---- */

static void go(panel_t* p, int screen)
{
    if (p->depth < 4) p->stack[p->depth++] = p->screen;
    p->screen = screen;
    p->sel = p->top = 0;
    build(p);
}

static void back(panel_t* p)
{
    p->screen = p->depth ? p->stack[--p->depth] : PANEL_S_LOBBY;
    p->sel = p->top = 0;
    build(p);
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

int panel_asking(const panel_t* p) { return p->screen == PANEL_S_ASK; }
uint32_t panel_loading(const panel_t* p) { return p->loading; }

static void loading(panel_t* p, uint32_t id)
{
    char cap[40];
    pb_t s;
    pb(&s, cap, sizeof(cap));
    ps(&s, "Loading ");
    ps(&s, panel_title(p, id));
    p->loading = id;
    p->put_in = 0;
    panel_busy(p, cap);
}

void panel_init(panel_t* p, const panel_host_t* host)
{
    memset(p, 0, sizeof(*p));
    p->host = host;
    p->want_kind = R_GAME;
    build(p);
}

void panel_set_online(panel_t* p, int online, const char* status, const char* my_name)
{
    p->online = online;
    p->status = status;
    if (my_name) { memcpy(p->me, my_name, 12); p->me[12] = '\0'; }
    if (!online) {
        p->have_st = p->have_games = 0;
        p->page = 0;
        while (p->screen == PANEL_S_ASK || p->screen == PANEL_S_PLAYER) back(p);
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

static void raise_asks(panel_t* p)
{
    if (p->screen == PANEL_S_ASK && !ask_stands(p, p->ask_peer)) back(p);
    for (int i = 0; p->have_st && i < p->st.n; i++) {
        const sb_peer_t* q = &p->st.peer[i];
        uint32_t bit = 1u << (q->idx & 31);
        if (!q->idx) continue;
        if (!ask_stands(p, q->idx)) { p->asked &= ~bit; continue; }
        if ((p->asked & bit) || p->screen == PANEL_S_ASK || p->screen == PANEL_S_BUSY) continue;
        p->asked |= bit;
        p->ask_peer = q->idx;
        go(p, PANEL_S_ASK);
    }
}

int panel_poll(panel_t* p)
{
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
    learn_titles(p);
    if (!p->host->loads_discs && partner(p) && p->st.want && (p->st.want_flags & 1) && p->st.want != p->loaded &&
        p->screen != PANEL_S_BUSY) {
        p->loaded = p->st.want;          /* the partner's pick: the helper is loading it here */
        loading(p, p->st.want);
    }
    raise_asks(p);
    if (p->screen == PANEL_S_LOBBY || p->screen == PANEL_S_PLAYER || p->screen == PANEL_S_ASK) {
        int sel = p->sel;
        build(p);
        if (p->screen != PANEL_S_LOBBY) p->sel = sel < p->n ? sel : p->n - 1;
    }
    return 1;
}

/* ---- input ---- */

static int helper_refused(panel_t* p)
{
    panel_message(p, "Online", "The helper did not take it.");
    return PANEL_EV_POLL;
}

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

static int select_row(panel_t* p, const panel_row_t* r)
{
    switch (r->kind) {
    case R_PEER:
        p->peer = (uint8_t)r->arg;
        go(p, PANEL_S_PLAYER);
        return PANEL_EV_NONE;
    case R_GAME:
        return pick(p, r->arg);
    case R_ONLINE: {
        int on = p->st.lobby == SB_LB_OFFLINE || p->st.lobby == SB_LB_IDLE_LEFT;
        return sbc_online(on) ? PANEL_EV_POLL : helper_refused(p);
    }
    case R_RESCAN:
        if (!p->host->rescan(p->host->user)) panel_message(p, "Online", "The helper did not take the game list.");
        return PANEL_EV_POLL;
    case R_CALL:
        return PANEL_EV_CALL;
    case R_LEAVE:
        return PANEL_EV_LEAVE;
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

int panel_input(panel_t* p, unsigned pressed)
{
    if (!pressed) return PANEL_EV_NONE;
    p->touched = 1;
    if (p->screen == PANEL_S_BUSY) return PANEL_EV_NONE;
    if (p->screen == PANEL_S_MESSAGE) { back(p); return PANEL_EV_NONE; }
    int sel = p->sel;
    if (pressed & PANEL_UP) sel--;
    if (pressed & PANEL_DOWN) sel++;
    if (pressed & PANEL_LEFT) sel -= PANEL_LIST_ROWS;
    if (pressed & PANEL_RIGHT) sel += PANEL_LIST_ROWS;
    if (sel >= p->n) sel = p->n - 1;
    if (sel < 0) sel = 0;
    if (sel != p->sel) {
        p->sel = sel;
        if (p->screen == PANEL_S_LOBBY) { p->want_kind = p->row[sel].kind; p->want_arg = p->row[sel].arg; }
        p->dirty = 1;
    }
    if (pressed & (PANEL_A | PANEL_C)) {
        panel_row_t r = p->row[p->sel];
        if (p->screen == PANEL_S_LOBBY) { p->want_kind = r.kind; p->want_arg = r.arg; }
        int ev = select_row(p, &r);
        p->dirty = 1;
        return ev;
    }
    if (pressed & PANEL_B) {
        if (p->screen == PANEL_S_ASK) {
            panel_row_t r = p->row[p->n > 1 ? 1 : 0];    /* B declines, as the menu's picklist does */
            return select_row(p, &r);
        }
        if (p->screen != PANEL_S_LOBBY) { back(p); return PANEL_EV_NONE; }
        return p->host->can_leave ? PANEL_EV_LEAVE : PANEL_EV_NONE;
    }
    return PANEL_EV_NONE;
}

/* ---- drawing: the Satiator menu's picklist, error box and progress box ---- */

#define SCROLL_OFF 3

static void scroll(panel_t* p)
{
    int rows = PANEL_LIST_ROWS;
    if (p->sel - p->top < SCROLL_OFF) p->top = p->sel - SCROLL_OFF;
    if (p->top + rows - p->sel < SCROLL_OFF) p->top = p->sel - rows + SCROLL_OFF;
    if (p->top > p->n - rows) p->top = p->n - rows;
    if (p->top < 0) p->top = 0;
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
    int h = n + 2;
    int x0 = (320 - 8 * w) / 2, y0 = (224 - 8 * h) / 2;
    d->window(d->user, x0 - 6, y0 - 4, 8 * w + 12, 8 * h + 12);
    d->text(d->user, x0, y0, PANEL_CAPTION, p->msg_title);
    for (int i = 0; i < n; i++) d->text(d->user, x0 + 8, y0 + 16 + 8 * i, PANEL_INK, lines[i]);
}

void panel_draw(panel_t* p, const panel_draw_t* d)
{
    p->dirty = 0;
    d->begin(d->user);
    if (p->screen == PANEL_S_MESSAGE) {
        draw_message(p, d);
    } else if (p->screen == PANEL_S_BUSY) {
        d->window(d->user, 40, 88, 240, 48);
        d->text(d->user, 46, 92, PANEL_CAPTION, p->caption);
    } else {
        scroll(p);
        int n = p->n - p->top;
        if (n > PANEL_LIST_ROWS) n = PANEL_LIST_ROWS;
        d->window(d->user, 8, 8, 304, 208);
        d->text(d->user, 14, 12, PANEL_CAPTION, p->caption);
        if (p->host->footer) d->text(d->user, 16, 216, PANEL_CAPTION, p->host->footer);
        d->list(d->user, PANEL_LIST_X, PANEL_LIST_Y, p->row + p->top, n, p->sel - p->top);
    }
    d->end(d->user);
}
