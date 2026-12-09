/* clab_main.c - linktest's lab mode (lab.c, labsd.c, labprobe.c, labseat.c, labwire.c) on the host for test_lab: a
 * fake clock (FIELD ticks a field), a fake UART with a 16-byte FIFO fed by a paced line, and a fake Satiator on a host
 * folder. stdin, one command a line:
 *   card DIR | nocard         the Satiator's SD folder, or none
 *   ctrl HEX                  an LT_CTRL head (type, body) for lab_ctrl, as svc() passes it
 *   stamped HEX               a B6 or B7 packet's sync then head, for lab_stamped_rx
 *   poll [N]                  lab_poll() N times, a field apart (a tick_quiet before each, as the main loop)
 *   line N                    the line brings N bytes a field from now on
 *   send HEX / sendat F HEX   bytes on the line, now or from F fields from now
 *   atd N | dialblock N        lt_redial's ATD -> CONNECT fields (4294967295: not measured), and the fields its
 *                             blocking modem I/O keeps from the polled count
 *   errors O F B NO NF NB      the link test's overruns, framing errors and bad packets now, and after a redial
 *   draw                      lab_draw: "ROW row colour text" each
 *   press | dcd 0/1 | now | mark NAME (prints "MARK NAME") | exists PATH (in the card: "EXISTS 0/1")
 *   vblank T                  from now on a field edge is visible to tick_quiet only for T ticks (VBlank), as TVSTAT's
 *                             bit: a poll later than that never sees it (0, the default: every edge is seen)
 *   phase T                   tick_quiet until T ticks into a field (the next one when past T already)
 *   dropedge N                the field edge N fields from now is never seen by tick_quiet (a forced miss)
 *   quietcost T               ticks a tick_quiet costs (40, the default)
 *   gaps                      "GAPS max over": the longest span between two tick_quiet calls since the last "gaps", and
 *                             how many outlasted "vblank T"
 *   txbyte T                  from now on each byte written to THR takes T ticks to leave the transmit FIFO, and LSR's
 *                             THRE/TEMT are set only once it is empty (0, the default: always empty)
 *   crc HEX | seal TYPE HEX | stats V... | hist V... | span FA TA FB TB TPF16 | padat RUN HEX | rand SEED N
 *                             labwire.c's pure functions, one answer line each
 * The interrupt counts a field at its edge; the polled count (g_frames) at the next tick_quiet, as on the Saturn.
 * stdout: "TX hex" (every control head sent), "PKT hex" (lt_queue), "UP hex" (UART writes since the last command),
 * "F field frt", "EXIT", "REDIAL" (the dial's ATZ), "AT cmd" (a DIAL command sent), "SAY colour text", "PARSER 1" (the stream parser set to lab mode, a packet in
 * progress dropped). */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>

#include "linktest/lab.h"
#include "linktest/labclk.h"
#include "linktest/labint.h"
#include "linktest/lt.h"
#include "linktest/ltio.h"
#include "linktest/screen.h"
#include "nlc.h"
#include "satcmd.h"

#define FIELD 3730u                  /* phi/128 ticks a field (NTSC) */

uint32_t g_frames, g_fps = 60;
volatile uint32_t lab_fields;
static uint32_t s_edges;            /* field edges the polled count has not seen yet: tick_quiet sees them */
static uint32_t s_vblank;           /* "vblank T": an edge is seen only within T ticks of it */
static uint32_t s_quiet_cost = 40;  /* "quietcost T" */
static uint32_t s_drop;             /* "dropedge N": lab_fields at which an edge goes unseen (0: none) */
static uint32_t s_txbyte;           /* "txbyte T": ticks a byte takes to leave the transmit FIFO */
static uint64_t s_tx_end;           /* when the transmit FIFO is empty */
static uint64_t s_poll_at, s_gap_max, s_gap_over;   /* "gaps": the spans between tick_quiet calls */
volatile uint8_t lab_clk_on;
static uint64_t s_now, s_field_at;
static uint8_t s_fifo[16], s_fn, s_oe, s_dcd = 1, s_press;
static uint8_t s_line[1 << 16];
static uint64_t s_line_t[1 << 16], s_line_last;
static uint32_t s_ln, s_lh, s_per_field = 24, s_rx_bytes, s_atd = 600, s_dial_block;
static uint32_t s_err[3], s_err_call[3];    /* the link test's oe, fe, bad; and what a new call's start leaves */
static uint8_t s_up[1 << 16];
static uint32_t s_upn;
static saturn_uart16550_t s_uart;

