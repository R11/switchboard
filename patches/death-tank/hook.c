/* Death Tank Zwei (DUKE/BONUS.BIN, Duke Nukem 3D (USA) V1.018): 2-7 players online from the game's own pad read
 * (NOTES.md). Wire format and pacing: helper/sbhelper.py (ls_up, ls_down, LsDownParser, LsFeed), wire 2 (16-bit
 * pads). */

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
#define PLAYERS 7
#define TAP     6                   /* connectors per six-player tap; seats 1-6 on port 1, 7 on port 2 */
#define LS_SYNC   0xFFFF            /* helper LS_SYNC / LS_ABSENT: no pad can send them (the low 3 bits are 0) */
#define LS_ABSENT 0xFFFE

/* bss lies in the IP's security code (hook.ld), zeroed by hook_boot; S first, as rig scripts read its run there. Byte
   fields first: SH-2 reaches bytes only at displacements 0-15. */
static struct {
    unsigned long run;                                  /* first: rig scripts read it (and armed) */
    unsigned char seats, armed, st, rem, k, c, extra, feeding;
    unsigned char v2, v3, every, rate, lo, upk, waited, ready; /* ready: the boot's loads are done */
    unsigned short aux[4], local, up_pad;               /* aux: the counts sent in turn, [0] unused */
    unsigned short vbo_pad, vbo_held;                   /* port 1 since the last step (any field), and as last read */
    unsigned long rx_next, seed, up_run;                /* up_run: the last run whose pad went up */
    unsigned short q[QN][PLAYERS], last[PLAYERS], cur[PLAYERS];
    volatile unsigned char *per_data, *per_stat;        /* SBL's buffers, as PER_GET hands them back */
    unsigned char fake_stat[4], fake_data[2 * TAP * 4]; /* two six-player taps, active low */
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
        v = L(RNG_INDEX);
        v ^= v >> 6;
    }
    if (S.up_run != S.run) {
        S.up_run = S.run;
        S.up_pad = S.local;
        S.waited = 0;
    }
    send_pkt(S.up_pad, info | VALID | (v & 0x3F));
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

    S.fake_stat[0] = S.fake_stat[2] = 0x10;
    S.fake_stat[1] = S.fake_stat[3] = TAP;
    for (i = 0; i < 2 * TAP; i++) {
        volatile unsigned char *r = S.fake_data + 4 * i;
        if (i >= S.seats) {
            r[0] = 0xF0;
            r[1] = 0x0F;
            r[2] = r[3] = 0;
            continue;
        }
        b = S.q[S.run % QN][i];
        if (b == LS_SYNC || b == LS_ABSENT)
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
    S.local = S.vbo_pad;
    S.vbo_pad = S.vbo_held;
    next_bundle();
    if (!S.seats) {
        disarm();
        return;
    }
    fill_ports();
    S.feeding = 1;
    PAD_READ();
    S.feeding = 0;
    SNAP();
    S.run++;
}

static void arm(void)
{
    int i;

    for (i = 0; i < 16; i++)                /* filled by the vblank-out for as many fields as each console booted in */
        PAD_HIST[i] = 0xFFFF;
    B(PAD_HIST_I) = 0;
    *(volatile unsigned short *)PAD_ANY = 0xFFFF;
    L(RNG_INDEX) = S.seed & 0xFFF;
    while (rd(LSR) & 1)
        (void)rd(RBR);
    S.up_run = ~0UL;
    S.lo = NONE;
    S.armed = 1;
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
    if (S.seats && !S.armed && S.ready)
        arm();
    if (S.armed)
        step();
}

/* In place of main's call of the title (0x06018DFC): lockstep starts at the title's first frame wait. */
void hook_title(void)
{
    S.ready = 1;
    ((void (*)(void))0x06018DFC)();
}

/* In place of the title's CD status read: it takes START only once the drive has said PAUSE (CD time). */
long hook_title_cd(void)
{
    return S.armed ? 1 : ((long (*)(void))0x060175F8)();
}

/* In place of the vblank-out's call of the pad read: in a session the vblank-out only reads this console's port 1. */
void hook_vbo(void)
{
    if (!S.armed) {
        PAD_READ();
        return;
    }
    PER_GET(&S.per_data, &S.per_stat);
    if (S.per_data) {
        S.vbo_held = digital(S.per_stat, S.per_data);
        S.vbo_pad |= S.vbo_held;
    }
}

/* In place of the pad read's SBL per-get: while a session's step feeds it, the bundle's taps. */
long hook_getper(volatile unsigned char **data, volatile unsigned char **stat)
{
    if (!S.feeding)
        return PER_GET(data, stat);
    *data = S.fake_data;
    *stat = S.fake_stat;
    return 0;
}

