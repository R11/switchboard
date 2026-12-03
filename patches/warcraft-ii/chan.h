/* The glue's exchanges as a numbered stream per console, one 12-byte slot per run, taken in order only: the wire plays
 * a lost run as the run before and a delay change repeats bundles; XBExchangeGameData's callers expect neither. */
#ifndef CHAN_H
#define CHAN_H

typedef unsigned char ch_u8;
typedef unsigned int  ch_u32;

#define CH_W      12u       /* a packet and a slot (helper LS_TRANSPORT) */
#define CH_WS     16u       /* a row: a power of two, so no index needs a multiply */
#define CH_TX     128u      /* own packets kept for going back (power of two, > seq window) */
#define CH_RX     64u       /* the other console's packets kept until paired (power of two) */
#define CH_HELLO  0x7Eu     /* kind of a slot sent before our first packet (the seat handshake) */
#define CH_NAK    0x80u
#define CH_SLACK  8u        /* runs past twice the longest ack before a silent go-back */
#define CH_WIN    112u      /* most own packets unacked: the seq is 8 bits, and acks are compared mod 256 */

/* A slot: seq (the tag's low byte), pad_a, pad_b, kind | NAK, info, check, ack (the next seq we expect). */
struct ch {
    ch_u32 count;           /* own packets queued: the next one's seq */
    ch_u32 next_tx;         /* the next own packet to put in a slot */
    ch_u32 sent_hi;         /* one past the highest own packet ever sent */
    ch_u32 acked;           /* the other console has every own packet below this */
    ch_u32 exp;             /* the next packet expected from the other console */
    ch_u32 base;            /* the lowest of its packets not paired yet (CH_RX room counts from here) */
    ch_u32 nak;             /* one of its packets ahead of exp came since the last one taken */
    ch_u32 lat;             /* longest runs from sending a packet to its ack */
    ch_u32 rewind_run, rewinds, gaps, dups, full;
    ch_u8 tx[CH_TX][CH_WS]; /* own packets, as the glue gave them */
    ch_u32 tx_run[CH_TX];   /* the run each was last put in a slot */
    ch_u8 rx[CH_RX][CH_WS]; /* its packets, as the glue will take them */
};

static inline void ch_copy(volatile ch_u8 *d, const volatile ch_u8 *s, ch_u32 n)
{
    ch_u32 i;

    for (i = 0; i < n; i++)
        d[i] = s[i];
}

static inline void ch_init(struct ch *c)
{
    volatile ch_u8 *p = (volatile ch_u8 *)c;
    ch_u32 i;

    for (i = 0; i < sizeof *c; i++)
        p[i] = 0;
    c->lat = 4;
}

static inline ch_u32 ch_kind_ok(ch_u32 k)
{
    return k >= 0x40u && k <= 0x6Fu;
}

/* The glue's next packet (exchange `count`). The caller keeps count - acked under CH_WIN first (ch_room). */
static inline void ch_put(struct ch *c, const ch_u8 *pkt)
{
    ch_copy(c->tx[c->count & (CH_TX - 1)], pkt, CH_W);
    c->count++;
}

static inline ch_u32 ch_room(const struct ch *c)
{
    return c->count - c->acked < CH_WIN;
}

/* Go back when the oldest unacked packet has waited too long (its slot, or the NAK for it, was lost), once per RTT. */
static inline void ch_tick(struct ch *c, ch_u32 run)
{
    if (c->acked < c->next_tx && run - c->tx_run[c->acked & (CH_TX - 1)] > (c->lat << 1) + CH_SLACK &&
        run - c->rewind_run > c->lat + 2) {
        c->next_tx = c->acked;
        c->rewind_run = run;
        c->rewinds++;
    }
}

