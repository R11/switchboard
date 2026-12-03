/* The three-console rules as pure logic, shared by hook.c and host_test.c: console k plays seat k as player k; a seat
 * absent at run 0 or past the session is an unplugged pad. Wire pad: R L D U St A C B | R X Y Z L 0 0 0, the game's
 * word mapped one to one (A+B+C+Start is 0x0F00). */
#ifndef TDD3_LOGIC_H
#define TDD3_LOGIC_H

#include "tdd_logic.h"

typedef unsigned short t3_u16;
typedef unsigned int   t3_u32;

#define T3_MAGIC   0x4C53u      /* START's seed: 4C53 <seats> <pad bytes> */
#define T3_WIDTH   2u
#define T3_SEATS   3u           /* the game has three pads */
#define T3_LEAVE   0x0F00u      /* wire St A C B */
#define T3_GLEAVE  0x00F0u      /* game B A C Start */
#define T3_BARRIER 0xFFFFu      /* the helper's sync mark */
#define T3_ABSENT  0xFFFEu      /* the helper's mark: no console in this seat at the start */

/* wire bit of game bit i */
static const t3_u16 t3_wire_bit[13] = {
    0x2000u, 0x1000u, 0x4000u, 0x8000u,             /* Down Up Left Right */
    0x0100u, 0x0400u, 0x0200u, 0x0800u,             /* B A C Start */
    0x0010u, 0x0020u, 0x0040u, 0x0080u, 0x0008u,    /* Z Y X R L */
};

/* Seats in a lockstep START seed for this disc, 0 if it is not one (offline: the stock game). */
static inline t3_u32 t3_seats(t3_u32 seed)
{
    t3_u32 n = (seed >> 8) & 0xFF;

    if ((seed >> 16) != T3_MAGIC || (seed & 0xFF) != T3_WIDTH || n < 1 || n > T3_SEATS)
        return 0;
    return n;
}

static inline t3_u16 t3_to_wire(t3_u32 g)
{
    t3_u32 i, w = 0;

    for (i = 0; i < 13; i++)
        if (g & (1u << i))
            w |= t3_wire_bit[i];
    return (t3_u16)w;
}

static inline t3_u16 t3_from_wire(t3_u32 w)
{
    t3_u32 i, g = 0;

    for (i = 0; i < 13; i++)
        if (w & t3_wire_bit[i])
            g |= 1u << i;
    return (t3_u16)g;
}

/* This console's pad in the game's format: Saturn port 1's, else port 2's. */
static inline t3_u16 t3_local(const tl_u32 pres[2], const tl_u32 btn[2])
{
    return (t3_u16)((pres[0] ? btn[0] : pres[1] ? btn[1] : 0) & TL_BUTTONS);
}

/* One parse of this console's own pad: 1 if Start, A, C and B are held together in it (the player leaves). */
static inline t3_u32 t3_leave_parse(t3_u32 local)
{
    return (local & T3_GLEAVE) == T3_GLEAVE;
}

/* A step's pad (wire format): presses since the last step and the pad now, only the pad now after more than
 * T3_ACC_FIELDS fields without a step. St A C B together go up exactly when a parse since the last step held them. */
#define T3_ACC_FIELDS 8u

static inline t3_u16 t3_up_pad(t3_u32 acc, t3_u32 local, t3_u32 fields_since_step, t3_u32 together)
{
    t3_u32 g = (fields_since_step <= T3_ACC_FIELDS ? acc : 0u) | local;

    if (together)
        g |= T3_GLEAVE;
    else if ((g & T3_GLEAVE) == T3_GLEAVE)
        g = (g & ~T3_GLEAVE) | (local & T3_GLEAVE);
    return t3_to_wire(g);
}

/* Seats present from the start: one bit per seat of the session, less any seat the run-0 bundle marks absent. */
static inline t3_u32 t3_present(t3_u32 seats, t3_u32 run, const t3_u16 *row, t3_u32 present)
{
    t3_u32 i;

    if (run == 0) {
        present = (1u << seats) - 1;
        for (i = 0; i < seats; i++)
            if (row[i] == T3_ABSENT)
                present &= ~(1u << i);
    }
    return present;
}

/* Player i's wire word from a bundle: 0 for a seat not present, a sync mark or an absent mark. */
static inline t3_u32 t3_wire_buttons(const t3_u16 *row, t3_u32 present, t3_u32 i)
{
    if (i >= T3_SEATS || !(present & (1u << i)) || row[i] == T3_BARRIER || row[i] == T3_ABSENT)
        return 0;
    return row[i];
}

static inline t3_u32 t3_buttons(const t3_u16 *row, t3_u32 present, t3_u32 i)
{
    return t3_from_wire(t3_wire_buttons(row, present, i));
}

/* The field clock while the VBL interrupt is masked (the game loads files with SR.I = 15): the whole fields of FRC
 * ticks since the last masked poll. Unmasked polls and t3_clk_restart restart it; polls must come < 65,536 ticks apart. */
struct t3_clk {
    t3_u32 last, acc, on;
};

static inline void t3_clk_restart(struct t3_clk *c)
{
    c->on = 0;      /* a load begins */
}

static inline t3_u32 t3_masked_fields(struct t3_clk *c, t3_u32 frc, t3_u32 masked, t3_u32 ticks)
{
    t3_u32 n = 0;

    if (!masked || !ticks) {
        c->on = 0;
        return 0;
    }
    if (c->on) {
        c->acc += (frc - c->last) & 0xFFFFu;
        while (c->acc >= ticks) {
            c->acc -= ticks;
            n++;
        }
    } else {
        c->on = 1;
        c->acc = 0;
    }
    c->last = frc;
    return n;
}

/* A bundle into the exchanged block; 1 when the pad count changed (the caller raises the game's sticky flag). */
static inline t3_u32 t3_apply(struct tl_state *s, const t3_u16 *row, t3_u32 present)
{
    t3_u32 p, chg = 0;

    for (p = 0; p < T3_SEATS; p++)
        chg |= tl_pad_write(s, p, t3_buttons(row, present, p), (present >> p) & 1u);
    return chg;
}

#endif
