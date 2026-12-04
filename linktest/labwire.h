/* labwire.h - lab mode's messages, record framing and result maths (notes/lab-interface.md); helper/labwire.py is the
 * other implementation. Pure: the host tests build it too. */

#ifndef LABWIRE_H
#define LABWIRE_H

#include <stdint.h>

#define LAB_CAP_HELLO 0x00008000u   /* HELLO and WELCOME: the disc has lab probes / the helper has lab mode */
#define LAB_VER       1
#define LAB_GO_VER    2              /* LT_GO's ver once the lab tail follows */
#define LAB_WIRE      1              /* lsnet.h as compiled */
enum { LAB_T_STEP = 0x20, LAB_T_ABORT, LAB_T_PING, LAB_T_GRANT, LAB_T_LOAD, LAB_T_GET,
       LAB_T_ACK = 0x28, LAB_T_RESULT, LAB_T_PONG, LAB_T_SDREQ, LAB_T_SDDONE, LAB_T_DATA };
enum { LAB_P_IDENT, LAB_P_LINE, LAB_P_DIAL, LAB_P_FIFO, LAB_P_DECODE, LAB_P_XOR, LAB_P_SEAT, LAB_P_EXIT, LAB_P_END,
       LAB_P_N };
enum { LAB_OK, LAB_ABORTED, LAB_BUTTON, LAB_BUDGET, LAB_UNSUPPORTED, LAB_BAD_PARAMS, LAB_BUSY, LAB_BLOB, LAB_CALL_LOST,
       LAB_SILENT, LAB_SD_ERROR, LAB_NO_SATIATOR, LAB_NO_MANIFEST, LAB_MAN_TOO_BIG };
enum { LAB_CAP_IDENT = 0x01, LAB_CAP_STAMPED = 0x02, LAB_CAP_DIAL = 0x04, LAB_CAP_FIFO = 0x08, LAB_CAP_DECODE = 0x10,
       LAB_CAP_XOR = 0x20, LAB_CAP_SEAT = 0x40, LAB_CAP_SD = 0x80, LAB_CAP_FIELD_IRQ = 0x100, LAB_CAP_LOAD = 0x200,
       LAB_CAP_EXIT = 0x400 };
enum { LAB_R_HEAD = 1, LAB_R_STEP, LAB_R_RESULT, LAB_R_BULK, LAB_R_SDW, LAB_R_NOTE, LAB_R_END };
enum { LAB_ACK_RAW = 0x01, LAB_ACK_SD = 0x02 };
#define LAB_STAMP     6              /* field u32, frt u16 */
#define LAB_HSTAMP    16
#define LAB_COMMON    30
#define LAB_RES_HEAD  12             /* session .. parts */
#define LAB_PART_MAX  700            /* probe body bytes in one LAB_RESULT: the control body stays under 1,000 */
#define LAB_NONE      0xFFFFu

void     lw_put16(uint8_t* b, int* o, uint32_t v);
void     lw_put32(uint8_t* b, int* o, uint32_t v);
uint16_t lw_get16(const uint8_t* p);
uint32_t lw_get32(const uint8_t* p);

/* zlib's CRC-32 (start at 0), as Python's zlib.crc32. */
uint32_t lw_crc32(uint32_t crc, const uint8_t* p, int n);

/* A record: 'L' 'R', type, length u16, payload, CRC16 (sbframe's) of everything before it. The n payload bytes are
 * already at rec + 5; returns the record's length. */
int lw_rec_seal(uint8_t* rec, uint8_t type, int n);
#define LW_REC_OVER 7

/* Sorts v[0..n) and gives min, median, p90, p99, max (LAB_NONE each when n is 0); index n*k/100, as lt_stats. */
void lw_stats16(uint16_t* v, int n, uint16_t out[5]);
/* Mean x100, 99th percentile and largest value of a histogram (counts of values 0..bins-1). */
void lw_hist_stats(const uint16_t* h, int bins, uint16_t* mean100, uint16_t* p99, uint16_t* mx);

/* From stamp a to stamp b in 1/256 field, given FRT ticks per field x16; 0..0xFFFE (LAB_NONE: tpf unknown). */
uint32_t lw_span256(uint32_t fa, uint16_t ta, uint32_t fb, uint16_t tb, uint32_t tpf16);

/* The pattern a FIFO window carries (30..6F counting): bytes lost between prev and b. */
static inline uint32_t lw_fifo_lost(uint8_t prev, uint8_t b) { return (uint32_t)((b - prev - 1) & 0x3F); }
static inline uint8_t lw_fifo_next(uint8_t b) { return (uint8_t)(0x30 + ((b - 0x30 + 1) & 0x3F)); }

/* A seat's up pads: a change list of {run u32, pad u16}; the pad in force at run (0 before the first). */
uint16_t lw_pad_at(const uint8_t* list, int n, uint32_t run);

/* xorshift32: the XOR probe's frames, the same on the helper (labwire.py lw_xor_frames). */
static inline uint32_t lw_rand(uint32_t* s)
{
    uint32_t x = *s ? *s : 0x9E3779B9u;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    return *s = x;
}

#endif
