/* linktest/main.c - LINK TEST: the call to the switchboard helper as a measured link. Packets of a chosen size and
 * rate go to the helper, which echoes them and passes them to the picked peers; the screen counts what comes back.
 * notes/design.md, Link test. */

#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <saturn_io/net.h>
#include <saturn_io/uart.h>

#include "lab.h"
#include "labclk.h"
#include "labwire.h"
#include "lt.h"
#include "ltio.h"
#include "nlc.h"
#include "satret.h"
#include "sbc.h"
#include "sbdte.h"
#include "sbframe.h"
#include "screen.h"
#include "smpcpad.h"

#define TVSTAT     (*(volatile uint16_t*)0x25F80004u)
#define FRT_FTCSR  (*(volatile uint8_t*)0xFFFFFE11u)
#define FRT_TCR    (*(volatile uint8_t*)0xFFFFFE16u)

#define LT_MATCH   0x4C4E4B54u
#define CAP_LT     0x00001000u
#define MAX_PEERS  20
#define TXQ        4096u
#define REPORT_F   240u                /* fields between REPORTs (4 s at 60) */
#define CFG_F      600u

#ifndef LOBBY_VERSION
#define LOBBY_VERSION "dev"
#endif

/* ---- the frame clock and the pad (lobby/main.c's) ---- */

uint32_t g_frames, g_fps = 60;
static bool g_last_vb;
static uint16_t g_held, g_prev = 0xFFFF, g_edges;
static bool g_combo;                           /* A+B+C+Start held: back to the Satiator menu */
static uint16_t s_frt_field, s_tpf = 0;        /* FRT ticks per field, measured */

static uint16_t frt(void) { return labclk_frt(); }

void tick_quiet(void)
{
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_last_vb) {
        uint16_t t = frt(), d = (uint16_t)(t - s_frt_field);
        s_frt_field = t;
        s_tpf = s_tpf ? (uint16_t)((s_tpf * 15u + d) / 16u) : d;
        g_frames++;
        labclk_polled(t);
        lab_field_polled();
        if (!g_pad_busy && !(*(volatile uint8_t*)SMPC_SF & 1)) pad_begin();
    }
    g_last_vb = vb;
    if (g_pad_busy && !(*(volatile uint8_t*)SMPC_SF & 1)) {
        uint16_t now = pad_collect();
        g_edges |= (uint16_t)(now & ~g_prev);
        g_prev = g_held = now;
        if (pad_combo(now, g_frames)) g_combo = true;
    }
}

void tick(void) { tick_quiet(); }

bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }

static uint32_t ticks_us(uint32_t ticks)
{
    return s_tpf ? ticks * (1000000u / g_fps) / s_tpf : LT_UNKNOWN;
}

static int repeat(int* held)
{
    int v = (*held)++;
    if (!v) return 1;
    v -= 24;
    if (v < 0) return 0;
    return !(v & 3);
}

static uint16_t presses(void)
{
    static const uint16_t dirs[4] = { PAD_UP, PAD_DOWN, PAD_LEFT, PAD_RIGHT };
    static int held[4];
    uint16_t once = g_edges;
    g_edges = 0;
    if ((g_held & PAD_ABCS) == PAD_ABCS) once &= (uint16_t)~PAD_ABCS;     /* the menu combo, not presses */
    uint16_t out = once & (uint16_t)~(PAD_UP | PAD_DOWN | PAD_LEFT | PAD_RIGHT);
    for (int i = 0; i < 4; i++) {
        if (once & dirs[i]) { held[i] = 1; out |= dirs[i]; }
        else if (g_held & dirs[i]) { if (repeat(&held[i])) out |= dirs[i]; }
        else held[i] = 0;
    }
    return out;
}

/* ---- text ---- */

#define fmt lt_fmt

int lt_fmt(char* out, int max, const char* f, ...)
{
    va_list ap;
    int o = 0;
    va_start(ap, f);
    while (*f && o < max - 1) {
        if (*f != '%') { out[o++] = *f++; continue; }
        f++;
        bool left = false;
        int w = 0;
        if (*f == '-') { left = true; f++; }
        while (*f >= '0' && *f <= '9') w = w * 10 + (*f++ - '0');
        char tmp[16], *s = tmp;
        int n = 0;
        if (*f == 's') { s = va_arg(ap, char*); n = (int)strlen(s); }
        else if (*f == 'c') { tmp[0] = (char)va_arg(ap, int); n = 1; }
        else if (*f == 'x') {
            unsigned v = va_arg(ap, unsigned);
            for (int sh = 28; sh >= 0; sh -= 4)
                if (v >> sh || n || !sh) tmp[n++] = "0123456789ABCDEF"[(v >> sh) & 15];
        }
        else if (*f == 'd' || *f == 'u') {
            long v = *f == 'd' ? (long)va_arg(ap, int) : (long)va_arg(ap, unsigned);
            bool neg = v < 0;
            unsigned long u = neg ? (unsigned long)-v : (unsigned long)v;
            char r[12];
            int k = 0;
            do { r[k++] = (char)('0' + u % 10); u /= 10; } while (u);
            if (neg) tmp[n++] = '-';
            while (k) tmp[n++] = r[--k];
        }
        f++;
        int pad = w > n ? w - n : 0;
        if (!left) while (pad-- > 0 && o < max - 1) out[o++] = ' ';
        for (int i = 0; i < n && o < max - 1; i++) out[o++] = s[i];
        if (left) while (pad-- > 0 && o < max - 1) out[o++] = ' ';
    }
    out[o] = '\0';
    va_end(ap);
    return o;
}

/* A field count, or "--" when unknown. */
static const char* num(char* b, uint32_t v)
{
    if (v == LT_UNKNOWN) return "--";
    fmt(b, 12, "%u", (unsigned)v);
    return b;
}

/* ---- knobs ---- */

static const uint16_t k_sizes[] = { 6, 8, 16, 32, 64, 128, 256, 512, 1024 };
#define NSIZES 9
static const char* const k_rates[] = { "every frame", "every 2nd frame", "every 4th frame", "every 8th frame",
                                       "8 every 30 frames" };
static const char* const k_dirs[] = { "up", "down", "both" };
static const uint8_t k_windows[] = { 0, 2, 4, 8, 16, 30 };
static const char* const k_ec[] = { "\\N3 (default)", "\\N0 off", "\\N2 required" };
static const char* const k_ec_cmd[] = { "\\N3", "\\N0", "\\N2" };
static const char* const k_comp[] = { "unchanged", "%C0 off" };
static const char* const k_mod[] = { "unchanged", "V.22bis 2400", "V.32 9600", "V.32bis 14400", "V.34 28800" };
static const char* const k_mod_cmd[][2] = { { 0, 0 }, { "AT+MS=V22B", "AT+MS=2" }, { "AT+MS=V32", "AT+MS=9" },
                                            { "AT+MS=V32B", "AT+MS=10" }, { "AT+MS=V34", "AT+MS=11" } };
static const char* const k_rep[] = { "W2 (default)", "\\V1 one line" };
#ifdef LT_FAST_DTE
/* Test build only (SBLINKF): the UART divisor in the Report row; the first is every disc's. */
static const char* const k_dte[] = { "14400 (div 8)", "28800 (div 4)", "38400 (div 3)", "57600 (div 2)" };
static const uint16_t k_dte_div[] = { SB_DTE_DEFAULT, 4, 3, 2 };
static uint8_t s_dte, s_dte_dialled;
#endif

typedef struct {
    uint8_t run, size, rate, dir, mode;         /* size: index into k_sizes; mode 0 free, k: k_windows[k - 1] */
    uint8_t ec, comp, mod, rep;
} knobs_t;

static knobs_t K = { 0, 2, 0, 2, 0, 0, 0, 0, 0 };
static knobs_t s_dialled;                      /* the modem knobs of the call we are on */
static bool s_modem_dirty;                     /* a call since boot had non-default modem settings */

/* ---- peers ---- */

typedef struct {
    uint8_t  idx, fl, sel, kind;               /* fl: helper PEERS flags; kind 1 its Saturn, 2 its helper echoes */
    char     name[13];
    uint8_t  last_seq, seen;
    uint16_t gaps, base;
    uint32_t n, last_frame;
    lt_ring_t off;                             /* offsets (our field count - theirs), less base */
    int      win_min, last_min, first_min;
    uint32_t first_frame;
    uint16_t their_med, their_min;             /* their Saturn's offsets of us (helper's HREPORT) */
    uint8_t  theirs_ok;
    int16_t  credit;
    uint8_t  new_seq;
} peer_t;

