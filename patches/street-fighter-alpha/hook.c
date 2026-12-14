/* Street Fighter Alpha - Warriors' Dreams (USA) T-1206H V1.000: two-player versus online, one lockstep step per pass of
 * the game's main loop (NOTES.md). The lockstep transport is patches/common/lsnet.h. */

#include "sfa_logic.h"

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))

#define GAME_ENTRY 0x0600D000                       /* the IP's jmp: 1STREAD.PRG's entry */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define LOOP_LIT   0x0600F2CC                       /* the main loop's frame wait call, read only at 0x0600F158 */
#define FRAME_WAIT 0x0601026C
#define COOK_CALL  0x0600F15E                       /* bsr to the pad cook */
#define COOK       0x0600F704
#define PER_DATA   0x06039298                       /* SBL's peripheral data: 4 bytes a port */
#define PER_INFO   0x0603929C                       /* +1: the ports in PER_DATA */
#define BLOCK      0x06039498                       /* a player's pads, 12 bytes: type, size, port, -, four words */
#define FRAMES     0x06036120                       /* the main loop's pass count */
#define STATE      0x06036100                       /* hashed with the blocks: the round's state */
#define SCENE      0x06056630                       /* the boot task's scene: 8 from the intro on (0x06019C44) */
#define SCENE_RUN  8
#define RNG        0x0603613C                       /* the game's random word (0x06017B84) */
#define CDDA_BUSY  0x06055E6C                       /* the music's command in progress, run by the vblank-out */
#define UNLOCK_MODE  0x0600CC35                     /* the mode select's row 4 (DEMO.Z 0x002F06DE) */
#define UNLOCK_CHARS 0x0600CC3C                     /* M. Bison, Akuma, Dan on the select grid (SELECT.Z 0x002F0CF4) */
#define FRESH_NEXT   0x0601507C

#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define LS_SEATS SFA_SEATS
#define LS_PADW  SFA_PADW
#define LS_DROP_RESETS
#ifdef HARNESS
#define LS_MB     0x26057600        /* rig/lsharness.py's mailbox: the game takes 0x06002000-0x06008000 */
#define LS_PADLOG
#endif
#include "lsnet.h"

static struct {
    unsigned long seed;                 /* the session's, from the mailbox */
    unsigned short bupcfg[6];           /* this console's devices from BUP_Init, in a session */
} G;

static unsigned long ls_hash(void)
{
    const volatile unsigned long *p = (const volatile unsigned long *)STATE;
    unsigned long sum = 0;
    int i;

    for (i = 0; i < 0x40; i++)
        sum += p[i];
    for (i = 0; i < 6; i++)
        sum += L(BLOCK + 4 * i);
    return ls_fold(sfa_check(S.run, sum, L(BLOCK + 4) ^ L(BLOCK + 16)));
}

/* This console's pad: the first port holding one. */
static sfa_u16 local_pad(void)
{
    const volatile unsigned char *e = *(const volatile unsigned char **)PER_DATA;
    const volatile unsigned char *info = *(const volatile unsigned char **)PER_INFO;
    int i, n;

    if (!e || !info)
        return 0;
    n = info[1] < 12 ? info[1] : 12;
    for (i = 0; i < n; i++, e += 4)
        if (sfa_is_pad(e[0], e[1]))
            return sfa_wire_of_entry(e[0], e[1], e[2], e[3]);
    return 0;
}

void hook_step(void);

/* 0 when every word is stock and the game was patched; else the first one that was not (left untouched). */
static unsigned long patch_game(void)
{
    if (L(LOOP_LIT) != FRAME_WAIT)
        return LOOP_LIT;
    if (W(COOK_CALL) != 0xB2D1)
        return COOK_CALL;
    L(LOOP_LIT) = (unsigned long)hook_step;
    W(COOK_CALL) = 0x0009;
    return 0;
}

/* In a session, in place of the main loop's frame wait and pad cook: each console boots alone until SCENE_RUN, then
   one lockstep step a pass, its pads written to both players' blocks as the cook writes them. */
void hook_step(void)
{
    int i;

    ((void (*)(void))FRAME_WAIT)();
    if (!S.armed) {
        if (L(SCENE) != SCENE_RUN) {
            ((void (*)(void))COOK)();
            return;
        }
        L(FRAMES) = 0;
        W(RNG) = (unsigned short)G.seed;
        ls_arm();
    }
    while (B(CDDA_BUSY))        /* the scenes wait on it: every console sees it done one pass after it starts */
        ;
    S.local = local_pad();
    ls_leave_watch((S.local & LS_LEAVE) == LS_LEAVE);
    ls_next();
    for (i = 0; i < SFA_SEATS; i++) {
        unsigned long b = BLOCK + 12 * i;

        B(b) = 0;
        B(b + 1) = 2;
        B(b + 2) = (unsigned char)i;
        sfa_block((sfa_u16 *)(b + 4), sfa_game_pad(ls_pad_of(i)));
    }
    LS_SNAP();
    S.run++;
}

/* In place of the tail call of BACKUP.Z's no-save defaults (mksfa.py FRESH_LIT), online or not: every unlock flag the
   save keeps (+76..+79) on. */
void hook_fresh(long a)
{
    B(UNLOCK_MODE) = 1;
    B(UNLOCK_CHARS) = B(UNLOCK_CHARS + 1) = B(UNLOCK_CHARS + 2) = 1;
    ((void (*)(long))FRESH_NEXT)(a);
}

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE and hook_boot moves it
   above 1STREAD.PRG's hook (mksfa.py SAVE_ADDR); BACKUP.Z's BUP calls reach ls_bup through bup_fake. */
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x06057800
#define LS_SAVE_MAX  0x7D4
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"
#define SAVE_STAGE ((struct ls_save *)0x002FC000)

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

extern const unsigned long bup_fake[11];

/* BACKUP.Z's literals of 0x06000354 and 0x06000358 name these (mksfa.py), online or not. */
unsigned long hook_bup_tbl;

/* The BIOS's own BUP_Init runs in a session too (its table serves the host's write-back), reporting this console's
   devices to G.bupcfg only: BACKUP.Z then reaches bup_fake. */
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

/* In place of the IP's jmp to 1STREAD.PRG: take START's seed; in a session patch the game, move the shared save out of
   low RAM and zero the RAM the switchboard left. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    hook_bup_tbl = BIOS_BUP_TBL;
    LS_SAVE->magic = 0;
    if (S.seats && patch_game())
        S.seats = 0;
    if (S.seats) {
        if (SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX)
            ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE,
                         8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
        zero((unsigned long *)0x06058000, (unsigned long *)0x06100000, sp);
        zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    }
    LS_JMP(GAME_ENTRY);
}
