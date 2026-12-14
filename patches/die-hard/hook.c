/* Die Hard Arcade (USA) MK-81057 V1.001: online co-op from the game's own pad read (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#define PAD_READ   ((void (*)(long))0x060158C8)     /* arg 0: a step's update (edges); 1: the latest pad only */
#define PER_GET    ((long (*)(volatile unsigned char **, volatile unsigned char **))0x0604F114)
#define GAME_ENTRY ((void (*)(void))0x06004000)

#define B(a) (*(volatile unsigned char *)(a))
#define L(a) (*(volatile unsigned long *)(a))
#define STEPS      0x0609FD60                       /* +1 per pass of the frame wait */
#define RNG_STATE  0x060A0840
#define IN_WAIT    0x060CAD0C
#define FIELDS     0x0609FC20
#define FLIPPED    0x0609FC32
#define VBLANK_IN  0x0609FC33
#define SMPC_STAT  0x0609FD3C                       /* -> SMPC status as read at boot; +1 the area code */
#define AREA_US    4
#define HEAP       0x060971B8                       /* set as the main state loop starts, after the boot's loading */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define PLAYERS 2

#define LS_SEATS PLAYERS
#define LS_PADW  2
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in IP code nothing runs after boot */
#define LS_PADLOG
#endif
#define LS_READ2
#include "lsnet.h"
#include "ls_vbl.h"

static volatile unsigned char in_step;  /* the main context is in step(): the vblank-in leaves the UART alone */

/* The vblank-in, before the game's: the second read (the step reads just after the vblank-out). */
void ls_vbl_core(void)
{
    if (S.armed && !in_step)
        ls_vbl_read2();
}

/* Code a session changes (row 0) and restores (row 1). */
#define NPATCH 4
static volatile unsigned short *const patch_at[NPATCH] = {
    (volatile unsigned short *)0x060060BE,  /* PRESS START's countdown to the attract: add #-1 -> add #0 */
    (volatile unsigned short *)0x060061C4,  /* the title menu's countdown, likewise */
    (volatile unsigned short *)0x0600A0E4,  /* the CD prefetch: rts, as when the drive is busy (loads block instead) */
    (volatile unsigned short *)0x0600A0E6,
};
static const unsigned short patch_val[2][NPATCH] = {
    { 0x7300, 0x7200, 0x000B, 0xE004 },
    { 0x73FF, 0x72FF, 0x2FE6, 0x2FD6 },
};

/* bss lies in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned char feeding;
    unsigned short vbo_pad;                             /* this console's port 1, as the last vblank-out read it */
    unsigned long seed;
    volatile unsigned char *per_data, *per_stat;        /* SBL's buffers, as PER_GET hands them back */
    unsigned char fake_stat[4], fake_data[8];           /* both ports as digital pads, active low */
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = L(RNG_STATE) ^ L(STEPS);

    v ^= v >> 16;
    v ^= v >> 8;
    return v ^ v >> 6;
}

static void patch(int stock)
{
    int i;

    for (i = 0; i < NPATCH; i++)
        *patch_at[i] = patch_val[stock][i];
}

static void disarm(void)
{
    S.armed = 0;
    S.seats = 0;
    patch(1);
}

/* Port 1 as a digital pad, active high (R L D U St A C B | R X Y Z L 0 0 0); 0 if not one. */
static unsigned short digital(const volatile unsigned char *stat, const volatile unsigned char *data)
{
    if (!stat || !data || !stat[1] || data[0])
        return 0;
    return (unsigned short)~(data[2] << 8 | data[3]) & 0xFFF8;
}

static void put_port(int i, unsigned short pad)
{
    G.fake_stat[1 + 2 * i] = 1;
    G.fake_data[4 * i] = 0;
    G.fake_data[4 * i + 2] = (unsigned char)~(pad >> 8);
    G.fake_data[4 * i + 3] = (unsigned char)~pad;
}

/* A session's input step, once per pass of the frame wait: the run's bundle goes through the game's own pad read,
   the latest-pad pass then the step's update, as the stock vblank-out does them for a step. */
static void step(void)
{
    unsigned short b;
    int i;

    S.local = G.vbo_pad;
    ls_next();
    if (!S.seats) {
        disarm();
        return;
    }
    if (L(SMPC_STAT))                       /* the game picks its region table by the console's area code */
        B(L(SMPC_STAT) + 1) = AREA_US;
    for (i = 0; i < PLAYERS; i++) {
        b = ls_pad_of(i);
        put_port(i, b == LS_PAD_SYNC || b == LS_PAD_ABSENT ? 0 : b);
    }
    G.feeding = 1;
    PAD_READ(1);
    PAD_READ(0);
    G.feeding = 0;
    LS_SNAP();
    S.run++;
}

static void arm(void);

/* In place of the frame wait 0x06029E24 (its first 12 bytes jump here): the stock wait, then a session's step. */
void hook_wait(void)
{
    unsigned long idle = 0, spin = 0;

    L(IN_WAIT) = 1;
    L(STEPS)++;
    for (;;) {
        while (!B(VBLANK_IN))
            idle++;
        spin = 0;
        while (B(VBLANK_IN) == 1)
            spin++;
        L(0x0609FC28) = spin;
        idle += spin;
        if (B(FLIPPED) == 1)
            break;
    }
    L(0x0609FC24) = idle;
    B(FLIPPED) = 0;
    L(IN_WAIT) = 0;
    L(FIELDS) = 0;
    if (S.seats && !S.armed && L(HEAP))
        arm();
    if (S.armed) {
        ls_vbl_chain(LS_VEC_VBLANK_IN);
        in_step = 1;
        step();
        in_step = 0;
    }
}

/* In place of the vblank-out's call of the pad read: in a session the vblank-out only reads this console's pad. */
void hook_vbo_pad(long latest)
{
    if (!S.armed) {
        PAD_READ(latest);
        return;
    }
    PER_GET(&G.per_data, &G.per_stat);
    G.vbo_pad = digital(G.per_stat, G.per_data);
    ls_leave_watch((G.vbo_pad & LS_LEAVE) == LS_LEAVE);
}

/* In place of the pad read's SBL per-get: while a session's step feeds it, the bundle's two ports. */
long hook_getper(volatile unsigned char **data, volatile unsigned char **stat)
{
    if (!G.feeding)
        return PER_GET(data, stat);
    *data = G.fake_data;
    *stat = G.fake_stat;
    return 0;
}

/* A session's lockstep starts at the main state loop's first frame wait: the boot's loading before it streams for as
   many steps as each console's CD takes. */
static void arm(void)
{
    patch(0);
    L(STEPS) = G.seed >> 16;
    L(RNG_STATE) = G.seed;
    ls_arm();
}

extern unsigned long bss_start[], bss_end[];

static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* In place of the IP's jsr to 0.BIN: zero the RAM the switchboard and the XBAND boot left, as a cold boot does, and
   take START's seed from the mailbox. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    zero((unsigned long *)0x060CB470, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    GAME_ENTRY();
}
