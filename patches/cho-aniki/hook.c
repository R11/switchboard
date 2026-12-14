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
#define MOVIE_PROG 0x0604FBEC                       /* the movie program, called from one pool word */
#define MOVIE_LIT  0x06010C28
#define MOVIE_HELD 0x06051610                       /* the movie's vblank: port 1's buttons, active high */
#define MOVIE_LCNT 0x06051740                       /* the readers count L presses here */
#define MOVIE_STOP ((void (*)(unsigned long))0x06074198)
#define MOVIE_DONE 0x060622FC                       /* 2: the movie loop ends */
#define MOVIE_NO   0x060557B2
#define MOVIE_SKIP 0x060557B4
#define MOVIE_MINE 0x060557B6                       /* seat 0's; seat 1's at +2 */
#define MOVIE_JOIN 0x060557A8
#define MOVIE_CNT  0x06016B12
#define NO_PAD     5                                /* the decode's "nothing in the port" */

#define LS_SEATS CHO_SEATS
#define LS_PADW  CHO_PADW
#define LS_DROP_RESETS
#define LS_SENDS_SYNC               /* a console whose movie ended waits for the others' with LS_PAD_SYNC */
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"
#include "ls_vbl.h"

static unsigned long ls_hash(void)
{
    return ls_fold(cho_check(W(MODE), W(SUB), W(PAD_P1), W(PAD_P2)));
}

/* What the hook writes into the game in a session, each word checked against the stock one first. */
struct cho_patch { unsigned long at; unsigned short stock, online; };

#define HEAD_N 9
static const struct cho_patch head[HEAD_N] = {
    { DECODE + 0, 0xD334, 0xD001 },                 /* mov.l @(1,pc),r0 (the word at DECODE + 8) */
    { DECODE + 2, 0xD235, 0x402B },                 /* jmp @r0 */
    { DECODE + 4, 0x244A, 0x0009 },
    { DECODE + 6, 0x6032, 0x0009 },
    { MOVIE_PAD1 + 0, 0x4F22, 0xD001 },             /* the same jump to hook_movie_pad (the word at + 8) */
    { MOVIE_PAD1 + 2, 0x7FF8, 0x402B },
    { MOVIE_PAD1 + 4, 0x1F41, 0x0009 },
    { MOVIE_PAD1 + 6, 0xD218, 0x0009 },
    { MOVIE_PAD2, 0x4F22, 0x000B },                 /* rts: seat 1's read is in hook_movie_pad */
};
#define DECODE_LIT (DECODE + 8)                     /* stock 0x8800E405, then hook_pad_entry */
#define MOVIE_PAD1_LIT (MOVIE_PAD1 + 8)             /* stock 0x62216023, then hook_movie_pad */
#define MOVIE_DELAY 0x7FF8                          /* add #-8,r15: the delay slot becomes nop */

extern const char hook_pad_entry[];
void hook_movie_pad(unsigned long h);
void hook_movie(void);

/* 0 when every word is stock and the game was patched; else the first one that was not (left untouched). */
static unsigned long patch_game(void)
{
    int i;

    for (i = 0; i < HEAD_N; i++)
        if (W(head[i].at) != head[i].stock)
            return head[i].at;
    if (L(DECODE_LIT) != 0x8800E405UL || L(MOVIE_PAD1_LIT) != 0x62216023UL || W(MOVIE_PAD2 + 2) != MOVIE_DELAY ||
        L(MOVIE_LIT) != MOVIE_PROG)
        return DECODE_LIT;
    L(DECODE_LIT) = (unsigned long)hook_pad_entry;
    L(MOVIE_PAD1_LIT) = (unsigned long)hook_movie_pad;
    L(MOVIE_LIT) = (unsigned long)hook_movie;
    W(MOVIE_PAD2 + 2) = 0x0009;
    for (i = 0; i < HEAD_N; i++)
        W(head[i].at) = head[i].online;
    return 0;
}

