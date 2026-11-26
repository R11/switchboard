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
#define NPATCH     13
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
    (const unsigned short *)0x060522E4,     /* the call before the title's logo fly-in (literal): hook_title */
    (const unsigned short *)0x060522E6,
    (const unsigned short *)0x06052F78,     /* the title loop's edge pointer literal: hook_title_stub */
    (const unsigned short *)0x06052F7A,
};
static const unsigned short patch_val[][NPATCH] = {
    { 0x000B, 0xE000, 0xE000, 0xD001, 0x402B, 0x0009, 0x0009, 0xE001, 0xE002, 0, 0, 0, 0 },
    { 0x2FE6, 0x6053, 0xBFB0, 0x2FE6, 0x4F22, 0xDE10, 0x7EFF, 0x420B, 0x420B, 0x0605, 0x3C60, 0x2600, 0x60B0 },
};
/* The title loop reads its edges through the pointer at 0x06052F78: in a session, jsr to it instead (r4 = edges). */
#define TITLE_READ  ((volatile unsigned short *)0x06052E9C)
static const unsigned short title_read[2][2] = { { 0x440B, 0x0009 }, { 0x6441, 0x644D } };    /* jsr @r4; nop */
#define FLYIN       ((void (*)(void))0x06053C60)
#define P1_EDGES    (*(volatile unsigned short *)0x260060B0)
#define START_BIT   0x08
#define STREAM_LIT  (*(volatile unsigned long *)0x06009F08)
#define STREAM_OLD  0xA0020009      /* bra, nop */
#define STREAM_BUSY ((int (*)(void))0x06009EDA)
#define SLEEP       ((void (*)(int))0x06006D36)
#define BARRIER     0xFF            /* pads no D-pad can press (helper LS_SYNC, LS_ABSENT) */
#define ABSENT      0xFE
#define TAP6        0x10            /* SBL port type: six-player tap */

#define UART       ((volatile unsigned char *)0x25895001)    /* 16550, registers 4 bytes apart */
#define QUIRK      (*(volatile unsigned char *)0x2582503D)
#define RBR 0
#define THR 0
#define LSR 20
#define MSR 24

#define SYNC   0xA5                 /* a bundle (down) */
#define SPAN   0xA7                 /* runs of bundles equal to the last one (down) */
#define UPSYNC 0xA6                 /* our packets once a span of 0 said the helper takes A6 (v2) */
#define RATE   0xA8                 /* the helper sets how often we send (down): A8 | frame | runs (1 or UPK) | chk */
#define UPSYNC3 0xA4                /* our packets once a RATE came (v3): one more byte, LEAD, before the check */
#define NONE   31                   /* LEAD: bundles held at a step, fewest since the last packet (NONE: no step) */
#define EVERY  0x20                 /* LEAD: we send every run */
#define RESET   0xA9                /* the helper: reset the console (a switch or restart) */
#define RESETS  0x40                /* LEAD: we take RESET */
#define STALL  0x80
#define VALID  0x40
#ifdef HARNESS
#define QN     8                    /* harness.py's mailbox needs the room (its feed holds 8 too) */
#else
#define QN     32                   /* bundles held; the helper never sends one QN or more past our run */
#endif
#define UPK    5                    /* an unchanged pad goes up every UPK runs (5: the info kinds take turns; helper LS_UPK) */
#define NP     10                   /* the game's most players: a full tap on port 1, four pads on port 2 */

/* Loaded with the file, so 0 at boot; S is not (hook.ld) and start() clears it. */
static unsigned char started __attribute__((section(".data")));

/* Byte fields first: SH-2 reaches them only at displacements 0-15. */
static struct {
    unsigned char seats, local, st, k, c, extra, extra_hi;      /* seats 0: play as the stock disc */
    unsigned char wait, ready, go;  /* in a stream wait; our stream is ready; every seat said ready */
    unsigned char latch, p1, quiet; /* P1's START not yet seen by the title; P1's last pad; fields since we sent */
    unsigned char now;              /* this field's pad; local also keeps presses since the last send */
    unsigned char up_pad, waited;   /* the pad of the last run we sent; we waited since then */
    unsigned short rem, absent, stalls, drops, rx_bad;
    unsigned long run, rx_next, vbin_off, up_run;
    unsigned char v2;               /* the helper sent a span of 0: send rarely, as A6 (else as an older hook) */
    unsigned char v3, every, rate, lo;  /* a RATE came: A4; it said every run; parsing one; LEAD's count */
    unsigned char q[QN][NP], last[NP], cur[NP];
    per_rec recs[12];
    unsigned char ports[4];
} S;

