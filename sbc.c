/* sbc.c - control-channel client (see sbc.h). */

#include <string.h>

#include <saturn_io/net.h>

#include "nlc.h"
#include "sbc.h"
#include "sbframe.h"

int sbc_error;
uint32_t sbc_helper_caps, sbc_patch_was;

static uint8_t      s_seq, s_type;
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
            if (!sb_dec_feed(&s_dec, buf[i]) || sb_seq(&s_dec) != seq) continue;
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

/* One request, resent with the same seq until answered; the helper's answer is idempotent. */
static int request(uint8_t type, const uint8_t* body, int n, uint8_t want, uint8_t* out, int max, int tries)
{
    uint8_t seq = ++s_seq;
    sb_dec_reset(&s_dec);
    while (tries--) {
        send_frame(type, seq, body, n);
        int r = await(seq, want, out, max, g_fps);
        if (r >= 0 || sbc_error != SB_E_NO_ANSWER) return r;
    }
    return -1;
}

static uint32_t get32(const uint8_t* p)
{
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static int put_game(uint8_t* b, uint32_t game, const char* title)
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

bool sbc_hello(uint32_t game, const char* title, char name_out[13])
{
    uint8_t b[40], r[SB_MAX_BODY];
    int n = 0;
    b[n++] = SB_VERSION;
    b[n++] = (uint8_t)(SB_CAPS >> 24); b[n++] = (uint8_t)(SB_CAPS >> 16);
    b[n++] = (uint8_t)(SB_CAPS >> 8);  b[n++] = (uint8_t)SB_CAPS;
    n += put_game(b + n, game, title);
    name_out[0] = '\0';
    int got = request(SB_T_HELLO, b, n, SB_T_WELCOME, r, sizeof(r), 4);
    if (got < 6 || r[5] > 12 || got < 6 + r[5]) { if (got >= 0) sbc_error = SB_E_BAD_BODY; return false; }
    memcpy(name_out, r + 6, r[5]);
    name_out[r[5]] = '\0';
    sbc_patch_was = got >= 10 + r[5] ? get32(r + 6 + r[5]) : 0;
    sbc_helper_caps = (uint32_t)r[1] << 24 | (uint32_t)r[2] << 16 | (uint32_t)r[3] << 8 | r[4];
    return true;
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

int sbc_poll(sb_state_t* st, sb_start_t* start)
{
    uint8_t r[SB_MAX_BODY];
    int got = request(SB_T_POLL, 0, 0, 0, r, sizeof(r), 2);
    if (got >= 22 && s_type == SB_T_START) {
        start->idx = r[0];
        start->game = get32(r + 1);
        start->master = r[5];
        start->seed = get32(r + 6);
        memcpy(start->name, r + 10, 12);
        start->name[12] = '\0';
        return 2;
    }
    if (got < 2 || s_type != SB_T_STATE) return 0;
    st->flags = r[0];
    st->n = 0;
    for (int i = 0; i < r[1] && st->n < SB_MAX_PEERS && 2 + 20 * (i + 1) <= got; i++) {
        const uint8_t* p = r + 2 + 20 * i;
        sb_peer_t* q = &st->peer[st->n++];
        q->idx = p[0];
        q->where = p[1];
        q->game = get32(p + 2);
        q->i_ready = p[6];
        q->they_ready = p[7];
        memcpy(q->name, p + 8, 12);
        q->name[12] = '\0';
    }
    return 1;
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
    return got >= 2 && r[1] == 1;
}

void sbc_bye(uint8_t reason)
{
    (void)ok_request(SB_T_BYE, &reason, 1);
}
