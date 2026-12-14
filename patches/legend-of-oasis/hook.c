/* The Legend of Oasis (USA) MK-81302 V1.002: the game's own two-player mode (a second Leon on pad 2) for two
 * Saturns, one step a game frame (NOTES.md). The lockstep transport is patches/common/lsnet.h. */
#include "oasis_logic.h"

typedef void (*fn0)(void);
#define PAD_STEP()  ((fn0)0x06004CF8)()                 /* the game's pad step: the peripheral table -> P1/P2 records */
#define VBI_STOCK() ((fn0)0x06004B1C)()                 /* the game's vblank-in handler */
#define SRAND(s)    ((void (*)(unsigned long))0x06009D72)(s)
#define SPAWN()     ((fn0)0x06009BAC)()                 /* the clone's spawn, as the Z menu's L+X calls it */
#define KRNL_ENTRY  ((fn0)0x06004000)                   /* 0TH2.BIN */

#define B(a)  (*(volatile unsigned char *)(a))
#define SB(a) (*(volatile signed char *)(a))
#define W(a)  (*(volatile unsigned short *)(a))
#define SW(a) (*(volatile short *)(a))
#define L(a)  (*(volatile unsigned long *)(a))
#define PER_TABLE  (*(unsigned char *volatile *)0x0609320C)    /* the SMPC parse's peripheral table, 4 bytes a port */
#define PER_STAT   (*(unsigned char *volatile *)0x06093210)    /* +1 port 1's count, +3 port 2's */
#define FRAME_FLAG SB(0x0609653C)       /* 1: main finished a frame; the vblank-in commits it (-1) and releases main */
#define VBLANKS    L(0x06096530)        /* +1 every vblank-in */
#define MODE       B(0x0609653F)        /* 1 title, 2 field, 3 menus, 4 dialogue */
#define P1_STATE   SW(0x06088D30)       /* > 0: P1's object in play */
#define P1_HP      W(0x06088DA2)        /* the shared HP; the clone's is a copy */
#define CLONE_SLOT W(0x06088E44)        /* 0: no clone */
#define VBL_CB     L(0x06093204)        /* the per-vblank callback */
#define MOVIE_SKIP B(0x002FDF24)        /* the attract movie ends when set (its callback sets it on P1's Start) */
#define RNG_INDEX  L(0x0609325C)
#define RNG_WORD   L(0x06093260)
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define LS_SEATS OS_SEATS
#define LS_PADW  2
#define LS_DROP_RESETS              /* a call lost in a wait: back to Aether (the step has no offline way on) */
#define LS_SENDS_SYNC               /* at the movie's end every console waits with LS_PAD_SYNC */
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"

/* .text2 runs at 0x06002500 (the IP's dead security code, above the bss), copied by hook_boot from 0TH2.BIN's tail. */
#define T2 __attribute__((section(".text2"), noinline))
#define TEXT2_SRC ((unsigned long *)0x06086C00)       /* mkoasis.py appends .text2 to 0TH2.BIN (0x82C00 bytes) */

static struct {
    unsigned long sseed;
    unsigned long offered;          /* the movie run whose pad went up, plus 1 */
    unsigned char movie;            /* the movie's callback was seen since the last step */
    unsigned short acc, now;        /* presses since the last step; the pad as last read */
    unsigned char leave;
    unsigned char bad_low, bad_krnl;   /* a patch table that did not find its stock words (1 + its index) */
    unsigned char tab[OS_SEATS * 4], stat[4];
} G;

static unsigned long ls_hash(void)
{
    return os_hash(RNG_INDEX, RNG_WORD, P1_HP);
}

static os_u32 get_vbr(void)
{
    os_u32 v;

    __asm__ volatile("stc vbr,%0" : "=r"(v));
    return v;
}
#define TRAP_VECTOR (*(volatile unsigned long *)(get_vbr() + 4 * OS_TRAP_VEC))

/* After the movie, before the next step: every console steps on, LS_PAD_SYNC up, until the run whose bundle says
   every seat's movie is over, so all leave it at one run. Movie and wait runs never reach the records. */
T2 static void movie_end(void)
{
    int i, more;

    G.movie = 0;
    do {
        S.local = LS_PAD_SYNC;
        ls_next();
        for (more = i = 0; i < S.seats; i++)
            more |= ls_pad_of(i) < LS_PAD_ABSENT;
        LS_SNAP();
        S.run++;
    } while (more);
}

/* One run: this console's pad up, the run's bundle in, then the game's own pad step reads the bundle's seats as its
   ports (seat 1 P1, seat 2 P2), so the records, their presses, histories and hold counts are the game's. */
static void step(void)
{
    unsigned char *t, *st;

    if (G.movie)
        movie_end();
    S.local = (ls_pad)os_step_pad(&G.leave, G.acc, G.now);
    G.acc = 0;
    ls_next();                      /* a lost call resets (LS_DROP_RESETS) */
    os_fill(S.q[S.run % LS_QN], S.seats, G.tab, G.stat);
    t = PER_TABLE;
    st = PER_STAT;
    PER_TABLE = G.tab;
    PER_STAT = G.stat;
    PAD_STEP();
    PER_TABLE = t;
    PER_STAT = st;
    LS_SNAP();
    S.run++;
}