static peer_t P[MAX_PEERS];
static int s_npeers;

static peer_t* peer_by_idx(uint8_t idx)
{
    for (int i = 0; i < s_npeers; i++)
        if (P[i].idx == idx) return &P[i];
    return 0;
}

static int n_selected(void)
{
    int n = 0;
    for (int i = 0; i < s_npeers; i++) n += P[i].sel;
    return n;
}

/* ---- the call ---- */

enum { ST_OFF, ST_DIALING, ST_CONTROL, ST_TEST };
static int s_state;
static const saturn_uart16550_t* U;
static char s_connect[41], s_dial[64], s_msg[41], s_name[13];
static uint8_t s_msg_col = C_YELLOW;

static void say(int colour, const char* m)
{
    strncpy(s_msg, m, sizeof(s_msg) - 1);
    s_msg_col = (uint8_t)colour;
}

static void on_frame(const uint8_t* p, uint16_t len, void* user) { (void)p; (void)len; (void)user; }

static bool s_open;
static sb_dte_t g_dte = { SB_DTE_DEFAULT, SB_DTE_SRC_DEFAULT, 0 };   /* div: the UART's, the call's once answered */

static void link_close(void)
{
    if (s_open) saturn_io_release();
    s_open = false;
}

static bool link_init(saturn_io_mode_t mode, const char* number, const char* init, uint16_t div)
{
    saturn_io_config_t cfg = SATURN_IO_DEFAULTS;
    link_close();
    cfg.profile = SATURN_IO_PROFILE_XBAND;
    cfg.on_frame = on_frame;
    cfg.mode = mode;
    cfg.dial_number = number;
    cfg.dial_timeout_secs = 30;
    cfg.advanced.use_irq = false;
    cfg.advanced.init_string = init;
    cfg.advanced.fixed_baud_divisor = g_dte.div = div;
    if (saturn_io_init(&cfg) != SATURN_IO_OK) return false;
    s_open = true;
    return true;
}

/* The same call at another divisor: the UART's own window, so no probe and no SMPC command. */
static bool link_redivide(uint16_t div)
{
    const saturn_uart16550_t* u = s_open ? saturn_io_get_uart() : 0;
    if (!u) return false;
    saturn_io_uart_addr_t a = { u->base, u->stride };
    if (link_init(SATURN_IO_MODE_ANSWER, 0, 0, div) && saturn_io_open_at(&a) == SATURN_IO_OK) return true;
    link_close();
    return false;
}

static void hang_up(void)
{
    nlc_escape();
    (void)nlc_cmd("ATH0", 0, 0);
    uint32_t end = g_frames + 3u * g_fps;
    while (before(end) && saturn_io_modem_dcd() == 1) { tick_quiet(); nlc_drain(); }
}

static void wait_fields(uint32_t n)
{
    uint32_t end = g_frames + n;
    while (before(end)) tick_quiet();
}

static void draw(void);

static const char* res_word(nlc_result_t r)
{
    return r == NLC_OK ? "ok" : r == NLC_ERROR ? "ERROR" : "no answer";
}

/* Each extra modem command alone, so one the modem refuses is recorded and left out instead of failing the init. */
static void probe(const char* cmd, const char* alt, int* o)
{
    nlc_result_t r = nlc_cmd(cmd, 0, 0);
    const char* used = cmd;
    if (r != NLC_OK && alt) { r = nlc_cmd(alt, 0, 0); used = alt; }
    *o += fmt(s_dial + *o, (int)sizeof(s_dial) - *o, " %s %s", used + 2, res_word(r));
}

static uint32_t s_atd_at, s_atd_fields;

static bool dial(void)
{
    static char init[64];
    bool plain = !K.ec && !K.comp && !K.mod && !K.rep;
    int o = 0;
    s_state = ST_DIALING;
    s_dial[0] = '\0';
    say(C_YELLOW, "Dialling " SB_HELPER_CODE "...");
    draw();
    if (K.ec) fmt(init, sizeof(init), "AT &D0&Q6&S1E0V1&C1W2s7=30%sX1", k_ec_cmd[K.ec]);
#ifdef LT_FAST_DTE
    if (!link_init(SATURN_IO_MODE_DIAL, SB_HELPER_CODE, K.ec ? init : 0, k_dte_div[s_dte])) return false;
#else
    if (!link_init(SATURN_IO_MODE_DIAL, SB_HELPER_CODE, K.ec ? init : 0, SB_DTE_DEFAULT)) return false;
#endif
    g_dte.tries = 0;
    o = fmt(s_dial, sizeof(s_dial), "%s", k_ec_cmd[K.ec]);
    if (saturn_io_open() != SATURN_IO_OK) { say(C_RED, "The modem did not answer"); return false; }
    bool at_ok;
    nlc_result_t z = nlc_modem_reset(&at_ok);
    if (!at_ok) o += fmt(s_dial + o, (int)sizeof(s_dial) - o, " AT?");
    o += fmt(s_dial + o, (int)sizeof(s_dial) - o, " Z %s", res_word(z));
    if (K.comp) probe("AT%C0", 0, &o);
    if (K.mod) probe(k_mod_cmd[K.mod][0], k_mod_cmd[K.mod][1], &o);
    if (K.rep) probe("AT\\V1", 0, &o);
    if (lab_dial_hook) lab_dial_hook();
    s_atd_at = lab_fields;              /* the interrupt's count: the polled one stops inside saturn-io's dial */
    bool up = saturn_io_connect() == SATURN_IO_OK;
    s_atd_fields = lab_fields - s_atd_at;
    if (!up) {
        int n = saturn_io_last_modem_response(s_connect, sizeof(s_connect));
        if (!n) fmt(s_connect, sizeof(s_connect), "no answer");
        say(C_RED, "No helper answered on " SB_HELPER_CODE);
        return false;
    }
    if (!saturn_io_last_modem_response(s_connect, sizeof(s_connect))) fmt(s_connect, sizeof(s_connect), "unknown");
    s_dialled = K;
#ifdef LT_FAST_DTE
    s_dte_dialled = s_dte;
#endif
    s_modem_dirty = s_modem_dirty || !plain;
    return true;
}

/* LT_GO -> GO_ACK on the control framing, resent with the same seq as sbc.c does. */
static bool go_request(const uint8_t* body, int n)
{
    static sb_decoder_t dec;
    uint8_t f[SB_FRAME_MAX], buf[32];
    int len = sb_encode(0x50, 0xEE, body, n, f);
    for (int tries = 0; tries < 4 && len; tries++) {
        sb_dec_reset(&dec);
        saturn_io_write_raw(f, len);
        uint32_t end = g_frames + g_fps;
        while (before(end)) {
            tick_quiet();
            int got = saturn_io_read_raw(buf, sizeof(buf));
            for (int i = 0; i < got; i++)
                if (sb_dec_feed(&dec, buf[i]) && sb_seq(&dec) == 0xEE)
                    return sb_type(&dec) == SB_T_GO_ACK;
            if (saturn_io_modem_dcd() == 0) return false;
        }
    }
    return false;
}

static bool lt_go(void)
{
    uint8_t b[SB_MAX_BODY], tail[32];
    int n = 0, c = (int)strnlen(s_connect, 40), d = (int)strnlen(s_dial, 60), t = lab_go_tail(tail, sizeof(tail));
    char name[13];
    if (d > SB_MAX_BODY - 3 - c - t) d = SB_MAX_BODY - 3 - c - t;
    if (!sbc_hello_as(SB_CAPS | CAP_LT | LAB_CAP_HELLO, 4, LT_MATCH, "LINK TEST", name)) return false;
    char dl[SB_DTE_LINE_MAX];
    saturn_io_write_raw((const uint8_t*)dl, sb_dte_line(dl, &g_dte, 0));
    memcpy(s_name, name, sizeof(s_name));
    if (!(sbc_helper_caps & CAP_LT)) {
        say(C_RED, "This helper has no link test: update it");
        s_state = ST_CONTROL;
        return false;
    }
    b[n++] = LAB_GO_VER;
    b[n++] = (uint8_t)c; memcpy(b + n, s_connect, (size_t)c); n += c;
    b[n++] = (uint8_t)d; memcpy(b + n, s_dial, (size_t)d); n += d;
    memcpy(b + n, tail, (size_t)t); n += t;
    if (!go_request(b, n)) return false;
    U = saturn_io_get_uart();
    return U != 0;
}

