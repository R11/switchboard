/* Batsugun (Japan) T-20605G V1.001: two-player co-op online from the shell's one pad decode (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#include "bats_logic.h"

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))

#define GAME_ENTRY 0x06004000
#define GAME_END   0x060AC168                       /* 00BT.BIN's last byte + 1 */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define PAD_READ   0x060234C8                       /* both players' record reads and masks (private convention) */
#define REC_READ   0x0602355C                       /* one record -> the game's 13-bit pad (private convention) */
#define ARCADE     0x06073820                       /* the recompiled arcade program */
#define SGL_PER    0x06004AE4                       /* SGL's Smpc_Peripheral */
#define P1_OFF     0x06020BF0                       /* P1's record offset, -1 for none (0x0602329C) */
#define RESET_LIT  0x06023270                       /* 0x0602322C's call of the A+B+C+Start reset check 0x06023488 */
#define RESET_CHK  0x06023488
#define SPIN_STORE 0x06021B98                       /* the vblank wait's store of its spin count: mov.l r4,@r3 */
#define SPIN       0x06020BD4
#define WAITS      0x06020BC4                       /* vblank waits so far: +1 per wait, read for blinking */
#define SL_RANDOM  0x060FFF3C
#define ARC_FRAME  0x060B0E72                       /* the arcade program's frame counter */
#define ARC_SCENE  0x060B13AE
#define ARC_RAM    0x060B0000

#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"

/* bss in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long seed;
    unsigned short bupcfg[6];       /* this console's devices from BUP_Init, in a session */
} G;

/* hook_rec's state, read by symbol from asm: [0] on, [1] the next player; the run's pads in the game's layout. */
unsigned char hook_rec_flags[2];
unsigned short hook_rec_pad[PLAYERS];

static unsigned long ls_hash(void)
{
    const volatile unsigned long *p = (const volatile unsigned long *)ARC_RAM;
    unsigned long sum = 0;
    int i;

    for (i = 0; i < 0x400; i++)
        sum += p[i];
    return ls_fold(bats_check(W(ARC_FRAME), W(ARC_SCENE), sum));
}

void priv_call(unsigned long fn);
extern const char hook_nop[];

/* This console's pad: the record the stock assignment made P1's. */
static unsigned short local_pad(void)
{
    long off = (long)L(P1_OFF);
    const volatile unsigned char *r;

    if (off < 0)
        return 0;
    r = (const volatile unsigned char *)L(SGL_PER) + off;
    return bats_wire_of_record(r[0], r[2], r[3]);
}

static void patch(int stock)
{
    L(RESET_LIT) = stock ? RESET_CHK : (unsigned long)hook_nop;
    W(SPIN_STORE) = stock ? 0x2342 : 0x0009;
}

static void disarm(void)
{
    S.armed = 0;
    S.seats = 0;
    patch(1);
}

/* Through the asm entry, from 0x0602322C's call of 0x060234C8 once per frame of every frame routine. */
void hook_pad(void)
{
    int i;

    if (!S.armed) {
        priv_call(PAD_READ);
        return;
    }
    S.local = local_pad();
    ls_leave_watch((S.local & LS_LEAVE) == LS_LEAVE);
    ls_next();
    if (!S.seats) {
        disarm();
        priv_call(PAD_READ);
        return;
    }
    for (i = 0; i < PLAYERS; i++)
        hook_rec_pad[i] = bats_game_pad(bats_seat_pad(ls_pad_of(i)));
    hook_rec_flags[1] = 0;
    hook_rec_flags[0] = 1;
    priv_call(PAD_READ);
    hook_rec_flags[0] = 0;
    L(SPIN)++;
    LS_SNAP();
    S.run++;
}

/* Through the asm entry, before the shell's main loop enters the arcade program: a session's lockstep starts at the
   first entry, before which each console plays its own boot, logos and warnings. */
void hook_arcade(void)
{
    if (S.seats && !S.armed) {
        patch(0);
        L(SL_RANDOM) = G.seed;
        L(SPIN) = 0;                        /* both counted from each console's own boot until now */
        L(WAITS) = 0;
        ls_arm();
    }
}

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE, hook_boot moves it
   into the IP's security code (mkbats.py SAVE_ADDR), and the game's BUP calls reach ls_bup through bup_fake. */
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x06002500
#define LS_SAVE_MAX  0x2D0
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"
#define SAVE_STAGE ((struct ls_save *)0x002FC000)

