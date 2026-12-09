/* Gungriffon II (Japan) 2P online, from eaudunord's XBAND build G5: its glue's three exchanges become lockstep runs
 * (NOTES.md). The lockstep transport is patches/common/lsnet.h; the hook lives in G5's own modem transport code. */
#include "g5_logic.h"

typedef unsigned char  u8;
typedef unsigned short u16;
typedef unsigned int   u32;

#define REG8(a)  (*(volatile u8 *)(a))
#define REG16(a) (*(volatile u16 *)(a))
#define REG32(a) (*(volatile u32 *)(a))

#define LS_SEATS G5_NP
#define LS_PADW  2
#define LS_KEEPALIVE
#define LS_KEEPALIVE_INFO LS_STALL      /* old-run keepalives as STALLs: the helper allows a masked load 6 s */
#define LS_DROP_RESETS
#ifdef HARNESS
#error "no rig mailbox build for this hook"
#endif
#define LS_READ2
#include "lsnet.h"
#include "ls_vbl.h"

/* The switchboard's mailbox (mkdisc.py --mailbox 06005FFC), read before the stub's IP copy wipes it. */
#define MAILBOX     ((volatile u32 *)0x06005FF8UL)     /* [0] the session seed, [1] START's seed */
#define FRT_FRCH    (*(volatile u8 *)0xFFFFFE12UL)     /* SH-2 free-running counter: read H, then L */
#define FRT_FRCL    (*(volatile u8 *)0xFFFFFE13UL)

/* G5 /GAME2/0 glue addresses (NOTES.md "What G5 is"). */
#define G5_REC          0x202EC000UL    /* the launch record the glue keeps (cache-through) */
#define G5_REC_NET      (G5_REC + 0x28) /* 2: a network game */
#define G5_REC_MASTER   (G5_REC + 0x29) /* 1: master (P1's loadout table, the first packet) */
#define G5_DEPTH        0x202EC248UL    /* the transport's pipeline depth, read by the game layer */
#define G5_MAGIC        0x202EF840UL    /* 'GG21': the record check's mark */
#define G5_CFG_TABLE    0x26010740UL    /* /2's local loadout table, 8 entries of two halfwords */
#define G5_PAD_NOW      0x26052880UL    /* ROBSYS: this frame's pad, active high */
#define G5_P1_RAW       0x26023B60UL    /* /2: port 1's raw pad pointer (byte 2: St A C B, active low) */

typedef struct { u16 w[4]; } pkt;

static struct g5_hello Hl;
static struct g5_cfg Cf;
static struct g5_edges Eb, Em;     /* each seat's last battle / menu slot */
static u8 Tmine[32];               /* this console's loadout table as it streamed */
static u32 t_row[G5_NP], t_hash;

/* What a bench reads (hook.sym _g5). */
struct g5_state {
    u32 seed, sseed, seats, active, seat, run, stalls, fields;
    u32 menu_low_or, menu_low_and, press_low_or, held_b2_or, chk, fatal, fatal_detail, cfg_runs, battles, menus;
    u32 rx_bad, rx_next, cdw_calls, cdw_keep, held_or, menu_quits;
};
volatile struct g5_state g5 = { .menu_low_and = 7 };

/* Concurrency: the main context's lsnet calls run masked except ls_wait; while t_in_wait the VBL does no UART work. */
static volatile u32 t_in_wait;

static unsigned long ls_hash(void)
{
    return t_hash;
}

static u32 frc(void)
{
    u32 h = FRT_FRCH;
    return h << 8 | FRT_FRCL;
}

#ifdef DIAG
/* Bench build: a fatal holds, masked, for the bench to read g5.fatal (mkg5.py refuses a hook with this symbol). */
void __attribute__((noinline, noreturn)) g5_hold(void)
{
    ls_mask_irq();
    for (;;)
        ;
}
#endif

/* A rule of the session broke (no seat, a foreign hello, a config table that moved): back to the front end. */
static void __attribute__((noinline, noreturn)) fatal(u32 code, u32 detail)
{
    g5.fatal = code;
    g5.fatal_detail = detail;
#ifdef DIAG
    g5_hold();
#else
    ls_sysres();
#endif
}

