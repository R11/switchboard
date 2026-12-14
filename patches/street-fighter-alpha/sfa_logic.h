/* The hook's pure logic, shared with host_test.c: pads between SBL's peripheral data, the wire and the game. */
#ifndef SFA_LOGIC_H
#define SFA_LOGIC_H

typedef unsigned char sfa_u8;
typedef unsigned short sfa_u16;
typedef unsigned int sfa_u32;

#define SFA_SEATS 2
#define SFA_PADW  2
#define SFA_START 0x0800u               /* R L D U St A C B | R X Y Z L 0 0 0, active high: the wire's and the game's */
#define SFA_ABCS  0x0F00u               /* A+B+C+Start: the game's soft reset (0x0600F164), lsnet's leave */

/* A peripheral entry the game's cook takes as a pad (0x0600F9FC): type 0 size 2, or type 0x10 size 5. */
static inline int sfa_is_pad(sfa_u8 type, sfa_u8 size)
{
    return (type == 0 && size == 2) || (type == 0x10 && size == 5);
}

/* A peripheral entry (type, size, data hi, data lo; data active low) as the wire's pad: 0 unless it is a pad. */
static inline sfa_u16 sfa_wire_of_entry(sfa_u8 type, sfa_u8 size, sfa_u8 hi, sfa_u8 lo)
{
    sfa_u16 v;

    if (!sfa_is_pad(type, size))
        return 0;
    v = (sfa_u16)(~(hi << 8 | lo) & 0xFFF8u);
    if ((v & 0x3000u) == 0x3000u)       /* U and D together: never a pad the helper reserves */
        v &= (sfa_u16)~0x2000u;
    return v;
}

/* A bundle's pad as the game's held word: the helper's sync and absent markers are an idle pad, and the game never
   sees A+B+C+Start (the leave is lsnet's; its reset would split the room). */
static inline sfa_u16 sfa_game_pad(sfa_u16 b)
{
    if (b == 0xFFFF || b == 0xFFFE)
        return 0;
    if ((b & SFA_ABCS) == SFA_ABCS)
        b &= (sfa_u16)~SFA_START;
    return (sfa_u16)(b & 0xFFF8u);
}

/* A player block's four words (0x0600F9FC): held, the step before, pressed this step, released this step. */
static inline void sfa_block(sfa_u16 *w, sfa_u16 pad)
{
    sfa_u16 prev = w[0];

    w[0] = pad;
    w[1] = prev;
    w[2] = (sfa_u16)(pad & ~prev);
    w[3] = (sfa_u16)(prev & ~pad);
}

/* START's seed: the room's seats if it is a session of this wire (lsnet.h ls_seed_seats, for the host test). */
static inline int sfa_seed_seats(sfa_u32 d)
{
    int n = (int)((d >> 8) & 0xFF);

    return (d >> 16) == 0x4C53 && (d & 0xFF) == SFA_PADW && n >= 1 && n <= SFA_SEATS ? n : 0;
}

/* The desync check's word: the steps, a sum over the game's state and both held pads. */
static inline sfa_u32 sfa_check(sfa_u32 steps, sfa_u32 state, sfa_u32 pads)
{
    return (steps << 11 | steps >> 21) ^ state ^ (pads << 7 | pads >> 25);
}

#endif
