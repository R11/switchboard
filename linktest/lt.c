/* lt.c - see lt.h. */

#include "lt.h"

uint8_t lt_chk(const uint8_t* p, int n)
{
    uint8_t c = 0x5A;
    while (n--) c = (uint8_t)(((c << 1) | (c >> 7)) ^ *p++);
    return c;
}

int lt_pack(uint8_t* out, uint8_t sync, const uint8_t* head, int hl, int total)
{
    int o = 0;
    if (total < hl + 3) total = hl + 3;
    if (total > 255 && total < hl + 5) total = hl + 5;
    if (total > LT_MAX) total = LT_MAX;
    out[o++] = sync;
    if (total > 255) { out[o++] = 0; out[o++] = (uint8_t)(total >> 8); out[o++] = (uint8_t)total; }
    else out[o++] = (uint8_t)total;
    for (int i = 0; i < hl; i++) out[o++] = head[i];
    for (int i = 0; o < total - 1; i++) out[o++] = (uint8_t)(0x30 + ((i + head[0]) & 0x3F));
    out[o] = lt_chk(out + 1, o - 1);
    return o + 1;
}

static int min_len(uint8_t sync, uint8_t lab)
{
    if (sync == LT_CTRL) return 4;
    if (sync == LT_PEER) return 8;
    if (sync == LT_UP || sync == LT_ECHO) return 6;
    if (!lab) return 0;
    return sync == LT_STAMPED_UP ? 16 : sync == LT_STAMPED_ECHO ? 5 : sync == LT_STAMPED_PEER ? 11 : 0;
}

int lt_feed(lt_parser_t* p, uint8_t b)
{
    if (p->done) { p->done = 0; p->n = 0; }
    if (p->n == 0) {
        if (min_len(b, p->lab)) p->buf[p->n++] = b;
        else p->junk++;
        return 0;
    }
    p->buf[p->n++] = b;
    if (p->n == 2) {
        p->len = b ? b : -1;
        if (b && b < min_len(p->buf[0], p->lab)) { p->bad++; p->n = 0; }
        return 0;
    }
    if (p->len < 0) {
        if (p->n == 4) {
            p->len = p->buf[2] << 8 | p->buf[3];
            if (p->len <= 255 || p->len > LT_MAX) { p->bad++; p->n = 0; }
        }
        return 0;
    }
    if (p->n < p->len) return 0;
    if (lt_chk(p->buf + 1, p->len - 2) != p->buf[p->len - 1]) { p->bad++; p->n = 0; return 0; }
    p->done = 1;
    return 1;
}

void lt_ring_add(lt_ring_t* r, int v)
{
    if (v > 32767) v = 32767;
    if (v < -32768) v = -32768;
    r->v[r->at] = (int16_t)v;
    r->at = (r->at + 1) % LT_RING;
    if (r->n < LT_RING) r->n++;
}

int lt_ring_stats(const lt_ring_t* r, int* mn, int* med, int* p90)
{
    int16_t s[LT_RING];
    int n = r->n;
    if (!n) return 0;
    for (int i = 0; i < n; i++) {
        int16_t v = r->v[i];
        int j = i;
        while (j > 0 && s[j - 1] > v) { s[j] = s[j - 1]; j--; }
        s[j] = v;
    }
    *mn = s[0];
    *med = s[n / 2];
    *p90 = s[(n * 9) / 10 < n ? (n * 9) / 10 : n - 1];
    return n;
}

void lt_retry_ok(lt_retry_t* r) { r->at = 0; r->n = 0; r->armed = 0; }

void lt_retry_failed(lt_retry_t* r, uint32_t now, uint32_t fps)
{
    r->at = now + ((uint32_t)5u << r->n) * fps;
    if (r->n < 4) r->n++;
    r->armed = 1;
}

int lt_retry_due(const lt_retry_t* r, uint32_t now) { return r->armed && (int32_t)(now - r->at) >= 0; }