static void hex(const char* tag, const uint8_t* p, int n)
{
    printf("%s ", tag);
    for (int i = 0; i < n; i++) printf("%02x", p[i]);
    printf("\n");
}

static void advance(uint32_t ticks)
{
    s_now += ticks;
    while (s_lh < s_ln && s_line_t[s_lh] <= s_now) {
        if (s_fn == 16) s_oe = 1;
        else s_fifo[s_fn++] = s_line[s_lh];
        s_lh++;
    }
    while (s_now - s_field_at >= FIELD) {
        s_field_at += FIELD;
        lab_fields++;               /* the interrupt counts the field at once */
        s_edges++;
    }
}

static void line_add(uint64_t from, const uint8_t* p, int n)
{
    uint64_t gap = FIELD / s_per_field;
    for (int i = 0; i < n && s_ln < sizeof(s_line); i++) {
        uint64_t t = s_line_last + gap > from ? s_line_last + gap : from;
        s_line_last = t;
        s_line_t[s_ln] = t;
        s_line[s_ln++] = p[i];
    }
}

uint8_t saturn_uart_reg_read(const saturn_uart16550_t* u, int reg)
{
    (void)u;
    advance(1);
    if (reg == SATURN_UART_RBR) {
        uint8_t b = s_fifo[0];
        if (!s_fn) return 0;
        memmove(s_fifo, s_fifo + 1, --s_fn);
        s_rx_bytes++;
        return b;
    }
    if (reg == SATURN_UART_LSR) {
        uint8_t v = (uint8_t)((s_now >= s_tx_end ? 0x60 : 0) | (s_fn ? 1 : 0) | (s_oe ? 2 : 0));
        s_oe = 0;
        return v;
    }
    if (reg == SATURN_UART_MSR) return (uint8_t)(0x10 | (s_dcd ? 0x80 : 0));
    return 0;
}

void saturn_uart_reg_write(const saturn_uart16550_t* u, int reg, uint8_t v)
{
    (void)u;
    advance(1);
    if (reg == SATURN_UART_THR && s_upn < sizeof(s_up)) s_up[s_upn++] = v;
    if (reg == SATURN_UART_THR) s_tx_end = (s_tx_end > s_now ? s_tx_end : s_now) + s_txbyte;
}

/* ---- the clock ---- */

void labclk_on(void) { if (!lab_clk_on) printf("CLK 1\n"); lab_clk_on = 1; }
void labclk_off(void) { if (lab_clk_on) printf("CLK 0\n"); lab_clk_on = 0; }
uint16_t labclk_frt(void) { advance(1); return (uint16_t)s_now; }
void labclk_now(uint32_t* f, uint16_t* t) { advance(1); *f = lab_fields; *t = (uint16_t)(s_now - s_field_at); }
void labclk_put(uint8_t* b, int* o)
{
    uint32_t f;
    uint16_t t;
    labclk_now(&f, &t);
    lw_put32(b, o, f);
    lw_put16(b, o, t);
}
uint32_t labclk_tpf16(int restart) { (void)restart; return FIELD * 16u; }
void labclk_fast(int on) { (void)on; }
void tick_quiet(void)
{
    uint64_t g = s_now - s_poll_at;
    if (s_poll_at && g > s_gap_max) s_gap_max = g;
    if (s_poll_at && s_vblank && g > s_vblank) s_gap_over++;
    advance(s_quiet_cost);
    s_poll_at = s_now;
    if (s_vblank && s_edges) s_edges = s_now - s_field_at <= s_vblank;     /* only the last edge, in its VBlank */
    if (s_drop && s_edges && lab_fields >= s_drop) { s_edges--; s_drop = 0; }
    g_frames += s_edges;
    if (s_edges) lab_field_polled();    /* labclk_polled's, on the Saturn: the polled edge */
    s_edges = 0;
}
void labclk_next_field(void)
{
    uint32_t f = lab_fields;
    if (s_vblank) {                     /* labclk.c's: tick_quiet while it waits, then once more for the polled edge */
        while (lab_fields == f) tick_quiet();
        tick_quiet();
        return;
    }
    while (lab_fields == f) advance(16);
}
/* labprobe.c's blob CRC: ~0.225 phi/128 ticks a byte on the Saturn (2,931 B in 659 ticks, Beetle, #20 step 2) */
void lab_host_work(uint32_t bytes) { advance(bytes * 9u / 40u); }
/* a memmove in work RAM on a real SH-2: ~240 KB in ~100 ms (6 field edges, #20 0FF11EF), 1/11 tick a byte */
void lab_host_move(uint32_t bytes) { advance(bytes / 11u); }
void tick(void) { tick_quiet(); }
bool before(uint32_t d) { return (int32_t)(g_frames - d) < 0; }

