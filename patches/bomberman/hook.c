/* Saturn Bomberman (USA) MK-81070 V1.003: online play from the offline multitap battle (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

typedef struct {
    unsigned char id, size;
    unsigned short data;            /* active low, as SBL delivers it */
} per_rec;

typedef int (*getper_fn)(per_rec **recs, unsigned char **ports);
#define SBL_GETPER ((getper_fn)0x06098EA4)
#define GAME_STEP  ((void (*)(void))0x06029364)     /* input task: raw pad tables -> the logical set */

#define SEED       (*(volatile unsigned long *)0x06005FFC)   /* START's seed, left by the switchboard (XOS_LOCAL_SEED) */
#define LOGICAL    ((volatile unsigned short *)0x26006070)   /* 12 pads, active high */
#define TICKS      (*(volatile unsigned long *)0x26006038)   /* the vblank pad read's count, the scheduler's clock */
#define LAST_TICK  (*(volatile unsigned long *)0x260BD050)   /* TICKS when the scheduler last counted sleeps down */
#define TASKS      ((volatile unsigned char *)0x260BC190)    /* 18 slots of 88 bytes: sleep count at +0, stack at +20 */
#define VBIN       (*(volatile unsigned long *)0x26006034)   /* the vblank-in count, many game timers' clock */
#define INPUT_SP   0x060BD064       /* the input task's stack: finds its slot */

#define RNG        ((const unsigned long *)0x060BF4F4)       /* index, then 55 words */
#define BATTLE_STEP (*(volatile unsigned short *)0x060C0630) /* counts the battle's steps */
#define BATTLE_CLK  (*(volatile unsigned short *)0x060C1002)
#define STM_STATE   (*(volatile unsigned char *)0x060B2E84)   /* the stream task's state: differs by drive, a hint */
/* Code a session changes: waits on the clock or the CD drive would split the consoles. */
#define NPATCH     10
static const unsigned short *const patch_at[NPATCH] = {
    (const unsigned short *)0x0600B494,     /* the movie player: mov.l @(MOVIE_LIT),r0; jmp @r0; nop */
    (const unsigned short *)0x0600B496,
    (const unsigned short *)0x0600B498,
    (const unsigned short *)0x06052058,     /* the CD-DA start's poll of the drive: mov #0,r0 (not playing) */
    (const unsigned short *)0x06009F02,     /* the wait for a stream: mov.l @(4,pc),r0 */
    (const unsigned short *)0x06009F04,     /* jmp @r0 */
    (const unsigned short *)0x06009F06,     /* nop, then the literal (STREAM_LIT) */
    (const unsigned short *)0x06052EB6,     /* the title's countdown to the attract demo: nop */
    (const unsigned short *)0x060071EE,     /* the vblank pad read's A+B+C+Start reset (literal): an rts */
    (const unsigned short *)0x0600627C,     /* the main loop's A+B+C+Start soft reset: tst r0,r0 -> sett */
};
static const unsigned short patch_val[NPATCH] = { 0xD034, 0x402B, 0x0009, 0xE000, 0xD001, 0x402B, 0x0009, 0x0009, 0x9380, 0x0018 };
/* Literals a session points at the hook: the call before the title's logo fly-in, the title loop's edge pointer, the
   game's BUP_Init vector. */
#define LIT_FLYIN   (*(volatile unsigned long *)0x060522E4)
#define LIT_EDGES   (*(volatile unsigned long *)0x06052F78)
#define LIT_BUPINIT (*(volatile unsigned long *)0x060390CC)
#define MOVIE_LIT   (*(volatile unsigned long *)0x0600B568)  /* the player's held-pad pointer; only 0x0600B498 reads it */
/* The title loop reads its edges through the pointer at 0x06052F78: in a session, jsr to it instead (r4 = edges). */
#define TITLE_READ  ((volatile unsigned long *)0x06052E9C)
#define TITLE_JSR   0x440B0009      /* jsr @r4; nop */
#define FLYIN       ((void (*)(void))0x06053C60)
#define P1_EDGES    (*(volatile unsigned short *)0x260060B0)
#define START_BIT   0x08
#define STREAM_LIT  (*(volatile unsigned long *)0x06009F08)
#define STREAM_BUSY ((int (*)(void))0x06009EDA)
#define STM_HANDLE  (*(volatile unsigned long *)0x060BF4E4)
#define STM_SERVER  ((void (*)(unsigned long))0x060A476C)
#define STM_STATUS  ((int (*)(unsigned long))0x060A4AF4)
#define STM_FINISH  ((void (*)(void))0x06009F4C)            /* stop, close, state 0 */
#define SLEEP       ((void (*)(int))0x06006D36)
#define TAP6        0x10            /* SBL port type: six-player tap */
#define NP          10              /* the game's most players: a full tap on port 1, four pads on port 2 */

