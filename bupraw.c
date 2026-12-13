/* bupraw.c - see bupraw.h. Block layout as the BIOS keeps it: blocks 0 and 1 are the header; a save's first
 * block holds a tag with bit 7 set, name 11, language, comment 10, date 4, size 4, then its block list (u16 each,
 * ending in 0) and data, which run on into the listed blocks after each one's 4-byte tag. */

#include <string.h>

#include "bupraw.h"

#define BLOCK  64
#define BLOCKS 512                   /* 32 KB */

uint8_t bupraw_internal(uint32_t i)
{
    return *(volatile const uint8_t*)(uintptr_t)(0x00180001u + 2u * i);
}

typedef struct {
    uint8_t (*rd)(uint32_t);
    uint16_t list[BLOCKS];
    int      n, next;                /* blocks listed so far; the next one the stream moves into */
    uint32_t at;                     /* logical address of the next byte */
    int      bad;
} stream_t;

static uint8_t get(stream_t* s)
{
    if (s->at % BLOCK == 0) {
        if (s->next >= s->n || s->list[s->next] < 2 || s->list[s->next] >= BLOCKS) {
            s->bad = 1;
            return 0;
        }
        s->at = (uint32_t)s->list[s->next++] * BLOCK + 4;
    }
    return s->rd(s->at++);
}

int bupraw_find(uint8_t (*rd)(uint32_t i), const char* name, uint8_t* out, int max)
{
    size_t len = strnlen(name, 11);
    static stream_t s;

    for (uint32_t b = 2; b < BLOCKS; b++) {
        uint32_t a = b * BLOCK;
        if (!(rd(a) & 0x80))
            continue;
        size_t k = 0;
        while (k < len && rd(a + 4 + k) == (uint8_t)name[k])
            k++;
        if (k < len || (len < 11 && rd(a + 4 + len) != 0))
            continue;
        uint32_t size = 0;
        for (int i = 0; i < 4; i++)
            size = size << 8 | rd(a + 30 + i);
        if (size > (uint32_t)(max - BUPRAW_DIR))
            return -1;
        memset(out, 0, BUPRAW_DIR);
        for (int i = 0; i < 11; i++) out[i] = rd(a + 4 + i);
        for (int i = 0; i < 10; i++) out[12 + i] = rd(a + 16 + i);
        out[23] = rd(a + 15);
        for (int i = 0; i < 8; i++) out[24 + i] = rd(a + 26 + i);
        memset(&s, 0, sizeof(s));
        s.rd = rd;
        s.at = a + 34;
        for (;;) {
            uint16_t e = (uint16_t)(get(&s) << 8);
            e |= get(&s);
            if (s.bad || s.n >= BLOCKS) return -1;
            if (!e) break;
            s.list[s.n++] = e;
        }
        out[32] = (uint8_t)((s.n + 1) >> 8);
        out[33] = (uint8_t)(s.n + 1);
        for (uint32_t i = 0; i < size; i++) out[BUPRAW_DIR + i] = get(&s);
        return s.bad ? -1 : (int)(BUPRAW_DIR + size);
    }
    return 0;
}

int bupraw_share(uint8_t* save, int n, int max, const uint8_t* def, int deflen)
{
    if (n > 0) return n;
    if (deflen < BUPRAW_DIR || deflen > max) return 0;
    memcpy(save, def, (size_t)deflen);
    return deflen;
}
