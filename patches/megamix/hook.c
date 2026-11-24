/* Fighters Megamix (USA) MK-81073 V1.004: online versus from the two-pad read (NOTES.md).
 * Wire format and pacing: helper/sbhelper.py (ls_up, ls_down, LsDownParser, LsFeed), wire 2 (16-bit pads). */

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

#define UART       ((volatile unsigned char *)0x25895001)      /* 16550, registers 4 bytes apart */
#define QUIRK      (*(volatile unsigned char *)0x2582503D)
#define RBR 0
#define THR 0
#define LSR 20
#define MSR 24

#define STALLS  1                   /* S.aux, sent in turn after the desync hash (helper LS_AUX) */
#define DROPS   2
#define RX_BAD  3
#define SYNC    0xA5
#define STALL   0x80
#define VALID   0x40
#define QN      8                   /* bundles held; the helper never sends one QN or more past our run */
#define PLAYERS 2
#define LS_SYNC   0xFFFF            /* helper LS_SYNC / LS_ABSENT: no pad can send them (the low 3 bits are 0) */
#define LS_ABSENT 0xFFFE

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

/* bss lies in the IP tail, which ships as zeros and is copied fresh at every launch. Byte fields first: SH-2
   reaches bytes only at displacements 0-15. */
static struct {
    unsigned long run;                                  /* first: rig scripts read it (and armed) */
    unsigned char seats, armed, st, rem, k, c, extra, gap;
    unsigned short aux[4], local;                       /* aux: the counts sent in turn, [0] unused */
    unsigned long rx_next, sent, seed;                  /* sent: runs whose pad has gone up */
    unsigned short q[QN][PLAYERS], last[PLAYERS], cur[PLAYERS], now[PLAYERS];
    unsigned short vblanks;                             /* what the game reads as SGL's vblank count */
    unsigned short edsr_local, edsr_game;               /* VDP1 status: this console's, and the session's */
    unsigned short cd_retries;                          /* failed reads let through since the last run */
} S;

static unsigned char rd(int r)
{
    unsigned char v = UART[r];
    QUIRK = 0;
    return v;
}

static unsigned char chk(unsigned char a, unsigned char b)
{
    return (unsigned char)(((a << 1) | (a >> 7)) ^ b);
}