#ifdef HARNESS
/* harness.py: a RAM mailbox in place of the UART (it finds _mb in hook.sym). Rx head (driver), rx tail, tx head; rx
 * ring +0x10, tx ring +0x90. */
volatile unsigned char mb[0xD0];
#define MB ((volatile unsigned char *)((unsigned long)mb | 0x20000000))
static unsigned char __attribute__((noinline)) rd(int r)
{
    unsigned char v;

    if (r != RBR)
        return r == LSR ? 0x60 | (MB[0] != MB[1]) : 0x80;
    v = MB[0x10 + MB[1]];
    MB[1] = (MB[1] + 1) & 0x7F;
    return v;
}

static void __attribute__((noinline)) wr(unsigned char v)
{
    MB[0x90 + MB[2]] = v;
    MB[2] = (MB[2] + 1) & 0x3F;
}
#else
static unsigned char __attribute__((noinline)) rd(int r)
{
    unsigned char v = UART[r];
    QUIRK = 0;
    return v;
}

static void __attribute__((noinline)) wr(unsigned char v)
{
    UART[THR] = v;
    QUIRK = 0;
}
#endif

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

/* RESET from the helper (a switch or restart): SMPC SYSRES, as the console's own reset; never returns. */
static void __attribute__((noinline, noreturn)) sysres(void)
{
    int i;

    __asm__ volatile("stc sr,r0\n\tor #0xF0,r0\n\tldc r0,sr" : : : "r0", "memory");
    for (i = 400000; i && (*(volatile unsigned char *)0x20100063 & 1); i--)
        ;
    *(volatile unsigned char *)0x20100063 = 1;
    *(volatile unsigned char *)0x2010001F = 0x0D;
    for (;;)
        ;
}