static struct {
    unsigned short prev[CHO_SEATS];                 /* the last movie run's pads: a press is a bit set since */
    unsigned char stopped;                          /* this movie was told to stop */
    unsigned char field, stepped;                   /* vblanks counted; the count at the movie's last run */
    unsigned long offered;                          /* the run whose pad went up from the movie, plus 1 */
} M;

/* A+B+C+Start on the game's port record or the movie's copy: lsnet's leave, from any scene. */
void ls_vbl_core(void)
{
    M.field++;
    ls_leave_watch((cho_local(B(PORT1), B(PORT1 + 1), B(PORT1 + 2), B(PORT1 + 3)) & CHO_ABCS) == CHO_ABCS ||
                   (W(MOVIE_HELD) & CHO_ABCS) == CHO_ABCS);
}

/* One run in or after a movie: both seats' reads on the bundle's pads, the same on every console; h 0: this console's
   movie is over (the state still moves, nothing is stopped). */
static void movie_run(unsigned long h)
{
    unsigned short a4 = W(MODE), b4 = W(MOVIE_SKIP), a8 = W(MOVIE_JOIN), p, e;
    int i, stop = 0;

    for (i = 0; i < CHO_SEATS; i++) {
        p = cho_game_pad(ls_pad_of(i));
        e = p & ~M.prev[i];
        M.prev[i] = p;
        if (e & 0x0008) {
            e = 0;
            L(MOVIE_LCNT)++;
        }
        stop |= cho_movie_seat(i, e, p, W(MOVIE_NO), W(MOVIE_MINE + 2 * i), W(MOVIE_CNT), &a4, &b4, &a8);
    }
    W(MODE) = a4;
    W(MOVIE_SKIP) = b4;
    W(MOVIE_JOIN) = a8;
    if (stop && h && !M.stopped) {
        M.stopped = 1;
        MOVIE_STOP(h);
        L(MOVIE_DONE) = 2;
    }
}

/* In place of the movie's first pad reader, once per pass of its loop: at most one run a field, and only once its
   bundle is in (never a wait), so the movie plays at its own speed and each console steps the runs it gets. */
void hook_movie_pad(unsigned long h)
{
    ls_vbl_chain(LS_VEC_VBLANK_OUT);
    if (!S.armed)
        ls_arm();
    ls_poll();
    if (M.offered != S.run + 1) {
        S.local = W(MOVIE_HELD) & ~CHO_LOW;
        ls_offer();
        M.offered = S.run + 1;
    }
    if (!ls_have() || M.stopped || *(volatile unsigned char *)&M.field == M.stepped)
        return;
    M.stepped = M.field;
    movie_run(h);
    LS_SNAP();
    S.run++;
}

/* In place of the movie program's call: then every console steps on, LS_PAD_SYNC up, until the run whose bundle
   says every seat's movie is over, so all leave it at one run with the same skips taken. */
void hook_movie(void)
{
    ls_pad a, b;

    M.prev[0] = M.prev[1] = 0xFFFF;
    M.stopped = 0;
    M.offered = 0;
    W(MOVIE_HELD) = 0;
    ((void (*)(void))MOVIE_PROG)();
    W(MOVIE_HELD) = 0;
    if (!S.seats)
        return;
    do {
        ls_vbl_chain(LS_VEC_VBLANK_OUT);
        S.local = LS_PAD_SYNC;
        ls_next();
        a = ls_pad_of(0);
        b = ls_pad_of(1);
        movie_run(0);
        LS_SNAP();
        S.run++;
    } while ((a < LS_PAD_ABSENT || b < LS_PAD_ABSENT) && S.seats);
}

/* In a session, in place of the decode, from every scene's pad handler once per frame: one lockstep step. */
void hook_pad(void)
{
    unsigned short p1, p2;

    ls_vbl_chain(LS_VEC_VBLANK_OUT);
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
