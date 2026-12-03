/* The Gungriffon II G5 hook's pure logic (no addresses, no I/O), so host_test.c builds what the Saturn runs: the 2-byte
 * word a console sends per run, and the 8-byte packets rebuilt from a bundle's row (NOTES.md "Words"). */
#ifndef G5_LOGIC_H
#define G5_LOGIC_H

typedef unsigned char  g5_u8;
typedef unsigned short g5_u16;
typedef unsigned int   g5_u32;

#define G5_NP           2               /* seats */
#define G5_SEED_2P      0x4C530202u     /* START's seed: 4C53 <2 seats> <2-byte pads> */
#define G5_K_NONE       0u
#define G5_K_MENU       1u
#define G5_K_BATTLE     2u
#define G5_K_CTRL       3u
#define G5_MENU_LOW     7u              /* the menu words' unused low bits as the pad code leaves them (active-low) */
#define G5_ROUNDS       8u              /* hello rounds before the console gives up */
#define G5_CFG_N        64u             /* config nibbles: the 8 table entries, 4 bytes each, high nibble first */
#define G5_QUIT         0x0F00u         /* St A C B in a pad word: lsnet.h's leave; control words keep bit 11 clear */

static inline g5_u32 g5_seats(g5_u32 seed)
{
    return seed == G5_SEED_2P ? 2u : 0u;
}

static inline g5_u32 g5_kind(g5_u32 w)
{
    return (w >> 1) & 3u;
}

/* ---- battle: [held, presses, frame, check] ---- */

/* quit: this console's raw pad has St, A, C and B down now. */
static inline g5_u32 g5_battle_word(g5_u16 held, g5_u32 quit)
{
    if (quit)
        held |= G5_QUIT;
    return (g5_u32)(held & 0xFFF8u) | G5_K_BATTLE << 1;
}

struct g5_edges {
    g5_u16 prev[G5_NP];
};

/* A slot's held and presses; a slot of another kind is an idle pad. prev: the seat's held in its last battle row. */
static inline void g5_battle_slot(struct g5_edges *e, g5_u32 s, g5_u32 w, g5_u16 *held, g5_u16 *presses)
{
    g5_u16 h = g5_kind(w) == G5_K_BATTLE ? (g5_u16)(w & 0xFFF8u) : 0;

    *held = h;
    *presses = (g5_u16)(h & ~e->prev[s]);
    e->prev[s] = h;
}

/* The check word as the helper's 6-bit aux hash: every bit of it reaches the 6. */
static inline g5_u32 g5_hash6(g5_u32 chk)
{
    chk &= 0xFFFFu;
    return (chk ^ chk >> 6 ^ chk >> 12) & 0x3Fu;
}

/* ---- menu: [presses, releases (active low), 6D00 | ready, count] ---- */

/* raw: the port's raw pad, active low (its unused low bits are 1s). */
static inline g5_u32 g5_menu_word(g5_u16 raw, g5_u32 ready, g5_u32 quit)
{
    g5_u16 on = (g5_u16)~raw;

    if (quit)
        on |= G5_QUIT;
    return (g5_u32)(on & 0xFFF8u) | G5_K_MENU << 1 | (ready & 1u);
}

/* A slot's words and ready flag: presses and releases against the seat's last menu row (another kind: nothing down). */
static inline void g5_menu_slot(struct g5_edges *e, g5_u32 s, g5_u32 w, g5_u16 *w0, g5_u16 *w1, g5_u32 *ready)
{
    g5_u16 on = g5_kind(w) == G5_K_MENU ? (g5_u16)(w & 0xFFF8u) : 0;

    *w0 = (g5_u16)(~(on & ~e->prev[s]) & 0xFFF8u) | G5_MENU_LOW;
    *w1 = (g5_u16)(~(e->prev[s] & ~on) & 0xFFF8u) | G5_MENU_LOW;
    *ready = g5_kind(w) == G5_K_MENU ? (w & 1u) : 0;
    e->prev[s] = on;
}

/* ---- control words: hello nonce 15..12, 10..4 | round parity 3 | 6; config nibble 15..12 | index 10..5 |
 * generation 4..3 | 7 ---- */

static inline g5_u32 g5_hello_word(g5_u32 round, g5_u32 nonce)
{
    return (nonce & 0x780u) << 5 | (nonce & 0x7Fu) << 4 | (round & 1u) << 3 | G5_K_CTRL << 1;
}

static inline g5_u32 g5_hello_nonce(g5_u32 w)
{
    return (w >> 5 & 0x780u) | (w >> 4 & 0x7Fu);
}

static inline g5_u32 g5_cfg_word(g5_u32 gen, g5_u32 idx, g5_u32 nib)
{
    return (nib & 15u) << 12 | (idx & 63u) << 5 | (gen & 3u) << 3 | G5_K_CTRL << 1 | 1u;
}

