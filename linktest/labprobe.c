/* labprobe.c - LAB_LOAD's blobs and the FIFO (C1) and XOR (C3) probes (notes/lab-interface.md section 2). */

#include <string.h>

#include "labclk.h"
#include "labint.h"
#include "ltio.h"
#include "nlc.h"

/* ---- blobs: up to 4 at once in one arena, each byte marked when it came ---- */

#define BLOBS 4
#define UNIT 64                      /* bytes marked as one; pieces in order also extend a blob's whole prefix */
#define CRC_PIECE 256                /* a blob's CRC between two polls of the field edge: ~58 ticks, well inside VBlank */
static uint8_t s_arena[LAB_BLOB_MAX], s_have[LAB_BLOB_MAX / UNIT / 8];
static struct { uint8_t id; uint16_t total, prefix; uint32_t at; } s_blob[BLOBS];
static uint32_t s_used;

static int blob_find(uint8_t id)
{
    for (int i = 0; i < BLOBS; i++)
        if (s_blob[i].id == id && s_blob[i].total) return i;
    return -1;
}

void lab_blob_piece(uint8_t id, uint16_t total, uint16_t off, const uint8_t* p, int n)
{
    int i = blob_find(id);
    if (!id || n <= 0 || (uint32_t)off + (uint32_t)n > total) return;
    if (i >= 0 && s_blob[i].total != total) { s_blob[i].total = 0; i = -1; }
    if (i < 0) {
        for (i = 0; i < BLOBS && s_blob[i].total; i++) {}
        if (i == BLOBS || s_used + total > LAB_BLOB_MAX) {       /* full: every blob goes, the helper loads again */
            memset(s_blob, 0, sizeof(s_blob));
            s_used = 0;
            i = 0;
            if (total > LAB_BLOB_MAX) return;
        }
        s_blob[i].id = id;
        s_blob[i].total = total;
        s_blob[i].prefix = 0;
        s_blob[i].at = s_used;
        for (uint32_t u = s_used / UNIT; u < (s_used + total + UNIT - 1) / UNIT; u++) s_have[u / 8] &= (uint8_t)~(1u << (u & 7));
        s_used = (s_used + total + UNIT - 1) & ~(uint32_t)(UNIT - 1);
    }
    memcpy(s_arena + s_blob[i].at + off, p, (size_t)n);
    if (off <= s_blob[i].prefix && off + n > s_blob[i].prefix) s_blob[i].prefix = (uint16_t)(off + n);
    for (uint32_t k = (off + UNIT - 1) / UNIT * UNIT; k < (uint32_t)off + (uint32_t)n; k += UNIT)
        if (k + UNIT <= (uint32_t)off + (uint32_t)n || (uint32_t)off + (uint32_t)n == total) {
            uint32_t u = (s_blob[i].at + k) / UNIT;
            s_have[u / 8] |= (uint8_t)(1u << (u & 7));
        }
}

const uint8_t* lab_blob(uint8_t id, uint32_t crc, int* len, uint16_t* missing)
{
    int i = blob_find(id);
    *missing = 0;
    if (i < 0) return 0;
    uint32_t a = s_blob[i].at;
    for (uint32_t k = s_blob[i].prefix / UNIT * UNIT; k < s_blob[i].total; k += UNIT) {
        uint32_t u = (a + k) / UNIT;
        if (k + UNIT > s_blob[i].prefix && !(s_have[u / 8] & (1u << (u & 7)))) {
            *missing = (uint16_t)(k > s_blob[i].prefix ? k : s_blob[i].prefix);
            return 0;
        }
    }
    /* The CRC polls the field edge between pieces: a whole 2,931 B blob took 659 ticks with no poll, longer than
     * VBlank, and a run that began just before an edge then missed it (#20 step 2, DECODE "1 fields missed"). */
    uint32_t c = 0;
    for (int k = 0, n; k < s_blob[i].total; k += n) {
        n = s_blob[i].total - k < CRC_PIECE ? s_blob[i].total - k : CRC_PIECE;
        lab_host_work((uint32_t)n);
        c = lw_crc32(c, s_arena + a + k, n);
        tick_quiet();
    }
    if (c != crc) { *missing = s_blob[i].total; return 0; }
    *len = s_blob[i].total;
    return s_arena + a;
}

/* ---- FIFO (C1): the pattern in a raw window, read once or twice a field as a hook does ---- */

#define FIFO_HIST 49
#define FIFO_STEP (4 + 4 + 2 + 2 + 1 + 2 * FIFO_HIST)
#define HOLD_STEP 15                 /* a pause's tail per step: before, after, intact u32, first u8, drain u16 */
#define HOLD_MAX  16

