/* Virtua Fighter 2 (USA) MK-81014 V1.005: online versus from the two-pad read (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#define PAD_UPDATE ((void (*)(void))0x0603385C)    /* main loop: SGL records -> the pad block, with edges */
#define TITLE_INIT ((void (*)(void))0x0602EEF0)
#define GAME_ENTRY ((void (*)(void))0x06004000)
#define RNG_NEXT   ((unsigned long (*)(void))0x0604D3A0)

#define SGL_PER    (*(const volatile unsigned char *volatile *)0x060F9C5C)   /* port 1's record; port 2's at +0x168 */
#define RNG_STATE  (*(volatile unsigned long *)0x060FFF34)
#define COUNTDOWN  (*(volatile long *)0x060E0034)
#define MODE       (*(volatile unsigned long *)0x060A7F40)
#define PAD_BLOCK  ((volatile unsigned short *)0x060AE9B0)  /* 0x18 bytes a player: type, cur, edge, prev */
#define TBL_RNG    ((volatile unsigned char *)0x06091D94)   /* the per-player table RNG's indexes, drawn at boot */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)   /* [0] session seed, [1] START seed 4C53 <seats> 02 */
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)
#define BIOS_BUP_INIT ((void (*)(long, long, long))(*(unsigned long *)0x06000358))
#define TITLE_RUN  2
#define TASKS      ((volatile long *const *)0x060A96D0)    /* the draw's task list, ended by a negative entry */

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
#define NPATCH 7
static volatile unsigned short *const patch_at[NPATCH] = {
    (volatile unsigned short *)0x0602F18A,  /* the title's countdown to the attract movie: bf -> bra */
    (volatile unsigned short *)0x06004346,  /* the soft reset check (ABC+Start): mov #0,r0 ... */
    (volatile unsigned short *)0x06004344,  /* ... bra to its "no reset" return */
    (volatile unsigned short *)0x0604D2C8,  /* slSynch's call to slRandom: nop (hook_pad draws once per run) */
    (volatile unsigned short *)0x06037832,  /* the play-time vblank callback: rts; nop */
    (volatile unsigned short *)0x06037830,
    (volatile unsigned short *)0x06004898,  /* the draw's FRT time of each task: 0 (hair and sparks skip on it) */
};
static const unsigned short patch_val[2][NPATCH] = {
    { 0xA01B, 0xE000, 0xA041, 0x0009, 0x0009, 0x000B, 0xE000 },
    { 0x8B1B, 0x6441, 0xD406, 0xB06A, 0x6010, 0xD10B, 0x000A },
};

/* Literal pools a session points elsewhere (mkvf2.py SESSION_LITS checks the disc): slSynch's call count, the pad
   record pointer, and SGL's per-port device counts. */
#define VBLANKS    0x060FFC22
#define NVLIT 17
static const unsigned long vlit[NVLIT] = {
    0x060053D8, 0x06016E7C, 0x06024E5C, 0x06027EBC, 0x0603D3A0, 0x0603D8C4, 0x0603DE30, 0x0603E0BC, 0x0603E224,
    0x0603E2F4, 0x0603E76C, 0x0603EA50, 0x0603EB14, 0x0603F13C, 0x0603FBB0, 0x0603FD20,
    0x0603DF48,                             /* its low byte (0x060FFC23) */
};
#define NPLIT 12
static const unsigned long plit[NPLIT] = {
    0x0602FC6C, 0x06031C4C, 0x060338A8, 0x06033910, 0x06037514, 0x06038654, 0x0603B8D0, 0x0603C2CC, 0x0603C450,
    0x0603D494, 0x0603F10C, 0x0603F8F4,
};
static const unsigned long fake_per = (unsigned long)FAKE_PER;
static const unsigned char one_device = 1;
#define SGL_PER_VAR 0x060F9C5C
#define NCLIT 2
static const unsigned long clit[NCLIT] = { 0x0603F7E0, 0x0603F7E4 };   /* 0x060F9C62, 0x060F9C63 */

/* bss lies in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long seed;
    unsigned short now[PLAYERS];                        /* the pads the game last took */
    unsigned short vblanks;                             /* what the game reads as slSynch's call count */
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = RNG_STATE ^ (unsigned long)COUNTDOWN ^ (MODE << 24);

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
        lit(vlit[i], (stock ? VBLANKS : (unsigned long)&G.vblanks) + (vlit[i] == 0x0603DF48));
    for (i = 0; i < NPLIT; i++)
        lit(plit[i], stock ? SGL_PER_VAR : (unsigned long)&fake_per);
    for (i = 0; i < NCLIT; i++)
        lit(clit[i], stock ? SGL_PER_VAR + 6 + (unsigned long)i : (unsigned long)&one_device);
    put_rec(0, 0, 0);
    put_rec(1, 0, 0);
}

