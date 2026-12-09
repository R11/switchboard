/* lab.c - lab mode's steps (notes/lab-interface.md): the session, LAB_STEP to LAB_RESULT, pings, SD windows, and the
 * IDENT, LINE, DIAL, EXIT and END probes; FIFO and XOR are in labprobe.c, DECODE and SEAT in labseat.c. */

#include <string.h>

#include "lab.h"
#include "labclk.h"
#include "labint.h"
#include "lt.h"
#include "ltio.h"
#include "nlc.h"
#include "screen.h"
#include "smpcpad.h"

#ifndef LOBBY_VERSION
#define LOBBY_VERSION "dev"
#endif
#ifndef LT_COMMIT
#define LT_COMMIT "unknown"
#endif

#define LAB_CAPS    0x7FFu
#define STEP_MAX    1000             /* a LAB_STEP body: 29 bytes of head and the params */
#define SILENT_S    15u
#define RESEND_TRIES 10
#define DIAL_CMDS   16
#define DIAL_TEXT   201
#define DIAL_AT     768             /* each command's response waits in lab_body here until the body is built */

bool lab_on, lab_stamped;
void (*lab_dial_hook)(void);
uint32_t lab_session;
uint8_t lab_body[LAB_BODY_MAX] __attribute__((aligned(4)));
uint16_t lab_samp[LAB_SAMPLES];

enum { PH_IDLE, PH_WAIT_SD, PH_RUN, PH_RESULT, PH_DONE };
static const char* const k_probe[LAB_P_N] = { "IDENT", "LINE", "DIAL", "FIFO", "DECODE", "XOR", "SEAT", "EXIT", "END" };
static const char* const k_status[] = { "ok", "aborted", "aborted (B)", "budget spent", "unsupported", "bad params",
                                        "busy", "blob missing", "call lost", "helper silent", "SD error", "no Satiator",
                                        "no manifest" };

static struct {
    uint16_t seq, budget, arg;
    uint8_t  sstep, probe, attempt, phase, status, ack_status, flags, parts, part_next, tries, recorded;
    int      len, step_n;
    uint8_t* step;                   /* LAB_STEP's body as received, session included (R.req) */
    uint8_t  got[LAB_STAMP];         /* when it came */
    uint8_t  start[LAB_STAMP], common[LAB_COMMON];
    uint32_t start_irq, start_polled, start_field, sent_field;
    lt_counts_t c0;
} T;

static struct {
    uint8_t  step, grant, get, abort, pong, sdreq_out, ended;
    uint16_t grant_seq, grant_ms, get_len, pong_n;
    uint32_t get_off, sdreq_field, rx_bytes, rx_field, redial_at;
    uint8_t  pong_got[LAB_STAMP];
    uint8_t  req[STEP_MAX];
    int      req_n;
} R;

static struct {
    uint16_t steps, ok, unacked, windows, sd_errors;
} TOT;

#define TX_STAMPS 48
static uint32_t s_tx_field[TX_STAMPS];
static uint16_t s_tx_frt[TX_STAMPS], s_tx_seq[TX_STAMPS], s_tx_polled[TX_STAMPS];
static struct { uint8_t src; uint16_t seq, field, frt; } s_last_rx = { 0xFF, 0, 0, 0 };
static uint8_t s_b5_due;
static uint16_t s_b5_seq, s_line_size, s_line_dir;

static struct { uint8_t ec, comp, mod, rep, have; } s_last_dial;
uint16_t lab_probe_gap;
uint32_t lab_probe_ovr;

/* ---- samples ---- */

static int s_samp_n;
static uint32_t s_samp_seen, s_samp_rng;
static uint16_t s_samp_min, s_samp_max;

void lab_samp_reset(void)
{
    s_samp_n = 0;
    s_samp_seen = 0;
    s_samp_rng = 0x5A17u;
    s_samp_min = 0xFFFF;
    s_samp_max = 0;
}

void lab_sample(uint16_t v)
{
    if (v < s_samp_min) s_samp_min = v;
    if (v > s_samp_max) s_samp_max = v;
    s_samp_seen++;
    if (s_samp_n < LAB_SAMPLES) { lab_samp[s_samp_n++] = v; return; }
    uint32_t k = lw_rand(&s_samp_rng) % s_samp_seen;
    if (k < LAB_SAMPLES) lab_samp[k] = v;
}

int lab_samp_n(void) { return s_samp_n; }
uint32_t lab_samp_seen(void) { return s_samp_seen; }

void lab_samp_stats(uint16_t out[5])
{
    lw_stats16(lab_samp, s_samp_n, out);
    if (s_samp_n) { out[0] = s_samp_min; out[4] = s_samp_max; }
}

/* ---- sending ---- */

static void put_session(uint8_t* b, int* o) { lw_put32(b, o, lab_session); }

static void send_ack(uint16_t seq, uint8_t probe, uint8_t status, uint8_t flags, uint16_t arg)
{
    uint8_t b[24];
    int o = 0;
    put_session(b, &o);
    lw_put16(b, &o, seq);
    b[o++] = probe;
    b[o++] = status;
    labclk_put(b, &o);
    b[o++] = flags;
    lw_put16(b, &o, arg);
    lt_ctl(LAB_T_ACK, b, o);
}