/* The long pause (#20 step 2): pause_at u16 and pause u16 after irq. Each rate step reads for pause_at fields, reads
 * nothing for pause fields, then drains to the step's end; the helper sends only until the pause ends. */
static uint16_t s_pause_at, s_pause;
static struct { uint32_t before, after, intact; uint16_t drain; uint8_t first, lossy, resumed; } s_hold[HOLD_MAX];

int lab_fifo_check(const uint8_t* p, int n, uint8_t* flags)
{
    if (n < 11) return LAB_BAD_PARAMS;
    if ((p[0] != 1 && p[0] != 2) || !p[3] || p[3] > 48 || !p[8] || !lw_get16(p + 9) ||
        1 + p[8] * FIFO_STEP > LAB_BODY_MAX)
        return LAB_BAD_PARAMS;
    s_pause_at = n >= 16 ? lw_get16(p + 12) : 0;
    s_pause = n >= 16 ? lw_get16(p + 14) : 0;
    if (s_pause && (p[8] > HOLD_MAX || (uint32_t)s_pause_at + s_pause >= lw_get16(p + 9) ||
                    1 + p[8] * (FIFO_STEP + HOLD_STEP) > LAB_BODY_MAX))
        return LAB_BAD_PARAMS;
    *flags = LAB_ACK_RAW;
    return LAB_OK;
}

typedef struct {
    uint32_t taken, lost;
    uint16_t ovr, ovr_fields, hist[FIFO_HIST];
    uint8_t  most, ovr_now;
} fifo_step_t;

static void fifo_put(const fifo_step_t* s, int* o)
{
    lw_put32(lab_body, o, s->taken);
    lw_put32(lab_body, o, s->lost);
    lw_put16(lab_body, o, s->ovr);
    lw_put16(lab_body, o, s->ovr_fields);
    lab_body[(*o)++] = s->most;
    for (int h = 0; h < FIFO_HIST; h++) lw_put16(lab_body, o, s->hist[h]);
}

static uint8_t s_prev;
static uint32_t s_last_byte;
static uint16_t s_read_at;

static int fifo_read(const saturn_uart16550_t* u, fifo_step_t* s, int most)
{
    int k = 0;
    uint16_t now = labclk_frt(), gap = (uint16_t)(now - s_read_at);
    s_read_at = now;
    if (gap > lab_probe_gap) lab_probe_gap = gap;
    for (;;) {
        uint8_t lsr = saturn_uart_reg_read(u, SATURN_UART_LSR);
        if (lsr & SATURN_UART_LSR_OE) { s->ovr++; lab_probe_ovr++; s->ovr_now = 1; }
        if (!(lsr & SATURN_UART_LSR_DR) || k == most) break;
        uint8_t b = saturn_uart_reg_read(u, SATURN_UART_RBR);
        if (s_prev) s->lost += lw_fifo_lost(s_prev, b);
        s_prev = b;
        k++;
    }
    if (k) s_last_byte = lab_fields;
    s->taken += (uint32_t)k;
    s->hist[k]++;
    if (k > s->most) s->most = (uint8_t)k;
    return k;
}

/* A read at field w of rate step i: none in the pause; after it, what the path held, intact up to the first read
 * that saw a gap or an overrun, and the fields until the first read that found nothing (the backlog drained). */
static void fifo_take(const saturn_uart16550_t* u, fifo_step_t* s, int most, int i, uint32_t w)
{
    if (!s_pause) { (void)fifo_read(u, s, most); return; }
    if (w >= s_pause_at && w < (uint32_t)s_pause_at + s_pause) return;
    uint32_t lost = s->lost, ovr = s->ovr;
    int k = fifo_read(u, s, most);
    if (i >= HOLD_MAX) return;
    if (w < s_pause_at) { s_hold[i].before += (uint32_t)k; return; }
    if (!s_hold[i].resumed) { s_hold[i].resumed = 1; s_hold[i].first = (uint8_t)k; }
    s_hold[i].after += (uint32_t)k;
    if (s->lost != lost || s->ovr != ovr) s_hold[i].lossy = 1;
    if (!s_hold[i].lossy) s_hold[i].intact += (uint32_t)k;
    if (!k && s_hold[i].drain == 0xFFFF) s_hold[i].drain = (uint16_t)(w - s_pause_at - s_pause);
}

