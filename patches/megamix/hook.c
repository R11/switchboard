/* Fighters Megamix (USA) MK-81073 V1.004: online versus from the two-pad read (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#define PAD_UPDATE ((void (*)(void))0x0602F168)    /* main loop: SGL records -> the pad block, with edges */
#define PAD_TYPES  ((void (*)(void))0x0602F0AC)
#define PAD_COPY   ((void (*)(void))0x0602F1B8)
#define PRESENCE   ((void (*)(void))0x0602F0FC)
#define TITLE_INIT ((void (*)(void))0x060272E4)
#define GAME_ENTRY ((void (*)(void))0x06004000)
#define RNG_NEXT   ((unsigned long (*)(void))0x0605B6F8)

#define SGL_PER    (*(const volatile unsigned char *volatile *)0x0605C6F8)   /* port 1's record; port 2's at +0x168 */
#define PADS       ((volatile unsigned char *)0x060948D0)      /* 2 x 0x18: type, id, cur, edge, prev (active high) */
#define PRESENT    ((volatile unsigned char *)0x060948C4)      /* [0] non-digital ports, [1] last, [2] present */
#define RNG_STATE  (*(volatile unsigned long *)0x060FFF3C)
#define LOOPS      (*(volatile unsigned long *)0x060E1070)
#define MODE       (*(volatile unsigned long *)0x060E105C)
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
#define LS_SYSRES_SHORT             /* 0 B spare: the old single SYSRES, not lsnet's per-frame one; R11 drops this once
                                     * the hook is compacted (#20 2026-12-13) */
#define LS_NO_GUARD                 /* no room for Aether's return: a RESET or lost call is SMPC SYSRES */
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in IP code nothing runs after boot */
#define LS_PADLOG
#endif
#include "lsnet.h"

/* Code a session changes (row 0) and restores (row 1). */
#define NPATCH 6
static volatile unsigned short *const patch_at[NPATCH] = {
    (volatile unsigned short *)0x06027516,  /* the title's countdown to the attract movie: bt -> bra */
    (volatile unsigned short *)0x0602035C,  /* the soft reset check (ABC+Start): mov #0,r0 ... */
    (volatile unsigned short *)0x0602035A,  /* ... bra to its "no reset" return */
    (volatile unsigned short *)0x0605B630,  /* slSynch's call to slRandom: nop (hook_pad draws once per run) */
    (volatile unsigned short *)0x06034BC2,  /* the play-time vblank callback: rts; nop */
    (volatile unsigned short *)0x06034BC0,
};
static const unsigned short patch_val[2][NPATCH] = {
    { 0xA011, 0xE000, 0xA035, 0x0009, 0x0009, 0x000B },
    { 0x8911, 0x6441, 0xD41F, 0xB062, 0x6110, 0xD10B },
};

/* Literal pools holding SGL's vblank count (gbr+34), read by menu and select timing: in a session they point at a
   count of input steps. 0x06014990 (a sound command's timeout) keeps the real one. */
#define VBLANKS    0x060FFC22
#define SYNCH      (*(volatile unsigned char *)0x060FFC12)     /* SGL's fields per frame */
#define NVLIT 20
static const unsigned short vlit[NVLIT] = {      /* (address - 0x06020000) / 4 */
    0x008A, 0x0953, 0x288A, 0x28AD, 0x28D6, 0x28FA, 0x2951, 0x320D, 0x3458, 0x3490,
    0x34CF, 0x5082, 0x50A3, 0x611D, 0x6168, 0x620E, 0x6C78, 0x7D6D, 0x852E, 0x9483,
};

/* VDP1's end-of-frame status, stored by a vblank callback and read by the fight camera: in a session each console
   sends its own in pad bit 0 and the game reads the bundle's. */
#define SLOW        0x0001              /* pad bit: this console's VDP1 had not finished at the last vblank */
#define CD_EXIT     0x0602EC54          /* the game's way to the CD player (SGL's tray check in slSynch is another) */

/* bss lies in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long seed;
    unsigned short now[PLAYERS];                        /* the pads the game last took */
    unsigned short vblanks;                             /* what the game reads as SGL's vblank count */
    unsigned short edsr_local, edsr_game;               /* VDP1 status: this console's, and the session's */
    unsigned short cd_retries;                          /* failed reads let through since the last run */
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = RNG_STATE ^ LOOPS ^ (MODE << 24);

    v ^= v >> 16;
    v ^= v >> 8;
    return v ^ v >> 6;
}

void hook_cdexit(long code);