/* One run: this console's word up, the run's bundle in; t_row holds both seats' words. */
static const u32 *__attribute__((noinline)) step(u32 word, u32 hash)
{
    unsigned long sr = ls_mask_irq();

    t_hash = hash;
    S.local = (ls_pad)word;
    ls_vbl_chain(LS_VEC_VBLANK_OUT);
    ls_poll();
    ls_offer();
    if (!ls_have()) {
        t_in_wait = 1;
        ls_unmask_irq(sr);                  /* the caller's mask: the hello (g5_conn) waits masked */
        ls_wait();
        sr = ls_mask_irq();
        t_in_wait = 0;
    }
    t_row[0] = ls_pad_of(0);
    t_row[1] = ls_pad_of(1);
    S.run++;
    g5.run = S.run;
    g5.stalls = S.aux[LS_STALLS];
    g5.rx_bad = S.aux[LS_RX_BAD];
    g5.rx_next = S.rx_next;
    ls_unmask_irq(sr);
    return t_row;
}

/* ----------------------------------------------------------------- entries -- */

/* The stub's record check: a lockstep launch (START's seed 4C530202) gets the record G5's game layer reads, as a
 * network game; anything else stops at the stub, as G5 does without XBAND OS's record. */
u32 g5_record(u32 lib)
{
    u32 i;

    (void)lib;
    g5.seed = MAILBOX[1];
    g5.sseed = MAILBOX[0];
    g5.seats = g5_seats(g5.seed);
    if (!g5.seats || ls_take_seed(g5.seed) != 2)
        return 1;
    for (i = 0; i < 0x80; i += 4)
        REG32(G5_REC + i) = 0;
    REG32(G5_REC) = g5.sseed;
    REG8(G5_REC_NET) = 2;
    REG8(G5_REC_MASTER) = 0;
    REG32(G5_MAGIC) = 0x47473231u;
    return 0;
}

/* Connect, called masked: the session starts and the hello tells this console its seat (seat 1, the host, is master). */
u32 g5_conn(void)
{
    const u32 *row;
    u32 r;

    if (!g5.seats)
        fatal(1, 0);
    if (g5.active)
        return 2;
    ls_arm();
    g5.active = 1;
    Hl.nonce[0] = g5_nonce(g5.sseed, frc() ^ g5.fields << 16);
    for (;;) {
        row = step(g5_hello_word(Hl.round, Hl.nonce[Hl.round % G5_ROUNDS]), 0);
        r = g5_hello_row(&Hl, row);
        if (r == G5_HELLO_SEAT)
            break;
        if (r == G5_HELLO_LOST)
            fatal(2, row[0]);
        if (r == G5_HELLO_REROLL) {
            if (Hl.round >= G5_ROUNDS)
                fatal(3, Hl.round);
            Hl.nonce[Hl.round % G5_ROUNDS] = g5_nonce(Hl.nonce[(Hl.round - 1) % G5_ROUNDS],
                                                       S.aux[LS_STALLS] ^ frc() << 12);
        }
    }
    g5.seat = Hl.seat;
    REG8(G5_REC_MASTER) = Hl.seat == 0;
    return 2;
}

u32 g5_open(u32 size, u32 depth)
{
    (void)size;
    (void)depth;
    REG8(G5_DEPTH) = 0;
    return 0;
}

static pkt *slot_pkt(pkt *mo, pkt *so, u32 s)
{
    return s == 0 ? mo : so;
}

/* Battle: the held word goes up; each seat's presses come from its battle slots; the check word is the aux hash. */
u32 g5_xbattle(const pkt *tx, pkt *mo, pkt *so)
{
    const u32 *row;
    u32 s;

    g5.held_b2_or |= tx->w[0] & 4u;
    g5.held_or |= tx->w[0];
    g5.chk = tx->w[3];
    g5.battles++;
    row = step(g5_battle_word(tx->w[0], (REG16(G5_PAD_NOW) & G5_QUIT) == G5_QUIT), g5_hash6(tx->w[3]));
    for (s = 0; s < G5_NP; s++) {
        pkt *p = slot_pkt(mo, so, s);
        g5_battle_slot(&Eb, s, row[s], &p->w[0], &p->w[1]);
        p->w[2] = tx->w[2];
        p->w[3] = tx->w[3];
    }
    return 0;
}