static void send_sdreq(void)
{
    uint8_t b[8];
    int o = 0;
    put_session(b, &o);
    lw_put32(b, &o, labsd_pending());
    lt_ctl(LAB_T_SDREQ, b, o);
    R.sdreq_out = 1;
    R.sdreq_field = lab_fields;
}

/* One LAB_RESULT part: head, the common block, then its slice of the body. */
static int result_part(uint8_t* b, int part)
{
    int o = 0, at = part * LAB_PART_MAX, n = T.len - at < LAB_PART_MAX ? T.len - at : LAB_PART_MAX;
    put_session(b, &o);
    lw_put16(b, &o, T.seq);
    b[o++] = T.sstep; b[o++] = T.probe; b[o++] = T.attempt; b[o++] = T.status;
    b[o++] = (uint8_t)part; b[o++] = T.parts;
    memcpy(b + o, T.common, LAB_COMMON);
    o += LAB_COMMON;
    if (n > 0) { memcpy(b + o, lab_body + at, (size_t)n); o += n; }
    return o;
}

static void result_pump(void)
{
    uint8_t* b = (uint8_t*)lab_samp;
    if (T.phase != PH_RESULT || !lt_online()) return;
    while (T.part_next < T.parts && lt_txq_free() >= 1100u) {
        int n = result_part(b + 1, T.part_next);
        b[0] = LAB_T_RESULT;
        lt_ctl_head(b, n + 1, b + 1 + n);
        if (!T.recorded) labsd_add(LAB_R_RESULT, b, n + 1);
        if (++T.part_next == T.parts) { T.recorded = 1; T.sent_field = 0; }
    }
    if (T.part_next < T.parts) return;
    if (!T.sent_field) { if (lt_tx_idle()) T.sent_field = lab_fields ? lab_fields : 1; return; }
    if (lab_fields - T.sent_field < g_fps) return;
    if (++T.tries >= RESEND_TRIES) {
        T.phase = PH_DONE;
        TOT.unacked++;
        labsd_note(LAB_NOTE_UNACKED, T.seq);
        return;
    }
    T.part_next = 0;
}

/* ---- a step's frame ---- */

/* The missed fields' list (step 4, #20): the first MISS_MAX of a step, each its field from the step's start, run,
 * where the code polled next and how many edges it missed there; appended to the result body (MISS_MAGIC last). */
#define MISS_MAX 16
volatile uint8_t lab_where;
volatile uint32_t lab_run;
static uint8_t s_miss[MISS_MAX][6], s_miss_n, s_miss_on;
static uint32_t s_miss_irq;

void lab_field_polled(void)
{
    uint32_t f = lab_fields, d = f - s_miss_irq;
    s_miss_irq = f;
    if (!s_miss_on || d < 2 || s_miss_n >= MISS_MAX) return;
    uint8_t* e = s_miss[s_miss_n++];
    uint16_t at = (uint16_t)(f - T.start_field), run = (uint16_t)lab_run;
    e[0] = (uint8_t)(at >> 8); e[1] = (uint8_t)at; e[2] = (uint8_t)(run >> 8); e[3] = (uint8_t)run;
    e[4] = lab_where; e[5] = (uint8_t)(d - 1 > 255 ? 255 : d - 1);
}

static void step_start(void)
{
    int o = 0;
    tick_quiet();                       /* the polled count sees an edge the interrupt already counted (N3) */
    labclk_put(T.start, &o);
    T.start_irq = lab_fields;
    T.start_polled = g_frames;
    T.start_field = lab_fields;
    s_miss_irq = lab_fields;
    s_miss_n = 0;
    s_miss_on = 1;
    lab_where = LAB_AT_NONE;
    lab_run = 0;
    (void)labclk_tpf16(1);
    lt_counts(&T.c0, 1);
    lab_samp_reset();
    lab_probe_gap = 0;
    lab_probe_ovr = 0;
    R.abort = 0;
    R.rx_bytes = lt_rx_bytes();
    R.rx_field = lab_fields;
}

/* A counter since the step's start; one a new call reset (reset_test, a DIAL) counts from that call (N11). */
static uint32_t since(uint32_t now, uint32_t was) { return now >= was ? now - was : now; }