/* Literals a session points elsewhere: where, stock value, session value. */
#define NLIT 3
static const unsigned long lit[NLIT][3] = {
    { 0x0603A45C, 0x06095A38, (unsigned long)&G.edsr_local },  /* the EDSR vblank callback's store */
    { 0x0603A468, 0x06095A38, (unsigned long)&G.edsr_game },   /* the EDSR getter */
    { 0x0602E010, CD_EXIT, (unsigned long)hook_cdexit },       /* the loader's exits: tray open, reads failing */
};

static void patch(int stock)
{
    int i;

    for (i = 0; i < NPATCH; i++)
        *patch_at[i] = patch_val[stock][i];
    for (i = 0; i < NVLIT; i++)
        ((volatile unsigned long *)0x06020000)[vlit[i]] = stock ? VBLANKS : (unsigned long)&G.vblanks;
    for (i = 0; i < NLIT; i++)
        *(volatile unsigned long *)lit[i][0] = lit[i][stock ? 1 : 2];
    G.edsr_local = G.edsr_game = 2;
}

/* The loader leaves for the CD player after 7 failed reads in a row (0x102); a session retries instead, up to
   CD_RETRIES more since the last run. An open tray (0x101) still leaves: reads need the disc authenticated again. */
#define CD_RETRIES 64
void hook_cdexit(long code)
{
    if (S.armed && code == 0x102 && G.cd_retries < CD_RETRIES) {
        G.cd_retries++;
        S.aux[LS_DROPS]++;
        return;
    }
    ((void (*)(long))CD_EXIT)(code);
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

/* The shared save (a lockstep session): the switchboard leaves the host's save here, and the game's backup RAM
   calls see one internal device holding exactly it. Nothing reaches the real backup RAM. */
#define SAVE_MAGIC 0x53415631       /* "SAV1" */
#define SAVE_MAX   0x574
struct shared_save {
    unsigned long magic;
    unsigned short len, pad;        /* len 0: the host has no save */
    unsigned char dir[36];          /* SBL BupDir: name 12, comment 11, language, date, datasize, blocksize */
    unsigned char data[SAVE_MAX];
};
#define SAVE ((struct shared_save *)0x06003A58)      /* ends at the mailbox */
#define BUP_NON 1
#define BUP_NOT_FOUND 5
typedef long (*bup4)(long, long, long, long);
/* SBL's BUP wrappers, in the order of the hook_bup_* entries below */
enum { B_SELPART, B_FORMAT, B_STAT, B_WRITE, B_READ, B_DELETE, B_DIR, B_SETDATE };
static const unsigned long bup_sbl[8] = {
    0x06053618, 0x06053660, 0x060536A0, 0x060536F0, 0x06053748, 0x06053798, 0x060537E0, 0x060538CC,
};

static int named(const unsigned char *want)
{
    int i;

    if (!SAVE->len)
        return 0;
    for (i = 0; i < 11 && want[i]; i++)
        if (want[i] != SAVE->dir[i])
            return 0;
    return 1;
}

static void copy(volatile unsigned char *d, const volatile unsigned char *s, int n)
{
    while (n--)
        *d++ = *s++;
}

static unsigned long blocks(unsigned long size)      /* no divide: libgcc's would not fit */
{
    unsigned long n = 1;

    for (size += 36; size > 30; size -= 60)
        n++;
    return n;
}

/* Every hook_bup_* entry, with its SBL wrapper's own arguments (a: the device, but for setdate). A write in a session
   lands in the shared copy only: every console then reads back the same bytes. */
long hook_bup(long a, long b, long c, long d, long op)
{
    unsigned long *tb = (unsigned long *)c, size, free;
    const unsigned char *dir = (const unsigned char *)b, *date = SAVE->dir + 24;

    if (!S.seats || SAVE->magic != SAVE_MAGIC)
        return ((bup4)bup_sbl[op])(a, b, c, d);
    if (op == B_SETDATE)                    /* the save's date stamp: the shared save's own, not this console's clock */
        return (unsigned long)date[0] << 24 | (unsigned long)date[1] << 16 | date[2] << 8 | date[3];
    if (a)
        return BUP_NON;
    switch (op) {
    case B_STAT:
        free = 0x1FE - (SAVE->len ? blocks(SAVE->len) : 0);
        tb[0] = 0x8000;
        tb[1] = 0x200;
        tb[2] = 0x40;
        tb[3] = 58 * free - 30;             /* free bytes and the blocks left after `size`, as the BIOS counts */
        tb[4] = free;
        tb[5] = tb[3] > (unsigned long)b ? (tb[3] - b) >> 6 : 0;
        break;
    case B_WRITE:
        size = (unsigned long)dir[28] << 24 | (unsigned long)dir[29] << 16 | dir[30] << 8 | dir[31];
        if (size > SAVE_MAX)
            return 4;
        copy(SAVE->dir, dir, 36);
        copy(SAVE->data, (const unsigned char *)c, (int)size);
        SAVE->len = (unsigned short)size;
        break;
    case B_READ:
    case B_DELETE:
    case B_DIR:
        if (!named(dir))
            return op == B_DIR ? 0 : BUP_NOT_FOUND;
        if (op == B_READ)
            copy((unsigned char *)c, SAVE->data, SAVE->len);
        else if (op == B_DELETE)
            SAVE->len = 0;
        else if (c < 1)
            return -1;
        else {
            copy((unsigned char *)d, SAVE->dir, 36);
            return 1;
        }
    }
    return 0;
}

/* mkfm.py points the save module's SBL calls here: each entry passes its index to hook_bup as a fifth argument. */
__asm__(".text\n"
        ".global _hook_bup_selpart\n.global _hook_bup_format\n.global _hook_bup_stat\n.global _hook_bup_write\n"
        ".global _hook_bup_read\n.global _hook_bup_delete\n.global _hook_bup_dir\n.global _hook_bup_setdate\n"
        "_hook_bup_selpart:\n  bra 1f\n  mov #0,r0\n"
        "_hook_bup_format:\n  bra 1f\n  mov #1,r0\n"
        "_hook_bup_stat:\n  bra 1f\n  mov #2,r0\n"
        "_hook_bup_write:\n  bra 1f\n  mov #3,r0\n"
        "_hook_bup_read:\n  bra 1f\n  mov #4,r0\n"
        "_hook_bup_delete:\n  bra 1f\n  mov #5,r0\n"
        "_hook_bup_dir:\n  bra 1f\n  mov #6,r0\n"
        "_hook_bup_setdate:\n  mov #7,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _hook_bup\n");

/* In place of the main loop's pad update 0x0602F168 (literal 0x06020124), once per main-loop pass. */
void hook_pad(void)
{
    volatile unsigned char *p;
    unsigned short b, prev, slow;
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
        p = PADS + 0x18 * i;
        prev = G.now[i];
        p[0] = 2;
        *(volatile unsigned short *)(p + 6) = prev;
        *(volatile unsigned short *)(p + 2) = b;
        *(volatile unsigned short *)(p + 4) = (prev ^ b) & b;
        G.now[i] = b;
    }
    G.edsr_game = slow & SLOW ? 0 : 2;
    G.cd_retries = 0;
    RNG_NEXT();
    G.vblanks += SYNCH;
    S.run++;
}