/* ---- the link test around lab mode ---- */

int lt_online(void) { return s_dcd; }
const saturn_uart16550_t* lt_uart(void) { return &s_uart; }
void lt_svc(void) {}
void lt_svc_rebase(void) {}
int lt_tx_idle(void) { return 1; }
int lt_queue(const uint8_t* p, int n) { hex("PKT", p, n); return 1; }
uint32_t lt_txq_free(void) { return 4096; }
uint32_t lt_rx_bytes(void) { return s_rx_bytes; }
void lt_ctl(uint8_t type, const uint8_t* body, int n)
{
    uint8_t h[256];
    h[0] = type;
    memcpy(h + 1, body, (size_t)n);
    hex("TX", h, n + 1);
}
void lt_ctl_head(const uint8_t* head, int n, uint8_t* pkt) { (void)pkt; hex("TX", head, n); }
void lt_counts(lt_counts_t* c, int restart)
{
    (void)restart;
    memset(c, 0, sizeof(*c));
    c->oe = s_err[0]; c->fe = s_err[1]; c->bad = s_err[2];
}
uint16_t lt_presses(void) { uint16_t p = s_press ? 1 : 0; s_press = 0; return p; }
void lt_say(int colour, const char* m) { printf("SAY %d %s\n", colour, m); }
void lt_draw(void) {}
void lt_parser_lab(int on) { printf("PARSER %d\n", on); }
void lt_on_echo(uint8_t seq, uint16_t t) { (void)seq; (void)t; }
void lt_on_peer(uint8_t idx, uint8_t seq, uint16_t t, uint8_t flags) { (void)idx; (void)seq; (void)t; (void)flags; }
void lt_line_begin(uint16_t size, uint8_t rate, uint8_t dir, uint8_t mode) { (void)size; (void)rate; (void)dir; (void)mode; }
int lt_line_field(void) { return 0; }
void lt_line_end(void) {}
void lt_hang_up(void) {}
int lt_redial(uint8_t ec, uint8_t comp, uint8_t mod, uint8_t rep, uint32_t* atd, uint8_t* fell)
{
    (void)ec; (void)comp; (void)mod; (void)rep;
    printf("REDIAL\n");
    if (lab_dial_hook) lab_dial_hook();
    lab_fields += s_dial_block;         /* the interrupt counts on while the polled count waits in the dial */
    memcpy(s_err, s_err_call, sizeof(s_err));      /* reset_test() on the new call, and its own errors */
    *atd = s_atd;
    *fell = 0;
    return 1;
}
const char* lt_connect_line(void) { return "CONNECT 14400/LAPM"; }
int lt_modem_open(void) { return 1; }
void lt_exit(void) { printf("EXIT\n"); }
static int s_rows;                  /* "draw": scr_row prints its rows */
void scr_row(int row, int col, int colour, const char* s)
{
    (void)col;
    if (s_rows) printf("ROW %d %d %s\n", row, colour, s);
}
nlc_result_t nlc_cmd_text(const char* cmd, char* info, int info_max, char* text, int text_max)
{
    (void)info; (void)info_max;
    printf("AT %s\n", cmd);
    snprintf(text, (size_t)text_max, "%s\nOK\n", cmd);
    return NLC_OK;
}

int lt_fmt(char* out, int max, const char* f, ...)
{
    va_list ap;
    va_start(ap, f);
    int n = vsnprintf(out, (size_t)max, f, ap);
    va_end(ap);
    return n;
}

/* ---- the Satiator on a host folder ---- */

static char s_root[512];
static int s_card, s_fd[16];
static uint8_t s_buf[2048 + 16];
static uint32_t s_buf_n;

int satc_api(void) { return s_card; }
void satc_cd_mode(void) {}
int satc_buf_write(const void* p, uint32_t len) { memcpy(s_buf, p, len); s_buf_n = len; return 0; }
int satc_buf_read(void* out, uint32_t len) { memcpy(out, s_buf, len); return 0; }

static void host(char* out, uint32_t len)
{
    snprintf(out, 1024, "%s%.*s", s_root, (int)len, (const char*)s_buf);
}