/* ---- the stream ---- */

static uint8_t s_txq[TXQ];
static uint32_t s_tx_head, s_tx_tail;          /* bytes queued: head - tail */
static lt_parser_t s_rx;
static uint16_t s_last_svc, s_gap_max, s_gap_lab;
static bool s_cts_wired, s_cts_low_now;

typedef struct {
    uint32_t up_b, down_b, up_p, down_p, ctl_up, ctl_down;
} window_t;
static window_t s_win, s_rate;                 /* this second's counts; the last whole second's */
static window_t s_rep_win;                     /* since the last REPORT */
static window_t s_all;                         /* every whole second's, for lab mode's totals */
static uint32_t s_rep_from;

static struct {
    uint32_t bad, gaps, resends, oe, fe, cts_low, skipped, stall, steps;
} S;

static lt_ring_t s_rtt;
static uint8_t s_seq, s_echo_seq, s_echo_seen;
static uint16_t s_echo_t;
static uint32_t s_echo_frame;
static int16_t s_echo_credit;
static uint32_t s_draw_ticks, s_draw_us_rate, s_draw_all;
static uint16_t s_gap_max_rate;

/* The helper's view (HREPORT). */
static struct {
    uint8_t ok;
    uint16_t up, down, bad, gaps, dups, n, mn, med, p90;
} H;

static uint32_t txq_free(void) { return TXQ - (s_tx_head - s_tx_tail); }

static bool queue(const uint8_t* p, int n, bool ctl)
{
    if ((uint32_t)n > txq_free()) return false;
    for (int i = 0; i < n; i++) s_txq[(s_tx_head + (uint32_t)i) % TXQ] = p[i];
    s_tx_head += (uint32_t)n;
    if (ctl) { s_win.ctl_up += (uint32_t)n; s_rep_win.ctl_up += (uint32_t)n; }
    return true;
}

static void rx_packet(void);

/* Read every byte the UART holds, then refill its transmit FIFO when it is empty. Called from every loop. */
static void svc(void)
{
    uint16_t now = frt(), gap = (uint16_t)(now - s_last_svc);
    s_last_svc = now;
    if (gap > s_gap_max) s_gap_max = gap;
    if (gap > s_gap_lab) s_gap_lab = gap;
    for (int k = 0; k < 64; k++) {
        uint8_t lsr = saturn_uart_reg_read(U, SATURN_UART_LSR);
        if (lsr & SATURN_UART_LSR_OE) S.oe++;
        if (lsr & (SATURN_UART_LSR_PE | SATURN_UART_LSR_FE | SATURN_UART_LSR_BI)) S.fe++;
        if (!(lsr & SATURN_UART_LSR_DR)) {
            if (lab_on && (lsr & SATURN_UART_LSR_THRE) && s_tx_head == s_tx_tail) lab_tx_ready();
            if ((lsr & SATURN_UART_LSR_THRE) && s_tx_head != s_tx_tail && !(s_cts_wired && s_cts_low_now)) {
                for (int i = 0; i < 16 && s_tx_head != s_tx_tail; i++, s_tx_tail++) {
                    saturn_uart_reg_write(U, SATURN_UART_THR, s_txq[s_tx_tail % TXQ]);
                    s_win.up_b++;
                    s_rep_win.up_b++;
                }
            }
            break;
        }
        uint8_t b = saturn_uart_reg_read(U, SATURN_UART_RBR);
        s_win.down_b++;
        s_rep_win.down_b++;
        uint32_t bad = s_rx.bad;
        if (lt_feed(&s_rx, b)) rx_packet();
        S.bad += s_rx.bad - bad;
    }
}

static void send_ctl(uint8_t type, const uint8_t* body, int n)
{
    uint8_t head[200], pkt[210];
    head[0] = type;
    memcpy(head + 1, body, (size_t)n);
    int len = lt_pack(pkt, LT_CTRL, head, n + 1, 0);
    (void)queue(pkt, len, true);
}

static void put16(uint8_t* b, int* o, uint32_t v) { b[(*o)++] = (uint8_t)(v >> 8); b[(*o)++] = (uint8_t)v; }

static void send_cfg(void)
{
    uint8_t b[64];
    int o = 0;
    b[o++] = K.run;
    put16(b, &o, k_sizes[K.size]);
    b[o++] = K.rate; b[o++] = K.dir; b[o++] = K.mode;
    b[o++] = K.ec; b[o++] = K.comp; b[o++] = K.mod; b[o++] = K.rep;
    int at = o++;
    b[at] = 0;
    for (int i = 0; i < s_npeers; i++)
        if (P[i].sel) { b[o++] = P[i].idx; b[at]++; }
    send_ctl(LTC_CFG, b, o);
}

static uint32_t s_last_send;
static uint16_t s_lab_size;                    /* a LINE step's packet size (0: the knob's) */
static uint8_t s_last_pkt[LT_MAX];
static int s_last_len;

static bool send_up(uint8_t seq)
{
    uint8_t head[5];
    if (lab_stamped) {
        if (!lab_b5_due()) { S.skipped++; return false; }
        s_win.up_p++; s_rep_win.up_p++;
        s_last_send = g_frames;
        return true;
    }
    int hl = 3, total = K.dir == 1 ? 8 : s_lab_size ? s_lab_size : k_sizes[K.size];
    uint16_t t = (uint16_t)g_frames;
    head[0] = seq; head[1] = (uint8_t)(t >> 8); head[2] = (uint8_t)t;
    if (total >= 8) {           /* ack: the last echo's 12-bit send field, then fields since it came (15: unknown) */
        uint32_t held = g_frames - s_echo_frame;
        uint16_t ack = !s_echo_seen || held > 14 ? 0xFFFFu : (uint16_t)((s_echo_t & 0x0FFFu) << 4 | held);
        head[3] = (uint8_t)(ack >> 8);
        head[4] = (uint8_t)ack;
        hl = 5;
    }
    s_last_len = lt_pack(s_last_pkt, LT_UP, head, hl, total);
    if (!queue(s_last_pkt, s_last_len, false)) { S.skipped++; return false; }
    s_win.up_p++; s_rep_win.up_p++;
    s_last_send = g_frames;
    return true;
}


static int window(void) { return K.mode ? k_windows[K.mode - 1] + 1 : 1; }

static bool live(const peer_t* p) { return p->seen && g_frames - p->last_frame < 3u * g_fps; }

/* Lockstep: a step takes a credit from every picked peer that answers (from our echo when none is picked); each
 * new packet from it gives one back, up to the window. */
static bool step_ready(void)
{
    if (!n_selected()) return s_echo_credit > 0;
    int users = 0;
    for (int i = 0; i < s_npeers; i++) {
        if (!P[i].sel || !live(&P[i])) continue;
        users++;
        if (P[i].credit <= 0) return false;
    }
    return users > 0;
}

static void take_step(void)
{
    if (!n_selected()) { s_echo_credit--; return; }
    for (int i = 0; i < s_npeers; i++)
        if (P[i].sel && live(&P[i])) P[i].credit--;
}

static void credits_reset(void)
{
    s_echo_credit = (int16_t)window();
    for (int i = 0; i < s_npeers; i++) P[i].credit = (int16_t)window();
}

static void traffic(void)
{
    static uint32_t phase;
    if (!K.run) return;
    phase++;
    int due;
    switch (K.rate) {
    case 0: due = 1; break;
    case 1: due = !(phase & 1); break;
    case 2: due = !(phase & 3); break;
    case 3: due = !(phase & 7); break;
    default: due = phase % 30 == 0 ? 8 : 0; break;
    }
    if (!K.mode) {
        while (due-- > 0) if (send_up(s_seq)) s_seq++;
        return;
    }
    while (due-- > 0) {
        if (!step_ready()) {
            S.stall++;
            if (g_frames - s_last_send > 30u && s_last_len && queue(s_last_pkt, s_last_len, false)) {
                S.resends++;
                s_last_send = g_frames;
            }
            return;
        }
        if (!send_up(s_seq)) return;
        take_step();
        s_seq++;
        S.steps++;
    }
}

/* ---- the sweep: sizes up with the picked players, then players up at the last good size ---- */

enum { SW_OFF, SW_SIZE, SW_PLAYERS };
#define SW_SETTLE_S 3u
#define SW_MEASURE_S 8u
static const char* const k_verdict[] = { "ok", "round trip", "loss", "queue full", "no echo" };

