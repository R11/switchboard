/* Winter Heat (USA) V1.001: 2-4 players online from the multitap mode (NOTES.md). Wire format and pacing:
 * helper/sbhelper.py (ls_up, ls_down, LsDownParser, LsFeed), wire 2 (16-bit pads). */

#define GAME_ENTRY ((void (*)(void))0x06004000)
#define VBL_CB     ((void (*)(void))0x060277EC)     /* the game's SGL vblank callback */
#define PAD_HIST   ((void (*)(void))0x0604C774)     /* per-field 3-deep pad history 0x0606D4B4 (the events' input) */
#define SOUND      ((void (*)(void))0x0603D6A6)     /* per-field voice and effect sequencing (timers 0x06062C88-) */
#define PALETTE    ((void (*)(void))0x06031F74)     /* per-field palette requests (flags 0x06062B4B-) */
#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))
#define SGL_TABLE  0x0600FCA8                       /* SGL's Smpc_Peripheral: 30 records of 0x18 bytes */
#define FPF        0x060FFC12                       /* SGL: fields per frame (gbr+18) */
#define SGL_IDLE   0x060FFFCC                       /* SGL: slSynch's idle callback (gbr+972) */
#define FRAME_FLAG 0x06056D13                       /* set by the main loop: the next vblank runs the frame's pad work */
#define FIELDS     0x06061DC4                       /* +1 a field (the callback): the events' clock */
#define FIELDS109  0x06061DD0                       /* +109 a field */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define UART       ((volatile unsigned char *)0x25895001)      /* 16550, registers 4 bytes apart */
#define QUIRK      (*(volatile unsigned char *)0x2582503D)
#define RBR 0
#define THR 0
#define LSR 20
#define MSR 24

#define STALLS  1                   /* S.aux, sent in turn after the desync hash (helper LS_AUX) */
#define RX_BAD  3
#define SYNC    0xA5
#define SPAN    0xA7
#define RATE    0xA8
#define UPSYNC  0xA6
#define UPSYNC3 0xA4
#define NONE    31
#define EVERY   0x20
#define RESET   0xA9
#define RESETS  0x40
#define STALL   0x80
#define VALID   0x40
#define QN      32
#define UPK     5
#define PLAYERS 4
#define PER_N   30
#define LS_SYNC   0xFFFF
#define LS_ABSENT 0xFFFE
#define F1      0x0007              /* a pad's low bits: A C B that the frame's first field read otherwise */

#define T2 __attribute__((section(".text2")))
#define T2R __attribute__((section(".text2r")))

struct per {                        /* SGL PerDigital */
    unsigned char id, ext;
    unsigned short data, push, pull;
    unsigned long pad[4];
};

/* bss in the IP's security code and AIP (hook.ld), zeroed by hook_boot; S first, as rig scripts read its run there.
   Byte fields first: SH-2 reaches bytes only at displacements 0-15. */
static struct {
    unsigned long run;
    unsigned char seats, armed, st, rem, k, c, extra, go;
    unsigned char v2, v3, every, rate, lo, upk, waited, ready;
    unsigned short aux[4], local, up_pad;
    unsigned short f_any, f_last, f_prev;              /* this console's port 1 since the last step, per field */
    unsigned long rx_next, seed, up_run, fc, f109;
    unsigned short q[QN][PLAYERS], last[PLAYERS], cur[PLAYERS], held[PLAYERS];
    struct per tab[PER_N + 1];                         /* [0]: a player with no pad reads record -1 */
    unsigned short status[8];
    unsigned long idle;                                 /* SGL's idle callback before the session's */
#ifdef HARNESS
    unsigned long calls;                                /* slSynch calls since boot */
#endif
} S;

#ifdef HARNESS
/* rig/lsharness.py: a RAM mailbox in place of the UART, past the hook in the IP tail. Rx head (driver), rx tail,
   tx head; rx ring +0x10, tx ring +0x90. */
#define MB ((volatile unsigned char *)0x26003E00)
const unsigned long MB_HARNESS = 0x06003E00;         /* mkwh.py: the hook must end below it */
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
#define PADLOG(run, pad) (((volatile unsigned short *)(MB + 0xD0))[(run) & 63] = (pad))
#define PRLOG(pr) do { ((volatile unsigned long *)(MB + 0x160))[S.calls & 31] = (pr); \
        *(volatile unsigned long *)(MB + 0x1E4) = S.calls + 1; } while (0)