static void step_finish(int status, int len)
{
    lt_counts_t c;
    int o = 0;
    tick_quiet();                       /* a probe ends the moment the interrupt counted: poll that edge first */
    uint32_t irq = lab_fields - T.start_irq, polled = g_frames - T.start_polled;
    s_miss_on = 0;
    if (s_miss_n && len + 6 * s_miss_n + 3 <= LAB_BODY_MAX) {     /* entries, count, "MS" */
        memcpy(lab_body + len, s_miss, 6u * s_miss_n);
        len += 6 * s_miss_n;
        lab_body[len++] = s_miss_n;
        lab_body[len++] = 'M';
        lab_body[len++] = 'S';
    }
    lt_counts(&c, 1);
    memcpy(T.common, T.start, LAB_STAMP);
    o = LAB_STAMP;
    labclk_put(T.common, &o);
    int32_t miss = (int32_t)(irq - polled);         /* R13: signed; the polled count ahead is negative */
    lw_put16(T.common, &o, (uint16_t)(miss > 32767 ? 32767 : miss < -32768 ? -32768 : miss));
    lw_put32(T.common, &o, labclk_tpf16(0));
    lw_put16(T.common, &o, c.gap_max > lab_probe_gap ? c.gap_max : lab_probe_gap);
    lw_put32(T.common, &o, c.draw_ticks - T.c0.draw_ticks);
    lw_put16(T.common, &o, since(c.oe, T.c0.oe) + lab_probe_ovr);
    lw_put16(T.common, &o, since(c.fe, T.c0.fe));
    lw_put16(T.common, &o, since(c.bad, T.c0.bad));
    T.status = (uint8_t)status;
    T.len = len;
    T.parts = (uint8_t)(len ? (len + LAB_PART_MAX - 1) / LAB_PART_MAX : 1);
    T.part_next = T.tries = T.recorded = 0;
    T.sent_field = 0;
    T.phase = PH_RESULT;
    TOT.steps++;
    TOT.ok += status == LAB_OK;
    if (status == LAB_BUTTON) labsd_note(LAB_NOTE_BUTTON, T.seq);
    if (status == LAB_SILENT) labsd_note(LAB_NOTE_SILENT, T.seq);
    if (status == LAB_CALL_LOST) labsd_note(LAB_NOTE_CALL_LOST, T.seq);
    lt_draw();
}

static int fields_up(uint32_t since, uint32_t n) { return lab_fields - since >= n; }

static int field_checks(void)
{
    if (R.abort) return LAB_ABORTED;
    if (lt_presses() & PAD_B) return LAB_BUTTON;
    if (T.budget && fields_up(T.start_field, (uint32_t)T.budget * g_fps)) return LAB_BUDGET;
    const saturn_uart16550_t* u = lt_uart();
    if (!u || !(saturn_uart_reg_read(u, SATURN_UART_MSR) & SATURN_UART_MSR_DCD)) return LAB_CALL_LOST;
    return 0;
}

int lab_service(void)
{
    static uint32_t at, drawn;
    tick_quiet();
    lt_svc();
    if (g_frames == at) return 0;
    at = g_frames;
    uint32_t rx = lt_rx_bytes();
    if (rx != R.rx_bytes) { R.rx_bytes = rx; R.rx_field = lab_fields; }
    else if (fields_up(R.rx_field, SILENT_S * g_fps)) return LAB_SILENT;
    if (g_frames - drawn >= 30u) { drawn = g_frames; lt_draw(); }
    return field_checks();
}

int lab_raw_service(void)
{
    static uint32_t at;
    tick_quiet();
    if (g_frames == at) return 0;
    at = g_frames;
    return field_checks();
}

void lab_after_timed(void)
{
    lt_svc_rebase();
    labclk_next_field();
}

/* ---- IDENT, LINE, DIAL, END ---- */

static int put_str(uint8_t* b, int o, const char* s, int max)
{
    int n = (int)strnlen(s, (size_t)max);
    b[o++] = (uint8_t)n;
    memcpy(b + o, s, (size_t)n);
    return o + n;
}

int lab_go_tail(uint8_t* b, int room)
{
    int o = 0;
    if (room < 24) return 0;
    b[o++] = LAB_VER;
    lw_put32(b, &o, LAB_CAPS);
    b[o++] = LAB_WIRE;
    return put_str(b, o, LOBBY_VERSION "-" LT_COMMIT, 16);
}

static int ident_body(void)
{
    uint8_t h[LAB_MAN_AT];
    int o = 0;
    o = put_str(h, o, LOBBY_VERSION, 16);
    o = put_str(h, o, LT_COMMIT, 16);
    h[o++] = LAB_GO_VER;
    h[o++] = LAB_VER;
    lw_put32(h, &o, LAB_CAPS);
    h[o++] = LAB_WIRE;
    h[o++] = lab_card.sat;
    h[o++] = lab_card.fw_len;
    memcpy(h + o, lab_card.fw, lab_card.fw_len);
    o += lab_card.fw_len;
    h[o++] = lab_card.aether;
    h[o++] = lab_card.man_status;
    lw_put16(h, &o, lab_card.man_len);
    lw_put32(h, &o, lab_card.man_crc);
    memmove(lab_body + o, lab_man(), lab_card.man_len);
    memcpy(lab_body, h, (size_t)o);
    return o + lab_card.man_len;
}

static void ident_finish(void)
{
    uint8_t head[5];
    int o = 0, len = ident_body();
    int status = lab_card.sat != 1 ? LAB_NO_SATIATOR : lab_card.man_status;
    head[o++] = 1;
    lw_put32(head, &o, lab_session);
    labsd_add2(LAB_R_HEAD, head, o, lab_body, len);
    labsd_add2(LAB_R_STEP, T.step, T.step_n, T.got, LAB_STAMP);
    if (lab_card.sat) labsd_add(LAB_R_SDW, T.common, 15);
    step_finish(status, len);
}

