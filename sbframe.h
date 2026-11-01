/* sbframe.h - the switchboard <-> helper control-mode framing (notes/design.md section 4).
 * A5 | LEN | TYPE | SEQ | BODY | CRC16 hi lo, LEN..CRC stuffed (A5, 7D, 2B -> 7D, b ^ 0x20).
 * Pure: no hardware access, so tests build it on the host too. */

#ifndef SBFRAME_H
#define SBFRAME_H

#include <stdbool.h>
#include <stdint.h>

#define SB_SYNC      0xA5
#define SB_MAX_LEN   128                         /* TYPE..BODY */
#define SB_MAX_BODY  (SB_MAX_LEN - 2)
#define SB_FRAME_MAX (1 + 2 * (1 + SB_MAX_LEN + 2))

uint16_t sb_crc16(const uint8_t* p, int n);

/* Stuffed frame into out (SB_FRAME_MAX bytes); returns its length, 0 if body is too long. */
int sb_encode(uint8_t type, uint8_t seq, const uint8_t* body, int n, uint8_t* out);

typedef struct {
    uint8_t  buf[1 + SB_MAX_LEN + 2];
    int      n;
    bool     in, esc;
    uint32_t bad;              /* frames dropped: bad length, CRC, escape or a cut */
} sb_decoder_t;

void sb_dec_reset(sb_decoder_t* d);
/* True when b completed a valid frame; it stays in buf until the next byte. */
bool sb_dec_feed(sb_decoder_t* d, uint8_t b);

static inline uint8_t        sb_type(const sb_decoder_t* d) { return d->buf[1]; }
static inline uint8_t        sb_seq(const sb_decoder_t* d)  { return d->buf[2]; }
static inline const uint8_t* sb_body(const sb_decoder_t* d) { return d->buf + 3; }
static inline int            sb_body_len(const sb_decoder_t* d) { return d->buf[0] - 2; }

#endif