#define SNAP() do { if (MB[0x151]) { MB[0x150] = 1; while (MB[0x150]) ; } } while (0)
#else
#define SNAP()
#define PADLOG(run, pad)
#define PRLOG(pr)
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
T2 static void __attribute__((noinline)) rx_byte(unsigned char b)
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
    } else if (S.st >= 9) {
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
    } else if (S.st == 7) {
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
        if (i == 5) {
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

/* Main-loop context only (a step, and slSynch's wait through hook_idle): an interrupt touching the cart's UART could
   land inside the game's own A-bus (CD block) accesses. */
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

/* SGL's idle callback (gbr+972, called in slSynch's wait for the vblank): the 16-byte FIFO is read through the frame,
   not only at the step (an event's frame is two fields). */
void hook_idle(void)
{
    ((void (*)(void))S.idle)();
    rx();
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
        v = L(0x060FFF3C) ^ L(0x06061DC8);         /* slRandom's state and the main loop's frame clock */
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

#ifdef DIAG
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

/* Sends this run's pad if it must go up, then waits for its bundle. Interrupts carry on meanwhile; in a session they
   only sample the local pad and draw. */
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
    send_up(STALL);
    S.waited = 1;
    for (;;) {
        rx();
        if (S.rx_next > S.run) {
            if (S.v2)
                send_pkt(S.up_pad, 0);
            return;
        }
        if (!(rd(MSR) & 0x80)) {            /* the call is gone: play on as the stock disc */
            S.seats = 0;
            return;
        }
        if (++spins == 0x2000) {
            spins = 0;
            if (!S.v2 || !(++reps & 15))
                send_up(STALL);
#ifdef DIAG
            if (++held == 64)
                dump();
#endif
        }
    }
}

/* A pad record SGL keeps (active low) -> R L D U St A C B | R X Y Z L 0 0 0, active high; 0 if none. */
static unsigned short digital(const volatile struct per *p)
{
    unsigned short v;

    if (p->id == 0xFF || (p->id & 0xF0) == 0xE0)
        return 0;
    v = (unsigned short)~p->data & 0xFFF8;
    if ((v & 0x3000) == 0x3000)             /* U and D together: never a pad the helper reserves */
        v &= ~0x2000;
    return v;
}

/* Seats 1-4 on the first four connectors of a tap on port 1; the rest of SGL's records empty. */
T2 static void fill(int first_field)
{
    unsigned short b, o;
    int i;

    for (i = 0; i < PLAYERS; i++) {
        volatile struct per *p = &S.tab[i + 1];
        if (i >= S.seats)
            continue;
        b = S.q[S.run % QN][i];
        if (b == LS_SYNC || b == LS_ABSENT)
            b = 0;
        if (first_field)
            b ^= (b & F1) << 8;
        b &= 0xFFF8;
        o = S.held[i];
        p->data = (unsigned short)~b;
        p->push = (unsigned short)~(b & ~o);
        p->pull = (unsigned short)~(o & ~b);
        S.held[i] = b;
    }
}

/* Literals a session points elsewhere: the callback's frame flag and field counts, the per-field work a session runs
   at a step instead (pad history, sound, palette requests), the title's countdown to the attract demo, and the
   A+B+C+Start exit's mask (0x0700 -> U+D: a press no pad makes). */
#define NLIT 8
static const unsigned long lits[NLIT] T2R = { 0x06027884, 0x060278A0, 0x060278A4, 0x06027894, 0x0602789C,
                                               0x06027898, 0x06028BEC, 0x06025340 };
static const unsigned long stock[NLIT] T2R = { FRAME_FLAG, FIELDS, FIELDS109, 0x0604C774, 0x0603D6A6, 0x06031F74,
                                                0x00100000, 0x00090700 };

/* Every game read of SGL's pad records and status goes through these (mkwh.py): SGL's own outside a session. */
unsigned long hook_per, hook_stat;

static void nop(void)
{
}

T2 static void patch(int on)
{
    unsigned int i;

    for (i = 0; i < NLIT; i++)
        L(lits[i]) = !on ? stock[i] : i == 0 ? (unsigned long)&S.go : i == 1 ? (unsigned long)&S.fc :
                     i == 2 ? (unsigned long)&S.f109 : i == 6 ? 0x7FFFFFFF : i == 7 ? 0x00093000 : (unsigned long)nop;
}

static void disarm(void)
{
    L(SGL_IDLE) = S.idle;
    patch(0);
    hook_per = SGL_TABLE;
    S.armed = 0;
    S.seats = 0;
}

static void arm(void);
void hook_idle(void);

/* A session's input step, at every slSynch: the run's bundle becomes SGL's records, the per-field pad history and
   the field counts advance by the frame's fields, and the frame flag passes to the callback. */
void synch_step(unsigned long caller, unsigned long sp)
{
    int n, k;

#ifdef HARNESS
    if (caller == 0x0602786E)               /* the game's wait-a-frame wrapper: log its caller */
        caller = L(sp + 8) | 1;
    PRLOG(caller);
    S.calls++;
#else
    (void)caller;
    (void)sp;
#endif
    if (S.seats && !S.armed && S.ready)
        arm();
    if (!S.armed)
        return;
    S.local = S.f_last | ((S.f_any & ~S.f_last & ~S.up_pad) & 0x0700);
    if (B(FPF) > 1)
        S.local |= (((unsigned int)S.f_prev ^ S.f_last) >> 8) & F1;
    S.f_any = S.f_prev = S.f_last;
    next_bundle();
    if (!S.seats) {
        disarm();
        return;
    }
    n = B(FPF);
    for (k = 1; k <= n; k++) {
        fill(k < n);
        PAD_HIST();
        SOUND();
        PALETTE();
    }
    if (!n)
        fill(0);
    L(FIELDS) += n;
    L(FIELDS109) += 109 * n;
    SNAP();
    S.go = B(FRAME_FLAG);
    B(FRAME_FLAG) = 0;
    S.run++;
}

T2 static void arm(void)
{
    int i;

    for (i = 0; i <= PER_N; i++) {              /* empty connectors read as no buttons too */
        S.tab[i].id = i && i <= S.seats ? 0x02 : 0xFF;
        S.tab[i].data = S.tab[i].push = S.tab[i].pull = 0xFFFF;
    }
    hook_per = (unsigned long)(S.tab + 1);
    while (rd(LSR) & 1)
        (void)rd(RBR);
    S.up_run = ~0UL;
    S.lo = NONE;
    L(0x060FFF3C) = S.seed;                 /* slRandom's state (SGL gbr+0x33C) */
    L(FIELDS) = L(FIELDS109) = 0;
    for (i = 0; i < 4 * 3; i++)
        W(0x0606D4B4 + 2 * i) = 0;
    S.idle = L(SGL_IDLE);
    L(SGL_IDLE) = (unsigned long)hook_idle;
    patch(1);
    S.armed = 1;
}

/* In place of the title's first call once its 30-frame fade-in is done: lockstep starts at the next slSynch. */
void hook_title(long a)
{
    S.ready = 1;
    ((void (*)(long))0x06027112)(a);
}

/* In place of the game's vblank callback (SGL, every vblank-in): this console's port 1 is sampled each field. */
void hook_vbl(void)
{
    const volatile struct per *p = (const volatile struct per *)SGL_TABLE;

    if (S.armed) {
        S.f_prev = S.f_last;
        S.f_last = digital(p);
        S.f_any |= S.f_last;
    }
    VBL_CB();
}

/* The shared save (a lockstep session): the switchboard leaves the host's WINTER_HEAT at SAVE_STAGE, hook_boot moves
   it here, and the game's backup RAM calls see one internal device holding exactly it. */
#define SAVE_MAGIC 0x53415631       /* "SAV1" */
#define SAVE_MAX   0x8C8
struct shared_save {
    unsigned long magic;
    unsigned short len, pad;        /* len 0: the host has no save */
    unsigned char dir[36];          /* BupDir: name 12, comment 11, language, date, datasize, blocksize */
    unsigned char data[SAVE_MAX];
};
#define SAVE ((struct shared_save *)0x06002100)     /* the IP's security code, dead once hook_boot runs */
#define SAVE_STAGE ((struct shared_save *)0x002FC000)
#define BUP_NON 1
#define BUP_NOT_FOUND 5

T2 static int shared(void)
{
    return S.seats && SAVE->magic == SAVE_MAGIC;
}

T2 static int named(const unsigned char *want)
{
    int i;

    if (!SAVE->len)
        return 0;
    for (i = 0; i < 11 && want[i]; i++)
        if (want[i] != SAVE->dir[i])
            return 0;
    return 1;
}

T2 static void copy(volatile unsigned char *d, const volatile unsigned char *s, int n)
{
    while (n--)
        *d++ = *s++;
}

T2 static unsigned long blocks(unsigned long size)
{
    unsigned long n = 1;

    for (size += 36; size > 30; size -= 60)
        n++;
    return n;
}

T2 static long bup_none(void)
{
    return BUP_NON;
}

T2 static long bup_stat(long dev, unsigned long size, unsigned long *tb)
{
    unsigned long free = 0x1FE - (SAVE->len ? blocks(SAVE->len) : 0);

    if (dev)
        return BUP_NON;
    tb[0] = 0x8000;
    tb[1] = 0x200;
    tb[2] = 0x40;
    tb[3] = 58 * free - 30;
    tb[4] = free;
    tb[5] = tb[3] > size ? (tb[3] - size) >> 6 : 0;
    return 0;
}

T2 static long bup_write(long dev, const unsigned char *dir, const unsigned char *data, long witch)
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

T2 static long bup_read(long dev, const unsigned char *name, unsigned char *data)
{
    if (dev)
        return BUP_NON;
    if (!named(name))
        return BUP_NOT_FOUND;
    copy(data, SAVE->data, SAVE->len);
    return 0;
}

/* BUP_Dir: the shared save is the only file. */
T2 static long bup_dir(long dev, const unsigned char *name, unsigned short tbsize, unsigned char *dir)
{
    if (dev)
        return -BUP_NON;
    if (!named(name))
        return 0;
    if (tbsize)
        copy(dir, SAVE->dir, 36);
    return 1;
}

T2 static unsigned long bup_setdate(void)
{
    const unsigned char *d = SAVE->dir + 24;

    return (unsigned long)d[0] << 24 | (unsigned long)d[1] << 16 | d[2] << 8 | d[3];
}

/* The BIOS's table (*0x06000354), entries 0-10: the game calls Stat, Write, Read, Dir and SetDate. */
static const unsigned long bup_fake[11] T2R = {
    (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_stat,
    (unsigned long)bup_write, (unsigned long)bup_read, (unsigned long)bup_none, (unsigned long)bup_dir,
    (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_setdate,
};

unsigned long hook_bup_tbl;

T2 static void hook_bup_init(long lib, long work, long cfg)
{
    if (!shared()) {
        BIOS_BUP_INIT(lib, work, cfg);
        hook_bup_tbl = BIOS_BUP_TBL;
        return;
    }
    hook_bup_tbl = (unsigned long)bup_fake;
}

const unsigned long hook_bup_init_ptr = (unsigned long)hook_bup_init;

T2 static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* In place of the AIP's jsr to 00EXEC.EXE: take START's seed, move the shared save out of low RAM, zero the RAM the
   switchboard and the XBAND boot left (the game clears none of it), enter the game. */
T2 void hook_boot(void)
{
    unsigned long sp, d = MAILBOX[1];
    unsigned long *p;
    int n = (d >> 8) & 0xFF;

    for (p = (unsigned long *)&S; p < (unsigned long *)(&S + 1); p++)
        *p = 0;
    if ((d >> 16) == 0x4C53 && (d & 0xFF) == 2 && n >= 1 && n <= PLAYERS) {
        S.seats = (unsigned char)n;
        S.extra = (unsigned char)(n == 4 ? 0xF0 : n == 3 ? 0xF8 : n == 2 ? 0xFC : 0xFE);
        S.seed = MAILBOX[0];
    }
    MAILBOX[0] = MAILBOX[1] = 0;
    hook_per = SGL_TABLE;
    hook_stat = 0x0600FA94;
    if (S.seats) {                          /* records' dates: SGL's RTC fixed at 1998-01-05 12:00 */
        S.status[2] = 0x1998;
        S.status[3] = 0x0105;
        S.status[4] = 0x1200;
        hook_stat = (unsigned long)S.status;
    }
    SAVE->magic = 0;
    if (S.seats && SAVE_STAGE->magic == SAVE_MAGIC && SAVE_STAGE->len <= SAVE_MAX)
        copy((volatile unsigned char *)SAVE, (const volatile unsigned char *)SAVE_STAGE,
             8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero((unsigned long *)0x06059800, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    GAME_ENTRY();
}

const unsigned long hook_boot_ptr = (unsigned long)hook_boot;

/* In place of slSynch's first 10 bytes (mkwh.py): a session's step, then slSynch's own first instructions. */
/* 0x060107A0: slSynch past the 10 bytes mkwh.py replaces. */
__asm__(
    ".section .text.hook_synch,\"ax\"\n"
    ".global _hook_synch\n"
    "_hook_synch:\n"
    "    sts.l   pr,@-r15\n"
    "    mov.l   2f,r1\n"
    "    mov.l   @r15,r4\n"
    "    jsr     @r1\n"
    "    mov     r15,r5\n"
    "    mov     #0,r0\n"
    "    mov.b   r0,@(168,gbr)\n"
    "    mov.b   r0,@(166,gbr)\n"
    "    mov.l   3f,r1\n"
    "    jmp     @r1\n"
    "    mov.l   @(72,gbr),r0\n"
    "    .align 2\n"
    "2:  .long   _synch_step\n"
    "3:  .long   0x060107A0\n"
    ".text\n"
);
