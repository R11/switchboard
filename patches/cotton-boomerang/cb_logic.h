/* The hook's pure logic, shared with host_test.c: pads between SGL's records, the wire and the game's pad words. */
#ifndef CB_LOGIC_H
#define CB_LOGIC_H

typedef unsigned char cb_u8;
typedef unsigned short cb_u16;
typedef unsigned int cb_u32;

#define CB_SEATS 2
#define CB_PADW  2
#define CB_START 0x0800u                /* R L D U St A C B | R X Y Z L 0 0 0, active high (the wire's) */
#define CB_ABCS  0x0F00u                /* A+B+C+Start: the game's own reset (0x060089D0), lsnet's leave */
#define CB_LOW   0x0007u                /* unused: always released in the game's active-low words */

/* A record's pad on the wire, active high: 0 if nothing is there (id FF) or a multitap; digital and 3D pads alike. */
static inline cb_u16 cb_wire_of_record(cb_u8 id, cb_u16 data)
{
    cb_u16 v;

    if (id == 0xFF || (id & 0xF0) == 0xE0)
        return 0;
    v = (cb_u16)(~data & 0xFFF8u);
    if ((v & 0x3000u) == 0x3000u)       /* U and D together: never a pad the helper reserves */
        v &= (cb_u16)~0x2000u;
    return v;
}

/* A bundle's pad as the game's active-low word: the helper's sync and absent markers are an idle pad (a connected one
   with nothing pressed), and the game never sees A+B+C+Start (the leave is lsnet's; its reset would split the room). */
static inline cb_u16 cb_game_pad(cb_u16 b)
{
    if (b == 0xFFFF || b == 0xFFFE)
        b = 0;
    if ((b & CB_ABCS) == CB_ABCS)
        b &= (cb_u16)~CB_START;
    return (cb_u16)(~b | CB_LOW);
}

/* START's seed: the room's seats if it is a session of this wire (lsnet.h ls_seed_seats, for the host test). */
static inline int cb_seed_seats(cb_u32 d)
{
    int n = (int)((d >> 8) & 0xFF);

    return (d >> 16) == 0x4C53 && (d & 0xFF) == CB_PADW && n >= 1 && n <= CB_SEATS ? n : 0;
}

/* The desync check's word: the scene, the steps, a sum over the game block's head and both cooked pads. */
static inline cb_u32 cb_check(cb_u8 scene, cb_u32 steps, cb_u32 players, cb_u32 pads)
{
    return (cb_u32)scene << 24 ^ (steps << 11 | steps >> 21) ^ players ^ (pads << 7 | pads >> 25);
}

#endif
