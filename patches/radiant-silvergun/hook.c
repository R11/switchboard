/* Radiant Silvergun (Japan) T-32902G V1.002: two-player co-op online from the game's own pad read (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))

#define BIOS_ENTRY 0x06003000                       /* 0BIOS.BIN */
#define FLD_TEMP   0x060E0000                       /* RSIP.BIN's first-read address: 0BIOS lands here first */
#define FLD_SIZE   0x13200                          /* 0BIOS.BIN's 78,324 bytes, to its bss */
#define MAILBOX    ((volatile unsigned long *)0x06002FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define PAD_READ   0x06009EA8                       /* the game's only pad read, once per loop pass */
#define PAD_LIT    0x06009F38                       /* its pointer to SGL's Smpc_Peripheral */
#define SGL_PER    0x06003C40
#define POLL_LIT   0x0600A850                       /* GFS_NwGetStat in the background read's poll 0x0600A7DC */
#define NW_EXEC    ((int (*)(void *))0x0600EDAC)
#define NW_STAT    ((void (*)(void *, int *, int *))0x0600ED00)
#define DELTA      0x0601D559                       /* fields since the last pass, set before the pad read */
#define FRAMES     0x0601D534                       /* +1 every pass */
#define SL_RANDOM  0x060FFF3C
#define GAME_RNG   0x06076700
#define GAME_RET   0x06043086                       /* GAME.BIN's main loop, after its pad read call */
#define GAME_LIT   0x06043144
#define SL_ATAN    0x0606A2F0                       /* GAME.BIN's slAtan: the SH-2 divider, which atan(0, 0) divides by zero */
#define LOGIC_LIT  0x06043148                       /* GAME.BIN's main loop: its task runner 0x0600B8FC */
#define LOGIC      0x0600B8FC
#define OPEN_RET   0x060431A6                       /* OPENING.BIN's (the attract movie) pad read call returns here */
#define OPEN_LIT   0x06043278                       /* its skip test 0x0600A054, called after the movie's task */
#define OPEN_END   0x06093A50                       /* nonzero: its loop ends after this pass */
#define END_RET    0x06043092                       /* the same three for ENDING.BIN */
#define END_LIT    0x060431AC
#define END_END    0x0604A2D0
#define SKIP_TEST  0x0600A054
#define BUP_INIT_LIT 0x0600AD9C                     /* *0x06000358 (BUP_Init) in 0x0600AD58, for BACK_CHK and the save */
#define BUP_DATE_LIT 0x0600AE2C                     /* *0x06000354 for SetDate; mkrsg.py points BACK_CHK's three */
#define BUP_SAVE_LIT 0x0600B4C4                     /* *0x06000354 for the save's Stat, Write and Verify */
#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
#define LS_SENDS_SYNC               /* a console whose movie ended holds it with LS_PAD_SYNC until every seat's has */
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"

struct per {                        /* SGL PerDigital, 0x18 bytes */
    unsigned char id, ext;
    unsigned short data, push, pull;
    unsigned long pad[4];
};

/* bss in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long seed;
    struct per *tabp;               /* the pad read's records in a session: port 1 is [0], port 2 is [15] */
    struct per tab[16];
    unsigned short bupcfg[6];       /* this console's devices from BUP_Init, in a session */
    unsigned long end_at, end;      /* the movie's end flag; the value its own end left there (held) */
    unsigned char ended, all;       /* our movie is over (held); this run's bundle has every seat's over */
} G;

static unsigned long ls_hash(void)
{
    return ls_fold(L(SL_RANDOM) ^ L(GAME_RNG) ^ L(FRAMES));
}

void stock_pad(void);
long stock_atan(long y, long x);

#define T2 __attribute__((section(".text2"), noinline))     /* hook_boot copies it before the game runs */

/* The divider's result for 0/0 follows CPU timing (a hit spark's direction), so every console takes 0. */
long T2 hook_atan(long y, long x)
{
    return y || x ? stock_atan(y, x) : 0;
}

/* Port 1 as SGL read it, active high (R L D U St A C B | R X Y Z L 0 0 0); 0 if not a digital pad. */
static unsigned short digital(void)
{
    const volatile struct per *p = *(struct per *const volatile *)SGL_PER;

    return p->id == 0x02 ? (unsigned short)~p->data & 0xFFF8 : 0;
}

static void arm(void)
{
    int i;

    for (i = 0; i < 16; i++) {
        G.tab[i].id = i == 0 || i == 15 ? 0x02 : 0xFF;
        G.tab[i].data = 0xFFFF;
    }
    G.tabp = G.tab;
    L(PAD_LIT) = (unsigned long)&G.tabp;
    L(SL_RANDOM) = G.seed;
    L(GAME_RNG) = G.seed >> 16;
    L(FRAMES) = 0;
    ls_arm();
}

void hook_logic(void);

static void disarm(void)
{
    L(PAD_LIT) = SGL_PER;
    if (L(LOGIC_LIT) == (unsigned long)hook_logic)
        L(LOGIC_LIT) = LOGIC;
    S.armed = 0;
    S.seats = 0;
}

