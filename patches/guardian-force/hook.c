/* Guardian Force (Japan) T-9905G V1.002: two-player co-op online from the kernel's frame function (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#include "gf_logic.h"

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))

#define GAME_ENTRY 0x06005000                       /* 0.BIN: SGL, GFS and the scene loader */
#define GAME_END   0x06012FA0
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define SYNCH      ((void (*)(void))0x060108E6)     /* SGL's slSynch */
#define PAD_READ   ((void (*)(void))0x0601E0A8)     /* the vblank's pad read: records to the pad words */
#define BOOKKEEP   ((void (*)(void))0x0602F1C4)     /* the vblank's credits and coin pulses */
#define RESET_CHK  ((long (*)(void))0x0601E884)     /* the vblank's A+B+C+Start check */
#define SBL_PER    0x0600E6F0                       /* SBL's pointer to its records */
#define SBL_RECS   0x0600E92C                       /* ... as its init sets it */
#define PAD_CUR    0x0605426C                       /* per player, active low: the last field's pad */
#define PAD_DOWN   0x06051698                       /* ... ANDed over the fields since the latch */
#define PAD_UP     0x06055484                       /* ... ORed */
#define RNG        0x06051390                       /* the subtractive generator: 55 longs, the index after */
#define RNG_IDX    0x06051470
#define FRAMES     0x060517C0                       /* the overlays' frame count */
#define PLAYERS_W  0x0600400C                       /* both players' state, 0x30 bytes each */
#define SGL_IDLE   0x060FFFCC                       /* SGL: slSynch's idle callback (gbr+972) */

#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
#define LS_READ2                    /* says LS_CAP_READ2: hook_idle reads the FIFO through slSynch's wait */
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"

/* bss in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long idle;
    unsigned short bupcfg[6];       /* this console's devices from BUP_Init, in a session */
    struct gf_per rec[GF_RECS];     /* a session's records */
} G;

/* The kernel's three reads of SBL's record pointer go through this (mkgf.py PER_LITS): SBL's own outside a session. */
unsigned long hook_per;

static unsigned long ls_hash(void)
{
    unsigned long sum = 0;
    int i;

    for (i = 0; i < 55; i++)
        sum += L(RNG + 4 * i);
    for (i = 0; i < 0x18; i++)
        sum += L(PLAYERS_W + 4 * i);
    return ls_fold(gf_check(W(RNG_IDX), L(FRAMES), sum));
}

/* This console's pad: its first connected pad record. */
static gf_u16 local_pad(void)
{
    const volatile struct gf_per *r = (const volatile struct gf_per *)L(SBL_PER);
    int i;

    for (i = 0; i < GF_RECS; i++)
        if (gf_is_pad(r[i].id))
            return gf_wire_of_record(r[i].id, r[i].data);
    return 0;
}

static void disarm(void)
{
    L(SGL_IDLE) = G.idle;
    hook_per = L(SBL_PER);
    S.armed = 0;
    S.seats = 0;
}

/* SGL's idle callback in a session: the FIFO is read through slSynch's wait. */
void hook_idle(void)
{
    ((void (*)(void))G.idle)();
    ls_rx();
}

static void arm(void)
{
    gf_recs_init(G.rec);
    hook_per = (unsigned long)G.rec;
    G.idle = L(SGL_IDLE);
    L(SGL_IDLE) = (unsigned long)hook_idle;
    ls_arm();
    S.r2 = 1;
}

/* In place of the frame function's slSynch (0x06016950, once per frame of every scene), before its latch of the pad
   words: lockstep starts at the first frame. */
void hook_step(void)
{
    gf_u16 g;
    int i;

    SYNCH();
    if (S.seats && !S.armed)
        arm();
    if (!S.armed)
        return;
    BOOKKEEP();
    S.local = local_pad();
    ls_next();
    if (!S.seats) {
        disarm();
        return;
    }
    for (i = 0; i < PLAYERS; i++) {
        g = gf_game_pad(gf_seat_pad(ls_pad_of(i)));
        G.rec[i].data = g;
        W(PAD_CUR + 2 * i) = g;
        W(PAD_DOWN + 2 * i) = g;
        W(PAD_UP + 2 * i) = g;
    }
    LS_SNAP();
    S.run++;
}

/* The vblank handler's three calls (0x06016834): in a session the pads and the bookkeeping come at the step, and the
   soft reset is off. */
void hook_vbl_pad(void)
{
    if (!S.armed)
        PAD_READ();
}

void hook_vbl_book(void)
{
    if (!S.armed)
        BOOKKEEP();
}

long hook_vbl_reset(void)
{
    return S.armed ? 0 : RESET_CHK();
}

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE, hook_boot moves it
   into the IP's security code (mkgf.py SAVE_ADDR), and the kernel's BUP calls reach ls_bup through bup_fake. */
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x060025FC
#define LS_SAVE_MAX  0x1D8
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
   devices to G.bupcfg only; the kernel's config says one internal device, so its scan finds device 0. */
static void hook_bup_init(long lib, long work, long cfg)
{
    volatile unsigned short *c = (volatile unsigned short *)cfg;
    int i;

    BIOS_BUP_INIT(lib, work, LS_SAVE_ON() ? (long)G.bupcfg : cfg);
    if (LS_SAVE_ON())
        for (i = 0; i < 6; i++)
            c[i] = i < 2;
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

/* In place of the IP's jsr to 0.BIN: take START's seed and the staged save, zero what the switchboard and the loader
   left above 0.BIN and in low RAM (the kernel's heaps are never cleared), enter 0.BIN. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    ls_take_seed(MAILBOX[1]);               /* the game seeds its generator with 0 at each scene */
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    hook_per = SBL_RECS;
    LS_SAVE->magic = 0;
    if (S.seats && SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX)
        ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE,
                     8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
    SAVE_STAGE->magic = 0;                  /* a warm reset or a launch with no save must not find it again */
    zero((unsigned long *)GAME_END, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    LS_JMP(GAME_ENTRY);
}