/* A step at the vblank-in that commits a finished frame: main waits for it (every frame loop with the frame flag:
   the field, the title, most menus), so nothing reads the records meanwhile. The clone comes back here whenever its
   slot is empty in play. */
static void step_commit(void)
{
    step();
    if (os_spawn_due(MODE, P1_STATE > 0, P1_HP, CLONE_SLOT))
        SPAWN();
}

/* A step in the main context (a trap): every interrupt masked, as the vblank-in's own step. */
static void step_main(void)
{
    unsigned long sr = ls_mask_irq();

    step();
    ls_unmask_irq(sr);
}

/* While the attract movie's callback is set (CD-timed, no frame flag): at most one run a field, only once its bundle
   is in (never a wait); either seat's Start ends it on every console at that run. */
T2 static void movie_step(void)
{
    int i;

    G.movie = 1;
    ls_poll();
    if (G.offered != S.run + 1) {
        S.local = (ls_pad)os_step_pad(&G.leave, G.acc, G.now);
        G.acc = 0;
        ls_offer();
        G.offered = S.run + 1;
    }
    if (!ls_have())
        return;
    for (i = 0; i < S.seats; i++)
        if (os_movie_skip(ls_pad_of(i)))
            MOVIE_SKIP = 1;
    LS_SNAP();
    S.run++;
}

/* In place of the vblank-in handler (its registration literal): a session's frame step before the stock commit. */
void hook_vbi(void)
{
    if (S.seats && os_movie(VBL_CB))
        movie_step();
    else if (S.seats && FRAME_FLAG > 0)
        step_commit();
    VBI_STOCK();
}

/* In place of the vblank-out's call of the pad step: in a session the records come only from steps; this console's
   own pad is read here. */
void hook_pad(void)
{
    const unsigned char *st;
    unsigned long n;

    if (!S.seats) {
        PAD_STEP();
        return;
    }
    st = PER_STAT;
    n = st ? (unsigned long)st[1] + st[3] : 0;
    if (n > 12)
        n = 12;
    G.acc = (unsigned short)os_field(&G.leave, G.acc, G.now = os_local(PER_TABLE, n));
    ls_leave_watch((G.now & OS_LEAVE) == OS_LEAVE);
}

static os_u16 rd16(os_u32 a)
{
    return W(a);
}

static void wr16(os_u32 a, os_u16 v)
{
    W(a) = v;
}

extern void os_trap(void);

static void go_online_krnl(void)
{
    G.bad_krnl = (unsigned char)os_apply(os_krnl, OS_N_KRNL, rd16, wr16);
    TRAP_VECTOR = (unsigned long)os_trap;
}

static void go_online_low(void)
{
    G.bad_low = (unsigned char)os_apply(os_low, OS_N_LOW, rd16, wr16);
}

/* In place of the boot's srand(0x12345678) at 0x060042B6, right after TH2.LOW loads (the boot and every soft reset
   after a Game Over): its online patches again, and the session's seed on every console. */
void hook_srand(unsigned long seed)
{
    if (S.seats)
        go_online_low();
    SRAND(os_srand_seed(S.seats != 0, G.sseed, seed));
}

static os_u32 mem_rd(os_u32 a, int size)
{
    return size == 0 ? B(a) : size == 1 ? W(a) : L(a);
}

/* TRAPA #0x30 (online only) in place of a poll loop's load: one step after the next vblank, then the load. f: r0-r14,
   pr, mach, macl, then the trap's PC and SR. */
void os_trap_c(unsigned long *f)
{
    unsigned long pc = f[18] - 2, v;
    const struct os_patch *p;
    int i = os_trap_find(os_low, OS_N_LOW, pc);

    if (i >= 0) {
        p = &os_low[i];
    } else {
        i = os_trap_find(os_krnl, OS_N_KRNL, pc);
        if (i < 0)
            for (;;)
                ;
        p = &os_krnl[i];
    }
    if (p->kind == OS_K_ERR)
        ls_sysres();                /* a disc error screen: back to Aether */
    v = VBLANKS;
    while (VBLANKS == v)
        ;
    step_main();
    os_load(p->stock, (os_u32 *)f, mem_rd);
}

