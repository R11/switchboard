/* The hook's pure logic, shared with host_test.c: pads between SGL's records, the wire and the game's layout. */
#ifndef BATS_LOGIC_H
#define BATS_LOGIC_H

typedef unsigned short bats_u16;

/* A record's pad on the wire, active high (R L D U St A C B | R X Y Z L 0 0 0): 0 unless a digital pad (id 0x02). */
static inline bats_u16 bats_wire_of_record(unsigned char id, unsigned char hi, unsigned char lo)
{
    return id == 0x02 ? (bats_u16)(~(hi << 8 | lo) & 0xFFF8) : 0;
}

/* The wire's pad in the game's layout, as 0x0602355C builds it: U D L R | B C A St | Z Y X R | L. */
static inline bats_u16 bats_game_pad(bats_u16 w)
{
    return (bats_u16)((w >> 12 & 0x000F) | (w >> 4 & 0x00F0) | (w << 4 & 0x0F00) | (w << 9 & 0x1000));
}

/* A bundle's pad for a seat: the helper's sync and absent markers are no buttons. */
static inline bats_u16 bats_seat_pad(bats_u16 b)
{
    return b == 0xFFFF || b == 0xFFFE ? 0 : b;
}

/* The desync check's word: the arcade frame counter, the scene, a sum over arcade work RAM. */
static inline unsigned long bats_check(bats_u16 frame, bats_u16 scene, unsigned long sum)
{
    return (unsigned long)frame ^ (unsigned long)scene << 16 ^ sum;
}

#endif