static struct {
    uint8_t  phase, step, good_size, measuring, draining;
    uint32_t t0;
    int      base_med, base_p90;
    lt_ring_t r;
    uint32_t loss0, skip0, up0, down0;
    char     size_at[24], players_at[24];
} SW;

static peer_t* nth_linked(int k)
{
    for (int i = 0; i < s_npeers; i++)
        if (!(P[i].fl & 0x08) && k-- == 0) return &P[i];
    return 0;
}

static uint32_t loss_now(void)
{
    uint32_t n = S.gaps + S.bad;
    for (int i = 0; i < s_npeers; i++) n += P[i].sel ? P[i].gaps : 0;
    return n;
}

static void sweep_apply(void)
{
    if (SW.phase == SW_SIZE) K.size = SW.step;
    else {
        K.size = SW.good_size;
        for (int i = 0; i < s_npeers; i++) P[i].sel = 0;
        for (int k = 0; k < SW.step; k++) { peer_t* p = nth_linked(k); if (p) p->sel = 1; }
    }
    K.run = 0;                          /* first the last step's packets drain, so this one starts from an empty line */
    credits_reset();
    memset(&s_rtt, 0, sizeof(s_rtt));
    send_cfg();
    SW.t0 = g_frames;
    SW.measuring = 0;
    SW.draining = 1;
}

static void sweep_start(void)
{
    memset(&SW, 0, sizeof(SW));
    SW.phase = SW_SIZE;
    sweep_apply();
    say(C_CYAN, "Sweep: sizes first, then players");
}

static void sweep_stop(const char* why)
{
    SW.phase = SW_OFF;
    say(C_CYAN, why);
}

static uint32_t s_up_total, s_down_total;

static void sweep_tick(void)
{
    if (SW.phase == SW_OFF) return;
    if (SW.draining) {
        uint8_t in_flight = (uint8_t)(s_seq - 1u - s_echo_seq);
        /* echoes the helper never sent (line full) leave in_flight above 0: a quiet line has drained too */
        if (s_echo_seen && in_flight && g_frames - SW.t0 < 30u * g_fps && g_frames - s_echo_frame < 2u * g_fps) return;
        SW.draining = 0;
        K.run = 1;
        SW.t0 = g_frames;
        send_cfg();
        return;
    }
    uint32_t age = g_frames - SW.t0;
    if (!SW.measuring && age >= SW_SETTLE_S * g_fps) {
        SW.measuring = 1;
        memset(&SW.r, 0, sizeof(SW.r));
        SW.loss0 = loss_now();
        SW.skip0 = S.skipped;
        SW.up0 = s_up_total;
        SW.down0 = s_down_total;
        return;
    }
    if (!SW.measuring || age < (SW_SETTLE_S + SW_MEASURE_S) * g_fps) return;
    int mn = 0, med = 0, p90 = 0, n = lt_ring_stats(&SW.r, &mn, &med, &p90), v = 0;
    uint32_t up = (s_up_total - SW.up0) / SW_MEASURE_S, down = (s_down_total - SW.down0) / SW_MEASURE_S;
    if (!n) v = 4;
    else if (S.skipped != SW.skip0) v = 3;
    else if (loss_now() != SW.loss0) v = 2;
    else if (SW.step > 0 && (med > 2 * SW.base_med + 6 || p90 > 3 * SW.base_p90 + 10)) v = 1;
    if (SW.step == 0) {
        SW.base_med = med;
        SW.base_p90 = p90;
    }
    {
        uint8_t b[24];
        int o = 0;
        b[o++] = SW.phase;
        put16(b, &o, k_sizes[K.size]);
        b[o++] = (uint8_t)n_selected();
        put16(b, &o, n ? (uint32_t)med : LT_UNKNOWN);
        put16(b, &o, n ? (uint32_t)p90 : LT_UNKNOWN);
        put16(b, &o, up);
        put16(b, &o, down);
        put16(b, &o, loss_now() - SW.loss0);
        put16(b, &o, S.skipped - SW.skip0);
        b[o++] = (uint8_t)v;
        send_ctl(LTC_SWEEP, b, o);
    }
    char m[41];
    fmt(m, sizeof(m), "%s %uB %up: med %d p90 %d %s", SW.phase == SW_SIZE ? "size" : "players",
        (unsigned)k_sizes[K.size], (unsigned)n_selected(), med, p90, k_verdict[v]);
    say(v ? C_RED : C_GREEN, m);
    if (SW.phase == SW_SIZE) {
        if (v) fmt(SW.size_at, sizeof(SW.size_at), "%uB (%s)", (unsigned)k_sizes[K.size], k_verdict[v]);
        else SW.good_size = SW.step;
        if (!v && SW.step + 1 < NSIZES) { SW.step++; sweep_apply(); return; }
        if (!v) fmt(SW.size_at, sizeof(SW.size_at), "none to %uB", (unsigned)k_sizes[NSIZES - 1]);
        SW.phase = SW_PLAYERS;
        SW.step = 0;
        sweep_apply();
        return;
    }
    if (v) fmt(SW.players_at, sizeof(SW.players_at), "%u (%s)", (unsigned)n_selected(), k_verdict[v]);
    if (!v && nth_linked(SW.step)) { SW.step++; sweep_apply(); return; }
    if (!v) fmt(SW.players_at, sizeof(SW.players_at), "none to %u", (unsigned)n_selected());
    fmt(m, sizeof(m), "Broke: size %s, players %s", SW.size_at, SW.players_at);
    K.run = 0;                          /* the breaking step left running would fill the line for good */
    send_cfg();
    sweep_stop(m);
}

/* ---- packets in ---- */

static uint16_t get16(const uint8_t* p) { return (uint16_t)(p[0] << 8 | p[1]); }

static void on_echo(const uint8_t* h)
{
    uint8_t seq = h[0], d = (uint8_t)(seq - s_echo_seq);
    if (s_echo_seen && (d == 0 || d >= 128)) return;      /* a resend's echo: its time is the first send's */
    if (s_echo_seen && d > 1) S.gaps += d - 1u;
    s_echo_seen = 1;
    s_echo_seq = seq;
    s_echo_frame = g_frames;
    s_echo_t = get16(h + 1);
    int rtt = (uint16_t)((uint16_t)g_frames - get16(h + 1));
    lt_ring_add(&s_rtt, rtt);
    if (lab_on && !lab_stamped) lab_echo_fields(rtt);
    if (SW.measuring) lt_ring_add(&SW.r, rtt);
    if (s_echo_credit < window()) s_echo_credit++;
}

static void on_peer(const uint8_t* h)
{
    peer_t* p = peer_by_idx(h[0]);
    if (!p) return;
    uint8_t seq = h[1], kind = (h[4] & 1) ? 2 : 1, d = (uint8_t)(seq - p->last_seq);
    uint16_t off = (uint16_t)((uint16_t)g_frames - get16(h + 2));
    if (p->kind != kind) {
        p->kind = kind;
        p->seen = 0;
    }
    if (!p->seen) {
        memset(&p->off, 0, sizeof(p->off));
        p->base = off;
        p->credit = (int16_t)window();
        p->win_min = p->last_min = 0x7FFF;
        p->first_frame = 0;
    } else if (d == 0 || d >= 128) {
        return;
    } else {
        if (d > 1) p->gaps += d - 1u;
        if (p->credit < window()) p->credit++;
    }
    p->seen = 1;
    p->last_seq = seq;
    p->last_frame = g_frames;
    p->n++;
    int rel = (int16_t)(uint16_t)(off - p->base);
    lt_ring_add(&p->off, rel);
    if (rel < p->win_min) p->win_min = rel;
}

static void on_peers(const uint8_t* b, int n)
{
    peer_t old[MAX_PEERS];
    int nold = s_npeers, o = 1;
    memcpy(old, P, sizeof(P));
    s_npeers = 0;
    for (int k = 0; k < b[0] && o + 3 <= n && s_npeers < MAX_PEERS; k++) {
        uint8_t idx = b[o], fl = b[o + 1], len = b[o + 2];
        if (o + 3 + len > n || len > 12) break;
        peer_t* p = &P[s_npeers++];
        memset(p, 0, sizeof(*p));
        for (int i = 0; i < nold; i++)
            if (old[i].idx == idx) { *p = old[i]; break; }
        p->idx = idx;
        p->fl = fl;
        memcpy(p->name, b + o + 3, len);
        p->name[len] = '\0';
        o += 3 + len;
    }
}