static int line_check(int n) { return n >= 8 ? LAB_OK : LAB_BAD_PARAMS; }

static int line_run(const uint8_t* p, int* len)
{
    uint16_t size = lw_get16(p), fields = lw_get16(p + 5), out[5];
    lt_counts_t a, b;
    int o = 0, st = 0;
    lt_counts(&a, 0);
    lab_stamped = p[7] != 0;
    s_b5_due = 0;
    s_line_size = size;
    s_line_dir = p[3];
    lt_line_begin(size, p[2], p[3], p[4]);
    uint32_t f0 = g_frames, last = g_frames;
    while (!(st = lab_service()))
        if (g_frames != last) {
            last = g_frames;
            if ((st = lt_line_field())) break;
            if (g_frames - f0 >= fields) break;
        }
    lt_line_end();
    for (uint32_t f = g_frames; !st && g_frames - f < g_fps / 2u; ) st = lab_service();     /* echoes in flight */
    lab_stamped = false;
    lt_counts(&b, 0);
    lw_put32(lab_body, &o, b.up_b - a.up_b);
    lw_put32(lab_body, &o, b.down_b - a.down_b);
    lw_put32(lab_body, &o, b.up_p - a.up_p);
    lw_put32(lab_body, &o, b.down_p - a.down_p);
    lw_put32(lab_body, &o, b.gaps - a.gaps);
    lw_put32(lab_body, &o, b.resends - a.resends);
    lw_put32(lab_body, &o, b.skipped - a.skipped);
    lw_put32(lab_body, &o, b.cts_low == 0xFFFFFFFFu ? 0xFFFFFFFFu : b.cts_low - (a.cts_low == 0xFFFFFFFFu ? 0 :
                                                                                  a.cts_low));
    lw_put16(lab_body, &o, lab_samp_seen() > 0xFFFF ? 0xFFFF : lab_samp_seen());
    lab_samp_stats(out);
    for (int i = 0; i < 5; i++) lw_put16(lab_body, &o, out[i]);
    *len = o;
    return st;
}

static struct {
    uint16_t at[DIAL_CMDS];         /* each command's text in the step's params */
    uint8_t flags[DIAL_CMDS], len[DIAL_CMDS], res[DIAL_CMDS], n;
} D;

static const uint8_t* params(int* n);

static char* dial_text(int i) { return (char*)lab_body + DIAL_AT + i * DIAL_TEXT; }


/* A command that changes a modem for good is refused, in any case and anywhere in the line (#20, as the lab answer
 * wrapper's refused()): &W, &Y, &Z, ** and a %! write; only the %!aa peek (two hex digits) is allowed. A modem
 * ignores spaces in a command line (V.250), so they are dropped first: AT& W is AT&W. */
#if defined(__clang__)                  /* clang has no optimize attribute (a host test build on macOS, -Werror) */
#define LAB_SMALL __attribute__((noinline))
#else
#define LAB_SMALL __attribute__((noinline, optimize("Os")))
#endif
static LAB_SMALL int refused(const uint8_t* p, int len)
{
    uint8_t s[64];                      /* the command without spaces or tabs, lower case (& * % ! digits keep 0x20) */
    int n = 0;
    for (int i = 0; i < len && n < (int)sizeof(s); i++)
        if (p[i] != ' ' && p[i] != '\t') s[n++] = (uint8_t)(p[i] | 0x20);
    for (int i = 0; i + 1 < n; i++) {
        uint8_t a = s[i], b = s[i + 1];
        if ((a == '&' && (b == 'w' || b == 'y' || b == 'z')) || (a == '*' && b == '*')) return 1;
        if (a == '%' && b == '!') {
            int h = 0;
            while (i + 2 + h < n && ((uint8_t)(s[i + 2 + h] - '0') < 10 || (uint8_t)(s[i + 2 + h] - 'a') < 6)) h++;
            if (h != 2) return 1;
        }
    }
    return 0;
}

static int dial_check(const uint8_t* p, int n)
{
    if (n < 6 || p[1] > 2 || p[2] > 1 || p[3] > 4 || p[4] > 1 || p[5] > DIAL_CMDS) return LAB_BAD_PARAMS;
    int o = 6;
    D.n = p[5];
    for (int i = 0; i < D.n; i++) {
        if (o + 2 > n || o + 2 + p[o + 1] > n || p[o + 1] > 60 || p[o] > 2) return LAB_BAD_PARAMS;
        for (int k = 0; k < p[o + 1]; k++)
            if (p[o + 2 + k] < 0x20 || p[o + 2 + k] > 0x7E) return LAB_BAD_PARAMS;
        if (refused(p + o + 2, p[o + 1])) return LAB_BAD_PARAMS;
        D.flags[i] = p[o];
        D.len[i] = p[o + 1];
        D.at[i] = (uint16_t)(o + 2);
        o += 2 + p[o + 1];
    }
    return LAB_OK;
}

