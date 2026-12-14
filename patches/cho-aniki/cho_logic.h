/* The hook's pure logic, shared with host_test.c: pads between the game's port records, the wire and the game's pad
 * words (NOTES.md, The pad). */
#ifndef CHO_LOGIC_H
#define CHO_LOGIC_H

typedef unsigned char cho_u8;
typedef unsigned short cho_u16;
typedef unsigned long cho_u32;

#define CHO_SEATS  2
#define CHO_PADW   2
#define CHO_START  0x0800u              /* R L D U St A C B | R X Y Z L 0 0 0, active high (the game's and the wire's) */
#define CHO_ABCS   0x0F00u              /* A+B+C+Start: the game's own reset test, lsnet's leave */
#define CHO_LOW    0x0007u              /* never set: the game's decode writes 5 for "no pad" */

/* This console's pad from a port record as the vblank-out copies it (status, id, data active low), the way the game's
   decode 0x06013B18 reads it: status 0 with data is a pad; a zero record, status 0xF0 (nothing in the port) or any
   other status is none. */
static inline cho_u16 cho_local(cho_u8 st, cho_u8 id, cho_u8 hi, cho_u8 lo)
{
    if (st != 0 || (id == 0 && hi == 0 && lo == 0))
        return 0;
    return (cho_u16)(~((unsigned)hi << 8 | lo) & ~CHO_LOW & 0xFFFFu);
}

/* A bundle's pad as the game's pad word: the helper's sync and absent markers are no buttons, the absent marker's bits
   never set, and the game never sees A+B+C+Start (the leave is lsnet's; the game's own reset would split the room). */
static inline cho_u16 cho_game_pad(cho_u16 b)
{
    if (b == 0xFFFF || b == 0xFFFE)
        return 0;
    b &= (cho_u16)~CHO_LOW;
    if ((b & CHO_ABCS) == CHO_ABCS)
        b &= (cho_u16)~CHO_START;
    return b;
}

/* START's seed: the room's seats if it is a session of this wire (lsnet.h ls_seed_seats, for the host test). */
static inline int cho_seed_seats(cho_u32 d)
{
    int n = (int)((d >> 8) & 0xFF);

    return (d >> 16) == 0x4C53 && (d & 0xFF) == CHO_PADW && n >= 1 && n <= CHO_SEATS ? n : 0;
}

/* The desync check's word: the game's mode and sub-mode and both players' pad words as the game holds them. */
static inline cho_u32 cho_check(cho_u16 mode, cho_u16 sub, cho_u16 p1, cho_u16 p2)
{
    return (cho_u32)mode << 24 ^ (cho_u32)sub << 16 ^ (cho_u32)p1 ^ ((cho_u32)p2 << 5 | (cho_u32)p2 >> 11);
}

/* One seat's movie pad read (seat 0: 0x0604F8C0, seat 1: 0x0604F9F4) on the game's movie words: pressed and held
   active high, b2 the movie, mine 0x060557B6 / 0x060557B8, cnt the word at 0x06016B12. Returns 1 when the movie
   stops (the game's stop call and 0x060622FC = 2 are the caller's). */
static inline int cho_movie_seat(int seat, cho_u16 pressed, cho_u16 held, cho_u16 b2, cho_u16 mine, cho_u16 cnt,
                                 cho_u16 *a4, cho_u16 *b4, cho_u16 *a8)
{
    int stop = 0;

    if ((held & CHO_ABCS) == CHO_ABCS) {
        *a4 = 99;
        pressed = 0;
        stop = 1;
        *b4 = 1;
    }
    if ((cho_u32)mine == (cho_u32)cnt + 1 && *a8 == (seat ? 1 : 0x8001))
        return stop;
    if (pressed & 0x0100 && b2 == 5) {
        pressed = 0;
        stop = 1;
    }
    if (!(pressed & CHO_START) || b2 == 18)
        return stop;
    *b4 = 1;
    if (b2 == 5 && (*a8 == (seat ? 1 : 0x8001) || *a8 == 2))
        *a8 = seat ? 0x8001 : 1;
    return 1;
}

#endif