/* In place of 0x0602F0AC (port types; zeroes a port that is not a digital pad). */
void hook_types(void)
{
    if (!S.armed)
        PAD_TYPES();
}

/* In place of 0x0602F1B8 (the pad block straight from the records, no edges). */
void hook_padcopy(void)
{
    volatile unsigned char *p;
    int i;

    if (!S.armed) {
        PAD_COPY();
        return;
    }
    for (i = 0; i < PLAYERS; i++) {
        p = PADS + 0x18 * i;
        p[0] = 2;
        p[1] = 0;
        *(volatile unsigned short *)(p + 2) = G.now[i];
        *(volatile unsigned short *)(p + 4) = 0;
        *(volatile unsigned short *)(p + 6) = 0;
    }
}

/* In place of 0x0602F0FC (which ports have a pad). */
void hook_presence(void)
{
    if (!S.armed) {
        PRESENCE();
        return;
    }
    PRESENT[1] = PRESENT[2];
    PRESENT[0] = 0;
    PRESENT[2] = 3;
}

/* In place of the title's init (state table 0x060206AC): a session's lockstep starts here, before which each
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

/* In place of the IP's jmp to 1ST_READ.DAT: zero the RAM the switchboard and the XBAND boot left, as a cold boot
   does, and take START's seed from the mailbox. The stack may be in low RAM (the LOADER's launch). */
void hook_boot(void)
{
    unsigned long *p, *top = (unsigned long *)0x00300000, sp;

    for (p = (unsigned long *)&S; p < (unsigned long *)(&S + 1); p++)
        *p = 0;
    for (p = (unsigned long *)&G; p < (unsigned long *)(&G + 1); p++)
        *p = 0;
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    if (sp >= 0x00200000 && sp < 0x00300000)
        top = (unsigned long *)((sp - 0x400) & ~3UL);
    for (p = (unsigned long *)0x0609DD30; p < (unsigned long *)0x060FFC00; p++)
        *p = 0;
    for (p = (unsigned long *)0x00200000; p < top; p++)
        *p = 0;
    GAME_ENTRY();
}