static void apply_set(const uint8_t* b, int n);

static void on_hreport(const uint8_t* b, int n)
{
    if (n < 19) return;
    H.ok = 1;
    H.up = get16(b); H.down = get16(b + 2); H.bad = get16(b + 4); H.gaps = get16(b + 6); H.dups = get16(b + 8);
    H.n = get16(b + 10); H.mn = get16(b + 12); H.med = get16(b + 14); H.p90 = get16(b + 16);
    for (int i = 0; i < s_npeers; i++) P[i].theirs_ok = 0;
    for (int k = 0, o = 19; k < b[18] && o + 5 <= n; k++, o += 5) {
        peer_t* p = peer_by_idx(b[o]);
        if (!p) continue;
        p->their_med = get16(b + o + 1);
        p->their_min = get16(b + o + 3);
        p->theirs_ok = 1;
    }
}

static void rx_packet(void)
{
    const uint8_t* h = lt_head(&s_rx);
    int hl = lt_head_len(&s_rx);
    switch (s_rx.buf[0]) {
    case LT_ECHO: s_win.down_p++; s_rep_win.down_p++; on_echo(h); break;
    case LT_PEER: s_win.down_p++; s_rep_win.down_p++; on_peer(h); break;
    case LT_STAMPED_ECHO:
    case LT_STAMPED_PEER: s_win.down_p++; s_rep_win.down_p++; lab_stamped_rx(s_rx.buf[0], h, hl); break;
    case LT_CTRL:
        s_win.ctl_down += (uint32_t)s_rx.len;
        s_rep_win.ctl_down += (uint32_t)s_rx.len;
        if ((h[0] & 0xF0) == 0x20) lab_ctrl(h[0], h + 1, hl - 1);
        else if (h[0] == LTC_PEERS && hl >= 2) on_peers(h + 1, hl - 1);
        else if (h[0] == LTC_HREPORT) on_hreport(h + 1, hl - 1);
        else if (h[0] == LTC_SET) apply_set(h + 1, hl - 1);
        else if (h[0] == LTC_PAD) sbc_pad_in(h + 1, hl - 1);
        break;
    default: break;
    }
}

/* ---- numbers out ---- */

/* Our offset of a peer as the raw 16-bit value its helper passes on (median, minimum), or false. */
static bool peer_offsets(const peer_t* p, uint16_t* med, uint16_t* mn)
{
    int a, m, q;
    if (!lt_ring_stats(&p->off, &a, &m, &q)) return false;
    *med = (uint16_t)(p->base + m);
    *mn = (uint16_t)(p->base + a);
    return true;
}

/* Saturn-to-Saturn round trip in fields, or LT_UNKNOWN: a helper's echo is the round trip; two Saturns'
 * offsets of each other add up to it. */
static uint32_t peer_rtt(const peer_t* p)
{
    uint16_t med, mn;
    if (!p->seen || !peer_offsets(p, &med, &mn)) return LT_UNKNOWN;
    if (p->kind == 2) return med;
    if (!p->theirs_ok) return LT_UNKNOWN;
    int v = (int16_t)(uint16_t)(med + p->their_med);
    return v < 0 ? LT_UNKNOWN : (uint32_t)v;
}

/* Fields per minute x10 that our offset of this peer moved since its first window; 0x7FFF when unknown. */
static int peer_drift(const peer_t* p)
{
    uint32_t span = g_frames - p->first_frame;
    if (!p->first_frame || span < 20u * g_fps || p->last_min == 0x7FFF) return 0x7FFF;
    return (int)((p->last_min - p->first_min) * 600 * (int)g_fps / (int)span);
}

static void send_report(void)
{
    uint8_t b[200];
    int o = 0, mn = 0, med = 0, p90 = 0, n = lt_ring_stats(&s_rtt, &mn, &med, &p90);
    uint32_t secs10 = (g_frames - s_rep_from) * 10u / g_fps;
    if (!secs10) secs10 = 1;
    b[o++] = (uint8_t)(g_frames >> 24); b[o++] = (uint8_t)(g_frames >> 16);
    b[o++] = (uint8_t)(g_frames >> 8); b[o++] = (uint8_t)g_frames;
    b[o++] = (uint8_t)g_fps;
    put16(b, &o, (uint32_t)n);
    put16(b, &o, n ? (uint32_t)mn : LT_UNKNOWN);
    put16(b, &o, n ? (uint32_t)med : LT_UNKNOWN);
    put16(b, &o, n ? (uint32_t)p90 : LT_UNKNOWN);
    put16(b, &o, s_rep_win.up_b * 10u / secs10);
    put16(b, &o, s_rep_win.down_b * 10u / secs10);
    put16(b, &o, s_rep_win.up_p * 10u / secs10);
    put16(b, &o, s_rep_win.down_p * 10u / secs10);
    put16(b, &o, S.bad); put16(b, &o, S.gaps); put16(b, &o, S.resends); put16(b, &o, S.oe); put16(b, &o, S.fe);
    put16(b, &o, s_cts_wired ? S.cts_low : LT_UNKNOWN);
    put16(b, &o, S.skipped);
    put16(b, &o, K.mode ? S.steps * 100u / secs10 : LT_UNKNOWN);
    put16(b, &o, S.stall);
    put16(b, &o, ticks_us(s_gap_max_rate));
    put16(b, &o, s_draw_us_rate);
    put16(b, &o, s_rep_win.ctl_up * 10u / secs10);
    put16(b, &o, s_rep_win.ctl_down * 10u / secs10);
    int at = o++;
    b[at] = 0;
    for (int i = 0; i < s_npeers && o + 7 <= (int)sizeof(b); i++) {
        peer_t* p = &P[i];
        uint16_t pm = (uint16_t)LT_UNKNOWN, pn = (uint16_t)LT_UNKNOWN;
        if (!p->sel) continue;
        if (p->seen) (void)peer_offsets(p, &pm, &pn);
        b[o++] = p->idx;
        b[o++] = p->seen ? p->kind : 0;
        put16(b, &o, pm);
        put16(b, &o, pn);
        b[o++] = (uint8_t)p->gaps;
        b[at]++;
    }
    for (int i = 0; i < s_npeers; i++) {
        peer_t* p = &P[i];
        if (!p->seen || p->win_min == 0x7FFF) continue;
        if (!p->first_frame) { p->first_frame = g_frames; p->first_min = p->win_min; }
        p->last_min = p->win_min;
        p->win_min = 0x7FFF;
    }
    S.steps = 0;
    memset(&s_rep_win, 0, sizeof(s_rep_win));
    s_rep_from = g_frames;
    send_ctl(LTC_REPORT, b, o);
}

/* ---- knobs in ---- */

static bool s_want_redial, s_want_exit;
static lt_retry_t s_retry;

static void apply_cfg(const uint8_t* b, int n, bool modem)
{
    if (n < 11) return;
    uint16_t size = get16(b + 1);
    K.run = b[0] ? 1 : 0;
    K.size = 0;
    for (int i = 0; i < NSIZES; i++) if (k_sizes[i] <= size) K.size = (uint8_t)i;
    if (b[3] < 5) K.rate = b[3];
    if (b[4] < 3) K.dir = b[4];
    if (b[5] <= 6) K.mode = b[5];
    if (modem) {
        if (b[6] < 3) K.ec = b[6];
        if (b[7] < 2) K.comp = b[7];
        if (b[8] < 5) K.mod = b[8];
        if (b[9] < 2) K.rep = b[9];
    }
    for (int i = 0; i < s_npeers; i++) P[i].sel = 0;
    for (int k = 0; k < b[10] && 11 + k < n; k++) { peer_t* p = peer_by_idx(b[11 + k]); if (p) p->sel = 1; }
    credits_reset();
    memset(&s_rtt, 0, sizeof(s_rtt));
}

static void apply_set(const uint8_t* b, int n)
{
    if (n < 12 || lab_on) return;
    apply_cfg(b + 1, n - 1, true);
    if (b[0] == 1) s_want_redial = true;
    if (b[0] == 2) sweep_start();
    if (b[0] == 3) sweep_stop("Sweep stopped");
    send_cfg();
    say(C_CYAN, "Set from the companion page");
}

/* ---- the screen ---- */

enum { I_RUN, I_SIZE, I_RATE, I_DIR, I_MODE, I_SWEEP, I_EC, I_COMP, I_MOD, I_REP, I_REDIAL, I_EXIT, N_ITEMS };
#define PEER_ROWS 4
static int s_cursor, s_top;
static uint32_t s_test_from;
static bool s_dirty = true;

