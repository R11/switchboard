/* labsd.c - the SD record (notes/lab-interface.md section 5): records wait in RAM and reach the card only inside a
 * window the helper granted; each window opens the file to append, writes whole records and closes it. */

#include <string.h>

#include "labclk.h"
#include "labint.h"
#include "ltio.h"
#include "nlc.h"
#include "satcmd.h"

#ifdef LT_FAST_DTE
#define REC_MAX      (247u * 1024u)    /* the SBLINKF test build's divisor code must fit under 0x06070000 too */
#else
#define REC_MAX      (248u * 1024u)
#endif
#define FILE_MAX     (4u * 1024u * 1024u)
#define WRITES       8               /* 2 KB writes in one window */
#define CHUNK        2048u
#define FA_READ      0x01
#define FA_WRITE     0x02
#define FA_OPEN_ALWAYS 0x10
#define AM_DIR       0x10

lab_card_t lab_card;
/* A ring of whole records: [s_head, s_wrap) then [0, s_tail) once wrapped (s_wrap != 0), else [s_head, s_tail). A
 * record never straddles the end, so the card and the checks read each one in place. */
static uint8_t s_rec[REC_MAX];
static uint32_t s_head, s_tail, s_wrap, s_n, s_written;
static uint8_t s_dropping, s_due;
static char s_path[sizeof("/aether/LAB/S0000000.LAB")];

static struct {
    uint16_t cmds, slow_fields, slow_frt;
} W;

static const char hexd[] = "0123456789ABCDEF";

void labsd_new_session(void)
{
    s_head = s_tail = s_wrap = s_n = s_written = 0;
    s_path[0] = '\0';
    memset(&lab_card, 0, sizeof(lab_card));
    lab_card.man_status = LAB_NO_MANIFEST;
}

uint32_t labsd_pending(void) { return s_n; }
int labsd_due(void) { return s_due; }
uint32_t labsd_written(void) { return s_written; }
const char* labsd_path(void) { return s_path; }
int labsd_enabled(void) { return lab_card.sat == 1 && s_path[0]; }

static uint32_t rec_len(uint32_t at) { return LW_REC_OVER + lw_get16(s_rec + at + 3); }
static uint32_t seg_end(void) { return s_wrap ? s_wrap : s_tail; }

/* The front's len bytes are gone (written, or dropped). */
static void pop_front(uint32_t len)
{
    s_head += len;
    s_n -= len;
    if (s_wrap && s_head == s_wrap) { s_head = 0; s_wrap = 0; }
    if (!s_n) s_head = s_tail = s_wrap = 0;
}

/* Where a record of len bytes goes, or -1 with no room for it in one piece. */
static int32_t reserve(uint32_t len)
{
    if (!s_wrap) {
        if (s_tail + len <= REC_MAX) return (int32_t)s_tail;
        if (len > s_head) return -1;
        s_wrap = s_tail;
        s_tail = 0;
        return 0;
    }
    return s_tail + len <= s_head ? (int32_t)s_tail : -1;
}

/* The oldest BULK goes when the buffer is full; a NOTE says so. Only the records in front of it move (a few small
 * ones), never the buffer: a memmove of it held a real SH-2 ~100 ms. */
static int drop_bulk(void)
{
    for (uint32_t at = s_head; at < seg_end(); at += rec_len(at)) {
        if (s_rec[at + 2] != LAB_R_BULK) continue;
        uint32_t len = rec_len(at);
        if (at > s_head) {
            memmove(s_rec + s_head + len, s_rec + s_head, at - s_head);
            lab_host_move(at - s_head);
        }
        pop_front(len);
        s_dropping = 1;
        labsd_note(LAB_NOTE_DROPPED, len);
        s_dropping = 0;
        return 1;
    }
    return 0;
}

int labsd_add2(uint8_t type, const uint8_t* a, int an, const uint8_t* b, int bn)
{
    int n = an + bn;
    if (n > 0xFFFF) return -1;
    uint32_t len = (uint32_t)n + LW_REC_OVER;
    int32_t at;
    while ((at = reserve(len)) < 0)
        if (s_dropping || !drop_bulk()) return -1;
    memcpy(s_rec + at + 5, a, (size_t)an);
    if (bn) memcpy(s_rec + at + 5 + an, b, (size_t)bn);
    (void)lw_rec_seal(s_rec + at, type, n);
    s_tail = (uint32_t)at + len;
    s_n += len;
    if (type != LAB_R_SDW) s_due = 1;
    return 0;
}

int labsd_add(uint8_t type, const uint8_t* p, int n) { return labsd_add2(type, p, n, 0, 0); }

