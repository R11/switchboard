/* sbc.c - control-channel client (see sbc.h). */

#include <string.h>

#include <saturn_io/net.h>

#include "nlc.h"
#include "sbc.h"
#include "sbframe.h"

int sbc_error;
uint32_t sbc_helper_caps, sbc_patch_was, sbc_pending_game;
char     sbc_pending_name[13];
uint8_t  sbc_rooms_gen, sbc_room_gen, sbc_room_secs = 0xFF;

static uint8_t      s_seq, s_type;
static uint8_t      s_hellos;       /* HELLOs answered: a gen held from an earlier call is not offered */
static bool         s_roster;       /* SB_CAP_ROSTER in our HELLO and its WELCOME */
static int          s_pad_seq = -1;
static uint16_t     s_pad;
static uint32_t     s_pad_until;
static sb_decoder_t s_dec;

static void send_frame(uint8_t type, uint8_t seq, const uint8_t* body, int n)
{
    uint8_t f[SB_FRAME_MAX];
    int len = sb_encode(type, seq, body, n, f);
    if (len) saturn_io_write_raw(f, len);
}

/* Waits up to `frames` for the reply to seq (type want, or any if want is 0); returns its body length, or -1. */
static int await(uint8_t seq, uint8_t want, uint8_t* out, int max, uint32_t frames)
{
    uint8_t buf[32];
    uint32_t deadline = g_frames + frames, frame = g_frames;
    int nc = 0;

    while (before(deadline)) {
        tick_quiet();
        int got = saturn_io_read_raw(buf, sizeof(buf));
        for (int i = 0; i < got; i++) {
            nc = buf[i] == (uint8_t)"NO CARRIER"[nc] ? nc + 1 : buf[i] == 'N';
            if (nc == 10) { sbc_error = SB_E_CALL_ENDED; return -1; }
            if (!sb_dec_feed(&s_dec, buf[i])) continue;
            if (sb_type(&s_dec) == SB_T_PAD) { sbc_pad_in(sb_body(&s_dec), sb_body_len(&s_dec)); continue; }
            if (sb_seq(&s_dec) != seq) continue;
            if (sb_type(&s_dec) == SB_T_ERROR) {
                sbc_error = sb_body_len(&s_dec) ? sb_body(&s_dec)[0] : SB_E_BAD_BODY;
                return -1;
            }
            if (want && sb_type(&s_dec) != want) continue;
            s_type = sb_type(&s_dec);
            int n = sb_body_len(&s_dec) < max ? sb_body_len(&s_dec) : max;
            memcpy(out, sb_body(&s_dec), (size_t)n);
            return n;
        }
        if (frame != g_frames) {
            frame = g_frames;
            if (saturn_io_modem_dcd() == 0) { sbc_error = SB_E_CALL_ENDED; return -1; }
        }
    }
    sbc_error = SB_E_NO_ANSWER;
    return -1;
}

/* sbc_step's request left unanswered: resent with its seq when the same one is made next (sbc.h) */
bool sbc_step;
#define PEND_MAX 40
static uint8_t s_pend_type, s_pend_seq, s_pend_left, s_pend_n, s_pend_body[PEND_MAX];

/* One request, resent with the same seq until answered; the helper's answer is idempotent. */
static int request(uint8_t type, const uint8_t* body, int n, uint8_t want, uint8_t* out, int max, int tries)
{
    uint8_t seq;
    if (s_pend_left && s_pend_type == type && s_pend_n == n && (!n || !memcmp(s_pend_body, body, (size_t)n))) {
        seq = s_pend_seq;                    /* the same request: its seq, the tries it had left */
        tries = s_pend_left;
    } else
        seq = ++s_seq;
    s_pend_left = 0;
    sb_dec_reset(&s_dec);
    while (tries--) {
        send_frame(type, seq, body, n);
        int r = await(seq, want, out, max, g_fps);
        if (r >= 0 || sbc_error != SB_E_NO_ANSWER) return r;
        if (sbc_step && tries && n <= PEND_MAX) {   /* one try a call: the menu draws in between */
            s_pend_type = type;
            s_pend_seq = seq;
            s_pend_left = (uint8_t)tries;
            s_pend_n = (uint8_t)n;
            if (n) memcpy(s_pend_body, body, (size_t)n);
            sbc_error = SB_E_PENDING;
            return -1;
        }
    }
    return -1;
}

