/* Cho Aniki - Kyuukyoku... Otoko no Gyakushuu (Japan) T-2503G V1.000: the game's own two-player co-op online, stepped
 * at its one pad decode (NOTES.md). The lockstep transport is patches/common/lsnet.h. */

#include "cho_logic.h"

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))

#define GAME_ENTRY 0x06010000                       /* 0KRNL.BIN, the first read */
#define GAME_END   0x06084DA0                       /* 0KRNL.BIN's last byte + 1, rounded up */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define DECODE     0x06013B18                       /* the pad decode: port records -> P1 / P2 pad words */
#define PORT1      0x0600BF40                       /* the vblank-out's copy of port 1's record: status id data(2) */
#define PAD_P1     0x06013AA0
#define PAD_P2     0x06013AA2
#define MODE       0x060557A4                       /* 1 title, 9 the game ... */
#define SUB        0x060557A6
#define DEMO_SUB   0x060557AA                       /* mode 9 with this 14: the decode reports no pads */
#define TITLE_IDLE 0x060557B0                       /* the title's frames since a press: 0x708 starts the attract */
#define MOVIE_PAD1 0x0604FB10                       /* the movie program's two per-frame pad readers */
#define MOVIE_PAD2 0x0604FB84
#define NO_PAD     5                                /* the decode's "nothing in the port" */

#define LS_SEATS CHO_SEATS
#define LS_PADW  CHO_PADW
#define LS_DROP_RESETS
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"

static unsigned long ls_hash(void)
{
    return ls_fold(cho_check(W(MODE), W(SUB), W(PAD_P1), W(PAD_P2)));
}

/* What the hook writes into the game in a session, each word checked against the stock one first. */
struct cho_patch { unsigned long at; unsigned short stock, online; };

#define HEAD_N 6
static const struct cho_patch head[HEAD_N] = {
    { DECODE + 0, 0xD334, 0xD001 },                 /* mov.l @(1,pc),r0 (the word at DECODE + 8) */
    { DECODE + 2, 0xD235, 0x402B },                 /* jmp @r0 */
    { DECODE + 4, 0x244A, 0x0009 },
    { DECODE + 6, 0x6032, 0x0009 },
    { MOVIE_PAD1, 0x4F22, 0x000B },                 /* rts: no skip, no reset from a local pad in a movie */
    { MOVIE_PAD2, 0x4F22, 0x000B },
};
#define DECODE_LIT (DECODE + 8)                     /* stock 0x8800E405, then hook_pad_entry */
#define MOVIE_DELAY 0x7FF8                          /* add #-8,r15: the delay slot becomes nop */

extern const char hook_pad_entry[];

/* 0 when every word is stock and the game was patched; else the first one that was not (left untouched). */
static unsigned long patch_game(void)
{
    int i;

    for (i = 0; i < HEAD_N; i++)
        if (W(head[i].at) != head[i].stock)
            return head[i].at;
    if (L(DECODE_LIT) != 0x8800E405UL || W(MOVIE_PAD1 + 2) != MOVIE_DELAY || W(MOVIE_PAD2 + 2) != MOVIE_DELAY)
        return DECODE_LIT;
    L(DECODE_LIT) = (unsigned long)hook_pad_entry;
    W(MOVIE_PAD1 + 2) = 0x0009;
    W(MOVIE_PAD2 + 2) = 0x0009;
    for (i = 0; i < HEAD_N; i++)
        W(head[i].at) = head[i].online;
    return 0;
}

/* In a session, in place of the decode, from every scene's pad handler once per frame: one lockstep step. */
void hook_pad(void)
{
    unsigned short p1, p2;

    if (!S.armed)
        ls_arm();
    S.local = cho_local(B(PORT1), B(PORT1 + 1), B(PORT1 + 2), B(PORT1 + 3));
    ls_next();
    if (S.seats) {
        p1 = cho_game_pad(ls_pad_of(0));
        p2 = cho_game_pad(ls_pad_of(1));
    } else {
        p1 = cho_game_pad(S.local);
        p2 = 0;
    }
    if (W(MODE) == 9 && W(DEMO_SUB) == 14)
        p1 = p2 = NO_PAD;
    W(PAD_P1) = p1;
    W(PAD_P2) = p2;
    if (W(MODE) == 1)
        W(TITLE_IDLE) = 0;                          /* no attract movie in a session */
    LS_SNAP();
    S.run++;
}

extern unsigned long bss_start[], bss_end[];

static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* In place of the IP's jmp to 0KRNL.BIN: take START's seed; in a session patch the game; zero the RAM the switchboard
   and the boot left (as a cold boot finds it); enter the game. Offline the game runs byte for byte stock. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    ls_take_seed(MAILBOX[1]);
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    if (S.seats && patch_game())
        S.seats = 0;
    zero((unsigned long *)GAME_END, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    LS_JMP(GAME_ENTRY);
}

/* The decode's callers (SHC code and the game's assembler) expect r1-r7, MACH and MACL kept as the stock leaf kept
   r5-r7: the entry saves them all. */
__asm__(
    ".text\n"
    ".align 2\n"
    ".global _hook_pad_entry\n"
    "_hook_pad_entry:\n"
    "    sts.l   pr,@-r15\n"
    "    mov.l   r1,@-r15\n"
    "    mov.l   r2,@-r15\n"
    "    mov.l   r3,@-r15\n"
    "    mov.l   r4,@-r15\n"
    "    mov.l   r5,@-r15\n"
    "    mov.l   r6,@-r15\n"
    "    mov.l   r7,@-r15\n"
    "    sts.l   mach,@-r15\n"
    "    sts.l   macl,@-r15\n"
    "    mov.l   1f,r0\n"
    "    jsr     @r0\n"
    "    nop\n"
    "    lds.l   @r15+,macl\n"
    "    lds.l   @r15+,mach\n"
    "    mov.l   @r15+,r7\n"
    "    mov.l   @r15+,r6\n"
    "    mov.l   @r15+,r5\n"
    "    mov.l   @r15+,r4\n"
    "    mov.l   @r15+,r3\n"
    "    mov.l   @r15+,r2\n"
    "    mov.l   @r15+,r1\n"
    "    lds.l   @r15+,pr\n"
    "    rts\n"
    "    nop\n"
    "    .align 2\n"
    "1:  .long   _hook_pad\n");