static void dial_cmd(int i)
{
    char cmd[64];
    int n;
    memcpy(cmd, params(&n) + D.at[i], D.len[i]);
    cmd[D.len[i]] = '\0';
    D.res[i] = (uint8_t)nlc_cmd_text(cmd, 0, 0, dial_text(i), DIAL_TEXT);
}

static void dial_hook(void)
{
    for (int i = 0; i < D.n; i++)
        if (D.flags[i] == 1) dial_cmd(i);
}

static int dial_run(const uint8_t* p, int* len)
{
    uint32_t atd = 0;
    uint8_t fell = 0;
    int o = 0;
    int32_t m0 = (int32_t)(lab_fields - g_frames);      /* the dial's blocking modem I/O stops the polled count */
    for (int i = 0; i < D.n; i++) { D.res[i] = 0; dial_text(i)[0] = '\0'; }
    lt_hang_up();
    /* 00 and 02 before the dial's own ATZ, so a probe never changes the call it dials (R15) */
    if (lt_modem_open())
        for (int i = 0; i < D.n; i++)
            if (D.flags[i] != 1) dial_cmd(i);
    s_last_dial.ec = p[1]; s_last_dial.comp = p[2]; s_last_dial.mod = p[3]; s_last_dial.rep = p[4];
    s_last_dial.have = 1;
    lab_dial_hook = dial_hook;
    int up = lt_redial(p[1], p[2], p[3], p[4], &atd, &fell);
    lab_dial_hook = 0;
    m0 = (int32_t)(lab_fields - g_frames) - m0;
    lab_body[o++] = p[0];
    lab_body[o++] = D.n;
    for (int i = 0; i < D.n; i++) {
        lab_body[o++] = D.flags[i];
        lab_body[o++] = D.res[i];
        int n = (int)strnlen(dial_text(i), 200);
        lab_body[o++] = (uint8_t)n;
        memmove(lab_body + o, dial_text(i), (size_t)n);
        o += n;
    }
    o = put_str(lab_body, o, lt_connect_line(), 40);
    lw_put16(lab_body, &o, atd == 0xFFFFFFFFu ? 0xFFFF : atd > 0xFFFE ? 0xFFFE : atd);
    lab_body[o++] = fell;
    lw_put16(lab_body, &o, (uint16_t)(m0 > 32767 ? 32767 : m0));
    *len = o;
    if (!up) R.redial_at = g_frames + 20u * g_fps;
    return up ? LAB_OK : LAB_CALL_LOST;
}

static int end_body(void)
{
    int o = 0;
    lw_put16(lab_body, &o, TOT.steps);
    lw_put16(lab_body, &o, TOT.ok);
    lw_put16(lab_body, &o, TOT.unacked);
    lw_put32(lab_body, &o, labsd_written());
    lw_put16(lab_body, &o, TOT.windows);
    lw_put16(lab_body, &o, TOT.sd_errors);
    lw_put32(lab_body, &o, labsd_pending());
    labsd_add(LAB_R_END, lab_body, o);
    return o;
}

/* ---- steps in ---- */

static int check(const uint8_t* p, int n, uint8_t* flags, uint16_t* arg)
{
    switch (T.probe) {
    case LAB_P_IDENT: case LAB_P_EXIT: *flags = LAB_ACK_SD; return LAB_OK;
    case LAB_P_END: return LAB_OK;
    case LAB_P_LINE: return line_check(n);
    case LAB_P_DIAL: return dial_check(p, n);
    case LAB_P_FIFO: return lab_fifo_check(p, n, flags);
    case LAB_P_XOR: return lab_xor_check(p, n);
    case LAB_P_DECODE: return lab_decode_check(p, n, arg);
    case LAB_P_SEAT: return lab_seat_check(p, n, flags, arg);
    default: return LAB_UNSUPPORTED;
    }
}

static const uint8_t* params(int* n)
{
    *n = lw_get16(T.step + 27);
    if (29 + *n > T.step_n) *n = T.step_n - 29;
    return T.step + 29;
}

static void begin_step(void)
{
    uint8_t flags = 0;
    uint16_t arg = 0;
    int n, o = 0;
    T.step = R.req;
    T.step_n = R.req_n;
    T.seq = lw_get16(T.step + 4);
    T.sstep = T.step[6]; T.probe = T.step[7]; T.attempt = T.step[8];
    T.budget = lw_get16(T.step + 25);
    labclk_put(T.got, &o);
    const uint8_t* p = params(&n);
    int st = n < 0 ? LAB_BAD_PARAMS : check(p, n, &flags, &arg);
    if (T.probe != LAB_P_IDENT) labsd_add2(LAB_R_STEP, T.step, T.step_n, T.got, LAB_STAMP);
    T.flags = st == LAB_OK ? flags : 0;
    T.ack_status = (uint8_t)st;
    T.arg = arg;
    T.parts = 0;
    T.status = (uint8_t)st;
    if (st == LAB_OK) step_start();
    send_ack(T.seq, T.probe, (uint8_t)st, T.flags, arg);
    T.phase = st != LAB_OK ? PH_DONE : flags & LAB_ACK_SD ? PH_WAIT_SD : PH_RUN;
    lt_say(C_CYAN, "Lab: a step from the helper");
}

