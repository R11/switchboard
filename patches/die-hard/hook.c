/* Die Hard Arcade (USA) MK-81057 V1.001: online co-op from the game's own pad read (NOTES.md).
 * Wire format and pacing: helper/sbhelper.py (ls_up, ls_down, LsDownParser, LsFeed), wire 2 (16-bit pads). */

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

#define UART       ((volatile unsigned char *)0x25895001)      /* 16550, registers 4 bytes apart */
#define QUIRK      (*(volatile unsigned char *)0x2582503D)
#define RBR 0
#define THR 0
#define LSR 20
#define MSR 24

#define STALLS  1                   /* S.aux, sent in turn after the desync hash (helper LS_AUX) */
#define DROPS   2
#define RX_BAD  3
#define SYNC    0xA5                /* a bundle (down), our packets before a span of 0 (v1) */
#define SPAN    0xA7                /* bundles equal to the last one (down) */
#define RATE    0xA8                /* how often we send (down): A8 | frame | runs (1 or UPK) | chk */
#define UPSYNC  0xA6                /* our packets once a span of 0 came (v2) */
#define UPSYNC3 0xA4                /* ... once a RATE came (v3): LEAD before the check */
#define NONE    31                  /* LEAD: fewest bundles held at a step since our last packet (NONE: no step) */
#define EVERY   0x20                /* LEAD: we send every run */
#define RESET   0xA9                /* the helper: reset the console (a switch or restart) */
#define RESETS  0x40                /* LEAD: we take RESET */
#define STALL   0x80
#define VALID   0x40
#define QN      32                  /* bundles held; the helper never sends one QN or more past our run */
#define UPK     5                   /* an unchanged pad goes up every UPK runs (helper LS_UPK) */
#define PLAYERS 2
#define LS_SYNC   0xFFFF            /* helper LS_SYNC / LS_ABSENT: no pad can send them (the low 3 bits are 0) */
#define LS_ABSENT 0xFFFE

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

/* bss lies in the IP's security code (hook.ld), zeroed by hook_boot. Byte fields first: SH-2 reaches bytes only at
   displacements 0-15. */
static struct {
    unsigned long run;                                  /* first: rig scripts read it (and armed) */
    unsigned char seats, armed, st, rem, k, c, extra, feeding;
    unsigned char v2, v3, every, rate, lo, upk, waited; /* upk: run % UPK; waited: since our last packet */
    unsigned short aux[4], local, up_pad;               /* aux: the counts sent in turn, [0] unused */
    unsigned long rx_next, seed, up_run;                /* up_run: the last run whose pad went up */
    unsigned short q[QN][PLAYERS], last[PLAYERS], cur[PLAYERS];
    unsigned short vbo_pad;                             /* this console's port 1, as the last vblank-out read it */
    volatile unsigned char *per_data, *per_stat;        /* SBL's buffers, as PER_GET hands them back */
    unsigned char fake_stat[4], fake_data[8];           /* both ports as digital pads, active low */
} S;

#ifdef HARNESS
/* rig/lsharness.py: a RAM mailbox in place of the UART, in IP code nothing runs after boot. Rx head (driver), rx tail,
   tx head; rx ring +0x10, tx ring +0x90. */
#define MB ((volatile unsigned char *)0x26002800)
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
#define PADLOG(run, pad) (((volatile unsigned short *)(MB + 0xD0))[(run) & 63] = (pad))     /* the pad each run took */
#define SNAP() do { if (MB[0x151]) { MB[0x150] = 1; while (MB[0x150]) ; } } while (0)   /* held for the harness's hash */
#else
#define SNAP()
#define PADLOG(run, pad)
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