static void svc_if(void) { if (s_state == ST_TEST && U) svc(); }

static void row(int r, int colour, const char* s) { scr_row(r, 0, colour, s); svc_if(); }

static void item(int r, int i, const char* label, const char* value, bool pending)
{
    char b[41];
    fmt(b, sizeof(b), "%c %-11s%s%s", s_cursor == i ? '>' : ' ', label, value, pending ? " *" : "");
    row(r, s_cursor == i ? C_YELLOW : C_WHITE, b);
}

static void draw(void)
{
    char b[41], x[12], y[12], z[12];
    uint16_t t0 = frt();
    const char* st = s_state == ST_TEST ? "ONLINE" : s_state == ST_DIALING ? "DIALLING" : s_state == ST_CONTROL ?
                     "ON CALL" : "OFFLINE";
    if (lab_on && lab_final()) {        /* END: the measurements, the whole screen, readable off a TV */
        for (int r = lab_draw(0); r < SCR_ROWS; r++) row(r, C_DIM, "");
        goto drawn;
    }
    fmt(b, sizeof(b), "LINK TEST v" LOBBY_VERSION "  %-8s %s", st, s_name);
    row(0, C_CYAN, b);
    fmt(b, sizeof(b), "%s", s_connect[0] ? s_connect : "CONNECT: not dialled");
    row(1, C_WHITE, b);
    fmt(b, sizeof(b), "dial: %s", s_dial[0] ? s_dial : "-");
    row(2, C_DIM, b);
    row(3, s_msg_col, s_msg);
    if (lab_on) {
        for (int r = 4 + lab_draw(4); r < 16; r++) row(r, C_DIM, "");
        goto peers;
    }
    fmt(b, sizeof(b), "RUNNING %u s", (unsigned)((g_frames - s_test_from) / g_fps));
    item(4, I_RUN, "Traffic", K.run ? b : "stopped (A or START)", false);
    fmt(x, sizeof(x), "%u B", (unsigned)k_sizes[K.size]);
    item(5, I_SIZE, "Size", x, false);
    item(6, I_RATE, "Rate", k_rates[K.rate], false);
    item(7, I_DIR, "Direction", k_dirs[K.dir], false);
    if (K.mode) fmt(x, sizeof(x), "lockstep %u", (unsigned)k_windows[K.mode - 1]);
    item(8, I_MODE, "Mode", K.mode ? x : "free running", false);
    if (SW.phase) fmt(b, sizeof(b), "%s step %u%s", SW.phase == SW_SIZE ? "sizes" : "players", (unsigned)SW.step + 1u,
                      SW.draining ? " (draining)" : "");
    item(9, I_SWEEP, "Sweep", SW.phase ? b : "A starts", false);
    item(10, I_EC, "Error corr", k_ec[K.ec], K.ec != s_dialled.ec);
    item(11, I_COMP, "Compress", k_comp[K.comp], K.comp != s_dialled.comp);
    item(12, I_MOD, "Modulation", k_mod[K.mod], K.mod != s_dialled.mod);
#ifdef LT_FAST_DTE
    item(13, I_REP, "Serial", k_dte[s_dte], s_dte != s_dte_dialled);
#else
    item(13, I_REP, "Report", k_rep[K.rep], K.rep != s_dialled.rep);
#endif
    item(14, I_REDIAL, "Redial now", "", false);
    item(15, I_EXIT, "Exit", "to the Satiator menu", false);
peers:
    fmt(x, sizeof(x), "PLAYERS %u/%u", (unsigned)n_selected(), (unsigned)s_npeers);
    fmt(b, sizeof(b), "%-20s%4s %6s %4s", x, "rtt", "drift", "lost");
    row(16, C_CYAN, b);
    for (int k = 0; k < PEER_ROWS; k++) {
        int i = s_top + k;
        if (i >= s_npeers) { row(17 + k, C_DIM, k == 0 && !s_npeers ? "  (nobody linked yet)" : ""); continue; }
        peer_t* p = &P[i];
        int dr = peer_drift(p);
        if (dr == 0x7FFF) fmt(y, sizeof(y), "--");
        else fmt(y, sizeof(y), "%c%d.%d", dr < 0 ? '-' : '+', (dr < 0 ? -dr : dr) / 10, (dr < 0 ? -dr : dr) % 10);
        fmt(b, sizeof(b), "%c[%c] %-12s %c %4s %6s %4u", s_cursor == N_ITEMS + i ? '>' : ' ', p->sel ? 'x' : ' ',
            p->name, p->fl & 0x08 ? '!' : !p->seen ? ' ' : p->kind == 1 ? 'S' : 'H', num(x, peer_rtt(p)), y,
            (unsigned)p->gaps);
        row(17 + k, s_cursor == N_ITEMS + i ? C_YELLOW : p->sel ? C_WHITE : C_DIM, b);
    }
    int mn = 0, med = 0, p90 = 0, n = lt_ring_stats(&s_rtt, &mn, &med, &p90);
    if (n) fmt(b, sizeof(b), "RTT %d/%d/%d f =%ums n%d", mn, med, p90, (unsigned)(med * 1000 / (int)g_fps), n);
    else fmt(b, sizeof(b), "RTT -- (no echo yet)");
    row(21, C_GREEN, b);
    if (H.ok) fmt(b, sizeof(b), "HELPER rtt %s/%s/%s ms B/s %u/%u", num(x, H.mn), num(y, H.med), num(z, H.p90),
                  (unsigned)H.up, (unsigned)H.down);
    else fmt(b, sizeof(b), "HELPER: no report yet");
    row(22, C_GREEN, b);
    fmt(b, sizeof(b), "UP %4u B/s %3u/s  DOWN %4u B/s %3u/s", (unsigned)s_rate.up_b, (unsigned)s_rate.up_p,
        (unsigned)s_rate.down_b, (unsigned)s_rate.down_p);
    row(23, C_WHITE, b);
    fmt(b, sizeof(b), "LOSS bad %u lost %u resent %u unsent %u", (unsigned)S.bad, (unsigned)S.gaps,
        (unsigned)S.resends, (unsigned)S.skipped);
    row(24, S.bad || S.gaps || S.skipped ? C_RED : C_WHITE, b);
    fmt(b, sizeof(b), "UART ovr %u frm %u CTSlow %s %s %u", (unsigned)S.oe, (unsigned)S.fe,
        s_cts_wired ? num(x, S.cts_low) : "--", K.mode ? "STALL" : "free", (unsigned)(K.mode ? S.stall : 0));
    row(25, S.oe || S.fe ? C_RED : C_WHITE, b);
    fmt(b, sizeof(b), "COST gap %sus draw %sus/s ctl %u/%u", num(x, ticks_us(s_gap_max_rate)),
        num(y, s_draw_us_rate), (unsigned)s_rate.ctl_up, (unsigned)s_rate.ctl_down);
    row(26, C_DIM, b);
    if (SW.size_at[0] || SW.players_at[0]) fmt(b, sizeof(b), "SWEEP size %s pl %s", SW.size_at[0] ? SW.size_at :
                                                 "..", SW.players_at[0] ? SW.players_at : "..");
    else fmt(b, sizeof(b), "Up/Down move  Left/Right change  A pick");
    row(27, SW.size_at[0] ? C_CYAN : C_DIM, b);
drawn:;
    uint16_t dt = (uint16_t)(frt() - t0);
    s_draw_ticks += dt;
    s_draw_all += dt;
    s_dirty = false;
}

/* ---- the call's life ---- */

static void reset_test(void)
{
    s_tx_head = s_tx_tail = 0;
    memset(&s_rx, 0, sizeof(s_rx));
    memset(&S, 0, sizeof(S));
    memset(&s_rtt, 0, sizeof(s_rtt));
    memset(&s_win, 0, sizeof(s_win));
    memset(&s_rep_win, 0, sizeof(s_rep_win));
    memset(&H, 0, sizeof(H));
    s_echo_seen = 0;
    s_cts_wired = false;
    s_rep_from = s_test_from = g_frames;
    s_last_svc = frt();
    s_gap_max = 0;
    for (int i = 0; i < s_npeers; i++) {
        P[i].seen = 0;
        P[i].gaps = 0;
        P[i].n = 0;
        P[i].first_frame = 0;
        memset(&P[i].off, 0, sizeof(P[i].off));
    }
    credits_reset();
}

