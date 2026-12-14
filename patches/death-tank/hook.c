/* Death Tank Zwei (DUKE/BONUS.BIN, Duke Nukem 3D (USA) V1.018): 2-7 players online from the game's own pad read
 * (NOTES.md). The lockstep transport is patches/common/lsnet.h. */

#define PAD_READ   ((void (*)(void))0x06004020)     /* the vblank-out's pad read: SBL per-get -> 0x0603D9F4 */
#define PER_GET    ((long (*)(volatile unsigned char **, volatile unsigned char **))0x06026910)
#define GAME_ENTRY ((void (*)(void))0x06004000)
#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define B(a) (*(volatile unsigned char *)(a))
#define L(a) (*(volatile unsigned long *)(a))
#define FPS        0x060354D4                       /* fields per frame; 0: the frame wait does not wait */
#define FRAME_REQ  0x060354DC                       /* the vblank-in clears it once the frame is taken */
#define FRAME_BUSY 0x060354E0
#define RNG_INDEX  0x06031F3C                       /* rand() is entry RNG_INDEX of a 4096-word table; never seeded */
#define PAD_HIST   ((volatile unsigned short *)0x0603DBD4)    /* the pad read's last 16 ANDs of every pad */
#define PAD_HIST_I 0x060E5AC4
#define PAD_ANY    0x0603CC5C
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define PLAYERS 7
#define TAP     6                   /* connectors per six-player tap; seats 1-6 on port 1, 7 on port 2 */

#define LS_SEATS PLAYERS
#define LS_PADW  2
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in IP code nothing runs after boot */
#define LS_PADLOG
#endif
#define LS_READ2
#include "lsnet.h"

static volatile unsigned char in_step;  /* the main context is in step(): the vblank-out leaves the UART alone */

/* bss lies in the IP's security code (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned char feeding, ready;                       /* ready: the boot's loads are done */
    unsigned short vbo_pad, vbo_held;                   /* port 1 since the last step (any field), and as last read */
    unsigned long seed;
    volatile unsigned char *per_data, *per_stat;        /* SBL's buffers, as PER_GET hands them back */
    unsigned char fake_stat[4], fake_data[2 * TAP * 4]; /* two six-player taps, active low */
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = L(RNG_INDEX);

    return v ^ v >> 6;
}

/* A digital pad as SBL hands it (active low) -> R L D U St A C B | R X Y Z L 0 0 0, active high; 0 if not one. */
static unsigned short digital(const volatile unsigned char *stat, const volatile unsigned char *data)
{
    if (!stat || !data || !stat[1] || (data[0] && data[0] != 0x10))
        return 0;
    return (unsigned short)~(data[2] << 8 | data[3]) & 0xFFF8;
}

/* Two six-player taps: seat k on connector k of port 1 (k < 6) or connector k - 6 of port 2; seats past the room's
   count are empty connectors. */
static void fill_ports(void)
{
    unsigned short b;
    int i;

    G.fake_stat[0] = G.fake_stat[2] = 0x10;
    G.fake_stat[1] = G.fake_stat[3] = TAP;
    for (i = 0; i < 2 * TAP; i++) {
        volatile unsigned char *r = G.fake_data + 4 * i;
        if (i >= S.seats) {
            r[0] = 0xF0;
            r[1] = 0x0F;
            r[2] = r[3] = 0;
            continue;
        }
        b = ls_pad_of(i);
        if (b == LS_PAD_SYNC || b == LS_PAD_ABSENT)
            b = 0;
        r[0] = 0;
        r[1] = 2;
        r[2] = (unsigned char)~(b >> 8);
        r[3] = (unsigned char)~b;
    }
}

static void disarm(void)
{
    S.armed = 0;
    S.seats = 0;
}

/* A session's input step, once per frame wait: the run's bundle goes through the game's own pad read. */
static void step(void)
{
    S.local = G.vbo_pad;
    G.vbo_pad = G.vbo_held;
    ls_next();
    if (!S.seats) {
        disarm();
        return;
    }
    fill_ports();
    G.feeding = 1;
    PAD_READ();
    G.feeding = 0;
    LS_SNAP();
    S.run++;
}