/* In place of a movie's skip test, after its task: a skip (any seat's Start, from the bundle) ends it on every
   console at once; a movie that ends by itself is held, LS_PAD_SYNC up, until the run whose bundle says every seat's
   has, so every console leaves it at one run with the same passes run. */
int T2 hook_skip(void)
{
    if (((int (*)(void))SKIP_TEST)())
        return 1;
    if (L(G.end_at) && !G.ended) {
        G.end = L(G.end_at);
        G.ended = 1;
    }
    L(G.end_at) = G.ended && G.all ? G.end : 0;
    return 0;
}

/* In place of the pad read (its first 12 bytes jump here): a session's step, then the stock read of the bundle. */
void hook_pad(void)
{
    unsigned long ret = (unsigned long)__builtin_return_address(0), lit = 0;
    unsigned short b;
    int i, all;

    if (S.seats && !S.armed && ret == GAME_RET && L(GAME_LIT) == PAD_READ)
        arm();
    if (!S.armed) {
        stock_pad();
        return;
    }
    S.local = digital();
    ls_leave_watch((S.local & LS_LEAVE) == LS_LEAVE);
    if (ret == OPEN_RET || ret == END_RET) {
        lit = ret == OPEN_RET ? OPEN_LIT : END_LIT;
        if (L(lit) == SKIP_TEST) {          /* the movie's first pass */
            L(lit) = (unsigned long)hook_skip;
            G.end_at = ret == OPEN_RET ? OPEN_END : END_END;
            G.ended = 0;
        }
        if (G.ended)
            S.local = LS_PAD_SYNC;
    }
    ls_next();
    if (!S.seats) {
        disarm();
        stock_pad();
        return;
    }
    for (all = 1, i = 0; i < PLAYERS; i++) {
        b = ls_pad_of(i);
        all &= b >= LS_PAD_ABSENT;
        G.tab[i ? 15 : 0].data = (unsigned short)~(b == LS_PAD_SYNC || b == LS_PAD_ABSENT ? 0 : b);
    }
    G.all = all;
    B(DELTA) = 1;
    if (L(GAME_LIT) == PAD_READ && W(SL_ATAN) == 0x4411) {      /* GAME.BIN is in, unpatched */
        L(SL_ATAN + 4) = 0x00090009;
        L(SL_ATAN + 8) = (unsigned long)hook_atan;
        W(SL_ATAN + 2) = 0x402B;
        W(SL_ATAN) = 0xD001;
    }
    if (L(GAME_LIT) == PAD_READ && L(LOGIC_LIT) == LOGIC)
        L(LOGIC_LIT) = (unsigned long)hook_logic;
    stock_pad();
    if (!lit) {                             /* a movie's passes hold its decoder's state, which the drive paces */
        LS_SNAP();
    }
    S.run++;
}

/* In place of the background read's first GFS_NwGetStat in its poll: in a session the read finishes here, so the first
   poll says done on every console. Finishing it at the start instead hangs Stage 2's entry. */
void T2 hook_pollstat(void *h, int *mode, int *got)
{
    for (;;) {
        NW_STAT(h, mode, got);
        if (!S.seats || *mode == 0)
            return;
        NW_EXEC(h);
    }
}

/* The session's save: the header in bss, the data staged at SAVE_STAGE (mkonline.py --save) until BACK_CHK's boot
   Read; the game then keeps its image at 0x06041940. */
typedef long (*bup4)(long, long, long, long);
static unsigned long save_head[11];
#define LS_SAVE_AT   ((unsigned long)save_head)
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "rsg_save.h"
#define SAVE_STAGE ((struct ls_save *)0x002FC000)

extern const unsigned long bup_fake[11];

/* The BIOS's table (*0x06000354), entries 0-10, each passing its index to hook_bup as a fifth argument. */
__asm__(".text\n"
        "_bup_e0: bra 1f\n mov #0,r0\n_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n"
        "_bup_e5: bra 1f\n mov #5,r0\n_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: bra 1f\n mov #7,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _hook_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e0,_bup_e0,_bup_e0,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e0,_bup_e0,_bup_e10\n");

unsigned long hook_bup_tbl;             /* read through BUP_DATE_LIT, BUP_SAVE_LIT and BACK_CHK's literals (mkrsg.py) */

/* The BIOS's own BUP_Init runs in a session too (its table serves the host's write-back), reporting this console's
   devices to G.bupcfg only: the game's calls then reach bup_fake. */
static void T2 hook_bup_init(long lib, long work, long cfg)
{
    BIOS_BUP_INIT(lib, work, LS_SAVE_ON() ? (long)G.bupcfg : cfg);
    hook_bup_tbl = LS_SAVE_ON() ? (unsigned long)bup_fake : BIOS_BUP_TBL;
}

const unsigned long hook_bup_init_ptr = (unsigned long)hook_bup_init;

extern unsigned long bss_start[], bss_end[], hook_end[], text2[], text2_end[], text2_load[];

