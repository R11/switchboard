/* labseat.c - DECODE (C2) and SEAT (S5): patches/common/lsnet.h itself at 10 seats and 2-byte pads, so what is measured
 * is the code the hooks run (notes/lab-interface.md section 3). Its UART reads are counted and stamped here. */

#include <stdint.h>
#include <string.h>

#include "labclk.h"
#include "labint.h"
#include "ltio.h"
#include "nlc.h"

#define LS_SEATS 10
#define LS_PADW  2
#define LS_HOST                     /* ls_rd and ls_wr are ours: the call's UART, counted and stamped */
#define RUN_LOG    120              /* runs per BULK: the log waits in lab_samp (1,280 B), which SEAT does not sample into */
_Static_assert(RUN_LOG * 10 <= LAB_SAMPLES * 2, "the S5 run log must fit lab_samp");
#define STALLS     64
#define HASHES     256
#define STALL_AT   2048             /* the stall list and hashes wait in lab_body, behind where the body goes */
#define HASH_AT    3072

static struct {
    uint32_t field_cur, last_byte, ovr, ovr_field, stall_fields, sent_presses, seen_next, rbr_f, tx, up_f, hashes;
    uint32_t presses[LS_SEATS], last8[8];
    uint16_t hist[64], max_bytes, field_bytes, ovr_fields, stalls, longest, read_at, gap, rbr_t, up_t;
    uint16_t prev[LS_SEATS], local_prev;
    uint8_t  listed, resets, counting;
    uint32_t chk_f[32];             /* LS_QN: runs whose bundle is in and not yet played */
    uint16_t chk_t[32];
} Z;
#define s_stall_list (lab_body + STALL_AT)
#define s_hash_list (lab_body + HASH_AT)
#define s_log ((uint8_t*)lab_samp)
static uint32_t s_log_first, s_hash;
static int s_log_n;
static uint16_t s_log_part;

/* Input stress (#20 step 2): both real seats' scripts (ours, the peer's: change lists of {run u32, pad u16}). Each
 * distinct value a real seat's row applies is matched to its script's next change (a few further on: those between
 * were skipped, FF); its entry gets the fields from this console's pad read at the change's run to the field it was
 * applied, and the runs between (FE: never applied). The CRC32 of each seat's applied values, and of ours sent. */
#define STRESS_LOG  768
#define STRESS_LOOK 8
static uint8_t s_stress;
static uint8_t s_slog[2][STRESS_LOG][2];
static uint16_t s_readf[64];        /* this console's field (low 16) at each of the last 64 runs' pad read */
static uint32_t s_sent_crc;
static uint16_t s_sent_n;
static struct {
    const uint8_t* list;
    int n, at;                      /* entries; the next one whose change is expected */
    uint32_t crc;
    uint16_t applied, bad, chg, changes, prev;
    uint8_t seat;
} s_st[2];

static uint16_t entry_pad(const uint8_t* l, int k) { return lw_get16(l + 6 * k + 4); }
static int is_change(const uint8_t* l, int k) { return entry_pad(l, k) != (k ? entry_pad(l, k - 1) : 0); }

static uint32_t crc16be(uint32_t crc, uint16_t v)
{
    uint8_t b[2] = { (uint8_t)(v >> 8), (uint8_t)v };
    return lw_crc32(crc, b, 2);
}

static void stress_apply(int j, uint16_t v, uint32_t row)
{
    __typeof__(s_st[0])* st = &s_st[j];
    if (v == st->prev) return;
    st->prev = v;
    st->crc = crc16be(st->crc, v);
    st->applied++;
    /* the next change it is, within STRESS_LOOK; past that (a longer burst merged or lost: S92161FE's stress, 60/s),
       the latest change at or before this run with this value, so the matching goes on after the burst */
    int found = -1, fc = 0;
    for (int e = st->at, c = st->chg, look = 0; e < st->n; e++) {
        if (!is_change(st->list, e)) continue;
        if (lw_get32(st->list + 6 * e) > row) break;
        if (entry_pad(st->list, e) == v) {
            found = e; fc = c;
            if (look <= STRESS_LOOK) break;
        }
        c++;
        look++;
    }
    if (found < 0) { st->bad++; return; }
    uint32_t r = lw_get32(st->list + 6 * found);
    for (int x = st->chg; x < fc && x < STRESS_LOG; x++) s_slog[j][x][0] = s_slog[j][x][1] = 0xFF;
    uint32_t runs = row - r, f = (uint16_t)((uint16_t)lab_fields - s_readf[r & 63]);
    if (fc < STRESS_LOG) {
        s_slog[j][fc][0] = (uint8_t)(runs >= 64 ? 0xFD : f > 0xFD ? 0xFD : f);
        s_slog[j][fc][1] = (uint8_t)(runs > 0xFD ? 0xFD : runs);
    }
    st->at = found + 1;
    st->chg = (uint16_t)(fc + 1);
}