static void arm(void)
{
    int i;

    for (i = 0; i < 16; i++)                /* filled by the vblank-out for as many fields as each console booted in */
        PAD_HIST[i] = 0xFFFF;
    B(PAD_HIST_I) = 0;
    *(volatile unsigned short *)PAD_ANY = 0xFFFF;
    L(RNG_INDEX) = G.seed & 0xFFF;
    ls_arm();
}

/* In place of the frame wait 0x06025DD0 (its first 12 bytes jump here): the stock wait, then a session's step. */
void hook_wait(void)
{
    if (L(FPS)) {
        L(FRAME_REQ) = 1;
        while (L(FRAME_REQ))
            ;
        while (L(FRAME_BUSY))
            ;
    }
    if (S.seats && !S.armed && G.ready)
        arm();
    if (S.armed) {
        in_step = 1;
        step();
        in_step = 0;
    }
}

/* In place of main's call of the title (0x06018DFC): lockstep starts at the title's first frame wait. */
void hook_title(void)
{
    G.ready = 1;
    ((void (*)(void))0x06018DFC)();
}

/* In place of the title's CD status read: it takes START only once the drive has said PAUSE (CD time). */
long hook_title_cd(void)
{
    return S.armed ? 1 : ((long (*)(void))0x060175F8)();
}

/* In place of the vblank-out's call of the pad read: in a session the vblank-out reads only this console's port 1, and the
   FIFO (LS_READ2). */
void hook_vbo(void)
{
    if (!S.armed) {
        PAD_READ();
        return;
    }
    PER_GET(&G.per_data, &G.per_stat);
    if (G.per_data) {
        G.vbo_held = digital(G.per_stat, G.per_data);
        G.vbo_pad |= G.vbo_held;
    }
    ls_leave_watch((G.vbo_held & LS_LEAVE) == LS_LEAVE);
    if (!in_step)
        ls_read2();                         /* the step reads just after the vblank-in */
}

/* In place of the pad read's SBL per-get: while a session's step feeds it, the bundle's taps. */
long hook_getper(volatile unsigned char **data, volatile unsigned char **stat)
{
    if (!G.feeding)
        return PER_GET(data, stat);
    *data = G.fake_data;
    *stat = G.fake_stat;
    return 0;
}

/* The session's save (patches/common/lssave.h): the switchboard leaves the host's here (mkdisc --save), above
   everything the game uses (its bss ends 0x060E5AC8), and the game's BUP calls reach ls_bup through bup_fake. */
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x060FE000
#define LS_SAVE_MAX  0xC80
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"

extern const unsigned long bup_fake[11];

/* The BIOS's table (*0x06000354), entries 0-10, each passing its index to ls_bup as a fifth argument. */
__asm__(".text\n"
        "_bup_e0: rts\n mov #0,r0\n"
        "_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n_bup_e5: bra 1f\n mov #5,r0\n"
        "_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: bra 1f\n mov #7,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _ls_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e0,_bup_e0,_bup_e0,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e0,_bup_e0,_bup_e10\n");

unsigned long hook_bup_tbl;                 /* the game's literals for 0x06000354 point here: set by every init */

/* In place of BUP_Init (the game's literals for 0x06000358 point at hook_bup_init_ptr). The BIOS's own runs in a
   session too: its table serves the host's write-back. */
static void hook_bup_init(long lib, long work, long cfg)
{
    BIOS_BUP_INIT(lib, work, cfg);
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

/* In place of the IP's jmp to BONUS.BIN: zero the RAM the switchboard and the XBAND boot left, as a cold boot does
   (the game clears only its bss), and take START's seed from the mailbox. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    zero((unsigned long *)0x060E5AC8, (unsigned long *)LS_SAVE, sp);
    zero((unsigned long *)0x060FF000, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    if (!S.seats || LS_SAVE->len > LS_SAVE_MAX)
        LS_SAVE->magic = 0;
    GAME_ENTRY();
}
