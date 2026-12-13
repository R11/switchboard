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
#define NWF_LIT    0x0600A7D8                       /* GFS_NwFread in the background read 0x0600A734 */
#define NW_FREAD   ((int (*)(void *, int, void *, int))0x0600EAD8)
#define NW_EXEC    ((int (*)(void *))0x0600EDAC)
#define NW_STAT    ((void (*)(void *, int *, int *))0x0600ED00)
#define DELTA      0x0601D559                       /* fields since the last pass, set before the pad read */
#define FRAMES     0x0601D534                       /* +1 every pass */
#define SL_RANDOM  0x060FFF3C
#define GAME_RNG   0x06076700
#define GAME_RET   0x06043086                       /* GAME.BIN's main loop, after its pad read call */
#define GAME_LIT   0x06043144
#define SL_ATAN    0x0606A2F0                       /* GAME.BIN's slAtan: the SH-2 divider, which atan(0, 0) divides by zero */
#define STATE2     0x06008318                       /* the overlay state machine's case 2: OPENING.BIN, the attract */

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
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
} G;

static unsigned long ls_hash(void)
{
    return ls_fold(L(SL_RANDOM) ^ L(GAME_RNG) ^ L(FRAMES));
}

void stock_pad(void);
long stock_atan(long y, long x);

/* The divider's result for 0/0 follows CPU timing (a hit spark's direction), so every console takes 0. */
long hook_atan(long y, long x)
{
    return y || x ? stock_atan(y, x) : 0;
}

/* Port 1 as SGL read it, active high (R L D U St A C B | R X Y Z L 0 0 0); 0 if not a digital pad. */
static unsigned short digital(void)
{
    const volatile struct per *p = *(struct per *const volatile *)SGL_PER;

    return p->id == 0x02 ? (unsigned short)~p->data & 0xFFF8 : 0;
}

#ifdef LCGLOG
unsigned long hook_lcg(long m)
{
    unsigned long x = L(GAME_RNG) * 5 + 0x3573, r, pr = (unsigned long)__builtin_return_address(0);
    volatile unsigned long *ring = (volatile unsigned long *)0x26002A00;

    L(GAME_RNG) = x;
    r = m ? (unsigned long)((long (*)(long, long))0x0600B802)((long)x, m) : x;
    ring[S.run & 63] = (ring[S.run & 63] << 5 | ring[S.run & 63] >> 27) ^ pr ^ r << 8 ^ (unsigned long)m;
    return r;
}
#endif

#ifdef TASKLOG
void hook_tasks(void)
{
    volatile unsigned long *log = (volatile unsigned long *)0x26002A00;
    unsigned long t, k, h, a, n = 0;

    for (k = 0; k < 5; k++)
        for (t = L(0x0601D570 + 8 * k); t; t = L(t + 12)) {
            B(t + 2) = 0;
#ifdef STACKZERO
            {
                unsigned long sp, *q;
                __asm__ volatile("mov r15,%0" : "=r"(sp));
                for (q = (unsigned long *)(sp - 1024); q < (unsigned long *)(sp - 16); q++)
                    *q = 0;
            }
#endif
#ifdef IMASK
            {
                unsigned long sr;
                __asm__ volatile("stc sr,%0" : "=r"(sr));
                if (k == IMASK)
                    __asm__ volatile("ldc %0,sr" : : "r"(sr | 0xF0));
                ((void (*)(unsigned long))L(t + 4))(t);
                __asm__ volatile("ldc %0,sr" : : "r"(sr));
            }
#else
            ((void (*)(unsigned long))L(t + 4))(t);
#endif
            if (S.run == TASKLOG && n < 126) {
                for (h = 0, a = 0x0601E000; a < 0x06021000; a += 4)
                    h = (h << 5 | h >> 27) ^ L(a);
                log[2 + 2 * n] = L(t + 4);
                log[3 + 2 * n] = h;
                log[0] = ++n;
            }
        }
}
#endif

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
#ifdef TASKLOG
    L(0x0600B8FC) = 0xD001402B;
    L(0x0600B900) = 0x00090009;
    L(0x0600B904) = (unsigned long)hook_tasks;