#define LS_SEATS NP
#define LS_PADW  1
#define LS_TX_MASKED
#define LS_KEEPALIVE
#define LS_EARLY_WAIT
#define LS_SENDS_SYNC
#define LS_DROP_RESETS              /* the call lost in a wait: SMPC SYSRES, not a game nobody else plays */
#define LS_FREEZE                   /* hook_getper counts no tick while hook_step holds (ls_hold) */
#define LS_PARTS                    /* the RNG alone cannot see a console out of step: the clocks are parts 1-2 */
#define LS_PROBE (*(volatile unsigned char *)0x260C122C)    /* Which Mode?'s cursor (rig/lagbench.py); PROBE=1 only */
#ifdef HARNESS
volatile unsigned char mb[0xD0] __attribute__((aligned(4)));    /* harness.py's mailbox: it finds _mb in hook.sym */
#define LS_MB    ((unsigned long)mb | 0x20000000)
#define LS_QN    8                  /* harness.py's feed holds 8 too */
#endif
#include "lsnet.h"

/* .text2 is written by mkbomb.py into 0KRNL.BIN's network-mode code (0x060295F4), dead in a local game. */
#define T2 __attribute__((section(".text2"), noinline))

/* Loaded with the file, so 0 at boot; the bss is not (hook.ld) and start() clears it. */
static unsigned char started __attribute__((section(".data")));

static struct {
    unsigned char wait, ready, go;  /* in a stream or movie-end wait; our side is ready; every seat said ready */
    unsigned char latch, p1;        /* P1's START not yet seen by the title; P1's last pad */
    unsigned char now, local;       /* this field's pad; presses since the last send */
    unsigned short absent;          /* seats whose tap port is empty for the session */
    unsigned short skipw;           /* every seat's buttons since the movie began: the player's skip test reads it */
    unsigned char movie;            /* in the movie player: a field steps only once its bundle is in, never waits */
    unsigned long vbin_off;
    per_rec recs[12];
    unsigned char ports[4];
    unsigned short bup[6];          /* where BUP_Init reports this console's devices in a session: never the game */
    unsigned char save;             /* the session plays its backup RAM against SAVE */
    unsigned long real;             /* the BIOS's BUP table from the last BUP_Init */
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = 0;
    int i;

    for (i = 0; i < 56; i++)
        v += RNG[i];
    v ^= v >> 16;
    return v ^ v >> 8;
}

static unsigned long ls_part(int p)
{
    return p == 1 ? BATTLE_CLK : p == 2 ? BATTLE_STEP : STM_STATE;
}

/* SBL's own records for two six-player taps: a pad, or an empty connector (as SBL reads one). */
static void set_rec(int i, int pad)
{
    G.recs[i].id = pad ? 0x00 : 0xF0;
    G.recs[i].size = pad ? 2 : 0x0F;
    G.recs[i].data = pad ? 0xFFFF : 0;
}

static void hook_streamwait(void);
void hook_movie(long file, long mask);
extern void (*const hook_bup_init_ptr)(long, long, unsigned short *);
void hook_title(void);
void hook_title_stub(void);

/* What the stream task does each pass (0x060098D8): the hold must not starve the stream it waits for. Done as
   STREAM_BUSY says (status 5, finished as the task would, or -1). */
static int stream_done(void)
{
    int s = STM_STATUS(STM_HANDLE);

    if (s == 5)
        STM_FINISH();                       /* only while the task's state is 2 */
    else if (s != -1)
        STM_SERVER(STM_HANDLE);
    return s == 5 || s == -1;
}

