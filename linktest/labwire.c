/* labwire.c - see labwire.h. */

#include "labwire.h"
#include "../sbframe.h"

void lw_put16(uint8_t* b, int* o, uint32_t v) { b[(*o)++] = (uint8_t)(v >> 8); b[(*o)++] = (uint8_t)v; }

void lw_put32(uint8_t* b, int* o, uint32_t v)
{
    lw_put16(b, o, v >> 16);
    lw_put16(b, o, v);
}

uint16_t lw_get16(const uint8_t* p) { return (uint16_t)(p[0] << 8 | p[1]); }
uint32_t lw_get32(const uint8_t* p) { return (uint32_t)lw_get16(p) << 16 | lw_get16(p + 2); }

uint32_t lw_crc32(uint32_t crc, const uint8_t* p, int n)
{
    static const uint32_t t[16] = {
        0x00000000u, 0x1DB71064u, 0x3B6E20C8u, 0x26D930ACu, 0x76DC4190u, 0x6B6B51F4u, 0x4DB26158u, 0x5005713Cu,
        0xEDB88320u, 0xF00F9344u, 0xD6D6A3E8u, 0xCB61B38Cu, 0x9B64C2B0u, 0x86D3D2D4u, 0xA00AE278u, 0xBDBDF21Cu };
    crc = ~crc;
    while (n-- > 0) {
        crc ^= *p++;
        crc = (crc >> 4) ^ t[crc & 15];
        crc = (crc >> 4) ^ t[crc & 15];
    }
    return ~crc;
}

int lw_rec_seal(uint8_t* rec, uint8_t type, int n)
{
    int o = 0;
    rec[o++] = 'L';
    rec[o++] = 'R';
    rec[o++] = type;
    lw_put16(rec, &o, (uint32_t)n);
    o += n;
    lw_put16(rec, &o, sb_crc16(rec, o));
    return o;
}

void lw_stats16(uint16_t* v, int n, uint16_t out[5])
{
    static const int gaps[] = { 701, 301, 132, 57, 23, 10, 4, 1 };
    for (int g = 0; g < 8; g++)
        for (int i = gaps[g]; i < n; i++) {
            uint16_t x = v[i];
            int j = i;
            for (; j >= gaps[g] && v[j - gaps[g]] > x; j -= gaps[g]) v[j] = v[j - gaps[g]];
            v[j] = x;
        }
    if (!n) {
        for (int i = 0; i < 5; i++) out[i] = LAB_NONE;
        return;
    }
    out[0] = v[0];
    out[1] = v[n / 2];
    out[2] = v[(n * 9) / 10 < n ? (n * 9) / 10 : n - 1];
    out[3] = v[(n * 99) / 100 < n ? (n * 99) / 100 : n - 1];
    out[4] = v[n - 1];
}

void lw_hist_stats(const uint16_t* h, int bins, uint16_t* mean100, uint16_t* p99, uint16_t* mx)
{
    uint32_t n = 0, sum = 0, at = 0;
    for (int i = 0; i < bins; i++) { n += h[i]; sum += (uint32_t)h[i] * (uint32_t)i; }
    *mean100 = *p99 = *mx = 0;
    if (!n) return;
    *mean100 = (uint16_t)(sum * 100u / n > 0xFFFFu ? 0xFFFFu : sum * 100u / n);
    uint32_t want = n * 99u / 100u;          /* the sample at sorted index n*99/100 */
    for (int i = 0; i < bins; i++) {
        if (h[i]) *mx = (uint16_t)i;
        if (at <= want && at + h[i] > want) *p99 = (uint16_t)i;
        at += h[i];
    }
}

uint32_t lw_span256(uint32_t fa, uint16_t ta, uint32_t fb, uint16_t tb, uint32_t tpf16)
{
    if (!tpf16) return LAB_NONE;
    int32_t v = (int32_t)(fb - fa) * 256 + ((int32_t)tb - (int32_t)ta) * 4096 / (int32_t)tpf16;
    return v < 0 ? 0 : v > 0xFFFE ? 0xFFFE : (uint32_t)v;
}

uint16_t lw_pad_at(const uint8_t* list, int n, uint32_t run)
{
    uint16_t pad = 0;
    for (int i = 0; i + 6 <= n; i += 6) {
        if (lw_get32(list + i) > run) break;
        pad = lw_get16(list + i + 4);
    }
    return pad;
}