static bool start_test(void)
{
    if (!lt_go()) return false;
    s_state = ST_TEST;
    reset_test();
    send_cfg();
    say(C_GREEN, "Online: link test. START runs traffic.");
    if (lab_on) lab_call_up();
    return true;
}

#define CALL_AGAINS 4

static bool modem_default(void) { return !K.ec && !K.comp && !K.mod && !K.rep; }

/* Dial and start the test, calling again when nothing answered; a dial with modem settings the far modem refused
 * falls back to the default dial. False: offline. */
static bool s_fell_back;

static bool call_helper(void)
{
    bool fell_back = s_fell_back = false;
    for (int again = 0;;) {
        uint32_t t0 = g_frames;
        if (dial()) {
            if (fell_back) fmt(s_dial + strlen(s_dial), (int)(sizeof(s_dial) - strlen(s_dial)), " (fallback)");
            if (start_test()) {
                if (fell_back) say(C_YELLOW, "Redial failed: back on the default dial");
                return true;
            }
        }
        if (s_state == ST_CONTROL) return false;
        if (s_open && saturn_io_modem_dcd() == 1) hang_up();
        s_state = ST_OFF;
        if (!modem_default()) {
            K.ec = K.comp = K.mod = K.rep = 0;
            fell_back = s_fell_back = true;
            say(C_YELLOW, "Redial failed: the default dial in 10 s");
            draw();
            wait_fields(10u * g_fps);   /* a DreamPi listens again ~10 s after a call ends */
            continue;
        }
        if (g_frames - t0 < 10u * g_fps || again++ >= CALL_AGAINS) return false;
        say(C_YELLOW, "No answer: calling again");
        draw();
        wait_fields(3u * g_fps);
    }
}

static int reattach_test(void)
{
    g_dte.tries++;
    fmt(s_dial, sizeof(s_dial), "unknown (up at boot; div %u %c, try %u)", (unsigned)g_dte.div, g_dte.src,
        (unsigned)g_dte.tries);
    sbc_reattach_marker();
    if (start_test()) return 1;
    return sbc_error == SB_E_CALL_ENDED || s_state == ST_CONTROL ? -1 : 0;
}

static void connect(void)
{
    static bool s_later;
    bool first = !s_later;
    s_later = true;
    s_state = ST_DIALING;
    say(C_YELLOW, "Connecting...");
    draw();
    if (!link_init(SATURN_IO_MODE_ANSWER, 0, 0, g_dte.div) || saturn_io_open() != SATURN_IO_OK) {
        s_state = ST_OFF;
        say(C_RED, "The modem did not answer");
        return;
    }
    if (saturn_io_modem_dcd() == 1) {
        fmt(s_connect, sizeof(s_connect), "call already up: CONNECT unknown");
        uint16_t hint = g_dte.div;
        if (first) {                        /* a call from before this program: its dialler's divisor */
            sb_dte_t h = { g_dte.div, SB_DTE_SRC_UNLATCHED, 0 };
            if (sb_dte_latches(saturn_io_get_uart(), g_dte.div)) sb_dte_read(&h);
            g_dte.src = h.src;
            hint = h.div;
        }
        if (hint != g_dte.div && !link_redivide(hint)) {
            s_state = ST_OFF;
            say(C_RED, "The modem did not answer");
            return;
        }
        g_dte.tries = 0;
        if (sb_dte_reattach(hint, link_redivide, reattach_test, &g_dte.div)) return;
        if (s_state == ST_CONTROL) return;
        if (saturn_io_modem_dcd() == 1) hang_up();
        if (saturn_io_modem_dcd() == 1 && link_redivide(sb_dte_other(g_dte.div))) hang_up();
    }
    if (!call_helper() && s_state != ST_CONTROL && s_msg_col != C_RED)
        say(C_RED, "No helper answered on " SB_HELPER_CODE);
}

/* BYE (the helper ends its side, so a DreamPi listens again), then hang up; keep: a helper that keeps the call for
 * the menu's re-attach is left on it. True: the call is kept. */
static bool leave(bool keep)
{
    if (s_state == ST_TEST) {
        uint8_t r = 0;
        send_ctl(LTC_BYE, &r, 1);
        uint32_t end = g_frames + g_fps;
        while (before(end) && s_tx_head != s_tx_tail) { tick_quiet(); svc(); }
        wait_fields(g_fps / 4u);
    } else if (s_state == ST_CONTROL) {
        keep = keep && (sbc_helper_caps & SB_CAP_KEEP_LINE);
        sbc_bye(keep ? SB_BYE_KEEP : 0);
    } else {
        keep = false;
    }
    SW.phase = SW_OFF;
    K.run = 0;
    U = 0;
    s_state = ST_OFF;
    if (!keep && s_open && saturn_io_modem_dcd() == 1) hang_up();
    return keep;
}

static void redial(void)
{
    say(C_YELLOW, "Hanging up to redial...");
    draw();
    (void)leave(false);
    link_close();
    wait_fields(2u * g_fps);
    if (!call_helper() && s_state != ST_CONTROL && s_msg_col != C_RED)
        say(C_RED, "No helper answered on " SB_HELPER_CODE);
}

static void exit_to_menu(void)
{
    say(C_YELLOW, "Back to the Satiator menu...");
    draw();
    if (!leave(true) && s_modem_dirty && s_open) (void)nlc_cmd("ATZ", 0, 0);
    link_close();
    /* A+B+C+Start held through the reset boots the BIOS CD player: wait for its release, at most 8 s. */
    for (uint32_t end = g_frames + 8u * g_fps; before(end) && (g_held & PAD_ABCS) == PAD_ABCS;) tick_quiet();
    int r = satiator_return();
    connect();
    say(C_RED, r == -1 || r == -3 ? "No Satiator answered." : "The Satiator menu did not load.");
}

static void call_lost(void)
{
    SW.phase = SW_OFF;
    K.run = 0;
    U = 0;
    s_state = ST_OFF;
    link_close();
    say(C_RED, "The call ended (no carrier). A: Redial");
    if (lab_on) lab_call_lost();
}

/* ---- input ---- */

static void change(int dir)
{
    switch (s_cursor) {
    case I_SIZE: K.size = (uint8_t)((K.size + NSIZES + dir) % NSIZES); break;
    case I_RATE: K.rate = (uint8_t)((K.rate + 5 + dir) % 5); break;
    case I_DIR: K.dir = (uint8_t)((K.dir + 3 + dir) % 3); break;
    case I_MODE: K.mode = (uint8_t)((K.mode + 7 + dir) % 7); credits_reset(); break;
    case I_EC: K.ec = (uint8_t)((K.ec + 3 + dir) % 3); return;
    case I_COMP: K.comp = (uint8_t)((K.comp + 2 + dir) % 2); return;
    case I_MOD: K.mod = (uint8_t)((K.mod + 5 + dir) % 5); return;
#ifdef LT_FAST_DTE
    case I_REP: s_dte = (uint8_t)((s_dte + 4 + dir) % 4); return;
#else
    case I_REP: K.rep = (uint8_t)((K.rep + 2 + dir) % 2); return;
#endif
    case I_RUN: K.run = !K.run; break;
    default: return;
    }
    memset(&s_rtt, 0, sizeof(s_rtt));
    if (s_state == ST_TEST) send_cfg();
}

static void input(uint16_t in)
{
    if (lab_on) { if (lab_input(in)) s_dirty = true; return; }
    int last = N_ITEMS + s_npeers - 1;
    if (in & PAD_UP) s_cursor = s_cursor > 0 ? s_cursor - 1 : last;
    if (in & PAD_DOWN) s_cursor = s_cursor < last ? s_cursor + 1 : 0;
    if (s_cursor >= N_ITEMS) {
        int i = s_cursor - N_ITEMS;
        if (i < s_top) s_top = i;
        if (i >= s_top + PEER_ROWS) s_top = i - PEER_ROWS + 1;
    }
    if (in & PAD_LEFT) change(-1);
    if (in & PAD_RIGHT) change(1);
    if (in & PAD_START) {
        K.run = !K.run;
        if (s_state == ST_TEST) send_cfg();
    }
    if (in & PAD_A) {
        if (s_cursor == I_RUN) change(1);
        else if (s_cursor == I_SWEEP) { if (SW.phase) sweep_stop("Sweep stopped"); else if (s_state == ST_TEST) sweep_start(); }
        else if (s_cursor == I_REDIAL) s_want_redial = true;
        else if (s_cursor == I_EXIT) s_want_exit = true;
        else if (s_cursor >= N_ITEMS && s_cursor - N_ITEMS < s_npeers) {
            peer_t* p = &P[s_cursor - N_ITEMS];
            p->sel = !p->sel;
            p->credit = (int16_t)window();
            memset(&s_rtt, 0, sizeof(s_rtt));
            if (s_state == ST_TEST) send_cfg();
        } else change(1);
    }
    s_dirty = true;
}

