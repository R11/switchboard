/* Fighting Vipers (USA) MK-81041 V2.000: online versus from the two-pad read (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#define PAD_UPDATE ((void (*)(void))0x0602BA24)    /* main loop: SGL records -> the pad block, with edges */
#define TITLE_INIT ((void (*)(void))0x06028D08)
#define GAME_ENTRY ((void (*)(void))0x06004000)
#define RNG_NEXT   ((unsigned long (*)(void))0x06057D04)

#define SGL_PER    (*(const volatile unsigned char *volatile *)0x06058C18)   /* port 1's record; port 2's at +0x168 */
#define RNG_STATE  (*(volatile unsigned long *)0x060FFF3C)
#define COUNTDOWN  (*(volatile unsigned long *)0x060E0060)
#define MODE       (*(volatile unsigned long *)0x06090760)
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)
#define BIOS_BUP_INIT ((void (*)(long, long, long))(*(unsigned long *)0x06000358))

/* The records the game's own readers see in a session: only bytes 0-5 of each port are read (id, size, data, push),
   so the bytes between the two are not ours (hook.ld puts bss after the second). */
#define FAKE_PER   ((volatile unsigned char *)0x06002100)
#define PORT2      0x168

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
#define LS_NO_GUARD                 /* no room for Aether's return: a RESET or lost call is SMPC SYSRES */
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in IP code nothing runs after boot */
#define LS_PADLOG
#endif
#include "lsnet.h"

/* Code a session changes (row 0) and restores (row 1). The play-time pair is also set at boot (hook_boot). */
#define NPATCH 6
static volatile unsigned short *const patch_at[NPATCH] = {
    (volatile unsigned short *)0x06029112,  /* the title's countdown to the attract movie: bf -> bra */
    (volatile unsigned short *)0x060228F2,  /* the soft reset check (ABC+Start): mov #0,r0 ... */
    (volatile unsigned short *)0x060228F0,  /* ... bra to its "no reset" return */
    (volatile unsigned short *)0x06057C38,  /* slSynch's call to slRandom: nop (hook_pad draws once per run) */
    (volatile unsigned short *)0x0603109E,  /* the play-time vblank callback: rts; nop */
    (volatile unsigned short *)0x0603109C,
};
static const unsigned short patch_val[2][NPATCH] = {
    { 0xA017, 0xE000, 0xA03E, 0x0009, 0x0009, 0x000B },
    { 0x8B17, 0x6441, 0xD406, 0xB064, 0x6110, 0xD10B },
};

/* Literal pools a session points elsewhere: SGL's vblank count, the pad record pointer, VDP1's status (mkfv.py
   SESSION_LITS checks the disc). The 0x05C7xxxx ones are in SELEPROG.BIN, loaded once at boot. */
#define VBLANKS    0x060FFC22
#define SYNCH      (*(volatile unsigned char *)0x060FFC12)     /* SGL's fields per frame */
#define NVLIT 19
static const unsigned long vlit[NVLIT] = {
    0x0601E0A8, 0x0601F570, 0x0601F63C, 0x0602475C, 0x060247D4, 0x0602ED20, 0x06035808, 0x06035AC8, 0x06035C1C,
    0x06036450, 0x060386DC, 0x0603A7E8, 0x060402D0, 0x06042A58,
    0x05C780A4, 0x05C78CD4, 0x05C79888, 0x05C7993C, 0x05C7996C,
};
#define NPLIT 8
static const unsigned long plit[NPLIT] = {
    0x0602BA70, 0x0602BAD8, 0x0603A138, 0x0603E054, 0x0603ECDC, 0x06042EF4, 0x05C79C24, 0x05C79DC8,
};
static const unsigned long fake_per = (unsigned long)FAKE_PER;
#define SGL_PER_VAR 0x06058C18
#define EDSR_STORE  0x06037A4C
#define EDSR_GET    0x06037A58
#define EDSR_VAR    0x060956C8
#define SLOW        0x0001              /* pad bit: this console's VDP1 had not finished at the last vblank */

/* bss lies in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long seed;
    unsigned short now[PLAYERS];                        /* the pads the game last took */
    unsigned short vblanks;                             /* what the game reads as SGL's vblank count */
    unsigned short edsr_local, edsr_game;               /* VDP1 status: this console's, and the session's */
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = RNG_STATE ^ COUNTDOWN ^ (MODE << 24);

    v ^= v >> 16;
    v ^= v >> 8;
    return v ^ v >> 6;
}

static void lit(unsigned long at, unsigned long v)
{
    *(volatile unsigned long *)at = v;
}

static void put_rec(int i, unsigned short pad, unsigned short edge)
{
    volatile unsigned char *r = FAKE_PER + PORT2 * i;

    r[0] = 2;
    r[1] = 2;
    *(volatile unsigned short *)(r + 2) = (unsigned short)~pad;
    *(volatile unsigned short *)(r + 4) = (unsigned short)~edge;
}

