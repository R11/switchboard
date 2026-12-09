/* lt.h - the link test's packets and statistics (notes/design.md, Link test); helper/sbhelper.py lt_pack and LtParser
 * are the other implementation. Pure: the host tests build it too. */

#ifndef LT_H
#define LT_H

#include <stdint.h>

#define LT_MAX 1024                 /* bytes in one packet, all of it: sync to check */
enum { LT_UP = 0xB1, LT_ECHO = 0xB2, LT_PEER = 0xB3, LT_CTRL = 0xB4,
       LT_STAMPED_UP = 0xB5, LT_STAMPED_ECHO = 0xB6, LT_STAMPED_PEER = 0xB7 };
enum { LTC_CFG = 0x01, LTC_REPORT = 0x02, LTC_INFO = 0x03, LTC_BYE = 0x04, LTC_SWEEP = 0x05,
       LTC_PEERS = 0x10, LTC_HREPORT = 0x11, LTC_SET = 0x12, LTC_PAD = 0x13 };
#define LT_UNKNOWN 0xFFFFu

uint8_t lt_chk(const uint8_t* p, int n);
/* sync, length (0 then 2 bytes past 255), head, pad to `total` (at least the header), check; returns the length. */
int lt_pack(uint8_t* out, uint8_t sync, const uint8_t* head, int hl, int total);

typedef struct {
    uint8_t  buf[LT_MAX];
    int      n, len;
    uint8_t  done, lab;                     /* lab: B5-B7 are packets too (lab mode only) */
    uint32_t bad, junk;
} lt_parser_t;

/* 1 when b completed a packet with a good check: it stays in buf until the next byte. */
int lt_feed(lt_parser_t* p, uint8_t b);
static inline const uint8_t* lt_head(const lt_parser_t* p) { return p->buf + (p->buf[1] ? 2 : 4); }
static inline int lt_head_len(const lt_parser_t* p) { return p->len - (p->buf[1] ? 2 : 4) - 1; }

#define LT_RING 64
typedef struct {
    int16_t v[LT_RING];
    int     n, at;
} lt_ring_t;

void lt_ring_add(lt_ring_t* r, int v);
/* The count; *mn, *med, *p90 are untouched when it is 0. */
int  lt_ring_stats(const lt_ring_t* r, int* mn, int* med, int* p90);

/* Offline, the next call: 5 s after a failure, doubling to 80 s, never giving up; a call that works resets it. */
typedef struct {
    uint32_t at;
    uint8_t  n, armed;
} lt_retry_t;

void lt_retry_ok(lt_retry_t* r);
void lt_retry_failed(lt_retry_t* r, uint32_t now, uint32_t fps);
int  lt_retry_due(const lt_retry_t* r, uint32_t now);

#endif