int lab_fifo_run(const uint8_t* p, int* len)
{
    fifo_step_t s;
    const saturn_uart16550_t* u = lt_uart();
    uint8_t reads = p[0], most = p[3], steps = p[8];
    uint16_t off = lw_get16(p + 1), per = lw_get16(p + 9);
    uint32_t field, cur, f0;
    uint16_t t;
    int status = LAB_OK, o = 1, second = 0, i = 0;
    memset(&s, 0, sizeof(s));
    memset(s_hold, 0, sizeof(s_hold));
    for (int h = 0; h < HOLD_MAX; h++) s_hold[h].drain = 0xFFFF;
    s_prev = 0;
    labclk_next_field();
    f0 = cur = lab_fields;
    s_last_byte = f0;
    s_read_at = labclk_frt();
    fifo_take(u, &s, most, 0, 0);
    second = reads == 2;
    for (;;) {
        if ((status = lab_raw_service())) break;
        labclk_now(&field, &t);
        uint32_t w = (field - f0) % per;
        if (field != cur) {
            cur = field;
            if (s.ovr_now) { s.ovr_fields++; s.ovr_now = 0; }
            int k = (int)((field - f0) / per);
            if (i < k) s_last_byte = field;                 /* a new rate step: its sender starts again */
            for (; i < k && i < steps; i++) { fifo_put(&s, &o); memset(&s, 0, sizeof(s)); }
            if (i >= steps) break;
            fifo_take(u, &s, most, i, w);
            second = reads == 2;
        } else if (second && t >= off) {
            second = 0;
            fifo_take(u, &s, most, i, w);
        }
        /* silence ends the window only while the helper sends: with a pause, before it */
        if ((!s_pause || w < s_pause_at) && field - s_last_byte >= 3u * g_fps) break;
    }
    if (i < steps) {
        if (s.ovr_now) s.ovr_fields++;
        fifo_put(&s, &o);
        i++;
    }
    lab_body[0] = (uint8_t)i;
    for (int h = 0; s_pause && h < i; h++) {
        lw_put32(lab_body, &o, s_hold[h].before);
        lw_put32(lab_body, &o, s_hold[h].after);
        lw_put32(lab_body, &o, s_hold[h].intact);
        lab_body[o++] = s_hold[h].first;
        lw_put16(lab_body, &o, s_hold[h].drain);
    }
    *len = o;
    lt_svc_rebase();
    return status;
}

/* ---- XOR (C3): one lost frame of a group repaired from the parity frame, timed at phi/8 ---- */

#define XOR_AT 64                    /* the frames work in lab_body, behind the result */

int lab_xor_check(const uint8_t* p, int n)
{
    if (n < 4 || p[0] < 2 || p[0] > 16 || !p[1] || !lw_get16(p + 2)) return LAB_BAD_PARAMS;
    return LAB_OK;
}

int lab_xor_run(const uint8_t* p, int* len)
{
    uint8_t k = p[0], bpf = p[1];
    uint16_t groups = lw_get16(p + 2), stats[5], t0, t1;
    uint32_t seed = lab_session, empty_min = 0xFFFF, correct = 0;
    int status = LAB_OK, o = 0;
    uint8_t *s_frames = lab_body + XOR_AT, *parity = s_frames + k * bpf, *s_out = parity + bpf;
    for (uint32_t g = 0; g < groups && !status; g++) {
        for (int i = 0; i < k * bpf; i++) s_frames[i] = (uint8_t)lw_rand(&seed);
        memset(parity, 0, bpf);
        for (int f = 0; f < k; f++)
            for (int i = 0; i < bpf; i++) parity[i] ^= s_frames[f * bpf + i];
        int lost = (int)(g % k);
        labclk_fast(1);
        t0 = labclk_frt();
        t1 = labclk_frt();
        if ((uint16_t)(t1 - t0) < empty_min) empty_min = (uint16_t)(t1 - t0);
        t0 = labclk_frt();
        memcpy(s_out, parity, bpf);
        for (int f = 0; f < k; f++)
            if (f != lost)
                for (int i = 0; i < bpf; i++) s_out[i] ^= s_frames[f * bpf + i];
        t1 = labclk_frt();
        labclk_fast(0);
        lab_sample((uint16_t)(t1 - t0));
        correct += !memcmp(s_out, s_frames + lost * bpf, bpf);
        lt_svc_rebase();
        status = lab_service();
    }
    lab_after_timed();
    lab_samp_stats(stats);
    lw_put16(lab_body, &o, stats[0]);
    lw_put16(lab_body, &o, stats[1]);
    lw_put16(lab_body, &o, stats[4]);
    lw_put16(lab_body, &o, empty_min);
    lw_put16(lab_body, &o, correct);
    lw_put16(lab_body, &o, (uint16_t)lab_samp_seen());
    *len = o;
    return status;
}