/* The shared save (a lockstep session): the switchboard leaves the host's _DEATHTANK_ here, and the game's backup RAM
   calls see one internal device holding exactly it. Nothing reaches the real backup RAM. */
#define SAVE_MAGIC 0x53415631       /* "SAV1" */
#define SAVE_MAX   0xC80
struct shared_save {
    unsigned long magic;
    unsigned short len, pad;        /* len 0: the host has no save */
    unsigned char dir[36];          /* BupDir: name 12, comment 11, language, date, datasize, blocksize */
    unsigned char data[SAVE_MAX];
};
#define SAVE ((struct shared_save *)0x060FE000)      /* above everything the game uses (its bss ends 0x060E5AC8) */
#define BUP_NON 1
#define BUP_NOT_FOUND 5

static int shared(void)
{
    return S.seats && SAVE->magic == SAVE_MAGIC;
}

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

static long bup_none(void)
{
    return BUP_NON;
}

static long bup_stat(long dev, unsigned long size, unsigned long *tb)
{
    unsigned long free = 0x1FE - (SAVE->len ? blocks(SAVE->len) : 0);

    if (dev)
        return BUP_NON;
    tb[0] = 0x8000;
    tb[1] = 0x200;
    tb[2] = 0x40;
    tb[3] = 58 * free - 30;                 /* free bytes and the blocks left after `size`, as the BIOS counts */
    tb[4] = free;
    tb[5] = tb[3] > size ? (tb[3] - size) >> 6 : 0;
    return 0;
}

static long bup_write(long dev, const unsigned char *dir, const unsigned char *data, long witch)
{
    unsigned long size = (unsigned long)dir[28] << 24 | (unsigned long)dir[29] << 16 | dir[30] << 8 | dir[31];

    (void)witch;
    if (dev)
        return BUP_NON;
    if (size > SAVE_MAX)
        return 4;
    copy(SAVE->dir, dir, 36);
    copy(SAVE->data, data, (int)size);
    SAVE->len = (unsigned short)size;
    return 0;
}

static long bup_read(long dev, const unsigned char *name, unsigned char *data)
{
    if (dev)
        return BUP_NON;
    if (!named(name))
        return BUP_NOT_FOUND;
    copy(data, SAVE->data, SAVE->len);
    return 0;
}

static long bup_delete(long dev, const unsigned char *name)
{
    if (dev)
        return BUP_NON;
    if (!named(name))
        return BUP_NOT_FOUND;
    SAVE->len = 0;
    return 0;
}

/* BUP_SetDate: the save's date stamp is the shared save's own, not this console's clock. */
static unsigned long bup_setdate(void)
{
    const unsigned char *d = SAVE->dir + 24;

    return (unsigned long)d[0] << 24 | (unsigned long)d[1] << 16 | d[2] << 8 | d[3];
}

/* The BIOS's table (*0x06000354), entries 0-10: the game calls Stat, Write, Read, Delete and SetDate. */
static const unsigned long bup_fake[11] = {
    (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_stat,
    (unsigned long)bup_write, (unsigned long)bup_read, (unsigned long)bup_delete, (unsigned long)bup_none,
    (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_setdate,
};

unsigned long hook_bup_tbl;                 /* the game's literals for 0x06000354 point here: set by every init */

/* In place of BUP_Init (the game's literals for 0x06000358 point at hook_bup_init_ptr): in a session the BIOS's backup
   RAM library is never started. */
static void hook_bup_init(long lib, long work, long cfg)
{
    if (!shared()) {
        BIOS_BUP_INIT(lib, work, cfg);
        hook_bup_tbl = BIOS_BUP_TBL;
        return;
    }
    hook_bup_tbl = (unsigned long)bup_fake;
}

const unsigned long hook_bup_init_ptr = (unsigned long)hook_bup_init;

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
    unsigned long sp, d = MAILBOX[1];
    unsigned long *p;
    int n = (d >> 8) & 0xFF;

    for (p = (unsigned long *)&S; p < (unsigned long *)(&S + 1); p++)
        *p = 0;
    if ((d >> 16) == 0x4C53 && (d & 0xFF) == 2 && n >= 1 && n <= PLAYERS) {
        S.seats = (unsigned char)n;
        S.extra = (unsigned char)(0xFF << n);
        S.seed = MAILBOX[0];
    }
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero((unsigned long *)0x060E5AC8, (unsigned long *)SAVE, sp);
    zero((unsigned long *)0x060FF000, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    if (!S.seats)
        SAVE->magic = 0;
    GAME_ENTRY();
}
