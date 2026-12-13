/* The hook's pure logic, shared with host_test.c: pads between SBL's records, the wire and the kernel's pad words, and
 * the session's records. */
#ifndef GF_LOGIC_H
#define GF_LOGIC_H

typedef unsigned short gf_u16;

#define GF_RECS 30                  /* the kernel's scan reads this many records' ids */

/* SBL's peripheral record as the kernel reads it: id at +0, data at +2, active low. */
struct gf_per {
    unsigned char id, ext;
    gf_u16 data, push, pull;
    unsigned char rest[16];
};
typedef char gf_per_is_sbls[sizeof(struct gf_per) == 0x18 ? 1 : -1];

static inline int gf_is_pad(unsigned char id)
{
    return id == 0x02 || id == 0x16;
}

/* A record's pad on the wire, active high (R L D U St A C B | R X Y Z L 0 0 0): a 3D pad's buttons only. */
static inline gf_u16 gf_wire_of_record(unsigned char id, gf_u16 data)
{
    return gf_is_pad(id) ? (gf_u16)(~data & 0xFFF8) : 0;
}

/* A bundle's pad for a seat: the helper's sync and absent markers are no buttons. */
static inline gf_u16 gf_seat_pad(gf_u16 b)
{
    return b == 0xFFFF || b == 0xFFFE ? 0 : (gf_u16)(b & 0xFFF8);
}

/* The wire's pad as the kernel keeps it: SBL's data word, active low. */
static inline gf_u16 gf_game_pad(gf_u16 w)
{
    return (gf_u16)~w;
}

/* 0x06016950's latch of one player: the frame's pad from the field reads' AND and OR and the last frame's pad. */
static inline gf_u16 gf_latch(gf_u16 down, gf_u16 up, gf_u16 last)
{
    return (gf_u16)(last ^ ((down ^ last) | (up ^ last)));
}

/* A session's records: P1 is record 0 and P2 record 1, both digital pads; no other record is connected. */
static inline void gf_recs_init(struct gf_per *r)
{
    int i;

    for (i = 0; i < GF_RECS; i++) {
        r[i].id = i < 2 ? 0x02 : 0xFF;
        r[i].data = 0xFFFF;
    }
}

/* A session's BUP config for the kernel (unit id, partitions; three devices): one internal device, as 0x0601C5D0's
   scan reads it. */
static inline void gf_bup_config(volatile gf_u16 *c)
{
    int i;

    for (i = 0; i < 6; i++)
        c[i] = i < 2;
}

/* The desync check's word: the generator's index and a sum over its table and both players, the frame count. */
static inline unsigned long gf_check(gf_u16 rng_idx, unsigned long frames, unsigned long sum)
{
    return ((unsigned long)rng_idx << 24 ^ frames << 8 ^ sum) & 0xFFFFFFFFUL;
}

#endif