void labsd_note(uint8_t what, uint32_t arg)
{
    uint8_t b[11];
    int o = 0;
    b[o++] = what;
    lw_put32(b, &o, arg);
    labclk_put(b, &o);
    (void)labsd_add(LAB_R_NOTE, b, o);
}

/* ---- Satiator calls, counted and timed ---- */

static int timed(int r, uint32_t f0, uint16_t t0)
{
    uint32_t f;
    uint16_t t;
    labclk_now(&f, &t);
    uint32_t df = f - f0;
    uint16_t dt = (uint16_t)(df ? t : t - t0);
    if (df > W.slow_fields || (df == W.slow_fields && dt > W.slow_frt)) { W.slow_fields = (uint16_t)df; W.slow_frt = dt; }
    W.cmds++;
    return r;
}

#define CALL(expr) ({ uint32_t f0_; uint16_t t0_; labclk_now(&f0_, &t0_); timed((expr), f0_, t0_); })

static int s_open(const char* path, uint16_t mode)
{
    uint32_t h;
    int r = CALL(satc_str_call(0xA0, path, mode, &h));
    return r ? r : (int)(h & 0xFF);
}

static void s_close(int fd) { (void)CALL(satc_call(0xA1, (uint8_t)fd, 0, 0, 0)); }

static int s_end(int fd, uint32_t* size) { return CALL(satc_call(0xA2, (uint8_t)fd, 2, 0, size)); }

static int s_write(int fd, const uint8_t* p, uint32_t n)
{
    uint32_t got = 0;
    int r = CALL(satc_buf_write(p, n));
    if (!r) r = CALL(satc_call(0xA4, (uint8_t)fd, 0, n, &got));
    return r ? r : got == n ? 0 : -1;
}

/* p word aligned with room for n rounded up to 4. */
static int s_read(int fd, void* p, uint32_t n)
{
    uint32_t got = 0;
    int r = CALL(satc_call(0xA3, (uint8_t)fd, 0, n, &got));
    if (r) return r;
    if (got > n) got = n;
    if (CALL(satc_buf_read(p, got))) return SATC_TIMEOUT;
    return (int)got;
}

static int s_seek(int fd, uint32_t off) { return CALL(satc_call(0xA2, (uint8_t)fd, 0, off, 0)); }

/* 0 and the size and attributes, or the error. */
static int s_stat(const char* path, uint32_t* size, uint8_t* attr)
{
    uint32_t w[16];
    uint32_t len = 0;
    int r = CALL(satc_str_call(0xA6, path, 0, &len));
    if (r) return r;
    if (len > sizeof(w)) len = sizeof(w);
    if (len < 9 || CALL(satc_buf_read(w, len))) return SATC_TIMEOUT;
    const uint8_t* b = (const uint8_t*)w;
    *size = lw_get32(b);
    *attr = b[8];
    return 0;
}

/* ---- the card ---- */

static void card_facts(void)
{
    uint32_t size, len = 0;
    uint8_t attr;
    memset(&lab_card, 0, sizeof(lab_card));
    lab_card.man_status = LAB_NO_MANIFEST;
    s_path[0] = '\0';
    lab_card.sat = CALL(satc_api()) ? 1 : 2;
    if (lab_card.sat != 1) return;
    if (!CALL(satc_call(0x95, 0, 0, 0, &len)) && len) {
        uint32_t w[16];
        if (len > sizeof(lab_card.fw)) len = sizeof(lab_card.fw);
        if (!CALL(satc_buf_read(w, len))) { memcpy(lab_card.fw, w, len); lab_card.fw_len = (uint8_t)len; }
    }
    lab_card.aether = !s_stat("/aether", &size, &attr) && (attr & AM_DIR);
    const char* dir = lab_card.aether ? "/aether/LAB" : "/LAB";
    if (s_stat(dir, &size, &attr)) (void)CALL(satc_str_call(0xA9, dir, 0, 0));
    int o = 0;
    for (const char* p = dir; *p; ) s_path[o++] = *p++;
    s_path[o++] = '/';
    s_path[o++] = 'S';
    for (int sh = 24; sh >= 0; sh -= 4) s_path[o++] = hexd[(lab_session >> sh) & 15];
    memcpy(s_path + o, ".LAB", 5);
    if (!lab_card.aether) return;
    if (s_stat("/aether/ONLINE.MAN", &size, &attr)) return;
    if (size > LAB_MAN_MAX) { lab_card.man_status = LAB_MAN_TOO_BIG; return; }     /* 13: a writer's bug */
    int fd = s_open("/aether/ONLINE.MAN", FA_READ);
    lab_card.man_status = LAB_SD_ERROR;
    if (fd < 0) return;
    uint32_t got = 0;
    while (got < size) {
        int r = s_read(fd, lab_man() + got, size - got < CHUNK ? size - got : CHUNK);
        if (r <= 0) break;
        got += (uint32_t)r;
    }
    s_close(fd);
    if (got != size) return;
    lab_card.man_len = (uint16_t)size;
    lab_card.man_crc = lw_crc32(0, lab_man(), (int)size);
    lab_card.man_status = LAB_OK;
}

