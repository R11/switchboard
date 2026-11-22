/* Saturn Bomberman (USA) MK-81070 V1.003: online play from the offline multitap battle (NOTES.md).
 * Wire format and pacing: helper/sbhelper.py (ls_up, ls_down, LsDownParser, LsFeed). */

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
/* Code a session changes (row 0) and restores (row 1): waits on the clock or the CD drive would split the consoles. */
#define NPATCH     9
static const unsigned short *const patch_at[NPATCH] = {
    (const unsigned short *)0x0600B494,     /* the movie player: rts */
    (const unsigned short *)0x0600B496,     /* mov #0,r0 */
    (const unsigned short *)0x06052058,     /* the CD-DA start's poll of the drive: mov #0,r0 (not playing) */
    (const unsigned short *)0x06009F02,     /* the wait for a stream: mov.l @(4,pc),r0 */
    (const unsigned short *)0x06009F04,     /* jmp @r0 */
    (const unsigned short *)0x06009F06,     /* nop, then the literal (STREAM_LIT) */
    (const unsigned short *)0x06052EB6,     /* the title's countdown to the attract demo: nop */
    (const unsigned short *)0x06053078,     /* GAME MODE / OPTION: mov #1,r0 (GAME MODE) */
    (const unsigned short *)0x0605324A,     /* NORMAL / BATTLE / MASTER: mov #2,r0 (BATTLE) */
};
static const unsigned short patch_val[][NPATCH] = {
    { 0x000B, 0xE000, 0xE000, 0xD001, 0x402B, 0x0009, 0x0009, 0xE001, 0xE002 },
    { 0x2FE6, 0x6053, 0xBFB0, 0x2FE6, 0x4F22, 0xDE10, 0x7EFF, 0x420B, 0x420B },
};
#define STREAM_LIT  (*(volatile unsigned long *)0x06009F08)
#define STREAM_OLD  0xA0020009      /* bra, nop */
#define STREAM_BUSY ((int (*)(void))0x06009EDA)
#define SLEEP       ((void (*)(int))0x06006D36)
#define BARRIER     0xFF            /* pads no D-pad can press (helper LS_SYNC, LS_ABSENT) */
#define ABSENT      0xFE

#define UART       ((volatile unsigned char *)0x25895001)    /* 16550, registers 4 bytes apart */
#define QUIRK      (*(volatile unsigned char *)0x2582503D)
#define RBR 0
#define THR 0
#define LSR 20
#define MSR 24

#define SYNC   0xA5
#define STALL  0x80
#define VALID  0x40
#define QN     8                    /* bundles held; the helper never sends one QN or more past our run */

/* Loaded with the file, so 0 at boot; S is not (hook.ld) and start() clears it. */
static unsigned char started __attribute__((section(".data")));

/* Byte fields first: SH-2 reaches them only at displacements 0-15. */
static struct {
    unsigned char seats, local, st, rem, k, c, extra, sync, absent;   /* seats 0: play as the stock disc */
    unsigned char now;              /* this field's pad; local also keeps presses since the last send */
    unsigned short stalls, drops, rx_bad;
    unsigned long run, rx_next, vbin_off;
    unsigned char q[QN][8], last[8], cur[8];
    per_rec recs[12];
    unsigned char ports[4];
} S;

static unsigned char __attribute__((noinline)) rd(int r)
{
    unsigned char v = UART[r];
    QUIRK = 0;
    return v;
}

static unsigned char __attribute__((noinline)) chk(unsigned char a, unsigned char b)
{
    return (unsigned char)(((a << 1) | (a >> 7)) ^ b);
}

static unsigned long mask_irq(void)
{
    unsigned long sr;
    __asm__ volatile("stc sr,%0" : "=r"(sr));
    __asm__ volatile("ldc %0,sr" : : "r"(sr | 0xF0) : "memory");
    return sr;
}

static void restore_irq(unsigned long sr)
{
    __asm__ volatile("ldc %0,sr" : : "r"(sr) : "memory");
}