static void patch(int stock)
{
    int i;

    for (i = 0; i < NPATCH; i++)
        *patch_at[i] = patch_val[stock][i];
    for (i = 0; i < NVLIT; i++)
        lit(vlit[i], stock ? VBLANKS : (unsigned long)&G.vblanks);
    for (i = 0; i < NPLIT; i++)
        lit(plit[i], stock ? SGL_PER_VAR : (unsigned long)&fake_per);
    lit(EDSR_STORE, stock ? EDSR_VAR : (unsigned long)&G.edsr_local);
    lit(EDSR_GET, stock ? EDSR_VAR : (unsigned long)&G.edsr_game);
    G.edsr_local = G.edsr_game = 2;
    put_rec(0, 0, 0);
    put_rec(1, 0, 0);
}

/* This console's pad: port 1's digital bits, active high (R L D U St A C B | R X Y Z L 0 0 SLOW). */
static unsigned short local_pad(void)
{
    const volatile unsigned char *r = SGL_PER;
    unsigned char id = r[0];
    unsigned short slow = G.edsr_local & 2 ? 0 : SLOW;

    if (id == 0xFF || id == 0)
        return slow;
    return ((unsigned short)~(r[2] << 8 | r[3]) & 0xFFF8) | slow;
}

static void disarm(void)
{
    S.armed = 0;
    S.seats = 0;
    patch(1);
}

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE, hook_boot moves it
   to LS_SAVE_AT (above the game's bss, below its first buffer), and the game's BUP calls reach ls_bup via bup_fake. */
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x0609E000
#define LS_SAVE_MAX  0xC10
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"
#define SAVE_STAGE ((struct ls_save *)0x002FC000)
#include "fvsave.h"

extern const unsigned long bup_fake[11];
/* The BIOS's table (*0x06000354), entries 0-10, each passing its index to fv_bup as a fifth argument. */
__asm__(".text\n"
        "_bup_e1: bra 1f\n mov #1,r0\n_bup_e2: bra 1f\n mov #2,r0\n_bup_e3: bra 1f\n mov #3,r0\n"
        "_bup_e4: bra 1f\n mov #4,r0\n_bup_e5: bra 1f\n mov #5,r0\n_bup_e6: bra 1f\n mov #6,r0\n"
        "_bup_e7: bra 1f\n mov #7,r0\n_bup_e8: bra 1f\n mov #8,r0\n_bup_e9: bra 1f\n mov #9,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _fv_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e1,_bup_e1,_bup_e2,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e8,_bup_e9,_bup_e10\n");

unsigned long hook_bup_tbl;                 /* the game's literals for 0x06000354 point here: set by BUP_Init */

/* In place of BUP_Init (the literal for 0x06000358 points at hook_bup_init_ptr). */
static void hook_bup_init(long lib, long work, long cfg)
{
    BIOS_BUP_INIT(lib, work, cfg);
    hook_bup_tbl = LS_SAVE_ON() ? (unsigned long)bup_fake : BIOS_BUP_TBL;
}

const unsigned long hook_bup_init_ptr = (unsigned long)hook_bup_init;

/* In place of the main loop's pad update 0x0602BA24 (literal 0x060226B8), once per main-loop pass. */
void hook_pad(void)
{
    unsigned short b, slow;
    int i;

    if (!S.armed) {
        PAD_UPDATE();
        return;
    }
    S.local = local_pad();
    ls_next();
    if (!S.seats) {
        disarm();
        PAD_UPDATE();
        return;
    }
    slow = 0;
    for (i = 0; i < PLAYERS; i++) {
        b = ls_pad_of(i);
        if (b == LS_PAD_SYNC || b == LS_PAD_ABSENT)
            b = 0;
        slow |= b;
        b &= 0xFFF8;
        put_rec(i, b, (G.now[i] ^ b) & b);
        G.now[i] = b;
    }
    G.edsr_game = slow & SLOW ? 0 : 2;
    PAD_UPDATE();
    RNG_NEXT();
    G.vblanks += SYNCH;
    S.run++;
}

/* In place of the title's init (state table 0x0605F3B0): a session's lockstep starts here, before which each
   console plays its own boot with its own pad. */
void hook_title_init(void)
{
    if (S.seats && !S.armed) {
        patch(0);
        RNG_STATE = G.seed;
        ls_arm();
    }
    TITLE_INIT();
}

/* In place of the IP's jmp to AAFV.BIN: zero the RAM the switchboard and the XBAND boot left, as a cold boot does,
   take START's seed from the mailbox and move the session's save out of low RAM. The stack may be in low RAM. */
void hook_boot(void)
{
    unsigned long *p, *top = (unsigned long *)0x00300000, sp;

    for (p = (unsigned long *)&S; p < (unsigned long *)(&S + 1); p++)
        *p = 0;
    for (p = (unsigned long *)&G; p < (unsigned long *)(&G + 1); p++)
        *p = 0;
    hook_bup_tbl = 0;
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    if (sp >= 0x00200000 && sp < 0x00300000)
        top = (unsigned long *)((sp - 0x400) & ~3UL);
    for (p = (unsigned long *)0x0609D7E4; p < (unsigned long *)0x060FFC00; p++)
        *p = 0;
    if (S.seats && SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX)
        ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE,
                     8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
    if (S.seats) {                          /* play time stays the save's from the first field on */
        *patch_at[4] = patch_val[0][4];
        *patch_at[5] = patch_val[0][5];
    }
    for (p = (unsigned long *)0x00200000; p < top; p++)
        *p = 0;
    GAME_ENTRY();
}
