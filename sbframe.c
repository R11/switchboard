/* sbframe.c - see sbframe.h; helper/sbhelper.py is the other implementation. */

#include "sbframe.h"

#define SB_ESC  0x7D
#define SB_PLUS 0x2B

static bool stuffed(uint8_t b) { return b == SB_SYNC || b == SB_ESC || b == SB_PLUS; }

uint16_t sb_crc16(const uint8_t* p, int n)
{
    uint16_t crc = 0xFFFF;
    while (n--) {
        crc ^= (uint16_t)(*p++ << 8);
        for (int i = 0; i < 8; i++)
            crc = (uint16_t)((crc & 0x8000) ? (crc << 1) ^ 0x1021 : crc << 1);
    }
    return crc;
}

int sb_encode(uint8_t type, uint8_t seq, const uint8_t* body, int n, uint8_t* out)
{
    uint8_t raw[1 + SB_MAX_LEN + 2];
    if (n < 0 || n > SB_MAX_BODY) return 0;
    raw[0] = (uint8_t)(n + 2);
    raw[1] = type;
    raw[2] = seq;
    for (int i = 0; i < n; i++) raw[3 + i] = body[i];
    uint16_t c = sb_crc16(raw, n + 3);
    raw[n + 3] = (uint8_t)(c >> 8);
    raw[n + 4] = (uint8_t)c;
    int o = 0;
    out[o++] = SB_SYNC;
    for (int i = 0; i < n + 5; i++) {
        if (stuffed(raw[i])) { out[o++] = SB_ESC; out[o++] = raw[i] ^ 0x20; }
        else out[o++] = raw[i];
    }
    return o;
}

void sb_dec_reset(sb_decoder_t* d)
{
    d->n = 0;
    d->in = d->esc = false;
}

static void cut(sb_decoder_t* d)
{
    d->bad++;
    sb_dec_reset(d);
}

bool sb_dec_feed(sb_decoder_t* d, uint8_t b)
{
    if (b == SB_SYNC) {
        if (d->in && d->n) d->bad++;
        sb_dec_reset(d);
        d->in = true;
        return false;
    }
    if (!d->in) return false;
    if (b == SB_PLUS) { cut(d); return false; }
    if (d->esc) {
        d->esc = false;
        b ^= 0x20;
        if (!stuffed(b)) { cut(d); return false; }
    } else if (b == SB_ESC) {
        d->esc = true;
        return false;
    }
    d->buf[d->n++] = b;
    if (d->n == 1 && (b < 2 || b > SB_MAX_LEN)) { cut(d); return false; }
    if (d->n < d->buf[0] + 3) return false;
    d->in = false;
    int len = d->buf[0] + 1;
    uint16_t c = (uint16_t)((d->buf[len] << 8) | d->buf[len + 1]);
    if (sb_crc16(d->buf, len) != c) { d->bad++; return false; }
    return true;
}