/* The session's save, left by the switchboard in the IP's tail (own: this console is the host, whose save it is). */
#define SAVE_MAGIC 0x53415631       /* "SAV1" */
#define SAVE_MAX   12
struct shared_save {
    unsigned long magic;
    unsigned short len, own;
    unsigned char dir[36];          /* SBL BupDir: name 12, comment 11, language, date, datasize, blocksize */
    unsigned char data[SAVE_MAX];
};
#define SAVE ((struct shared_save *)0x06002EB0)
#define BUP_TBL (*(volatile unsigned long *)0x06000354)
#define BIOS_BUP_INIT (*(void (**)(long, long, unsigned short *))0x06000358)
#define BUP_NOT_FOUND 5
enum { B_STAT = 3, B_WRITE, B_READ, B_DELETE, B_DIR };
typedef long (*bup4)(long, long, long, long);
/* BUP_Stat of a 32 KB internal device with 0x1F0 blocks free, as the BIOS counts; datanum for the game's largest file */
static const unsigned long BUP_STAT[6] = { 0x8000, 0x200, 0x40, 58 * 0x1F0 - 30, 0x1F0, (58 * 0x1F0 - 30 - 0x2A0) >> 6 };

/* A host with no online save yet: Normal Game slots at stages 3-1, 4-1 and 5-1 (mkbomb.py renames the files). */
static const unsigned char DEFAULT_NAME[11] = "BOMBERSO_01";      /* the rest of the BupDir stays 0 */
static const unsigned char DEFAULT_DATA[SAVE_MAX] = { 2, 0, 3, 0, 4, 0, 0x09, 0x07, 0x00, 0xFA, 4, 0 };

static void copy(volatile unsigned char *d, const volatile unsigned char *s, int n)
{
    while (n--)
        *d++ = *s++;
}

static int named(const unsigned char *want)
{
    int i;

    for (i = 0; i < 11; i++)
        if (want[i] != SAVE->dir[i])
            return 0;
    return 1;
}

extern const unsigned long bup_fake[11];

/* BUP Stat, Write, Read, Delete and Dir in a session (bup_fake). Every console sees the same device and bytes; only
   the host's console also writes the shared file to its own backup RAM, and nothing else is written anywhere. */
long hook_bup(long dev __attribute__((unused)), long b, long c, long d, long op)
{
    unsigned long *tb = (unsigned long *)c;
    const unsigned char *dir = (const unsigned char *)b;
    int i;

    if (op == B_STAT) {
        for (i = 0; i < 6; i++)
            tb[i] = BUP_STAT[i];
        return 0;
    }
    if (!named(dir))                        /* another file: kept by nobody, and none found */
        return op == B_READ ? BUP_NOT_FOUND : 0;
    if (op == B_WRITE) {                    /* the game writes this file at SAVE_MAX bytes */
        copy(SAVE->dir, dir, 36);
        copy(SAVE->data, (const unsigned char *)c, SAVE_MAX);
        if (SAVE->own) {                    /* its result is not the game's: every console answers 0 */
            BUP_TBL = G.real;
            ((bup4)((unsigned long *)G.real)[B_WRITE])(0, b, c, d);
            BUP_TBL = (unsigned long)bup_fake;
        }
    } else if (op == B_READ)
        copy((unsigned char *)c, SAVE->data, SAVE_MAX);
    else if (op == B_DIR) {
        if (c < 1)                          /* BIOS: -(files found) when the table cannot hold them */
            return -1;
        copy((unsigned char *)d, SAVE->dir, 36);
        return 1;
    }
    return 0;
}

/* The BIOS table's 11 entries: SelPart, Format, Verify and GetDate answer 0; SetDate the shared save's date stamp. */
__asm__(".text\n"
        ".global _bup_fake\n"
        "_bup_zero: rts\n mov #0,r0\n"
        "_bup_date: mov.l 3f,r0\n rts\n mov.l @r0,r0\n"
        "_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n_bup_e5: bra 1f\n mov #5,r0\n"
        "_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: mov #7,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _hook_bup\n3: .long 0x06002ED0\n"
        "_bup_fake: .long _bup_zero,_bup_zero,_bup_zero,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_zero,_bup_zero,"
        "_bup_date\n");

/* In place of BUP_Init (the game reads the vector through its literal 0x060390CC): the console's own devices are
   reported to G.bup only; with a session save, the game's list shows one internal device and the table is ours. */
static void hook_bup_init(long lib, long work, unsigned short *cfg)
{
    BIOS_BUP_INIT(lib, work, G.bup);
    G.real = BUP_TBL;
    if (G.save) {
        BUP_TBL = (unsigned long)bup_fake;
        cfg[0] = cfg[1] = 1;
    }
}
void (*const hook_bup_init_ptr)(long, long, unsigned short *) = hook_bup_init;