/* A bundle: A5 | frame & FF | mask of changed seats | each changed pad, high byte first | chk. */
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
    } else {
        S.st = 0;
        if (b != S.c) {
            S.aux[RX_BAD]++;
            return;
        }
        for (i = 0; i < PLAYERS; i++)
            S.q[S.rx_next % QN][i] = S.last[i] = S.cur[i];
        S.rx_next++;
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

static void send_up(unsigned char info)
{
    unsigned char p[6];
    unsigned long v = S.aux[S.run & 3];
    int i;

    if (!(S.run & 3)) {
        v = RNG_STATE ^ LOOPS ^ (MODE << 24);
        v ^= v >> 16;
        v ^= v >> 8;
        v ^= v >> 6;
    }
    p[0] = SYNC;
    p[1] = (unsigned char)S.run;
    p[2] = (unsigned char)(S.local >> 8);
    p[3] = (unsigned char)S.local;
    p[4] = info | VALID | (v & 0x3F);
    p[5] = 0x5A;
    for (i = 1; i < 5; i++)
        p[5] = chk(p[5], p[i]);
    for (i = 20000; i && !(rd(LSR) & 0x20); i--)
        ;
    for (i = 0; i < 6; i++) {
        UART[THR] = p[i];
        QUIRK = 0;
    }
}

void hook_cdexit(long code);

/* Literals a session points elsewhere: where, stock value, session value. */
#define NLIT 3
static const unsigned long lit[NLIT][3] = {
    { 0x0603A45C, 0x06095A38, (unsigned long)&S.edsr_local },  /* the EDSR vblank callback's store */
    { 0x0603A468, 0x06095A38, (unsigned long)&S.edsr_game },   /* the EDSR getter */
    { 0x0602E010, CD_EXIT, (unsigned long)hook_cdexit },       /* the loader's exits: tray open, reads failing */
};

static void patch(int stock)
{
    int i;

    for (i = 0; i < NPATCH; i++)
        *patch_at[i] = patch_val[stock][i];
    for (i = 0; i < NVLIT; i++)
        ((volatile unsigned long *)0x06020000)[vlit[i]] = stock ? VBLANKS : (unsigned long)&S.vblanks;
    for (i = 0; i < NLIT; i++)
        *(volatile unsigned long *)lit[i][0] = lit[i][stock ? 1 : 2];
    S.edsr_local = S.edsr_game = 2;
}

/* The loader leaves for the CD player after 7 failed reads in a row (0x102); a session retries instead, up to
   CD_RETRIES more since the last run. An open tray (0x101) still leaves: reads need the disc authenticated again. */
#define CD_RETRIES 64
void hook_cdexit(long code)
{
    if (S.armed && code == 0x102 && S.cd_retries < CD_RETRIES) {
        S.cd_retries++;
        S.aux[DROPS]++;
        return;
    }
    ((void (*)(long))CD_EXIT)(code);
}

/* This console's pad: port 1's digital bits, active high (R L D U St A C B | R X Y Z L 0 0 SLOW). */
static unsigned short local_pad(void)
{
    const volatile unsigned char *r = SGL_PER;
    unsigned char id = r[0];
    unsigned short slow = S.edsr_local & 2 ? 0 : SLOW;

    if (id == 0xFF || id == 0)
        return slow;
    return ((unsigned short)~(r[2] << 8 | r[3]) & 0xFFF8) | slow;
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

/* Sends this run's pad, then waits for its bundle. The rest of the game, interrupt work included, carries on
   meanwhile; the calls that would make it differ between consoles are patched for the session. */
static void next_bundle(void)
{
    unsigned short spins = 0;
#ifdef DIAG
    unsigned char held = 0;
#endif

    if (S.sent == S.run) {
        send_up(0);
        S.sent++;
    }
    rx();
    if (S.rx_next > S.run)
        return;
    S.aux[STALLS]++;
    send_up(STALL);                         /* earns the helper's budget for this bundle */
    for (;;) {
        rx();
        if (S.rx_next > S.run)
            return;
        if (!(rd(MSR) & 0x80)) {            /* the call is gone: play on as the stock disc */
            S.seats = 0;
            return;
        }
        if (++spins == 0x2000) {
            spins = 0;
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
#define BUP_SELPART ((bup4)0x06053618)
#define BUP_FORMAT  ((bup4)0x06053660)
#define BUP_STAT    ((bup4)0x060536A0)
#define BUP_WRITE   ((bup4)0x060536F0)
#define BUP_READ    ((bup4)0x06053748)
#define BUP_DELETE  ((bup4)0x06053798)
#define BUP_DIR     ((bup4)0x060537E0)
#define BUP_SETDATE ((unsigned long (*)(void *))0x060538CC)

static int vbup(void)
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

long hook_bup_selpart(long dev, long n)
{
    return vbup() ? (dev ? BUP_NON : 0) : BUP_SELPART(dev, n, 0, 0);
}

long hook_bup_format(long dev)
{
    return vbup() ? (dev ? BUP_NON : 0) : BUP_FORMAT(dev, 0, 0, 0);
}

long hook_bup_stat(long dev, unsigned long size, unsigned long *tb)
{
    unsigned long free;

    if (!vbup())
        return BUP_STAT(dev, size, (long)tb, 0);
    if (dev)
        return BUP_NON;
    free = 0x1FE - (SAVE->len ? blocks(SAVE->len) : 0);
    tb[0] = 0x8000;
    tb[1] = 0x200;
    tb[2] = 0x40;
    tb[3] = 58 * free - 30;                 /* free bytes and the blocks left after `size`, as the BIOS counts */
    tb[4] = free;
    tb[5] = tb[3] > size ? (tb[3] - size) >> 6 : 0;
    return 0;
}

/* A write in a session lands in the shared copy only: every console then reads back the same bytes. */
long hook_bup_write(long dev, const unsigned char *dir, const unsigned char *data, long witch)
{
    unsigned long size;

    if (!vbup())
        return BUP_WRITE(dev, (long)dir, (long)data, witch);
    if (dev)
        return BUP_NON;
    size = (unsigned long)dir[28] << 24 | (unsigned long)dir[29] << 16 | dir[30] << 8 | dir[31];
    if (size > SAVE_MAX)
        return 4;
    copy(SAVE->dir, dir, 36);
    copy(SAVE->data, data, (int)size);
    SAVE->len = (unsigned short)size;
    return 0;
}

long hook_bup_read(long dev, const unsigned char *name, unsigned char *data)
{
    if (!vbup())
        return BUP_READ(dev, (long)name, (long)data, 0);
    if (dev)
        return BUP_NON;
    if (!named(name))
        return BUP_NOT_FOUND;
    copy(data, SAVE->data, SAVE->len);
    return 0;
}

long hook_bup_delete(long dev, const unsigned char *name)
{
    if (!vbup())
        return BUP_DELETE(dev, (long)name, 0, 0);
    if (dev)
        return BUP_NON;
    if (!named(name))
        return BUP_NOT_FOUND;
    SAVE->len = 0;
    return 0;
}

long hook_bup_dir(long dev, const unsigned char *name, long n, unsigned char *tb)
{
    if (!vbup())
        return BUP_DIR(dev, (long)name, n, (long)tb);
    if (dev)
        return BUP_NON;
    if (!named(name))
        return 0;
    if (n < 1)
        return -1;
    copy(tb, SAVE->dir, 36);
    return 1;
}

/* The save's date stamp comes from each console's clock: in a session, the shared save's own. */
unsigned long hook_bup_setdate(void *date)
{
    const unsigned char *d = SAVE->dir + 24;

    if (!vbup())
        return BUP_SETDATE(date);
    return (unsigned long)d[0] << 24 | (unsigned long)d[1] << 16 | d[2] << 8 | d[3];
}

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
    next_bundle();
    if (!S.seats) {
        disarm();
        PAD_UPDATE();
        return;
    }
    slow = 0;
    for (i = 0; i < PLAYERS; i++) {
        b = S.q[S.run % QN][i];
        if (b == LS_SYNC || b == LS_ABSENT)
            b = 0;
        slow |= b;
        b &= 0xFFF8;
        p = PADS + 0x18 * i;
        prev = S.now[i];
        p[0] = 2;
        *(volatile unsigned short *)(p + 6) = prev;
        *(volatile unsigned short *)(p + 2) = b;
        *(volatile unsigned short *)(p + 4) = (prev ^ b) & b;
        S.now[i] = b;
    }
    S.edsr_game = slow & SLOW ? 0 : 2;
    S.cd_retries = 0;
    RNG_NEXT();
    S.vblanks += SYNCH;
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
        *(volatile unsigned short *)(p + 2) = S.now[i];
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
        RNG_STATE = S.seed;
        while (rd(LSR) & 1)
            (void)rd(RBR);
        S.armed = 1;
    }
    TITLE_INIT();
}

/* In place of the IP's jmp to 1ST_READ.DAT: zero the RAM the switchboard and the XBAND boot left, as a cold boot
   does, and take START's seed from the mailbox. The stack may be in low RAM (the LOADER's launch). */

void hook_boot(void)
{
    unsigned long *p, *top = (unsigned long *)0x00300000, sp, d = MAILBOX[1];
    int n = (d >> 8) & 0xFF;

    if ((d >> 16) == 0x4C53 && (d & 0xFF) == 2 && n >= 1 && n <= PLAYERS) {
        S.seats = (unsigned char)n;
        S.extra = n == 1 ? 0xFE : 0xFC;
        S.seed = MAILBOX[0];
    }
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
