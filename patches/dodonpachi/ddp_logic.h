/* The hook's pure logic, shared with host_test.c: pads between SGL's records, the wire and the session's records. */
#ifndef DDP_LOGIC_H
#define DDP_LOGIC_H

typedef unsigned short ddp_u16;

/* SGL PerDigital, as the game reads it: id at +0, data +2, push +4 (pressed this step), pull +6, all active low. */
struct ddp_per {
    unsigned char id, ext;
    ddp_u16 data, push, pull;
    unsigned long pad[4];
};

/* A record's pad on the wire, active high (R L D U St A C B | R X Y Z L 0 0 0): 0 if none or a multitap. */
static inline ddp_u16 ddp_wire_of_record(unsigned char id, ddp_u16 data)
{
    ddp_u16 v;

    if (id == 0xFF || (id & 0xF0) == 0xE0)
        return 0;
    v = (ddp_u16)~data & 0xFFF8;
    if ((v & 0x3000) == 0x3000)             /* U and D together: never a pad the helper reserves */
        v &= (ddp_u16)~0x2000;
    return v;
}

/* A bundle's pad for a seat: the helper's sync and absent markers are no buttons. */
static inline ddp_u16 ddp_seat_pad(ddp_u16 b)
{
    return b == 0xFFFF || b == 0xFFFE ? 0 : (ddp_u16)(b & 0xFFF8);
}

/* A seat's record for this step from its pad and the last step's (both active high); returns the pad to keep. */
static inline ddp_u16 ddp_fill(struct ddp_per *p, ddp_u16 b, ddp_u16 held)
{
    p->id = 0x02;
    p->data = (ddp_u16)(~b | 0x0007);
    p->push = (ddp_u16)~(b & ~held);
    p->pull = (ddp_u16)~(held & ~b);
    return b;
}

/* The desync check's word: the table RNG's index, the main loop's frame count, the game state flags, a sum over both
   players' work (0x060C0000-0x060C03FF). */
static inline unsigned long ddp_check(unsigned char rng, ddp_u16 frame, unsigned long flags, unsigned long sum)
{
    return (unsigned long)rng ^ (unsigned long)frame << 8 ^ flags ^ sum;
}

#endif