/* Long words a session changes: where, and the value. */
static const unsigned long lit_patch[6][2] = {
    { (unsigned long)&STREAM_LIT, (unsigned long)hook_streamwait },
    { (unsigned long)&LIT_FLYIN, (unsigned long)hook_title },
    { (unsigned long)&LIT_EDGES, (unsigned long)hook_title_stub },
    { (unsigned long)&LIT_BUPINIT, (unsigned long)&hook_bup_init_ptr },
    { (unsigned long)TITLE_READ, TITLE_JSR },
    { (unsigned long)&MOVIE_LIT, (unsigned long)hook_movie },
};

static void patch(void)
{
    int i;

#pragma GCC unroll 1
    for (i = 0; i < NPATCH; i++)
        *(volatile unsigned short *)patch_at[i] = patch_val[i];
#pragma GCC unroll 1
    for (i = 0; i < 6; i++)
        *(volatile unsigned long *)lit_patch[i][0] = lit_patch[i][1];
}

static void start(void)
{
    unsigned long seed = SEED;
    unsigned long *p;
    int i;

    started = 1;
    SEED = 0;                       /* a warm reset must not find it again */
    for (p = (unsigned long *)&S; p < (unsigned long *)(&S + 1); p++)
        *p = 0;
    for (p = (unsigned long *)&G; p < (unsigned long *)(&G + 1); p++)
        *p = 0;
#ifdef HARNESS
    for (p = (unsigned long *)mb; p < (unsigned long *)(mb + sizeof(mb)); p++)
        *p = 0;
#endif
    if (!ls_take_seed(seed))
        return;
    if (SAVE->magic == SAVE_MAGIC) {
        SAVE->magic = 0;            /* a later launch without a save must not find this one */
        G.save = 1;
        if (!SAVE->len) {                   /* the host has no online save yet */
            copy(SAVE->dir, DEFAULT_NAME, 11);
            copy(SAVE->data, DEFAULT_DATA, SAVE_MAX);
        }
    }
    G.vbin_off = VBIN - TICKS;
    patch();
    for (i = 0; i < 12; i++)
        set_rec(i, i < S.seats);
    G.ports[0] = G.ports[2] = TAP6;
    G.ports[1] = G.ports[3] = 6;
    ls_arm();
}

/* A tick only while the input task sleeps and the scheduler has counted the last one: the game's clocks then count
 * input steps, not fields a console spent still working. */
static int tick_wanted(void)
{
    volatile unsigned char *t = TASKS;
    int i;

    if (TICKS != LAST_TICK)
        return 0;
    for (i = 0; i < 18; i++, t += 88)
        if (*(volatile unsigned long *)(t + 20) == INPUT_SP)
            return *(volatile unsigned long *)t > 1;
    return 1;
}

/* H2HLIBUS's modem power cycle (SMPC NETLINKOFF, NETLINKON) and UART init (28800 bps) end a session's call: the game's
 * library init runs both, so in a session they do nothing. */
#define LIB_POWER_CYCLE ((void (*)(void))0x060038C4)
#define LIB_UART_INIT   ((void (*)(void))0x06004880)

static int in_session(void)
{
    unsigned long s = SEED;

    return started ? S.seats != 0 : ls_seed_seats(s) != 0;
}

void hook_power_cycle(void)
{
    if (!in_session())
        LIB_POWER_CYCLE();
}

void hook_uart_init(void)
{
    if (!in_session())
        LIB_UART_INIT();
}

/* Called in place of SBL's per-get from the game's vblank-out pad read (0x06007454). */
int hook_getper(per_rec **r, unsigned char **p)
{
    int ret = SBL_GETPER(r, p);
    unsigned char b;

    if (!started)
        start();
    if (!S.seats)
        return ret;
    ls_rx();
    if (ls_waiting() || !tick_wanted() || (G.movie && !ls_have())) {
        S.aux[LS_DROPS]++;
        TICKS--;                            /* counted when we return */
    }
    VBIN = TICKS + G.vbin_off;
    if (!ls_have() && !G.movie) {           /* before this field is counted: a stall costs no game time */
        unsigned long sr = ls_mask_irq();
        S.local = G.ready ? LS_PAD_SYNC : G.local;     /* this run's pad, before its step */
        ls_wait();                          /* only masked: the game, interrupt work included, is frozen */
        ls_unmask_irq(sr);
    }
    ls_keepalive();                         /* alive while it loads */
    b = *r && (*r)[0].size ? (unsigned char)~((*r)[0].data >> 8) : 0;     /* no read this field: the game */
    G.now = (b & 0xF0) == 0xF0 ? b & 0x3F : b;                           /* still gets every pad */
    ls_leave_watch((b & LS_LEAVE) == LS_LEAVE);
    G.local |= G.now;
    if ((G.local & 0xF0) == 0xF0)
        G.local &= 0x3F;
    *r = G.recs;
    *p = G.ports;
    return ret;
}