/* Menu: the raw pad goes up; each seat's presses and releases come from its menu slots. */
u32 g5_xmenu(const pkt *tx, pkt *mo, pkt *so)
{
    const u32 *row;
    u32 s, ready;
    u16 raw = REG16(REG32(G5_P1_RAW) + 2);

    g5.menu_low_or |= raw & 7u;
    g5.menu_low_and &= raw & 7u;
    g5.menus++;
    if (!(raw & G5_QUIT))
        g5.menu_quits++;
    row = step(g5_menu_word(raw, tx->w[2] & 1u, !(raw & G5_QUIT)), 0);
    for (s = 0; s < G5_NP; s++) {
        pkt *p = slot_pkt(mo, so, s);
        g5_menu_slot(&Em, s, row[s], &p->w[0], &p->w[1], &ready);
        p->w[2] = (u16)((tx->w[2] & ~1u) | ready);
        p->w[3] = tx->w[3];
    }
    return 0;
}

/* Config: round 0 streams both tables; each round answers from them. The peer's mode word is ours with bit 0 flipped
 * (G5's check 0x002EE928 requires exactly that), so it is not sent. */
u32 g5_xconfig(const pkt *tx, pkt *mo, pkt *so)
{
    u32 i = tx->w[0] & 7u, k, s;
    pkt *me, *peer;

    if (i == 0) {
        u8 mine[32];
        for (k = 0; k < 16; k++) {
            u16 v = REG16(G5_CFG_TABLE + 2 * k);
            mine[2 * k] = (u8)(v >> 8);
            mine[2 * k + 1] = (u8)v;
        }
        for (k = 0; k < 32; k++)
            Tmine[k] = mine[k];
        g5_cfg_start(&Cf, mine);
        for (k = 0;; k++) {
            if (g5_cfg_row(&Cf, step(g5_cfg_up(&Cf), 0), g5.seat))
                break;
            if (k > 4000u)
                fatal(4, k);
        }
        g5.cfg_runs = k + 1;
    }
    if (tx->w[2] != (u16)(Tmine[4 * i] << 8 | Tmine[4 * i + 1]) ||
        tx->w[3] != (u16)(Tmine[4 * i + 2] << 8 | Tmine[4 * i + 3]))
        fatal(5, i);
    s = g5.seat;
    me = slot_pkt(mo, so, s);
    peer = slot_pkt(mo, so, 1 - s);
    for (k = 0; k < 4; k++)
        me->w[k] = tx->w[k];
    peer->w[0] = tx->w[0];
    peer->w[1] = (u16)(tx->w[1] ^ 1u);
    peer->w[2] = (u16)(g5_cfg_peer_byte(&Cf, 4 * i) << 8 | g5_cfg_peer_byte(&Cf, 4 * i + 1));
    peer->w[3] = (u16)(g5_cfg_peer_byte(&Cf, 4 * i + 2) << 8 | g5_cfg_peer_byte(&Cf, 4 * i + 3));
    return 0;
}

/* The IP's CD wait (0x060037BC), which program loads spin through with the VBL masked: drain the FIFO, an old-run STALL
 * after G5_CDW_KEEP calls without a VBL, then the same 32,769 spins and r0 >= 0. */
#define G5_CDW_KEEP 16u
u32 g5_cdwait(void)
{
    static u32 vbl, still;
    unsigned long sr;
    volatile u32 i;

    if (g5.active && !t_in_wait) {
        sr = ls_mask_irq();
        ls_rx();
        if (g5.fields != vbl) {
            vbl = g5.fields;
            still = 0;
        } else if (++still >= G5_CDW_KEEP && S.run >= 2) {
            still = 0;
            g5.cdw_keep++;
            S.run -= 2;
            ls_send(0, LS_STALL);
            S.run += 2;
        }
        ls_unmask_irq(sr);
    }
    g5.cdw_calls++;
    for (i = 0; i <= 0x8000u; i++)
        ;
    return 0x8032u;
}

/* The glue's wait loops (config, barrier). */
void g5_pump(void)
{
    unsigned long sr;

    if (!g5.active)
        return;
    sr = ls_mask_irq();
    ls_rx();
    ls_unmask_irq(sr);
}

/* V-Blank-OUT, before the game's: the field's second read (g5_vbl reads at the V-Blank-IN). */
void ls_vbl_core(void)
{
    if (g5.active && !t_in_wait)
        ls_vbl_read2();
}

/* Every field once connected (G5's VBL chain, 0x002EF000 -> 0x002EE380). */
void g5_vbl(void)
{
    g5.fields++;
    if (!g5.active || t_in_wait)
        return;
    ls_rx();
    ls_keepalive();
}