/* This console's pad: port 1's digital bits, active high (R L D U St A C B | R X Y Z L 0 0 0). */
static unsigned short local_pad(void)
{
    const volatile unsigned char *r = SGL_PER;
    unsigned char id = r[0];

    if (id == 0xFF || id == 0)
        return 0;
    return (unsigned short)~(r[2] << 8 | r[3]) & 0xFFF8;
}

static void disarm(void)
{
    S.armed = 0;
    S.seats = 0;
    patch(1);
}

/* The session's save: the switchboard stages the host's at SAVE_STAGE; hook_boot keeps its header in bss and its data
   at VF2_DATA_AT (the boot's own save-probe buffer, unused until a fight loads) until the boot has read it. */
typedef long (*bup4)(long, long, long, long);
static unsigned long save_head[11];
#define LS_SAVE_AT   ((unsigned long)save_head)
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#define VF2_DATA_AT  0x060C8000
#include "vf2save.h"
#define SAVE_STAGE ((volatile struct ls_save *)0x002FC000)

extern const unsigned long bup_fake[11];
/* The BIOS's table (*0x06000354), entries 0-10, each passing its index to vf2_bup as a fifth argument. */
__asm__(".text\n"
        "_bup_e1: bra 1f\n mov #1,r0\n_bup_e2: bra 1f\n mov #2,r0\n_bup_e3: bra 1f\n mov #3,r0\n"
        "_bup_e4: bra 1f\n mov #4,r0\n_bup_e5: bra 1f\n mov #5,r0\n_bup_e6: bra 1f\n mov #6,r0\n"
        "_bup_e7: bra 1f\n mov #7,r0\n_bup_e8: bra 1f\n mov #8,r0\n_bup_e9: bra 1f\n mov #9,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _vf2_bup\n"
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

/* In place of the main loop's pad update 0x0603385C (literal 0x0600410C), once per main-loop pass. */
void hook_pad(void)
{
    unsigned short b;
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
    for (i = 0; i < PLAYERS; i++) {
        b = ls_pad_of(i);
        if (b == LS_PAD_SYNC || b == LS_PAD_ABSENT)
            b = 0;
        b &= 0xFFF8;
        put_rec(i, b, (G.now[i] ^ b) & b);
        G.now[i] = b;
    }
    PAD_UPDATE();
    if (MODE == TITLE_RUN && COUNTDOWN < 1)     /* the title takes START only while its countdown is 1..0x100 */
        COUNTDOWN = 1;
    RNG_NEXT();
    G.vblanks++;
    S.run++;
}

/* In place of the title's init (state table 0x0605D370): a session's lockstep starts here, before which each
   console plays its own boot with its own pad. */
void hook_title_init(void)
{
    int i;

    if (S.seats && !S.armed) {
        patch(0);
        RNG_STATE = G.seed;
        TBL_RNG[0] = (unsigned char)(G.seed >> 8);
        TBL_RNG[1] = (unsigned char)(G.seed >> 16);
        for (i = 1; i < 4; i++)
            PAD_BLOCK[i] = PAD_BLOCK[12 + i] = 0;
        vf2_save_data = 0;
        for (i = 0; (long)TASKS[i] >= 0; i++)
            TASKS[i][4] = TASKS[i][5] = 0;
        ls_arm();
    }
    TITLE_INIT();
}

/* In place of the IP's jmp to AAAVF2.BIN: zero the RAM the switchboard and the XBAND boot left, as a cold boot does,
   take START's seed from the mailbox and the session's save from low RAM. The stack may be in either RAM. */
void hook_boot(void)
{
    unsigned long *p, *lo = (unsigned long *)0x00300000, *hi = (unsigned long *)0x060FFC00, sp;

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
        lo = (unsigned long *)((sp - 0x400) & ~3UL);
    if (sp >= 0x060B1D28 && sp < 0x060FFC00)
        hi = (unsigned long *)((sp - 0x400) & ~3UL);
    for (p = (unsigned long *)0x060A3F3C; p < (unsigned long *)0x060A7F40; p++)
        *p = 0;                             /* the game clears only 0x060A7F40-0x060B1D28 */
    for (p = (unsigned long *)0x060B1D28; p < hi; p++)
        *p = 0;
    vf2_take(SAVE_STAGE, S.seats != 0);
    if (S.seats) {                          /* play time stays the save's from the first field on */
        *patch_at[4] = patch_val[0][4];
        *patch_at[5] = patch_val[0][5];
    }
    for (p = (unsigned long *)0x00200000; p < lo; p++)
        *p = 0;
    GAME_ENTRY();
}