/* ---- the loop ---- */

static void roll_second(void)
{
    static uint32_t sec_f;
    if (++sec_f < g_fps) return;
    sec_f = 0;
    s_rate = s_win;
    s_up_total += s_win.up_b;
    s_down_total += s_win.down_b;
    s_all.up_b += s_win.up_b; s_all.down_b += s_win.down_b; s_all.up_p += s_win.up_p; s_all.down_p += s_win.down_p;
    memset(&s_win, 0, sizeof(s_win));
    s_gap_max_rate = s_gap_max;
    s_gap_max = 0;
    s_draw_us_rate = ticks_us(s_draw_ticks);
    s_draw_ticks = 0;
    s_dirty = true;
}

static void field(void)
{
    static uint32_t cfg_at, drawn;
    uint16_t in = presses();
    if (g_combo) { g_combo = false; s_want_exit = true; in = 0; }
    if (in) input(in);
    if (s_want_redial) { s_want_redial = false; redial(); s_dirty = true; return; }
    if (s_want_exit) { s_want_exit = false; exit_to_menu(); s_dirty = true; return; }
    if (s_state != ST_OFF || lab_on) lt_retry_ok(&s_retry);     /* lab mode redials on its own schedule */
    else if (!s_retry.armed) lt_retry_failed(&s_retry, g_frames, g_fps);
    else if (lt_retry_due(&s_retry, g_frames)) {
        say(C_YELLOW, "Calling again...");
        draw();
        if (!call_helper() && s_state == ST_OFF) {
            lt_retry_failed(&s_retry, g_frames, g_fps);
            if (s_msg_col != C_RED) say(C_RED, "No helper answered on " SB_HELPER_CODE);
        }
        s_dirty = true;
        return;
    }
    if (s_state == ST_TEST) {
        uint8_t msr = saturn_uart_reg_read(U, SATURN_UART_MSR);
        if (!(msr & SATURN_UART_MSR_DCD)) { call_lost(); s_dirty = true; return; }
        s_cts_low_now = !(msr & SATURN_UART_MSR_CTS);
        if (!s_cts_low_now) s_cts_wired = true;
        else if (s_cts_wired) S.cts_low++;
        traffic();
        sweep_tick();
        roll_second();
        if (g_frames - s_rep_from >= REPORT_F) send_report();
        if (g_frames - cfg_at >= CFG_F) { cfg_at = g_frames; send_cfg(); }
        for (int i = 0; i < s_npeers; i++)
            if (P[i].seen && g_frames - P[i].last_frame > 30u * g_fps) P[i].seen = 0;
    }
    if (s_dirty && (in || g_frames - drawn >= 10u)) { drawn = g_frames; draw(); }
}

int main(void)
{
    uint32_t last = 0;
    g_fps = (TVSTAT & 0x0001) ? 50 : 60;
    FRT_TCR = 0x02;                    /* phi/128: the poll-gap timer, calibrated against video fields */
    FRT_FTCSR = 0;
    scr_init();
    draw();
    connect();
    s_dirty = true;
    for (;;) {
        tick_quiet();
        svc_if();
        if (lab_on) lab_poll();
        if (g_frames != last) { last = g_frames; field(); }
    }
}

/* ---- lab mode's view of the link test (ltio.h) ---- */

int lt_online(void) { return s_state == ST_TEST && U != 0; }
const saturn_uart16550_t* lt_uart(void) { return U; }
void lt_svc(void) { svc_if(); }
void lt_svc_rebase(void) { s_last_svc = frt(); }

int lt_tx_idle(void)
{
    if (s_tx_head != s_tx_tail || !U) return s_tx_head == s_tx_tail;
    uint8_t lsr = saturn_uart_reg_read(U, SATURN_UART_LSR);
    if (lsr & SATURN_UART_LSR_OE) S.oe++;
    if (lsr & (SATURN_UART_LSR_PE | SATURN_UART_LSR_FE | SATURN_UART_LSR_BI)) S.fe++;
    return (lsr & 0x40) != 0;                  /* TEMT: the shift register is empty too */
}

int lt_queue(const uint8_t* p, int n) { return queue(p, n, false); }
uint32_t lt_txq_free(void) { return txq_free(); }
uint32_t lt_rx_bytes(void) { return s_all.down_b + s_win.down_b; }
void lt_ctl(uint8_t type, const uint8_t* body, int n) { send_ctl(type, body, n); }

void lt_ctl_head(const uint8_t* head, int n, uint8_t* pkt)
{
    (void)queue(pkt, lt_pack(pkt, LT_CTRL, head, n, 0), true);
}

void lt_counts(lt_counts_t* c, int restart_gap)
{
    c->up_b = s_all.up_b + s_win.up_b;
    c->down_b = s_all.down_b + s_win.down_b;
    c->up_p = s_all.up_p + s_win.up_p;
    c->down_p = s_all.down_p + s_win.down_p;
    c->gaps = S.gaps; c->resends = S.resends; c->skipped = S.skipped;
    c->cts_low = s_cts_wired ? S.cts_low : 0xFFFFFFFFu;
    c->oe = S.oe; c->fe = S.fe; c->bad = S.bad;
    c->draw_ticks = s_draw_all;
    c->gap_max = s_gap_lab;
    if (restart_gap) s_gap_lab = 0;
}

uint16_t lt_presses(void) { return presses(); }
void lt_say(int colour, const char* m) { say(colour, m); s_dirty = true; }
void lt_draw(void) { draw(); }
void lt_parser_lab(int on) { s_rx.lab = (uint8_t)on; s_rx.n = 0; }

void lt_on_echo(uint8_t seq, uint16_t t)
{
    uint8_t h[3] = { seq, (uint8_t)(t >> 8), (uint8_t)t };
    on_echo(h);
}

void lt_on_peer(uint8_t idx, uint8_t seq, uint16_t t, uint8_t flags)
{
    uint8_t h[5] = { idx, seq, (uint8_t)(t >> 8), (uint8_t)t, flags };
    on_peer(h);
}

static knobs_t s_lab_knobs;

void lt_line_begin(uint16_t size, uint8_t rate, uint8_t dir, uint8_t mode)
{
    s_lab_knobs = K;
    s_lab_size = size;
    K.rate = rate < 5 ? rate : 0;
    K.dir = dir < 3 ? dir : 2;
    K.mode = mode <= 6 ? mode : 0;
    K.run = 1;
    credits_reset();
    memset(&s_rtt, 0, sizeof(s_rtt));
    send_cfg();
}

int lt_line_field(void)
{
    uint8_t msr = saturn_uart_reg_read(U, SATURN_UART_MSR);
    if (!(msr & SATURN_UART_MSR_DCD)) return LAB_CALL_LOST;
    s_cts_low_now = !(msr & SATURN_UART_MSR_CTS);
    if (!s_cts_low_now) s_cts_wired = true;
    else if (s_cts_wired) S.cts_low++;
    traffic();
    roll_second();
    return 0;
}

void lt_line_end(void)
{
    K = s_lab_knobs;
    K.run = 0;
    s_lab_size = 0;
    if (lt_online()) send_cfg();
}

void lt_hang_up(void) { (void)leave(false); }
int lt_modem_open(void) { return s_open; }
const char* lt_connect_line(void) { return s_connect; }

int lt_redial(uint8_t ec, uint8_t comp, uint8_t mod, uint8_t rep, uint32_t* atd, uint8_t* fell_back)
{
    link_close();
    wait_fields(2u * g_fps);
    K.ec = ec < 3 ? ec : 0; K.comp = comp < 2 ? comp : 0; K.mod = mod < 5 ? mod : 0; K.rep = rep < 2 ? rep : 0;
    s_atd_fields = 0xFFFFFFFFu;         /* not measured: no dial reached ATD */
    bool ok = call_helper();
    *atd = s_atd_fields;
    *fell_back = s_fell_back;
    s_dirty = true;
    return ok;
}

void lt_exit(void) { exit_to_menu(); s_dirty = true; }