__asm__(".text\n"
        ".align 2\n"
        ".global _os_trap\n"
        "_os_trap:\n"
        "  sts.l macl,@-r15\n  sts.l mach,@-r15\n  sts.l pr,@-r15\n"
        "  mov.l r14,@-r15\n  mov.l r13,@-r15\n  mov.l r12,@-r15\n  mov.l r11,@-r15\n  mov.l r10,@-r15\n"
        "  mov.l r9,@-r15\n  mov.l r8,@-r15\n  mov.l r7,@-r15\n  mov.l r6,@-r15\n  mov.l r5,@-r15\n"
        "  mov.l r4,@-r15\n  mov.l r3,@-r15\n  mov.l r2,@-r15\n  mov.l r1,@-r15\n  mov.l r0,@-r15\n"
        "  mov.l 1f,r0\n"
        "  jsr @r0\n"
        "  mov r15,r4\n"
        "  mov.l @r15+,r0\n  mov.l @r15+,r1\n  mov.l @r15+,r2\n  mov.l @r15+,r3\n  mov.l @r15+,r4\n"
        "  mov.l @r15+,r5\n  mov.l @r15+,r6\n  mov.l @r15+,r7\n  mov.l @r15+,r8\n  mov.l @r15+,r9\n"
        "  mov.l @r15+,r10\n  mov.l @r15+,r11\n  mov.l @r15+,r12\n  mov.l @r15+,r13\n  mov.l @r15+,r14\n"
        "  lds.l @r15+,pr\n  lds.l @r15+,mach\n  lds.l @r15+,macl\n"
        "  rte\n"
        "  nop\n"
        "  .align 2\n"
        "1: .long _os_trap_c\n");

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE, hook_boot moves it
   into the IP's security code (dead once hook_boot runs). TH2.LOW's BUP pool words reach os_bup through bup_fake. */
#define BIOS_BUP_INIT (*(void (**)(long, long, unsigned short *))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x06002100     /* hook.ld: below the bss */
#define LS_SAVE_MAX  0x2B8
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"
#define SAVE_STAGE ((struct ls_save *)0x002FF000)

/* One BUP call in a session: the shared slot 0 through lssave.h; the other slots and the config never found; a
   config write goes to the host's own backup RAM only. */
T2 long os_bup(long a, long b, long c, long d, long op)
{
    switch (os_bup_route(LS_SAVE_ON(), (os_u32)op, (const os_u8 *)b, LS_SAVE->own)) {
    case OS_BUP_REAL:
        return LS_SAVE_REAL(op, a, b, c, d);
    case OS_BUP_SHARED:
        return ls_bup(a, b, c, d, op);
    case OS_BUP_NONE:
        return op == OS_B_DIR ? 0 : LS_BUP_NOT_FOUND;
    case OS_BUP_HOSTWRITE:
        (void)LS_SAVE_REAL(op, a, b, c, d);
        return 0;
    default:
        return 0;
    }
}

extern const unsigned long bup_fake[11];

/* The BIOS's table, entries 0-10: Stat, Write, Read, Delete, Dir and SetDate to os_bup (their index a fifth argument),
   the rest answer 0. */
__asm__(".text\n"
        "_bup_e0: rts\n mov #0,r0\n"
        "_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n_bup_e5: bra 1f\n mov #5,r0\n"
        "_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: bra 1f\n mov #7,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _os_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e0,_bup_e0,_bup_e0,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e0,_bup_e0,_bup_e10\n");

unsigned long hook_bup_tbl;         /* the game's table pointer (mkoasis.py points TH2.LOW's 0x06000354 words here) */

/* In place of BUP_Init (TH2.LOW's 0x06000358 words): in a session the game sees one internal device, whose calls
   reach bup_fake; the BIOS's own table still serves the host's writes. */
static void hook_bup_init(long lib, long work, unsigned short *cfg)
{
    BIOS_BUP_INIT(lib, work, cfg);
    hook_bup_tbl = BIOS_BUP_TBL;
    if (LS_SAVE_ON()) {
        hook_bup_tbl = (unsigned long)bup_fake;
        cfg[0] = cfg[1] = 1;
        cfg[2] = cfg[3] = cfg[4] = cfg[5] = 0;
    }
}
void (*const hook_bup_init_ptr)(long, long, unsigned short *) = hook_bup_init;

extern unsigned long bss_start[], bss_end[], text2[], text2_end[];      /* hook.ld */

/* In place of the IP's jmp to 0TH2.BIN: zero the hook's state; in a session take START's seed, the host's save (or
   an empty one: no console reads its own), zero the RAM the switchboard and the XBAND boot left (as a cold boot), arm
   the line, patch 0TH2.BIN's poll loops and enter the game. */
void hook_boot(void)
{
    unsigned long *p, sp, lo, hi, i;

    for (p = text2; p < text2_end; p++) {
        *p = TEXT2_SRC[p - text2];
        TEXT2_SRC[p - text2] = 0;
    }
    for (p = bss_start; p < bss_end; p++)
        *p = 0;
    if (ls_take_seed(MAILBOX[1]))
        G.sseed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    LS_SAVE->magic = 0;
    if (S.seats) {
        if (SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX) {
            ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE,
                         sizeof *LS_SAVE);
        } else {
            LS_SAVE->len = 0;
            LS_SAVE->own = 0;
            LS_SAVE->magic = LS_SAVE_MAGIC;
        }
        SAVE_STAGE->magic = 0;
        __asm__ volatile("mov r15,%0" : "=r"(sp));
        for (i = 0; os_zero_range(i, sp, &lo, &hi); i++)
            for (p = (unsigned long *)lo; p < (unsigned long *)hi; p++)
                *p = 0;
        ls_arm();
    }
    if (S.seats)
        go_online_krnl();
    KRNL_ENTRY();
}
