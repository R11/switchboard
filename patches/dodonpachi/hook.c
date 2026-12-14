/* DoDonPachi (Japan) T-14419G V1.002: two-player co-op online in the horizontal game 01AAAAAA.BIN (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#include "ddp_logic.h"

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))

#define LOADER     0x06004000                       /* 00AAAAAA.BIN: the Atlus movie, then 01AAAAAA.BIN */
#define GAME_MAIN  0x0601F260                       /* 01AAAAAA.BIN's main, from its crt0 */
#define GAME_BSS_END 0x060C3D8C                     /* main clears 01AAAAAA.BIN's bss to here */
#define FRAME_FN   ((void (*)(void))0x0601F9B0)     /* the main loop's first call: the state machine */
#define POLL_FN    ((void (*)(void))0x06023F74)     /* the per-frame poll of the background read */
#define READ_BUSY  0x060BB400                       /* u16: a background read is in flight */
#define SGL_PER    0x06005954                       /* SGL's peripheral records (*0x06005718) */
#define P2_INDEX   0x060BFD30                       /* P2's record: the first connected one after record 0 */
#define RNG        0x06016370                       /* the table RNG's index (0x0604D054 and its kin) */
#define FRAMES     0x06015272                       /* u16: +1 per main loop pass */
#define WORK       0x060C0040                       /* both players' work, 0xB0 bytes each */
#define RESET_BR   0x060231A0                       /* bf to the A+B+C+Start reset; nop in a session */
#define EXE_SW     0x06022B1C                       /* mov #1,r10: leaving OPTION re-runs the other mode's exe */
#define SGL_IDLE   0x060FFFCC                       /* SGL: slSynch's idle callback (gbr+972) */
#define SL_RANDOM  0x060FFF3C
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
#define LS_READ2                    /* says LS_CAP_READ2: hook_idle reads the FIFO through each field */
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"

/* bss in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long seed, idle;
    ddp_u16 held[PLAYERS];
    struct ddp_per rec[PLAYERS];    /* a session's records: P1 is record 0, P2 record 1 */
    unsigned short bupcfg[6];       /* this console's devices from BUP_Init, in a session */
} G;

/* Every game read of SGL's records goes through this (mkddp.py PER_LITS): SGL's own outside a session. */
unsigned long hook_per;

static unsigned long ls_hash(void)
{
    const volatile unsigned long *p = (const volatile unsigned long *)WORK;
    unsigned long sum = 0;
    int i;

    for (i = 0; i < 0x2C * PLAYERS; i++)
        sum += p[i];
    return ls_fold(ddp_check(B(RNG), W(FRAMES), sum));
}

/* This console's pad: port 1's first record, else port 2's. */
static ddp_u16 local_pad(void)
{
    const volatile struct ddp_per *r = (const volatile struct ddp_per *)SGL_PER;
    ddp_u16 v = ddp_wire_of_record(r[0].id, r[0].data);

    return v ? v : ddp_wire_of_record(r[15].id, r[15].data);
}

static void patch(int on)
{
    W(RESET_BR) = on ? 0x0009 : 0x8B01;
    W(EXE_SW) = on ? 0xEA00 : 0xEA01;
}

static void disarm(void)
{
    L(SGL_IDLE) = G.idle;
    patch(0);
    hook_per = SGL_PER;
    S.armed = 0;
    S.seats = 0;
}

/* SGL's idle callback in a session (slSynch's wait for the vblank): the FIFO is read through the frame. */
void hook_idle(void)
{
    ((void (*)(void))G.idle)();
    ls_rx();
}

static void arm(void)
{
    int i;

    for (i = 0; i < PLAYERS; i++) {
        G.held[i] = ddp_fill(&G.rec[i], 0, 0);
        G.rec[i].ext = 0;
    }
    hook_per = (unsigned long)G.rec;
    B(P2_INDEX) = 1;                        /* each console's own until now; 1 from the session's records */
    B(RNG) = (unsigned char)G.seed;
    L(SL_RANDOM) = G.seed;
    G.idle = L(SGL_IDLE);
    L(SGL_IDLE) = (unsigned long)hook_idle;
    patch(1);
    ls_arm();
    S.r2 = 1;
}

/* In place of the main loop's call of the state machine, once per pass: lockstep starts at the first pass. */
void hook_step(void)
{
    int i;

    if (S.seats && !S.armed)
        arm();
    if (S.armed) {
        S.local = local_pad();
        ls_leave_watch((S.local & LS_LEAVE) == LS_LEAVE);
        ls_next();
        if (!S.seats) {
            disarm();
        } else {
            for (i = 0; i < PLAYERS; i++)
                G.held[i] = ddp_fill(&G.rec[i], ddp_seat_pad(ls_pad_of(i)), G.held[i]);
            LS_SNAP();
            S.run++;
        }
    }
    FRAME_FN();
}

/* In place of the frame's poll of the background read: in a session it finishes in the frame it is first polled. */
void hook_poll(void)
{
    POLL_FN();
    while (S.armed && W(READ_BUSY)) {
        ls_rx();
        POLL_FN();
    }
}

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE, hook_boot moves it
   into the IP's security code (mkddp.py SAVE_ADDR), and the game's BUP calls reach ls_bup through bup_fake. */
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x06002300
#define LS_SAVE_MAX  0x1C0
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"
#define SAVE_STAGE ((struct ls_save *)0x002FC000)

extern const unsigned long bup_fake[11];

/* The BIOS's table (*0x06000354), entries 0-10, each passing its index to ls_bup as a fifth argument. */
__asm__(".text\n"
        "_bup_e0: bra 1f\n mov #0,r0\n_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n"
        "_bup_e5: bra 1f\n mov #5,r0\n_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: bra 1f\n mov #7,r0\n"
        "_bup_e8: bra 1f\n mov #8,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _ls_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e0,_bup_e0,_bup_e0,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e8,_bup_e0,_bup_e10\n");

unsigned long hook_bup_tbl;

/* The BIOS's own BUP_Init runs in a session too (its table serves the host's write-back), reporting this console's
   devices to G.bupcfg only: the game's wrappers then reach bup_fake. */
static void hook_bup_init(long lib, long work, long cfg)
{
    BIOS_BUP_INIT(lib, work, LS_SAVE_ON() ? (long)G.bupcfg : cfg);
    hook_bup_tbl = LS_SAVE_ON() ? (unsigned long)bup_fake : BIOS_BUP_TBL;
}

const unsigned long hook_bup_init_ptr = (unsigned long)hook_bup_init;

extern unsigned long bss_start[], bss_end[];

static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* In place of the IP's jsr to 00AAAAAA.BIN: take START's seed, move the shared save out of low RAM, enter the loader. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    hook_per = SGL_PER;
    LS_SAVE->magic = 0;
    if (S.seats && SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX)
        ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE,
                     8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
    LS_JMP(LOADER);
}

/* In place of 01AAAAAA.BIN's crt0 jump to main: in a session the RAM the loader's movie left is zeroed alike on every
   console, as the game clears none of it. */
void hook_main(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    hook_per = SGL_PER;
    if (S.seats) {
        zero((unsigned long *)GAME_BSS_END, (unsigned long *)0x060FFC00, sp);
        zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    }
    LS_JMP(GAME_MAIN);
}