static inline g5_u32 g5_is_hello(g5_u32 w)
{
    return (w & 0x807u) == (G5_K_CTRL << 1) && w <= 0xFFFFu;
}

static inline g5_u32 g5_is_cfg(g5_u32 w)
{
    return (w & 0x807u) == (G5_K_CTRL << 1 | 1u) && w <= 0xFFFFu;
}

/* ---- seat discovery: the first bundle with both seats' hellos of the current round and different nonces tells each
 * console its seat; equal nonces send both consoles to the next round at the same run. ---- */

struct g5_hello {
    g5_u32 round, seat;
    g5_u16 nonce[G5_ROUNDS];
};

/* An 11-bit nonce (never 0) from the previous one and this console's entropy. */
static inline g5_u16 g5_nonce(g5_u32 prev, g5_u32 entropy)
{
    g5_u32 x = (prev + 0x9E37u) * 1103515245u + entropy * 2654435761u;

    x ^= x >> 15;
    x = (x >> 8) & 0x7FFu;
    return (g5_u16)(x ? x : 1u);
}

#define G5_HELLO_WAIT    0u
#define G5_HELLO_REROLL  1u
#define G5_HELLO_SEAT    2u
#define G5_HELLO_LOST    3u     /* neither seat holds our nonce: a stale or foreign word (never expected) */

/* One bundle's row during discovery. REROLL: the caller draws h->nonce[h->round] (the round has moved on). */
static inline g5_u32 g5_hello_row(struct g5_hello *h, const g5_u32 *row)
{
    g5_u32 na, nb;

    if (!g5_is_hello(row[0]) || !g5_is_hello(row[1]))
        return G5_HELLO_WAIT;
    if ((row[0] >> 3 & 1u) != (h->round & 1u) || (row[1] >> 3 & 1u) != (h->round & 1u))
        return G5_HELLO_WAIT;
    na = g5_hello_nonce(row[0]);
    nb = g5_hello_nonce(row[1]);
    if (na == nb) {
        h->round++;
        return G5_HELLO_REROLL;
    }
    if (na == h->nonce[h->round % G5_ROUNDS]) {
        h->seat = 0;
        return G5_HELLO_SEAT;
    }
    if (nb == h->nonce[h->round % G5_ROUNDS]) {
        h->seat = 1;
        return G5_HELLO_SEAT;
    }
    return G5_HELLO_LOST;
}

/* ---- config: 64 indexed nibbles with the stream's generation; done at the first bundle by which both seats' 64 have
 * been seen (the same bundle on both consoles). ---- */

struct g5_cfg {
    g5_u32 next, left, gen;
    g5_u8 mine[G5_CFG_N], peer[G5_CFG_N];
    g5_u8 seen[G5_NP][G5_CFG_N];
};

/* mine: the 32 table bytes. */
static inline void g5_cfg_start(struct g5_cfg *c, const g5_u8 *mine)
{
    g5_u32 i, s;

    for (i = 0; i < G5_CFG_N; i++) {
        c->mine[i] = (g5_u8)(i & 1u ? mine[i >> 1] & 15u : mine[i >> 1] >> 4);
        c->peer[i] = 0;
        for (s = 0; s < G5_NP; s++)
            c->seen[s][i] = 0;
    }
    c->next = 0;
    c->left = G5_NP * G5_CFG_N;
    c->gen = (c->gen + 1u) & 3u;
}

/* This run's word (the last nibble repeats once all have gone). */
static inline g5_u32 g5_cfg_up(struct g5_cfg *c)
{
    g5_u32 k = c->next < G5_CFG_N ? c->next++ : G5_CFG_N - 1;

    return g5_cfg_word(c->gen, k, c->mine[k]);
}

/* One bundle's row; returns 1 when the stream is complete. */
static inline g5_u32 g5_cfg_row(struct g5_cfg *c, const g5_u32 *row, g5_u32 me)
{
    g5_u32 s, k;

    for (s = 0; s < G5_NP; s++) {
        if (!g5_is_cfg(row[s]))
            continue;
        k = row[s] >> 5 & 63u;
        if ((row[s] >> 3 & 3u) != c->gen || k >= G5_CFG_N || c->seen[s][k])
            continue;
        c->seen[s][k] = 1;
        c->left--;
        if (s != me)
            c->peer[k] = (g5_u8)(row[s] >> 12 & 15u);
    }
    return c->left == 0;
}

/* The other console's table byte i (0..31). */
static inline g5_u8 g5_cfg_peer_byte(const struct g5_cfg *c, g5_u32 i)
{
    return (g5_u8)(c->peer[2 * i] << 4 | c->peer[2 * i + 1]);
}

#endif