/* This run's slot: the next own packet not sent yet, else the last one again (carrying a fresh ack), else a hello. */
static inline void ch_slot(struct ch *c, ch_u32 run, ch_u8 *out)
{
    ch_u32 j, i;
    const ch_u8 *p;

    if (c->next_tx < c->count) {
        j = c->next_tx++;
        c->tx_run[j & (CH_TX - 1)] = run;
        if (c->next_tx > c->sent_hi)
            c->sent_hi = c->next_tx;
    } else if (c->count) {
        j = c->count - 1;
    } else {
        for (i = 0; i < CH_W; i++)
            out[i] = 0;
        out[0] = (ch_u8)run;            /* changes every run: the seat handshake sees the other console's seat */
        out[5] = (ch_u8)(CH_HELLO | (c->nak ? CH_NAK : 0));
        out[11] = (ch_u8)c->exp;
        return;
    }
    p = c->tx[j & (CH_TX - 1)];
    out[0] = p[1];                      /* the tag's low byte */
    for (i = 1; i < 5; i++)
        out[i] = p[i + 1];              /* pad_a, pad_b */
    out[5] = (ch_u8)(p[6] | (c->nak ? CH_NAK : 0));
    out[6] = p[7];
    for (i = 7; i < 11; i++)
        out[i] = p[i + 1];              /* check */
    out[11] = (ch_u8)c->exp;
}

/* The other console's slot from this run's bundle: no glue kind (idle 00, absent FF) is no packet; one ahead of exp
 * is a gap (NAK until it comes), one behind a repeat. */
static inline void ch_peer(struct ch *c, ch_u32 run, const ch_u8 *s)
{
    ch_u32 k = s[5] & 0x7Fu, d, i;
    ch_u8 *p;

    if (!ch_kind_ok(k) && k != CH_HELLO)
        return;
    d = (ch_u32)(ch_u8)(s[11] - (ch_u8)c->acked);
    if (d && c->acked + d <= c->sent_hi) {
        i = run - c->tx_run[(c->acked + d - 1) & (CH_TX - 1)];
        if (i > c->lat && i < 0x400u)
            c->lat = i;
        c->acked += d;
        if (c->next_tx < c->acked)
            c->next_tx = c->acked;
    }
    if ((s[5] & CH_NAK) && c->acked < c->next_tx && run - c->rewind_run > c->lat + 2) {
        c->next_tx = c->acked;          /* it saw a gap: send again from what it has */
        c->rewind_run = run;
        c->rewinds++;
    }
    if (k == CH_HELLO)
        return;
    d = (ch_u32)(ch_u8)(s[0] - (ch_u8)c->exp);
    if (d == 0) {
        if (c->exp - c->base >= CH_RX) {
            c->full++;                  /* no room until the glue pairs more: it comes again */
            return;
        }
        p = c->rx[c->exp & (CH_RX - 1)];
        p[0] = (ch_u8)(c->exp >> 8);
        p[1] = s[0];
        for (i = 1; i < 5; i++)
            p[i + 1] = s[i];
        p[6] = (ch_u8)k;
        p[7] = s[6];
        for (i = 7; i < 11; i++)
            p[i + 1] = s[i];
        c->exp++;
        c->nak = 0;
    } else if (d < 0x80u) {
        c->gaps++;
        c->nak = 1;
    } else {
        c->dups++;
    }
}

/* Exchange k's pair is here (both consoles' packet k). */
static inline ch_u32 ch_ready(const struct ch *c, ch_u32 k)
{
    return k < c->exp && k < c->count;
}

/* Exchange k's pair: master first. Moves base past it. */
static inline void ch_pair(struct ch *c, ch_u32 k, ch_u32 master, ch_u8 *m, ch_u8 *s)
{
    const ch_u8 *own = c->tx[k & (CH_TX - 1)], *peer = c->rx[k & (CH_RX - 1)];

    ch_copy(m, master ? own : peer, CH_W);
    ch_copy(s, master ? peer : own, CH_W);
    if (k + 1 > c->base)
        c->base = k + 1;
}

#endif