static void wait_tx_idle(void)
{
    for (uint32_t f = g_frames; !lt_tx_idle() && g_frames - f < 2u * g_fps; ) { tick_quiet(); lt_svc(); }
}

static void run_step(void)
{
    int n, len = 0, st;
    const uint8_t* p = params(&n);
    if (T.probe == LAB_P_IDENT) { ident_finish(); return; }
    if (T.flags & LAB_ACK_RAW) wait_tx_idle();
    /* irq u8 after FIFO's, DECODE's and XOR's params (absent: 1): 0 runs the step on the polled count only */
    static const uint8_t k_irq_at[LAB_P_N] = { [LAB_P_FIFO] = 11, [LAB_P_DECODE] = 10, [LAB_P_XOR] = 4 };
    int at = k_irq_at[T.probe];
    if (at && at < n && !p[at]) labclk_off();
    switch (T.probe) {
    case LAB_P_LINE: st = line_run(p, &len); break;
    case LAB_P_DIAL: st = dial_run(p, &len); break;
    case LAB_P_FIFO: st = lab_fifo_run(p, &len); break;
    case LAB_P_XOR: st = lab_xor_run(p, &len); break;
    case LAB_P_DECODE: st = lab_decode_run(p, &len); break;
    case LAB_P_SEAT: st = lab_seat_run(p, &len); break;
    case LAB_P_END: len = end_body(); st = LAB_OK; R.ended = 1; break;
    default: st = LAB_UNSUPPORTED; break;
    }
    labclk_on();                        /* back on for the step's end (nothing when it was never off) */
    if (T.flags & LAB_ACK_RAW) lt_parser_lab(1);    /* a packet the window cut off is not the stream's (N6) */
    step_finish(st, len);
}

static void new_session(uint32_t ses)
{
    lab_session = ses;
    memset(&T, 0, sizeof(T));
    memset(&TOT, 0, sizeof(TOT));
    R.sdreq_out = R.get = R.ended = 0;
    labsd_new_session();
    if (!lab_on) {
        lab_on = true;
        labclk_on();
        lt_parser_lab(1);
    }
}

void lab_ctrl(uint8_t type, const uint8_t* b, int n)
{
    uint8_t got[LAB_STAMP];
    int o = 0;
    labclk_put(got, &o);
    if (n < 4) return;
    uint32_t ses = lw_get32(b);
    if (type == LAB_T_STEP) {
        if (n < 29 || n > STEP_MAX) return;
        uint16_t seq = lw_get16(b + 4);
        if (!lab_on || ses != lab_session) {
            if (b[7] != LAB_P_IDENT) return;
            new_session(ses);
        } else if (seq == T.seq && T.phase != PH_IDLE) {
            if (T.parts && (T.phase == PH_RESULT || T.phase == PH_DONE)) {
                T.phase = PH_RESULT;
                T.part_next = T.tries = 0;
                T.sent_field = 0;
            } else {
                send_ack(T.seq, T.probe, T.ack_status, T.flags, T.arg);
            }
            return;
        } else if (T.phase == PH_WAIT_SD || T.phase == PH_RUN) {
            send_ack(seq, b[7], LAB_BUSY, 0, 0);
            return;
        }
        memcpy(R.req, b, (size_t)n);
        R.req_n = n;
        R.step = 1;
        return;
    }
    if (!lab_on || ses != lab_session) return;
    switch (type) {
    case LAB_T_ABORT:
        if (n >= 7 && (lw_get16(b + 4) == 0xFFFF || lw_get16(b + 4) == T.seq)) R.abort = 1;
        if (n >= 7 && b[6] == 2) lt_say(C_RED, "Lab: the helper stopped (see its log)");    /* N7 */
        break;
    case LAB_T_PING:
        if (n < 6) break;
        R.pong_n = lw_get16(b + 4);
        memcpy(R.pong_got, got, LAB_STAMP);
        R.pong = 1;
        break;
    case LAB_T_GRANT:
        if (n < 8) break;
        R.grant_seq = lw_get16(b + 4);
        R.grant_ms = lw_get16(b + 6);
        R.grant = 1;
        break;
    case LAB_T_LOAD:
        if (n >= 9) lab_blob_piece(b[4], lw_get16(b + 5), lw_get16(b + 7), b + 9, n - 9);
        break;
    case LAB_T_GET:
        if (n >= 10) { R.get_off = lw_get32(b + 4); R.get_len = lw_get16(b + 8); R.get = 1; }
        break;
    default: break;
    }
}

/* ---- stamped packets (LINE) ---- */

bool lab_b5_due(void)
{
    if (s_b5_due >= 8) return false;
    s_b5_due++;
    return true;
}