int satc_call(uint8_t op, uint8_t fd, uint16_t flags, uint32_t len, uint32_t* out)
{
    char path[1024];
    struct stat st;
    uint32_t r = 0;
    if (!s_card) return SATC_TIMEOUT;
    switch (op) {
    case 0xA0: {
        int k = 0, m = (flags & 3) == 3 ? O_RDWR : flags & 2 ? O_WRONLY : O_RDONLY;
        host(path, len);
        while (k < 16 && s_fd[k] > 0) k++;
        int h = open(path, m | (flags & 0x10 ? O_CREAT : 0), 0644);
        if (h < 0) return -4;
        s_fd[k] = h;
        r = (uint32_t)k;
        break;
    }
    case 0xA1: close(s_fd[fd]); s_fd[fd] = 0; break;
    case 0xA2: r = (uint32_t)lseek(s_fd[fd], flags == 2 ? 0 : (off_t)len, flags == 2 ? SEEK_END : SEEK_SET); break;
    case 0xA3: { ssize_t n = read(s_fd[fd], s_buf, len); r = n > 0 ? (uint32_t)n : 0; break; }
    case 0xA4: { ssize_t n = write(s_fd[fd], s_buf, len); r = n > 0 ? (uint32_t)n : 0; break; }
    case 0xA5: if (ftruncate(s_fd[fd], lseek(s_fd[fd], 0, SEEK_CUR))) return -1; break;
    case 0xA6:
        host(path, len);
        if (stat(path, &st)) return -4;
        memset(s_buf, 0, 9);
        s_buf[0] = (uint8_t)(st.st_size >> 24); s_buf[1] = (uint8_t)(st.st_size >> 16);
        s_buf[2] = (uint8_t)(st.st_size >> 8); s_buf[3] = (uint8_t)st.st_size;
        s_buf[8] = S_ISDIR(st.st_mode) ? 0x10 : 0x20;
        r = 9;
        break;
    case 0xA9: host(path, len); if (mkdir(path, 0755)) return -8; break;
    case 0x95: memcpy(s_buf, "Host fake Satiator", 18); r = 18; break;
    default: return -19;
    }
    if (out) *out = r;
    return 0;
}

int satc_str_call(uint8_t op, const char* s, uint16_t flags, uint32_t* out)
{
    uint32_t n = (uint32_t)strlen(s);
    satc_buf_write(s, n);
    return satc_call(op, 0, flags, n, out);
}

/* ---- the script ---- */

static int unhex(const char* s, uint8_t* out)
{
    int n = 0;
    for (; s[0] && s[1] && s[0] != '\n'; s += 2) { unsigned v; sscanf(s, "%2x", &v); out[n++] = (uint8_t)v; }
    return n;
}

static void flush_up(void)
{
    if (s_upn) hex("UP", s_up, (int)s_upn);
    s_upn = 0;
}

static void pure(const char* line, const char* a, uint8_t* b)
{
    unsigned v[8];
    uint16_t out[5], w[4096];
    int n = 0;
    if (!strncmp(line, "crc ", 4)) { n = unhex(a, b); printf("%08x\n", (unsigned)lw_crc32(0, b, n)); }
    else if (!strncmp(line, "seal ", 5)) {
        static uint8_t r[1 << 16];
        int t = atoi(a);
        n = unhex(strchr(a, ' ') + 1, r + 5);
        hex("REC", r, lw_rec_seal(r, (uint8_t)t, n));
    } else if (!strncmp(line, "stats", 5) || !strncmp(line, "hist", 4)) {
        for (const char* p = a; *p && *p != '\n'; ) {
            w[n++] = (uint16_t)strtoul(p, (char**)&p, 10);
            while (*p == ' ') p++;
        }
        if (line[0] == 's') {
            lw_stats16(w, n, out);
            printf("%u %u %u %u %u\n", out[0], out[1], out[2], out[3], out[4]);
        } else {
            lw_hist_stats(w, n, &out[0], &out[1], &out[2]);
            printf("%u %u %u\n", out[0], out[1], out[2]);
        }
    } else if (sscanf(line, "span %u %u %u %u %u", &v[0], &v[1], &v[2], &v[3], &v[4]) == 5) {
        printf("%u\n", (unsigned)lw_span256(v[0], (uint16_t)v[1], v[2], (uint16_t)v[3], v[4]));
    } else if (sscanf(line, "padat %u", &v[0]) == 1) {
        n = unhex(strchr(a, ' ') + 1, b);
        printf("%u\n", lw_pad_at(b, n, v[0]));
    } else if (sscanf(line, "rand %u %u", &v[0], &v[1]) == 2) {
        uint32_t seed = v[0];
        for (unsigned i = 0; i < v[1]; i++) printf("%02x", (unsigned)(lw_rand(&seed) & 0xFF));
        printf("\n");
    }
}