static void stress_start(const uint8_t* p, const uint8_t* mine, int mlen)
{
    int len;
    uint16_t miss;
    s_stress = s_stress && mine;   /* lab_seat_check saw the stress params */
    s_sent_crc = 0;
    s_sent_n = 0;
    if (!s_stress) return;
    memset(s_st, 0, sizeof(s_st));
    memset(s_slog, 0xFE, sizeof(s_slog));
    s_st[0].list = mine;
    s_st[0].n = mlen / 6;
    s_st[0].seat = p[2];
    s_st[1].list = lab_blob(p[22], lw_get32(p + 23), &len, &miss);
    s_st[1].n = s_st[1].list ? len / 6 : 0;
    s_st[1].seat = p[21];
    for (int j = 0; j < 2; j++)
        for (int e = 0; e < s_st[j].n; e++) s_st[j].changes = (uint16_t)(s_st[j].changes + is_change(s_st[j].list, e));
}

static int stress_tail(int o)
{
    if (!s_stress) return o;
    lab_body[o++] = 1;
    lw_put32(lab_body, &o, s_sent_crc);
    lw_put16(lab_body, &o, s_sent_n);
    lab_body[o++] = 2;
    for (int j = 0; j < 2; j++) {
        uint16_t n = s_st[j].changes < STRESS_LOG ? s_st[j].changes : STRESS_LOG;
        lab_body[o++] = s_st[j].seat;
        lw_put32(lab_body, &o, s_st[j].crc);
        lw_put16(lab_body, &o, s_st[j].applied);
        lw_put16(lab_body, &o, s_st[j].bad);
        lw_put16(lab_body, &o, n);
        memcpy(lab_body + o, s_slog[j], 2u * n);
        o += 2 * n;
    }
    return o;
}

static void mark_runs(void);

static unsigned char ls_rd(int r)
{
    unsigned char v = saturn_uart_reg_read(lt_uart(), r / 4);
    if (!Z.counting) return v;
    if (r == 0) {
        labclk_now(&Z.rbr_f, &Z.rbr_t);
        Z.field_bytes++;
        Z.last_byte = Z.rbr_f;
    } else if (r == 20) {
        uint8_t was = lab_where;
        lab_where = LAB_AT_UART;
        tick_quiet();                   /* lsnet.h's ls_send waits on THRE here: the edge is polled while it does */
        lab_where = was;
        if (v & 2) {
            Z.ovr++;
            if (Z.ovr_field != lab_fields) { Z.ovr_fields++; Z.ovr_field = lab_fields; }
        }
        mark_runs();
    }
    return v;
}

static void ls_wr(unsigned char v)
{
    saturn_uart_reg_write(lt_uart(), SATURN_UART_THR, v);
    Z.tx++;
}

static void ls_sysres(void);

#include "patches/common/lsnet.h"

static unsigned long ls_hash(void) { return s_hash; }

static void ls_sysres(void)
{
    Z.resets++;
    S.st = LS_IDLE;
}

/* The runs whose bundle the last RBR read completed. */
static void mark_runs(void)
{
    while (Z.seen_next < S.rx_next) {
        Z.chk_f[Z.seen_next & 31] = Z.rbr_f;
        Z.chk_t[Z.seen_next & 31] = Z.rbr_t;
        Z.seen_next++;
    }
}

static void ls_fresh(uint8_t seats)
{
    memset(&S, 0, sizeof(S));
    S.up_run = ~0UL;
    S.lo = LS_NONE;
    (void)ls_take_seed((unsigned long)LS_MAGIC << 16 | (unsigned long)seats << 8 | LS_PADW);
}

static int bits(uint16_t v) { int n = 0; while (v) { n += v & 1; v >>= 1; } return n; }

/* ---- DECODE (C2): the helper's encoded down stream through ls_rx_byte, timed at phi/8 ---- */