static void send_pong(void)
{
    uint8_t b[24];
    int o = 0;
    put_session(b, &o);
    lw_put16(b, &o, R.pong_n);
    memcpy(b + o, R.pong_got, LAB_STAMP);
    o += LAB_STAMP;
    labclk_put(b, &o);
    b[o++] = T.phase == PH_RUN ? 1 : 0;
    lw_put16(b, &o, T.seq);
    lt_ctl(LAB_T_PONG, b, o);
    R.pong = 0;
}

static void send_b5(void)
{
    uint8_t h[13], pkt[LT_MAX];
    uint32_t f;
    uint16_t t;
    int o = 0;
    labclk_now(&f, &t);
    lw_put16(h, &o, s_b5_seq);
    lw_put16(h, &o, f);
    lw_put16(h, &o, t);
    h[o++] = s_last_rx.src;
    lw_put16(h, &o, s_last_rx.seq);
    lw_put16(h, &o, s_last_rx.field);
    lw_put16(h, &o, s_last_rx.frt);
    s_tx_field[s_b5_seq % TX_STAMPS] = f;
    s_tx_frt[s_b5_seq % TX_STAMPS] = t;
    s_tx_seq[s_b5_seq % TX_STAMPS] = s_b5_seq;
    s_tx_polled[s_b5_seq % TX_STAMPS] = (uint16_t)g_frames;
    int total = s_line_dir == 1 || s_line_size < 16 ? 16 : s_line_size;
    (void)lt_queue(pkt, lt_pack(pkt, LT_STAMPED_UP, h, o, total));
    s_b5_seq++;
    s_b5_due--;
}

void lab_tx_ready(void)
{
    if (R.pong) send_pong();
    else if (s_b5_due && lab_stamped) send_b5();
}

void lab_stamped_rx(uint8_t sync, const uint8_t* h, int n)
{
    uint32_t f;
    uint16_t t;
    labclk_now(&f, &t);
    if (sync == LT_STAMPED_ECHO && n >= 2) {
        uint16_t seq = lw_get16(h);
        s_last_rx.src = 0;
        s_last_rx.seq = seq;
        int k = seq % TX_STAMPS;
        if (s_tx_seq[k] == seq && lab_stamped) {
            lab_sample((uint16_t)lw_span256(s_tx_field[k], s_tx_frt[k], f, t, labclk_tpf16(0)));
            lt_on_echo((uint8_t)seq, s_tx_polled[k]);
        }
    } else if (sync == LT_STAMPED_PEER && n >= 8) {
        s_last_rx.src = h[0];
        s_last_rx.seq = lw_get16(h + 1);
        lt_on_peer(h[0], h[2], lw_get16(h + 3), h[7]);
    } else {
        return;
    }
    s_last_rx.field = (uint16_t)f;
    s_last_rx.frt = t;
}

void lab_echo_fields(int rtt)
{
    if (T.phase == PH_RUN && T.probe == LAB_P_LINE) lab_sample((uint16_t)(rtt < 0 ? 0 : rtt > 255 ? 0xFFFE : rtt * 256));
}

/* ---- the loop ---- */

static void grant(void)
{
    uint8_t done[24], data[904];
    int o = 0, dn = 0;
    uint16_t seq = R.grant_seq, ms = R.grant_ms;
    R.grant = 0;
    int ident = T.phase == PH_WAIT_SD && seq == T.seq && T.probe == LAB_P_IDENT;
    int exiting = T.phase == PH_WAIT_SD && seq == T.seq && T.probe == LAB_P_EXIT;
    if (T.phase == PH_RESULT && seq == T.seq) T.phase = PH_DONE;
    if (ident && !ms) return;               /* the card facts wait for a window with time in it */
    if (exiting) labsd_note(LAB_NOTE_EXIT, 0);
    if (ms) {
        put_session(done, &o);
        int st = labsd_window(ms, ident, R.get_off, R.get ? R.get_len : 0, data, &dn, done + o);
        TOT.windows++;
        TOT.sd_errors += st != LAB_OK;
        int k = o + 15;
        lw_put32(done, &k, labsd_pending());        /* what still waits: the helper drains it before a step */
        lt_ctl(LAB_T_SDDONE, done, k);
        if (ident) memcpy(T.common, done + 4, 15);          /* recorded behind HEAD; common is made later */
        else labsd_add(LAB_R_SDW, done + 4, 15);
        if (R.get) {
            uint8_t b[912];
            int k = 0;
            b[k++] = LAB_T_DATA;
            put_session(b, &k);
            lw_put32(b, &k, R.get_off);
            memcpy(b + k, data, (size_t)dn);
            lt_ctl_head(b, k + dn, (uint8_t*)lab_samp);
            R.get = 0;
        }
        R.sdreq_out = 0;
    }
    if (ident) T.phase = PH_RUN;
    if (exiting) {
        T.phase = PH_DONE;
        lt_exit();
    }
}