#ifdef DIAG
/* Bench only: a stall held past about 2 s sends DUMP 4 times, then work RAM high (1 MB) up, raw. */
#define DUMP 0xD6
static void __attribute__((noinline)) dump(void)
{
    const volatile unsigned char *p = (const volatile unsigned char *)0x26000000 - 4;

    do {
        while (!(rd(LSR) & 0x20))
            ;
        UART[THR] = (unsigned long)p < 0x26000000 ? DUMP : *p;
        QUIRK = 0;
    } while ((unsigned long)++p < 0x26100000);
}
#endif

static void rx_byte(unsigned char b)
{
    int i;

    if (S.st == 0) {
        S.st = b == SYNC;
    } else if (S.st == 1) {
        if (b == (unsigned char)S.rx_next && S.rx_next - S.run < QN) {
            S.c = chk(0x5A, b);
            S.st = 2;
        } else if (b != SYNC) {
            S.st = 0;
        }
    } else if (S.st == 2) {
        S.st = 0;
        if (b & S.extra) {
#ifndef DIAG
            S.rx_bad++;
#endif
            return;
        }
        S.rem = b;
        S.c = chk(S.c, b);
        for (i = 0; i < 8; i++)
            S.cur[i] = S.last[i];
        S.k = 0;
        S.st = b ? 3 : 4;
    } else if (S.st == 3) {
        while (!(S.rem & 1)) {
            S.rem >>= 1;
            S.k++;
        }
        S.cur[S.k++] = b;
        S.rem >>= 1;
        S.c = chk(S.c, b);
        if (!S.rem)
            S.st = 4;
    } else {
        S.st = 0;
        if (b != S.c) {
#ifndef DIAG
            S.rx_bad++;
#endif
            return;
        }
        for (i = 0; i < 8; i++)
            S.q[S.rx_next % QN][i] = S.last[i] = S.cur[i];
        S.rx_next++;
    }
}

/* Only ever with interrupts masked, or from the vblank interrupt itself. */
static void rx(void)
{
    int n = 48;
    unsigned char s;
    while (n-- && ((s = rd(LSR)) & 1)) {
#ifndef DIAG
        if (s & 2)
            S.rx_bad++;
#endif
        rx_byte(rd(RBR));
    }
}

static void send_up(unsigned char info)
{
    unsigned char p[5];
    unsigned long sr, v;
    int i;

    switch (S.run & 3) {
    case 0:
        for (v = 0, i = 0; i < 56; i++)
            v += RNG[i];
        v ^= v >> 16;
        v ^= v >> 8;
        break;
    case 1: v = S.stalls; break;
    case 2: v = S.drops; break;
    default: v = S.rx_bad;
    }
    p[0] = SYNC;
    p[1] = (unsigned char)S.run;
    p[2] = S.local;
    p[3] = info | VALID | (v & 0x3F);
    p[4] = chk(chk(chk(0x5A, p[1]), p[2]), p[3]);
    sr = mask_irq();
    for (i = 20000; i && !(rd(LSR) & 0x20); i--)
        ;
    for (i = 0; i < 5; i++) {
        UART[THR] = p[i];
        QUIRK = 0;
    }
    restore_irq(sr);
}

static void hook_streamwait(void);

static void patch(int stock)
{
    int i;

    STREAM_LIT = stock ? STREAM_OLD : (unsigned long)hook_streamwait;
    for (i = 0; i < NPATCH; i++)
        *(volatile unsigned short *)patch_at[i] = patch_val[stock][i];
}

static void start(void)
{
    unsigned long seed = SEED;
    int i, n = (seed >> 8) & 0xFF;

    started = 1;
    SEED = 0;                       /* a warm reset must not find it again */
    for (i = 0; i < (int)sizeof(S); i++)
        ((unsigned char *)&S)[i] = 0;
    if ((seed >> 16) != 0x4C53 || (seed & 0xFF) != 1 || n < 1 || n > 8)
        return;
    S.seats = (unsigned char)n;
    S.vbin_off = VBIN - TICKS;
    patch(0);
    S.extra = 0xFF;
    for (i = 0; i < n; i++) {
        S.extra <<= 1;
        S.recs[i].size = 2;
        S.recs[i].data = 0xFFFF;
    }
    S.ports[0] = S.ports[2] = 0x10;
    S.ports[1] = n < 6 ? n : 6;
    S.ports[3] = n > 6 ? n - 6 : 0;
    while (rd(LSR) & 1)
        (void)rd(RBR);
}