int lab_decode_check(const uint8_t* p, int n, uint16_t* arg)
{
    int len;
    if (n < 10) return LAB_BAD_PARAMS;
    if (p[0] != LAB_WIRE || p[2] != LS_PADW) return LAB_UNSUPPORTED;
    if (!p[1] || p[1] > LS_SEATS || !lw_get16(p + 8)) return LAB_BAD_PARAMS;
    return lab_blob(p[3], lw_get32(p + 4), &len, arg) ? LAB_OK : LAB_BLOB;
}

int lab_decode_run(const uint8_t* p, int* len)
{
    uint16_t miss, repeats = lw_get16(p + 8), stats[5], t0, t1, empty = 0xFFFF;
    uint32_t total = 0, crc = 0, frames = 0;
    int bl = 0, status = LAB_OK, o = 0, k = 0;
    const uint8_t* b = lab_blob(p[3], lw_get32(p + 4), &bl, &miss);
    Z.counting = 0;
    for (uint32_t r = 0; r < repeats && !status; r++) {
        ls_fresh(p[1]);
        for (int pos = 0; pos < bl && !status; ) {
            unsigned long before = S.rx_next;
            labclk_fast(1);
            t0 = labclk_frt();
            while (pos < bl && S.rx_next == before) ls_rx_byte(b[pos++]);
            t1 = labclk_frt();
            labclk_fast(0);
            uint32_t runs = S.rx_next - before, dt = (uint16_t)(t1 - t0);
            total += dt;
            for (uint32_t i = 0; i < runs; i++) {
                lab_sample((uint16_t)(dt / runs));
                if (!r) {
                    uint8_t row[2 * LS_SEATS];
                    for (int s = 0; s < p[1]; s++) { row[2 * s] = (uint8_t)(ls_pad_of(s) >> 8); row[2 * s + 1] = (uint8_t)ls_pad_of(s); }
                    crc = lw_crc32(crc, row, 2 * p[1]);
                    frames++;
                }
                S.run++;
            }
            if (!(++k & 15)) { lt_svc_rebase(); status = lab_service(); }      /* a ping's bytes fit the FIFO */
        }
    }
    for (int i = 0; i < 8; i++) {
        labclk_fast(1);
        t0 = labclk_frt();
        t1 = labclk_frt();
        labclk_fast(0);
        if ((uint16_t)(t1 - t0) < empty) empty = (uint16_t)(t1 - t0);
    }
    lab_after_timed();
    lab_samp_stats(stats);
    lw_put16(lab_body, &o, frames);
    lw_put16(lab_body, &o, stats[0]);
    lw_put16(lab_body, &o, stats[1]);
    lw_put16(lab_body, &o, stats[4]);
    lw_put32(lab_body, &o, total);
    lw_put16(lab_body, &o, empty);
    lw_put32(lab_body, &o, crc);
    *len = o;
    return status;
}

/* ---- SEAT (S5): a seat of a 10-seat room in a raw window, one run per field ---- */

int lab_seat_check(const uint8_t* p, int n, uint8_t* flags, uint16_t* arg)
{
    int len;
    if (n < 20) return LAB_BAD_PARAMS;
    if (p[0] != LAB_WIRE || p[3] != LS_PADW) return LAB_UNSUPPORTED;
    if (!p[1] || p[1] > LS_SEATS || p[2] >= p[1] || (p[4] != 1 && p[4] != 2) || !lw_get32(p + 7) ||
        !lw_get16(p + 18))
        return LAB_BAD_PARAMS;
    if (p[13] && !lab_blob(p[13], lw_get32(p + 14), &len, arg)) return LAB_BLOB;
    s_stress = n >= 27 && p[20];
    if (s_stress) {         /* stress: our script and the peer seat's */
        if (!p[13] || p[21] >= p[1] || p[21] == p[2]) return LAB_BAD_PARAMS;
        if (!lab_blob(p[22], lw_get32(p + 23), &len, arg)) return LAB_BLOB;
    } else if (n >= 21 && p[20]) {
        return LAB_BAD_PARAMS;
    }
    *flags = LAB_ACK_RAW;
    return LAB_OK;
}

static void field_tick(void)
{
    while (Z.field_cur != lab_fields) {
        uint16_t b = Z.field_bytes;
        Z.hist[b > 63 ? 63 : b]++;
        if (b > Z.max_bytes) Z.max_bytes = b;
        Z.field_bytes = 0;
        Z.field_cur++;
    }
}

static void gap_mark(void)
{
    uint16_t now = labclk_frt(), g = (uint16_t)(now - Z.read_at);
    Z.read_at = now;
    if (g > Z.gap) Z.gap = g;
}

