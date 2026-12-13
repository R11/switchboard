/* The hook's pure logic, shared with host_test.c: pads between SGL's records, the wire and the game's layout, and the
 * session's random pool. */
#ifndef BGG_LOGIC_H
#define BGG_LOGIC_H

typedef unsigned short bgg_u16;

/* A record's pad on the wire, active high (R L D U St A C B | R X Y Z L 0 0 0): 0 unless a digital pad (id 0x02) or a
   3D pad (0x16, its buttons only). */
static inline bgg_u16 bgg_wire_of_record(unsigned char id, unsigned char hi, unsigned char lo)
{
    return id == 0x02 || id == 0x16 ? (bgg_u16)(~(hi << 8 | lo) & 0xFFF8) : 0;
}

/* The wire's pad in the game's layout, as 0x0601CB00 builds it: U D L R | B C A St | Z Y X R | L. */
static inline bgg_u16 bgg_game_pad(bgg_u16 w)
{
    return (bgg_u16)((w >> 12 & 0x000F) | (w >> 4 & 0x00F0) | (w << 4 & 0x0F00) | (w << 9 & 0x1000));
}

/* A bundle's pad for a seat: the helper's sync and absent markers are no buttons. */
static inline bgg_u16 bgg_seat_pad(bgg_u16 b)
{
    return b == 0xFFFF || b == 0xFFFE ? 0 : b;
}

/* xorshift32: the session's stand-in for the vblank wait's timing stir of the game's random pool. x is never 0. */
static inline unsigned long bgg_rng(unsigned long x)
{
    x ^= x << 13 & 0xFFFFFFFFUL;
    x ^= x >> 17;
    x ^= x << 5 & 0xFFFFFFFFUL;
    return x & 0xFFFFFFFFUL;
}

/* Arming: the pool from the session seed alone. Returns the generator's state. */
static inline unsigned long bgg_pool_fill(volatile unsigned char *pool, unsigned long seed)
{
    unsigned long x = (seed & 0xFFFFFFFFUL) | 1;
    int i;

    for (i = 0; i < 256; i++) {
        x = bgg_rng(x);
        pool[i] = (unsigned char)(x >> 24);
    }
    return x;
}

/* One step's stir: one byte of the pool moves, the same on every console. */
static inline unsigned long bgg_pool_stir(volatile unsigned char *pool, unsigned long x)
{
    x = bgg_rng(x);
    pool[x & 0xFF] = (unsigned char)(pool[x & 0xFF] + (x >> 24));
    return x;
}

/* The desync check's word: the vblank waits since arming, a sum over the pool's 128 read bytes, a sum over arcade RAM. */
static inline unsigned long bgg_check(unsigned long waits, unsigned long pool_sum, unsigned long sum)
{
    return (waits ^ pool_sum << 16 ^ sum) & 0xFFFFFFFFUL;
}

#endif