static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* From the entry stub, once the body is in its home: take START's seed and the staged save's header, move 0BIOS to its
   own address, route its BUP calls through the hook, divert the pad read and the background read in a session, zero
   the RAM a cold boot leaves zero (0BIOS clears only its bss and SGL's work) but the staged data, enter 0BIOS. */
void __attribute__((section(".text.hook_boot"))) hook_boot(void)
{
    unsigned long sp, *s, *d, keep;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    keep = rsg_take(SAVE_STAGE, S.seats);
    for (s = (unsigned long *)((unsigned long)text2_load | 0x20000000), d = text2; d < text2_end;)
        *d++ = *s++;
    for (s = (unsigned long *)(FLD_TEMP | 0x20000000), d = (unsigned long *)BIOS_ENTRY; d < (unsigned long *)(BIOS_ENTRY + FLD_SIZE);)
        *d++ = *s++;
    L(BUP_INIT_LIT) = (unsigned long)&hook_bup_init_ptr;
    L(BUP_DATE_LIT) = L(BUP_SAVE_LIT) = (unsigned long)&hook_bup_tbl;
    if (S.seats) {
        L(PAD_READ) = 0xD001402B;           /* mov.l @(4,pc),r0; jmp @r0; nop; nop; .long hook_pad */
        L(PAD_READ + 4) = 0x00090009;
        L(PAD_READ + 8) = (unsigned long)hook_pad;
        L(POLL_LIT) = (unsigned long)hook_pollstat;
    }
    zero(hook_end, (unsigned long *)0x060FFC00, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)SAVE_STAGE, sp);
    zero((unsigned long *)((unsigned long)SAVE_STAGE + keep), (unsigned long *)0x00300000, sp);
    LS_JMP(BIOS_ENTRY);
}

/* GAME.BIN's task runner, masked on a stack zeroed from 0x060FF000 (below the deepest seen): object spawns read unset
   locals, which interrupts and our waits leave different on every console. */
__asm__(
    ".text\n"
    ".align 2\n"
    "_scrub:\n"
    "    mov.l   2f,r1\n"
    "    mov     #0,r0\n"
    "1:  cmp/hs  r15,r1\n"
    "    bt      3f\n"
    "    mov.l   r0,@r1\n"
    "    bra     1b\n"
    "    add     #4,r1\n"
    "3:  rts\n"
    "    nop\n"
    "    .align 2\n"
    "2:  .long   0x060FF000\n"
    "_hook_logic:\n"
    "    sts.l   pr,@-r15\n"
    "    stc     sr,r0\n"
    "    mov.l   r0,@-r15\n"
    "    or      #0xF0,r0\n"
    "    ldc     r0,sr\n"
    "    bsr     _scrub\n"
    "    nop\n"
    "    mov.l   4f,r0\n"
    "    jsr     @r0\n"
    "    nop\n"
    "    ldc.l   @r15+,sr\n"
    "    lds.l   @r15+,pr\n"
    "    rts\n"
    "    nop\n"
    "    .align 2\n"
    "4:  .long   0x0600B8FC\n"
    ".global _hook_logic\n"
);

/* The 12 bytes hook_boot replaced, then the rest of the stock pad read. */
__asm__(
    ".text\n"
    ".align 2\n"
    ".global _stock_pad\n"
    "_stock_pad:\n"
    "    mov.l   r8,@-r15\n"
    "    mov.l   r9,@-r15\n"
    "    mov.l   r10,@-r15\n"
    "    mov.l   r11,@-r15\n"
    "    mov.l   r12,@-r15\n"
    "    mov.l   r13,@-r15\n"
    "    mov.l   1f,r0\n"
    "    jmp     @r0\n"
    "    nop\n"
    "    .align 2\n"
    "1:  .long   0x06009EB4\n"
);

/* slAtan's first 12 bytes, then the rest of it. */
__asm__(
    ".text\n"
    ".align 2\n"
    ".global _stock_atan\n"
    "_stock_atan:\n"
    "    cmp/pz  r4\n"
    "    bt.s    0f\n"
    "    mov     #0,r1\n"
    "    neg     r4,r4\n"
    "    mov     #4,r1\n"
    "0:  cmp/pz  r5\n"
    "    mov.l   1f,r0\n"
    "    jmp     @r0\n"
    "    nop\n"
    "    .align 2\n"
    "1:  .long   0x0606A2FC\n"
);

/* The AIP's jmp lands here: the body moves from the IP's second page to its home before 0BIOS can overwrite it. */
__asm__(
    ".section .text.hook_entry,\"ax\"\n"
    ".align 2\n"
    ".global _hook_entry\n"
    "_hook_entry:\n"
    "    mov.l   1f,r1\n"
    "    mov.l   2f,r2\n"
    "    mov.l   3f,r3\n"
    "0:  mov.l   @r1+,r0\n"
    "    mov.l   r0,@r2\n"
    "    add     #4,r2\n"
    "    cmp/hs  r3,r2\n"
    "    bf      0b\n"
    "    mov.l   4f,r0\n"
    "    jmp     @r0\n"
    "    nop\n"
    "    .align 2\n"
    "1:  .long   _hook_load + 0x20000000\n"     /* cache-through: the load may not have gone through the cache */
    "2:  .long   _hook_start\n"
    "3:  .long   _hook_end\n"
    "4:  .long   _hook_boot\n"
    ".text\n"
);