static void log_flush(void)
{
    if (!s_log_n) return;
    int o = 0;
    uint8_t h[8];
    h[o++] = LAB_P_SEAT;
    lw_put16(h, &o, s_log_part++);
    h[o++] = 1;
    lw_put32(h, &o, s_log_first);
    (void)labsd_add2(LAB_R_BULK, h, o, s_log, s_log_n * 10);
    s_log_n = 0;
}

static void apply_run(uint16_t period)
{
    uint8_t row[2 * LS_SEATS];
    uint32_t r = S.run;
    for (int i = 0; i < LS_SEATS; i++) {
        uint16_t pad = ls_pad_of(i);
        row[2 * i] = (uint8_t)(pad >> 8);
        row[2 * i + 1] = (uint8_t)pad;
        Z.presses[i] += (uint32_t)bits((uint16_t)(pad & ~Z.prev[i]));
        Z.prev[i] = pad;
    }
    s_hash = lw_crc32(s_hash, row, sizeof(row));
    if (s_stress)
        for (int j = 0; j < 2; j++) stress_apply(j, ls_pad_of(s_st[j].seat), r);
    if ((r + 1) % period == 0) {
        Z.last8[Z.hashes & 7] = s_hash;
        if (Z.hashes < HASHES) { int o = (int)Z.hashes * 4; lw_put32(s_hash_list, &o, s_hash); }
        Z.hashes++;
    }
    if (!s_log_n) s_log_first = r;
    uint8_t* e = s_log + s_log_n * 10;
    int o = 0;
    lw_put16(e, &o, Z.chk_f[r & 31]);
    lw_put16(e, &o, Z.chk_t[r & 31]);
    lw_put16(e, &o, lab_fields);
    lw_put16(e, &o, Z.up_f);
    lw_put16(e, &o, Z.up_t);
    if (++s_log_n == RUN_LOG) log_flush();
    S.run++;
}

/* The hook's wait for this run's bundle (ls_wait's sends), until it comes or the window ends: 0 when it came. */
static int stall(uint32_t f0, uint32_t fields, uint32_t silence)
{
    uint32_t from = lab_fields;
    unsigned short spins = 0;
    unsigned char reps = 0;
    int st = 0;
    S.aux[LS_STALLS]++;
    ls_send_up(LS_STALL);
    S.waited = 1;
    for (;;) {
        lab_where = LAB_AT_STALL;
        gap_mark();
        ls_rx();
        mark_runs();
        field_tick();
        if (S.rx_next > S.run) {
            if (S.v2) ls_send(S.up_pad, 0);
            break;
        }
        if (!(ls_rd(LS_MSR) & 0x80)) { st = LAB_CALL_LOST; break; }
        if (lab_fields - Z.last_byte >= silence || lab_fields - f0 >= fields) { st = -1; break; }
        if ((st = lab_raw_service())) break;
        if (++spins == 0x2000) {
            spins = 0;
            if (!S.v2 || !(++reps & 15)) ls_send_up(LS_STALL);
        }
    }
    uint32_t n = lab_fields - from;
    Z.stall_fields += n;
    Z.stalls++;
    if (n > Z.longest) Z.longest = (uint16_t)(n > 0xFFFF ? 0xFFFF : n);
    if (Z.listed < STALLS) {
        int o = Z.listed++ * 10;
        lw_put32(s_stall_list, &o, S.run);
        lw_put32(s_stall_list, &o, from);
        lw_put16(s_stall_list, &o, n > 0xFFFF ? 0xFFFF : n);
    }
    return st;
}

static void seat_read(void)
{
    gap_mark();
    ls_poll();
    mark_runs();
}