static uint32_t get32(const uint8_t* p)
{
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static inline __attribute__((always_inline)) int put_game(uint8_t* b, uint32_t game, const char* title)
{
    int n = 0, t = (int)strnlen(title, 24);
    b[n++] = (uint8_t)(game >> 24); b[n++] = (uint8_t)(game >> 16);
    b[n++] = (uint8_t)(game >> 8);  b[n++] = (uint8_t)game;
    b[n++] = (uint8_t)t;
    memcpy(b + n, title, (size_t)t);
    return n + t;
}

void sbc_reattach_marker(void)
{
    static const uint8_t sync[8] = { 0xA5, 0xA5, 0xA5, 0xA5, 0xA5, 0xA5, 0xA5, 0xA5 };
    uint32_t end = g_frames + g_fps * 6u / 5u;
    while (before(end)) { tick_quiet(); nlc_drain(); }
    saturn_io_write_raw(sync, sizeof(sync));
}

/* Inlined so sbc_hello's code stays as it was with its constants folded in. */
static inline __attribute__((always_inline))
bool hello(uint32_t caps, int tries, uint32_t game, const char* title, const uint32_t* disc, char name_out[13])
{
    uint8_t b[40], r[SB_MAX_BODY];
    int n = 0, got;
    b[n++] = SB_VERSION;
    b[n++] = (uint8_t)(caps >> 24); b[n++] = (uint8_t)(caps >> 16);
    b[n++] = (uint8_t)(caps >> 8);  b[n++] = (uint8_t)caps;
    n += put_game(b + n, game, title);
    name_out[0] = '\0';
    if (disc) {             /* its own buffer: a constant 0 folds this away and the other callers stay as they were */
        uint8_t bd[48];
        int k;
        memcpy(bd, b, (size_t)n);
        for (k = 0; k < 2; k++) {
            bd[n++] = (uint8_t)(disc[k] >> 24); bd[n++] = (uint8_t)(disc[k] >> 16);
            bd[n++] = (uint8_t)(disc[k] >> 8);  bd[n++] = (uint8_t)disc[k];
        }
        got = request(SB_T_HELLO, bd, n, SB_T_WELCOME, r, sizeof(r), tries);
    } else {
        got = request(SB_T_HELLO, b, n, SB_T_WELCOME, r, sizeof(r), tries);
    }
    if (got < 6 || r[5] > 12 || got < 6 + r[5]) { if (got >= 0) sbc_error = SB_E_BAD_BODY; return false; }
    memcpy(name_out, r + 6, r[5]);
    name_out[r[5]] = '\0';
    sbc_patch_was = got >= 10 + r[5] ? get32(r + 6 + r[5]) : 0;
    int at = 10 + r[5];
    sbc_pending_game = 0;
    sbc_pending_name[0] = '\0';
    if (got >= at + 5 && r[at + 4] <= 12 && got >= at + 5 + r[at + 4]) {
        sbc_pending_game = get32(r + at);
        memcpy(sbc_pending_name, r + at + 5, r[at + 4]);
        sbc_pending_name[r[at + 4]] = '\0';
    }
    sbc_helper_caps = (uint32_t)r[1] << 24 | (uint32_t)r[2] << 16 | (uint32_t)r[3] << 8 | r[4];
    s_roster = (caps & sbc_helper_caps & SB_CAP_ROSTER) != 0;
    if (!++s_hellos) s_hellos = 1;
    s_pad_seq = -1;
    return true;
}

bool sbc_hello(uint32_t game, const char* title, char name_out[13])
{
    return hello(SB_CAPS, 4, game, title, 0, name_out);
}

bool sbc_hello_as(uint32_t caps, int tries, uint32_t game, const char* title, char name_out[13])
{
    return hello(caps, tries > 1 ? tries : 1, game, title, 0, name_out);
}

bool sbc_hello_disc(uint32_t caps, int tries, uint32_t game, const char* title, const uint32_t disc[2],
                    char name_out[13])
{
    return hello(caps, tries > 1 ? tries : 1, game, title, disc, name_out);
}

static uint32_t s_crc_table[256];

uint32_t sbc_disc_id(const uint8_t* p, uint32_t n)
{
    uint32_t c, i;
    int k;
    for (i = 0; i < 256; i++) {
        for (c = i, k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
        s_crc_table[i] = c;
    }
    for (c = 0xFFFFFFFFu; n; n--) c = s_crc_table[(c ^ *p++) & 0xFFu] ^ (c >> 8);
    c = ~c;
    return c ? c : 1u;
}

static bool ok_request(uint8_t type, const uint8_t* body, int n)
{
    uint8_t r[4];
    return request(type, body, n, SB_T_OK, r, sizeof(r), 3) >= 0;
}

bool sbc_set_name(const char* name)
{
    uint8_t b[13];
    int n = (int)strnlen(name, 12);
    b[0] = (uint8_t)n;
    memcpy(b + 1, name, (size_t)n);
    return ok_request(SB_T_SET_NAME, b, n + 1);
}

bool sbc_my_game(uint32_t game, const char* title)
{
    uint8_t b[32];
    return ok_request(SB_T_MY_GAME, b, put_game(b, game, title));
}

/* A length-prefixed string at p (avail bytes left) into out; "" if it is longer than cap or cut short. */
static int get_str(char* out, int cap, const uint8_t* p, int avail)
{
    int n = avail < 1 ? 0 : p[0];
    if (n > cap || 1 + n > avail) n = 0;
    memcpy(out, p + 1, (size_t)n);
    out[n] = '\0';
    return 1 + n;
}

int sbc_poll(sb_state_t* st, sb_start_t* start, uint8_t page, bool touched, uint8_t* next)
{
    uint8_t r[SB_MAX_BODY], b[3] = { page, touched ? 1 : 0, 0 };
    if (s_roster && !page && st->roster_hello == s_hellos) b[2] = st->roster_gen;
    int got = request(SB_T_POLL, b, s_roster ? 3 : 2, 0, r, sizeof(r), 2);
    if (got >= 22 && s_type == SB_T_START) {
        start->idx = r[0];
        start->game = get32(r + 1);
        start->master = r[5];
        start->seed = get32(r + 6);
        memcpy(start->name, r + 10, 12);
        start->name[12] = '\0';
        start->seed2 = got >= 26 ? get32(r + 22) : 0;
        return 2;
    }
    if (got < 2 || s_type != SB_T_STATE) return 0;
    int rows = r[1], t = 2 + 20 * rows;
    if (2 + 20 * rows > got) return 0;
    st->flags = r[0];
    if (got >= t + 10) {                     /* a lobby helper: one page, then the trailer */
        int total = r[t] < SB_MAX_PEERS ? r[t] : SB_MAX_PEERS;
        for (int i = st->n; i < total; i++) st->peer[i].idx = 0;
        st->n = total;
        page = r[t + 1];
        st->lobby = r[t + 2];
        st->partner = r[t + 3];
        st->want = get32(r + t + 4);
        st->want_flags = r[t + 8];
        st->games_gen = r[t + 9];
        *next = (uint8_t)(page + rows < total ? page + rows : 0);
        if (s_roster && got >= t + 14) {     /* the roster gen: held once a pass from page 0 saw only it */
            st->pass_gen = !page || r[t + 13] == st->pass_gen ? r[t + 13] : 0;
            st->roster_gen = *next ? 0 : st->pass_gen;
            st->roster_hello = s_hellos;
        }
    } else {
        page = 0;
        st->n = rows;
        st->lobby = SB_LB_OFF;
        st->partner = st->want_flags = st->games_gen = 0;
        st->want = 0;
        *next = 0;
    }
    for (int i = 0; i < rows && page + i < SB_MAX_PEERS; i++) {
        const uint8_t* p = r + 2 + 20 * i;
        sb_peer_t* q = &st->peer[page + i];
        q->idx = p[0];
        q->where = p[1];
        q->game = get32(p + 2);
        q->i_ready = p[6];
        q->they_ready = p[7];
        memcpy(q->name, p + 8, 12);
        q->name[12] = '\0';
    }
    if (page + rows > st->n) st->n = page + rows > SB_MAX_PEERS ? SB_MAX_PEERS : page + rows;
    return 1;
}

/* sbc_poll returns 0 on a LOAD, which is still in s_dec: sbc_poll's code stays as the switchboard has it. */
int sbc_poll_menu(sb_state_t* st, sb_start_t* start, sb_load_t* load, uint8_t page, bool touched, uint8_t* next)
{
    s_type = 0;
    int r = sbc_poll(st, start, page, touched, next);
    int got = sb_body_len(&s_dec);
    const uint8_t* p = sb_body(&s_dec);
    if (r == 1 && s_type == SB_T_STATE && got >= 2 && got >= 2 + 20 * p[1] + 12) {
        sbc_rooms_gen = p[2 + 20 * p[1] + 10];
        sbc_room_gen = p[2 + 20 * p[1] + 11];
        sbc_room_secs = got >= 2 + 20 * p[1] + 13 ? p[2 + 20 * p[1] + 12] : 0xFF;
        /* then this page's rows' pings: a count, a u16 each (a helper that sends none: unknown); a roster helper
         * has its gen where the count was, and a ping for every row or none */
        int at = 2 + 20 * p[1] + 13, first = p[2 + 20 * p[1] + 1];
        int n = s_roster ? (got >= at + 1 + 2 * p[1] ? p[1] : 0) : at < got ? p[at] : 0;
        for (int i = 0; i < p[1] && first + i < SB_MAX_PEERS; i++)
            st->peer[first + i].ping = i < n && at + 3 + 2 * i <= got
                                       ? (uint16_t)(p[at + 1 + 2 * i] << 8 | p[at + 2 + 2 * i]) : SB_PING_NONE;
    }
    if (r || s_type != SB_T_LOAD) return r;
    if (got < 6) { sbc_error = SB_E_BAD_BODY; return 0; }
    load->game = get32(p);
    load->why = p[4];
    int at = 5 + get_str(load->title, 24, p + 5, got - 5);
    get_str(load->partner, 12, p + at, got - at);
    *next = 0;
    return 3;
}

static int put_peer_game(uint8_t* b, uint8_t idx, uint32_t game)
{
    b[0] = idx;
    b[1] = (uint8_t)(game >> 24); b[2] = (uint8_t)(game >> 16); b[3] = (uint8_t)(game >> 8); b[4] = (uint8_t)game;
    return 5;
}

bool sbc_ready(uint8_t idx, uint32_t game)
{
    uint8_t b[5];
    return ok_request(SB_T_READY, b, put_peer_game(b, idx, game));
}

bool sbc_unready(void)
{
    uint8_t b = 0xFF;
    return ok_request(SB_T_UNREADY, &b, 1);
}

#define SAVE_PIECE 100

bool sbc_save_put(const uint8_t* save, int n)
{
    uint8_t b[4 + SAVE_PIECE];
    int off = 0;
    do {
        int k = n - off < SAVE_PIECE ? n - off : SAVE_PIECE;
        b[0] = (uint8_t)(n >> 8); b[1] = (uint8_t)n;
        b[2] = (uint8_t)(off >> 8); b[3] = (uint8_t)off;
        memcpy(b + 4, save + off, (size_t)k);
        if (!ok_request(SB_T_SAVE_PUT, b, 4 + k)) return false;
        off += k;
    } while (off < n);
    return true;
}

#define SAVE_GET_PIECE (SB_MAX_BODY - 5)    /* helper SAVE_PIECE_MAX */

int sbc_save_get(uint8_t* out, int max, bool* own)
{
    uint8_t q[3], r[SB_MAX_BODY];
    int off = 0, total = 0;
    do {
        q[0] = (uint8_t)(off >> 8); q[1] = (uint8_t)off; q[2] = SAVE_GET_PIECE;
        int n = request(SB_T_SAVE_Q, q, 3, SB_T_SAVE, r, sizeof(r), 3);
        if (n < 5 || !r[0]) return -1;
        *own = r[0] == SB_SAVE_OWN;
        total = r[1] << 8 | r[2];
        if (total > max || (r[3] << 8 | r[4]) != off || (total && n == 5)) return -1;
        memcpy(out + off, r + 5, (size_t)(n - 5));
        off += n - 5;
    } while (off < total);
    return total;
}

void sbc_pad_in(const uint8_t* body, int n)
{
    if (!(sbc_helper_caps & SB_CAP_DEBUG) || n < 4 || body[0] == s_pad_seq) return;
    s_pad_seq = body[0];
    s_pad = (uint16_t)(body[1] << 8 | body[2]);
    s_pad_until = g_frames + body[3];
}

uint16_t sbc_remote_pad(uint32_t frame)
{
    if (s_pad && (int32_t)(frame - s_pad_until) >= 0) s_pad = 0;
    return s_pad;
}

bool sbc_go(uint8_t idx, uint32_t game)
{
    uint8_t b[5], r[4];
    return request(SB_T_GO, b, put_peer_game(b, idx, game), SB_T_GO_ACK, r, sizeof(r), 3) >= 0;
}

bool sbc_find(uint8_t role, const char* addr)
{
    uint8_t b[3 + 1 + 32] = { 0, 0, role };
    int n = 3;
    if (role == SB_ROLE_DIRECT) {
        int a = (int)strnlen(addr, 32);
        b[n++] = (uint8_t)a;
        memcpy(b + n, addr, (size_t)a);
        n += a;
    }
    return ok_request(SB_T_FIND, b, n);
}

bool sbc_cancel_find(void)
{
    return ok_request(SB_T_CANCEL_FIND, 0, 0);
}

bool sbc_drop(uint8_t idx)
{
    return ok_request(SB_T_DROP, &idx, 1);
}

bool sbc_title(uint32_t game, char out[25])
{
    uint8_t b[4] = { (uint8_t)(game >> 24), (uint8_t)(game >> 16), (uint8_t)(game >> 8), (uint8_t)game };
    uint8_t r[4 + 1 + 24];
    out[0] = '\0';
    int got = request(SB_T_TITLE_Q, b, 4, SB_T_TITLE, r, sizeof(r), 2);
    if (got < 5 || memcmp(r, b, 4) != 0 || r[4] > 24 || got < 5 + r[4]) return false;
    memcpy(out, r + 5, r[4]);
    out[r[4]] = '\0';
    return true;
}

bool sbc_games(sb_games_t* out)
{
    uint8_t r[SB_MAX_BODY];
    out->n = 0;
    for (int start = 0; start < 255;) {
        uint8_t b = (uint8_t)start;
        int got = request(SB_T_GAMES_Q, &b, 1, SB_T_GAMES, r, sizeof(r), 2);
        if (got < 5 || r[3] != start) return false;
        out->gen = r[0];
        out->flags = r[1];
        int off = 5;
        for (int i = 0; i < r[4]; i++) {
            if (off + 6 > got || r[off + 5] > 24 || off + 6 + r[off + 5] > got) return false;
            if (out->n < SB_MAX_GAMES) {
                sb_game_t* g = &out->game[out->n++];
                g->id = get32(r + off);
                g->flags = r[off + 4];
                memcpy(g->title, r + off + 6, r[off + 5]);
                g->title[r[off + 5]] = '\0';
            }
            off += 6 + r[off + 5];
        }
        start += r[4];
        if (r[4] == 0 || start >= r[2] || out->n >= SB_MAX_GAMES) return true;
    }
    return true;
}

int sbc_pick(uint32_t game)
{
    uint8_t b[4] = { (uint8_t)(game >> 24), (uint8_t)(game >> 16), (uint8_t)(game >> 8), (uint8_t)game }, r[4];
    int got = request(SB_T_PICK, b, 4, SB_T_OK, r, sizeof(r), 3);
    if (got < 0) return -1;
    return got >= 2 && r[1] <= 3 ? r[1] : 0;
}

bool sbc_ask(uint8_t idx)
{
    return ok_request(SB_T_ASK, &idx, 1);
}

bool sbc_answer(uint8_t idx, bool yes)
{
    uint8_t b[2] = { idx, yes ? 1 : 0 };
    return ok_request(SB_T_ANSWER, b, 2);
}

bool sbc_online(bool on)
{
    uint8_t b = on ? 1 : 0;
    return ok_request(SB_T_ONLINE, &b, 1);
}

bool sbc_my_games(uint8_t gen, int total, const char* (*game_at)(int i, uint32_t* id))
{
    uint8_t b[SB_MAX_BODY];
    int start = 0;
    do {
        int n = 5, k = 0;
        for (; start + k < total; k++) {
            uint32_t id;
            const char* title = game_at(start + k, &id);
            if (n + 5 + (int)strnlen(title, 24) > (int)sizeof(b)) break;
            n += put_game(b + n, id, title);
        }
        b[0] = gen; b[1] = 0; b[2] = (uint8_t)total; b[3] = (uint8_t)start; b[4] = (uint8_t)k;
        if (!ok_request(SB_T_MY_GAMES, b, n)) return false;
        start += k;
    } while (start < total);
    return true;
}

bool sbc_loading(uint32_t game, bool failed)
{
    uint8_t b[5] = { (uint8_t)(game >> 24), (uint8_t)(game >> 16), (uint8_t)(game >> 8), (uint8_t)game,
                     failed ? 1 : 0 };
    return ok_request(SB_T_LOADING, b, 5);
}

void sbc_bye(uint8_t reason)
{
    (void)ok_request(SB_T_BYE, &reason, 1);
}

bool sbc_rooms(sb_rooms_t* out)
{
    uint8_t r[SB_MAX_BODY];
    out->n = 0;
    for (int start = 0; start < 255;) {
        uint8_t b = (uint8_t)start;
        int got = request(SB_T_ROOMS_Q, &b, 1, SB_T_ROOMS, r, sizeof(r), 2);
        if (got < 4 || r[2] != start) return false;
        out->gen = r[0];
        int off = 4;
        for (int i = 0; i < r[3]; i++) {
            if (off + 11 > got || off + 11 + r[off + 10] + 1 > got) return false;
            int k = r[off + 10], at = off + 11 + k;
            if (r[at] > 12 || at + 1 + r[at] > got) return false;
            if (out->n < SB_MAX_ROOMS) {
                sb_room_entry_t* e = &out->room[out->n++];
                e->handle = r[off];
                e->flags = r[off + 1];
                e->game = get32(r + off + 2);
                e->seats = r[off + 6];
                e->taken = r[off + 7];
                e->members = r[off + 8];
                e->host = r[off + 9];
                e->n_idx = (uint8_t)(k < SB_ROOM_IDX ? k : SB_ROOM_IDX);
                memcpy(e->idx, r + off + 11, e->n_idx);
                get_str(e->host_name, 12, r + at, got - at);
            }
            off = at + 1 + r[at];
        }
        start += r[3];
        if (r[3] == 0 || start >= r[1] || out->n >= SB_MAX_ROOMS) return true;
    }
    return true;
}

bool sbc_room(sb_room_t* out)
{
    uint8_t r[SB_MAX_BODY], places[SB_ROOM_ROWS];
    uint16_t pings[SB_ROOM_ROWS];
    uint8_t ready[SB_ROOM_ROWS];
    int n_places = 0, n_pings = 0, n_ready = 0;
    out->n = 0;
    for (int start = 0; start < 255;) {
        uint8_t b = (uint8_t)start;
        int got = request(SB_T_ROOM_Q, &b, 1, SB_T_ROOM, r, sizeof(r), 2);
        if (got < 14 || r[12] != start) return false;
        out->gen = r[0];
        out->handle = r[1];
        out->flags = r[2];
        out->game = get32(r + 3);
        out->seats = r[7];
        out->my_seat = r[8];
        out->host = r[9];
        out->note = r[10];
        if (start == 0) {
            out->phase = (r[2] & SB_RF_PLAYING) ? SB_PH_PLAYING : SB_PH_IDLE;
            out->used = r[7];
            out->news_seq = 0;
            out->news[0] = '\0';
            out->next = 0xFF;
            out->dmode = SB_DM_NONE;
        }
        int off = 14;
        for (int i = 0; i < r[13]; i++) {
            if (off + 5 > got || r[off + 4] > 12 || off + 5 + r[off + 4] > got) return false;
            if (out->n < SB_ROOM_ROWS) {
                sb_member_t* m = &out->row[out->n++];
                m->idx = r[off];
                m->seat = r[off + 1];
                m->flags = r[off + 2];
                m->req = r[off + 3];
                get_str(m->name, 12, r + off + 4, got - off - 4);
            }
            off += 5 + r[off + 4];
        }
        if (off + 2 <= got) { out->phase = r[off]; out->used = r[off + 1] ? r[off + 1] : out->seats; }
        if (off + 4 <= got) { out->news_seq = r[off + 2]; get_str(out->news, SB_NEWS_MAX, r + off + 3, got - off - 3); }
        if (off + 4 <= got && off + 5 + r[off + 3] <= got) out->next = r[off + 4 + r[off + 3]];   /* first page only */
        if (off + 4 <= got && off + 6 + r[off + 3] <= got && r[off + 5 + r[off + 3]] < SB_DM_COUNT)
            out->dmode = r[off + 5 + r[off + 3]];
        if (start == 0 && off + 4 <= got && off + 7 + r[off + 3] <= got) {   /* then each row's place in the line */
            int at = off + 6 + r[off + 3];
            n_places = r[at] < SB_ROOM_ROWS ? r[at] : SB_ROOM_ROWS;
            if (at + 1 + n_places > got) n_places = 0;
            for (int i = 0; i < n_places; i++) places[i] = r[at + 1 + i];
            at += 1 + r[at];                     /* then each member's ping: a count, a u16 each */
            if (n_places && at < got) {
                n_pings = r[at] < SB_ROOM_ROWS ? r[at] : SB_ROOM_ROWS;
                if (at + 1 + 2 * n_pings > got) n_pings = 0;
                for (int i = 0; i < n_pings; i++) pings[i] = (uint16_t)(r[at + 1 + 2 * i] << 8 | r[at + 2 + 2 * i]);
                at += 1 + 2 * r[at];             /* then Ready: a count (16 at most), a big-endian mask, row 0 lowest */
                if (at + 3 <= got) {
                    uint16_t mask = (uint16_t)(r[at + 1] << 8 | r[at + 2]);
                    n_ready = r[at] < 16 ? r[at] : 16;
                    for (int i = 0; i < n_ready; i++) ready[i] = (uint8_t)((mask >> i) & 1u);
                }
            }
        }
        for (int i = 0; i < out->n; i++) {
            out->row[i].line = i < n_places ? places[i] : 0;
            out->row[i].ping = i < n_pings ? pings[i] : SB_PING_NONE;
            out->row[i].ready = i < n_ready ? ready[i] : 0;
        }
        if (start == 0) out->n_ready = (uint8_t)n_ready;
        start += r[13];
        if (r[13] == 0 || start >= r[11] || out->n >= SB_ROOM_ROWS) return true;
    }
    return true;
}

int sbc_room_do(uint8_t op, uint8_t a, uint32_t b)
{
    uint8_t q[6] = { op, a, (uint8_t)(b >> 24), (uint8_t)(b >> 16), (uint8_t)(b >> 8), (uint8_t)b }, r[4];
    int got = request(SB_T_ROOM_DO, q, 6, SB_T_OK, r, sizeof(r), 3);
    if (got < 0) return -1;
    return got >= 2 ? r[1] : 0;
}

int sbc_room_wait(bool yes)
{
    return sbc_room_do(yes ? SB_RO_WAIT : SB_RO_UNWAIT, 0, 0);
}
