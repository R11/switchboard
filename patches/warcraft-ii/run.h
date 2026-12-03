/* One run of the library over lsnet.h with the channel in it: hook.c and host_test.c take the same steps. Include after
 * lsnet.h (LS_PADW LS_TRANSPORT, 2 seats). */
#ifndef RUN_H
#define RUN_H

#include "chan.h"

#define SEAT_UNKNOWN 2u
#define SEAT_WATCHER 3u

/* Which seat we are: the helper never sends a seat its own slot, so the only slot that changes is the other's. */
struct seat {
    ls_pad prev[LS_SEATS];
    unsigned int seen, masks;           /* seats whose slot changed; runs with a change */
};

/* The run begins: its slot goes up if due (the channel's next packet, a go-back first if one is due). */
static inline void run_begin(struct ch *c)
{
    ch_tick(c, S.run);
    ch_slot(c, S.run, S.local.b);
    S.aux[LS_DROPS] = (unsigned short)c->rewinds;
    ls_poll();
    ls_offer();
}

/* The run's bundle is in: the other console's slot goes to the channel, and the seat is learned. */
static inline void run_end(struct ch *c, struct seat *st, unsigned int peer)
{
    const ls_pad *row = S.q[S.run % LS_QN];
    unsigned int i, m = 0;

    for (i = 0; i < LS_SEATS; i++)
        if (ls_pad_ne(&row[i], &st->prev[i])) {
            st->prev[i] = row[i];
            m |= i ? 2u : 1u;           /* two seats; no shift by a variable (libgcc's on SH-2) */
        }
    if (m) {
        st->seen |= m;
        st->masks++;
    }
    ch_peer(c, S.run, row[peer].b);
    S.run++;
}

/* SEAT_UNKNOWN until `need` runs carried the other console's slot; SEAT_WATCHER when both slots change. */
static inline unsigned int run_seat(const struct seat *st, unsigned int need)
{
    if (st->seen == 3)
        return SEAT_WATCHER;
    if (st->masks < need || !st->seen)
        return SEAT_UNKNOWN;
    return st->seen == 1 ? 1 : 0;
}

/* After run_end: the other console's slot in the run just ended is the helper's idle pad (zeros: it gave up on that
 * seat, or that player left). A console's own slot always has a kind once it has shown. */
static inline unsigned int run_peer_idle(const struct seat *st, unsigned int peer)
{
    return st->masks && !S.q[(S.run - 1) % LS_QN][peer].b[5];
}

/* Leaving (LS_LEAVE_OF set): the runs the helper still bundles are stepped through without play, so the host's stop
 * frame is reached at once; a packet says it when a run was stepped or `again`. Returns whether one went. */
static inline unsigned int run_leave(unsigned int again)
{
    unsigned int stepped = 0;

    while (ls_have()) {
        S.run++;
        stepped = 1;
    }
    if (stepped || again)
        ls_send(S.up_pad, 0);
    return stepped || again;
}

#endif