static void rx_byte(unsigned char b)
{
    int i;

    if (S.st == 0 || S.st == 1 || S.st == 6) {
        if (S.st && b == (unsigned char)S.rx_next && S.rx_next - S.run < QN) {
            S.c = chk(0x5A, b);
            S.st = S.st == 1 ? 2 : 7;
        } else {
            S.st = b == SYNC ? 1 : b == SPAN || b == RATE ? 6 : b == RESET ? 9 : 0;
            S.rate = b == RATE;
        }
    } else if (S.st >= 9) {                 /* RESET 52 53 check */
        S.st = b == (S.st == 9 ? 0x52 : S.st == 10 ? 0x53 : 0x9E) ? S.st + 1 : 0;
        if (S.st == 12)
            sysres();
    } else if (S.st == 2 || S.st == 5) {     /* the mask: seats 1-8, then (past 8 seats) a byte for 9-10 */
        if (b & (S.st == 2 ? S.extra : S.extra_hi)) {
            S.st = 0;
#ifndef DIAG
            S.rx_bad++;
#endif
            return;
        }
        S.c = chk(S.c, b);
        if (S.st == 2) {
            S.rem = b;
            if (S.seats > 8) {
                S.st = 5;
                return;
            }
        } else {
            S.rem |= (unsigned short)(b << 8);
        }
        for (i = 0; i < NP; i++)
            S.cur[i] = S.last[i];
        S.k = 0;
        S.st = S.rem ? 3 : 4;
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
    } else if (S.st == 7) {                 /* a span's count */
        S.k = b;
        S.c = chk(S.c, b);
        S.st = 8;
    } else {
        i = S.st;
        S.st = 0;
        if (b != S.c) {
#ifndef DIAG
            S.rx_bad++;
#endif
            return;
        }
        if (i == 4) {
            for (i = 0; i < NP; i++)
                S.q[S.rx_next % QN][i] = S.last[i] = S.cur[i];
            S.rx_next++;
        } else if (S.rate) {
            S.v2 = S.v3 = 1;
            S.every = S.k == 1;
        } else {
            if (!S.k)
                S.v2 = 1;
            for (; S.k && S.rx_next - S.run < QN; S.k--, S.rx_next++)
                for (i = 0; i < NP; i++)
                    S.q[S.rx_next % QN][i] = S.last[i];
        }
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

static void send_pkt(unsigned char run, unsigned char pad, unsigned char info)
{
    unsigned char p[6];
    unsigned long sr;
    int i, n = 5;

    p[0] = S.v3 ? UPSYNC3 : S.v2 ? UPSYNC : SYNC;
    p[1] = run;
    p[2] = pad;
    p[3] = info;
    p[4] = chk(chk(chk(0x5A, p[1]), p[2]), p[3]);
    if (S.v3) {
        i = S.lo | (S.every ? EVERY : 0) | RESETS;
        p[5] = chk(p[4], (unsigned char)i);
        p[4] = (unsigned char)i;
        S.lo = NONE;
        n = 6;
    }
    sr = mask_irq();
    for (i = 20000; i && !(rd(LSR) & 0x20); i--)
        ;
    for (i = 0; i < n; i++)
        wr(p[i]);
    restore_irq(sr);
    S.quiet = 0;
}

static void send_up(unsigned char info)
{
    unsigned long v;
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
    /* A stall in the pad read sends this run's pad before its step: the sync pad if ready, and no state hash. The
     * helper takes a run's first packet only, so a later one for the same run must not change what we think it has. */
    if (S.up_run != S.run) {
        S.up_pad = S.ready ? BARRIER : S.local;
        S.up_run = S.run;
        S.waited = 0;
    }
    send_pkt((unsigned char)S.run, S.ready ? BARRIER : S.local, info & STALL ? info : info | VALID | (v & 0x3F));
}

/* SBL's own records for two six-player taps: a pad, or an empty connector (as SBL reads one). */
static void set_rec(int i, int pad)
{
    S.recs[i].id = pad ? 0x00 : 0xF0;
    S.recs[i].size = pad ? 2 : 0x0F;
    S.recs[i].data = pad ? 0xFFFF : 0;
}

static void hook_streamwait(void);
void hook_title(void);
void hook_title_stub(void);

static void patch(int stock)
{
    int i;
    unsigned long t = (unsigned long)hook_title, e = (unsigned long)hook_title_stub;

    STREAM_LIT = stock ? STREAM_OLD : (unsigned long)hook_streamwait;
    for (i = 0; i < NPATCH; i++)
        *(volatile unsigned short *)patch_at[i] = patch_val[stock][i];
    if (!stock) {
        *(volatile unsigned short *)patch_at[9] = t >> 16;
        *(volatile unsigned short *)patch_at[10] = t;
        *(volatile unsigned short *)patch_at[11] = e >> 16;
        *(volatile unsigned short *)patch_at[12] = e;
    }
    TITLE_READ[0] = title_read[stock][0];
    TITLE_READ[1] = title_read[stock][1];
}

static void start(void)
{
    unsigned long seed = SEED;
    int i, n = (seed >> 8) & 0xFF;

    started = 1;
    SEED = 0;                       /* a warm reset must not find it again */
    for (i = 0; i < (int)sizeof(S); i++)
        ((unsigned char *)&S)[i] = 0;
    if ((seed >> 16) != 0x4C53 || (seed & 0xFF) != 1 || n < 1 || n > NP)
        return;
    S.seats = (unsigned char)n;
    S.vbin_off = VBIN - TICKS;
    S.up_run = ~0UL;
    S.lo = NONE;
    patch(0);
    S.extra = S.extra_hi = 0xFF;
    for (i = 0; i < n; i++) {
        if (i < 8)
            S.extra <<= 1;
        else
            S.extra_hi <<= 1;
    }
    for (i = 0; i < 12; i++)
        set_rec(i, i < n);
    S.ports[0] = S.ports[2] = TAP6;
    S.ports[1] = S.ports[3] = 6;
    while (rd(LSR) & 1)
        (void)rd(RBR);
}

/* With every interrupt masked: the whole game, its interrupt work included, is frozen while this waits. */
static void wait_bundle(void)
{
    unsigned short spins = 0;
    unsigned char reps = 0;
#ifdef DIAG
    unsigned char held = 0;
#endif

    S.stalls++;
    S.lo = 0;
    send_up(STALL);
    S.waited = 1;
    for (;;) {
        rx();
        if (S.rx_next > S.run) {
            if (S.v2)
                send_pkt((unsigned char)S.run, S.up_pad, 0);    /* the bundle came: the helper times its round trip */
            return;
        }
#ifndef DIAG
        if (!(rd(MSR) & 0x80)) {            /* the call is gone: play on as the stock disc */
            S.seats = 0;
            patch(1);
            return;
        }
#endif
        if (++spins == 0x2000) {            /* about 30 ms of A-bus polls; nothing else counts while masked */
            spins = 0;
            if (!S.v2 || !(++reps & 15))    /* v2: a repeat each half second, as every packet queues on a modem line */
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

    return started ? S.seats != 0 : (s >> 16) == 0x4C53 && (s & 0xFF) == 1;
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
    if (++S.quiet >= (S.v2 ? 30 : 8) && S.run >= 2)  /* alive while it loads: an old run the helper ignores */
        send_pkt((unsigned char)(S.run - 2), 0, 0);
    b = *r && (*r)[0].size ? (unsigned char)~((*r)[0].data >> 8) : 0;     /* no read this field: the game */
    S.now = (b & 0xF0) == 0xF0 ? b & 0x3F : b;                           /* still gets every pad */
    S.local |= S.now;
    if ((S.local & 0xF0) == 0xF0)
        S.local &= 0x3F;
    *r = S.recs;
    *p = S.ports;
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
    b = S.ready ? BARRIER : S.local;
    sr = mask_irq();
    rx();
    if (S.rx_next - S.run < S.lo)
        S.lo = S.rx_next - S.run;
    /* the helper plays a run we skip with the pad of the run before it */
    if (!S.v2 || (S.up_run != S.run &&
                  (S.every || !S.run || b != S.up_pad || !(S.run % UPK) || S.waited || S.rx_next <= S.run)))
        send_up(0);
    S.local = S.now;
    if (S.rx_next <= S.run)
        wait_bundle();
    restore_irq(sr);
    if (!S.seats)
        return;
    b = S.q[S.run % QN][0];
    if (b != BARRIER && b != ABSENT) {
        if (b & ~S.p1 & START_BIT)
            S.latch = 1;
        S.p1 = b;
    }
    for (all = 1, i = 0, bit = 1; i < S.seats; i++, bit <<= 1) {
        b = S.q[S.run % QN][i];
        if (!S.run && b == ABSENT) {        /* an empty tap port for the whole session */
            S.absent |= bit;
            set_rec(i, 0);
        }
        if (!(S.absent & bit))
            LOGICAL[i] = b == BARRIER ? 0 : (unsigned short)(b << 8);
        all &= b == BARRIER;
    }
    if (S.wait && all) {
        S.go = 1;
        S.ready = 0;
    }
    S.run++;
}

/* In place of the game's wait for a CD stream to be ready. Every console plays the same runs meanwhile and leaves at
 * the first bundle in which every seat said ready, however long its own drive took. */
static void hook_streamwait(void)
{
    S.wait = 1;
    while (S.seats && !S.go) {
        if (!S.ready && !STREAM_BUSY())
            S.ready = 1;
        SLEEP(2);
    }
    S.wait = S.ready = S.go = 0;
    while (STREAM_BUSY())                   /* a dropped call: the stock wait */
        SLEEP(2);
}

/* In place of the call just before the title and its logo fly-in (which reads START only to skip itself): the title
 * counts P1's STARTs from here. */
void hook_title(void)
{
    S.latch = 0;
    FLYIN();
}

/* The title loop's edges, plus a START P1 pressed since hook_title. */
unsigned long hook_title_poll(void)
{
    unsigned long e = P1_EDGES;

    if (S.latch) {
        S.latch = 0;
        e |= START_BIT << 8;
    }
    return e;
}

/* Called by the title loop with jsr @r4 in place of mov.w @r4,r4: the edges come back in r4. */
__asm__(".text\n"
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