extern const unsigned long bup_fake[11];

/* The BIOS's table (*0x06000354), entries 0-10, each passing its index to ls_bup as a fifth argument. */
__asm__(".text\n"
        "_bup_e0: bra 1f\n mov #0,r0\n_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n"
        "_bup_e5: bra 1f\n mov #5,r0\n_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: bra 1f\n mov #7,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _ls_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e0,_bup_e0,_bup_e0,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e0,_bup_e0,_bup_e10\n");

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

/* In place of the IP's jmp to 00BT.BIN: take START's seed, move the shared save out of low RAM, zero the RAM the
   switchboard and the boot left (as a cold boot finds it), enter the game. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    LS_SAVE->magic = 0;
    if (S.seats && SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX)
        ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE,
                     8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
    zero((unsigned long *)GAME_END, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    LS_JMP(GAME_ENTRY);
}

/* The shell's private convention: the caller pushes its PR before jsr, the callee returns with rts; lds.l @r15+,pr.
   The recompiled code keeps r7 (= 0) and its registers across calls, so the entries keep r7, MACH and MACL. */
__asm__(
    ".text\n"
    ".align 2\n"
    ".global _hook_pad_entry\n"
    "_hook_pad_entry:\n"
    "    sts.l   pr,@-r15\n"
    "    mov.l   r7,@-r15\n"
    "    sts.l   mach,@-r15\n"
    "    sts.l   macl,@-r15\n"
    "    mov.l   1f,r0\n"
    "    jsr     @r0\n"
    "    nop\n"
    "    lds.l   @r15+,macl\n"
    "    lds.l   @r15+,mach\n"
    "    mov.l   @r15+,r7\n"
    "    lds.l   @r15+,pr\n"
    "    rts\n"
    "    lds.l   @r15+,pr\n"
    "    .align 2\n"
    "1:  .long   _hook_pad\n"
    ".global _hook_arcade_entry\n"
    "_hook_arcade_entry:\n"
    "    sts.l   pr,@-r15\n"
    "    mov.l   r7,@-r15\n"
    "    sts.l   mach,@-r15\n"
    "    sts.l   macl,@-r15\n"
    "    mov.l   2f,r0\n"
    "    jsr     @r0\n"
    "    nop\n"
    "    lds.l   @r15+,macl\n"
    "    lds.l   @r15+,mach\n"
    "    mov.l   @r15+,r7\n"
    "    lds.l   @r15+,pr\n"
    "    mov.l   3f,r0\n"
    "    jmp     @r0\n"
    "    nop\n"
    "    .align 2\n"
    "2:  .long   _hook_arcade\n"
    "3:  .long   0x06073820\n"
    /* C-callable: the private-convention function at r4 (it pops the PR pushed here) */
    ".global _priv_call\n"
    "_priv_call:\n"
    "    sts.l   pr,@-r15\n"
    "    jsr     @r4\n"
    "    nop\n"
    "    rts\n"
    "    nop\n"
    /* 0x06023488's place in a session: no reset check */
    ".global _hook_nop\n"
    "_hook_nop:\n"
    "    rts\n"
    "    lds.l   @r15+,pr\n"
    /* 0x0602355C's place: in a session's read, the run's pads in turn (P1 then P2); otherwise the stock read */
    ".align 2\n"
    ".global _hook_rec\n"
    "_hook_rec:\n"
    "    mov.l   4f,r2\n"
    "    mov.b   @r2,r0\n"
    "    tst     r0,r0\n"
    "    bt      9f\n"
    "    mov.b   @(1,r2),r0\n"
    "    mov     r0,r3\n"
    "    add     #1,r0\n"
    "    mov.b   r0,@(1,r2)\n"
    "    extu.b  r3,r3\n"
    "    add     r3,r3\n"
    "    mov.l   5f,r2\n"
    "    add     r3,r2\n"
    "    mov.w   @r2,r0\n"
    "    extu.w  r0,r0\n"
    "    rts\n"
    "    lds.l   @r15+,pr\n"
    "9:  mov.l   6f,r0\n"
    "    jmp     @r0\n"
    "    nop\n"
    "    .align 2\n"
    "4:  .long   _hook_rec_flags\n"
    "5:  .long   _hook_rec_pad\n"
    "6:  .long   0x0602355C\n");