/* Called in place of 0x06029364 by the game's input task, once per game frame (never during loads). */
void hook_step(void)
{
    unsigned long sr;
    int i, all;
    unsigned short bit;
    unsigned char b;

    GAME_STEP();
    if (!S.seats)
        return;
    sr = ls_mask_irq();
    S.local = G.ready ? LS_PAD_SYNC : G.local;
    ls_poll();
    ls_offer();                             /* the helper plays a run we skip with the pad of the run before it */
    G.local = G.now;
    if (!ls_have())
        ls_wait();                          /* a lost call resets the console there (LS_DROP_RESETS) */
    ls_unmask_irq(sr);
    if (!S.seats)
        return;
    b = ls_pad_of(0);
    if (b != LS_PAD_SYNC && b != LS_PAD_ABSENT) {
        if (b & ~G.p1 & START_BIT)
            G.latch = 1;
        G.p1 = b;
    }
    for (all = 1, i = 0, bit = 1; i < S.seats; i++, bit <<= 1) {
        b = ls_pad_of(i);
        if (!S.run && b == LS_PAD_ABSENT) { /* an empty tap port for the whole session */
            G.absent |= bit;
            set_rec(i, 0);
        }
        if (!(G.absent & bit))
            G.skipw |= LOGICAL[i] = b == LS_PAD_SYNC ? 0 : (unsigned short)(b << 8);
        all &= b == LS_PAD_SYNC;
    }
    if (G.wait && all && !G.go) {
        if (!G.ready)
            ls_hold(stream_done);           /* released before our own stream is done (a late watcher) */
        G.go = 1;
        G.ready = 0;
    }
    S.run++;
}

/* In place of the game's wait for a CD stream to be ready. Every console plays the same runs meanwhile and leaves at
 * the first bundle in which every seat said ready, however long its own drive took. */
static void hook_streamwait(void)
{
    G.wait = 1;
    while (S.seats && !G.go) {
        if (!G.ready && !STREAM_BUSY())
            G.ready = 1;
        SLEEP(2);
    }
    G.wait = G.ready = G.go = 0;
    while (STREAM_BUSY())                   /* a dropped call: the stock wait */
        SLEEP(2);
}

/* The movie player past its first two instructions, with its skip test on G.skipw. */
void movie_body(long file, long mask, volatile unsigned short *skip);
__asm__(".section .text2,\"ax\"\n"
        "_movie_body:\n"
        "  mov.l r14,@-r15\n"
        "  mov r5,r0\n"
        "  mov.l 1f,r1\n"
        "  jmp @r1\n"
        "  mov r6,r3\n"
        "  .align 2\n"
        "1: .long 0x0600B49A\n");

/* In place of the movie player: it plays at its own pace, stepping each run whose bundle is in, and any seat's
 * button skips it on every console; then the stream wait holds every console until the slowest one's movie ended. */
T2 void hook_movie(long file, long mask)
{
    G.skipw = 0;
    G.movie = 1;
    movie_body(file, mask, &G.skipw);
    G.movie = 0;
    hook_streamwait();
}

/* In place of the call just before the title and its logo fly-in (which reads START only to skip itself): the title
 * counts P1's STARTs from here. */
T2 void hook_title(void)
{
    G.latch = 0;
    FLYIN();
}

/* The title loop's edges, plus a START P1 pressed since hook_title. */
T2 unsigned long hook_title_poll(void)
{
    unsigned long e = P1_EDGES;

    if (G.latch) {
        G.latch = 0;
        e |= START_BIT << 8;
    }
    return e;
}

/* Called by the title loop with jsr @r4 in place of mov.w @r4,r4: the edges come back in r4. */
__asm__(".section .text2,\"ax\"\n"
        ".global _hook_title_stub\n"
        "_hook_title_stub:\n"
        "  sts.l pr,@-r15\n"
        "  mov.l 1f,r0\n"
        "  jsr @r0\n"
        "  nop\n"
        "  lds.l @r15+,pr\n"
        "  rts\n"
        "  mov r0,r4\n"
        "  .align 2\n"
        "1: .long _hook_title_poll\n");