#endif
#ifdef LCGLOG
    L(0x06049E80) = 0xD001402B;
    L(0x06049E84) = 0x00090009;
    L(0x06049E88) = (unsigned long)hook_lcg;
#endif
    ls_arm();
}

static void disarm(void)
{
    L(PAD_LIT) = SGL_PER;
    S.armed = 0;
    S.seats = 0;
}

/* In place of the pad read (its first 12 bytes jump here): a session's step, then the stock read of the bundle. */
void hook_pad(void)
{
    unsigned short b;
    int i;

    if (S.seats && !S.armed && (unsigned long)__builtin_return_address(0) == GAME_RET && L(GAME_LIT) == PAD_READ)
        arm();
    if (!S.armed) {
        stock_pad();
        return;
    }
    S.local = digital();
    ls_next();
    if (!S.seats) {
        disarm();
        stock_pad();
        return;
    }
    for (i = 0; i < PLAYERS; i++) {
        b = ls_pad_of(i);
        G.tab[i ? 15 : 0].data = (unsigned short)~(b == LS_PAD_SYNC || b == LS_PAD_ABSENT ? 0 : b);
    }
    B(DELTA) = 1;
    if (L(GAME_LIT) == PAD_READ && W(SL_ATAN) == 0x4411) {      /* GAME.BIN is in, unpatched */
        L(SL_ATAN + 4) = 0x00090009;
        L(SL_ATAN + 8) = (unsigned long)hook_atan;
        W(SL_ATAN + 2) = 0x402B;
        W(SL_ATAN) = 0xD001;
    }
#ifdef STACKCLR
    {
        unsigned long sp, *p;
        __asm__ volatile("mov r15,%0" : "=r"(sp));
        for (p = (unsigned long *)0x060FF000; p < (unsigned long *)(sp - 64); p++)
            *p = 0;
    }
#endif
    stock_pad();
    LS_SNAP();
    S.run++;
}

/* In place of the background read's GFS_NwFread: in a session the read completes here, as the blocking loader's does,
   so the first poll says done on every console. */
int hook_nwfread(void *h, int sectors, void *buf, int bytes)
{
    int ret = NW_FREAD(h, sectors, buf, bytes), mode, got;

    if (S.seats) {
        do {
            NW_EXEC(h);
            NW_STAT(h, &mode, &got);
        } while (mode != 0 && !(mode == 1 && got >= bytes));
    }
    return ret;
}

extern unsigned long bss_start[], bss_end[], hook_end[];

static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* From the entry stub, once the body is in its home: take START's seed, move 0BIOS to its own address, divert the pad
   read and the background read in a session, zero the RAM a cold boot leaves zero (0BIOS clears only its bss and
   SGL's work), enter 0BIOS. */
void __attribute__((section(".text.hook_boot"))) hook_boot(void)
{
    unsigned long sp, *s, *d;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    for (s = (unsigned long *)FLD_TEMP, d = (unsigned long *)BIOS_ENTRY; d < (unsigned long *)(BIOS_ENTRY + FLD_SIZE);)
        *d++ = *s++;
    if (S.seats) {
        L(PAD_READ) = 0xD001402B;           /* mov.l @(4,pc),r0; jmp @r0; nop; nop; .long hook_pad */
        L(PAD_READ + 4) = 0x00090009;
        L(PAD_READ + 8) = (unsigned long)hook_pad;
        L(NWF_LIT) = (unsigned long)hook_nwfread;
        W(STATE2) = 0x0058;                 /* the attract movie's case -> its tail: back to GAME.BIN's title */
    }
    zero(hook_end, (unsigned long *)0x060FFC00, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    LS_JMP(BIOS_ENTRY);
}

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
    "1:  .long   _hook_load\n"
    "2:  .long   _hook_start\n"
    "3:  .long   _hook_end\n"
    "4:  .long   _hook_boot\n"
    ".text\n"
);