static int read_back(uint32_t off, uint16_t len, uint8_t* data, int* n)
{
    int fd = s_open(s_path, FA_READ);
    *n = 0;
    if (fd < 0) return LAB_SD_ERROR;
    if (len > 900) len = 900;
    int r = s_seek(fd, off) ? -1 : s_read(fd, lab_samp, len);
    if (r > 0) memcpy(data, lab_samp, (size_t)r);
    s_close(fd);
    if (r < 0) return LAB_SD_ERROR;
    *n = r;
    return LAB_OK;
}

static void s_truncate_at(int fd, uint32_t size)
{
    if (!s_seek(fd, size)) (void)CALL(satc_call(0xA5, (uint8_t)fd, 0, 0, 0));
}

/* Whole records from the front, at most WRITES chunks in all, started only while 3/4 of the window is left; a failed
 * write is cut back off the file, so a record never spans windows. */
static int flush(uint32_t until)
{
    uint32_t size = 0, budget = (uint32_t)WRITES * CHUNK;
    if (!s_n || (int32_t)(lab_fields - until) >= 0) return LAB_OK;
    int fd = s_open(s_path, FA_WRITE | FA_OPEN_ALWAYS);
    if (fd < 0) return LAB_SD_ERROR;
    int st = s_end(fd, &size) ? LAB_SD_ERROR : LAB_OK;
    /* the front's run up to the end of the buffer, then (wrapped) the rest from its start; the first record always
     * goes, as one bigger than the budget would otherwise wait for good */
    for (int seg = 0; seg < 2 && st == LAB_OK && s_n && budget; seg++) {
        uint32_t from = s_head, end = s_head, stop = seg_end();
        while (end < stop) {
            uint32_t len = rec_len(end);
            if ((end > from || seg) && end - from + len > budget) break;
            end += len;
        }
        if (end == from) break;
        if (size + end - from > FILE_MAX) { st = LAB_SD_ERROR; break; }
        for (uint32_t at = from; st == LAB_OK && at < end; ) {
            uint32_t n = end - at < CHUNK ? end - at : CHUNK;
            if (s_write(fd, s_rec + at, n)) { st = LAB_SD_ERROR; s_truncate_at(fd, size); }
            else at += n;
        }
        if (st != LAB_OK) break;
        size += end - from;
        s_written += end - from;
        budget = end - from >= budget ? 0 : budget - (end - from);
        pop_front(end - from);
    }
    s_close(fd);
    return st;
}

int labsd_window(uint16_t ms, int ident, uint32_t get_off, uint16_t get_len, uint8_t* data, int* data_len,
                 uint8_t* done)
{
    uint32_t f0 = lab_fields, until = f0 + (uint32_t)ms * 3u * g_fps / 4000u, before = s_written;
    int st = LAB_OK, o = 0;
    memset(&W, 0, sizeof(W));
    *data_len = 0;
    if (ident) card_facts();
    else if (lab_card.sat == 1 && !CALL(satc_api())) st = LAB_SD_ERROR;
    if (lab_card.sat == 1 && st == LAB_OK && s_path[0]) {
        if (get_len) st = read_back(get_off, get_len, data, data_len);
        if (st == LAB_OK && ms) st = flush(until);
    }
    s_due = s_n != 0;
    if (lab_card.sat == 1) satc_cd_mode();
    uint16_t ovr = 0;
    const saturn_uart16550_t* u = lt_uart();
    if (u && (saturn_uart_reg_read(u, SATURN_UART_LSR) & SATURN_UART_LSR_OE)) ovr = 1;
    done[o++] = (uint8_t)st;
    lw_put32(done, &o, s_written - before);
    lw_put16(done, &o, W.cmds);
    lw_put16(done, &o, lab_fields - f0 > 0xFFFF ? 0xFFFF : lab_fields - f0);
    lw_put16(done, &o, W.slow_fields);
    lw_put16(done, &o, W.slow_frt);
    lw_put16(done, &o, ovr);
    return st;
}
