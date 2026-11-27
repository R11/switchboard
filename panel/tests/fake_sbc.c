/* A scripted helper for test_panel.c: sbc.h's calls answer from `fake` and append to fake.log. */

#include <stdio.h>
#include <string.h>

#include "fake_sbc.h"

fake_t   fake;
int      sbc_error;
uint32_t sbc_helper_caps = SB_CAPS | SB_CAP_MENU, sbc_patch_was, sbc_pending_game;
char     sbc_pending_name[13];
uint8_t  sbc_rooms_gen, sbc_room_gen, sbc_room_secs = 0xFF;

static void logf_(const char* s)
{
    size_t n = strlen(fake.log);
    if (n + strlen(s) + 2 < sizeof(fake.log)) { strcat(fake.log, s); strcat(fake.log, ";"); }
}

void fake_reset(void)
{
    memset(&fake, 0, sizeof(fake));
    fake.ok = 1;
    fake.room.my_seat = SB_SEAT_NONE;
    fake.room.next = 0xFF;
    fake.room.dmode = SB_DM_NONE;     /* a helper without the setting, unless a test says otherwise */
    sbc_helper_caps = SB_CAPS | SB_CAP_MENU;
    sbc_rooms_gen = sbc_room_gen = 0;
    sbc_room_secs = 0xFF;
}

void fake_rooms_on(void) { sbc_helper_caps |= SB_CAP_ROOMS; }

void fake_rooms_changed(void) { sbc_rooms_gen++; sbc_room_gen++; fake.rooms.gen = sbc_rooms_gen; fake.room.gen = sbc_room_gen; }

sb_room_entry_t* fake_room(uint8_t handle, uint8_t flags, uint32_t game, uint8_t seats, const char* host, uint8_t host_idx)
{
    sb_room_entry_t* e = &fake.rooms.room[fake.rooms.n++];
    memset(e, 0, sizeof(*e));
    e->handle = handle;
    e->flags = flags;
    e->game = game;
    e->seats = seats;
    e->host = host_idx;
    strncpy(e->host_name, host, 12);
    if (flags & SB_RF_MINE) {
        fake.room.handle = handle;
        fake.room.flags = flags;
        fake.room.game = game;
        fake.room.seats = seats;
        fake.room.host = host_idx;
    }
    fake_rooms_changed();
    return e;
}

sb_member_t* fake_member(uint8_t idx, uint8_t seat, uint8_t flags, const char* name)
{
    sb_member_t* m = &fake.room.row[fake.room.n++];
    memset(m, 0, sizeof(*m));
    m->idx = idx;
    m->seat = seat;
    m->flags = flags;
    m->req = SB_SEAT_NONE;
    strncpy(m->name, name, 12);
    if (idx == 0) fake.room.my_seat = seat;
    for (int i = 0; i < fake.rooms.n; i++)
        if (fake.rooms.room[i].handle == fake.room.handle && seat != SB_SEAT_INVITED) {
            sb_room_entry_t* e = &fake.rooms.room[i];
            if (e->n_idx < SB_ROOM_IDX) e->idx[e->n_idx++] = idx;
            e->members++;
            e->taken += seat < e->seats;
        }
    fake_rooms_changed();
    return m;
}

bool sbc_rooms(sb_rooms_t* out)
{
    logf_("rooms");
    *out = fake.rooms;
    return true;
}

bool sbc_room(sb_room_t* out)
{
    logf_("room");
    *out = fake.room;
    return true;
}

int sbc_room_do(uint8_t op, uint8_t a, uint32_t b)
{
    char t[40];
    snprintf(t, sizeof(t), "do %d %d %X", op, a, (unsigned)b);
    logf_(t);
    if (fake.room_ret < 0) sbc_error = fake.room_error;
    return fake.room_ret;
}

sb_peer_t* fake_peer(uint8_t idx, const char* name, uint8_t where, uint32_t game)
{
    sb_peer_t* q = &fake.st.peer[fake.st.n++];
    memset(q, 0, sizeof(*q));
    q->idx = idx;
    q->where = where;
    q->game = game;
    strncpy(q->name, name, 12);
    return q;
}

void fake_game(uint32_t id, uint8_t flags, const char* title)
{
    sb_game_t* g = &fake.games.game[fake.games.n++];
    g->id = id;
    g->flags = flags;
    strncpy(g->title, title, 24);
}

int sbc_poll_menu(sb_state_t* st, sb_start_t* start, sb_load_t* load, uint8_t page, bool touched, uint8_t* next)
{
    char b[48];
    snprintf(b, sizeof(b), "poll %d%s", page, touched ? " touched" : "");
    logf_(b);
    fake.polls++;
    if (fake.poll_ret != 1 && fake.poll_ret) {
        if (fake.poll_ret == 2) *start = fake.start;
        if (fake.poll_ret == 3) *load = fake.load;
        return fake.poll_ret;
    }
    if (fake.poll_fail) { sbc_error = SB_E_NO_ANSWER; return 0; }
    sb_peer_t rows[SB_MAX_PEERS];
    memcpy(rows, st->peer, sizeof(rows));
    *st = fake.st;
    memcpy(st->peer, rows, sizeof(rows));
    for (int i = page; i < page + SB_PAGE && i < fake.st.n; i++) st->peer[i] = fake.st.peer[i];
    for (int i = fake.st.n; i < SB_MAX_PEERS; i++) memset(&st->peer[i], 0, sizeof(st->peer[i]));
    *next = page + SB_PAGE < fake.st.n ? (uint8_t)(page + SB_PAGE) : 0;
    return 1;
}

bool sbc_games(sb_games_t* out)
{
    logf_("games");
    *out = fake.games;
    return true;
}

bool sbc_title(uint32_t game, char out[25])
{
    char b[24];
    snprintf(b, sizeof(b), "title %08X", (unsigned)game);
    logf_(b);
    snprintf(out, 25, "PEER GAME %X", (unsigned)(game & 0xFF));
    return true;
}

static bool answer(const char* what)
{
    logf_(what);
    if (!fake.ok) sbc_error = SB_E_NO_ANSWER;
    return fake.ok;
}

bool sbc_ask(uint8_t idx) { char b[16]; snprintf(b, sizeof(b), "ask %d", idx); return answer(b); }
bool sbc_answer(uint8_t idx, bool yes) { char b[24]; snprintf(b, sizeof(b), "answer %d %d", idx, yes); return answer(b); }
bool sbc_unready(void) { return answer("unready"); }
bool sbc_online(bool on) { char b[16]; snprintf(b, sizeof(b), "online %d", on); return answer(b); }

int sbc_pick(uint32_t game)
{
    char b[24];
    snprintf(b, sizeof(b), "pick %08X", (unsigned)game);
    logf_(b);
    if (fake.pick_ret < 0) sbc_error = fake.pick_error;
    return fake.pick_ret;
}