/* A bundle: A5 | frame & FF | mask of changed seats | each changed pad, high byte first | chk. A span: A7 | frame | n |
   chk, n bundles equal to the last one (n 0: the helper takes A6). */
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
    } else if (S.st == 2) {
        S.st = 0;
        if (b & S.extra) {
            S.aux[RX_BAD]++;
            return;
        }
        S.rem = b;
        S.c = chk(S.c, b);
        for (i = 0; i < PLAYERS; i++)
            S.cur[i] = S.last[i];
        S.k = 0;
        S.st = b ? 3 : 5;
    } else if (S.st == 3 || S.st == 4) {
        while (!(S.rem & 1)) {
            S.rem >>= 1;
            S.k++;
        }
        S.c = chk(S.c, b);
        if (S.st == 3) {
            S.cur[S.k] = (unsigned short)(b << 8);
            S.st = 4;
        } else {
            S.cur[S.k++] |= b;
            S.rem >>= 1;
            S.st = S.rem ? 3 : 5;
        }
    } else if (S.st == 7) {                 /* a span's count, or a rate's runs */
        S.k = b;
        S.c = chk(S.c, b);
        S.st = 8;
    } else {
        i = S.st;
        S.st = 0;
        if (b != S.c) {
            S.aux[RX_BAD]++;
            return;
        }
        if (i == 5) {                       /* a bundle: then stored as a span of 1 */
            for (i = 0; i < PLAYERS; i++)
                S.last[i] = S.cur[i];
            S.k = 1;
        } else if (S.rate) {
            S.v2 = S.v3 = 1;
            S.every = S.k == 1;
            return;
        } else if (!S.k) {
            S.v2 = 1;
        }
        for (; S.k && S.rx_next - S.run < QN; S.k--, S.rx_next++)
            for (i = 0; i < PLAYERS; i++)
                S.q[S.rx_next % QN][i] = S.last[i];
    }
}

/* Main-loop context only: no interrupt handler touches the UART. */
static void rx(void)
{
    int n = 48;
    unsigned char s;
    while (n-- && ((s = rd(LSR)) & 1)) {
        if (s & 2)
            S.aux[RX_BAD]++;
        rx_byte(rd(RBR));
    }
}

static unsigned char __attribute__((noinline)) out(unsigned char c, unsigned char b)
{
    wr(b);
    return chk(c, b);
}

static void send_pkt(unsigned short pad, unsigned char info)
{
    unsigned char c;
    int i;

    for (i = 20000; i && !(rd(LSR) & 0x20); i--)
        ;
    wr(S.v3 ? UPSYNC3 : S.v2 ? UPSYNC : SYNC);
    c = out(out(out(out(0x5A, (unsigned char)S.run), (unsigned char)(pad >> 8)), (unsigned char)pad), info);
    if (S.v3) {
        c = out(c, S.lo | (S.every ? EVERY : 0) | RESETS);
        S.lo = NONE;
    }
    wr(c);
}

/* The helper takes a run's first packet only: later ones for the same run carry the pad that one had. */
static void send_up(unsigned char info)
{
    unsigned long v = S.aux[S.run & 3];

    if (!(S.run & 3)) {
        v = L(RNG_STATE) ^ L(STEPS);
        v ^= v >> 16;
        v ^= v >> 8;
        v ^= v >> 6;
    }
    if (S.up_run != S.run) {
        S.up_run = S.run;
        S.up_pad = S.local;
        S.waited = 0;
    }
    send_pkt(S.up_pad, info | VALID | (v & 0x3F));
}

static void patch(int stock)
{
    int i;

    for (i = 0; i < NPATCH; i++)
        *patch_at[i] = patch_val[stock][i];
}

#ifdef DIAG
/* Bench only: held about 2 s at one run, send D7 x4, a byte count and work RAM high (rig/sbdiag.py writes it to a
   file). */
static void put(unsigned char b)
{
    while (!(rd(LSR) & 0x20))
        ;
    UART[THR] = b;
    QUIRK = 0;
}

static void put32(unsigned long v)
{
    put(v >> 24);
    put(v >> 16);
    put(v >> 8);
    put(v);
}

static void dump(void)
{
    const volatile unsigned char *p;
    int i;

    for (i = 0; i < 4; i++)
        put(0xD7);
    put32(0x100000);
    for (p = (const volatile unsigned char *)0x26000000; p < (const volatile unsigned char *)0x26100000; p++)
        put(*p);
}
#endif

/* Sends this run's pad if it must go up (v2: changed, every UPK runs, after a wait, or before one; else the helper
   plays the pad before it), then waits for its bundle. Interrupts carry on meanwhile; in a session they read the
   local pad and draw nothing the game keeps. */