static int seat_body(uint8_t seats, uint8_t ended)
{
    uint16_t mean, p99, mx;
    int o = 0;
    for (int i = 0; i < 64; i++) lw_put16(lab_body, &o, Z.hist[i]);
    lw_hist_stats(Z.hist, 64, &mean, &p99, &mx);
    lw_put16(lab_body, &o, mean);
    lw_put16(lab_body, &o, p99);
    lw_put16(lab_body, &o, Z.max_bytes);
    lw_put16(lab_body, &o, Z.ovr > 0xFFFF ? 0xFFFF : Z.ovr);
    lw_put16(lab_body, &o, Z.ovr_fields);
    lw_put16(lab_body, &o, S.aux[LS_RX_BAD]);
    lw_put32(lab_body, &o, Z.stall_fields);
    lw_put16(lab_body, &o, Z.stalls);
    lw_put16(lab_body, &o, Z.longest);
    lab_body[o++] = Z.listed;
    memcpy(lab_body + o, s_stall_list, Z.listed * 10u);
    o += Z.listed * 10;
    lw_put32(lab_body, &o, S.run);
    lw_put32(lab_body, &o, S.run ? S.run - 1 : 0xFFFFFFFFu);
    lab_body[o++] = seats;
    for (int i = 0; i < seats; i++) lw_put32(lab_body, &o, Z.presses[i]);
    lw_put32(lab_body, &o, Z.sent_presses);
    lw_put16(lab_body, &o, Z.hashes > 0xFFFF ? 0xFFFF : Z.hashes);
    uint8_t last = (uint8_t)(Z.hashes < 8 ? Z.hashes : 8);
    lab_body[o++] = last;
    for (uint32_t i = Z.hashes - last; i < Z.hashes; i++) lw_put32(lab_body, &o, Z.last8[i & 7]);
    lw_put16(lab_body, &o, Z.gap);
    lw_put32(lab_body, &o, 0);
    lab_body[o++] = Z.resets;
    lab_body[o++] = ended;
    return stress_tail(o);
}

int lab_seat_run(const uint8_t* p, int* len)
{
    uint8_t seats = p[1], reads = p[4], ended = 0;
    uint16_t off = lw_get16(p + 5), period = lw_get16(p + 18), miss;
    uint32_t fields = lw_get32(p + 7), silence = lw_get16(p + 11) ? lw_get16(p + 11) : 3u * g_fps, f0, cur, f;
    int plen = 0, status = LAB_OK, second = 0;
    const uint8_t* pads = p[13] ? lab_blob(p[13], lw_get32(p + 14), &plen, &miss) : 0;
    uint16_t t;
    memset(&Z, 0, sizeof(Z));
    stress_start(p, pads, plen);
    s_hash = 0;
    s_log_n = 0;
    s_log_part = 0;
    ls_fresh(seats);
    ls_arm();
    labclk_next_field();
    f0 = cur = Z.field_cur = Z.last_byte = lab_fields;
    Z.read_at = labclk_frt();
    Z.counting = 1;
    for (;;) {
        lab_where = LAB_AT_LOOP;
        lab_run = S.run;
        if ((status = lab_raw_service())) break;
        labclk_now(&f, &t);
        if (f != cur) {
            cur = f;
            field_tick();
            if (f - f0 >= fields) break;
            if (f - Z.last_byte >= silence) { ended = 1; break; }
            seat_read();
            S.local = pads ? lw_pad_at(pads, plen, S.run) : 0;
            s_readf[S.run & 63] = (uint16_t)f;
            if (s_stress && S.local != Z.local_prev) { s_sent_crc = crc16be(s_sent_crc, S.local); s_sent_n++; }
            Z.sent_presses += (uint32_t)bits((uint16_t)(S.local & ~Z.local_prev));
            Z.local_prev = S.local;
            uint32_t tx = Z.tx, uf;
            uint16_t ut;
            labclk_now(&uf, &ut);
            ls_offer();
            Z.up_f = Z.tx != tx ? (uint16_t)uf : 0xFFFF;
            Z.up_t = Z.tx != tx ? ut : 0xFFFF;
            if (!ls_have()) {
                int s = stall(f0, fields, silence);
                if (s > 0) { status = s; break; }
                if (s < 0) { ended = lab_fields - f0 >= fields ? 0 : 1; break; }
            }
            apply_run(period);
            second = reads == 2;
        } else if (second && t >= off) {
            second = 0;
            seat_read();
        }
    }
    Z.counting = 0;
    lab_where = LAB_AT_TAIL;
    log_flush();
    if (Z.hashes) {
        uint8_t h[6];
        int o = 0;
        h[o++] = LAB_P_SEAT;
        lw_put16(h, &o, 0xFFFF);
        h[o++] = 2;
        lw_put16(h, &o, period);
        (void)labsd_add2(LAB_R_BULK, h, o, s_hash_list, 4 * (int)(Z.hashes < HASHES ? Z.hashes : HASHES));
    }
    if (Z.resets) labsd_note(LAB_NOTE_RESET_SEEN, Z.resets);
    lab_probe_gap = Z.gap;
    lab_probe_ovr = Z.ovr;
    *len = seat_body(seats, ended);
    lt_svc_rebase();
    return status;
}