int main(void)
{
    static char line[1 << 17];
    static uint8_t b[1 << 16];
    s_uart.base = 0x25895001;
    s_uart.stride = 4;
    while (fgets(line, sizeof(line), stdin)) {
        char* a = strchr(line, ' ');
        a = a ? a + 1 : line + strlen(line);
        if (!strncmp(line, "card ", 5)) { snprintf(s_root, sizeof(s_root), "%.*s", (int)strcspn(a, "\n"), a); s_card = 1; }
        else if (!strncmp(line, "nocard", 6)) s_card = 0;
        else if (!strncmp(line, "ctrl ", 5)) { int n = unhex(a, b); s_rx_bytes += (uint32_t)n; lab_ctrl(b[0], b + 1, n - 1); }
        else if (!strncmp(line, "stamped ", 8)) { int n = unhex(a, b); lab_stamped_rx(b[0], b + 1, n - 1); }
        else if (!strncmp(line, "poll", 4)) {
            int n = atoi(a) > 0 ? atoi(a) : 1;
            for (int i = 0; i < n; i++) { tick_quiet(); lab_poll(); labclk_next_field(); }
        } else if (!strncmp(line, "line ", 5)) s_per_field = (uint32_t)atoi(a);
        else if (!strncmp(line, "send ", 5)) { int n = unhex(a, b); line_add(s_now, b, n); }
        else if (!strncmp(line, "sendat ", 7)) {
            int f = atoi(a), n = unhex(strchr(a, ' ') + 1, b);
            line_add(s_field_at + (uint64_t)f * FIELD, b, n);
        } else if (!strncmp(line, "press", 5)) s_press = 1;
        else if (!strncmp(line, "draw", 4)) { s_rows = 1; (void)lab_draw(4); s_rows = 0; }
        else if (!strncmp(line, "atd ", 4)) s_atd = (uint32_t)strtoul(a, 0, 10);
        else if (!strncmp(line, "dialblock ", 10)) s_dial_block = (uint32_t)atoi(a);
        else if (!strncmp(line, "errors ", 7))
            sscanf(a, "%u %u %u %u %u %u", &s_err[0], &s_err[1], &s_err[2], &s_err_call[0], &s_err_call[1],
                   &s_err_call[2]);
        else if (!strncmp(line, "dcd ", 4)) s_dcd = (uint8_t)atoi(a);
        else if (!strncmp(line, "mark ", 5)) printf("MARK %s", a);
        else if (!strncmp(line, "exists ", 7)) {
            char path[1024];
            struct stat st;
            snprintf(path, sizeof(path), "%s%.*s", s_root, (int)strcspn(a, "\n"), a);
            printf("EXISTS %d\n", !stat(path, &st));
        } else if (!strncmp(line, "now", 3)) printf("F %u %u\n", (unsigned)lab_fields, (unsigned)(s_now - s_field_at));
        else if (!strncmp(line, "vblank ", 7)) s_vblank = (uint32_t)atoi(a);
        else if (!strncmp(line, "txbyte ", 7)) s_txbyte = (uint32_t)atoi(a);
        else if (!strncmp(line, "quietcost ", 10)) s_quiet_cost = (uint32_t)atoi(a);
        else if (!strncmp(line, "dropedge ", 9)) s_drop = lab_fields + (uint32_t)atoi(a);
        else if (!strncmp(line, "recfill ", 8)) {      /* recfill N SIZE: numbered BULK records until N wait */
            unsigned want = 0, size = 0;
            static unsigned k;
            sscanf(a, "%u %u", &want, &size);
            static uint8_t r[1 << 16];
            while (labsd_pending() < want) {
                memset(r, (int)(k & 0xFF), size);
                r[0] = (uint8_t)(k >> 8); r[1] = (uint8_t)k;
                if (labsd_add(LAB_R_BULK, r, (int)size)) break;
                k++;
            }
            printf("RECFILL %u %u\n", k, (unsigned)labsd_pending());
        } else if (!strncmp(line, "recstat", 7)) printf("REC %u %u\n", (unsigned)labsd_pending(), (unsigned)labsd_written());
        else if (!strncmp(line, "gaps", 4)) {
            printf("GAPS %llu %llu\n", (unsigned long long)s_gap_max, (unsigned long long)s_gap_over);
            s_gap_max = s_gap_over = 0;
        }
        else if (!strncmp(line, "phase ", 6)) {
            uint32_t t = (uint32_t)atoi(a), f = lab_fields;
            if (s_now - s_field_at >= t)
                while (lab_fields == f) tick_quiet();
            while (s_now - s_field_at < t) tick_quiet();
        }
        else pure(line, a, b);
        lab_tx_ready();
        flush_up();
        fflush(stdout);
    }
    return 0;
}