static void next_bundle(void)
{
    unsigned short spins = 0;
    unsigned char reps = 0;
#ifdef DIAG
    unsigned char held = 0;
#endif

    rx();
    if (S.rx_next - S.run < S.lo)
        S.lo = (unsigned char)(S.rx_next - S.run);
    PADLOG(S.run, S.local);
    if (!S.v2 || S.every || !S.upk || S.local != S.up_pad || S.waited || S.rx_next <= S.run)
        send_up(0);
    if (++S.upk == UPK)
        S.upk = 0;
    if (S.rx_next > S.run)
        return;
    S.aux[STALLS]++;
    send_up(STALL);                         /* v1: earns the helper's budget for this bundle */
    S.waited = 1;
    for (;;) {
        rx();
        if (S.rx_next > S.run) {
            if (S.v2)
                send_pkt(S.up_pad, 0);      /* the bundle came: the helper times its round trip */
            return;
        }
        if (!(rd(MSR) & 0x80)) {            /* the call is gone: play on as the stock disc */
            S.seats = 0;
            return;
        }
        if (++spins == 0x2000) {
            spins = 0;
            if (!S.v2 || !(++reps & 15))    /* v2: every ~0.5 s, as every packet queues on a modem line */
                send_up(STALL);
#ifdef DIAG
            if (++held == 64)
                dump();
#endif
        }
    }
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
    S.fake_stat[1 + 2 * i] = 1;
    S.fake_data[4 * i] = 0;
    S.fake_data[4 * i + 2] = (unsigned char)~(pad >> 8);
    S.fake_data[4 * i + 3] = (unsigned char)~pad;
}

/* A session's input step, once per pass of the frame wait: the run's bundle goes through the game's own pad read,
   the latest-pad pass then the step's update, as the stock vblank-out does them for a step. */
static void step(void)
{
    unsigned short b;
    int i;

    S.local = S.vbo_pad;
    next_bundle();
    if (!S.seats) {
        disarm();
        return;
    }
    if (L(SMPC_STAT))                       /* the game picks its region table by the console's area code */
        B(L(SMPC_STAT) + 1) = AREA_US;
    for (i = 0; i < PLAYERS; i++) {
        b = S.q[S.run % QN][i];
        put_port(i, b == LS_SYNC || b == LS_ABSENT ? 0 : b);
    }
    S.feeding = 1;
    PAD_READ(1);
    PAD_READ(0);
    S.feeding = 0;
    SNAP();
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
    if (S.armed)
        step();
}

/* In place of the vblank-out's call of the pad read: in a session the vblank-out only reads this console's pad. */
void hook_vbo_pad(long latest)
{
    if (!S.armed) {
        PAD_READ(latest);
        return;
    }
    PER_GET(&S.per_data, &S.per_stat);
    S.vbo_pad = digital(S.per_stat, S.per_data);
}

/* In place of the pad read's SBL per-get: while a session's step feeds it, the bundle's two ports. */
long hook_getper(volatile unsigned char **data, volatile unsigned char **stat)
{
    if (!S.feeding)
        return PER_GET(data, stat);
    *data = S.fake_data;
    *stat = S.fake_stat;
    return 0;
}

/* A session's lockstep starts at the main state loop's first frame wait: the boot's loading before it streams for as
   many steps as each console's CD takes. */
static void arm(void)
{
    patch(0);
    L(STEPS) = S.seed >> 16;
    L(RNG_STATE) = S.seed;
    while (rd(LSR) & 1)
        (void)rd(RBR);
    S.up_run = ~0UL;
    S.lo = NONE;
    S.armed = 1;
}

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
    unsigned long *p, sp, d = MAILBOX[1];
    int n = (d >> 8) & 0xFF;

    for (p = (unsigned long *)&S; p < (unsigned long *)(&S + 1); p++)
        *p = 0;
    if ((d >> 16) == 0x4C53 && (d & 0xFF) == 2 && n >= 1 && n <= PLAYERS) {
        S.seats = (unsigned char)n;
        S.extra = n == 1 ? 0xFE : 0xFC;
        S.seed = MAILBOX[0];
    }
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero((unsigned long *)0x060CB470, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    GAME_ENTRY();
}