/* With every interrupt masked: the whole game, its interrupt work included, is frozen while this waits. */
static void wait_bundle(void)
{
    unsigned short spins = 0;
#ifdef DIAG
    unsigned char held = 0;
#endif

    S.stalls++;
    send_up(STALL);                         /* earns the helper's budget for this bundle */
    for (;;) {
        rx();
        if (S.rx_next > S.run)
            return;
#ifndef DIAG
        if (!(rd(MSR) & 0x80)) {            /* the call is gone: play on as the stock disc */
            S.seats = 0;
            patch(1);
            return;
        }
#endif
        if (++spins == 0x2000) {            /* about 30 ms of A-bus polls; nothing else counts while masked */
            spins = 0;
            send_up(STALL);
#ifdef DIAG
            if (++held == 64)
                dump();
#endif
        }
    }
}

/* A tick only while the input task sleeps and the scheduler has counted the last one: the game's clocks then count
 * input steps, not fields a console spent still working. */
static int tick_wanted(void)
{
    volatile unsigned char *t = TASKS;
    int i;

    if (TICKS != LAST_TICK || S.sync)
        return 0;
    for (i = 0; i < 18; i++, t += 88)
        if (*(volatile unsigned long *)(t + 20) == INPUT_SP)
            return *(volatile unsigned long *)t > 1;
    return 1;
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
    if (!tick_wanted()) {
        S.drops++;
        TICKS--;                            /* counted when we return */
    }
    VBIN = TICKS + S.vbin_off;
    rx();
    if (S.rx_next <= S.run) {               /* before this field is counted: a stall costs no game time */
        unsigned long sr = mask_irq();
        wait_bundle();
        restore_irq(sr);
    }
    b = *r && (*r)[0].size ? (unsigned char)~((*r)[0].data >> 8) : 0;     /* no read this field: the game */
    S.now = (b & 0xF0) == 0xF0 ? b & 0x3F : b;                           /* still gets every pad */
    S.local |= S.now;
    if ((S.local & 0xF0) == 0xF0)
        S.local &= 0x3F;
    if (S.sync)
        S.local = BARRIER;
    *r = S.recs;
    *p = S.ports;
    return ret;
}

/* Called in place of 0x06029364 by the game's input task, once per game frame (never during loads). */
void hook_step(void)
{
    unsigned long sr;
    int i;
    unsigned char b;

    GAME_STEP();
    if (!S.seats)
        return;
    send_up(0);
    S.local = S.now;
    sr = mask_irq();
    rx();
    if (S.rx_next <= S.run)
        wait_bundle();
    restore_irq(sr);
    if (!S.seats)
        return;
    for (i = 0; i < S.seats; i++) {
        b = S.q[S.run % QN][i];
        if (!S.run && b == ABSENT) {        /* an empty tap port for the whole session */
            S.absent |= 1 << i;
            S.recs[i].id = 0xFF;
            S.recs[i].size = 0;
            S.recs[i].data = 0;
        }
        if (!(S.absent >> i & 1))
            LOGICAL[i] = b == BARRIER ? 0 : (unsigned short)(b << 8);
    }
    S.run++;
}

/* Every console leaves at the same run, however long its own wait took; the clock counts the runs spent here. */
static void barrier(void)
{
    unsigned long sr, k = S.run;
    int i, all;

    S.sync = 1;
    do {
        S.local = BARRIER;
        send_up(0);
        sr = mask_irq();
        rx();
        if (S.rx_next <= S.run)
            wait_bundle();
        restore_irq(sr);
        if (!S.seats)
            break;
        for (all = 1, i = 0; i < S.seats; i++)
            all &= S.q[S.run % QN][i] == BARRIER;
        S.run++;
    } while (!all);
    S.sync = 0;
    S.local = S.now;
    sr = mask_irq();
    TICKS += S.run - k;
    VBIN = TICKS + S.vbin_off;
    restore_irq(sr);
}

/* In place of the game's wait for a CD stream to be ready. */
static void hook_streamwait(void)
{
    while (STREAM_BUSY())
        SLEEP(2);
    if (S.seats)
        barrier();
}