void lab_poll(void)
{
    if (R.redial_at && !lt_online() && (int32_t)(g_frames - R.redial_at) >= 0) {
        uint32_t atd;
        uint8_t fell;
        R.redial_at = 0;
        labsd_note(LAB_NOTE_REDIAL, 0);
        if (!lt_redial(s_last_dial.ec, s_last_dial.comp, s_last_dial.mod, s_last_dial.rep, &atd, &fell))
            R.redial_at = g_frames + 20u * g_fps;
    }
    if (!lt_online()) return;
    /* A packet's bytes come together: one left part-read through a second with no byte is junk (a raw window's
     * leftovers), and the GRANTs the helper sends 2 s apart must not fill it (rehearsal 1, N6). */
    uint32_t rx = lt_rx_bytes();
    if (rx != R.rx_bytes) { R.rx_bytes = rx; R.rx_field = lab_fields; }
    else if (fields_up(R.rx_field, g_fps)) { R.rx_field = lab_fields; lt_parser_lab(1); }
    if (R.step) { R.step = 0; begin_step(); }
    if (T.phase == PH_WAIT_SD && T.budget && fields_up(T.start_field, (uint32_t)T.budget * g_fps)) {
        if (T.probe == LAB_P_IDENT) { ident_finish(); T.status = LAB_BUDGET; }
        else { T.phase = PH_DONE; if (T.probe == LAB_P_EXIT) lt_exit(); }
    }
    if (T.phase == PH_RUN) run_step();
    if (R.grant) grant();
    result_pump();
    int idle = T.phase == PH_IDLE || T.phase == PH_DONE;
    if (idle && labsd_enabled() && (labsd_due() || R.get) &&
        (!R.sdreq_out || fields_up(R.sdreq_field, 3u * g_fps)))
        send_sdreq();
}

void lab_call_lost(void)
{
    if (!R.redial_at) R.redial_at = g_frames + 3u * g_fps;
}

void lab_call_up(void)
{
    lt_parser_lab(1);
    s_b5_due = 0;
    if (T.phase == PH_RESULT) { T.part_next = 0; T.sent_field = 0; }
    R.rx_bytes = lt_rx_bytes();
    R.rx_field = lab_fields;
}

bool lab_input(uint16_t in)
{
    (void)in;
    return true;
}

int lab_final(void) { return R.ended && T.probe == LAB_P_END; }

int lab_draw(int r)
{
    char b[41];
    int r0 = r;
    lt_fmt(b, sizeof(b), "LAB session %x", (unsigned)lab_session);
    scr_row(r++, 0, C_CYAN, b);
    if (T.probe < LAB_P_N && T.phase != PH_IDLE)
        lt_fmt(b, sizeof(b), "S%u %s seq %u try %u", (unsigned)T.sstep, k_probe[T.probe], (unsigned)T.seq,
               (unsigned)T.attempt);
    else
        lt_fmt(b, sizeof(b), "waiting for a step");
    scr_row(r++, 0, C_WHITE, b);
    lt_fmt(b, sizeof(b), "%s: %s", T.phase == PH_RUN ? "running" : T.phase == PH_WAIT_SD ? "SD window?" :
           T.phase == PH_RESULT ? "result sent" : "done", T.status < 13 ? k_status[T.status] : "?");
    scr_row(r++, 0, T.status ? C_RED : C_GREEN, b);
    lt_fmt(b, sizeof(b), "record %s", labsd_enabled() ? labsd_path() : "none (no Satiator)");
    scr_row(r++, 0, C_DIM, b);
    lt_fmt(b, sizeof(b), "written %u B, waiting %u B", (unsigned)labsd_written(), (unsigned)labsd_pending());
    scr_row(r++, 0, C_DIM, b);
    if (R.ended && T.probe == LAB_P_END) {
        /* Both lines count the steps before END (rehearsal 2, O4: the disc's counted END itself): the disc's as END's
         * body, the steps it ran and their status 0; the helper's from END's params, its attempts and those its
         * checker passed (N12) */
        scr_row(r++, 0, C_CYAN, "SUMMARY of the steps before END");
        lt_fmt(b, sizeof(b), "DISC: ran %u, status ok %u, unacked %u", (unsigned)TOT.steps - 1u,
               (unsigned)TOT.ok - (T.status == LAB_OK), (unsigned)TOT.unacked);
        scr_row(r++, 0, C_YELLOW, b);
        int n;
        const uint8_t* p = params(&n);
        if (n >= 4) {
            lt_fmt(b, sizeof(b), "HELPER CHECK: %u of %u attempts passed", lw_get16(p), lw_get16(p + 2));
            scr_row(r++, 0, lw_get16(p) == lw_get16(p + 2) ? C_GREEN : C_RED, b);
        }
        /* the helper's measurements (#20 step 2): n u8, then n lines of len u8 + ASCII, after its counts */
        for (int i = 0, o = 5, k = n >= 5 ? p[4] : 0; i < k && o < n && r < 28; i++) {
            int len = p[o] < 38 ? p[o] : 38;
            if (o + 1 + len > n) break;
            memcpy(b, p + o + 1, (size_t)len);
            b[len] = 0;
            scr_row(r++, 0, C_WHITE, b);
            o += 1 + p[o];
        }
    } else {
        scr_row(r++, 0, C_DIM, "B aborts a running step");
    }
    return r - r0;
}
